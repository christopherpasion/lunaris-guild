import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { hasConflictingDiscordId, isExactCaseInsensitiveMatch } from "@/src/lib/auth-policy";
import { isNonEmptyString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const user = validatedSession.user;
    if (!user.ign) {
      return NextResponse.json({ success: false, error: "Invalid session" }, { status: 401 });
    }

    if (process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "member_auction_cancel_user",
          discriminator: `user:${user.id || user.discordId || user.ign}`,
          maxAttempts: 20,
          windowSeconds: 600,
          blockSeconds: 600
        },
        {
          scope: "member_auction_cancel_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 40,
          windowSeconds: 600,
          blockSeconds: 600
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many auction cancellation requests. Please wait before retrying."
        );
      }
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const { requestId: rawRequestId } = parsedBody.data;

    if (!isNonEmptyString(rawRequestId, { maxLength: 128 })) {
      return NextResponse.json({ success: false, error: "Missing requestId" }, { status: 400 });
    }
    const requestId = rawRequestId.trim();
    const isAdmin = user.role === "admin" || user.role === "superadmin";
    const nowIso = new Date().toISOString();

    // 1. First, check existence and ownership (read with guild/membership validation)
    const { data: reqRow, error: findErr } = await supabase
      .from("auction_requests")
      .select("request_id, member_id, user_id, ign, canonical_item, status")
      .eq("request_id", requestId)
      .limit(1)
      .maybeSingle();

    if (findErr) {
      console.error("Auction lookup error:", findErr);
      return NextResponse.json({ success: false, error: "Unable to locate auction request" }, { status: 500 });
    }

    if (!reqRow) {
      return NextResponse.json({ success: false, error: "Auction request not found." }, { status: 404 });
    }

    const sessionMemberId = (validatedSession.member as any)?.id || null;
    const reqMemberId = reqRow.member_id || null;
    const reqUserId = reqRow.user_id !== null && reqRow.user_id !== undefined ? String(reqRow.user_id).trim() : "";
    const sessionDiscordId = typeof user.discordId === "string" ? user.discordId.trim() : "";
    const hasDiscordConflict = hasConflictingDiscordId(reqUserId, sessionDiscordId);
    const ignMatches = isExactCaseInsensitiveMatch(reqRow.ign, user.ign);
    const discordMatches = Boolean(reqUserId && sessionDiscordId && reqUserId === sessionDiscordId);
    const memberIdMatches = Boolean(reqMemberId && sessionMemberId && reqMemberId === sessionMemberId);

    if (!isAdmin && (hasDiscordConflict || (!memberIdMatches && !discordMatches && !ignMatches))) {
      return NextResponse.json({ success: false, error: "Forbidden: You cannot cancel another member's bid." }, { status: 403 });
    }

    // 2. Reject already non-Pending requests immediately (B14-F01)
    if (reqRow.status !== "Pending") {
      return NextResponse.json(
        {
          success: false,
          error: `Cannot cancel: Request is already ${reqRow.status.toLowerCase()} and cannot be cancelled.`
        },
        { status: 409 }
      );
    }

    // 3. ATOMIC MUTATION: Conditioned strictly on status = 'Pending' (B14-F01)
    // Enforce dedicated RPC with FOR UPDATE row lock (Migration 10)
    if (typeof supabase.rpc !== "function") {
      return NextResponse.json({ success: false, error: "Database RPC unavailable" }, { status: 503 });
    }

    const { data: rpcResult, error: rpcError } = await supabase.rpc("cancel_auction_request_atomic", {
      p_request_id: requestId,
      p_actor_ign: user.ign,
      p_is_admin: isAdmin
    });

    if (rpcError) {
      console.error("Cancel auction request RPC error:", rpcError);
      return NextResponse.json(
        { success: false, error: rpcError.message || "Failed to cancel auction request" },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json({ success: false, error: "Invalid RPC response" }, { status: 500 });
    }

    if (!rpcResult.success) {
      const code = rpcResult.code;
      const status = code === "NOT_FOUND" ? 404 : code === "FORBIDDEN" ? 403 : code === "CONFLICT" ? 409 : 400;
      return NextResponse.json({ success: false, error: rpcResult.error }, { status });
    }

    return NextResponse.json({
      success: true,
      message: `Cancelled request for ${reqRow.canonical_item}`
    });
  } catch (err: any) {
    console.error("Cancel auction bid error:", err);
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to cancel request" },
      { status: 500 }
    );
  }
}
