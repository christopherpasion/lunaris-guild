import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, invalidateGuildRevalidationCache, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern, isExactCaseInsensitiveMatch } from "@/src/lib/auth-policy";
import { isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { extractClientIp } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { normalizeMemberRow } from "@/src/lib/members";
import { getClassRole, normalizeSavedClassName, type ClassName } from "@/src/lib/class-names";
import { syncMemberDeactivationRoles, syncMemberReactivationRoles } from "@/src/lib/member-discord-roles";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "The service is unavailable. Try again later." }, { status: 503 });
    }

    // Authenticate & Live-Revalidate Admin Privileges (B01-F02)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const session = validatedSession.user;
    const callerGuildId = (validatedSession.member as any)?.guild_id || (session as any)?.guildId;

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const {
      memberId,
      ign,
      status,
      rank,
      mainClass,
      buildType,
      mainTeamAssignment,
      notes,
      discordId,
      discord_id,
      discord,
      discordName,
      discord_name,
      stats
    } = body;

    const effectiveDiscordId = discordId ?? discord_id;
    const effectiveDiscordName = discord ?? discordName ?? discord_name;

    if (
      !isOptionalString(memberId, { maxLength: 64 }) ||
      !isOptionalString(ign, { maxLength: 64 }) ||
      !isOptionalString(status, { maxLength: 32 }) ||
      !isOptionalString(rank, { maxLength: 64 }) ||
      !isOptionalString(mainClass, { maxLength: 64 }) ||
      !isOptionalString(buildType, { maxLength: 64 }) ||
      !isOptionalString(mainTeamAssignment, { maxLength: 64 }) ||
      !isOptionalString(notes, { maxLength: 1000 }) ||
      !isOptionalString(effectiveDiscordId, { maxLength: 64 }) ||
      !isOptionalString(effectiveDiscordName, { maxLength: 64 }) ||
      (!memberId && !ign)
    ) {
      return NextResponse.json({ success: false, error: "Member identifier required" }, { status: 400 });
    }

    if (stats !== undefined && (typeof stats !== "object" || stats === null || Array.isArray(stats))) {
      return NextResponse.json({ success: false, error: "Invalid stats format" }, { status: 400 });
    }

    if (effectiveDiscordId !== undefined && effectiveDiscordId !== null) {
      const trimmedDiscordId = typeof effectiveDiscordId === "string" ? effectiveDiscordId.trim() : "";
      if (trimmedDiscordId !== "" && !/^\d{5,22}$/.test(trimmedDiscordId)) {
        return NextResponse.json(
          { success: false, error: "Invalid Discord user ID format. Expected a numeric Discord ID (5-22 digits)." },
          { status: 400 }
        );
      }
    }

    const isUuid = (val: string) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(val);
    const hasValidUuid = Boolean(typeof memberId === "string" && isUuid(memberId.trim()));
    const cleanIgn = typeof ign === "string" ? ign.trim() : "";

    // Look up existing member before update for audit trail (preferring UUID memberId, escaping % / _ / \ on IGN, scoped to guild)
    let existingMember: any = null;
    if (hasValidUuid) {
      let q = supabase
        .from("members")
        .select("id, ign, previous_igns, main_class, build_type, role, status, rank, guild_id, discord_id, discord_name, notes, main_team_assignment")
        .eq("id", memberId);
      if (callerGuildId) q = q.eq("guild_id", callerGuildId);
      const { data: m } = await q.maybeSingle();
      existingMember = m;
    } else if (cleanIgn) {
      let q = supabase
        .from("members")
        .select("id, ign, previous_igns, main_class, build_type, role, status, rank, guild_id, discord_id, discord_name, notes, main_team_assignment")
        .ilike("ign", escapeIlikePattern(cleanIgn))
        .limit(2);
      if (callerGuildId) q = q.eq("guild_id", callerGuildId);
      const { data: m, error: findErr } = await q.maybeSingle();
      if (findErr?.code === "PGRST116") {
        return NextResponse.json(
          { success: false, error: "Ambiguous member match: multiple records matched this IGN. Please specify memberId UUID." },
          { status: 409 }
        );
      }
      if (m && isExactCaseInsensitiveMatch(m.ign, cleanIgn)) {
        existingMember = m;
      }
    }

    if (!existingMember) {
      return NextResponse.json(
        { success: false, error: `Member ${memberId || cleanIgn} not found for update.` },
        { status: 404 }
      );
    }

    // Verify caller's guild ownership
    if (callerGuildId && existingMember.guild_id && existingMember.guild_id !== callerGuildId) {
      return NextResponse.json(
        { success: false, error: "Unauthorized: Cross-guild member modification denied." },
        { status: 403 }
      );
    }

    // Duplicate IGN pre-check within the same guild
    if (cleanIgn && cleanIgn.toLowerCase() !== existingMember.ign.toLowerCase()) {
      let dupQ = supabase
        .from("members")
        .select("id, ign")
        .ilike("ign", escapeIlikePattern(cleanIgn))
        .neq("id", existingMember.id)
        .limit(2);
      const targetGuild = callerGuildId || existingMember.guild_id;
      if (targetGuild) {
        dupQ = dupQ.eq("guild_id", targetGuild);
      }
      const { data: dupMember } = await dupQ.maybeSingle();
      if (dupMember && isExactCaseInsensitiveMatch(dupMember.ign, cleanIgn)) {
        return NextResponse.json(
          { success: false, error: `Another member already has the IGN '${cleanIgn}' in this guild.` },
          { status: 409 }
        );
      }
    }

    const targetMemberId = existingMember.id;
    const clientIp = extractClientIp(req);
    const userAgent = req.headers.get("user-agent") || null;

    // Sanitize stats if provided
    let sanitizedStats: Record<string, any> | null = null;
    if (stats && typeof stats === "object" && !Array.isArray(stats)) {
      sanitizedStats = {};
      for (const [k, v] of Object.entries(stats)) {
        if (typeof v === "number" && !Number.isNaN(v)) {
          sanitizedStats[k] = v;
        } else if (typeof v === "boolean") {
          sanitizedStats[k] = v;
        } else if (typeof v === "string" && v.trim() !== "") {
          const num = Number(v.replace(/,/g, "").trim());
          if (!Number.isNaN(num)) sanitizedStats[k] = num;
          else sanitizedStats[k] = v.trim();
        }
      }
    }

    const normalizedClass = mainClass ? normalizeSavedClassName(mainClass) : null;
    const targetRole = normalizedClass ? getClassRole(normalizedClass) : undefined;

    // B18-F02: All profile and stats mutations run strictly through update_member_atomic RPC.
    // Zero unsafe single-table fallback; zero independent post-commit audit logging.
    if (typeof (supabase as any).rpc !== "function") {
      return NextResponse.json(
        {
          success: false,
          error: "Member update service is temporarily unavailable. Try again later."
        },
        { status: 503 }
      );
    }

    const hasStaleArchivalNote =
      typeof existingMember.notes === "string" &&
      /(archived|left guild)/i.test(existingMember.notes);
    const resolvedNotesParam =
      notes !== undefined
        ? typeof notes === "string"
          ? notes.trim()
          : ""
        : status === "Active" && hasStaleArchivalNote
        ? ""
        : null;

    const rpcArgs = {
      p_member_id: targetMemberId,
      p_guild_id: callerGuildId || existingMember.guild_id,
      p_ign: cleanIgn || null,
      p_main_class: mainClass || null,
      p_build_type: buildType ?? null,
      p_role: targetRole ?? null,
      p_rank: rank ?? null,
      p_status: status ?? null,
      p_main_team_assignment: mainTeamAssignment ?? null,
      p_discord_name: effectiveDiscordName !== undefined ? (typeof effectiveDiscordName === "string" ? effectiveDiscordName.trim() : null) : null,
      p_discord_id: effectiveDiscordId !== undefined ? (typeof effectiveDiscordId === "string" ? effectiveDiscordId.trim() : null) : null,
      p_notes: resolvedNotesParam,
      p_stats: sanitizedStats,
      p_actor_ign: session.ign || "Officer",
      p_actor_role: session.role || "officer",
      p_client_ip: clientIp,
      p_user_agent: userAgent
    };

    const rpcCall = await supabase.rpc("update_member_atomic", rpcArgs);
    const rpcResult = rpcCall?.data;
    const rpcError = rpcCall?.error;

    if (rpcError) {
      if (
        rpcError.code === "23505" ||
        rpcError.message?.includes("23505") ||
        rpcError.message?.includes("unique constraint") ||
        rpcError.message?.includes("duplicate key")
      ) {
        const lowerMsg = (rpcError.message || "").toLowerCase();
        if (lowerMsg.includes("uq_members_active_discord_id") || lowerMsg.includes("discord_id")) {
          return NextResponse.json(
            { success: false, error: "Another active member is already linked to this Discord user ID." },
            { status: 409 }
          );
        }
        return NextResponse.json(
          { success: false, error: `Another member already has the IGN '${cleanIgn || existingMember.ign}' in this guild.` },
          { status: 409 }
        );
      }
      if (rpcError.code === "PGRST202" || (rpcError.message?.includes("function") && rpcError.message?.includes("does not exist"))) {
        return NextResponse.json(
          {
            success: false,
            error: "Atomic member update unavailable: Migration 14 (update_member_atomic) is not deployed on database."
          },
          { status: 503 }
        );
      }
      return NextResponse.json(
        { success: false, error: "Failed to execute atomic member update." },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json(
        { success: false, error: "Invalid response from update_member_atomic RPC." },
        { status: 500 }
      );
    }

    if (!rpcResult.success) {
      const code = rpcResult.code;
      if (code === "DUPLICATE_IGN") {
        return NextResponse.json(
          { success: false, error: `Another member already has the IGN '${cleanIgn || existingMember.ign}' in this guild.` },
          { status: 409 }
        );
      }
      const statusMap: Record<string, number> = {
        CAPACITY_REACHED: 409,
        MEMBER_NOT_FOUND: 404
      };
      const statusCode = (code && statusMap[code]) || 400;
      return NextResponse.json(
        { success: false, error: rpcResult.error || "Member update failed." },
        { status: statusCode }
      );
    }

    const oldDiscordId = typeof existingMember.discord_id === "string" ? existingMember.discord_id.trim() : "";
    const newDiscordId = typeof rpcResult.member?.discord_id === "string" ? rpcResult.member.discord_id.trim() : "";
    if (oldDiscordId !== newDiscordId) {
      try {
        if (oldDiscordId) invalidateGuildRevalidationCache(oldDiscordId);
        if (newDiscordId) invalidateGuildRevalidationCache(newDiscordId);
      } catch {
        // Ignore in mocked test environments
      }
      if (newDiscordId) {
        try {
          await supabase
            .from("auction_requests")
            .update({ user_id: newDiscordId, updated_at: new Date().toISOString() })
            .eq("status", "Pending")
            .eq("member_id", existingMember.id);
          if (oldDiscordId) {
            await supabase
              .from("calamity_zone_queue")
              .update({ discord_id: newDiscordId })
              .eq("status", "Queued")
              .eq("discord_id", oldDiscordId);
          }
        } catch {
          // Best-effort cascade across queued subsidiary tables
        }
      }
    }

    const normalized = normalizeMemberRow(rpcResult.member);
    if (sanitizedStats) {
      normalized.stats = sanitizedStats;
    }

    const previousStatus = String(existingMember.status || "Active").trim();
    const nextStatus = String(rpcResult.member?.status || normalized.status || previousStatus).trim();
    const targetDiscordId = newDiscordId || oldDiscordId;
    const resolvedMainClass = rpcResult.member?.main_class || normalized.mainClass;
    let discordRoleSync: any = undefined;

    if (targetDiscordId && previousStatus !== nextStatus) {
      if (previousStatus !== "Active" && nextStatus === "Active") {
        discordRoleSync = await syncMemberReactivationRoles({
          discordId: targetDiscordId,
          ign: normalized.ign,
          mainClass: resolvedMainClass,
          actorIgn: session.ign || "Officer",
        });
      } else if (previousStatus === "Active" && nextStatus !== "Active") {
        discordRoleSync = await syncMemberDeactivationRoles({
          discordId: targetDiscordId,
          ign: normalized.ign,
          actorIgn: session.ign || "Officer",
        });
      }
    }

    return NextResponse.json({
      success: true,
      discordRoleSync,
      member: {
        ...rpcResult.member,
        ...normalized,
        main_class: resolvedMainClass
      }
    });
  } catch (err: any) {
    return NextResponse.json(
      { success: false, error: "Unexpected error during member update." },
      { status: 500 }
    );
  }
}
