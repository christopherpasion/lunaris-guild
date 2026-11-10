import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern, isExactCaseInsensitiveMatch } from "@/src/lib/auth-policy";
import { isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { extractClientIp } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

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

    // Authenticate & Live-Revalidate Admin / Officer Privileges (B01-F02)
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
    const { memberId, ign } = body;

    if (
      !isOptionalString(memberId, { maxLength: 64 }) ||
      !isOptionalString(ign, { maxLength: 64 }) ||
      (!memberId && !ign)
    ) {
      return NextResponse.json({ success: false, error: "Member identifier (UUID or IGN) required" }, { status: 400 });
    }

    const isUuid = (val: string) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(val);

    // 1. Locate member record (preferring UUID memberId, escaping % / _ / \ on IGN fallback, scoped to caller guild if known)
    let findQuery = supabase.from("members").select("id, ign, main_class, rank, guild_id");
    if (callerGuildId) {
      findQuery = findQuery.eq("guild_id", callerGuildId);
    }
    const LookupByUuid = Boolean(typeof memberId === "string" && isUuid(memberId.trim()));
    if (LookupByUuid && typeof memberId === "string") {
      findQuery = findQuery.eq("id", memberId.trim());
    } else if (ign && typeof ign === "string" && ign.trim()) {
      findQuery = findQuery.ilike("ign", escapeIlikePattern(ign.trim())).limit(2);
    } else {
      return NextResponse.json({ success: false, error: "Valid member UUID or IGN required" }, { status: 400 });
    }

    const { data: memberRecord, error: findError } = await findQuery.maybeSingle();

    if (findError) {
      if (findError.code === "PGRST116") {
        return NextResponse.json(
          { success: false, error: "Ambiguous member match: multiple records matched this IGN. Please specify memberId UUID." },
          { status: 409 }
        );
      }
      console.warn("Error finding member to delete:", findError);
      return NextResponse.json({ success: false, error: "Failed to locate member record." }, { status: 500 });
    }

    if (
      !memberRecord ||
      (!LookupByUuid && ign && !isExactCaseInsensitiveMatch(memberRecord.ign, ign.trim()))
    ) {
      return NextResponse.json({ success: false, error: `Member ${ign || memberId} not found in database.` }, { status: 404 });
    }

    // Explicit cross-guild isolation check
    if (callerGuildId && memberRecord.guild_id && memberRecord.guild_id !== callerGuildId) {
      return NextResponse.json({ success: false, error: "Forbidden: Cross-guild member deletion denied." }, { status: 403 });
    }

    const targetId = memberRecord.id;
    const targetIgn = memberRecord.ign;
    const targetGuildId = callerGuildId || memberRecord.guild_id;

    // 2. Atomically delete member, vacate assigned roster slots, and record audit log via RPC (B13-F02, B13-F06)
    const clientIp = extractClientIp(req);
    const userAgent = req.headers.get("user-agent") || undefined;

    const { data: rpcResult, error: rpcError } = await supabase.rpc("delete_member_atomic", {
      p_member_id: targetId,
      p_guild_id: targetGuildId,
      p_actor_ign: session.ign || "Admin",
      p_actor_role: session.role || "admin",
      p_client_ip: clientIp || null,
      p_user_agent: userAgent || null
    });

    if (rpcError) {
      console.error("Failed to delete member atomically via RPC:", rpcError);
      return NextResponse.json(
        { success: false, error: "Atomic member deletion failed." },
        { status: 500 }
      );
    }

    if (!rpcResult || !rpcResult.success) {
      const errCode = rpcResult?.code;
      const status = errCode === "NOT_FOUND" ? 404 : 400;
      return NextResponse.json(
        { success: false, error: rpcResult?.error || "Member deletion failed" },
        { status }
      );
    }

    return NextResponse.json({
      success: true,
      message: `Member ${targetIgn} was permanently deleted.`,
      deletedMemberId: targetId,
      deletedIgn: targetIgn,
      clearedSlotsCount: rpcResult.clearedSlotsCount || 0
    });
  } catch (err: any) {
    console.error("Unexpected error in member deletion API:", err);
    return NextResponse.json({ success: false, error: "Failed to delete member" }, { status: 500 });
  }
}
