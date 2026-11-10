import { createHash } from "crypto";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import {
  OAUTH_STATE_COOKIE_NAME,
  SESSION_COOKIE_NAME,
  createSignedOAuthState,
  hashPassword,
  resetConsumedOAuthNoncesForTests,
  resetSessionRevocationStateForTests,
  verifyPassword,
  verifySessionToken
} from "@/src/lib/auth";
import { resetRateLimitFallbackStateForTests } from "@/src/lib/rate-limit";

/**
 * Regression suite for TASK-P1-01 — Step 1.1B (B01-F03):
 * Passwordless Account Activation & Secure Credential Binding.
 *
 * Verifies that existing `web_accounts` rows with `password_hash IS NULL` (created via
 * Discord OAuth, 6-digit PIN login, or 1-click magic link) can securely activate a
 * password via `POST /api/auth/register` using a valid, single-use OTP bound to their
 * immutable `discord_id`, while enforcing all 12 security invariants.
 */

interface SimMember {
  id: string;
  ign: string;
  discord_id: string | null;
  discord_name: string;
  main_class: string;
  rank: string;
  status: string;
  main_team_assignment: string;
}

interface SimOtp {
  id: string;
  discord_id: string | null;
  ign: string;
  code_hash: string;
  token_hash: string;
  attempt_count: number;
  max_attempts: number;
  expires_at_ms: number;
  used: boolean;
}

interface SimWebAccount {
  id: string;
  username: string;
  password_hash: string | null;
  discord_id: string | null;
  discord_name: string;
  ign: string;
  role: "member" | "admin";
  session_version: number;
  revoked_jtis: string[];
}

function sha256Hex(s: string): string {
  return createHash("sha256").update(s.trim(), "utf8").digest("hex");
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

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn(async () => {}),
  extractClientIp: vi.fn(() => "127.0.0.1")
}));

const mockFrom = vi.fn();
const mockRpc = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockFrom(...args),
    rpc: (...args: unknown[]) => mockRpc(...args)
  }
}));

describe("Passwordless Account Activation & Secure Credential Binding (TASK-P1-01 Step 1.1B — B01-F03)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  const USER_A_DISCORD_ID = "111222333444555666";
  const USER_A_IGN = "RuneKnightAlpha";
  const USER_A_PIN = "384920";

  const USER_B_DISCORD_ID = "777888999000111222";
  const USER_B_IGN = "GuillotineCrossBeta";
  const USER_B_PIN = "928374";

  let dbMembers: SimMember[] = [];
  let dbOtps: SimOtp[] = [];
  let dbAccounts: SimWebAccount[] = [];
  let failRedeemDbWrite = false;
  let failWebAccountsLookup = false;
  let discordStatusByUser: Record<string, number> = {};
  let discordRolesByUser: Record<string, string[]> = {};

  // Serialize simulated PostgreSQL transactions (FOR UPDATE row locking)
  let pgLockChain: Promise<unknown> = Promise.resolve();
  function withPgTransactionLock<T>(fn: () => Promise<T> | T): Promise<T> {
    const next = pgLockChain.then(fn, fn);
    pgLockChain = next.then(
      () => undefined,
      () => undefined
    );
    return next;
  }

  function setupMocks() {
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "https://discord.com/api/v10/oauth2/token") {
        return new Response(JSON.stringify({ access_token: "oauth_access_token_1" }), { status: 200 });
      }
      if (url === "https://discord.com/api/v10/users/@me") {
        return new Response(
          JSON.stringify({
            id: USER_A_DISCORD_ID,
            username: "runeknightalpha",
            global_name: USER_A_IGN
          }),
          { status: 200 }
        );
      }
      const memberMatch = url.match(/\/guilds\/\d+\/members\/(\d+)/);
      if (memberMatch) {
        const discordId = memberMatch[1];
        const status = discordStatusByUser[discordId] ?? 200;
        if (status !== 200) {
          return new Response(JSON.stringify({ message: "Discord status error" }), { status });
        }
        const roles = discordRolesByUser[discordId] ?? ["1526892371487227924"];
        return new Response(
          JSON.stringify({
            user: { id: discordId, username: `user_${discordId.slice(-4)}` },
            roles
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    mockRpc.mockImplementation((fnName: string, args: Record<string, any>) => {
      const now = Date.now();

      if (fnName === "check_and_increment_auth_rate_limit") {
        return Promise.resolve(undefined);
      }

      if (fnName === "get_portal_member") {
        const discordId = args.p_discord_id ? String(args.p_discord_id).trim() : "";
        const ign = args.p_ign ? String(args.p_ign).trim().toLowerCase() : "";
        if (discordId) {
          const m = dbMembers.find((row) => row.discord_id === discordId);
          return Promise.resolve({ data: m ? [m] : [], error: null });
        }
        if (ign) {
          const matches = dbMembers.filter((row) => row.ign.trim().toLowerCase() === ign);
          const distinctIdentities = new Set(
            matches.map((m) => (m.discord_id && m.discord_id.trim()) || m.id)
          );
          if (distinctIdentities.size > 1) {
            return Promise.resolve({ data: [], error: null });
          }
          return Promise.resolve({ data: matches.slice(0, 1), error: null });
        }
        return Promise.resolve({ data: [], error: null });
      }

      if (fnName === "verify_portal_otp") {
        return withPgTransactionLock(() => {
          const code = String(args.p_code || "").trim();
          const consume = args.p_consume !== undefined ? Boolean(args.p_consume) : true;
          const discordId = args.p_discord_id ? String(args.p_discord_id).trim() : "";
          const ign = args.p_ign ? String(args.p_ign).trim().toLowerCase() : "";
          const codeHash = /^\d{6}$/.test(code) ? sha256Hex(code) : null;

          if (discordId || ign) {
            const target = dbOtps.find(
              (o) =>
                !o.used &&
                o.expires_at_ms > now &&
                (discordId
                  ? o.discord_id === discordId
                  : o.ign.trim().toLowerCase() === ign)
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

          if (!codeHash) return { data: [], error: null };
          const matches = dbOtps.filter(
            (o) =>
              o.code_hash === codeHash &&
              !o.used &&
              o.expires_at_ms > now &&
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
        return withPgTransactionLock(() => {
          const discordId = String(args.p_discord_id || "").trim();
          const ign = String(args.p_ign || "").trim();
          const mode = String(args.p_mode || "login").trim().toLowerCase();
          const allowPasswordless = Boolean(args.p_allow_passwordless_activation);
          const pwHash = args.p_password_hash ? String(args.p_password_hash).trim() : null;

          // Step 1: Validate OTP (in 'register' mode, strictly requires non-empty o.discord_id === discordId)
          const targetOtp = dbOtps.find(
            (o) =>
              o.id === args.p_otp_id &&
              !o.used &&
              o.expires_at_ms > now &&
              o.attempt_count < o.max_attempts &&
              ((o.discord_id && o.discord_id.trim() === discordId) ||
                (mode === "login" &&
                  (!o.discord_id || !o.discord_id.trim()) &&
                  o.ign.trim().toLowerCase() === ign.toLowerCase()))
          );
          if (!targetOtp) {
            return { data: null, error: { code: "P0001", message: "OTP_INVALID_OR_CONSUMED" } };
          }

          if (failRedeemDbWrite) {
            failRedeemDbWrite = false;
            return {
              data: null,
              error: { code: "XX000", message: "simulated_db_failure_rolling_back_otp" }
            };
          }

          // Step 2: Check cross-user / unlinked account ownership conflict on registration
          if (mode === "register") {
            const conflictingAccount = dbAccounts.find(
              (w) =>
                (w.ign.trim().toLowerCase() === ign.toLowerCase() ||
                  w.username.trim().toLowerCase() === ign.toLowerCase()) &&
                (w.discord_id || "").trim() !== discordId
            );
            if (conflictingAccount) {
              return {
                data: null,
                error: { code: "P0001", message: "ACCOUNT_OWNERSHIP_CONFLICT" }
              };
            }
          }

          // Step 3: Lock existing account row for discordId
          let existing = dbAccounts.find((w) => w.discord_id === discordId);
          if (!existing && mode === "login") {
            existing = dbAccounts.find(
              (w) => !w.discord_id && w.ign.trim().toLowerCase() === ign.toLowerCase()
            );
          }

          if (mode === "register") {
            if (existing) {
              const existingPw = existing.password_hash ? existing.password_hash.trim() : "";
              if (!allowPasswordless || existingPw.length > 0) {
                return {
                  data: null,
                  error: { code: "P0001", message: "ACCOUNT_ALREADY_ACTIVATED" }
                };
              }
              targetOtp.used = true;
              existing.password_hash = pwHash;
              existing.discord_id = discordId;
              existing.discord_name = args.p_discord_name;
              existing.ign = ign;
              existing.role = args.p_role === "admin" ? "admin" : "member";
              existing.session_version = (existing.session_version || 1) + 1;
              existing.revoked_jtis = [];
              return {
                data: [
                  {
                    account_id: existing.id,
                    username: existing.username,
                    ign: existing.ign,
                    discord_id: existing.discord_id,
                    discord_name: existing.discord_name,
                    role: existing.role,
                    session_version: existing.session_version
                  }
                ],
                error: null
              };
            }

            targetOtp.used = true;
            const created: SimWebAccount = {
              id: `acc-${dbAccounts.length + 1}`,
              username: ign.toLowerCase(),
              password_hash: pwHash,
              discord_id: discordId,
              discord_name: args.p_discord_name,
              ign,
              role: args.p_role === "admin" ? "admin" : "member",
              session_version: 1,
              revoked_jtis: []
            };
            dbAccounts.push(created);
            return {
              data: [
                {
                  account_id: created.id,
                  username: created.username,
                  ign: created.ign,
                  discord_id: created.discord_id,
                  discord_name: created.discord_name,
                  role: created.role,
                  session_version: created.session_version
                }
              ],
              error: null
            };
          }

          // mode === 'login'
          targetOtp.used = true;
          if (existing) {
            existing.discord_id = discordId;
            existing.discord_name = args.p_discord_name;
            existing.ign = ign;
            existing.role = args.p_role === "admin" ? "admin" : "member";
            return {
              data: [
                {
                  account_id: existing.id,
                  username: existing.username,
                  ign: existing.ign,
                  discord_id: existing.discord_id,
                  discord_name: existing.discord_name,
                  role: existing.role,
                  session_version: existing.session_version
                }
              ],
              error: null
            };
          }

          const createdLoginAcc: SimWebAccount = {
            id: `acc-${dbAccounts.length + 1}`,
            username: ign.toLowerCase(),
            password_hash: null,
            discord_id: discordId,
            discord_name: args.p_discord_name,
            ign,
            role: args.p_role === "admin" ? "admin" : "member",
            session_version: 1,
            revoked_jtis: []
          };
          dbAccounts.push(createdLoginAcc);
          return {
            data: [
              {
                account_id: createdLoginAcc.id,
                username: createdLoginAcc.username,
                ign: createdLoginAcc.ign,
                discord_id: createdLoginAcc.discord_id,
                discord_name: createdLoginAcc.discord_name,
                role: createdLoginAcc.role,
                session_version: createdLoginAcc.session_version
              }
            ],
            error: null
          };
        });
      }

      throw new Error(`Unexpected RPC in passwordless activation test: ${fnName}`);
    });

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            or: () => ({
              limit: async () => ({
                data: failWebAccountsLookup ? null : dbAccounts,
                error: failWebAccountsLookup ? { code: "08006", message: "db error" } : null
              })
            }),
            eq: (col: string, val: string) => ({
              limit: () => ({
                then: (
                  onfulfilled?: (v: { data: SimWebAccount[] | null; error: any }) => unknown
                ) =>
                  Promise.resolve({
                    data: failWebAccountsLookup
                      ? null
                      : dbAccounts.filter((w) => String((w as any)[col]) === String(val)),
                    error: failWebAccountsLookup ? { code: "08006", message: "db error" } : null
                  }).then(onfulfilled),
                maybeSingle: async () => {
                  if (failWebAccountsLookup) {
                    return { data: null, error: { code: "08006", message: "db error" } };
                  }
                  const found =
                    dbAccounts.find((w) => String((w as any)[col]) === String(val)) ?? null;
                  return { data: found, error: null };
                }
              }),
              maybeSingle: async () => {
                if (failWebAccountsLookup) {
                  return { data: null, error: { code: "08006", message: "db error" } };
                }
                const found =
                  dbAccounts.find((w) => String((w as any)[col]) === String(val)) ?? null;
                return { data: found, error: null };
              }
            })
          }),
          update: (patch: Partial<SimWebAccount>) => ({
            eq: async (col: string, val: string) => {
              const target = dbAccounts.find((w) => String((w as any)[col]) === String(val));
              if (target) Object.assign(target, patch);
              return { error: null };
            }
          }),
          insert: (row: Partial<SimWebAccount>) => ({
            select: () => ({
              single: async () => {
                const created: SimWebAccount = {
                  id: `acc-${dbAccounts.length + 1}`,
                  username: String(row.username || row.ign || "").toLowerCase(),
                  password_hash: row.password_hash ?? null,
                  discord_id: row.discord_id ?? null,
                  discord_name: String(row.discord_name || ""),
                  ign: String(row.ign || ""),
                  role: row.role === "admin" ? "admin" : "member",
                  session_version: 1,
                  revoked_jtis: []
                };
                dbAccounts.push(created);
                return { data: created, error: null };
              }
            })
          })
        };
      }

      if (table === "members") {
        return {
          select: () => ({
            eq: (col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: dbMembers.find((m) => String((m as any)[col]) === String(val)) ?? null,
                  error: null
                })
              })
            }),
            ilike: (col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data:
                    dbMembers.find(
                      (m) =>
                        String((m as any)[col] || "").toLowerCase() ===
                        String(val || "").toLowerCase()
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

      throw new Error(`Unexpected table access in passwordless activation test: ${table}`);
    });
  }

  beforeEach(() => {
    vi.restoreAllMocks();
    cookieJar.clear();
    fetchMock.mockReset();
    mockFrom.mockReset();
    mockRpc.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    resetConsumedOAuthNoncesForTests();
    resetSessionRevocationStateForTests();
    resetRateLimitFallbackStateForTests();

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "e".repeat(64),
      DISCORD_CLIENT_ID: "1556140913510711296",
      DISCORD_CLIENT_SECRET: "synthetic_test_discord_client_secret",
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
      NEXT_PUBLIC_APP_URL: "https://portal.lunaris-guild.test",
      DISCORD_REDIRECT_URI: "https://portal.lunaris-guild.test/api/auth/discord/callback"
    };

    failRedeemDbWrite = false;
    failWebAccountsLookup = false;
    discordStatusByUser = {};
    discordRolesByUser = {};

    dbMembers = [
      {
        id: "mem-a",
        ign: USER_A_IGN,
        discord_id: USER_A_DISCORD_ID,
        discord_name: "runeknightalpha",
        main_class: "Rune Knight",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team 1"
      },
      {
        id: "mem-b",
        ign: USER_B_IGN,
        discord_id: USER_B_DISCORD_ID,
        discord_name: "guillotinecrossbeta",
        main_class: "Guillotine Cross",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team 2"
      }
    ];

    // Pre-seed User A with an existing passwordless web_accounts row (e.g. from prior OAuth/OTP sign-in)
    dbAccounts = [
      {
        id: "acc-existing-passwordless-a",
        username: "runeknightalpha",
        password_hash: null,
        discord_id: USER_A_DISCORD_ID,
        discord_name: "runeknightalpha",
        ign: USER_A_IGN,
        role: "member",
        session_version: 1,
        revoked_jtis: ["oldjti:deadbeef@9999999999"]
      }
    ];

    dbOtps = [
      {
        id: "otp-a-1",
        discord_id: USER_A_DISCORD_ID,
        ign: USER_A_IGN,
        code_hash: sha256Hex(USER_A_PIN),
        token_hash: sha256Hex("magic_token_user_a_secret_12345678"),
        attempt_count: 0,
        max_attempts: 5,
        expires_at_ms: Date.now() + 15 * 60 * 1000,
        used: false
      },
      {
        id: "otp-b-1",
        discord_id: USER_B_DISCORD_ID,
        ign: USER_B_IGN,
        code_hash: sha256Hex(USER_B_PIN),
        token_hash: sha256Hex("magic_token_user_b_secret_87654321"),
        attempt_count: 0,
        max_attempts: 5,
        expires_at_ms: Date.now() + 15 * 60 * 1000,
        used: false
      }
    ];

    setupMocks();
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  it("1. activates an existing passwordless web_accounts row (password_hash IS NULL) atomically with a valid OTP, preserving account ID and enabling password login", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    const newPassword = "ActivatedPassword!2026";
    const regRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: newPassword,
          confirmPassword: newPassword,
          code: USER_A_PIN
        })
      })
    );

    expect(regRes.status).toBe(200);
    const regJson = await regRes.json();
    expect(regJson.success).toBe(true);
    expect(regJson.user.id).toBe("acc-existing-passwordless-a");
    expect(regJson.user.discordId).toBe(USER_A_DISCORD_ID);
    expect(regJson.user.sessionVersion).toBe(2);

    // Existing row was updated in-place (not duplicated), OTP consumed, password bcrypt-hashed
    expect(dbAccounts).toHaveLength(1);
    expect(dbAccounts[0].id).toBe("acc-existing-passwordless-a");
    expect(dbAccounts[0].password_hash).toBeTruthy();
    expect(dbAccounts[0].password_hash).not.toBe(newPassword);
    expect(await verifyPassword(newPassword, dbAccounts[0].password_hash!)).toBe(true);
    expect(dbAccounts[0].revoked_jtis).toEqual([]);
    expect(dbOtps[0].used).toBe(true);

    // Subsequent password login with the newly activated password succeeds
    cookieJar.clear();
    const loginRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: USER_A_IGN, password: newPassword })
      })
    );
    expect(loginRes.status).toBe(200);
    const sessionToken = cookieJar.get(SESSION_COOKIE_NAME)?.value;
    expect(sessionToken).toBeTruthy();
    expect(verifySessionToken(sessionToken!)?.id).toBe("acc-existing-passwordless-a");
  });

  it("2. rejects invalid, expired, and already-consumed OTPs during passwordless account activation without setting a password", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");

    // A. Invalid PIN
    const invalidRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "StrongPassword123!",
          code: "000000"
        })
      })
    );
    expect(invalidRes.status).toBe(401);
    expect(dbAccounts[0].password_hash).toBeNull();
    expect(dbOtps[0].attempt_count).toBe(1);

    // B. Expired PIN
    dbOtps[0].expires_at_ms = Date.now() - 1000;
    const expiredRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "StrongPassword123!",
          code: USER_A_PIN
        })
      })
    );
    expect(expiredRes.status).toBe(401);
    expect(dbAccounts[0].password_hash).toBeNull();

    // C. Consumed OTP replay after successful activation
    dbOtps[0].expires_at_ms = Date.now() + 15 * 60 * 1000;
    const firstOk = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "FirstValidPassword!1",
          code: USER_A_PIN
        })
      })
    );
    expect(firstOk.status).toBe(200);

    // Reset password_hash to null to test pure OTP replay rejection even if account were passwordless
    const savedHash = dbAccounts[0].password_hash;
    dbAccounts[0].password_hash = null;
    const replayRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "ReplayAttemptPassword!2",
          code: USER_A_PIN
        })
      })
    );
    expect(replayRes.status).toBe(401);
    expect(dbAccounts[0].password_hash).toBeNull();
    dbAccounts[0].password_hash = savedHash;
  });

  it("3. prevents activating an account belonging to another Discord ID, blocks IGN-only OTPs without discord_id, and never leaks whether another user is already activated", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");

    // A. User B submits User B's valid PIN while targeting User A's IGN
    const crossUserRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "HijackPassword!123",
          code: USER_B_PIN
        })
      })
    );
    expect(crossUserRes.status).toBe(401);
    expect(dbAccounts[0].password_hash).toBeNull();

    // Even if User A ALREADY has a password set, User B probing User A with User B's PIN
    // receives the exact same 401 (never revealing whether User A is activated!)
    dbAccounts[0].password_hash = await hashPassword("ExistingSecretPassword!1");
    const crossUserProbeActivated = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "HijackPassword!123",
          code: USER_B_PIN
        })
      })
    );
    expect(crossUserProbeActivated.status).toBe(401);
    expect((await crossUserProbeActivated.json()).error).toBe(
      "Invalid or expired PIN code. Please generate a fresh code in Discord #member-portal."
    );

    // B. An OTP row lacking an immutable discord_id (matching only by mutable ign) MUST be rejected
    dbAccounts[0].password_hash = null;
    dbOtps[0].discord_id = null;
    const ignOnlyOtpRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "StrongPassword123!",
          code: USER_A_PIN
        })
      })
    );
    expect([401, 403]).toContain(ignOnlyOtpRes.status);
    expect(dbAccounts[0].password_hash).toBeNull();
    expect(dbOtps[0].used).toBe(false);

    // C. If an existing web_accounts row with User B's IGN is bound to a different Discord ID
    //    or has discord_id = null, User B cannot claim or overwrite it by IGN/username
    dbAccounts.push({
      id: "acc-unlinked-conflict",
      username: USER_B_IGN.toLowerCase(),
      password_hash: null,
      discord_id: "999000999000999000", // Different Discord user!
      discord_name: "someone_else",
      ign: USER_B_IGN,
      role: "member",
      session_version: 1,
      revoked_jtis: []
    });

    const conflictRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_B_IGN,
          password: "UserBPassword!123",
          code: USER_B_PIN
        })
      })
    );
    expect(conflictRes.status).toBe(403);
    expect((await conflictRes.json()).code).toBe("account_ownership_conflict");
    expect(dbOtps[1].used).toBe(false);
  });

  it("4. refuses to overwrite an existing non-null password_hash and preserves the user's OTP", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");

    const originalHash = await hashPassword("OriginalPassword!123");
    dbAccounts[0].password_hash = originalHash;

    const res = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "AttackerNewPassword!999",
          confirmPassword: "AttackerNewPassword!999",
          code: USER_A_PIN
        })
      })
    );

    expect(res.status).toBe(400);
    const body = await res.json();
    expect(body.error).toContain("already activated");
    expect(dbAccounts[0].password_hash).toBe(originalHash);
    expect(dbOtps[0].used).toBe(false);
  });

  it("5. serializes concurrent duplicate activation attempts on the same passwordless account so only one succeeds", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");

    // Even if two concurrent requests race to activate the same passwordless account
    const req1 = new Request("https://portal.lunaris-guild.test/api/auth/register", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        ign: USER_A_IGN,
        password: "ConcurrentPasswordAlpha!1",
        confirmPassword: "ConcurrentPasswordAlpha!1",
        code: USER_A_PIN
      })
    });
    const req2 = new Request("https://portal.lunaris-guild.test/api/auth/register", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        ign: USER_A_IGN,
        password: "ConcurrentPasswordBeta!2",
        confirmPassword: "ConcurrentPasswordBeta!2",
        code: USER_A_PIN
      })
    });

    const [res1, res2] = await Promise.all([postRegister(req1), postRegister(req2)]);
    const statuses = [res1.status, res2.status].sort((a, b) => a - b);

    // Exactly one succeeds (200) and the second is rejected (401 OTP consumed or 400 already activated)
    expect(statuses[0]).toBe(200);
    expect([400, 401]).toContain(statuses[1]);
    expect(dbAccounts).toHaveLength(1);
    expect(dbOtps[0].used).toBe(true);
  });

  it("6. rejects missing or ambiguous roster identities and blocks Inactive, Retired, or non-guild members from passwordless activation", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");

    // A. Ambiguous roster rows (two members with the same IGN and different discord_ids)
    dbMembers.push({
      id: "mem-a-duplicate",
      ign: USER_A_IGN,
      discord_id: "555444333222111000",
      discord_name: "duplicate_alpha",
      main_class: "Rune Knight",
      rank: "Member",
      status: "Active",
      main_team_assignment: "Team 1"
    });
    const ambigRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "StrongPassword123!",
          code: USER_A_PIN
        })
      })
    );
    expect(ambigRes.status).toBe(404);
    expect(dbAccounts[0].password_hash).toBeNull();
    dbMembers.pop();

    // B. Inactive member with existing passwordless account -> 403 inactive_member, OTP not burned
    dbMembers[0].status = "Inactive";
    const inactiveRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "StrongPassword123!",
          code: USER_A_PIN
        })
      })
    );
    expect(inactiveRes.status).toBe(403);
    expect((await inactiveRes.json()).code).toBe("inactive_member");
    expect(dbAccounts[0].password_hash).toBeNull();
    expect(dbOtps[0].used).toBe(false);

    // C. Non-guild member (Discord 404) -> 403 not_in_guild, OTP not burned
    dbMembers[0].status = "Active";
    discordStatusByUser[USER_A_DISCORD_ID] = 404;
    const nonGuildRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: "StrongPassword123!",
          code: USER_A_PIN
        })
      })
    );
    expect(nonGuildRes.status).toBe(403);
    expect((await nonGuildRes.json()).code).toBe("not_in_guild");
    expect(dbAccounts[0].password_hash).toBeNull();
    expect(dbOtps[0].used).toBe(false);
  });

  it("7. rolls back OTP consumption and preserves password_hash = null when DB persistence fails, allowing retry on recovery", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    try {
      // A. Pre-check DB outage returns 503 without burning OTP
      failWebAccountsLookup = true;
      const outageRes = await postRegister(
        new Request("https://portal.lunaris-guild.test/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            ign: USER_A_IGN,
            password: "StrongPassword123!",
            code: USER_A_PIN
          })
        })
      );
      expect(outageRes.status).toBe(503);
      expect(dbOtps[0].used).toBe(false);
      expect(dbAccounts[0].password_hash).toBeNull();
      failWebAccountsLookup = false;

      // B. Atomic redemption DB write failure rolls back OTP consumption (500)
      failRedeemDbWrite = true;
      const failWriteRes = await postRegister(
        new Request("https://portal.lunaris-guild.test/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            ign: USER_A_IGN,
            password: "StrongPassword123!",
            code: USER_A_PIN
          })
        })
      );
      expect(failWriteRes.status).toBe(500);
      expect(dbOtps[0].used).toBe(false);
      expect(dbAccounts[0].password_hash).toBeNull();
      expect(cookieJar.has(SESSION_COOKIE_NAME)).toBe(false);

      // C. Retry with the SAME PIN after DB recovery succeeds!
      const retryRes = await postRegister(
        new Request("https://portal.lunaris-guild.test/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            ign: USER_A_IGN,
            password: "StrongPassword123!",
            code: USER_A_PIN
          })
        })
      );
      expect(retryRes.status).toBe(200);
      expect(dbOtps[0].used).toBe(true);
      expect(dbAccounts[0].password_hash).toBeTruthy();
    } finally {
      errSpy.mockRestore();
    }
  });

  it("8. preserves full end-to-end compatibility across Discord OAuth, passwordless activation, password login, and OTP login", async () => {
    const { GET: getOAuthCallback } = await import("@/app/api/auth/discord/callback/route");
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { POST: postLogin } = await import("@/app/api/auth/login/route");

    // Start with empty web_accounts
    dbAccounts = [];

    // 1. User A signs in via Discord OAuth -> creates a passwordless web_accounts row (password_hash: null)
    const state = createSignedOAuthState("https://portal.lunaris-guild.test/api/auth/discord/callback");
    const oauthReq = new NextRequest(
      `https://portal.lunaris-guild.test/api/auth/discord/callback?code=oauth_code_1&state=${encodeURIComponent(state)}`,
      {
        headers: {
          cookie: `${OAUTH_STATE_COOKIE_NAME}=${state}`
        }
      }
    );
    const oauthRes = await getOAuthCallback(oauthReq);
    expect(oauthRes.status).toBe(302);
    expect(dbAccounts).toHaveLength(1);
    expect(dbAccounts[0].discord_id).toBe(USER_A_DISCORD_ID);
    expect(dbAccounts[0].password_hash).toBeNull();
    const createdAccountId = dbAccounts[0].id;

    // 2. User A activates a password via /api/auth/register using their 6-digit Discord PIN
    const activatedPassword = "OAuthThenPassword!2026";
    const regRes = await postRegister(
      new Request("https://portal.lunaris-guild.test/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: USER_A_IGN,
          password: activatedPassword,
          confirmPassword: activatedPassword,
          code: USER_A_PIN
        })
      })
    );
    expect(regRes.status).toBe(200);
    expect(dbAccounts).toHaveLength(1);
    expect(dbAccounts[0].id).toBe(createdAccountId);
    expect(dbAccounts[0].password_hash).toBeTruthy();

    // 3. User A signs in via /api/auth/login using their new password
    cookieJar.clear();
    const loginRes = await postLogin(
      new Request("https://portal.lunaris-guild.test/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ identifier: USER_A_IGN, password: activatedPassword })
      })
    );
    expect(loginRes.status).toBe(200);
  });
});
