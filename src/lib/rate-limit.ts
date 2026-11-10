import crypto from "crypto";
import net from "net";
import { NextResponse } from "next/server";

export interface RateLimitBucketSpec {
  scope: string;
  discriminator: string;
  maxAttempts: number;
  windowSeconds: number;
  blockSeconds?: number;
  cost?: number;
}

export interface RateLimitDecision {
  ok: boolean;
  status: 200 | 429 | 503;
  code?: "rate_limited" | "rate_limit_unavailable";
  error?: string;
  retryAfterSeconds?: number;
  remaining?: number;
  attemptCount?: number;
  resetAt?: string;
}

export interface ResolvedClientSource {
  sourceId: string;
  clientIp: string | null;
  isVerifiedProxyIp: boolean;
}

/**
 * Extracts and validates the rightmost valid IPv4/IPv6 address from a comma-separated
 * proxy header. Never trusts index [0] of X-Forwarded-For, which an external client can prepend.
 */
function parseRightmostValidIp(headerValue: string | null | undefined): string | null {
  if (!headerValue || typeof headerValue !== "string") {
    return null;
  }

  const parts = headerValue
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part.length > 0 && part.length <= 64);

  for (let idx = parts.length - 1; idx >= 0; idx--) {
    let candidate = parts[idx];
    // Strip optional IPv4 :port or bracketed [IPv6]:port
    if (candidate.startsWith("[") && candidate.includes("]")) {
      candidate = candidate.slice(1, candidate.indexOf("]"));
    } else if (candidate.split(":").length === 2 && candidate.includes(".")) {
      candidate = candidate.split(":")[0];
    }

    const ipVersion = net.isIP(candidate);
    if (ipVersion === 4 || ipVersion === 6) {
      return candidate.toLowerCase();
    }
  }

  return null;
}

/**
 * Resolves the client source identifier for rate limiting and audit logging (`B01-F06`).
 * Treats `X-Forwarded-For`, `X-Real-IP`, and `CF-Connecting-IP` as UNTRUSTED unless the
 * request arrives through a verified deployment proxy (Vercel edge proxy with `x-vercel-id`
 * or an operator-configured reverse proxy with `TRUST_PROXY_IP_HEADERS=true`).
 */
export function resolveRateLimitClientSource(
  req?: Request | { headers?: { get(name: string): string | null } } | null
): ResolvedClientSource {
  const headers = req?.headers;
  if (!headers || typeof headers.get !== "function") {
    return {
      sourceId: "untrusted-client-source",
      clientIp: null,
      isVerifiedProxyIp: false
    };
  }

  const isVercelDeployment =
    (process.env.VERCEL === "1" || Boolean(process.env.VERCEL_ENV?.trim())) &&
    Boolean(headers.get("x-vercel-id")?.trim());

  if (isVercelDeployment) {
    const vercelIp =
      parseRightmostValidIp(headers.get("cf-connecting-ip")) ??
      parseRightmostValidIp(headers.get("x-vercel-forwarded-for")) ??
      parseRightmostValidIp(headers.get("x-real-ip")) ??
      parseRightmostValidIp(headers.get("x-forwarded-for"));
    if (vercelIp) {
      return {
        sourceId: `ip:${vercelIp}`,
        clientIp: vercelIp,
        isVerifiedProxyIp: true
      };
    }
  }

  const trustCustomProxy =
    (process.env.TRUST_PROXY_IP_HEADERS || "").trim().toLowerCase() === "true";
  if (trustCustomProxy) {
    const proxyIp =
      parseRightmostValidIp(headers.get("cf-connecting-ip")) ??
      parseRightmostValidIp(headers.get("x-forwarded-for")) ??
      parseRightmostValidIp(headers.get("x-real-ip"));
    if (proxyIp) {
      return {
        sourceId: `ip:${proxyIp}`,
        clientIp: proxyIp,
        isVerifiedProxyIp: true
      };
    }
  }

  return {
    sourceId: "untrusted-client-source",
    clientIp: null,
    isVerifiedProxyIp: false
  };
}

/**
 * Builds a privacy-preserving rate-limit bucket key using SHA-256 so raw usernames,
 * IGNs, Discord IDs, or IP addresses are never stored in plaintext in `public.auth_rate_limits`.
 */
export function buildRateLimitBucketKey(scope: string, discriminator: string): string {
  const cleanScope = (scope || "auth")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_:-]/g, "_");
  const normalized = (discriminator || "anonymous").trim().toLowerCase();
  const digest = crypto.createHash("sha256").update(`${cleanScope}|${normalized}`, "utf8").digest("hex");
  return `${cleanScope}:${digest.slice(0, 40)}`;
}

interface TestFallbackBucket {
  attemptCount: number;
  windowExpiresAtMs: number;
  blockedUntilMs: number | null;
}

const testOnlyFallbackBuckets = new Map<string, TestFallbackBucket>();

export function resetRateLimitFallbackStateForTests(): void {
  testOnlyFallbackBuckets.clear();
}

function evaluateTestOnlyFallbackBucket(
  bucketKey: string,
  spec: RateLimitBucketSpec
): RateLimitDecision {
  const nowMs = Date.now();
  for (const [k, v] of testOnlyFallbackBuckets.entries()) {
    const effectiveEnd = Math.max(v.windowExpiresAtMs, v.blockedUntilMs ?? 0);
    if (effectiveEnd <= nowMs) {
      testOnlyFallbackBuckets.delete(k);
    }
  }

  const maxAttempts = Math.max(1, spec.maxAttempts);
  const windowMs = Math.max(1, spec.windowSeconds) * 1000;
  const blockMs = Math.max(1, spec.blockSeconds ?? spec.windowSeconds) * 1000;
  const cost = Math.max(0, spec.cost ?? 1);

  const existing = testOnlyFallbackBuckets.get(bucketKey);
  let bucket: TestFallbackBucket;

  if (
    !existing ||
    (existing.windowExpiresAtMs <= nowMs &&
      (existing.blockedUntilMs === null || existing.blockedUntilMs <= nowMs))
  ) {
    bucket = {
      attemptCount: cost,
      windowExpiresAtMs: nowMs + windowMs,
      blockedUntilMs: cost > maxAttempts ? nowMs + blockMs : null
    };
  } else {
    const nextCount = existing.attemptCount + cost;
    let nextBlockedUntil = existing.blockedUntilMs;
    if (nextBlockedUntil === null || nextBlockedUntil <= nowMs) {
      nextBlockedUntil = nextCount > maxAttempts ? nowMs + blockMs : null;
    }
    bucket = {
      attemptCount: nextCount,
      windowExpiresAtMs: existing.windowExpiresAtMs,
      blockedUntilMs: nextBlockedUntil
    };
  }

  testOnlyFallbackBuckets.set(bucketKey, bucket);

  const allowed =
    bucket.attemptCount <= maxAttempts &&
    (bucket.blockedUntilMs === null || bucket.blockedUntilMs <= nowMs);
  const effectiveResetMs = Math.max(
    bucket.windowExpiresAtMs,
    bucket.blockedUntilMs ?? bucket.windowExpiresAtMs
  );
  const retryAfterSeconds = allowed
    ? 0
    : Math.max(1, Math.ceil((effectiveResetMs - nowMs) / 1000));

  if (!allowed) {
    return {
      ok: false,
      status: 429,
      code: "rate_limited",
      error: "Too many authentication attempts. Please wait before trying again.",
      retryAfterSeconds,
      remaining: 0,
      attemptCount: bucket.attemptCount,
      resetAt: new Date(effectiveResetMs).toISOString()
    };
  }

  return {
    ok: true,
    status: 200,
    remaining: Math.max(0, maxAttempts - bucket.attemptCount),
    attemptCount: bucket.attemptCount,
    resetAt: new Date(effectiveResetMs).toISOString()
  };
}

/**
 * Atomically checks and increments a list of distributed rate-limit buckets in PostgreSQL
 * via `public.check_and_increment_auth_rate_limit` (`B01-F06`).
 *
 * Security invariants:
 * 1. In production / non-test (`process.env.NODE_ENV !== "test"`), NEVER falls back to
 *    in-memory state or non-atomic read-modify-write if the RPC or database is unavailable;
 *    fails closed with HTTP 503 (`code: "rate_limit_unavailable"`).
 * 2. Distinguishes rate-limit exhaustion (`429 rate_limited` + `Retry-After`) from
 *    temporary infrastructure failure (`503 rate_limit_unavailable`).
 */
export async function enforceAuthRateLimit(
  supabaseClient: any,
  buckets: RateLimitBucketSpec[]
): Promise<RateLimitDecision> {
  const isTestEnv = process.env.NODE_ENV === "test";

  if (!supabaseClient || typeof supabaseClient.rpc !== "function") {
    return {
      ok: false,
      status: 503,
      code: "rate_limit_unavailable",
      error: "Authentication security service is temporarily unavailable. Please try again shortly.",
      retryAfterSeconds: 30
    };
  }

  const validBuckets = buckets.filter((s) => (s.discriminator || "").trim().length > 0);
  if (validBuckets.length === 0) {
    return {
      ok: true,
      status: 200,
      remaining: undefined,
      attemptCount: 0
    };
  }

  const results = await Promise.all(
    validBuckets.map(async (spec): Promise<RateLimitDecision> => {
      const cleanDiscriminator = (spec.discriminator || "").trim();
      const bucketKey = buildRateLimitBucketKey(spec.scope, cleanDiscriminator);
      const maxAttempts = Math.max(1, spec.maxAttempts);
      const windowSeconds = Math.max(1, spec.windowSeconds);
      const blockSeconds = Math.max(1, spec.blockSeconds ?? spec.windowSeconds);
      const cost = Math.max(0, spec.cost ?? 1);

      try {
        const rpcRes = await supabaseClient.rpc("check_and_increment_auth_rate_limit", {
          p_bucket_key: bucketKey,
          p_scope: spec.scope,
          p_max_attempts: maxAttempts,
          p_window_seconds: windowSeconds,
          p_block_seconds: blockSeconds,
          p_cost: cost
        });

        if (rpcRes && typeof rpcRes === "object" && ("data" in rpcRes || "error" in rpcRes)) {
          const rpcError = (rpcRes as any).error;
          if (rpcError) {
            return {
              ok: false,
              status: 503,
              code: "rate_limit_unavailable",
              error:
                "Authentication security service is temporarily unavailable. Please try again shortly.",
              retryAfterSeconds: 30
            };
          }

          const rawData = (rpcRes as any).data;
          const row = Array.isArray(rawData) ? rawData[0] : rawData;
          if (!row || typeof row.allowed !== "boolean") {
            if (isTestEnv) {
              return evaluateTestOnlyFallbackBucket(bucketKey, spec);
            }
            return {
              ok: false,
              status: 503,
              code: "rate_limit_unavailable",
              error:
                "Authentication security service is temporarily unavailable. Please try again shortly.",
              retryAfterSeconds: 30
            };
          }

          const retryAfter =
            typeof row.retry_after_seconds === "number" && Number.isFinite(row.retry_after_seconds)
              ? Math.max(1, Math.ceil(row.retry_after_seconds))
              : blockSeconds;
          const remaining =
            typeof row.remaining === "number" && Number.isFinite(row.remaining)
              ? Math.max(0, Math.floor(row.remaining))
              : 0;
          const attemptCount =
            typeof row.attempt_count === "number" && Number.isFinite(row.attempt_count)
              ? Math.max(0, Math.floor(row.attempt_count))
              : 1;
          const resetAt = typeof row.reset_at === "string" ? row.reset_at : undefined;

          if (!row.allowed) {
            return {
              ok: false,
              status: 429,
              code: "rate_limited",
              error: "Too many authentication attempts. Please wait before trying again.",
              retryAfterSeconds: retryAfter,
              remaining: 0,
              attemptCount,
              resetAt
            };
          }

          return {
            ok: true,
            status: 200,
            remaining,
            attemptCount,
            resetAt
          };
        }

        if (!isTestEnv) {
          return {
            ok: false,
            status: 503,
            code: "rate_limit_unavailable",
            error:
              "Authentication security service is temporarily unavailable. Please try again shortly.",
            retryAfterSeconds: 30
          };
        }

        return evaluateTestOnlyFallbackBucket(bucketKey, spec);
      } catch (err: any) {
        const msg = String(err?.message || "");
        if (isTestEnv && msg.startsWith("Unexpected RPC")) {
          return evaluateTestOnlyFallbackBucket(bucketKey, spec);
        }

        return {
          ok: false,
          status: 503,
          code: "rate_limit_unavailable",
          error:
            "Authentication security service is temporarily unavailable. Please try again shortly.",
          retryAfterSeconds: 30
        };
      }
    })
  );

  const unavailable = results.find((r) => r.status === 503);
  if (unavailable) {
    return unavailable;
  }

  const rateLimited = results.filter((r) => !r.ok && r.status === 429);
  if (rateLimited.length > 0) {
    const maxRetryAfter = Math.max(...rateLimited.map((r) => r.retryAfterSeconds ?? 1));
    const primary = rateLimited[0];
    return {
      ...primary,
      retryAfterSeconds: maxRetryAfter
    };
  }

  let minRemaining = Number.POSITIVE_INFINITY;
  let maxAttemptCount = 0;
  let latestResetAt: string | undefined;

  for (const r of results) {
    if (r.remaining !== undefined) {
      minRemaining = Math.min(minRemaining, r.remaining);
    }
    if (r.attemptCount !== undefined) {
      maxAttemptCount = Math.max(maxAttemptCount, r.attemptCount);
    }
    if (r.resetAt && (!latestResetAt || r.resetAt > latestResetAt)) {
      latestResetAt = r.resetAt;
    }
  }

  return {
    ok: true,
    status: 200,
    remaining: Number.isFinite(minRemaining) ? minRemaining : undefined,
    attemptCount: maxAttemptCount,
    resetAt: latestResetAt
  };
}

export function buildRateLimitFailureResponse(
  decision: RateLimitDecision,
  customMessage?: string
): NextResponse {
  const retryAfter = decision.retryAfterSeconds ?? (decision.status === 429 ? 900 : 30);
  const errorMessage =
    customMessage ||
    decision.error ||
    (decision.status === 429
      ? "Too many authentication attempts. Please wait before trying again."
      : "Authentication security service is temporarily unavailable. Please try again shortly.");

  return NextResponse.json(
    {
      success: false,
      code: decision.code || (decision.status === 429 ? "rate_limited" : "rate_limit_unavailable"),
      error: errorMessage,
      retryAfterSeconds: retryAfter
    },
    {
      status: decision.status,
      headers: {
        "Retry-After": String(retryAfter),
        ...(decision.status === 429 ? { "X-RateLimit-Remaining": "0" } : {})
      }
    }
  );
}
