import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: vi.fn(),
    rpc: vi.fn()
  }
}));

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth")>();
  return {
    ...actual,
    validateServerSession: vi.fn(),
    buildSessionFailureResponse: vi.fn((validatedSession: any) => {
      const { NextResponse } = require("next/server");
      return NextResponse.json(
        { success: false, error: validatedSession.error || "Authentication required." },
        { status: validatedSession.status || 401 }
      );
    })
  };
});

describe("Portal Auction Award Priority Next-In-Line, Allowed Mentions & SuperAdmin Cancel Parity", () => {
  const guildId = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";
  const origToken = process.env.DISCORD_BOT_TOKEN;
  let mockSupabase: any;
  let mockValidateServerSession: any;

  beforeEach(async () => {
    vi.clearAllMocks();
    vi.resetModules();
    process.env.DISCORD_BOT_TOKEN = "test-bot-token";
    const sbMod = await import("@/src/lib/supabase");
    mockSupabase = sbMod.supabase;
    const authMod = await import("@/src/lib/auth");
    mockValidateServerSession = authMod.validateServerSession;
  });

  afterEach(() => {
    process.env.DISCORD_BOT_TOKEN = origToken;
    vi.unstubAllGlobals();
  });

  it("1. POST /api/auction/award picks priority-ranked bidder (including previous_igns alias) over earlier FIFO bidder and sets allowed_mentions", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-admin-1",
        username: "senku",
        ign: "Senku",
        role: "admin",
        discordId: "1371719522192461886",
        guildId
      },
      member: {
        id: "mem-admin-1",
        ign: "Senku",
        guild_id: guildId
      }
    });

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        requestId: "req-win-1",
        ign: "Paladin",
        itemName: "Blade of Oblivion: Sage",
        category: "Relic",
        awardedAt: "2026-11-05T08:09:00.000Z",
        remainingCount: 0,
        userId: "111111111111111111"
      },
      error: null
    });

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "auction_requests") {
        const chain: any = {
          select: vi.fn(() => chain),
          or: vi.fn(() => chain),
          eq: vi.fn(() => chain),
          ilike: vi.fn(() => chain),
          order: vi.fn(() => chain),
          limit: vi.fn().mockResolvedValue({
            data: [
              // Earlier FIFO non-priority bidder
              {
                ign: "EarlyRegular",
                user_id: "222222222222222222",
                member_id: "m-early",
                category: "Relic",
                created_at: "2026-11-01T10:00:00Z"
              },
              // Later bidder whose previous_igns ('OldSugar') is #1 on Relic priority list!
              {
                ign: "SugarRoll",
                user_id: "333333333333333333",
                member_id: "m-sugar",
                category: "Relic",
                created_at: "2026-11-03T12:00:00Z"
              }
            ],
            error: null
          })
        };
        return chain;
      }
      if (table === "guild_settings") {
        const chain: any = {
          select: vi.fn(() => chain),
          eq: vi.fn(() => chain),
          maybeSingle: vi.fn().mockResolvedValue({
            data: {
              value: JSON.stringify({
                Card: [],
                Relic: ["OldSugar"],
                Gear: []
              })
            },
            error: null
          })
        };
        return chain;
      }
      if (table === "members") {
        const memRows = [
          { ign: "EarlyRegular", previous_igns: [] },
          { ign: "SugarRoll", previous_igns: ["OldSugar"] }
        ];
        const chain: any = {
          select: vi.fn(() => chain),
          eq: vi.fn(() => chain),
          or: vi.fn(() => chain),
          ilike: vi.fn(() => chain),
          limit: vi.fn(() => chain),
          maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }),
          then: (resolve: any) => resolve({ data: memRows, error: null })
        };
        return chain;
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null })
      };
    });

    const discordPosts: any[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) => {
        discordPosts.push(JSON.parse(String(init?.body || "{}")));
        return new Response(JSON.stringify({ id: "msg-1" }), { status: 200 });
      })
    );

    const { POST: postAward } = await import("@/app/api/auction/award/route");
    const res = await postAward(
      new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Blade of Oblivion: Sage",
          ign: "Paladin",
          category: "Relic",
          requestId: "req-win-1",
          discordId: "111111111111111111"
        })
      })
    );
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(json.nextBidder).toEqual({
      ign: "SugarRoll",
      discordId: "333333333333333333"
    });

    expect(discordPosts).toHaveLength(2);
    // 1st post: Award summary with zero mention parsing
    expect(discordPosts[0].allowed_mentions).toEqual({ parse: [] });
    // 2nd post: Next-in-line ping strictly whitelisting SugarRoll's Discord ID only
    expect(discordPosts[1].content).toBe("<@333333333333333333>");
    expect(discordPosts[1].allowed_mentions).toEqual({
      parse: [],
      users: ["333333333333333333"]
    });
  });

  it("2. POST /api/member/auction/cancel allows superadmin to cancel another member's pending bid", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-super-1",
        username: "meowi",
        ign: "meowi",
        role: "superadmin",
        discordId: "233825012019232768",
        guildId
      },
      member: null
    });

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "auction_requests") {
        const chain: any = {
          select: vi.fn(() => chain),
          eq: vi.fn(() => chain),
          limit: vi.fn(() => chain),
          maybeSingle: vi.fn().mockResolvedValue({
            data: {
              request_id: "web-other-99",
              member_id: "mem-other",
              user_id: "999888777666555444",
              ign: "OtherMember",
              canonical_item: "Ghostring Card",
              status: "Pending"
            },
            error: null
          })
        };
        return chain;
      }
      return {};
    });

    mockSupabase.rpc.mockResolvedValueOnce({
      data: { success: true },
      error: null
    });

    const { POST: postCancel } = await import("@/app/api/member/auction/cancel/route");
    const res = await postCancel(
      new Request("http://localhost:3000/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "web-other-99" })
      })
    );
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(mockSupabase.rpc).toHaveBeenCalledWith("cancel_auction_request_atomic", {
      p_request_id: "web-other-99",
      p_actor_ign: "meowi",
      p_is_admin: true
    });
  });
});
