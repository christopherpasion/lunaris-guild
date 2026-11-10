import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  SESSION_COOKIE_NAME,
  createSessionToken,
  validateServerSession,
  verifySessionToken
} from "@/src/lib/auth";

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

describe("LUNARIS — Admin Portal Authentication & Session Validation", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  let dbAccounts: Array<Record<string, any>>;
  let dbMembers: Array<Record<string, any>>;
  let selectCallsOnMembers: string[];

  beforeEach(() => {
    cookieJar.clear();
    selectCallsOnMembers = [];
    process.env = {
      ...ORIGINAL_ENV,
      DISCORD_BOT_TOKEN: "valid_test_bot_token",
      GUILD_ID: "1313387745241989181",
      SESSION_SECRET_KEY: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    };

    // Database state: meowi is an admin with NO record in dbMembers (not among the 150 guild members)
    dbAccounts = [
      {
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discord_id: "233825012019232768",
        discord_name: "meowi_admin",
        role: "admin",
        session_version: 1,
        revoked_jtis: []
      },
      {
        id: "acc-member-active",
        username: "solank",
        ign: "Solank",
        discord_id: "555666777888999000",
        discord_name: "solank_member",
        role: "member",
        session_version: 1,
        revoked_jtis: []
      },
      {
        id: "acc-unregistered-user",
        username: "random_user",
        ign: "RandomUser",
        discord_id: "111122223333444455",
        discord_name: "random_discord",
        role: "member",
        session_version: 1,
        revoked_jtis: []
      }
    ];

    // Authoritative 150-member guild roster: meowi is NOT in public.members
    dbMembers = [
      {
        id: "mem-solank-uuid",
        guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
        ign: "Solank",
        discord_id: "555666777888999000",
        discord_name: "solank_member",
        main_class: "Archmage",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team Alpha"
      }
    ];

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
          select: (columns: string) => {
            selectCallsOnMembers.push(columns);
            return {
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
            };
          }
        };
      }

      return {
        select: () => ({
          eq: () => ({
            maybeSingle: async () => ({ data: null, error: null })
          })
        })
      };
    });

    // Mock global fetch for Discord API calls
    global.fetch = fetchMock;
    fetchMock.mockImplementation(async (url: string | URL | Request) => {
      const urlStr = String(url);
      if (urlStr.includes("/members/233825012019232768")) {
        // meowi Discord check
        return new Response(
          JSON.stringify({
            user: { id: "233825012019232768", username: "meowi_admin" },
            roles: []
          }),
          { status: 200 }
        );
      }
      if (urlStr.includes("/members/555666777888999000")) {
        // solank Discord check
        return new Response(
          JSON.stringify({
            user: { id: "555666777888999000", username: "solank_member" },
            roles: ["1313387745241989182"] // Member role
          }),
          { status: 200 }
        );
      }
      if (urlStr.includes("/members/111122223333444455")) {
        // unregistered user Discord check (in guild but not on roster)
        return new Response(
          JSON.stringify({
            user: { id: "111122223333444455", username: "random_discord" },
            roles: ["1313387745241989182"]
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ message: "Not Found" }), { status: 404 });
    });
  });

  afterEach(() => {
    process.env = ORIGINAL_ENV;
    vi.restoreAllMocks();
  });

  it("1. Legitimate administrator without a members row: session validation succeeds with role: admin and OfficerException", async () => {
    const adminToken = createSessionToken({
      id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
      username: "meowi",
      ign: "mͥeoͣwͫi",
      discordId: "233825012019232768",
      discordName: "meowi_admin",
      role: "admin",
      sessionVersion: 1
    });

    const result = await validateServerSession({
      token: adminToken,
      requireAdmin: true
    });

    expect(result.ok).toBe(true);
    expect(result.status).toBe(200);
    expect(result.user?.role).toBe("superadmin");
    expect(result.user?.username).toBe("meowi");
    expect(result.user?.ign).toBe("mͥeoͣwͫi");
    expect(result.member).toBeNull(); // Confirms meowi has no public.members record
  });

  it("2. Registered guild member: session validation succeeds with member-level privileges and memberDetails", async () => {
    const memberToken = createSessionToken({
      id: "acc-member-active",
      username: "solank",
      ign: "Solank",
      discordId: "555666777888999000",
      discordName: "solank_member",
      role: "member",
      sessionVersion: 1
    });

    const result = await validateServerSession({
      token: memberToken,
      requireAdmin: false
    });

    expect(result.ok).toBe(true);
    expect(result.status).toBe(200);
    expect(result.user?.role).toBe("member");
    expect(result.user?.username).toBe("solank");
    expect(result.member?.ign).toBe("Solank");
    expect(result.member?.status).toBe("Active");

    // Member attempting to access admin-only operation is rejected
    const adminResult = await validateServerSession({
      token: memberToken,
      requireAdmin: true
    });
    expect(adminResult.ok).toBe(false);
    expect(adminResult.status).toBe(403);
    expect(adminResult.code).toBe("forbidden_admin_only");
  });

  it("3. Unregistered ordinary account: rejected with HTTP 403 not_on_roster", async () => {
    const unregisteredToken = createSessionToken({
      id: "acc-unregistered-user",
      username: "random_user",
      ign: "RandomUser",
      discordId: "111122223333444455",
      discordName: "random_discord",
      role: "member",
      sessionVersion: 1
    });

    const result = await validateServerSession({
      token: unregisteredToken,
      requireAdmin: false
    });

    expect(result.ok).toBe(false);
    expect(result.status).toBe(403);
    expect(result.code).toBe("not_on_roster");
  });

  it("4. Forged administrator claims: cookie tampering claiming role: admin is overridden by server-verified role", async () => {
    // Ordinary member crafts a malicious token claiming role: "admin"
    const forgedToken = createSessionToken({
      id: "acc-member-active",
      username: "solank",
      ign: "Solank",
      discordId: "555666777888999000",
      discordName: "solank_member",
      role: "admin", // FORGED role claim!
      sessionVersion: 1
    });

    // Server queries public.web_accounts where solank's actual role is "member"
    const result = await validateServerSession({
      token: forgedToken,
      requireAdmin: true
    });

    // Admin-required verification MUST FAIL because server role governs
    expect(result.ok).toBe(false);
    expect(result.status).toBe(403);
    expect(result.user?.role).toBe("member"); // Demoted to verified member role
  });

  it("5. Expired or revoked administrator session: correctly rejected with HTTP 401", async () => {
    // A: Expired administrator token (iat and exp in the past)
    const expiredToken = createSessionToken(
      {
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discordId: "233825012019232768",
        discordName: "meowi_admin",
        role: "admin",
        sessionVersion: 1
      },
      -1 // Negative expiry forces immediate expiration
    );

    const expiredResult = await validateServerSession({ token: expiredToken });
    expect(expiredResult.ok).toBe(false);
    expect(expiredResult.status).toBe(401);
    expect(expiredResult.code).toBe("invalid_or_expired_session");

    // B: Revoked session version (account password reset or security revocation)
    dbAccounts[0].session_version = 2; // Database is at version 2

    const oldVersionToken = createSessionToken({
      id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
      username: "meowi",
      ign: "mͥeoͣwͫi",
      discordId: "233825012019232768",
      discordName: "meowi_admin",
      role: "admin",
      sessionVersion: 1 // Stale version 1
    });

    const versionMismatchResult = await validateServerSession({ token: oldVersionToken });
    expect(versionMismatchResult.ok).toBe(false);
    expect(versionMismatchResult.status).toBe(401);
    expect(versionMismatchResult.code).toBe("session_version_mismatch");
  });

  it("6. Member lookup query execution: queries only valid columns, omitting nonexistent columns", async () => {
    const adminToken = createSessionToken({
      id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
      username: "meowi",
      ign: "mͥeoͣwͫi",
      discordId: "233825012019232768",
      discordName: "meowi_admin",
      role: "admin",
      sessionVersion: 1
    });

    await validateServerSession({ token: adminToken });

    expect(selectCallsOnMembers.length).toBeGreaterThan(0);
    for (const selectQuery of selectCallsOnMembers) {
      // Must NOT request the 5 nonexistent columns that previously broke PostgREST schema cache
      expect(selectQuery).not.toContain("is_raid_leader");
      expect(selectQuery).not.toContain("power_score");
      expect(selectQuery).not.toContain("alternate_class");
      expect(selectQuery).not.toContain("alt_power_score");
      expect(selectQuery).not.toContain("activity_2026_03_22");

      // Must request valid schema columns
      expect(selectQuery).toContain("ign");
      expect(selectQuery).toContain("discord_id");
    }
  });
});
