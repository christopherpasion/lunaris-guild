import fs from "node:fs";
import path from "node:path";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { GET as auctionQueueGet } from "@/app/api/auction/queue/route";

const mockRpc = vi.fn();
const mockFrom = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: any[]) => mockRpc(...args),
    from: (...args: any[]) => mockFrom(...args)
  }
}));

const mockValidateServerSession = vi.fn();

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: (...args: any[]) => mockValidateServerSession(...args),
  buildSessionFailureResponse: vi
    .fn()
    .mockReturnValue(new Response(JSON.stringify({ error: "Unauthorized" }), { status: 401 })),
  SESSION_COOKIE_NAME: "lunaris_session"
}));

vi.mock("next/headers", () => ({
  cookies: vi.fn().mockResolvedValue({
    get: vi.fn().mockReturnValue({ value: "test-token" })
  })
}));

const GUILD_ID = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";

function buildQueueMockDb(params: {
  pendingRows: any[];
  awardedRows?: any[];
  activeMembers: any[];
  priorities?: Record<string, string[]>;
}) {
  return (table: string) => {
    if (table === "auction_requests") {
      return {
        select: vi.fn().mockImplementation((cols: string, opts?: any) => {
          if (opts?.count === "exact" && opts?.head === true) {
            const countChain: any = {
              eq: vi.fn().mockReturnThis(),
              or: vi.fn().mockReturnThis(),
              then: (fn: any) =>
                Promise.resolve({ count: params.pendingRows.length, error: null }).then(fn)
            };
            return countChain;
          }
          if (cols.includes("awarded_at")) {
            const chain: any = {
              eq: vi.fn().mockReturnThis(),
              or: vi.fn().mockReturnThis(),
              in: vi.fn().mockReturnThis(),
              order: vi.fn().mockReturnThis(),
              limit: vi.fn().mockReturnThis(),
              then: (resolve: any) =>
                Promise.resolve({
                  data: params.awardedRows || [],
                  error: null
                }).then(resolve)
            };
            return chain;
          }
          const chain: any = {
            eq: vi.fn().mockReturnThis(),
            or: vi.fn().mockReturnThis(),
            ilike: vi.fn().mockReturnThis(),
            order: vi.fn().mockReturnThis(),
            then: (resolve: any) =>
              Promise.resolve({
                data: params.pendingRows,
                error: null
              }).then(resolve)
          };
          return chain;
        })
      };
    }
    if (table === "guild_settings") {
      return {
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValue({
              data: params.priorities
                ? { value: JSON.stringify(params.priorities) }
                : null,
              error: null
            })
          })
        })
      };
    }
    if (table === "members") {
      const mChain: any = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValue({
          data: params.activeMembers[0] || null,
          error: null
        }),
        then: (resolve: any) =>
          Promise.resolve({ data: params.activeMembers, error: null }).then(resolve)
      };
      return mChain;
    }
    return {};
  };
}

describe("Auction Bid & Priority Preservation Across IGN Renames", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("prevents 3-way vacated previous_igns handoff collisions (Jujubee -> Androstane -> AndrostaneFS)", async () => {
    const jujubeeId = "7acf082a-14f2-496a-af45-006663724f4b";
    const androstaneId = "0f8083f8-c273-4df1-ab72-9f66cb68bf98";
    const androstaneFsId = "76b17033-a634-4532-8dba-35b4d83f425b";

    // Caller is Jujubee (regular member)
    mockValidateServerSession.mockResolvedValue({
      ok: true,
      user: {
        id: "wa-jujubee",
        username: "jujubee_359316",
        ign: "Jujubee",
        discordId: "708944771074359316",
        role: "member",
        guildId: GUILD_ID
      },
      member: {
        id: jujubeeId,
        ign: "Jujubee",
        discord_id: "708944771074359316",
        guild_id: GUILD_ID,
        previous_igns: ["SSSSS", "Helper", "SSSSSSSSSSSSSS", "HUSSHUSSHUSS"]
      }
    });

    mockFrom.mockImplementation(
      buildQueueMockDb({
        activeMembers: [
          {
            id: jujubeeId,
            discord_id: "708944771074359316",
            ign: "Jujubee",
            previous_igns: ["SSSSS", "Helper", "SSSSSSSSSSSSSS", "HUSSHUSSHUSS"]
          },
          {
            id: androstaneId,
            discord_id: "873906216013819944",
            ign: "Androstane",
            previous_igns: ["Jujubee", "HUSSHUSSHUSS"]
          },
          {
            id: androstaneFsId,
            discord_id: "697117913307545661",
            ign: "AndrostaneFS",
            previous_igns: ["Androstane"]
          }
        ],
        pendingRows: [
          {
            request_id: "req-juju-chest-1",
            member_id: jujubeeId,
            user_id: "708944771074359316",
            ign: "Jujubee",
            category: "Chest",
            canonical_item: "Ymir's Radiant Orange Chest",
            unit_label: "1/2",
            status: "Pending",
            created_at: "2026-12-11T22:09:52Z"
          },
          {
            request_id: "req-juju-chest-2",
            member_id: jujubeeId,
            user_id: "708944771074359316",
            ign: "Jujubee",
            category: "Chest",
            canonical_item: "Ymir's Radiant Orange Chest",
            unit_label: "2/2",
            status: "Pending",
            created_at: "2026-12-11T22:09:53Z"
          },
          {
            request_id: "req-andro-mistress-1",
            member_id: androstaneId,
            user_id: "873906216013819944",
            ign: "Androstane",
            category: "Card",
            canonical_item: "Mirage: Mistress Card",
            unit_label: "1/1",
            status: "Pending",
            created_at: "2026-12-03T15:54:53Z"
          }
        ],
        awardedRows: [
          // Historical win belonging to Androstane back when Androstane was named Jujubee
          {
            request_id: "req-old-andro-win",
            member_id: androstaneId,
            user_id: "873906216013819944",
            ign: "Jujubee",
            category: "Relic",
            canonical_item: "Luminous Aegis: Divine",
            unit_label: "1/1",
            status: "Awarded",
            awarded_at: "2026-11-29T13:42:00Z"
          },
          // Historical win belonging to Jujubee back when Jujubee was named Helper
          {
            request_id: "req-juju-helper-win",
            member_id: jujubeeId,
            user_id: "708944771074359316",
            ign: "Helper",
            category: "Card",
            canonical_item: "Mirage: Dracula Card",
            unit_label: "1/4",
            status: "Awarded",
            awarded_at: "2026-12-06T13:29:18Z"
          }
        ]
      })
    );

    const res = await auctionQueueGet(
      new Request("https://www.lunaris-guild.online/api/auction/queue?memberIgn=Jujubee")
    );
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(json.viewer).toEqual({
      memberId: jujubeeId,
      ign: "Jujubee",
      previousIgns: ["SSSSS", "Helper", "SSSSSSSSSSSSSS", "HUSSHUSSHUSS"]
    });

    const chestItem = json.items.find((i: any) => i.itemName === "Ymir's Radiant Orange Chest");
    const mistressItem = json.items.find((i: any) => i.itemName === "Mirage: Mistress Card");

    // Jujubee's 2 chest units stay under Jujubee (NOT hijacked to Androstane) and expose requestId to Jujubee
    expect(chestItem.bidders).toHaveLength(1);
    expect(chestItem.bidders[0]).toMatchObject({
      ign: "Jujubee",
      qty: 2,
      memberId: jujubeeId,
      requestId: "req-juju-chest-1"
    });

    // Androstane's Mistress Card stays under Androstane (NOT hijacked to AndrostaneFS) and hides requestId from Jujubee
    expect(mistressItem.bidders).toHaveLength(1);
    expect(mistressItem.bidders[0]).toMatchObject({
      ign: "Androstane",
      qty: 1,
      memberId: androstaneId
    });
    expect(mistressItem.bidders[0].requestId).toBeUndefined();

    // Award history for Jujubee excludes Androstane's old win under the vacated "Jujubee" IGN
    expect(json.recentAwards).toHaveLength(1);
    expect(json.recentAwards[0].requestId).toBe("req-juju-helper-win");
    expect(json.recentAwards[0].memberId).toBe(jujubeeId);
  });

  it("resolves active bidder via immutable member_id and discord_id even when row ign holds a stale alias", async () => {
    const teyId = "ee22bcce-882b-4e3a-9274-254511fdcb75";

    mockValidateServerSession.mockResolvedValue({
      ok: true,
      user: {
        id: "wa-tey",
        username: "tey",
        ign: "Tey", // Stale token IGN right after Discord rename
        discordId: "581410595325214731",
        role: "member",
        guildId: GUILD_ID
      },
      member: {
        id: teyId,
        ign: "Teytacool",
        discord_id: "581410595325214731",
        guild_id: GUILD_ID,
        previous_igns: ["Shi-Murasaki", "Tey"]
      }
    });

    mockFrom.mockImplementation(
      buildQueueMockDb({
        activeMembers: [
          {
            id: teyId,
            discord_id: "581410595325214731",
            ign: "Teytacool",
            previous_igns: ["Shi-Murasaki", "Tey"]
          }
        ],
        pendingRows: [
          {
            request_id: "req-by-member-id",
            member_id: teyId,
            user_id: "581410595325214731",
            ign: "UnlistedLegacyAlias",
            category: "Relic",
            canonical_item: "Blade of Oblivion: Omniverse",
            unit_label: "1/1",
            status: "Pending",
            created_at: "2026-11-27T12:03:51Z"
          },
          {
            request_id: "req-by-discord-id",
            member_id: null,
            user_id: "581410595325214731",
            ign: "AnotherOldAlias",
            category: "Relic",
            canonical_item: "Blade of Oblivion: Omniverse",
            unit_label: "1/1",
            status: "Pending",
            created_at: "2026-11-27T12:04:00Z"
          }
        ]
      })
    );

    const res = await auctionQueueGet(new Request("https://www.lunaris-guild.online/api/auction/queue"));
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.viewer).toEqual({
      memberId: teyId,
      ign: "Teytacool",
      previousIgns: ["Shi-Murasaki", "Tey"]
    });
    expect(json.items).toHaveLength(1);
    expect(json.items[0].bidders).toHaveLength(1);
    expect(json.items[0].bidders[0]).toMatchObject({
      ign: "Teytacool",
      qty: 2,
      memberId: teyId,
      requestId: "req-by-member-id"
    });
  });

  it("wires live rename resilience across MemberPortalView, LunarisCommandCenter, StandaloneAuctionView, and Migration 42", () => {
    const portalSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/MemberPortalView.tsx"),
      "utf8"
    );
    const commandCenterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/LunarisCommandCenter.tsx"),
      "utf8"
    );
    const standaloneSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/StandaloneAuctionView.tsx"),
      "utf8"
    );
    const migration42Source = fs.readFileSync(
      path.resolve(
        process.cwd(),
        "supabase/migrations/42_prevent_previous_ign_handoff_collisions.sql"
      ),
      "utf8"
    );

    // 1. MemberPortalView matches by effectivePortalMemberId & portalOwnedLowerIgns and refetches on IGN change
    expect(portalSource).toContain("effectivePortalMemberId");
    expect(portalSource).toContain("portalOwnedLowerIgns");
    expect(portalSource).toContain("void fetchMemberAuction(updatedIgn)");
    expect(portalSource).toContain("onUpdateUser?.({ ign: updatedIgn })");

    // 2. LunarisCommandCenter reconciles stale localStorage self IGN with authUser.ign and keys Player View by member
    expect(commandCenterSource).toContain("if (isSelfRow && authIgnClean && m.ign && m.ign.trim() !== authIgnClean)");
    expect(commandCenterSource).toContain("key={`preview-${viewingAsMemberIgn.toLowerCase().trim()}`}");

    // 3. StandaloneAuctionView consumes queueData.viewer and checks memberId before IGN without colliding on username
    expect(standaloneSource).toContain("queueData?.viewer?.ign");
    expect(standaloneSource).toContain("isCallerRecord");
    expect(standaloneSource).toContain("if (names.size === 0 && currentUser?.username");

    // 4. Migration 42 guards all 4 atomic auction RPCs against active-member previous_igns collisions
    expect(migration42Source).toContain("CREATE OR REPLACE FUNCTION public.award_auction_request_atomic");
    expect(migration42Source).toContain("CREATE OR REPLACE FUNCTION public.pass_auction_request_atomic");
    expect(migration42Source).toContain("CREATE OR REPLACE FUNCTION public.cancel_auction_request_atomic");
    expect(migration42Source).toContain("UPDATE public.web_accounts wa");
  });
});
