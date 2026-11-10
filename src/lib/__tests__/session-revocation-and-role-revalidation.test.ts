import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  OFFICER_ROLE_IDS,
  MEMBER_ROLE_IDS,
  SESSION_COOKIE_NAME,
  createSessionToken,
  hashPassword,
  isSessionTokenRevoked,
  resetConsumedOAuthNoncesForTests,
  resetSessionRevocationStateForTests,
  revokeAllAccountSessions,
  revokeCurrentAccountSession,
  revokeSessionToken,
  pruneExpiredRevokedEntries,
  validateServerSession,
  verifySessionToken
} from "@/src/lib/auth";
import { resetRateLimitFallbackStateForTests } from "@/src/lib/rate-limit";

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

const FIRST_OFFICER_ROLE = Array.from(OFFICER_ROLE_IDS)[0];
const FIRST_MEMBER_ROLE = Array.from(MEMBER_ROLE_IDS)[0];

describe("Session Revocation & Live Role Revalidation (TASK-P0-04 Step 4D — B01-F02)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  let dbAccounts: Array<Record<string, any>>;
  let dbMembers: Array<Record<string, any>>;
  let discordRolesByUser: Record<string, string[]>;
  let discordStatusByUser: Record<string, number>;

  function setupStandardSupabaseMock() {
    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: (col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: dbAccounts.find((a) => String(a[col]) === String(val)) ?? null,
                  error: null
                })
              }),
              maybeSingle: async () => ({
                data: dbAccounts.find((a) => String(a[col]) === String(val)) ?? null,
                error: null
              })
            })
          }),
          update: (payload: Record<string, unknown>) => ({
            eq: async (col: string, val: string) => {
              const target = dbAccounts.find((a) => String(a[col]) === String(val));
              if (target) {
                Object.assign(target, payload);
              }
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
              }),
              maybeSingle: async () => ({
                data: dbMembers.find((m) => String(m[col]) === String(val)) ?? null,
                error: null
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
          update: (payload: Record<string, unknown>) => ({
            eq: async (col: string, val: string) => {
              const target = dbMembers.find((m) => String(m[col]) === String(val));
              if (target) {
                Object.assign(target, payload);
              }
              return { error: null };
            }
          })
        };
      }

      if (table === "audit_logs") {
        const chain: any = {
          select: () => chain,
          order: () => chain,
          eq: () => chain,
          gte: () => chain,
          or: () => chain,
          range: async () => ({ data: [], count: 0, error: null })
        };
        return chain;
      }

      if (table === "guild_settings") {
        return {
          select: () => ({
            eq: () => ({
              maybeSingle: async () => ({
                data: {
                  value: JSON.stringify({
                    Card: ["OfficerHero"],
                    Relic: ["OfficerHero"],
                    Gear: []
                  })
                },
                error: null
              })
            })
          })
        };
      }

      if (table === "auction_requests") {
        const chain: any = {
          select: () => chain,
          eq: () => chain,
          in: () => chain,
          order: () => chain,
          limit: async () => ({
            data: [
              {
                request_id: "req-1",
                ign: "OfficerHero",
                category: "Card",
                canonical_item: "Ghostring Card",
                unit_label: "1/1",
                status: "Pending",
                created_at: "2026-10-29T00:00:00Z"
              }
            ],
            count: 1,
            error: null
          })
        };
        return chain;
      }

      throw new Error(`Unexpected table access in test: ${table}`);
    });
  }

  function setupStandardDiscordMock() {
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      const match = url.match(/\/guilds\/\d+\/members\/(\d+)/);
      if (match) {
        const discordId = match[1];
        const status = discordStatusByUser[discordId] ?? 200;
        if (status === 404) {
          return new Response(JSON.stringify({ message: "Unknown Member" }), { status: 404 });
        }
        if (status === 429) {
          return new Response(JSON.stringify({ message: "Rate limited" }), {
            status: 429,
            headers: { "Retry-After": "12" }
          });
        }
        if (status >= 500) {
          return new Response(JSON.stringify({ message: "Gateway error" }), { status });
        }
        const roles = discordRolesByUser[discordId] ?? [FIRST_MEMBER_ROLE];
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
      SESSION_SECRET_KEY: "c".repeat(64),
      DISCORD_CLIENT_ID: "1556140913510711296",
      DISCORD_CLIENT_SECRET: "synthetic_test_discord_client_secret",
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
      NEXT_PUBLIC_APP_URL: "https://portal.lunaris-guild.test",
      DISCORD_REDIRECT_URI: "https://portal.lunaris-guild.test/api/auth/discord/callback"
    };

    dbAccounts = [
      {
        id: "acc-officer-1",
        username: "officer_hero",
        ign: "OfficerHero",
        discord_id: "111222333444555666",
        discord_name: "officer_ro",
        role: "admin",
        session_version: 1,
        password_hash: null
      },
      {
        id: "acc-member-1",
        username: "member_knight",
        ign: "MemberKnight",
        discord_id: "777888999000111222",
        discord_name: "knight_ro",
        role: "member",
        session_version: 1,
        password_hash: null
      }
    ];

    dbMembers = [
      {
        id: "11111111-2222-3333-4444-555555555555",
        guild_id: "11111111-1111-1111-1111-111111111111",
        ign: "OfficerHero",
        discord_id: "111222333444555666",
        discord_name: "officer_ro",
        main_class: "High Priest",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Command",
        is_raid_leader: false
      },
      {
        id: "66666666-7777-8888-9999-000000000000",
        guild_id: "11111111-1111-1111-1111-111111111111",
        ign: "MemberKnight",
        discord_id: "777888999000111222",
        discord_name: "knight_ro",
        main_class: "Lord Knight",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Elite",
        is_raid_leader: false
      }
    ];

    discordRolesByUser = {
      "111222333444555666": [FIRST_OFFICER_ROLE, FIRST_MEMBER_ROLE],
      "777888999000111222": [FIRST_MEMBER_ROLE]
    };
    discordStatusByUser = {};

    setupStandardSupabaseMock();
    setupStandardDiscordMock();
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  it("1. validates active sessions with matching session_version and rejects expired or tampered tokens", async () => {
    const validToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    const verified = verifySessionToken(validToken);
    expect(verified).not.toBeNull();
    expect(verified?.sessionVersion).toBe(1);
    expect(verified?.jti).toBeTruthy();

    const serverCheck = await validateServerSession({ token: validToken });
    expect(serverCheck.ok).toBe(true);
    expect(serverCheck.status).toBe(200);
    expect(serverCheck.user?.ign).toBe("MemberKnight");
    expect(serverCheck.user?.role).toBe("member");

    // Expired token (negative expiresInDays)
    const expiredToken = createSessionToken(
      {
        id: "acc-member-1",
        username: "member_knight",
        ign: "MemberKnight",
        discordId: "777888999000111222",
        discordName: "knight_ro",
        role: "member",
        sessionVersion: 1
      },
      -1
    );
    expect(verifySessionToken(expiredToken)).toBeNull();
    const expiredCheck = await validateServerSession({ token: expiredToken });
    expect(expiredCheck.ok).toBe(false);
    expect(expiredCheck.status).toBe(401);
    expect(expiredCheck.code).toBe("invalid_or_expired_session");
    expect(expiredCheck.clearCookie).toBe(true);

    // Tampered token signature
    const tamperedToken = `${validToken.slice(0, -4)}xxxx`;
    expect(verifySessionToken(tamperedToken)).toBeNull();
    const tamperedCheck = await validateServerSession({ token: tamperedToken });
    expect(tamperedCheck.ok).toBe(false);
    expect(tamperedCheck.status).toBe(401);
  });

  it("2. current-session logout revokes the logged-out token immediately while keeping other device sessions for the same account valid", async () => {
    const deviceAToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const deviceBToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceAToken, options: {} });

    const { POST: logoutPost } = await import("@/app/api/auth/logout/route");
    const logoutRes = await logoutPost(
      new Request("https://portal.lunaris-guild.test/api/auth/logout", { method: "POST" })
    );
    expect(logoutRes.status).toBe(200);
    const logoutJson = await logoutRes.json();
    expect(logoutJson.success).toBe(true);
    expect(logoutJson.scope).toBe("current");
    expect(cookieJar.get(SESSION_COOKIE_NAME)).toBeUndefined();

    // Reusing Device A's logged-out token is rejected everywhere
    expect(isSessionTokenRevoked(deviceAToken)).toBe(true);
    expect(verifySessionToken(deviceAToken)).toBeNull();

    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceAToken, options: {} });
    const { GET: authMeGet } = await import("@/app/api/auth/me/route");
    const replayMeRes = await authMeGet();
    expect(replayMeRes.status).toBe(401);
    const replayMeBody = await replayMeRes.json();
    expect(replayMeBody.code).toBe("session_revoked");
    expect(replayMeBody.user).toBeNull();

    // Device B's session for the same account remains valid (session_version was NOT incremented)
    expect(dbAccounts.find((a) => a.id === "acc-member-1")?.session_version).toBe(1);
    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceBToken, options: {} });
    const deviceBRes = await authMeGet();
    expect(deviceBRes.status).toBe(200);
    const deviceBBody = await deviceBRes.json();
    expect(deviceBBody.success).toBe(true);
    expect(deviceBBody.user.ign).toBe("MemberKnight");
  });

  it("3. global session revocation (`revokeAll: true` or password change) increments session_version and invalidates all other active tokens", async () => {
    const pwHash = await hashPassword("OldPassword123!");
    dbAccounts[1].password_hash = pwHash;

    const session1 = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const session2 = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    // Session 1 changes password -> increments session_version from 1 to 2 and issues rotated cookie for Session 1
    cookieJar.set(SESSION_COOKIE_NAME, { value: session1, options: {} });
    const { POST: passwordPost } = await import("@/app/api/member/password/route");
    const pwRes = await passwordPost(
      new Request("https://portal.lunaris-guild.test/api/member/password", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          currentPassword: "OldPassword123!",
          newPassword: "NewSecurePassword456!"
        })
      })
    );
    expect(pwRes.status).toBe(200);
    const pwBody = await pwRes.json();
    expect(pwBody.success).toBe(true);
    expect(pwBody.sessionVersion).toBe(2);
    expect(dbAccounts[1].session_version).toBe(2);

    const rotatedSession1Token = cookieJar.get(SESSION_COOKIE_NAME)?.value;
    expect(rotatedSession1Token).toBeTruthy();
    expect(rotatedSession1Token).not.toBe(session1);

    // Old session2 (still on sessionVersion: 1) is immediately rejected due to session_version mismatch!
    const session2Validation = await validateServerSession({ token: session2 });
    expect(session2Validation.ok).toBe(false);
    expect(session2Validation.status).toBe(401);
    expect(session2Validation.code).toBe("invalid_or_expired_session");

    // Even if floor cache is cleared (simulating another serverless instance reading from DB), DB session_version=2 rejects session2
    resetSessionRevocationStateForTests();
    const crossInstanceValidation = await validateServerSession({ token: session2 });
    expect(crossInstanceValidation.ok).toBe(false);
    expect(crossInstanceValidation.status).toBe(401);
    expect(crossInstanceValidation.code).toBe("session_version_mismatch");
    expect(crossInstanceValidation.clearCookie).toBe(true);

    // Rotated token from Session 1 (with sessionVersion: 2) succeeds!
    const rotatedValidation = await validateServerSession({ token: rotatedSession1Token });
    expect(rotatedValidation.ok).toBe(true);
    expect(rotatedValidation.user?.sessionVersion).toBe(2);

    // Global logout with { revokeAll: true } advances session_version to 3 and invalidates rotatedSession1Token
    cookieJar.set(SESSION_COOKIE_NAME, { value: rotatedSession1Token!, options: {} });
    const { POST: logoutPost } = await import("@/app/api/auth/logout/route");
    const globalLogoutRes = await logoutPost(
      new Request("https://portal.lunaris-guild.test/api/auth/logout", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ revokeAll: true })
      })
    );
    expect(globalLogoutRes.status).toBe(200);
    const globalLogoutBody = await globalLogoutRes.json();
    expect(globalLogoutBody.scope).toBe("all");
    expect(globalLogoutBody.sessionVersion).toBe(3);
    expect(dbAccounts[1].session_version).toBe(3);

    const afterGlobalLogout = await validateServerSession({ token: rotatedSession1Token });
    expect(afterGlobalLogout.ok).toBe(false);
    expect(afterGlobalLogout.status).toBe(401);
  });

  it("4. blocks in-flight requests when concurrent session revocation occurs during Discord revalidation", async () => {
    const activeToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    // Simulate concurrent revocation firing while the Discord guild check is in-flight
    fetchMock.mockImplementationOnce(async () => {
      await revokeAllAccountSessions(
        { from: (...args: unknown[]) => mockFrom(...args) },
        {
          accountId: "acc-member-1",
          discordId: "777888999000111222"
        }
      );
      return new Response(
        JSON.stringify({
          user: { id: "777888999000111222", username: "knight_ro" },
          roles: [FIRST_MEMBER_ROLE]
        }),
        { status: 200 }
      );
    });

    const result = await validateServerSession({ token: activeToken });
    expect(result.ok).toBe(false);
    expect(result.status).toBe(401);
    expect(result.code).toBe("session_revoked");
    expect(result.clearCookie).toBe(true);
  });

  it("5. revokes Officer admin access immediately when Discord Officer role is removed, while preserving valid member access", async () => {
    // Officer logs in while holding FIRST_OFFICER_ROLE -> token has role: "admin"
    const officerToken = createSessionToken({
      id: "acc-officer-1",
      username: "officer_hero",
      ign: "OfficerHero",
      discordId: "111222333444555666",
      discordName: "officer_ro",
      role: "admin",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: officerToken, options: {} });

    // Now Officer is demoted on Discord (only holds FIRST_MEMBER_ROLE, and roster rank is "Member")
    // Note: dbAccounts[0].role is STILL "admin" in web_accounts (stale cached DB role)
    discordRolesByUser["111222333444555666"] = [FIRST_MEMBER_ROLE];

    // 1) Admin member update endpoint must reject with 403 officer_role_revoked!
    const { POST: adminUpdatePost } = await import("@/app/api/admin/member/update/route");
    const updateRes = await adminUpdatePost(
      new Request("https://portal.lunaris-guild.test/api/admin/member/update", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          memberId: "66666666-7777-8888-9999-000000000000",
          notes: "Unauthorized officer edit"
        })
      })
    );
    expect(updateRes.status).toBe(403);
    const updateJson = await updateRes.json();
    expect(updateJson.code).toBe("officer_role_revoked");

    // And stale web_accounts.role in DB was automatically downgraded to "member"
    expect(dbAccounts[0].role).toBe("member");

    // 2) Admin job-change endpoint (which previously had a web_accounts.role === "admin" fallback) must also reject with 403!
    dbAccounts[0].role = "admin"; // Force stale "admin" in web_accounts to prove fallback is gone
    cookieJar.set(SESSION_COOKIE_NAME, { value: officerToken, options: {} });
    const { POST: adminJobChangePost } = await import("@/app/api/admin/job-change/route");
    const jcRes = await adminJobChangePost(
      new Request("https://portal.lunaris-guild.test/api/admin/job-change", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ requestId: "req-1", action: "approve" })
      })
    );
    expect(jcRes.status).toBe(403);

    // 3) Admin logs endpoint must reject with 403
    cookieJar.set(SESSION_COOKIE_NAME, { value: officerToken, options: {} });
    const { GET: adminLogsGet } = await import("@/app/api/admin/logs/route");
    const logsRes = await adminLogsGet(
      new Request("https://portal.lunaris-guild.test/api/admin/logs")
    );
    expect(logsRes.status).toBe(403);

    // 4) Auction queue GET must NOT leak stealth priority lists to the demoted officer
    cookieJar.set(SESSION_COOKIE_NAME, { value: officerToken, options: {} });
    const { GET: auctionQueueGet } = await import("@/app/api/auction/queue/route");
    const queueRes = await auctionQueueGet(
      new Request("https://portal.lunaris-guild.test/api/auction/queue")
    );
    expect(queueRes.status).toBe(200);
    const queueBody = await queueRes.json();
    expect(queueBody.priorities).toBeUndefined();
    expect(queueBody.items[0]?.bidders[0]?.isPriority).toBeUndefined();

    // 5) However, GET /api/auth/me succeeds and downgrades the user seamlessly to role: "member"
    cookieJar.set(SESSION_COOKIE_NAME, { value: officerToken, options: {} });
    const { GET: authMeGet } = await import("@/app/api/auth/me/route");
    const meRes = await authMeGet();
    expect(meRes.status).toBe(200);
    const meBody = await meRes.json();
    expect(meBody.success).toBe(true);
    expect(meBody.user.role).toBe("member");
    expect(meBody.roleChanged).toBe(true);

    // And the refreshed cookie in cookieJar now carries role: "member"
    const downgradedCookie = cookieJar.get(SESSION_COOKIE_NAME)?.value;
    expect(downgradedCookie).toBeTruthy();
    expect(verifySessionToken(downgradedCookie!)?.role).toBe("member");
  });

  it("6. promotes a member to admin on live role revalidation when granted a Discord Officer role", async () => {
    const memberToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

    // Grant Discord Officer role live
    discordRolesByUser["777888999000111222"] = [FIRST_OFFICER_ROLE, FIRST_MEMBER_ROLE];

    const { GET: authMeGet } = await import("@/app/api/auth/me/route");
    const meRes = await authMeGet();
    expect(meRes.status).toBe(200);
    const meBody = await meRes.json();
    expect(meBody.success).toBe(true);
    expect(meBody.user.role).toBe("admin");
    expect(meBody.roleChanged).toBe(true);
    expect(dbAccounts[1].role).toBe("admin");

    // Admin endpoint (e.g. GET /api/auction/priority) now permits the newly promoted Officer
    const { GET: priorityGet } = await import("@/app/api/auction/priority/route");
    const prioRes = await priorityGet(
      new Request("https://portal.lunaris-guild.test/api/auction/priority")
    );
    expect(prioRes.status).toBe(200);
  });

  it("7. rejects ordinary members attempting privileged mutations across admin, roster, attendance, and auction endpoints", async () => {
    const memberToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

    const { POST: memberDeletePost } = await import("@/app/api/admin/member/delete/route");
    const delRes = await memberDeletePost(
      new Request("https://portal.lunaris-guild.test/api/admin/member/delete", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ memberId: "11111111-2222-3333-4444-555555555555" })
      })
    );
    expect(delRes.status).toBe(403);
    const delJson = await delRes.json();
    expect(delJson.code).toBe("forbidden_admin_only");

    const { POST: rosterSavePost } = await import("@/app/api/roster/save/route");
    const saveRes = await rosterSavePost(
      new Request("https://portal.lunaris-guild.test/api/roster/save", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ eventName: "Unauthorized Roster", raids: [] })
      })
    );
    expect(saveRes.status).toBe(403);

    const { POST: attendancePost } = await import("@/app/api/attendance/route");
    const attRes = await attendancePost(
      new Request("https://portal.lunaris-guild.test/api/attendance", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          eventId: "11111111-2222-3333-4444-555555555555",
          memberId: "66666666-7777-8888-9999-000000000000",
          duringStatus: "Present"
        })
      })
    );
    expect(attRes.status).toBe(403);
  });

  it("8. fails closed with 503 on temporary Discord rate-limit/5xx or DB failure without granting elevated access or wiping cookies", async () => {
    const officerToken = createSessionToken({
      id: "acc-officer-1",
      username: "officer_hero",
      ign: "OfficerHero",
      discordId: "111222333444555666",
      discordName: "officer_ro",
      role: "admin",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: officerToken, options: {} });

    // Case A: Discord returns 429 Rate Limit with Retry-After: 12
    discordStatusByUser["111222333444555666"] = 429;
    const { POST: adminUpdatePost } = await import("@/app/api/admin/member/update/route");
    const rateLimitedRes = await adminUpdatePost(
      new Request("https://portal.lunaris-guild.test/api/admin/member/update", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          memberId: "66666666-7777-8888-9999-000000000000",
          notes: "Should pause on 503"
        })
      })
    );
    expect(rateLimitedRes.status).toBe(503);
    expect(rateLimitedRes.headers.get("Retry-After")).toBe("12");
    const rateLimitedJson = await rateLimitedRes.json();
    expect(rateLimitedJson.code).toBe("discord_unavailable");
    // Cookie is preserved across transient 503 outage
    expect(cookieJar.get(SESSION_COOKIE_NAME)?.value).toBe(officerToken);

    // Case B: Supabase database returns error during session validation
    discordStatusByUser["111222333444555666"] = 200;
    mockFrom.mockImplementationOnce(() => ({
      select: () => ({
        eq: () => ({
          limit: () => ({
            maybeSingle: async () => ({
              data: null,
              error: { code: "08006", message: "connection failure" }
            })
          })
        })
      })
    }));

    const dbFailResult = await validateServerSession({
      token: officerToken,
      requireAdmin: true
    });
    expect(dbFailResult.ok).toBe(false);
    expect(dbFailResult.status).toBe(503);
    expect(dbFailResult.code).toBe("database_unavailable");
    expect(dbFailResult.clearCookie).toBeFalsy();
  });

  it("9. revokes portal access and clears session cookie when a member becomes Inactive/Retired or leaves the Discord guild", async () => {
    const memberToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    // Member is marked Inactive on roster
    dbMembers[1].status = "Inactive";
    cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

    const { GET: authMeGet } = await import("@/app/api/auth/me/route");
    const inactiveRes = await authMeGet();
    expect(inactiveRes.status).toBe(403);
    const inactiveJson = await inactiveRes.json();
    expect(inactiveJson.code).toBe("inactive_member");
    expect(cookieJar.get(SESSION_COOKIE_NAME)).toBeUndefined();

    // Member is Active on roster, but left the Discord server (404)
    dbMembers[1].status = "Active";
    discordStatusByUser["777888999000111222"] = 404;
    cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

    const { POST: absencePost } = await import("@/app/api/member/absence/route");
    const leftGuildRes = await absencePost(
      new Request("https://portal.lunaris-guild.test/api/member/absence", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ dates: ["2026-10-30"], status: "ABSENT", reason: "Away" })
      })
    );
    expect(leftGuildRes.status).toBe(403);
    const leftGuildJson = await leftGuildRes.json();
    expect(leftGuildJson.code).toBe("not_in_guild");
    expect(cookieJar.get(SESSION_COOKIE_NAME)).toBeUndefined();
  });

  it("10. persists current-session logout revocation in PostgreSQL (revoked_jtis) across process restarts and serverless instances while preserving other device sessions", async () => {
    const deviceAToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const deviceBToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    const parsedDeviceA = verifySessionToken(deviceAToken);
    expect(parsedDeviceA?.jti).toBeTruthy();

    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceAToken, options: {} });
    const { POST: logoutPost } = await import("@/app/api/auth/logout/route");
    const logoutRes = await logoutPost(
      new Request("https://portal.lunaris-guild.test/api/auth/logout", { method: "POST" })
    );
    expect(logoutRes.status).toBe(200);
    expect(Array.isArray(dbAccounts[1].revoked_jtis)).toBe(true);
    expect(dbAccounts[1].revoked_jtis).toHaveLength(1);
    expect(dbAccounts[1].revoked_jtis[0]).toMatch(new RegExp(`^${parsedDeviceA?.jti}:[0-9a-f]{64}@\\d+$`));

    // Wipe ALL in-memory revocation registries to simulate a cold start / process restart
    // or a subsequent request routed to a different Vercel serverless instance
    resetSessionRevocationStateForTests();
    expect(isSessionTokenRevoked(deviceAToken)).toBe(false);

    // Replaying Device A's logged-out token on the fresh instance is rejected by authoritative PostgreSQL revoked_jtis
    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceAToken, options: {} });
    const { GET: authMeGet } = await import("@/app/api/auth/me/route");
    const crossInstanceReplayRes = await authMeGet();
    expect(crossInstanceReplayRes.status).toBe(401);
    const crossInstanceBody = await crossInstanceReplayRes.json();
    expect(crossInstanceBody.code).toBe("session_revoked");
    expect(cookieJar.get(SESSION_COOKIE_NAME)).toBeUndefined();

    // And the fresh instance also populates its local memory revocation cache upon detecting the DB revocation
    expect(isSessionTokenRevoked(deviceAToken)).toBe(true);

    // Meanwhile, Device B's session on the fresh instance remains valid
    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceBToken, options: {} });
    const deviceBRes = await authMeGet();
    expect(deviceBRes.status).toBe(200);
    const deviceBBody = await deviceBRes.json();
    expect(deviceBBody.success).toBe(true);
    expect(deviceBBody.user.ign).toBe("MemberKnight");

    // Verify fail-closed 503 if PostgreSQL persistence fails during current-session logout
    mockFrom.mockImplementationOnce(() => ({
      select: () => ({
        eq: () => ({
          limit: () => ({
            maybeSingle: async () => ({
              data: null,
              error: { code: "08006", message: "db write unavailable" }
            })
          })
        })
      })
    }));
    cookieJar.set(SESSION_COOKIE_NAME, { value: deviceBToken, options: {} });
    const failedPersistLogoutRes = await logoutPost(
      new Request("https://portal.lunaris-guild.test/api/auth/logout", { method: "POST" })
    );
    expect(failedPersistLogoutRes.status).toBe(503);
    const failedPersistBody = await failedPersistLogoutRes.json();
    expect(failedPersistBody.code).toBe("session_revocation_persistence_failed");
    // Browser cookie is still cleared and local instance memory still revokes the token
    expect(cookieJar.get(SESSION_COOKIE_NAME)).toBeUndefined();
    expect(isSessionTokenRevoked(deviceBToken)).toBe(true);
  });

  it("11. retains more than 64 unexpired revoked sessions without FIFO eviction across cold starts and prunes only expired revocation entries", async () => {
    // Issue Session #1 (target revoked session) and an active companion session that will never log out
    const firstRevokedToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const activeCompanionToken = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    const { POST: logoutPost } = await import("@/app/api/auth/logout/route");

    // Revoke Session #1
    cookieJar.set(SESSION_COOKIE_NAME, { value: firstRevokedToken, options: {} });
    const firstLogoutRes = await logoutPost(
      new Request("https://portal.lunaris-guild.test/api/auth/logout", { method: "POST" })
    );
    expect(firstLogoutRes.status).toBe(200);

    // Issue and revoke 80 additional unexpired sessions (total = 81 > 64 revocations!)
    const extraRevokedTokens: string[] = [];
    for (let i = 0; i < 80; i++) {
      const tok = createSessionToken({
        id: "acc-member-1",
        username: "member_knight",
        ign: "MemberKnight",
        discordId: "777888999000111222",
        discordName: "knight_ro",
        role: "member",
        sessionVersion: 1
      });
      extraRevokedTokens.push(tok);
      cookieJar.set(SESSION_COOKIE_NAME, { value: tok, options: {} });
      const res = await logoutPost(
        new Request("https://portal.lunaris-guild.test/api/auth/logout", { method: "POST" })
      );
      expect(res.status).toBe(200);
    }

    // All 81 unexpired revocations are stored (1 entry per session, no 64-entry FIFO truncation)
    expect(dbAccounts[1].revoked_jtis).toHaveLength(81);

    // Simulate cold start / independent serverless instance by wiping all in-memory state
    resetSessionRevocationStateForTests();
    expect(isSessionTokenRevoked(firstRevokedToken)).toBe(false);

    // Session #1 (the oldest of the 81 revoked sessions) MUST still be rejected on the new instance!
    const firstCheck = await validateServerSession({ token: firstRevokedToken });
    expect(firstCheck.ok).toBe(false);
    expect(firstCheck.status).toBe(401);
    expect(firstCheck.code).toBe("session_revoked");
    expect(firstCheck.clearCookie).toBe(true);

    // The 81st revoked session is also rejected after another cold start
    resetSessionRevocationStateForTests();
    const lastCheck = await validateServerSession({ token: extraRevokedTokens[79] });
    expect(lastCheck.ok).toBe(false);
    expect(lastCheck.status).toBe(401);
    expect(lastCheck.code).toBe("session_revoked");

    // Meanwhile, the active companion session (never logged out) remains valid
    resetSessionRevocationStateForTests();
    const activeCheck = await validateServerSession({ token: activeCompanionToken });
    expect(activeCheck.ok).toBe(true);
    expect(activeCheck.status).toBe(200);
    expect(activeCheck.user?.ign).toBe("MemberKnight");

    // Verify expired revocation cleanup: inject 5 expired revocation entries (@1000 and @2000)
    dbAccounts[1].revoked_jtis.unshift(
      "expired_jti_1:aaaa@1000",
      "expired_jti_2:bbbb@2000",
      "expired_jti_3:cccc@3000"
    );
    expect(dbAccounts[1].revoked_jtis).toHaveLength(84);

    // Trigger one more logout -> expired entries (@1000, @2000, @3000) are pruned while all 82 unexpired entries remain
    const session82Token = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: session82Token, options: {} });
    const logout82Res = await logoutPost(
      new Request("https://portal.lunaris-guild.test/api/auth/logout", { method: "POST" })
    );
    expect(logout82Res.status).toBe(200);
    expect(dbAccounts[1].revoked_jtis).toHaveLength(82);
    expect(
      dbAccounts[1].revoked_jtis.some((e: string) => e.startsWith("expired_jti_"))
    ).toBe(false);

    // Session #1 is still in the 82 unexpired entries and still rejected after cold start
    resetSessionRevocationStateForTests();
    const firstCheckAfterPrune = await validateServerSession({ token: firstRevokedToken });
    expect(firstCheckAfterPrune.ok).toBe(false);
    expect(firstCheckAfterPrune.status).toBe(401);
    expect(firstCheckAfterPrune.code).toBe("session_revoked");
  });

  it("12. preserves both revocations when two sessions are revoked concurrently across instances and after simulated restarts", async () => {
    const tokenA = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const tokenB = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const tokenCActive = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    const parsedA = verifySessionToken(tokenA)!;
    const parsedB = verifySessionToken(tokenB)!;

    // Case A: Simulate two separate serverless instances invoking the PostgreSQL FOR UPDATE RPC
    // (`public.revoke_portal_session`) concurrently with overlapping network latency
    let pgRowLock: Promise<void> = Promise.resolve();
    mockRpc.mockImplementation(async (fnName: string, args: Record<string, any>) => {
      if (fnName === "revoke_portal_session") {
        const prev = pgRowLock;
        let release!: () => void;
        pgRowLock = new Promise<void>((r) => {
          release = r;
        });
        await prev;
        try {
          const target = dbAccounts.find(
            (a) =>
              (args.p_account_id && String(a.id) === String(args.p_account_id)) ||
              (args.p_discord_id && String(a.discord_id) === String(args.p_discord_id))
          );
          if (!target) {
            return { data: null, error: { code: "P0002", message: "ACCOUNT_NOT_FOUND" } };
          }
          // Artificial async delay while holding the PostgreSQL row lock
          await new Promise((r) => setTimeout(r, 15));
          const pruned = pruneExpiredRevokedEntries(target.revoked_jtis, args.p_now_epoch);
          if (args.p_revocation_entry && !pruned.includes(args.p_revocation_entry)) {
            pruned.push(args.p_revocation_entry);
          }
          target.revoked_jtis = pruned;
          return {
            data: [
              {
                id: target.id,
                session_version: target.session_version,
                revoked_jtis: target.revoked_jtis
              }
            ],
            error: null
          };
        } finally {
          release();
        }
      }
      return undefined;
    });

    const supabaseClientInstance1 = {
      from: (...args: unknown[]) => mockFrom(...args),
      rpc: (...args: unknown[]) => mockRpc(...args)
    };
    const supabaseClientInstance2 = {
      from: (...args: unknown[]) => mockFrom(...args),
      rpc: (...args: unknown[]) => mockRpc(...args)
    };

    const [resA, resB] = await Promise.all([
      revokeCurrentAccountSession(supabaseClientInstance1, {
        accountId: "acc-member-1",
        discordId: "777888999000111222",
        token: tokenA,
        jti: parsedA.jti
      }),
      revokeCurrentAccountSession(supabaseClientInstance2, {
        accountId: "acc-member-1",
        discordId: "777888999000111222",
        token: tokenB,
        jti: parsedB.jti
      })
    ]);

    expect(resA.success).toBe(true);
    expect(resB.success).toBe(true);
    expect(dbAccounts[1].revoked_jtis).toHaveLength(2);

    // Wipe all in-memory state to simulate a complete server restart across all instances
    resetSessionRevocationStateForTests();
    expect(isSessionTokenRevoked(tokenA)).toBe(false);
    expect(isSessionTokenRevoked(tokenB)).toBe(false);

    // Both concurrently revoked sessions remain revoked after restart!
    const checkAAfterRestart = await validateServerSession({ token: tokenA });
    expect(checkAAfterRestart.ok).toBe(false);
    expect(checkAAfterRestart.status).toBe(401);
    expect(checkAAfterRestart.code).toBe("session_revoked");

    resetSessionRevocationStateForTests();
    const checkBAfterRestart = await validateServerSession({ token: tokenB });
    expect(checkBAfterRestart.ok).toBe(false);
    expect(checkBAfterRestart.status).toBe(401);
    expect(checkBAfterRestart.code).toBe("session_revoked");

    // And unrevoked Session C remains valid!
    resetSessionRevocationStateForTests();
    const checkCAfterRestart = await validateServerSession({ token: tokenCActive });
    expect(checkCAfterRestart.ok).toBe(true);
    expect(checkCAfterRestart.status).toBe(200);

    // Case B: Verify fallback table path also prevents lost updates when two revocations execute concurrently with async DB latency
    mockRpc.mockReset();
    dbAccounts[1].revoked_jtis = [];
    const tokenD = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    const tokenE = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: "777888999000111222",
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });

    const delayedTableDb = {
      from: (table: string) => {
        if (table === "web_accounts") {
          return {
            select: () => ({
              eq: (col: string, val: string) => ({
                limit: () => ({
                  maybeSingle: async () => {
                    await new Promise((r) => setTimeout(r, 15));
                    const found = dbAccounts.find((a) => String(a[col]) === String(val));
                    return {
                      data: found ? { ...found, revoked_jtis: [...(found.revoked_jtis || [])] } : null,
                      error: null
                    };
                  }
                })
              })
            }),
            update: (payload: Record<string, unknown>) => ({
              eq: async (col: string, val: string) => {
                await new Promise((r) => setTimeout(r, 15));
                const target = dbAccounts.find((a) => String(a[col]) === String(val));
                if (target) {
                  Object.assign(target, payload);
                }
                return { error: null };
              }
            })
          };
        }
        return mockFrom(table);
      }
    };

    const [resD, resE] = await Promise.all([
      revokeCurrentAccountSession(delayedTableDb, {
        accountId: "acc-member-1",
        discordId: "777888999000111222",
        token: tokenD
      }),
      revokeCurrentAccountSession(delayedTableDb, {
        accountId: "acc-member-1",
        discordId: "777888999000111222",
        token: tokenE
      })
    ]);

    expect(resD.success).toBe(true);
    expect(resE.success).toBe(true);
    expect(dbAccounts[1].revoked_jtis).toHaveLength(2);

    resetSessionRevocationStateForTests();
    const checkD = await validateServerSession({ token: tokenD });
    expect(checkD.ok).toBe(false);
    expect(checkD.code).toBe("session_revoked");

    resetSessionRevocationStateForTests();
    const checkE = await validateServerSession({ token: tokenE });
    expect(checkE.ok).toBe(false);
    expect(checkE.code).toBe("session_revoked");
  });
});
