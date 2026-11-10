import { createHash } from "crypto";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import {
  buildRateLimitBucketKey,
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resetRateLimitFallbackStateForTests,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import {
  SESSION_COOKIE_NAME,
  createSessionToken,
  hashPassword,
  resetSessionRevocationStateForTests,
  revokeAllAccountSessions,
  revokeCurrentAccountSession
} from "@/src/lib/auth";

/**
 * Regression suite for TASK-P1-01 — Step 1.1A (B01-F06):
 * Distributed Authentication Rate-Limiting & OTP RPC Inspection.
 *
 * Models Migration 06's PostgreSQL table `public.auth_rate_limits` and atomic
 * RPC `public.check_and_increment_auth_rate_limit`, plus Migration 05's updated
 * `public.verify_portal_otp` (code-only active OTP attempt tracking).
 */

interface AuthRateLimitRow {
  bucket_key: string;
  scope: string;
  attempt_count: number;
  window_started_at_ms: number;
  window_expires_at_ms: number;
  blocked_until_ms: number | null;
  updated_at_ms: number;
}

interface SimOtpRow {
  id: string;
  discord_id: string;
  ign: string;
  code_hash: string;
  token_hash: string;
  attempt_count: number;
  max_attempts: number;
  expires_at_ms: number;
  used: boolean;
}

function sha256Hex(input: string): string {
  return createHash("sha256").update(input.trim(), "utf8").digest("hex");
}

const cookieJar = new Map<string, { value: string; options: Record<string, unknown> }>();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    set: (name: string, value: string, options: Record<string, unknown>) => {
      if (options?.maxAge === 0 || value === "") {
        cookieJar.delete(name);
      } else {
        cookieJar.set(name, { value, options });
      }
    },
    get: (name: string) => {
      const entry = cookieJar.get(name);
      return entry ? { name, value: entry.value } : undefined;
    },
    delete: (name: string) => {
      cookieJar.delete(name);
    }
  }))
}));

const mockFrom = vi.fn();
const mockRpc = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockFrom(...args),
    rpc: (...args: unknown[]) => mockRpc(...args)
  }
}));

describe("Distributed Authentication Rate-Limiting & OTP Protection (TASK-P1-01 Step 1.1A — B01-F06)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  const DISCORD_ID = "777888999000111222";
  const VALID_PIN = "584920";
  const VALID_PASSWORD = "CorrectHorseBatteryStaple!99";

  let validPasswordHash = "";
  let simulatedNowMs = 1_760_000_000_000;
  let dbRateLimits: Map<string, AuthRateLimitRow>;
  let dbAccounts: Array<Record<string, any>>;
  let dbMembers: Array<Record<string, any>>;
  let dbOtps: SimOtpRow[];
  let dbAuditLogs: Array<Record<string, any>>;
  let failRateLimitRpc: boolean;
  let disableRateLimitRpc: boolean;

  // Mutex simulating PostgreSQL row-level serialization on `auth_rate_limits`
  let pgRpcChain: Promise<unknown> = Promise.resolve();
  function withPgSerialization<T>(fn: () => Promise<T> | T): Promise<T> {
    const next = pgRpcChain.then(fn, fn);
    pgRpcChain = next.then(
      () => undefined,
      () => undefined
    );
    return next;
  }

  function setupMockDatabase() {
    mockRpc.mockImplementation((fnName: string, args: Record<string, any>) => {
      if (fnName === "check_and_increment_auth_rate_limit") {
        if (disableRateLimitRpc) {
          return Promise.resolve({
            data: null,
            error: { code: "PGRST202", message: "Could not find the function public.check_and_increment_auth_rate_limit" }
          });
        }
        if (failRateLimitRpc) {
          return Promise.resolve({
            data: null,
            error: { code: "08006", message: "connection failure to postgres backend" }
          });
        }

        return withPgSerialization(() => {
          const nowMs = simulatedNowMs;
          const bucketKey = String(args.p_bucket_key || "").trim();
          const scope = String(args.p_scope || "auth").trim() || "auth";
          const maxAttempts = Math.max(1, Number(args.p_max_attempts || 5));
          const windowSeconds = Math.max(1, Number(args.p_window_seconds || 900));
          const blockSeconds = Math.max(1, Number(args.p_block_seconds || windowSeconds));
          const cost = Math.max(1, Number(args.p_cost || 1));

          // Opportunistic bounded cleanup of expired rows (mirrors Migration 06)
          let deleted = 0;
          for (const [k, row] of dbRateLimits.entries()) {
            if (deleted >= 128) break;
            if (
              row.window_expires_at_ms <= nowMs &&
              (row.blocked_until_ms === null || row.blocked_until_ms <= nowMs)
            ) {
              dbRateLimits.delete(k);
              deleted += 1;
            }
          }

          const existing = dbRateLimits.get(bucketKey);
          let row: AuthRateLimitRow;

          if (!existing) {
            const blockedUntilMs = cost > maxAttempts ? nowMs + blockSeconds * 1000 : null;
            row = {
              bucket_key: bucketKey,
              scope,
              attempt_count: cost,
              window_started_at_ms: nowMs,
              window_expires_at_ms: nowMs + windowSeconds * 1000,
              blocked_until_ms: blockedUntilMs,
              updated_at_ms: nowMs
            };
            dbRateLimits.set(bucketKey, row);
          } else if (existing.blocked_until_ms !== null && existing.blocked_until_ms > nowMs) {
            row = {
              ...existing,
              attempt_count: existing.attempt_count + cost,
              updated_at_ms: nowMs
            };
            dbRateLimits.set(bucketKey, row);
          } else if (existing.window_expires_at_ms <= nowMs) {
            const blockedUntilMs = cost > maxAttempts ? nowMs + blockSeconds * 1000 : null;
            row = {
              bucket_key: bucketKey,
              scope,
              attempt_count: cost,
              window_started_at_ms: nowMs,
              window_expires_at_ms: nowMs + windowSeconds * 1000,
              blocked_until_ms: blockedUntilMs,
              updated_at_ms: nowMs
            };
            dbRateLimits.set(bucketKey, row);
          } else {
            const nextCount = existing.attempt_count + cost;
            const blockedUntilMs =
              nextCount > maxAttempts ? nowMs + blockSeconds * 1000 : existing.blocked_until_ms;
            row = {
              ...existing,
              scope,
              attempt_count: nextCount,
              blocked_until_ms: blockedUntilMs,
              updated_at_ms: nowMs
            };
            dbRateLimits.set(bucketKey, row);
          }

          const isBlocked =
            (row.blocked_until_ms !== null && row.blocked_until_ms > nowMs) ||
            row.attempt_count > maxAttempts;
          const allowed = !isBlocked;
          const remaining = allowed ? Math.max(0, maxAttempts - row.attempt_count) : 0;
          const retryTargetMs =
            row.blocked_until_ms !== null && row.blocked_until_ms > nowMs
              ? row.blocked_until_ms
              : row.window_expires_at_ms;
          const retryAfterSeconds = allowed
            ? 0
            : Math.max(1, Math.ceil((retryTargetMs - nowMs) / 1000));

          return {
            data: [
              {
                allowed,
                attempt_count: row.attempt_count,
                remaining,
                retry_after_seconds: retryAfterSeconds,
                reset_at: new Date(retryTargetMs).toISOString()
              }
            ],
            error: null
          };
        });
      }

      if (fnName === "get_portal_member") {
        const discordId = args.p_discord_id ? String(args.p_discord_id).trim() : "";
        const ign = args.p_ign ? String(args.p_ign).trim().toLowerCase() : "";
        const found = dbMembers.find(
          (m) =>
            (discordId && m.discord_id === discordId) ||
            (ign && String(m.ign).toLowerCase() === ign)
        );
        return Promise.resolve({ data: found ? [found] : [], error: null });
      }

      if (fnName === "verify_portal_otp") {
        return withPgSerialization(() => {
          const code = String(args.p_code || "").trim();
          const consume = args.p_consume !== undefined ? Boolean(args.p_consume) : true;
          const discordId = args.p_discord_id ? String(args.p_discord_id).trim() : "";
          const ign = args.p_ign ? String(args.p_ign).trim().toLowerCase() : "";
          const codeHash = /^\d{6}$/.test(code) ? sha256Hex(code) : null;

          if (discordId || ign) {
            const target = dbOtps.find(
              (o) =>
                !o.used &&
                o.expires_at_ms > simulatedNowMs &&
                (discordId ? o.discord_id === discordId : o.ign.toLowerCase() === ign)
            );
            if (!target) return { data: [], error: null };
            if (target.attempt_count >= target.max_attempts) {
              target.used = true;
              return { data: [], error: null };
            }
            if (!codeHash || target.code_hash !== codeHash) {
              target.attempt_count += 1;
              if (target.attempt_count >= target.max_attempts) {
                target.used = true;
              }
              return { data: [], error: null };
            }
            if (consume) target.used = true;
            return {
              data: [
                {
                  id: target.id,
                  discord_id: target.discord_id,
                  ign: target.ign,
                  expires_at: new Date(target.expires_at_ms).toISOString(),
                  used: target.used,
                  attempt_count: target.attempt_count
                }
              ],
              error: null
            };
          }

          // Case 2: Code-only lookup (/api/auth/otp) — mirrors Migration 05 update
          if (!codeHash) return { data: [], error: null };
          const matches = dbOtps.filter(
            (o) =>
              o.code_hash === codeHash &&
              !o.used &&
              o.expires_at_ms > simulatedNowMs &&
              o.attempt_count < o.max_attempts
          );
          if (matches.length !== 1) {
            if (matches.length > 1) {
              for (const m of matches) m.used = true;
            }
            return { data: [], error: null };
          }
          const row = matches[0];
          if (consume) row.used = true;
          return {
            data: [
              {
                id: row.id,
                discord_id: row.discord_id,
                ign: row.ign,
                expires_at: new Date(row.expires_at_ms).toISOString(),
                used: row.used,
                attempt_count: row.attempt_count
              }
            ],
            error: null
          };
        });
      }

      if (fnName === "redeem_portal_otp_for_account") {
        return withPgSerialization(() => {
          const targetOtp = dbOtps.find(
            (o) => o.id === args.p_otp_id && !o.used && o.expires_at_ms > simulatedNowMs
          );
          if (!targetOtp || targetOtp.attempt_count >= targetOtp.max_attempts) {
            return { data: null, error: { code: "P0001", message: "OTP_INVALID_OR_CONSUMED" } };
          }
          targetOtp.used = true;
          let acc = dbAccounts.find((a) => a.discord_id === args.p_discord_id);
          if (!acc) {
            acc = {
              id: `acc-${dbAccounts.length + 1}`,
              username: String(args.p_ign).toLowerCase(),
              password_hash: args.p_password_hash || null,
              discord_id: args.p_discord_id,
              discord_name: args.p_discord_name,
              ign: args.p_ign,
              role: args.p_role === "admin" ? "admin" : "member",
              session_version: 1,
              revoked_jtis: []
            };
            dbAccounts.push(acc);
          }
          return {
            data: [
              {
                account_id: acc.id,
                username: acc.username,
                ign: acc.ign,
                discord_id: acc.discord_id,
                discord_name: acc.discord_name,
                role: acc.role,
                session_version: acc.session_version ?? 1
              }
            ],
            error: null
          };
        });
      }

      return Promise.resolve({
        data: null,
        error: { code: "PGRST202", message: `Function ${fnName} not found` }
      });
    });

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            or: () => ({
              limit: async () => ({ data: dbAccounts, error: null })
            }),
            eq: (col: string, val: string) => ({
              limit: () => ({
                then: (
                  onfulfilled?: (v: { data: Array<Record<string, any>>; error: null }) => unknown
                ) =>
                  Promise.resolve({
                    data: dbAccounts.filter((a) => String(a[col]) === String(val)),
                    error: null
                  }).then(onfulfilled),
                maybeSingle: async () => ({
                  data: dbAccounts.find((a) => String(a[col]) === String(val)) ?? null,
                  error: null
                })
              }),
              maybeSingle: async () => ({
                data: dbAccounts.find((a) => String(a[col]) === String(val)) ?? null,
                error: null
              }),
              single: async () => {
                const found = dbAccounts.find((a) => String(a[col]) === String(val)) ?? null;
                return { data: found, error: found ? null : { code: "PGRST116", message: "Not found" } };
              }
            })
          }),
          update: (patch: Record<string, unknown>) => ({
            eq: async (col: string, val: string) => {
              const target = dbAccounts.find((a) => String(a[col]) === String(val));
              if (target) Object.assign(target, patch);
              return { error: null };
            }
          })
        };
      }

      if (table === "members") {
        return {
          select: () => ({
            eq: (col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: dbMembers.find((m) => String(m[col]) === String(val)) ?? null,
                  error: null
                })
              })
            }),
            ilike: (col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data:
                    dbMembers.find(
                      (m) => String(m[col] || "").toLowerCase() === String(val || "").toLowerCase()
                    ) ?? null,
                  error: null
                })
              })
            })
          }),
          update: () => ({
            eq: async () => ({ error: null })
          })
        };
      }

      if (table === "audit_logs") {
        return {
          insert: async (row: Record<string, any>) => {
            dbAuditLogs.push(row);
            return { error: null };
          }
        };
      }

      throw new Error(`Unexpected table access in rate-limit test: ${table}`);
    });
  }

  beforeEach(async () => {
    vi.restoreAllMocks();
    cookieJar.clear();
    fetchMock.mockReset();
    mockFrom.mockReset();
    mockRpc.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    resetSessionRevocationStateForTests();
    resetRateLimitFallbackStateForTests();

    simulatedNowMs = 1_760_000_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => simulatedNowMs);

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "d".repeat(64),
      DISCORD_CLIENT_ID: "1556140913510711296",
      DISCORD_CLIENT_SECRET: "synthetic_test_discord_client_secret",
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
      NEXT_PUBLIC_APP_URL: "https://portal.lunaris-guild.test"
    };

    if (!validPasswordHash) {
      validPasswordHash = await hashPassword(VALID_PASSWORD);
    }

    dbRateLimits = new Map();
    dbAuditLogs = [];
    failRateLimitRpc = false;
    disableRateLimitRpc = false;

    dbMembers = [
      {
        id: "mem-rl-1",
        ign: "PaladinGuard",
        discord_id: DISCORD_ID,
        discord_name: "paladinguard",
        main_class: "Paladin",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team 1"
      }
    ];

    dbAccounts = [
      {
        id: "acc-rl-1",
        username: "paladinguard",
        ign: "PaladinGuard",
        discord_id: DISCORD_ID,
        discord_name: "paladinguard",
        role: "member",
        password_hash: validPasswordHash,
        session_version: 1,
        revoked_jtis: []
      }
    ];

    dbOtps = [
      {
        id: "otp-rl-1",
        discord_id: DISCORD_ID,
        ign: "PaladinGuard",
        code_hash: sha256Hex(VALID_PIN),
        token_hash: sha256Hex("valid_magic_token_rate_limit_123456"),
        attempt_count: 0,
        max_attempts: 5,
        expires_at_ms: simulatedNowMs + 15 * 60 * 1000,
        used: false
      }
    ];

    fetchMock.mockImplementation(async () => {
      return new Response(
        JSON.stringify({
          user: { id: DISCORD_ID, username: "paladinguard" },
          roles: ["1526892371487227924"]
        }),
        { status: 200 }
      );
    });

    setupMockDatabase();
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  it("1. allows authentication requests within configured thresholds on /api/auth/login and /api/member/password", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");
    const { POST: postPassword } = await import("@/app/api/member/password/route");

    const loginRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "PaladinGuard", password: VALID_PASSWORD })
      })
    );
    expect(loginRes.status).toBe(200);

    const sessionToken = cookieJar.get(SESSION_COOKIE_NAME)?.value;
    expect(sessionToken).toBeTruthy();

    const pwRes = await postPassword(
      new Request("https://portal.lunaris-guild.test/api/member/password", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          currentPassword: VALID_PASSWORD,
          newPassword: "NewStrongPassword!2026"
        })
      })
    );
    expect(pwRes.status).toBe(200);
    expect(dbAccounts[0].session_version).toBe(2);
  });

  it("2. enforces 429 Too Many Requests with Retry-After when /api/auth/login, /api/member/password, /api/auth/otp, or /api/auth/register thresholds are exceeded", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");
    const { POST: postPassword } = await import("@/app/api/member/password/route");
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { POST: postRegister } = await import("@/app/api/auth/register/route");

    // A. /api/auth/login: 5 attempts allowed per 15 min per account, 6th returns 429
    for (let i = 1; i <= 5; i++) {
      const res = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: `WrongPass_${i}` })
        })
      );
      expect(res.status).toBe(401);
    }

    const sixthLogin = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "PaladinGuard", password: VALID_PASSWORD })
      })
    );
    expect(sixthLogin.status).toBe(429);
    expect(Number(sixthLogin.headers.get("Retry-After"))).toBeGreaterThan(0);
    expect(sixthLogin.headers.get("X-RateLimit-Remaining")).toBe("0");
    const sixthLoginBody = await sixthLogin.json();
    expect(sixthLoginBody.code).toBe("rate_limited");

    // B. /api/member/password: 5 attempts allowed per 15 min per account, 6th returns 429
    const memberToken = createSessionToken({
      id: "acc-rl-1",
      username: "paladinguard",
      ign: "PaladinGuard",
      discordId: DISCORD_ID,
      discordName: "paladinguard",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

    for (let i = 1; i <= 5; i++) {
      const res = await postPassword(
        new Request("https://portal.lunaris-guild.test/api/member/password", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            currentPassword: `WrongCurrent_${i}`,
            newPassword: "UpdatedPassword!999"
          })
        })
      );
      expect(res.status).toBe(400);
    }

    const sixthPw = await postPassword(
      new Request("https://portal.lunaris-guild.test/api/member/password", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          currentPassword: VALID_PASSWORD,
          newPassword: "UpdatedPassword!999"
        })
      })
    );
    expect(sixthPw.status).toBe(429);
    expect(Number(sixthPw.headers.get("Retry-After"))).toBeGreaterThan(0);

    // C. /api/auth/otp: 8 attempts per 15 min per source, 9th returns 429
    for (let i = 1; i <= 8; i++) {
      const res = await postOtp(
        new Request("https://portal.lunaris-guild.test/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code: "000000" })
        })
      );
      expect(res.status).toBe(401);
    }
    const ninthOtp = await postOtp(
      new Request("https://portal.lunaris-guild.test/api/auth/otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ code: VALID_PIN })
      })
    );
    expect(ninthOtp.status).toBe(429);
    expect(Number(ninthOtp.headers.get("Retry-After"))).toBeGreaterThan(0);

    // D. /api/auth/register: 8 attempts per 15 min per IGN, 9th returns 429
    dbRateLimits.clear();
    for (let i = 1; i <= 8; i++) {
      const res = await postRegister(
        new Request("https://portal.lunaris-guild.test/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            ign: "PaladinGuard",
            password: "StrongPassword123!",
            confirmPassword: "StrongPassword123!",
            code: "000000"
          })
        })
      );
      expect(res.status).toBe(401);
    }
    const ninthRegister = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: "PaladinGuard",
          password: "StrongPassword123!",
          confirmPassword: "StrongPassword123!",
          code: VALID_PIN
        })
      })
    );
    expect(ninthRegister.status).toBe(429);
    expect(Number(ninthRegister.headers.get("Retry-After"))).toBeGreaterThan(0);
  });

  it("3. serializes concurrent burst attempts atomically without lost increments or race-condition bypass", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    const burstRequests = Array.from({ length: 10 }, (_, idx) =>
      postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: `BurstWrong_${idx}` })
        })
      )
    );

    const responses = await Promise.all(burstRequests);
    const count401 = responses.filter((r) => r.status === 401).length;
    const count429 = responses.filter((r) => r.status === 429).length;

    // Exactly 5 attempts reach authentication (returning 401) and 5 are rejected with 429
    expect(count401).toBe(5);
    expect(count429).toBe(5);

    const accountBucketKey = buildRateLimitBucketKey("auth_login_id", "paladinguard");
    expect(dbRateLimits.get(accountBucketKey)?.attempt_count).toBe(10);
  });

  it("4. enforces shared PostgreSQL rate limits across cold starts and independent serverless instances", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    // Instance A processes 3 failed attempts
    for (let i = 1; i <= 3; i++) {
      const res = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: "WrongPassword!" })
        })
      );
      expect(res.status).toBe(401);
    }

    // Simulate serverless cold start / separate Vercel instance with empty in-memory maps
    resetRateLimitFallbackStateForTests();
    resetSessionRevocationStateForTests();

    // Instance B processes 2 more failed attempts (total = 5 across cluster)
    for (let i = 4; i <= 5; i++) {
      const res = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: "WrongPassword!" })
        })
      );
      expect(res.status).toBe(401);
    }

    // Simulate a third cold instance C — 6th attempt is immediately blocked by shared PostgreSQL state
    resetRateLimitFallbackStateForTests();
    const sixthRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "PaladinGuard", password: VALID_PASSWORD })
      })
    );
    expect(sixthRes.status).toBe(429);
  });

  it("5. expires stale rate-limit windows and allows legitimate user retries after cooldown", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    for (let i = 1; i <= 6; i++) {
      await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: "WrongPassword!" })
        })
      );
    }

    // Advance clock past the 15-minute (900s) window + block duration
    simulatedNowMs += 901 * 1000;

    const retryRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "PaladinGuard", password: VALID_PASSWORD })
      })
    );
    expect(retryRes.status).toBe(200);
  });

  it("6. handles missing or malformed identities and JSON bodies safely with 400 without crashing", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { POST: postPassword } = await import("@/app/api/member/password/route");

    const memberToken = createSessionToken({
      id: "acc-rl-1",
      username: "paladinguard",
      ign: "PaladinGuard",
      discordId: DISCORD_ID,
      discordName: "paladinguard",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

    const malformedLogin = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: "{not-valid-json"
      })
    );
    expect(malformedLogin.status).toBe(400);

    const nullJsonLogin = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: "null"
      })
    );
    expect(nullJsonLogin.status).toBe(400);

    const badOtp = await postOtp(
      new Request("https://portal.lunaris-guild.test/api/auth/otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ code: { nested: "object" } })
      })
    );
    expect(badOtp.status).toBe(400);

    const badRegister = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ign: "", password: "123", code: "abc" })
      })
    );
    expect(badRegister.status).toBe(400);

    const badPassword = await postPassword(
      new Request("https://portal.lunaris-guild.test/api/member/password", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: "{corrupted"
      })
    );
    expect(badPassword.status).toBe(400);
  });

  it("7. fails closed with 503 Service Unavailable (rate_limit_unavailable) when rate-limit RPC fails or is missing in production, and never falls back to non-atomic revocation in production", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    try {
      // A. Database connection failure -> 503 rate_limit_unavailable (not 429 and not open bypass)
      failRateLimitRpc = true;
      const dbErrRes = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: VALID_PASSWORD })
        })
      );
      expect(dbErrRes.status).toBe(503);
      const dbErrJson = await dbErrRes.json();
      expect(dbErrJson.code).toBe("rate_limit_unavailable");
      expect(dbErrJson.error).not.toContain("postgres backend");

      // B. In production mode (NODE_ENV=production), missing RPC (PGRST202) MUST fail closed with 503
      // rather than silently falling back to process-local memory
      failRateLimitRpc = false;
      disableRateLimitRpc = true;
      (process.env as Record<string, string | undefined>).NODE_ENV = "production";

      const prodMissingRpcRes = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "PaladinGuard", password: VALID_PASSWORD })
        })
      );
      expect(prodMissingRpcRes.status).toBe(503);
      const prodMissingJson = await prodMissingRpcRes.json();
      expect(prodMissingJson.code).toBe("rate_limit_unavailable");

      // C. In production mode, revokeCurrentAccountSession and revokeAllAccountSessions
      // MUST fail closed if atomic RPCs (revoke_portal_session / revoke_all_portal_sessions) are missing
      const sampleToken = createSessionToken({
        id: "acc-rl-1",
        username: "paladinguard",
        ign: "PaladinGuard",
        discordId: DISCORD_ID,
        discordName: "paladinguard",
        role: "member",
        sessionVersion: 1
      });
      const currentRevokeResult = await revokeCurrentAccountSession(
        { from: mockFrom, rpc: mockRpc },
        { accountId: "acc-rl-1", discordId: DISCORD_ID, token: sampleToken }
      );
      expect(currentRevokeResult.success).toBe(false);

      const allRevokeResult = await revokeAllAccountSessions(
        { from: mockFrom, rpc: mockRpc },
        { accountId: "acc-rl-1", discordId: DISCORD_ID }
      );
      expect(allRevokeResult.success).toBe(false);
    } finally {
      errSpy.mockRestore();
    }
  });

  it("8. ignores spoofed X-Forwarded-For / X-Real-IP / CF-Connecting-IP headers unless verified proxy trust is established", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    // Ensure untrusted proxy environment (neither VERCEL=1+x-vercel-id nor TRUST_PROXY_IP_HEADERS=true)
    delete process.env.VERCEL;
    delete process.env.TRUST_PROXY_IP_HEADERS;

    // Attacker rotates spoofed X-Forwarded-For, X-Real-IP, and CF-Connecting-IP on every request
    // while rotating usernames to try to evade per-account limits and hit the 15-attempt IP/source limit
    for (let i = 1; i <= 15; i++) {
      const spoofedIp = `203.0.113.${i}`;
      const req = new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-forwarded-for": spoofedIp,
          "x-real-ip": spoofedIp,
          "cf-connecting-ip": spoofedIp
        },
        body: JSON.stringify({ identifier: `UserAttempt_${i}`, password: "WrongPassword!" })
      });
      expect(resolveRateLimitClientSource(req).sourceId).toBe("untrusted-client-source");
      const res = await postLogin(req);
      expect(res.status).toBe(401);
    }

    // 16th request with a brand-new spoofed IP is still rate-limited because spoofed headers were ignored
    const sixteenthRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-forwarded-for": "198.51.100.250",
          "x-real-ip": "198.51.100.250",
          "cf-connecting-ip": "198.51.100.250"
        },
        body: JSON.stringify({ identifier: "UserAttempt_16", password: "WrongPassword!" })
      })
    );
    expect(sixteenthRes.status).toBe(429);

    // When deployed on Vercel (VERCEL=1 + x-vercel-id), prepended spoofed X-Forwarded-For entries
    // are ignored in favor of the rightmost proxy-appended IP
    process.env.VERCEL = "1";
    const vercelReq = new Request("https://portal.lunaris-guild.test/api/auth/login", {
      method: "POST",
      headers: {
        "x-vercel-id": "sin1::iad1::abc123",
        "x-forwarded-for": "1.2.3.4, 5.6.7.8, 198.51.100.77"
      }
    });
    expect(resolveRateLimitClientSource(vercelReq).sourceId).toBe("ip:198.51.100.77");
  });

  it("9. prevents cross-user OTP invalidation or global bucket starvation from anonymous PIN guesses while enforcing 5-attempt per-subject OTP lockout", async () => {
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    process.env.VERCEL = "1";

    // Add a second unrelated member with an active OTP
    dbOtps.push({
      id: "otp-rl-unrelated-2",
      discord_id: "444555666777888999",
      ign: "ArchBishop",
      code_hash: sha256Hex("918273"),
      token_hash: sha256Hex("valid_magic_token_archbishop_987654"),
      attempt_count: 0,
      max_attempts: 5,
      expires_at_ms: simulatedNowMs + 15 * 60 * 1000,
      used: false
    });

    // A. 30 anonymous code-only wrong PIN attempts across 30 IPs MUST NOT increment or burn
    //    unrelated users' active OTPs and MUST NOT trip a global bucket blocking legitimate users
    for (let i = 1; i <= 30; i++) {
      const res = await postOtp(
        new Request("https://portal.lunaris-guild.test/api/auth/otp", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-vercel-id": `sin1::anon_${i}`,
            "x-vercel-forwarded-for": `192.0.2.${i}`
          },
          body: JSON.stringify({ code: "000000" })
        })
      );
      expect(res.status).toBe(401);
    }

    expect(dbOtps[0].attempt_count).toBe(0);
    expect(dbOtps[0].used).toBe(false);
    expect(dbOtps[1].attempt_count).toBe(0);
    expect(dbOtps[1].used).toBe(false);

    // B. 5 subject-bound wrong PIN attempts against PaladinGuard lock out PaladinGuard's OTP
    //    while leaving ArchBishop's active OTP completely untouched
    for (let i = 1; i <= 5; i++) {
      const res = await postOtp(
        new Request("https://portal.lunaris-guild.test/api/auth/otp", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-vercel-id": `sin1::subj_${i}`,
            "x-vercel-forwarded-for": `198.51.100.${i}`
          },
          body: JSON.stringify({ ign: "PaladinGuard", code: "000000" })
        })
      );
      expect(res.status).toBe(401);
      expect(dbOtps[0].attempt_count).toBe(i);
      expect(dbOtps[1].attempt_count).toBe(0);
      expect(dbOtps[1].used).toBe(false);
    }

    expect(dbOtps[0].used).toBe(true);

    // 6th attempt for PaladinGuard with the ACTUAL valid PIN is rejected (401) because PaladinGuard's OTP is locked out
    const sixthRes = await postOtp(
      new Request("https://portal.lunaris-guild.test/api/auth/otp", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-vercel-id": "sin1::subj_6",
          "x-vercel-forwarded-for": "198.51.100.99"
        },
        body: JSON.stringify({ code: VALID_PIN })
      })
    );
    expect(sixthRes.status).toBe(401);
    expect(cookieJar.has(SESSION_COOKIE_NAME)).toBe(false);
  });

  it("10. prevents account-enumeration leaks on /api/auth/login and stores only SHA-256 hashed bucket keys", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    // Add an account without password_hash (Discord-only account)
    dbAccounts.push({
      id: "acc-rl-discord-only",
      username: "discordonlymember",
      ign: "DiscordOnlyMember",
      discord_id: "888999000111222333",
      discord_name: "discordonlymember",
      role: "member",
      password_hash: null,
      session_version: 1,
      revoked_jtis: []
    });

    const unknownUserRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "NonExistentGhost", password: "SomePassword123!" })
      })
    );
    const noPasswordAccRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "DiscordOnlyMember", password: "SomePassword123!" })
      })
    );
    const wrongPasswordRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: "PaladinGuard", password: "SomePassword123!" })
      })
    );

    expect(unknownUserRes.status).toBe(401);
    expect(noPasswordAccRes.status).toBe(401);
    expect(wrongPasswordRes.status).toBe(401);

    const msg1 = (await unknownUserRes.json()).error;
    const msg2 = (await noPasswordAccRes.json()).error;
    const msg3 = (await wrongPasswordRes.json()).error;

    // All three failure modes return the exact same generic error message
    expect(msg1).toBe("Invalid credentials. Verify your IGN and password.");
    expect(msg2).toBe(msg1);
    expect(msg3).toBe(msg1);

    // Rate-limit table stores only SHA-256 digests in bucket_key, never raw usernames or passwords
    for (const key of dbRateLimits.keys()) {
      expect(key).not.toContain("NonExistentGhost");
      expect(key).not.toContain("nonexistentghost");
      expect(key).not.toContain("DiscordOnlyMember");
      expect(key).not.toContain("PaladinGuard");
      expect(key).not.toContain("SomePassword123!");
    }
  });

  it("11. supports contextual error copy in buildRateLimitFailureResponse for scanner endpoints", async () => {
    const rateLimitedDecision = {
      ok: false as const,
      status: 429 as const,
      code: "rate_limited" as const,
      retryAfterSeconds: 86400
    };

    // Default auth copy when no custom message is provided
    const defaultRes = buildRateLimitFailureResponse(rateLimitedDecision);
    const defaultData = await defaultRes.json();
    expect(defaultRes.status).toBe(429);
    expect(defaultData.error).toBe("Too many authentication attempts. Please wait before trying again.");
    expect(defaultRes.headers.get("Retry-After")).toBe("86400");

    // Contextual scanner copy when customMessage is supplied
    const customMsg = "Daily screenshot scan limit reached (10 scans per 24 hours). Please wait before trying again, or enter your stats manually.";
    const scannerRes = buildRateLimitFailureResponse(rateLimitedDecision, customMsg);
    const scannerData = await scannerRes.json();
    expect(scannerRes.status).toBe(429);
    expect(scannerData.error).toBe(customMsg);
    expect(scannerRes.headers.get("Retry-After")).toBe("86400");
  });

  it("12. prioritizes CF-Connecting-IP when verified proxy trust is established", async () => {
    process.env.VERCEL = "1";
    delete process.env.TRUST_PROXY_IP_HEADERS;
    const vercelCfReq = new Request("https://portal.lunaris-guild.test/api/auth/login", {
      headers: {
        "x-vercel-id": "fra1::iad1::xyz789",
        "cf-connecting-ip": "203.0.113.88",
        "x-forwarded-for": "203.0.113.88, 172.68.1.1"
      }
    });
    const vercelSource = resolveRateLimitClientSource(vercelCfReq);
    expect(vercelSource.sourceId).toBe("ip:203.0.113.88");
    expect(vercelSource.clientIp).toBe("203.0.113.88");
    expect(vercelSource.isVerifiedProxyIp).toBe(true);

    delete process.env.VERCEL;
    process.env.TRUST_PROXY_IP_HEADERS = "true";
    const customCfReq = new Request("https://portal.lunaris-guild.test/api/auth/login", {
      headers: {
        "cf-connecting-ip": "198.51.100.99",
        "x-forwarded-for": "198.51.100.99, 108.162.192.1"
      }
    });
    const customSource = resolveRateLimitClientSource(customCfReq);
    expect(customSource.sourceId).toBe("ip:198.51.100.99");
    expect(customSource.clientIp).toBe("198.51.100.99");
    expect(customSource.isVerifiedProxyIp).toBe(true);
  });
});
