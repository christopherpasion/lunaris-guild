import { NextResponse } from "next/server";
import { supabase, supabaseAdmin } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isGodAdminAccount } from "@/src/lib/godadmin";
import { parseOfficialGuildExport, compareExportWithSql, type SqlMemberSnapshot, type ImportResolutions } from "@/src/lib/guild-import";
import { extractClientIp } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import {
  fetchDiscordGuildRolesSafe,
  syncMemberDeactivationRoles,
  syncMemberReactivationRoles,
} from "@/src/lib/member-discord-roles";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured." }, { status: 503 });
    }

    // 1. Authenticate & Require Server-Side Admin Privileges (admin / superadmin / godadmin)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase,
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const actorRole = (validatedSession.user.role || "").toLowerCase();
    const isAuthorizedAdmin =
      ["admin", "superadmin", "godadmin"].includes(actorRole) ||
      isGodAdminAccount(validatedSession.user);

    if (!isAuthorizedAdmin) {
      return NextResponse.json(
        {
          success: false,
          error: "Authoritative bulk-import confirmation requires an authenticated Admin account.",
        },
        { status: 403 }
      );
    }

    // 2. Server-Side Import Write Gate (ENABLE_GUILD_IMPORT_APPLY)
    // Defaults to enabled for authenticated GodAdmin unless explicitly disabled (ENABLE_GUILD_IMPORT_APPLY=false).
    const rawApplyEnv = (process.env.ENABLE_GUILD_IMPORT_APPLY || "").trim().toLowerCase();
    const isApplyEnabled = rawApplyEnv !== "false" && rawApplyEnv !== "0";
    if (!isApplyEnabled) {
      return NextResponse.json(
        {
          success: false,
          code: "REVIEW_ONLY_MODE",
          error: "Guild import application is locked in Review-Only Mode. Server-side mutations are disabled (ENABLE_GUILD_IMPORT_APPLY=false).",
          reviewOnly: true,
        },
        { status: 403 }
      );
    }

    const contentType = req.headers.get("content-type") || "";
    let buffer: Buffer;
    let filename = "import.csv";
    let resolutions: ImportResolutions | undefined;

    if (contentType.includes("multipart/form-data")) {
      const formData = await req.formData();
      const file = formData.get("file") as File | null;
      if (!file) {
        return NextResponse.json({ success: false, error: "Missing uploaded file." }, { status: 400 });
      }
      filename = file.name;
      const arrayBuffer = await file.arrayBuffer();
      buffer = Buffer.from(arrayBuffer);
      const rawRes = formData.get("resolutions");
      if (typeof rawRes === "string") {
        try {
          resolutions = JSON.parse(rawRes);
        } catch {}
      }
    } else {
      const body = await req.json().catch(() => null);
      if (!body || !body.fileData) {
        return NextResponse.json({ success: false, error: "Invalid request payload. Expected fileData base64." }, { status: 400 });
      }
      filename = body.filename || "import.csv";
      buffer = Buffer.from(body.fileData, "base64");
      resolutions = body.resolutions;
    }

    // 2. Parse file and calculate checksum
    const { records, fileInfo } = parseOfficialGuildExport(buffer, filename);

    // 3. Check for Duplicate / Stale Upload (Idempotency)
    const { data: existingAudit } = await supabase
      .from("audit_logs")
      .select("id, created_at, details")
      .eq("action", "OFFICIAL_CSV_IMPORT")
      .contains("details", { file_checksum: fileInfo.checksum })
      .maybeSingle();

    if (existingAudit) {
      return NextResponse.json({
        success: true,
        alreadyImported: true,
        message: `File '${fileInfo.filename}' (SHA: ${fileInfo.checksum.substring(0, 8)}) was already imported on ${existingAudit.created_at}. Zero redundant mutations executed.`,
        fileInfo,
      });
    }

    // 4. Re-read current SQL state
    const callerGuildId = (validatedSession.member as any)?.guild_id || (validatedSession.user as any)?.guildId || "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";
    let membersQuery = supabase
      .from("members")
      .select("id, ign, main_class, role, status, discord_id, discord_name, previous_igns, has_ultimate");
    if (callerGuildId) {
      membersQuery = membersQuery.eq("guild_id", callerGuildId);
    }
    const { data: membersData, error: memErr } = await membersQuery;
    if (memErr) throw memErr;

    const { data: statsData, error: statsErr } = await supabase
      .from("member_stats")
      .select("member_id, stats, source, captured_at")
      .order("captured_at", { ascending: false });

    if (statsErr) throw statsErr;

    const statsMap = new Map<string, any>();
    if (statsData) {
      for (const row of statsData) {
        const st = row.stats || {};
        const existing = statsMap.get(row.member_id);
        if (!existing) {
          statsMap.set(row.member_id, { ...st });
        } else if (!existing.title && typeof st.title === "string" && st.title.trim()) {
          existing.title = st.title.trim();
        }
      }
    }

    const sqlMembers: SqlMemberSnapshot[] = (membersData || []).map((m: any) => {
      const prevStats = statsMap.get(m.id) || {};
      const score = parseFloat(prevStats.gearRating || prevStats.score || "0") || 0;
      const currentTitle = typeof prevStats.title === "string" ? prevStats.title.trim() : "";
      return {
        id: m.id,
        ign: m.ign,
        main_class: m.main_class,
        role: m.role || "DPS",
        status: m.status as "Active" | "Inactive",
        discord_id: m.discord_id,
        discord_name: m.discord_name,
        previous_igns: Array.isArray(m.previous_igns) ? m.previous_igns : [],
        currentGearScore: score,
        currentTitle,
        currentHasUltimate: Boolean(m.has_ultimate ?? prevStats.has_ultimate),
      };
    });

    // 5. Compare export with SQL state and operator resolutions
    const preview = compareExportWithSql(records, sqlMembers, fileInfo, resolutions);

    // 6. Enforce Complete Resolution & Capacity Ceiling
    if (preview.summary.unresolvedCount > 0) {
      return NextResponse.json(
        {
          success: false,
          error: `Cannot confirm import: There are ${preview.summary.unresolvedCount} unresolved identity decisions. All records must have an explicit verified outcome.`,
        },
        { status: 400 }
      );
    }

    if (preview.summary.expectedFinalActiveCount > 150) {
      return NextResponse.json(
        {
          success: false,
          error: `Cannot confirm import: Expected final active members (${preview.summary.expectedFinalActiveCount}) exceeds 150 capacity ceiling.`,
        },
        { status: 409 }
      );
    }

    // 7. Construct & Submit Authoritative Atomic RPC Payload
    const rpcPayload = {
      file_checksum: fileInfo.checksum,
      file_name: fileInfo.filename,
      summary: preview.summary,
      rows: preview.rows,
      resolutions: resolutions || {},
    };

    const adminClient = supabaseAdmin || supabase;
    const actorIgn = validatedSession.user.ign || validatedSession.user.username || "Admin";
    const { data: rpcResult, error: rpcErr } = await adminClient.rpc("apply_guild_import_atomic", {
      p_guild_id: callerGuildId,
      p_import_payload: rpcPayload,
      p_actor_ign: actorIgn,
      p_actor_role: actorRole || "admin",
      p_client_ip: extractClientIp(req),
      p_user_agent: req.headers.get("user-agent") || null,
    });

    if (rpcErr) {
      throw rpcErr;
    }

    const resObj = (rpcResult && typeof rpcResult === "object") ? rpcResult : {};

    // 8. Best-effort symmetric Discord role sync for reactivated (Inactive -> Active) & deactivated (Active -> Inactive) members
    if (!resObj.already_imported) {
      const reactivatedRows = preview.rows.filter(
        (r) =>
          (r.classification === "updated" || r.classification === "returning") &&
          Boolean(r.discordId) &&
          r.diffs.some((d) => d.field === "status" && d.oldValue !== "Active" && d.newValue === "Active")
      );
      const deactivatedRows = preview.rows.filter(
        (r) => r.classification === "missing" && Boolean(r.discordId)
      );

      if (reactivatedRows.length > 0 || deactivatedRows.length > 0) {
        const guildRolesCache = await fetchDiscordGuildRolesSafe();
        for (const r of reactivatedRows) {
          await syncMemberReactivationRoles({
            discordId: r.discordId,
            ign: r.player,
            mainClass: r.normalizedClass,
            actorIgn,
            guildRolesCache,
          });
        }
        for (const r of deactivatedRows) {
          await syncMemberDeactivationRoles({
            discordId: r.discordId,
            ign: r.player,
            actorIgn,
            guildRolesCache,
          });
        }
      }
    }

    const updatedCount = resObj.updated_count ?? resObj.summary?.updatedCount ?? 0;
    const newMembersCount = resObj.new_count ?? resObj.summary?.newCount ?? 0;
    const inactiveCount = resObj.inactive_count ?? resObj.summary?.inactiveCount ?? 0;
    const expectedFinalActiveCount = resObj.final_active_count ?? resObj.summary?.finalActiveCount ?? preview.summary.expectedFinalActiveCount;

    return NextResponse.json({
      success: true,
      fileInfo,
      updatedCount,
      newMembersCount,
      inactiveCount,
      expectedFinalActiveCount,
      pendingSlotCount: resObj.pending_slot_count ?? 0,
      pendingSlotMemberIds: resObj.pending_slot_member_ids ?? [],
      kicmarsResolved: preview.kicmarsResolved,
      message: `Successfully accepted and imported ${fileInfo.filename}: ${updatedCount} updated, ${newMembersCount} new, ${inactiveCount} inactive. Final Active count: ${expectedFinalActiveCount}/150. Downstream Sheets synchronization scheduled.`,
    });
  } catch (err: any) {
    console.error("Guild import confirm error:", err);
    return NextResponse.json(
      { success: false, error: err.message || "Failed to confirm and apply guild export." },
      { status: 500 }
    );
  }
}
