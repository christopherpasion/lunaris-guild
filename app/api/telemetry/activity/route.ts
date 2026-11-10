import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isOptionalString, isPlainObject, parseJsonObjectBody } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import { extractClientIp } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";

export const dynamic = "force-dynamic";

// Strict allowlist of authorized client UI activities (B15-F16)
const ALLOWED_ACTIVITY_ACTIONS = new Set([
  "VIEW_ROSTER",
  "VIEW_ATTENDANCE",
  "VIEW_AUCTION_QUEUE",
  "EXPORT_ROSTER_IMAGE",
  "COPY_DISCORD_ROSTER",
  "FILTER_ATTENDANCE",
  "CHANGE_THEME",
  "NAVIGATE_TAB",
  "FILTER_ROSTER",
  "SORT_ROSTER",
  "SWITCH_WAR_MODE",
  "PORTAL_SUBTAB_VIEW",
  "PORTAL_STAT_TAB_VIEW",
  "PORTAL_PROOF_MODAL_OPEN",
  "PORTAL_LOA_MODAL_OPEN",
  "PORTAL_LOA_SUBMITTED",
  "PORTAL_AUCTION_REQUEST_MODAL_OPEN",
  "PORTAL_AUCTION_REQUEST",
  "PORTAL_AUCTION_CANCEL",
  "PORTAL_STAT_SAVED",
  "PORTAL_PROOF_SCANNED",
  "PORTAL_PROOF_BATCH_SCANNED",
  "OPEN_JOB_QUEUE",
  "SELECT_ATTENDANCE_EVENT",
  "VIEW_MEMBER_DETAILS"
]);

// Sensitive action prefixes that must NEVER be injected via the public telemetry endpoint (B15-F16)
const FORBIDDEN_SECURITY_PREFIXES = [
  "LOGIN_",
  "AUTH_",
  "SECURITY_",
  "ADMIN_",
  "SESSION_",
  "PASSWORD_",
  "ROLE_",
  "TOKEN_",
  "PRIVILEGE_"
];

// Cosmetic actions filtered out before inserting to public.audit_logs to prevent bloating
const COSMETIC_ACTIONS = new Set([
  "NAVIGATE_TAB",
  "FILTER_ROSTER",
  "SORT_ROSTER",
  "SWITCH_WAR_MODE",
  "PORTAL_SUBTAB_VIEW",
  "PORTAL_STAT_TAB_VIEW",
  "PORTAL_PROOF_MODAL_OPEN",
  "PORTAL_LOA_MODAL_OPEN",
  "PORTAL_LOA_SUBMITTED",
  "PORTAL_AUCTION_REQUEST_MODAL_OPEN",
  "PORTAL_AUCTION_REQUEST",
  "PORTAL_AUCTION_CANCEL",
  "PORTAL_STAT_SAVED",
  "PORTAL_PROOF_SCANNED",
  "PORTAL_PROOF_BATCH_SCANNED",
  "OPEN_JOB_QUEUE",
  "SELECT_ATTENDANCE_EVENT",
  "VIEW_MEMBER_DETAILS"
]);

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "The service is unavailable. Try again later." }, { status: 503 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(req);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "telemetry_post_user",
          discriminator: `user:${sessionUser.id || sessionUser.discordId || "anon"}`,
          maxAttempts: 30,
          windowSeconds: 600,
          blockSeconds: 600
        },
        {
          scope: "telemetry_post_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 60,
          windowSeconds: 600,
          blockSeconds: 600
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(rateLimit);
      }
    }

    const parsedBody = await parseJsonObjectBody(req, { maxBytes: 65536 });
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    if (!Array.isArray(body.events)) {
      return NextResponse.json({ success: false, error: "Invalid telemetry events array" }, { status: 400 });
    }
    const events = body.events;
    if (events.length === 0) {
      return NextResponse.json({ success: true, count: 0 });
    }

    // Limit to max 25 events per batch to prevent payload abuse
    const boundedEvents = events.slice(0, 25);
    const clientIp = extractClientIp(req);
    const userAgent = req.headers.get("user-agent") || undefined;
    const nowIso = new Date().toISOString();
    const SENSITIVE_DETAIL_KEYS = new Set(["password", "otp", "token", "secret", "client_ip", "ip", "clientip"]);

    const validatedRows: Array<{
      guild_id: string | null;
      category: string;
      action: string;
      entity_type: string;
      actor_ign: string;
      actor_role: string;
      target_name: string | null;
      client_ip: string | null;
      user_agent: string | null;
      details: Record<string, any>;
      created_at: string;
    }> = [];

    for (const ev of boundedEvents) {
      if (
        !isPlainObject(ev) ||
        typeof ev.action !== "string" ||
        !ev.action.trim() ||
        !isOptionalString(ev.target, { maxLength: 256 }) ||
        (ev.details !== undefined && ev.details !== null && !isPlainObject(ev.details))
      ) {
        return NextResponse.json({ success: false, error: "Invalid telemetry event item" }, { status: 400 });
      }

      const rawAction = ev.action.trim();
      const actionUpper = rawAction.toUpperCase();

      // STRICT SECURITY: Reject any attempts to inject security/admin/auth telemetry (B15-F16)
      if (FORBIDDEN_SECURITY_PREFIXES.some((prefix) => actionUpper.startsWith(prefix))) {
        return NextResponse.json(
          { success: false, error: `Unauthorized security action in telemetry: ${rawAction}` },
          { status: 400 }
        );
      }

      // Enforce strict allowlist of supported client UI actions
      if (!ALLOWED_ACTIVITY_ACTIONS.has(actionUpper)) {
        return NextResponse.json(
          { success: false, error: `Invalid or unapproved activity action: ${rawAction}` },
          { status: 400 }
        );
      }

      // STRICT SECURITY: Bounded & sanitized details to prevent JSONB bloat and secret injection
      const rawDetails = typeof ev.details === "object" && ev.details !== null ? ev.details : {};
      const details: Record<string, any> = {};
      let keyCount = 0;
      for (const [k, v] of Object.entries(rawDetails)) {
        if (keyCount >= 15) break;
        if (SENSITIVE_DETAIL_KEYS.has(k.toLowerCase())) continue;
        if (typeof v === "string") {
          details[k] = v.substring(0, 500);
        } else if (typeof v === "number" || typeof v === "boolean" || v === null) {
          details[k] = v;
        } else if (typeof v === "object") {
          try {
            const serialized = JSON.stringify(v);
            if (serialized.length <= 1000) {
              details[k] = JSON.parse(serialized);
            }
          } catch {}
        }
        keyCount++;
      }

      // Client-supplied timestamp retained only in details for latency auditing
      if (ev.timestamp && keyCount < 15) {
        details.client_reported_timestamp = String(ev.timestamp).substring(0, 50);
      }

      validatedRows.push({
        guild_id: (validatedSession.member as any)?.guild_id || (sessionUser as any).guildId || null,
        category: "ACTIVITY",
        action: actionUpper,
        entity_type: "activity",
        actor_ign: sessionUser.ign || "Guest",
        actor_role: sessionUser.role || "unknown",
        target_name: ev.target ? String(ev.target).substring(0, 100) : null,
        client_ip: clientIp || null,
        user_agent: userAgent ? userAgent.substring(0, 500) : null,
        details,
        created_at: nowIso
      });
    }

    // Filter out high-frequency cosmetic UI clicks to preserve audit_logs performance
    const meaningfulEvents = validatedRows.filter(
      (row) => !COSMETIC_ACTIONS.has(row.action)
    );

    if (meaningfulEvents.length === 0) {
      return NextResponse.json({ success: true, count: 0, notice: "No activity recorded." });
    }

    const { error } = await supabase.from("audit_logs").insert(meaningfulEvents);
    if (error) {
      console.warn("[Telemetry] Batch insert error:", error.message);
      return NextResponse.json({ success: false, error: "Failed to record telemetry" }, { status: 500 });
    }

    return NextResponse.json({ success: true, count: meaningfulEvents.length });
  } catch (err: any) {
    console.error("[Telemetry] Activity ingestion error:", err);
    return NextResponse.json({ success: false, error: "Failed to record telemetry" }, { status: 500 });
  }
}
