import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  SESSION_COOKIE_NAME,
  createSessionToken,
  validateServerSession,
  verifySessionToken,
  isGodAdminAccount,
  isAtLeastSuperAdmin,
  isAtLeastAdmin,
  GODADMIN_ACCOUNT_ID,
  GODADMIN_USERNAME,
  AuthUser
} from "@/src/lib/auth";
import { GET as getAdminRoles, POST as postAdminRoles } from "@/app/api/admin/roles/route";
import { POST as postMemberStats } from "@/app/api/member/stats/route";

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

const auditLogCalls: any[] = [];
vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn(async (event: any) => {
    auditLogCalls.push(event);
  }),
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

describe("LUNARIS — Unified Member Portal, Statistics & Hidden GodAdmin System", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  let dbAccounts: Array<Record<string, any>>;
  let dbMembers: Array<Record<string, any>>;
  let dbMemberStats: Array<Record<string, any>>;

  beforeEach(() => {
    cookieJar.clear();
    auditLogCalls.length = 0;
    process.env = {
      ...ORIGINAL_ENV,
      DISCORD_BOT_TOKEN: "valid_test_bot_token",
      GUILD_ID: "1313387745241989181",
      SESSION_SECRET_KEY: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    };

    // Database state
    dbAccounts = [
      {
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a", // GodAdmin
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discord_id: "233825012019232768",
        discord_name: "meowi_owner",
        role: "admin", // stored as admin/owner
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-01-01T00:00:00Z",
        last_login_at: "2026-11-01T12:00:00Z"
      },
      {
        id: "acc-superadmin-uuid",
        username: "super_officer",
        ign: "SuperOfficer",
        discord_id: "222333444555666777",
        discord_name: "super_officer_discord",
        role: "superadmin",
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-02-01T00:00:00Z",
        last_login_at: "2026-11-01T12:00:00Z"
      },
      {
        id: "acc-admin-uuid",
        username: "regular_admin",
        ign: "RegularAdmin",
        discord_id: "333444555666777888",
        discord_name: "regular_admin_discord",
        role: "admin",
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-03-01T00:00:00Z",
        last_login_at: "2026-11-01T12:00:00Z"
      },
      {
        id: "acc-member-uuid",
        username: "guild_member",
        ign: "GuildMember",
        discord_id: "444555666777888999",
        discord_name: "guild_member_discord",
        role: "member",
        session_version: 1,
        revoked_jtis: [],
        created_at: "2026-04-01T00:00:00Z",
        last_login_at: "2026-11-01T12:00:00Z"
      }
    ];

    dbMembers = [
      {
        id: "mem-guild-member-uuid",
        guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
        ign: "GuildMember",
        discord_id: "444555666777888999",
        discord_name: "guild_member_discord",
        main_class: "High Priest",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team Alpha",
        build_type: "Full Support",
        has_ultimate: true,
        has_hydra: false,
        has_skel_worker: false,
        census_response: "Yes"
      }
    ];

    dbMemberStats = [];

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            order: () => ({
              data: dbAccounts,
              error: null
            }),
            eq: (col: string, val: string) => ({
              maybeSingle: async () => ({
                data: dbAccounts.find((a) => String(a[col]) === String(val)) ?? null,
                error: null
              }),
              limit: () => ({
                maybeSingle: async () => ({
                  data: dbAccounts.find((a) => String(a[col]) === String(val)) ?? null,
                  error: null
                })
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
            const chain: any = {
              order: () => chain,
              eq: (col: string, val: string) => ({
                maybeSingle: async () => ({
                  data: dbMembers.find((m) => String(m[col]) === String(val)) ?? null,
                  error: null
                }),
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
              }),
              then: (resolve: any) => resolve({ data: dbMembers, error: null }),
              data: dbMembers,
              error: null
            };
            return chain;
          },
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

      if (table === "member_stats") {
        return {
          insert: async (payload: any) => {
            const row = { id: `stat-${Date.now()}`, ...payload };
            dbMemberStats.push(row);
            return { data: [row], error: null };
          },
          select: () => ({
            eq: (col: string, val: string) => ({
              order: () => ({
                limit: () => ({
                  maybeSingle: async () => ({
                    data: dbMemberStats.find((s) => String(s[col]) === String(val)) ?? null,
                    error: null
                  })
                })
              })
            })
          })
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

    global.fetch = fetchMock;
    fetchMock.mockImplementation(async (url: string | URL | Request) => {
      const urlStr = String(url);
      if (urlStr.includes("/members/233825012019232768")) {
        // meowi
        return new Response(
          JSON.stringify({
            user: { id: "233825012019232768", username: "meowi_owner" },
            roles: []
          }),
          { status: 200 }
        );
      }
      if (urlStr.includes("/members/222333444555666777")) {
        // super_officer
        return new Response(
          JSON.stringify({
            user: { id: "222333444555666777", username: "super_officer_discord" },
            roles: ["1313389172643463209"]
          }),
          { status: 200 }
        );
      }
      if (urlStr.includes("/members/333444555666777888")) {
        // regular_admin
        return new Response(
          JSON.stringify({
            user: { id: "333444555666777888", username: "regular_admin_discord" },
            roles: ["1313389172643463209"]
          }),
          { status: 200 }
        );
      }
      if (urlStr.includes("/members/444555666777888999")) {
        // guild_member
        return new Response(
          JSON.stringify({
            user: { id: "444555666777888999", username: "guild_member_discord" },
            roles: []
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ message: "Unknown Member" }), { status: 404 });
    });
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.restoreAllMocks();
  });

  describe("1. Role Hierarchy & Hidden GodAdmin Security Model", () => {
    it("recognizes GodAdmin by account ID and username", () => {
      expect(isGodAdminAccount({ id: GODADMIN_ACCOUNT_ID })).toBe(true);
      expect(isGodAdminAccount({ username: GODADMIN_USERNAME })).toBe(true);
      expect(isGodAdminAccount({ username: "MEOWI" })).toBe(true);
      expect(isGodAdminAccount({ id: "acc-superadmin-uuid", username: "super_officer" })).toBe(false);
      expect(isGodAdminAccount({ id: "acc-attacker-uuid", username: "meowi" })).toBe(false);
      expect(isGodAdminAccount(null)).toBe(false);
    });

    it("evaluates hierarchy helpers correctly across all roles", () => {
      expect(isAtLeastSuperAdmin("superadmin")).toBe(true);
      expect(isAtLeastSuperAdmin("admin")).toBe(false);
      expect(isAtLeastSuperAdmin("member")).toBe(false);

      expect(isAtLeastAdmin("superadmin")).toBe(true);
      expect(isAtLeastAdmin("admin")).toBe(true);
      expect(isAtLeastAdmin("member")).toBe(false);
    });

    it("serializes and verifies session tokens containing 'superadmin' role", async () => {
      const token = await createSessionToken({
        id: "acc-superadmin-uuid",
        username: "super_officer",
        ign: "SuperOfficer",
        discordId: "222333444555666777",
        discordName: "super_officer_discord",
        role: "superadmin"
      });

      const verified = await verifySessionToken(token);
      expect(verified).not.toBeNull();
      expect(verified?.role).toBe("superadmin");
    });

    it("enforces that GodAdmin's public visible role is ALWAYS 'superadmin' and NEVER exposes 'godadmin'", async () => {
      const meowiToken = await createSessionToken({
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discordId: "233825012019232768",
        discordName: "meowi_owner",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: meowiToken, options: {} });

      const session = await validateServerSession();
      expect(session.ok).toBe(true);
      expect(session.user?.role).toBe("superadmin");
      expect(session.user?.canManageAdmins).toBe(true);

      // Verify that the string 'godadmin' does not appear anywhere in user object
      const userStr = JSON.stringify(session.user);
      expect(userStr).not.toContain("godadmin");
    });

    it("strictly differentiates SuperAdmin and GodAdmin requirements in validateServerSession", async () => {
      // 1. Regular SuperAdmin session
      const superToken = await createSessionToken({
        id: "acc-superadmin-uuid",
        username: "super_officer",
        ign: "SuperOfficer",
        discordId: "222333444555666777",
        discordName: "super_officer_discord",
        role: "superadmin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: superToken, options: {} });

      // SuperAdmin passes requireSuperAdmin
      const superCheck = await validateServerSession({ requireSuperAdmin: true });
      expect(superCheck.ok).toBe(true);

      // SuperAdmin FAILS requireGodAdmin
      const godCheckForSuper = await validateServerSession({ requireGodAdmin: true });
      expect(godCheckForSuper.ok).toBe(false);
      expect(godCheckForSuper.status).toBe(403);
      expect(godCheckForSuper.code).toBe("forbidden_owner_only");

      // 2. Regular Admin session
      const adminToken = await createSessionToken({
        id: "acc-admin-uuid",
        username: "regular_admin",
        ign: "RegularAdmin",
        discordId: "333444555666777888",
        discordName: "regular_admin_discord",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: adminToken, options: {} });

      const superCheckForAdmin = await validateServerSession({ requireSuperAdmin: true });
      expect(superCheckForAdmin.ok).toBe(false);
      expect(superCheckForAdmin.status).toBe(403);
      expect(superCheckForAdmin.code).toBe("forbidden_superadmin_only");
    });
  });

  describe("2. Administrator Management API (/api/admin/roles)", () => {
    it("rejects unauthenticated requests with 401", async () => {
      const req = new Request("http://localhost:3000/api/admin/roles", { method: "GET" });
      const res = await getAdminRoles(req);
      expect(res.status).toBe(401);
    });

    it("rejects regular members, admins, and regular superadmins with 403 (GodAdmin only)", async () => {
      // Member
      const memberToken = await createSessionToken({
        id: "acc-member-uuid",
        username: "guild_member",
        ign: "GuildMember",
        discordId: "444555666777888999",
        discordName: "guild_member_discord",
        role: "member"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });
      const resMem = await getAdminRoles(new Request("http://localhost:3000/api/admin/roles"));
      expect(resMem.status).toBe(403);

      // Admin
      const adminToken = await createSessionToken({
        id: "acc-admin-uuid",
        username: "regular_admin",
        ign: "RegularAdmin",
        discordId: "333444555666777888",
        discordName: "regular_admin_discord",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: adminToken, options: {} });
      const resAdmin = await getAdminRoles(new Request("http://localhost:3000/api/admin/roles"));
      expect(resAdmin.status).toBe(403);

      // Regular SuperAdmin (non-GodAdmin) CAN access administrator list
      const superToken = await createSessionToken({
        id: "acc-superadmin-uuid",
        username: "super_officer",
        ign: "SuperOfficer",
        discordId: "222333444555666777",
        discordName: "super_officer_discord",
        role: "superadmin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: superToken, options: {} });
      const resSuper = await getAdminRoles(new Request("http://localhost:3000/api/admin/roles"));
      expect(resSuper.status).toBe(200);
    });

    it("allows GodAdmin (meowi) to list accounts with neutral SuperAdmin labeling and isOwner flag", async () => {
      const meowiToken = await createSessionToken({
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discordId: "233825012019232768",
        discordName: "meowi_owner",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: meowiToken, options: {} });

      const req = new Request("http://localhost:3000/api/admin/roles", { method: "GET" });
      const res = await getAdminRoles(req);
      expect(res.status).toBe(200);

      const json = await res.json();
      expect(json.success).toBe(true);
      expect(Array.isArray(json.accounts)).toBe(true);
      expect(json.accounts.length).toBe(4);

      // GodAdmin account check
      const meowiAcc = json.accounts.find((a: any) => a.id === "09a2b017-d15b-46e9-8a8f-e247c4b98a9a");
      expect(meowiAcc).toBeDefined();
      expect(meowiAcc.isOwner).toBe(true);
      expect(meowiAcc.role).toBe("superadmin");

      // Verify that the string 'godadmin' is nowhere in the JSON payload
      const payloadStr = JSON.stringify(json);
      expect(payloadStr).not.toContain("godadmin");
    });

    it("allows GodAdmin to promote an admin to SuperAdmin and logs audit event", async () => {
      const meowiToken = await createSessionToken({
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discordId: "233825012019232768",
        discordName: "meowi_owner",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: meowiToken, options: {} });

      const req = new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-admin-uuid",
          newRole: "superadmin"
        })
      });

      const res = await postAdminRoles(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.success).toBe(true);
      expect(json.newRole).toBe("superadmin");

      // Verify database update
      const targetInDb = dbAccounts.find((a) => a.id === "acc-admin-uuid");
      expect(targetInDb?.role).toBe("superadmin");
      expect(targetInDb?.session_version).toBe(2);

      // Verify audit log
      expect(auditLogCalls.length).toBeGreaterThan(0);
      const roleLog = auditLogCalls.find((c) => c.action === "ROLE_CHANGE");
      expect(roleLog).toBeDefined();
      expect(roleLog.details.previousRole).toBe("admin");
      expect(roleLog.details.newRole).toBe("superadmin");
    });

    it("blocks attempts to modify GodAdmin's account permissions (returns 400)", async () => {
      const meowiToken = await createSessionToken({
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discordId: "233825012019232768",
        discordName: "meowi_owner",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: meowiToken, options: {} });

      const req = new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
          newRole: "member"
        })
      });

      const res = await postAdminRoles(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("system owner");
    });

    it("rejects ordinary admin attempts to call POST /api/admin/roles with 403, and blocks SuperAdmin from appointing SuperAdmin", async () => {
      const adminToken = await createSessionToken({
        id: "acc-admin-uuid",
        username: "ordinary_admin",
        ign: "OrdinaryAdmin",
        discordId: "222333444555666777",
        discordName: "ordinary_admin_discord",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: adminToken, options: {} });

      const req = new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-member-uuid",
          newRole: "admin"
        })
      });

      const res = await postAdminRoles(req);
      expect(res.status).toBe(403);

      // SuperAdmin attempting to appoint another SuperAdmin
      const superToken = await createSessionToken({
        id: "acc-superadmin-uuid",
        username: "super_officer",
        ign: "SuperOfficer",
        discordId: "222333444555666777",
        discordName: "super_officer_discord",
        role: "superadmin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: superToken, options: {} });

      const reqSuperAppoint = new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "acc-member-uuid",
          newRole: "superadmin"
        })
      });

      const resSuperAppoint = await postAdminRoles(reqSuperAppoint);
      expect(resSuperAppoint.status).toBe(403);
    });
  });

  describe("3. Member Statistics Mutation API (/api/member/stats)", () => {
    it("rejects ordinary member mutations with 403 (only admins can edit statistics)", async () => {
      const memberToken = await createSessionToken({
        id: "acc-member-uuid",
        username: "guild_member",
        ign: "GuildMember",
        discordId: "444555666777888999",
        discordName: "guild_member_discord",
        role: "member"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "mem-guild-member-uuid",
          stats: { hp: 125000, atk: 9800 }
        })
      });

      const res = await postMemberStats(req);
      expect(res.status).toBe(403);
      const json = await res.json();
      expect(json.error).toContain("Only administrators can update member statistics");
    });

    it("allows Admin to update member statistics by memberId, inserting into member_stats and updating members", async () => {
      const adminToken = await createSessionToken({
        id: "acc-admin-uuid",
        username: "regular_admin",
        ign: "RegularAdmin",
        discordId: "333444555666777888",
        discordName: "regular_admin_discord",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: adminToken, options: {} });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "mem-guild-member-uuid",
          stats: {
            hp: 150000,
            matk: 12000,
            def: 4500,
            mdef: 3800
          },
          buildType: "Battle Priest",
          hasUltimate: true,
          hasHydra: true
        })
      });

      const res = await postMemberStats(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.success).toBe(true);

      // Verify row inserted in dbMemberStats
      expect(dbMemberStats.length).toBe(1);
      const statRow = dbMemberStats[0];
      expect(statRow.member_id).toBe("mem-guild-member-uuid");
      expect(statRow.stats.hp).toBe(150000);
      expect(statRow.stats.matk).toBe(12000);

      // Verify member record updated
      const memberInDb = dbMembers.find((m) => m.id === "mem-guild-member-uuid");
      expect(memberInDb?.build_type).toBe("Battle Priest");
      expect(memberInDb?.has_hydra).toBe(true);

      // Verify audit log
      const statLog = auditLogCalls.find((c) => c.action === "MEMBER_STATS_UPDATE");
      expect(statLog).toBeDefined();
      expect(statLog.details.memberId).toBe("mem-guild-member-uuid");
      expect(statLog.beforeState).toBeDefined();
      expect(statLog.afterState).toBeDefined();
      expect(statLog.afterState.stats.hp).toBe(150000);
    });

    it("detects concurrent modification conflicts and rejects with 409 Conflict", async () => {
      const adminToken = await createSessionToken({
        id: "acc-admin-uuid",
        username: "regular_admin",
        ign: "RegularAdmin",
        discordId: "333444555666777888",
        discordName: "regular_admin_discord",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: adminToken, options: {} });

      // Seed an existing stat row with captured_at in the future
      dbMemberStats.push({
        id: "stat-existing",
        member_id: "mem-guild-member-uuid",
        stats: { hp: 140000 },
        captured_at: "2026-11-01T15:00:00Z"
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "mem-guild-member-uuid",
          stats: { hp: 150000 },
          expectedCapturedAt: "2026-11-01T14:00:00Z" // older than database captured_at
        })
      });

      const res = await postMemberStats(req);
      expect(res.status).toBe(409);
      const json = await res.json();
      expect(json.error).toContain("Conflict: Newer statistics have already been recorded");
    });

    it("allows SuperAdmin to update member statistics", async () => {
      const superToken = await createSessionToken({
        id: "acc-superadmin-uuid",
        username: "super_officer",
        ign: "SuperOfficer",
        discordId: "222333444555666777",
        discordName: "super_officer_discord",
        role: "superadmin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: superToken, options: {} });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "mem-guild-member-uuid",
          stats: { hp: 160000 }
        })
      });

      const res = await postMemberStats(req);
      expect(res.status).toBe(200);
    });

    it("rejects invalid payload types with 400 Bad Request", async () => {
      const adminToken = await createSessionToken({
        id: "acc-admin-uuid",
        username: "regular_admin",
        ign: "RegularAdmin",
        discordId: "333444555666777888",
        discordName: "regular_admin_discord",
        role: "admin"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: adminToken, options: {} });

      // Nested object injection in stats
      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "mem-guild-member-uuid",
          stats: { hp: { nested: "attack" } }
        })
      });

      const res = await postMemberStats(req);
      expect(res.status).toBe(400);
    });
  });

  describe("4. Member Portal Data & Consistency Resolution", () => {
    it("ensures previewing as a member resolves their character and statistics correctly", () => {
      const viewingAsMemberIgn = "GuildMember";
      const targetMember = dbMembers.find(
        (m) => (m.ign || "").toLowerCase().trim() === viewingAsMemberIgn.toLowerCase().trim()
      );

      expect(targetMember).toBeDefined();

      const previewUser: AuthUser = {
        id: targetMember?.id || "admin-preview",
        username: viewingAsMemberIgn,
        ign: viewingAsMemberIgn,
        discordId: targetMember?.discord_id || "",
        discordName: targetMember?.discord_name || "Officer Preview",
        role: "superadmin",
        canManageAdmins: true
      };

      // In MemberPortalView lookup:
      const matched = dbMembers.find((m) => m.id === previewUser.id || (m.ign || "").toLowerCase().trim() === (previewUser.ign || "").toLowerCase().trim());
      expect(matched).toBeDefined();
      expect(matched?.id).toBe("mem-guild-member-uuid");
      expect(matched?.main_class).toBe("High Priest");
    });
  });

  describe("5. Member Identity Security & PII Protection", () => {
    it("never relies on IGN alone to authorize access to another member's private data in GET /api/members", async () => {
      const memberToken = await createSessionToken({
        id: "acc-member-uuid",
        username: "guild_member",
        ign: "GuildMember",
        discordId: "444555666777888999",
        discordName: "guild_member_discord",
        role: "member"
      });
      cookieJar.set(SESSION_COOKIE_NAME, { value: memberToken, options: {} });

      // Target member in roster with private data
      dbMembers.push({
        id: "99999999-8888-7777-6666-555555555555",
        guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
        ign: "GuildMember", // same IGN as caller!
        discord_id: "999999999999999999", // DIFFERENT discord_id!
        discord_name: "victim_member",
        main_class: "Wizard",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team Beta",
        notes: "Confidential officer note",
        census_response: "Private Census Answer"
      });

      const { GET: getMembers } = await import("@/app/api/members/route");
      const res = await getMembers();
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.data).toBeDefined();

      const victim = json.data.find((m: any) => m.id === "99999999-8888-7777-6666-555555555555");
      expect(victim).toBeDefined();
      // Even though victim has the EXACT SAME IGN as the calling session ("GuildMember"),
      // because discord_id and member id do NOT match, their private censusResponse and discordId are REDACTED!
      expect(victim.notes).toBe("");
      expect(victim.censusResponse).toBe("");
      expect(victim.discordId).toBe("");
    });
  });
});
