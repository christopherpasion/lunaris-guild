import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isNonEmptyString, isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { extractClientIp } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { getClassBuildType, getClassRole } from "@/src/lib/class-names";
import { normalizeMemberRow } from "@/src/lib/members";
import type { ClassName, RoleName } from "@/src/types";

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

    // 1. Authenticate & Live-Revalidate Admin Privileges (B01-F02)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const session = validatedSession.user;
    const rawCallerGuildId = (validatedSession.member as any)?.guild_id || (session as any).guildId;
    const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    const callerGuildId =
      typeof rawCallerGuildId === "string" && UUID_REGEX.test(rawCallerGuildId.trim())
        ? rawCallerGuildId.trim()
        : null;

    if (!callerGuildId) {
      return NextResponse.json(
        { success: false, error: "Officer session missing verified guild scope" },
        { status: 403 }
      );
    }

    // 2. Validate Request Body
    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const {
      ign,
      mainClass,
      rank = "Member",
      status = "Active",
      mainTeamAssignment = "Bench",
      discord,
      discordId,
      notes = ""
    } = body;

    if (!isNonEmptyString(ign, { maxLength: 64 })) {
      return NextResponse.json(
        { success: false, error: "Valid In-Game Name (IGN) is required." },
        { status: 400 }
      );
    }
    if (!isNonEmptyString(mainClass, { maxLength: 64 })) {
      return NextResponse.json(
        { success: false, error: "Valid Main Class is required." },
        { status: 400 }
      );
    }
    if (
      !isOptionalString(rank, { maxLength: 32 }) ||
      !isOptionalString(status, { maxLength: 32 }) ||
      !isOptionalString(mainTeamAssignment, { maxLength: 64 }) ||
      !isOptionalString(discord, { maxLength: 64 }) ||
      !isOptionalString(discordId, { maxLength: 64 }) ||
      !isOptionalString(notes, { maxLength: 1000 })
    ) {
      return NextResponse.json(
        { success: false, error: "Malformed member attributes provided." },
        { status: 400 }
      );
    }

    const cleanIgn = ign.trim();
    const cleanClass = mainClass.trim() as ClassName;
    const cleanDiscord = typeof discord === "string" ? discord.trim() : null;
    const cleanDiscordId = typeof discordId === "string" ? discordId.trim() : null;
    const cleanNotes = typeof notes === "string" ? notes.trim() : "";

    // 3. Derive canonical class attributes
    const buildType = getClassBuildType(cleanClass) || "General";
    const role: RoleName = getClassRole(cleanClass) || "DPS";
    const clientIp = extractClientIp(req);
    const userAgent = req.headers.get("user-agent") || null;

    // 4. ATOMIC MEMBER CREATION VIA RPC (B18-F01)
    // Executes pg_advisory_xact_lock, case-insensitive duplicate check, 150-Active capacity check,
    // member row insert, and mandatory audit logging within a single PostgreSQL transaction boundary.
    // Zero unsafe count-then-insert fallback; zero compensating deletes.
    if (typeof (supabase as any).rpc !== "function") {
      return NextResponse.json(
        {
          success: false,
          error: "Member creation service is temporarily unavailable. Try again later."
        },
        { status: 503 }
      );
    }

    const { data: rpcResult, error: rpcError } = await supabase.rpc("create_member_atomic", {
      p_guild_id: callerGuildId,
      p_ign: cleanIgn,
      p_main_class: cleanClass,
      p_build_type: buildType,
      p_role: role,
      p_rank: rank || "Member",
      p_status: status || "Active",
      p_main_team_assignment: mainTeamAssignment || "Bench",
      p_discord_name: cleanDiscord,
      p_discord_id: cleanDiscordId,
      p_notes: cleanNotes,
      p_actor_ign: session.ign || "Officer",
      p_actor_role: session.role || "officer",
      p_client_ip: clientIp,
      p_user_agent: userAgent
    });

    if (rpcError) {
      // If Migration 14 is not deployed in database, fail closed with 503 rather than using unsafe count-then-insert
      if (rpcError.code === "PGRST202" || rpcError.message?.includes("function") && rpcError.message?.includes("does not exist")) {
        return NextResponse.json(
          {
            success: false,
            error: "Atomic member creation unavailable: Migration 14 (create_member_atomic) is not deployed on database."
          },
          { status: 503 }
        );
      }
      return NextResponse.json(
        { success: false, error: "Failed to execute atomic member creation." },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json(
        { success: false, error: "Invalid response from create_member_atomic RPC." },
        { status: 500 }
      );
    }

    if (!rpcResult.success) {
      const code = rpcResult.code;
      const statusMap: Record<string, number> = {
        CAPACITY_REACHED: 409,
        DUPLICATE_IGN: 409,
        INVALID_GUILD: 400,
        INVALID_IGN: 400,
        INVALID_CLASS: 400,
        GUILD_NOT_FOUND: 404
      };
      const statusCode = (code && statusMap[code]) || 400;
      return NextResponse.json(
        { success: false, error: rpcResult.error || "Member creation failed." },
        { status: statusCode }
      );
    }

    const normalizedMember = normalizeMemberRow(rpcResult.member);

    return NextResponse.json({
      success: true,
      member: {
        ...rpcResult.member,
        ...normalizedMember,
        main_class: rpcResult.member?.main_class || normalizedMember.mainClass
      }
    });
  } catch (err: any) {
    return NextResponse.json(
      { success: false, error: "Unexpected error during member creation." },
      { status: 500 }
    );
  }
}
