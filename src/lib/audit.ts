import { supabase } from "@/src/lib/supabase";
import { resolveRateLimitClientSource } from "@/src/lib/rate-limit";

export interface LogEventParams {
  category: "AUTH" | "SECURITY" | "ROSTER" | "ATTENDANCE" | "AUCTION" | "MEMBER" | "ADMIN" | "SYSTEM" | "ACTIVITY";
  action: string;
  actorIgn?: string;
  actorRole?: "admin" | "officer" | "member" | "superadmin" | "system" | "unknown";
  targetName?: string;
  guildId?: string;
  details?: Record<string, any>;
  beforeState?: Record<string, any>;
  afterState?: Record<string, any>;
  request?: Request;
  clientIp?: string;
  userAgent?: string;
  mandatory?: boolean;
}

export interface AuditResult {
  success: boolean;
  error?: string;
  id?: string;
}

/**
 * Extracts and verifies client IP address.
 * Under B20-F08, untrusted headers or unverified proxies resolve strictly to "unknown",
 * preventing attackers from forging client IP addresses or spoofing localhost ("127.0.0.1").
 */
export function extractClientIp(req: Request): string {
  const resolved = resolveRateLimitClientSource(req);
  if (resolved.isVerifiedProxyIp && resolved.clientIp) {
    return resolved.clientIp;
  }
  return "unknown";
}

const SENSITIVE_KEY_PATTERN = /(?:password|token|otp|secret|authorization|cookie|session|credential|hash|private_?key)/i;

/**
 * Recursively redacts sensitive authentication credentials, tokens, and passwords
 * from audit log payloads before database persistence (B20-F08).
 */
export function sanitizeAuditData<T>(data: T): T {
  if (data === null || data === undefined) return data;
  if (typeof data === "string") return data;
  if (Array.isArray(data)) {
    return data.map((item) => sanitizeAuditData(item)) as unknown as T;
  }
  if (typeof data === "object") {
    const sanitized: Record<string, any> = {};
    for (const [key, val] of Object.entries(data as Record<string, any>)) {
      if (SENSITIVE_KEY_PATTERN.test(key)) {
        sanitized[key] = "[REDACTED]";
      } else if (typeof val === "object" && val !== null) {
        sanitized[key] = sanitizeAuditData(val);
      } else {
        sanitized[key] = val;
      }
    }
    return sanitized as T;
  }
  return data;
}

/**
 * Logs an authoritative audit event to public.audit_logs.
 * - Observable return contract: returns { success: boolean, error?: string, id?: string }.
 * - Distinguishes mandatory security evidence vs optional telemetry (B20-F08).
 * - Enforces server-authoritative timestamps (preventing client timestamp forgery).
 * - Scrubs sensitive tokens/passwords.
 */
export async function logAuditEvent(params: LogEventParams): Promise<AuditResult> {
  try {
    if (!supabase) {
      const msg = "Supabase client unavailable";
      if (params.mandatory) {
        console.error(`[CRITICAL AUDIT FAILURE] Mandatory security audit event '${params.action}' failed: ${msg}`);
      } else {
        console.warn(`[Audit] Supabase client unavailable, skipping optional audit log '${params.action}'.`);
      }
      return { success: false, error: msg };
    }

    const clientIp =
      params.clientIp ||
      (params.request ? extractClientIp(params.request) : "unknown");

    const userAgent =
      params.userAgent ||
      (params.request ? params.request.headers.get("user-agent") || undefined : undefined);

    const sanitizedDetails = sanitizeAuditData(params.details || {});
    const sanitizedBefore = sanitizeAuditData(params.beforeState || null);
    const sanitizedAfter = sanitizeAuditData(params.afterState || null);

    const payload: Record<string, any> = {
      category: params.category,
      action: params.action,
      entity_type: params.category.toLowerCase(),
      actor_ign: params.actorIgn || "System",
      actor_role: params.actorRole || "member",
      target_name: params.targetName || null,
      client_ip: clientIp,
      user_agent: userAgent ? userAgent.substring(0, 500) : null,
      details: sanitizedDetails,
      before_state: sanitizedBefore,
      after_state: sanitizedAfter,
      created_at: new Date().toISOString()
    };

    if (params.guildId) {
      payload.guild_id = params.guildId;
    }

    const query = supabase.from("audit_logs").insert(payload);
    const insertResult =
      typeof (query as any).select === "function"
        ? await (query as any).select("id").maybeSingle()
        : await query;
    const { data, error } = insertResult || {};
    if (error) {
      if (params.mandatory) {
        console.error(`[CRITICAL AUDIT FAILURE] Mandatory security audit event '${params.action}' failed: ${error.message}`);
      } else {
        console.error(`[Audit] Failed to insert audit log entry for '${params.action}':`, error.message);
      }
      return { success: false, error: error.message };
    }

    return { success: true, id: data?.id };
  } catch (err: any) {
    const errStr = err?.message || String(err);
    if (params.mandatory) {
      console.error(`[CRITICAL AUDIT FAILURE] Logger exception during mandatory audit for '${params.action}':`, errStr);
    } else {
      console.error(`[Audit] Background logger exception for '${params.action}':`, errStr);
    }
    return { success: false, error: errStr };
  }
}
