import { describe, expect, it, vi, beforeEach } from "vitest";
import { NextRequest } from "next/server";
import {
  CALAMITY_BOSS_TABLE,
  CALAMITY_CHANNEL_ID,
  CALAMITY_RUNNER_ROLE_ID,
  CANONICAL_CALAMITY_BOSSES,
  canUserCompleteCalamityRun,
  formatTierRequirementLines,
  getCalamityBossSortIndex
} from "@/src/lib/calamity-zone";

const mockValidateServerSession = vi.fn();
const mockLogAuditEvent = vi.fn();

const mockQueueRows: Record<string, any>[] = [];
let mockLatestStatRow: Record<string, any> | null = null;
const mockInsertedStatPayloads: Record<string, any>[] = [];

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth")>();
  return {
    ...actual,
    validateServerSession: (...args: any[]) => mockValidateServerSession(...args)
  };
});

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: (...args: any[]) => mockLogAuditEvent(...args)
}));

vi.mock("@/src/lib/supabase", () => {
  const buildChain = (tableName: string) => {
    let filterId: string | null = null;
    let filterIds: string[] | null = null;
    let filterDiscordId: string | null = null;
    let filterStatuses: string[] | null = null;
    let pendingUpdate: Record<string, any> | null = null;
    let pendingInsert: Record<string, any> | null = null;

    const chain: Record<string, any> = {
      select: () => chain,
      order: () => chain,
      limit: () => chain,
      gte: () => chain,
      eq: (col: string, val: any) => {
        if (col === "id") filterId = String(val);
        if (col === "discord_id") filterDiscordId = String(val);
        if (col === "status") filterStatuses = [String(val)];
        return chain;
      },
      in: (col: string, vals: any[]) => {
        if (col === "id") filterIds = vals.map(String);
        if (col === "status") filterStatuses = vals.map(String);
        return chain;
      },
      insert: (payload: Record<string, any>) => {
        pendingInsert = payload;
        if (tableName === "member_stats") {
          mockInsertedStatPayloads.push(payload);
          mockLatestStatRow = {
            stats: payload.stats,
            captured_at: payload.captured_at
          };
          return Promise.resolve({ data: payload, error: null });
        }
        return chain;
      },
      update: (payload: Record<string, any>) => {
        pendingUpdate = payload;
        return chain;
      },
      maybeSingle: async () => {
        if (tableName === "member_stats") {
          return { data: mockLatestStatRow, error: null };
        }
        if (tableName === "calamity_zone_queue") {
          const matches = mockQueueRows.filter((r) => {
            if (filterId && r.id !== filterId) return false;
            if (filterDiscordId && r.discord_id !== filterDiscordId) return false;
            if (filterStatuses && !filterStatuses.includes(r.status)) return false;
            return true;
          });
          if (pendingUpdate && matches[0]) {
            Object.assign(matches[0], pendingUpdate);
          }
          return { data: matches[0] || null, error: null };
        }
        return { data: null, error: null };
      },
      single: async () => {
        if (tableName === "calamity_zone_queue") {
          if (pendingInsert) {
            const newRow = {
              id: `cz-${mockQueueRows.length + 1}`,
              ...pendingInsert
            };
            mockQueueRows.push(newRow);
            return { data: newRow, error: null };
          }
          if (pendingUpdate && filterId) {
            const found = mockQueueRows.find((r) => r.id === filterId);
            if (found) {
              Object.assign(found, pendingUpdate);
              return { data: found, error: null };
            }
          }
        }
        return { data: null, error: null };
      },
      then: (resolve: any) => {
        if (tableName === "calamity_zone_queue") {
          const matches = mockQueueRows.filter((r) => {
            if (filterId && r.id !== filterId) return false;
            if (filterIds && !filterIds.includes(r.id)) return false;
            if (filterDiscordId && r.discord_id !== filterDiscordId) return false;
            if (filterStatuses && !filterStatuses.includes(r.status)) return false;
            return true;
          });
          if (pendingUpdate) {
            for (const m of matches) {
              Object.assign(m, pendingUpdate);
            }
          }
          return Promise.resolve({ data: matches, error: null }).then(resolve);
        }
        return Promise.resolve({ data: [], error: null }).then(resolve);
      }
    };
    return chain;
  };

  return {
    supabase: {
      from: (table: string) => buildChain(table)
    }
  };
});

describe("Calamity Zone (/cz) Boss Table, Permissions & API Routes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockQueueRows.length = 0;
    mockInsertedStatPayloads.length = 0;
    mockLatestStatRow = null;
  });

  it("formats Boss Table requirements cleanly with A and D values only (no % numbers and no EAB)", () => {
    expect(CALAMITY_CHANNEL_ID).toBe("1567819500416536678");
    expect(CALAMITY_RUNNER_ROLE_ID).toBe("1567821423710437459");

    const amonRa = CALAMITY_BOSS_TABLE.find((b) => b.boss === "Amon Ra")!;
    expect(formatTierRequirementLines(amonRa.common)).toEqual(["—"]);
    expect(formatTierRequirementLines(amonRa.nightmare)).toEqual([
      "A 560",
      "D 480"
    ]);

    const anubis = CALAMITY_BOSS_TABLE.find((b) => b.boss === "Anubis")!;
    expect(formatTierRequirementLines(anubis.nightmare)).toEqual([
      "A 640",
      "D 560"
    ]);

    // Verify zero percentage characters or EAB strings exist anywhere in formatted lines
    for (const row of CALAMITY_BOSS_TABLE) {
      for (const tier of [row.common, row.hard, row.nightmare, row.hell, row.endless]) {
        for (const line of formatTierRequirementLines(tier)) {
          expect(line.includes("%")).toBe(false);
          expect(line.includes("EAB")).toBe(false);
        }
      }
    }
  });

  it("grants Done permission only to Role 1567821423710437459 or Admin/SuperAdmin", () => {
    expect(canUserCompleteCalamityRun("member", [])).toBe(false);
    expect(canUserCompleteCalamityRun("member", ["1234567890"])).toBe(false);
    expect(canUserCompleteCalamityRun("member", [CALAMITY_RUNNER_ROLE_ID])).toBe(true);
    expect(canUserCompleteCalamityRun("admin", [])).toBe(true);
    expect(canUserCompleteCalamityRun("superadmin", [])).toBe(true);
  });

  it("requires Aggressive and Defensive stats (> 0) before joining the queue, and allows low stats to join with Defensive visible", async () => {
    const { POST } = await import("@/app/api/cz/queue/route");

    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "acc-1",
        username: "lowstatmember",
        ign: "LowStatMember",
        discordId: "111222333444555666",
        discordName: "lowstat",
        role: "member"
      },
      member: {
        id: "mem-1",
        guild_id: "guild-1",
        ign: "LowStatMember",
        main_class: "High Priest"
      },
      discordRoles: []
    });

    // 1. Attempt to join without A/D stats saved or supplied -> 400
    const reqMissing = new NextRequest("http://localhost:3000/api/cz/queue", {
      method: "POST",
      body: JSON.stringify({ action: "join_queue" })
    });
    const resMissing = await POST(reqMissing);
    expect(resMissing.status).toBe(400);

    // 2. Join with low stats (A 250, D 300 - below Nightmare 560/480) -> succeeds and saves stats!
    const reqJoin = new NextRequest("http://localhost:3000/api/cz/queue", {
      method: "POST",
      body: JSON.stringify({
        action: "join_queue",
        aggressive: 250,
        defensive: 300,
        eab: "EAB III",
        bossScope: "All Bosses"
      })
    });
    const resJoin = await POST(reqJoin);
    expect(resJoin.status).toBe(200);
    const dataJoin = await resJoin.json();
    expect(dataJoin.success).toBe(true);
    expect(dataJoin.entry.defensiveStat).toBe(300);
    expect(dataJoin.entry.aggressiveStat).toBe(250);
    expect(mockInsertedStatPayloads.length).toBe(1);
  });

  it("blocks regular members without Role 1567821423710437459 from clicking Done, while allowing them to Cancel their own entry", async () => {
    const { POST: completePOST } = await import("@/app/api/cz/complete/route");
    const { POST: cancelPOST } = await import("@/app/api/cz/cancel/route");

    mockQueueRows.push({
      id: "cz-1",
      discord_id: "111222333444555666",
      ign: "LowStatMember",
      main_class: "High Priest",
      difficulty: "Nightmare",
      boss_scope: "All Bosses",
      aggressive_stat: 250,
      defensive_stat: 300,
      status: "Queued"
    });

    // Regular member without role 1567821423710437459 tries to mark Done -> 403
    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "acc-1",
        username: "lowstatmember",
        ign: "LowStatMember",
        discordId: "111222333444555666",
        discordName: "lowstat",
        role: "member"
      },
      discordRoles: []
    });

    const reqDoneDenied = new NextRequest("http://localhost:3000/api/cz/complete", {
      method: "POST",
      body: JSON.stringify({ queueId: "cz-1", action: "complete" })
    });
    const resDoneDenied = await completePOST(reqDoneDenied);
    expect(resDoneDenied.status).toBe(403);
    expect(mockQueueRows[0].status).toBe("Queued");

    // Runner WITH role 1567821423710437459 marks Done -> 200
    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "acc-runner",
        username: "whalerunner",
        ign: "WhaleRunner",
        discordId: "999888777666555444",
        discordName: "whale",
        role: "member"
      },
      discordRoles: [CALAMITY_RUNNER_ROLE_ID]
    });

    const reqDoneAllowed = new NextRequest("http://localhost:3000/api/cz/complete", {
      method: "POST",
      body: JSON.stringify({ queueId: "cz-1", action: "complete" })
    });
    const resDoneAllowed = await completePOST(reqDoneAllowed);
    expect(resDoneAllowed.status).toBe(200);
    expect(mockQueueRows[0].status).toBe("Completed");
    expect(mockQueueRows[0].runner_ign).toBe("WhaleRunner");

    // Re-add an active entry and verify owner can cancel their own entry
    mockQueueRows.push({
      id: "cz-2",
      discord_id: "111222333444555666",
      ign: "LowStatMember",
      main_class: "High Priest",
      difficulty: "Nightmare",
      boss_scope: "All Bosses",
      aggressive_stat: 250,
      defensive_stat: 300,
      status: "Queued"
    });

    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "acc-1",
        username: "lowstatmember",
        ign: "LowStatMember",
        discordId: "111222333444555666",
        discordName: "lowstat",
        role: "member"
      },
      discordRoles: []
    });

    const reqCancelOwn = new NextRequest("http://localhost:3000/api/cz/cancel", {
      method: "POST",
      body: JSON.stringify({ queueId: "cz-2" })
    });
    const resCancelOwn = await cancelPOST(reqCancelOwn);
    expect(resCancelOwn.status).toBe(200);
    expect(mockQueueRows[1].status).toBe("Cancelled");
  });

  it("redacts non-self discordId and omits guildMembers directory in GET /api/cz/queue for non-runners", async () => {
    const { GET } = await import("@/app/api/cz/queue/route");

    mockQueueRows.push(
      {
        id: "cz-self",
        discord_id: "111222333444555666",
        ign: "LowStatMember",
        main_class: "High Priest",
        difficulty: "Nightmare",
        boss_scope: "Amon Ra",
        aggressive_stat: 600,
        defensive_stat: 500,
        status: "Queued",
        created_at: "2026-11-06T01:00:00.000Z"
      },
      {
        id: "cz-other",
        discord_id: "777888999000111222",
        ign: "OtherMember",
        main_class: "Sniper",
        difficulty: "Nightmare",
        boss_scope: "Anubis",
        aggressive_stat: 700,
        defensive_stat: 600,
        status: "Queued",
        created_at: "2026-11-06T01:05:00.000Z"
      }
    );

    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "acc-1",
        username: "lowstatmember",
        ign: "LowStatMember",
        discordId: "111222333444555666",
        discordName: "lowstat",
        role: "member"
      },
      member: {
        id: "mem-1",
        guild_id: "guild-1",
        ign: "LowStatMember",
        main_class: "High Priest"
      },
      discordRoles: []
    });

    const reqGet = new NextRequest("http://localhost:3000/api/cz/queue", {
      method: "GET"
    });
    const resGet = await GET(reqGet);
    expect(resGet.status).toBe(200);
    const body = await resGet.json();
    expect(body.canCompleteRuns).toBe(false);
    expect(body.guildMembers).toEqual([]);

    const selfEntry = body.entries.find((e: any) => e.id === "cz-self");
    const otherEntry = body.entries.find((e: any) => e.id === "cz-other");
    expect(selfEntry.discordId).toBe("111222333444555666");
    expect(otherEntry.discordId).toBe("");
  });

  it("cancels deselected bosses when a member updates their queue via POST /api/cz/queue", async () => {
    const { POST } = await import("@/app/api/cz/queue/route");

    mockQueueRows.push(
      {
        id: "cz-amon",
        discord_id: "111222333444555666",
        ign: "LowStatMember",
        main_class: "High Priest",
        difficulty: "Nightmare",
        boss_scope: "Amon Ra",
        aggressive_stat: 650,
        defensive_stat: 600,
        status: "Queued",
        created_at: "2026-11-06T01:00:00.000Z"
      },
      {
        id: "cz-anubis",
        discord_id: "111222333444555666",
        ign: "LowStatMember",
        main_class: "High Priest",
        difficulty: "Nightmare",
        boss_scope: "Anubis",
        aggressive_stat: 650,
        defensive_stat: 600,
        status: "Queued",
        created_at: "2026-11-06T01:01:00.000Z"
      }
    );

    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "acc-1",
        username: "lowstatmember",
        ign: "LowStatMember",
        discordId: "111222333444555666",
        discordName: "lowstat",
        role: "member"
      },
      member: {
        id: "mem-1",
        guild_id: "guild-1",
        ign: "LowStatMember",
        main_class: "High Priest"
      },
      discordRoles: []
    });

    const reqUpdate = new NextRequest("http://localhost:3000/api/cz/queue", {
      method: "POST",
      body: JSON.stringify({
        action: "join_queue",
        aggressive: 650,
        defensive: 600,
        bosses: ["Anubis"]
      })
    });
    const resUpdate = await POST(reqUpdate);
    expect(resUpdate.status).toBe(200);

    const amonRow = mockQueueRows.find((r) => r.id === "cz-amon")!;
    const anubisRow = mockQueueRows.find((r) => r.id === "cz-anubis")!;
    expect(amonRow.status).toBe("Cancelled");
    expect(anubisRow.status).toBe("Queued");
  });

  it("enforces exact canonical boss ordering (Amon Ra -> Pharaoh -> Bloody Knight -> Dark Lord -> Anubis)", () => {
    expect(CANONICAL_CALAMITY_BOSSES).toEqual([
      "Amon Ra",
      "Pharaoh",
      "Bloody Knight",
      "Dark Lord",
      "Anubis"
    ]);

    expect(getCalamityBossSortIndex("Amon Ra")).toBe(0);
    expect(getCalamityBossSortIndex("amon ra")).toBe(0);
    expect(getCalamityBossSortIndex("Pharaoh")).toBe(1);
    expect(getCalamityBossSortIndex("pharaoh ")).toBe(1);
    expect(getCalamityBossSortIndex("Bloody Knight")).toBe(2);
    expect(getCalamityBossSortIndex("Dark Lord")).toBe(3);
    expect(getCalamityBossSortIndex("Anubis")).toBe(4);
    expect(getCalamityBossSortIndex("Unknown Boss")).toBe(999);

    // Verify sorting an arbitrary scrambled list of entries
    const scrambledEntries = [
      { id: "e1", bossScope: "Anubis", createdAt: "2026-11-01T00:00:00Z" },
      { id: "e2", bossScope: "Dark Lord", createdAt: "2026-11-02T00:00:00Z" },
      { id: "e3", bossScope: "Amon Ra", createdAt: "2026-11-03T00:00:00Z" },
      { id: "e4", bossScope: "Pharaoh", createdAt: "2026-11-04T00:00:00Z" },
      { id: "e5", bossScope: "Bloody Knight", createdAt: "2026-11-05T00:00:00Z" }
    ];

    scrambledEntries.sort((a, b) => {
      const orderA = getCalamityBossSortIndex(a.bossScope);
      const orderB = getCalamityBossSortIndex(b.bossScope);
      if (orderA !== orderB) return orderA - orderB;
      return a.createdAt.localeCompare(b.createdAt);
    });

    expect(scrambledEntries.map((e) => e.bossScope)).toEqual([
      "Amon Ra",
      "Pharaoh",
      "Bloody Knight",
      "Dark Lord",
      "Anubis"
    ]);
  });

  it("partitions completed runs into ThisWeek and AllTime leaderboards and provides rolling recentCompletions", async () => {
    const { GET } = await import("@/app/api/cz/queue/route");

    mockQueueRows.length = 0;
    mockQueueRows.push(
      // Run completed in the past (prior to this week)
      {
        id: "cz-completed-past",
        discord_id: "222333444555",
        ign: "PastMember",
        main_class: "Sniper",
        difficulty: "Nightmare",
        boss_scope: "Pharaoh",
        aggressive_stat: 600,
        defensive_stat: 500,
        status: "Completed",
        runner_ign: "Aeridea",
        runner_discord_id: "999888777",
        completed_at: "2026-11-04T12:00:00.000Z",
        created_at: "2026-11-04T10:00:00.000Z"
      },
      // Run completed this week
      {
        id: "cz-completed-current",
        discord_id: "333444555666",
        ign: "CurrentMember",
        main_class: "High Priest",
        difficulty: "Nightmare",
        boss_scope: "Dark Lord",
        aggressive_stat: 640,
        defensive_stat: 560,
        status: "Completed",
        runner_ign: "TopCurrentRunner",
        runner_discord_id: "888777666",
        completed_at: new Date().toISOString(),
        created_at: new Date().toISOString()
      }
    );

    mockValidateServerSession.mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "runner-user",
        username: "runner",
        ign: "TopCurrentRunner",
        discordId: "888777666",
        role: "admin"
      },
      member: {
        id: "mem-runner",
        guild_id: "guild-1",
        ign: "TopCurrentRunner",
        main_class: "High Wizard"
      },
      discordRoles: [CALAMITY_RUNNER_ROLE_ID]
    });

    const req = new NextRequest("http://localhost:3000/api/cz/queue", { method: "GET" });
    const res = await GET(req);
    expect(res.status).toBe(200);

    const data = await res.json();
    expect(data.success).toBe(true);

    // This week should only have TopCurrentRunner
    expect(data.runnerLeaderboardThisWeek).toBeDefined();
    expect(data.runnerLeaderboardThisWeek.length).toBe(1);
    expect(data.runnerLeaderboardThisWeek[0].ign).toBe("TopCurrentRunner");

    // All-time should include both Aeridea and TopCurrentRunner
    expect(data.runnerLeaderboardAllTime).toBeDefined();
    expect(data.runnerLeaderboardAllTime.length).toBe(2);
    const allTimeIgns = data.runnerLeaderboardAllTime.map((r: any) => r.ign);
    expect(allTimeIgns).toContain("Aeridea");
    expect(allTimeIgns).toContain("TopCurrentRunner");

    // Recent completions should contain both completed runs with timestamps
    expect(data.recentCompletions).toBeDefined();
    expect(data.recentCompletions.length).toBe(2);
    expect(data.recentCompletions[0].completedAt).toBeDefined();
    expect(data.recentCompletions[1].completedAt).toBeDefined();
  });
});
