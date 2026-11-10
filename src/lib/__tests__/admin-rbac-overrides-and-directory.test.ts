import { describe, it, expect, beforeEach, vi } from "vitest";

const cookieJar = new Map<string, { value: string; options: Record<string, unknown> }>();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => {
      const hit = cookieJar.get(name);
      return hit ? { name, value: hit.value } : undefined;
    },
    set: (name: string, value: string, options: Record<string, unknown> = {}) => {
      cookieJar.set(name, { value, options });
    },
    delete: (name: string) => {
      cookieJar.delete(name);
    }
  }))
}));

const auditLogCalls: any[] = [];
vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn(async (entry: any) => {
    auditLogCalls.push(entry);
  }),
  extractClientIp: vi.fn(() => "127.0.0.1")
}));

let dbAccounts: any[] = [];
let dbMembers: any[] = [];

const mockFrom = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockFrom(...args)
  }
}));

const TEST_GUILD_ID = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";
const MEMBER_ROLE_ID = "1475452499806191687";
const OFFICER_ROLE_ID = "1475452465392418908";

describe("Administrator Management RBAC Overrides, Pre-Appointments & Identity Merge", () => {
  let discordRolesByUser: Record<string, string[] | null> = {};

  beforeEach(async () => {
    cookieJar.clear();
    auditLogCalls.length = 0;
    mockFrom.mockReset();

    process.env.SESSION_SECRET = "test_secret_32_bytes_minimum_length_for_hmac_sha256!";
    process.env.DISCORD_BOT_TOKEN = "mock_bot_token";
    process.env.DISCORD_GUILD_ID = "1475449435363938489";
    process.env.DISCORD_MEMBER_ROLE_IDS = MEMBER_ROLE_ID;
    process.env.DISCORD_OFFICER_ROLE_IDS = OFFICER_ROLE_ID;

    discordRolesByUser = {
      "233825012019232768": [OFFICER_ROLE_ID], // meowi (owner)
      "111111111111111111": [MEMBER_ROLE_ID],  // normal active member (NO Discord Officer role)
      "222222222222222222": [OFFICER_ROLE_ID, MEMBER_ROLE_ID], // live Discord Officer
      "333333333333333333": [MEMBER_ROLE_ID],  // unregistered active member
      "1371719522192461886": [MEMBER_ROLE_ID]  // remapped Senku Discord ID
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        const match = url.match(/\/guilds\/[^/]+\/members\/(\d+)/);
        if (match) {
          const did = match[1];
          const roles = discordRolesByUser[did];
          if (!roles) {
            return new Response(JSON.stringify({ message: "Unknown Member" }), { status: 404 });
          }
          return new Response(
            JSON.stringify({
              user: { id: did, username: `user_${did.slice(-4)}` },
              roles
            }),
            { status: 200 }
          );
        }
        return new Response("Not Found", { status: 404 });
      })
    );

    dbAccounts = [
      {
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discord_id: "233825012019232768",
        discord_name: "meowi",
        role: "superadmin",
        role_override: null,
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-10-25T00:00:00Z",
        last_login_at: "2026-11-05T00:00:00Z"
      },
      {
        id: "acc-normal-member",
        username: "saymyname",
        ign: "SayMyNamE",
        discord_id: "111111111111111111",
        discord_name: "saymyname_dc",
        member_id: "mem-1",
        role: "member",
        role_override: null,
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-10-26T00:00:00Z",
        last_login_at: "2026-11-04T00:00:00Z"
      },
      {
        id: "acc-discord-officer",
        username: "joshii",
        ign: "上帝Joshii",
        discord_id: "222222222222222222",
        discord_name: "joshii_dc",
        member_id: "mem-2",
        role: "admin",
        role_override: null,
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-10-26T00:00:00Z",
        last_login_at: "2026-11-04T00:00:00Z"
      },
      {
        id: "acc-stale-senku",
        username: "senku",
        ign: "Senku",
        discord_id: "386845916008677376",
        discord_name: "old_senku",
        member_id: null,
        password_hash: "$2b$10$oldPasswordHashShouldBeWipedOnRebind",
        role: "admin",
        role_override: "admin",
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-10-27T00:00:00Z",
        last_login_at: "2026-10-27T00:00:00Z"
      }
    ];

    dbMembers = [
      {
        id: "mem-1",
        guild_id: TEST_GUILD_ID,
        ign: "SayMyNamE",
        discord_id: "111111111111111111",
        discord_name: "saymyname_dc",
        main_class: "High Priest",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Party 1"
      },
      {
        id: "mem-2",
        guild_id: TEST_GUILD_ID,
        ign: "上帝Joshii",
        discord_id: "222222222222222222",
        discord_name: "joshii_dc",
        main_class: "High Wizard",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Party 1"
      },
      {
        id: "mem-3-unregistered",
        guild_id: TEST_GUILD_ID,
        ign: "DUCK",
        discord_id: "333333333333333333",
        discord_name: "duck_dc",
        main_class: "Assassin Cross",
        rank: "Member",
        status: "Active",
        main_team_assignment: "BOT MVP"
      },
      {
        id: "mem-4-senku",
        guild_id: TEST_GUILD_ID,
        ign: "Senku",
        discord_id: "1371719522192461886",
        discord_name: "new_senku_dc",
        main_class: "Assassin Cross",
        rank: "Member",
        status: "Active",
        main_team_assignment: "BOT MVP"
      }
    ];

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            order: () => ({
              data: dbAccounts,
              error: null
            }),
            eq: (col: string, val: string) => {
              const matches = dbAccounts.filter((a) => String(a[col] ?? "") === String(val));
              return {
                maybeSingle: async () => ({
                  data: matches[0] ?? null,
                  error: matches.length > 1 ? { code: "PGRST116" } : null
                }),
                limit: () => ({
                  maybeSingle: async () => ({
                    data: matches[0] ?? null,
                    error: matches.length > 1 ? { code: "PGRST116" } : null
                  }),
                  then: (resolve: any) => resolve({ data: matches, error: null })
                }),
                then: (resolve: any) => resolve({ data: matches, error: null })
              };
            }
          }),
          insert: (payload: Record<string, unknown>) => ({
            select: () => ({
              single: async () => {
                const created = {
                  id: `acc-pre-${dbAccounts.length + 1}`,
                  session_version: 1,
                  revoked_jtis: [],
                  created_at: new Date().toISOString(),
                  ...payload
                };
                dbAccounts.push(created);
                return { data: created, error: null };
              }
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
          }),
          delete: () => ({
            eq: async (col: string, val: string) => {
              dbAccounts = dbAccounts.filter((a) => String(a[col]) !== String(val));
              return { error: null };
            }
          })
        };
      }

      if (table === "members") {
        return {
          select: () => {
            const chain: any = {
              eq: (col: string, val: string) => {
                const matches = dbMembers.filter((m) => String(m[col] ?? "") === String(val));
                return {
                  maybeSingle: async () => ({ data: matches[0] ?? null, error: null }),
                  limit: () => ({
                    maybeSingle: async () => ({ data: matches[0] ?? null, error: null }),
                    then: (resolve: any) => resolve({ data: matches, error: null })
                  }),
                  then: (resolve: any) => resolve({ data: matches, error: null })
                };
              },
              ilike: (col: string, val: string) => {
                const matches = dbMembers.filter(
                  (m) => String(m[col] ?? "").toLowerCase() === String(val).toLowerCase()
                );
                return {
                  limit: () => ({
                    maybeSingle: async () => ({ data: matches[0] ?? null, error: null }),
                    then: (resolve: any) => resolve({ data: matches, error: null })
                  })
                };
              },
              then: (resolve: any) => resolve({ data: dbMembers, error: null })
            };
            return chain;
          }
        };
      }

      if (table === "guilds") {
        return {
          select: () => ({
            eq: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: { id: TEST_GUILD_ID }, error: null })
              })
            }),
            order: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: { id: TEST_GUILD_ID }, error: null })
              })
            })
          })
        };
      }

      return {
        select: () => ({
          eq: () => ({ maybeSingle: async () => ({ data: null, error: null }) })
        })
      };
    });

    const { resetSessionRevocationStateForTests } = await import("@/src/lib/auth");
    resetSessionRevocationStateForTests();
  });

  it("1. persists Web Admin appointment (Set Admin) across validateServerSession WITHOUT any Discord Officer role, while still enforcing Guild/Roster gate", async () => {
    const {
      createSessionToken,
      invalidateGuildRevalidationCache,
      validateServerSession,
      SESSION_COOKIE_NAME
    } = await import("@/src/lib/auth");
    const { POST: postAdminRoles } = await import("@/app/api/admin/roles/route");

    const ownerToken = createSessionToken({
      id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
      username: "meowi",
      ign: "mͥeoͣwͫi",
      discordId: "233825012019232768",
      discordName: "meowi",
      role: "superadmin",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: ownerToken, options: {} });

    // Appoint SayMyNamE (who does NOT have OFFICER_ROLE_ID on Discord) as Web Admin
    const promoteRes = await postAdminRoles(
      new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-normal-member",
          newRole: "admin"
        })
      })
    );
    expect(promoteRes.status).toBe(200);

    const promotedAcc = dbAccounts.find((a) => a.id === "acc-normal-member");
    expect(promotedAcc?.role).toBe("admin");
    expect(promotedAcc?.role_override).toBe("admin");
    expect(promotedAcc?.session_version).toBe(2);

    // Issue fresh session token for SayMyNamE and verify validateServerSession({ requireAdmin: true }) SUCCEEDS without Discord Officer role!
    const memberAdminToken = createSessionToken({
      id: "acc-normal-member",
      username: "saymyname",
      ign: "SayMyNamE",
      discordId: "111111111111111111",
      discordName: "saymyname_dc",
      role: "admin",
      sessionVersion: 2
    });

    invalidateGuildRevalidationCache("111111111111111111");
    const sessionCheck = await validateServerSession({
      token: memberAdminToken,
      requireAdmin: true
    });
    expect(sessionCheck.ok).toBe(true);
    if (sessionCheck.ok) {
      expect(sessionCheck.user?.role).toBe("admin");
    }
    expect(promotedAcc?.role).toBe("admin");

    // Security invariant: if SayMyNamE goes Inactive on roster, role_override MUST NOT bypass roster gate!
    dbMembers[0].status = "Inactive";
    invalidateGuildRevalidationCache("111111111111111111");
    const inactiveCheck = await validateServerSession({
      token: memberAdminToken,
      requireAdmin: true
    });
    expect(inactiveCheck.ok).toBe(false);
    if (!inactiveCheck.ok) {
      expect(inactiveCheck.status).toBe(403);
      expect(inactiveCheck.code).toBe("inactive_member");
    }
  });

  it("2. enforces emergency Web Revoke (role_override='member') even when target still holds Discord Officer role, and restores via discord_sync", async () => {
    const {
      createSessionToken,
      invalidateGuildRevalidationCache,
      validateServerSession,
      SESSION_COOKIE_NAME
    } = await import("@/src/lib/auth");
    const { POST: postAdminRoles } = await import("@/app/api/admin/roles/route");

    const ownerToken = createSessionToken({
      id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
      username: "meowi",
      ign: "mͥeoͣwͫi",
      discordId: "233825012019232768",
      discordName: "meowi",
      role: "superadmin",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: ownerToken, options: {} });

    // Revoke Joshii's web admin while Joshii STILL holds OFFICER_ROLE_ID on Discord
    const revokeRes = await postAdminRoles(
      new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-discord-officer",
          newRole: "member"
        })
      })
    );
    expect(revokeRes.status).toBe(200);

    const officerAcc = dbAccounts.find((a) => a.id === "acc-discord-officer");
    expect(officerAcc?.role).toBe("member");
    expect(officerAcc?.role_override).toBe("member");
    expect(officerAcc?.session_version).toBe(2);

    // Even with a fresh v2 token claiming admin, validateServerSession blocks admin access!
    const freshOfficerToken = createSessionToken({
      id: "acc-discord-officer",
      username: "joshii",
      ign: "上帝Joshii",
      discordId: "222222222222222222",
      discordName: "joshii_dc",
      role: "admin",
      sessionVersion: 2
    });

    invalidateGuildRevalidationCache("222222222222222222");
    const adminDenied = await validateServerSession({
      token: freshOfficerToken,
      requireAdmin: true
    });
    expect(adminDenied.ok).toBe(false);
    if (!adminDenied.ok) {
      expect(adminDenied.status).toBe(403);
    }

    // Now reset Joshii back to Discord Sync ("discord_sync")
    cookieJar.set(SESSION_COOKIE_NAME, { value: ownerToken, options: {} });
    const syncRes = await postAdminRoles(
      new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-discord-officer",
          newRole: "discord_sync"
        })
      })
    );
    expect(syncRes.status).toBe(200);
    expect(officerAcc?.role_override).toBeNull();
    expect(officerAcc?.session_version).toBe(3);

    const syncedToken = createSessionToken({
      id: "acc-discord-officer",
      username: "joshii",
      ign: "上帝Joshii",
      discordId: "222222222222222222",
      discordName: "joshii_dc",
      role: "admin",
      sessionVersion: 3
    });
    invalidateGuildRevalidationCache("222222222222222222");
    const adminRestored = await validateServerSession({
      token: syncedToken,
      requireAdmin: true
    });
    expect(adminRestored.ok).toBe(true);
    if (adminRestored.ok) {
      expect(adminRestored.user?.role).toBe("admin");
    }
  });

  it("3. surfaces unregisteredMembers + identityMismatch in GET /api/admin/roles, pre-appoints unregistered active members, and safely merges mismatched accounts without password takeover", async () => {
    const { createSessionToken, SESSION_COOKIE_NAME } = await import("@/src/lib/auth");
    const {
      GET: getAdminRoles,
      POST: postAdminRoles,
      PATCH: patchAdminRoles
    } = await import("@/app/api/admin/roles/route");

    const ownerToken = createSessionToken({
      id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
      username: "meowi",
      ign: "mͥeoͣwͫi",
      discordId: "233825012019232768",
      discordName: "meowi",
      role: "superadmin",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: ownerToken, options: {} });

    // 1) GET /api/admin/roles lists DUCK + Senku(1371...) as unregistered, and flags stale senku(3868...) as identityMismatch!
    const listRes = await getAdminRoles(new Request("http://localhost:3000/api/admin/roles"));
    expect(listRes.status).toBe(200);
    const listJson = await listRes.json();

    expect(listJson.accounts.length).toBe(4);
    const staleSenku = listJson.accounts.find((a: any) => a.id === "acc-stale-senku");
    expect(staleSenku.rosterLinked).toBe(false);
    expect(staleSenku.identityMismatch).toEqual({
      memberId: "mem-4-senku",
      memberIgn: "Senku",
      memberDiscordId: "1371719522192461886"
    });
    expect(listJson.unregisteredMembers.map((m: any) => m.ign)).toEqual(["DUCK", "Senku"]);
    expect(listJson.summary.mismatchCount).toBe(1);
    expect(listJson.summary.notSignedInCount).toBe(2);

    // 2) Pre-appoint DUCK (who has never signed in yet) as Web Admin
    const preRes = await postAdminRoles(
      new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetMemberId: "mem-3-unregistered",
          newRole: "admin"
        })
      })
    );
    expect(preRes.status).toBe(200);
    const preJson = await preRes.json();
    expect(preJson.preProvisioned).toBe(true);
    const duckAcc = dbAccounts.find((a) => a.discord_id === "333333333333333333");
    expect(duckAcc).toBeDefined();
    expect(duckAcc?.role).toBe("admin");
    expect(duckAcc?.role_override).toBe("admin");
    expect(duckAcc?.password_hash).toBeNull();
    expect(duckAcc?.last_login_at).toBeNull();

    // 3) Merge stale Senku account onto active roster Senku Discord ID — must preserve account ID, clear password_hash & role_override, and bump session_version!
    const mergeRes = await patchAdminRoles(
      new Request("http://localhost:3000/api/admin/roles", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-stale-senku"
        })
      })
    );
    expect(mergeRes.status).toBe(200);

    const mergedSenku = dbAccounts.find((a) => a.id === "acc-stale-senku");
    expect(mergedSenku?.username).toBe("senku");
    expect(mergedSenku?.discord_id).toBe("1371719522192461886");
    expect(mergedSenku?.member_id).toBe("mem-4-senku");
    expect(mergedSenku?.password_hash).toBeNull(); // Anti-takeover invariant!
    expect(mergedSenku?.role).toBe("member");
    expect(mergedSenku?.role_override).toBeNull();
    expect(mergedSenku?.session_version).toBe(2);

    // 4) Re-fetch GET /api/admin/roles -> 0 mismatches, 0 unregistered members!
    const listAfterRes = await getAdminRoles(new Request("http://localhost:3000/api/admin/roles"));
    const listAfterJson = await listAfterRes.json();
    expect(listAfterJson.summary.mismatchCount).toBe(0);
    expect(listAfterJson.summary.notSignedInCount).toBe(0);
  });
});
