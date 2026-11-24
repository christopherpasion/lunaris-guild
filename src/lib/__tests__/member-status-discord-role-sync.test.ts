import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const { mockSupabase, mockDiscordCalls } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn(),
    },
    mockDiscordCalls: {
      addedRoles: [] as Array<{ guildId: string; userId: string; roleId: string }>,
      removedRoles: [] as Array<{ guildId: string; userId: string; roleId: string }>,
      purgedDmUsers: [] as string[],
      memberRolesByUser: {} as Record<string, string[]>,
      guildRoles: [
        { id: "1526892371487227924", name: "Member - RONW" },
        { id: "1340143822113476650", name: "ROMC Member" },
        { id: "1356638905910296749", name: "Visitor" },
        { id: "1313389172643463209", name: "Officer" },
        { id: "role-ws-ronw", name: "Whitesmith" },
        { id: "role-sniper-ronw", name: "Sniper" },
        { id: "role-hp-romc", name: "High Priest - ROMC" },
        { id: "role-hp-ronw", name: "High Priest" },
      ],
    },
  };
});

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  invalidateGuildRevalidationCache: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) =>
    new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
      status: validated.status || 401,
      headers: { "Content-Type": "application/json" },
    })
  ),
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase,
  supabaseAdmin: mockSupabase,
}));

vi.mock("@/src/lib/discord-rest", () => ({
  getDiscordGuildMember: vi.fn(async (_guildId: string, userId: string) => {
    const roles = mockDiscordCalls.memberRolesByUser[userId];
    if (!roles) {
      return new Response(JSON.stringify({ message: "Unknown Member" }), { status: 404 });
    }
    return new Response(JSON.stringify({ roles }), { status: 200 });
  }),
  getDiscordGuildRoles: vi.fn(async () => {
    return new Response(JSON.stringify(mockDiscordCalls.guildRoles), { status: 200 });
  }),
  addDiscordMemberRole: vi.fn(async (guildId: string, userId: string, roleId: string) => {
    mockDiscordCalls.addedRoles.push({ guildId, userId, roleId });
    return new Response(null, { status: 204 });
  }),
  removeDiscordMemberRole: vi.fn(async (guildId: string, userId: string, roleId: string) => {
    mockDiscordCalls.removedRoles.push({ guildId, userId, roleId });
    return new Response(null, { status: 204 });
  }),
  purgeDiscordBotDmsForUser: vi.fn(async (userId: string) => {
    mockDiscordCalls.purgedDmUsers.push(userId);
    return 2;
  }),
}));

import { validateServerSession } from "@/src/lib/auth";
import { POST as updateMemberRoute } from "@/app/api/admin/member/update/route";
import { POST as confirmImportRoute } from "@/app/api/admin/members/import/confirm/route";

describe("Symmetric Discord Role Sync on Inactive <-> Active Transitions", () => {
  const originalBotToken = process.env.DISCORD_BOT_TOKEN;
  const originalApplyEnv = process.env.ENABLE_GUILD_IMPORT_APPLY;

  const adminUser = {
    id: "admin-uuid-1",
    ign: "OfficerAdmin",
    username: "officer_admin",
    role: "admin",
    discordId: "999888777666555444",
    discordName: "officer_admin",
  };

  beforeEach(() => {
    vi.clearAllMocks();
    process.env.DISCORD_BOT_TOKEN = "test-bot-token";
    process.env.ENABLE_GUILD_IMPORT_APPLY = "true";
    mockDiscordCalls.addedRoles = [];
    mockDiscordCalls.removedRoles = [];
    mockDiscordCalls.purgedDmUsers = [];
    mockDiscordCalls.memberRolesByUser = {};
  });

  afterEach(() => {
    if (originalBotToken !== undefined) process.env.DISCORD_BOT_TOKEN = originalBotToken;
    else delete process.env.DISCORD_BOT_TOKEN;
    if (originalApplyEnv !== undefined) process.env.ENABLE_GUILD_IMPORT_APPLY = originalApplyEnv;
    else delete process.env.ENABLE_GUILD_IMPORT_APPLY;
  });

  it("1. Edit Member (Inactive -> Active) re-adds @Member - RONW, removes @Visitor, and syncs RONW Class Role", async () => {
    const memberId = "adc3c1db-c1ba-44b7-ab45-9e67f5eedcee";
    const discordId = "1208861515487125504";
    mockDiscordCalls.memberRolesByUser[discordId] = ["1356638905910296749", "role-sniper-ronw"]; // Visitor + stale Sniper

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: adminUser,
      member: { id: "m-admin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          maybeSingle: vi.fn().mockResolvedValue({
            data: {
              id: memberId,
              ign: "PATS",
              main_class: "Whitesmith",
              status: "Inactive",
              guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
              discord_id: discordId,
            },
            error: null,
          }),
        };
      }
      return { select: vi.fn().mockReturnThis(), eq: vi.fn().mockReturnThis() };
    });

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        member: {
          id: memberId,
          ign: "PATS",
          main_class: "Whitesmith",
          status: "Active",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          discord_id: discordId,
        },
      },
      error: null,
    });

    const req = new Request("https://www.lunaris-guild.online/api/admin/member/update", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://www.lunaris-guild.online",
      },
      body: JSON.stringify({ memberId, status: "Active" }),
    });

    const res = await updateMemberRoute(req);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.success).toBe(true);

    expect(mockDiscordCalls.addedRoles.map((c) => c.roleId)).toEqual([
      "1526892371487227924", // @Member - RONW
      "role-ws-ronw",        // @Whitesmith
    ]);
    expect(mockDiscordCalls.removedRoles.map((c) => c.roleId)).toEqual([
      "1356638905910296749", // @Visitor removed
      "role-sniper-ronw",    // stale @Sniper removed
    ]);
  });

  it("2. Edit Member (Inactive -> Active) respects ROMC 1-division exclusivity", async () => {
    const memberId = "eeee1111-2222-3333-4444-555566667777";
    const discordId = "237149629093904385";
    mockDiscordCalls.memberRolesByUser[discordId] = ["1340143822113476650"]; // Holds @ROMC Member

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: adminUser,
      member: { id: "m-admin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation(() => ({
      select: vi.fn().mockReturnThis(),
      eq: vi.fn().mockReturnThis(),
      maybeSingle: vi.fn().mockResolvedValue({
        data: {
          id: memberId,
          ign: "RomcPilot",
          main_class: "High Priest",
          status: "Inactive",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          discord_id: discordId,
        },
        error: null,
      }),
    }));

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        member: {
          id: memberId,
          ign: "RomcPilot",
          main_class: "High Priest",
          status: "Active",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          discord_id: discordId,
        },
      },
      error: null,
    });

    const req = new Request("https://www.lunaris-guild.online/api/admin/member/update", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://www.lunaris-guild.online",
      },
      body: JSON.stringify({ memberId, status: "Active" }),
    });

    const res = await updateMemberRoute(req);
    expect(res.status).toBe(200);
    // Must NOT add @Member - RONW while @ROMC Member is held
    expect(mockDiscordCalls.addedRoles).toEqual([]);
  });

  it("3. Edit Member (Active -> Inactive) removes @Member - RONW + Class Role and adds @Visitor (skipping @Visitor for Officers)", async () => {
    const memberId = "aaaa1111-2222-3333-4444-555566667777";
    const regularDiscordId = "777888999000111222";
    mockDiscordCalls.memberRolesByUser[regularDiscordId] = ["1526892371487227924", "role-hp-ronw", "role-hp-romc"];

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: adminUser,
      member: { id: "m-admin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation(() => ({
      select: vi.fn().mockReturnThis(),
      eq: vi.fn().mockReturnThis(),
      maybeSingle: vi.fn().mockResolvedValue({
        data: {
          id: memberId,
          ign: "DepartingPriest",
          main_class: "High Priest",
          status: "Active",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          discord_id: regularDiscordId,
        },
        error: null,
      }),
    }));

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        member: {
          id: memberId,
          ign: "DepartingPriest",
          main_class: "High Priest",
          status: "Inactive",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          discord_id: regularDiscordId,
        },
      },
      error: null,
    });

    const req = new Request("https://www.lunaris-guild.online/api/admin/member/update", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://www.lunaris-guild.online",
      },
      body: JSON.stringify({ memberId, status: "Inactive" }),
    });

    const res = await updateMemberRoute(req);
    expect(res.status).toBe(200);

    // Removes RONW member role + RONW class role, leaves ROMC class role untouched, adds @Visitor, and purges Bot DMs
    expect(mockDiscordCalls.removedRoles.map((c) => c.roleId)).toEqual([
      "1526892371487227924",
      "role-hp-ronw",
    ]);
    expect(mockDiscordCalls.addedRoles.map((c) => c.roleId)).toEqual(["1356638905910296749"]);
    expect(mockDiscordCalls.purgedDmUsers).toEqual([regularDiscordId]);
  });

  it("4. Guild Import Confirm ('Change to Active' & 'Proposed Inactive') syncs Discord roles symmetrically", async () => {
    const patsDiscordId = "1208861515487125504";
    const oldActiveDiscordId = "333444555666777888";
    mockDiscordCalls.memberRolesByUser[patsDiscordId] = ["1356638905910296749"]; // Visitor
    mockDiscordCalls.memberRolesByUser[oldActiveDiscordId] = ["1526892371487227924", "role-hp-ronw"]; // Active RONW

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: adminUser,
      member: { id: "m-admin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "audit_logs") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          contains: vi.fn().mockReturnThis(),
          maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }),
        };
      }
      if (table === "members") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          then: (resolve: any) =>
            resolve({
              data: [
                {
                  id: "uuid-pats",
                  ign: "PATS",
                  main_class: "Whitesmith",
                  role: "Support",
                  status: "Inactive",
                  discord_id: patsDiscordId,
                  discord_name: "pats_user",
                  previous_igns: [],
                },
                {
                  id: "uuid-departed",
                  ign: "DepartedOne",
                  main_class: "High Priest",
                  role: "Healer",
                  status: "Active",
                  discord_id: oldActiveDiscordId,
                  discord_name: "dep_user",
                  previous_igns: [],
                },
              ],
              error: null,
            }),
        };
      }
      if (table === "member_stats") {
        return {
          select: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValue({ data: [], error: null }),
        };
      }
      return { select: vi.fn().mockReturnThis(), eq: vi.fn().mockReturnThis() };
    });

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        updated_count: 1,
        new_count: 0,
        inactive_count: 1,
        final_active_count: 1,
      },
      error: null,
    });

    const csv = "Player,Class,Title,Gear Score\nPATS,Whitesmith,Pathfinder V,75095\n";
    const req = new Request("https://www.lunaris-guild.online/api/admin/members/import/confirm", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "https://www.lunaris-guild.online",
      },
      body: JSON.stringify({
        filename: "test_import.csv",
        fileData: Buffer.from(csv, "utf8").toString("base64"),
        resolutions: {
          csvDecisions: {
            PATS: { action: "reactivate", csvPlayer: "PATS", targetMemberId: "uuid-pats" },
          },
          missingDecisions: {
            "uuid-departed": { action: "proposed_inactive", memberId: "uuid-departed" },
          },
        },
      }),
    });

    const res = await confirmImportRoute(req);
    expect(res.status).toBe(200);

    // PATS gained @Member - RONW + @Whitesmith and lost @Visitor
    expect(mockDiscordCalls.addedRoles).toContainEqual({
      guildId: "1313387745241989181",
      userId: patsDiscordId,
      roleId: "1526892371487227924",
    });
    expect(mockDiscordCalls.addedRoles).toContainEqual({
      guildId: "1313387745241989181",
      userId: patsDiscordId,
      roleId: "role-ws-ronw",
    });
    expect(mockDiscordCalls.removedRoles).toContainEqual({
      guildId: "1313387745241989181",
      userId: patsDiscordId,
      roleId: "1356638905910296749",
    });

    // DepartedOne lost @Member - RONW + @High Priest, gained @Visitor, and had Bot DMs purged (while PATS did not)
    expect(mockDiscordCalls.removedRoles).toContainEqual({
      guildId: "1313387745241989181",
      userId: oldActiveDiscordId,
      roleId: "1526892371487227924",
    });
    expect(mockDiscordCalls.addedRoles).toContainEqual({
      guildId: "1313387745241989181",
      userId: oldActiveDiscordId,
      roleId: "1356638905910296749",
    });
    expect(mockDiscordCalls.purgedDmUsers).toEqual([oldActiveDiscordId]);
  });
});
