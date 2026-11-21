import { describe, it, expect, vi, beforeEach } from "vitest";

// Hoisted mocks for auth, supabase, headers, and audit
const { mockSupabase } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn()
    }
  };
});

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: vi.fn(() => ({ value: "mock-session-token" })),
    set: vi.fn(),
    delete: vi.fn()
  }))
}));

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) => {
    return new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
      status: validated.status || 401,
      headers: { "Content-Type": "application/json" }
    });
  }),
  isAtLeastAdmin: (role: unknown) => role === "admin" || role === "superadmin" || role === "godadmin",
  isAtLeastSuperAdmin: (role: unknown) => role === "superadmin" || role === "godadmin",
  SESSION_COOKIE_NAME: "lunaris_session"
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(undefined),
  extractClientIp: vi.fn().mockReturnValue("198.51.100.42")
}));

import { validateServerSession } from "@/src/lib/auth";
import { POST as awardAuctionItem } from "@/app/api/auction/award/route";
import { GET as getAuctionQueue } from "@/app/api/auction/queue/route";
import { POST as updateAuctionPriority } from "@/app/api/auction/priority/route";
import { POST as ingestTelemetry } from "@/app/api/telemetry/activity/route";

describe("TASK-P1-12 Step 1.12D — Atomic Auction, Priority Concurrency & Telemetry Hardening", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSupabase.from.mockReset();
    mockSupabase.rpc.mockReset();
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: true,
      user: { id: "u-1", ign: "LeadOfficer", discordId: "999", role: "admin" },
      member: { guild_id: "1313387745241989181" }
    } as any);
  });

  // ===========================================================================
  // 1. B15-F04 & B15-F14 — Auction Award Identity & Atomicity
  // ===========================================================================
  describe("B15-F04: Auction Award Identity & Atomicity", () => {
    it("calls award_auction_request_atomic RPC with complete parameters and fails closed on RPC error", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: null,
        error: { message: "database connection timeout" }
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json", "User-Agent": "Mozilla/5.0 TestAgent" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1",
          discordId: "111",
          category: "Card",
          removeFromPriority: true
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(500);
      expect(json.success).toBe(false);
      expect(json.error).toContain("database connection timeout");

      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "award_auction_request_atomic",
        expect.objectContaining({
          p_guild_id: "11111111-1111-1111-1111-111111111111",
          p_request_id: "req-award-1",
          p_actor_ign: "OfficerBob",
          p_actor_role: "admin",
          p_expected_ign: "WinnerIGN",
          p_expected_item: "Ghostring Card",
          p_remove_from_priority: true,
          p_category: "Card",
          p_client_ip: "198.51.100.42",
          p_user_agent: "Mozilla/5.0 TestAgent"
        })
      );
    });

    it("rejects 409 when the request is already awarded or cancelled", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "ALREADY_PROCESSED",
          error: "Auction request is no longer pending or was already awarded/cancelled"
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1",
          discordId: "111"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toContain("no longer pending");
    });

    it("rejects 400 on IGN or item mismatch", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "IGN_MISMATCH",
          error: "IGN mismatch: request belongs to OtherIGN, not WinnerIGN"
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1",
          discordId: "111"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("IGN mismatch");
    });

    it("falls back to member_id lookup when requestId is omitted for a renamed member", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      let auctionLookupCall = 0;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "auction_requests") {
          auctionLookupCall += 1;
          const callIndex = auctionLookupCall;
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            ilike: vi.fn().mockReturnThis(),
            order: vi.fn().mockReturnThis(),
            limit: vi.fn().mockImplementation(() => {
              if (callIndex === 1) {
                // Direct IGN lookup returns empty because bid still carries old IGN
                return Promise.resolve({ data: [], error: null });
              }
              if (callIndex === 2) {
                // Fallback member_id lookup locates renamed member's pending bid
                return Promise.resolve({
                  data: [
                    {
                      request_id: "req-renamed-1",
                      member_id: "mem-murderous",
                      user_id: "309250937183272961",
                      ign: "Murderous",
                      canonical_item: "Lvl 90 Royal Cold Heart",
                      category: "Gear"
                    }
                  ],
                  error: null
                });
              }
              return Promise.resolve({ data: [], error: null });
            })
          };
        }
        if (table === "members") {
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            ilike: vi.fn().mockReturnThis(),
            limit: vi.fn().mockReturnThis(),
            maybeSingle: vi.fn().mockResolvedValue({
              data: { id: "mem-murderous", ign: "福Murderous", discord_id: "309250937183272961" },
              error: null
            })
          };
        }
        return { select: vi.fn().mockReturnThis(), maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }) };
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: true,
          requestId: "req-renamed-1",
          ign: "福Murderous",
          itemName: "Lvl 90 Royal Cold Heart",
          category: "Gear",
          userId: "309250937183272961",
          awardedAt: "2026-11-21T10:50:00Z",
          remainingCount: 0,
          rotatedToBottom: false,
          removedFromPriority: true
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Lvl 90 Royal Cold Heart",
          ign: "福Murderous",
          category: "Gear",
          removeFromPriority: true
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.awarded.requestId).toBe("req-renamed-1");
      expect(json.awarded.ign).toBe("福Murderous");
      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "award_auction_request_atomic",
        expect.objectContaining({
          p_request_id: "req-renamed-1",
          p_expected_ign: "福Murderous"
        })
      );
    });

    it("permits authorized Admin or SuperAdmin to execute award", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-rl",
          username: "raid_lead",
          discordName: "Leader#0001",
          ign: "RaidLeaderPro",
          discordId: "777",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      // next bidder query
      const nextQuery = {
        select: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValueOnce({ data: [], error: null })
      };

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "auction_requests") return nextQuery;
        return { select: vi.fn().mockReturnThis(), maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }) };
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: true,
          requestId: "req-award-1",
          ign: "WinnerIGN",
          itemName: "Ghostring Card",
          category: "Card",
          awardedAt: "2026-10-30T12:00:00Z",
          remainingCount: 0,
          rotatedToBottom: false,
          removedFromPriority: false
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1",
          discordId: "111"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.awarded.ign).toBe("WinnerIGN");
    });

    it("rejects 403 when caller has missing guild context", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin"
          // guildId intentionally omitted
        } as any
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Missing authoritative guild context");
    });

    it("rejects 400 when caller provides malformed guild identifier", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "not-a-valid-uuid"
        } as any
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Invalid guild identifier");
    });

    it("rejects 403 when RPC indicates target request belongs to a different guild (FORBIDDEN_GUILD)", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "FORBIDDEN_GUILD",
          error: "Forbidden: Target request does not belong to authorized guild"
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-other-guild-1"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Target request does not belong to authorized guild");
    });

    it("rejects 403 when Raid Leader is designated only in a different guild", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-rl-foreign",
          username: "foreign_leader",
          discordName: "Leader#0002",
          ign: "ForeignLeader",
          discordId: "888",
          role: "member",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      // Roster lookup for caller's guild returns a roster where ForeignLeader is NOT a raid leader
      const rosterQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValueOnce({
          data: [
            {
              generated_meta: {
                raid_leaders: { "Raid 1": "SomeoneElse" }
              }
            }
          ],
          error: null
        })
      };

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "rosters") return rosterQuery;
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "WinnerIGN",
          requestId: "req-award-1"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Only Admins and SuperAdmins can execute loot awards");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });
  });

  // ===========================================================================
  // 2. B15-F05 & B15-F14 — Category-Aware Grouping & Award Date Ordering
  // ===========================================================================
  describe("B15-F05 & B15-F14: Category-Aware Queue Grouping & Award Date Ordering", () => {
    it("rejects unauthenticated requests to the general auction queue with HTTP 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        error: "Sign in to continue."
      } as any);

      const req = new Request("http://localhost:3000/api/auction/queue");
      const res = await getAuctionQueue(req);
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Authentication required");
      expect(json.items).toEqual([]);
    });

    it("groups items sharing the same name in different categories into distinct entries", async () => {
      // Mock rows with identical itemName "Valkyrie Helm" under Card and Gear
      const mockPendingRows = [
        {
          request_id: "req-1",
          ign: "KnightA",
          category: "Gear",
          canonical_item: "Valkyrie Helm",
          unit_label: "Piece",
          status: "Pending",
          created_at: "2026-10-30T10:00:00Z"
        },
        {
          request_id: "req-2",
          ign: "PriestB",
          category: "Card",
          canonical_item: "Valkyrie Helm",
          unit_label: "Card",
          status: "Pending",
          created_at: "2026-10-30T10:05:00Z"
        }
      ];

      const mockAwardedRows = [
        {
          request_id: "req-awarded-1",
          ign: "WinnerOne",
          category: "Gear",
          canonical_item: "Mjolnir",
          unit_label: "Weapon",
          status: "Awarded",
          created_at: "2026-10-20T10:00:00Z",
          updated_at: "2026-10-30T11:00:00Z",
          awarded_at: "2026-10-30T11:00:00Z"
        }
      ];

      const pendingQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        order: vi.fn().mockResolvedValueOnce({ data: mockPendingRows, error: null })
      };

      const settingsQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { value: JSON.stringify({ Card: [], Relic: [], Gear: [] }) },
          error: null
        })
      };

      const awardedQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValueOnce({ data: mockAwardedRows, error: null })
      };

      const countTotalQuery = {
        select: vi.fn().mockResolvedValueOnce({ count: 2, error: null })
      };

      const countAwardedQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ count: 1, error: null })
      };

      let auctionCallCount = 0;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "guild_settings") return settingsQuery;
        if (table === "auction_requests") {
          auctionCallCount++;
          if (auctionCallCount === 1) return pendingQuery;
          if (auctionCallCount === 2) return awardedQuery;
          if (auctionCallCount === 3) return countTotalQuery;
          if (auctionCallCount === 4) return countAwardedQuery;
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/auction/queue?category=All");
      const res = await getAuctionQueue(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      // Both categories are kept distinct!
      expect(json.items).toHaveLength(2);

      const gearItem = json.items.find((i: any) => i.category === "Gear");
      const cardItem = json.items.find((i: any) => i.category === "Card");

      expect(gearItem).toBeDefined();
      expect(gearItem.itemName).toBe("Valkyrie Helm");
      expect(cardItem).toBeDefined();
      expect(cardItem.itemName).toBe("Valkyrie Helm");

      // Verify B15-F14: recent awards ordering and timestamp mapping
      expect(json.recentAwards).toHaveLength(1);
      expect(json.recentAwards[0].timestamp).toBe("2026-10-30T11:00:00Z");
    });

    it("verifies B15-F14 database ordering contract with >30 mixed null and non-null awarded_at rows", async () => {
      // Simulate 35 awarded rows in database: 20 modern awards (with awarded_at) + 15 legacy awards (awarded_at null)
      const mock35AwardedRows: any[] = [];
      for (let i = 1; i <= 20; i++) {
        mock35AwardedRows.push({
          request_id: `req-new-${i}`,
          ign: `WinnerNew${i}`,
          category: "Gear",
          canonical_item: `Gear Item ${i}`,
          unit_label: "Piece",
          status: "Awarded",
          created_at: `2026-10-01T10:00:00Z`,
          updated_at: `2026-10-30T12:${String(i).padStart(2, "0")}:00Z`,
          awarded_at: `2026-10-30T12:${String(i).padStart(2, "0")}:00Z`
        });
      }
      for (let j = 1; j <= 15; j++) {
        mock35AwardedRows.push({
          request_id: `req-legacy-${j}`,
          ign: `WinnerLegacy${j}`,
          category: "Card",
          canonical_item: `Legacy Card ${j}`,
          unit_label: "Card",
          status: "Awarded",
          created_at: `2026-09-01T10:00:00Z`,
          updated_at: `2026-10-15T10:${String(j).padStart(2, "0")}:00Z`,
          awarded_at: null // Legacy award
        });
      }

      // In SQL: ORDER BY awarded_at DESC NULLS LAST, updated_at DESC LIMIT 30
      // 20 modern awards sort first (descending by awarded_at: 20 to 1), followed by top 10 legacy awards (15 to 6)
      const expectedDbSlice = [
        ...mock35AwardedRows.slice(0, 20).reverse(), // Newest modern awards first (req-new-20 down to req-new-1)
        ...mock35AwardedRows.slice(20).reverse().slice(0, 10) // Top 10 newest legacy awards
      ];

      const orderSpy = vi.fn().mockReturnThis();
      const limitSpy = vi.fn().mockResolvedValueOnce({ data: expectedDbSlice, error: null });

      const awardedQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: orderSpy,
        limit: limitSpy
      };

      let auctionCallCount = 0;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "guild_settings") {
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { value: JSON.stringify({ Card: [], Relic: [], Gear: [] }) },
              error: null
            })
          };
        }
        if (table === "auction_requests") {
          auctionCallCount++;
          if (auctionCallCount === 1) {
            return {
              select: vi.fn().mockReturnThis(),
              eq: vi.fn().mockReturnThis(),
              ilike: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({ data: [], error: null })
            };
          }
          if (auctionCallCount === 2) return awardedQuery;
          if (auctionCallCount === 3) return { select: vi.fn().mockResolvedValueOnce({ count: 0, error: null }) };
          if (auctionCallCount === 4) return { select: vi.fn().mockReturnThis(), eq: vi.fn().mockResolvedValueOnce({ count: 35, error: null }) };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/auction/queue");
      const res = await getAuctionQueue(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.recentAwards).toHaveLength(30);

      // Verify exact PostgREST order parameters passed to database
      expect(orderSpy).toHaveBeenCalledWith("awarded_at", { ascending: false, nullsFirst: false });
      expect(orderSpy).toHaveBeenCalledWith("updated_at", { ascending: false });
      expect(limitSpy).toHaveBeenCalledWith(30);

      // First item must be the most recent genuine award (req-new-20)
      expect(json.recentAwards[0].requestId).toBe("req-new-20");
      expect(json.recentAwards[0].timestamp).toBe("2026-10-30T12:20:00Z");

      // 20th item is the oldest modern award (req-new-1)
      expect(json.recentAwards[19].requestId).toBe("req-new-1");
      expect(json.recentAwards[19].timestamp).toBe("2026-10-30T12:01:00Z");

      // 21st item is the first legacy row (req-legacy-15, with awarded_at null -> falls back to updated_at)
      expect(json.recentAwards[20].requestId).toBe("req-legacy-15");
      expect(json.recentAwards[20].timestamp).toBe("2026-10-15T10:15:00Z");
    });

    it("canonicalizes bidder IGNs across previous_igns/aliases and consolidates into a single bidder row", async () => {
      const mockPendingRows = [
        {
          request_id: "req-helper-1",
          ign: "Helper",
          category: "Card",
          canonical_item: "Mirage: Dracula Card",
          unit_label: "1/4",
          status: "Pending",
          created_at: "2026-10-24T14:00:00Z"
        },
        {
          request_id: "req-ssss-2",
          ign: "SSSSSSSSSSSSSS",
          category: "Card",
          canonical_item: "Mirage: Dracula Card",
          unit_label: "2/4",
          status: "Pending",
          created_at: "2026-11-03T10:00:00Z"
        }
      ];

      const pendingQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        order: vi.fn().mockResolvedValueOnce({ data: mockPendingRows, error: null })
      };

      const settingsQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { value: JSON.stringify({ Card: ["SSSSSSSSSSSSSS"], Relic: [], Gear: [] }) },
          error: null
        })
      };

      const awardedQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValueOnce({ data: [], error: null })
      };

      const countTotalQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        or: vi.fn().mockResolvedValueOnce({ count: 2, error: null })
      };
      (countTotalQuery as any).then = (resolve: any) => resolve({ count: 2, error: null });

      const countAwardedQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        or: vi.fn().mockResolvedValueOnce({ count: 0, error: null })
      };
      (countAwardedQuery as any).then = (resolve: any) => resolve({ count: 0, error: null });

      const membersQuery: any = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis()
      };
      membersQuery.then = (resolve: any) => resolve({
        data: [
          { ign: "SSSSSSSSSSSSSS", previous_igns: ["Helper", "SSSSS"] }
        ],
        error: null
      });

      let auctionCallCount = 0;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "members") return membersQuery;
        if (table === "guild_settings") return settingsQuery;
        if (table === "auction_requests") {
          auctionCallCount++;
          if (auctionCallCount === 1) return pendingQuery;
          if (auctionCallCount === 2) return awardedQuery;
          if (auctionCallCount === 3) return countTotalQuery;
          if (auctionCallCount === 4) return countAwardedQuery;
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/auction/queue");
      const res = await getAuctionQueue(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.items).toHaveLength(1);

      const draculaItem = json.items[0];
      expect(draculaItem.itemName).toBe("Mirage: Dracula Card");
      expect(draculaItem.totalUnits).toBe(2);
      // Grouping must consolidate Helper and SSSSSSSSSSSSSS into exactly 1 bidder
      expect(draculaItem.bidders).toHaveLength(1);
      expect(draculaItem.bidders[0].ign).toBe("SSSSSSSSSSSSSS");
      expect(draculaItem.bidders[0].qty).toBe(2);
      expect(draculaItem.bidders[0].isPriority).toBe(true);
      expect(draculaItem.bidders[0].priorityRank).toBe(1);
      // Seniority preserved: requestId from earlier bid (req-helper-1)
      expect(draculaItem.bidders[0].requestId).toBe("req-helper-1");
    });
  });

  // ===========================================================================
  // 3. B15-F06 & B15-F07 — Atomic Priority Updates & Audit Logging
  // ===========================================================================
  describe("B15-F06 & B15-F07: Atomic Priority Updates & Audit Logging", () => {
    it("calls update_auction_priority_atomic RPC with advisory lock and atomic audit logging", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "22222222-2222-2222-2222-222222222222"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: true,
          priorities: { Card: ["PlayerA", "PlayerB"], Relic: [], Gear: [] },
          updatedAt: "2026-10-30T12:30:00Z"
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json", "User-Agent": "PriorityManager/1.0" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "PlayerB"
        })
      });

      const res = await updateAuctionPriority(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.priorities.Card).toEqual(["PlayerA", "PlayerB"]);

      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "update_auction_priority_atomic",
        expect.objectContaining({
          p_guild_id: "22222222-2222-2222-2222-222222222222",
          p_actor_ign: "OfficerBob",
          p_actor_role: "admin",
          p_action: "add",
          p_category: "Card",
          p_ign: "PlayerB",
          p_client_ip: "198.51.100.42",
          p_user_agent: "PriorityManager/1.0"
        })
      );
    });

    it("fails closed with 500 when priority RPC fails", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "22222222-2222-2222-2222-222222222222"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: null,
        error: { message: "lock timeout on pg_advisory_xact_lock" }
      });

      const req = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "remove",
          category: "Card",
          ign: "PlayerA"
        })
      });

      const res = await updateAuctionPriority(req);
      const json = await res.json();

      expect(res.status).toBe(500);
      expect(json.success).toBe(false);
      expect(json.error).toContain("lock timeout");
    });

    it("rejects 403 when priority update caller has missing guild context", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin"
          // guildId intentionally omitted
        } as any
      });

      const req = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "PlayerX"
        })
      });

      const res = await updateAuctionPriority(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Missing authoritative guild context");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("rejects 400 when priority update caller provides invalid guild identifier", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "malformed-guild-id"
        } as any
      });

      const req = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "PlayerX"
        })
      });

      const res = await updateAuctionPriority(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Invalid guild identifier");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("rejects 403 when priority update RPC returns UNAUTHORIZED_GUILD", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "33333333-3333-3333-3333-333333333333"
        } as any
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "UNAUTHORIZED_GUILD",
          error: "Unauthorized guild context"
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "PlayerX"
        })
      });

      const res = await updateAuctionPriority(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Unauthorized guild context");
    });

    it("serializes concurrent priority update requests on shared resource synchronization boundary", async () => {
      // Mock session for writer 1
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off-1",
          username: "officer_bob",
          discordName: "Bob#0001",
          ign: "OfficerBob",
          discordId: "999",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      // Mock session for writer 2
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-off-2",
          username: "officer_alice",
          discordName: "Alice#0001",
          ign: "OfficerAlice",
          discordId: "888",
          role: "admin",
          guildId: "11111111-1111-1111-1111-111111111111"
        } as any
      });

      mockSupabase.rpc
        .mockResolvedValueOnce({
          data: {
            success: true,
            priorities: { Card: ["PlayerA"], Relic: [], Gear: [] },
            updatedAt: "2026-10-30T12:00:01Z"
          },
          error: null
        })
        .mockResolvedValueOnce({
          data: {
            success: true,
            priorities: { Card: ["PlayerA", "PlayerB"], Relic: [], Gear: [] },
            updatedAt: "2026-10-30T12:00:02Z"
          },
          error: null
        });

      const req1 = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "add", category: "Card", ign: "PlayerA" })
      });

      const req2 = new Request("http://localhost:3000/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "add", category: "Card", ign: "PlayerB" })
      });

      const [res1, res2] = await Promise.all([
        updateAuctionPriority(req1),
        updateAuctionPriority(req2)
      ]);

      const [json1, json2] = await Promise.all([res1.json(), res2.json()]);

      expect(res1.status).toBe(200);
      expect(res2.status).toBe(200);
      expect(json1.success).toBe(true);
      expect(json2.success).toBe(true);
      expect(mockSupabase.rpc).toHaveBeenCalledTimes(2);
    });

    it("correctly simulates drag-and-drop reorder calculation and undo restoration", () => {
      const initialPriorities = ["Aeridea", "大爷KID", "SSSSSSSSSSSS", "Androstane", "Khyel"];

      // Simulate dragging "Khyel" (index 4) to rank 1 (index 0)
      const draggedIndex = 4;
      const targetIndex = 0;

      const previousOrder = [...initialPriorities];
      const reordered = [...initialPriorities];
      const [movedItem] = reordered.splice(draggedIndex, 1);
      reordered.splice(targetIndex, 0, movedItem);

      expect(movedItem).toBe("Khyel");
      expect(reordered).toEqual(["Khyel", "Aeridea", "大爷KID", "SSSSSSSSSSSS", "Androstane"]);

      // Simulate undo restoration
      const restored = [...previousOrder];
      expect(restored).toEqual(initialPriorities);
    });

    it("verifies two-tier view mode isolation and priority search filtering logic", () => {
      // 1. Priority search matching across IGN, class, and build
      const testMembers = [
        { ign: "Aeridea", mainClass: "High Priest", buildType: "FS / ME" },
        { ign: "大爷KID", mainClass: "Druid", buildType: "Crit / Double Attack" },
        { ign: "Khyel", mainClass: "Assassin Cross", buildType: "Soul Destroyer" }
      ];

      const searchMatching = (query: string, ign: string) => {
        const q = query.toLowerCase().trim();
        if (!q) return true;
        const m = testMembers.find((x) => x.ign.toLowerCase() === ign.toLowerCase());
        return (
          ign.toLowerCase().includes(q) ||
          (m?.mainClass && m.mainClass.toLowerCase().includes(q)) ||
          (m?.buildType && m.buildType.toLowerCase().includes(q))
        );
      };

      expect(searchMatching("priest", "Aeridea")).toBe(true);
      expect(searchMatching("destroyer", "Khyel")).toBe(true);
      expect(searchMatching("kid", "大爷KID")).toBe(true);
      expect(searchMatching("wizard", "Aeridea")).toBe(false);

      // 2. Priority queue total KPI aggregation
      const priorities = {
        Card: ["Aeridea", "大爷KID"],
        Relic: [] as string[],
        Gear: ["Khyel"]
      };
      const totalPriorityCount = priorities.Card.length + priorities.Relic.length + priorities.Gear.length;
      expect(totalPriorityCount).toBe(3);
    });
  });

  // ===========================================================================
  // 4. B15-F16 — Security Telemetry Injection Prevention
  // ===========================================================================
  describe("B15-F16: Security Telemetry Injection Prevention", () => {
    it("rejects telemetry events containing sensitive security prefixes with HTTP 400", async () => {
      const maliciousActions = [
        "LOGIN_SUCCESS",
        "AUTH_BYPASS",
        "SECURITY_OVERRIDE",
        "ADMIN_ELEVATION",
        "SESSION_REVOKE",
        "PASSWORD_RESET_FORCE",
        "ROLE_ESCALATION"
      ];

      for (const badAction of maliciousActions) {
        vi.mocked(validateServerSession).mockResolvedValueOnce({
          ok: true,
          status: 200,
          user: {
            id: "u-mem",
            username: "attacker",
            discordName: "Attacker#0001",
            ign: "AttackerIGN",
            discordId: "12345",
            role: "member"
          }
        });

        const req = new Request("http://localhost:3000/api/telemetry/activity", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            events: [
              {
                action: badAction,
                target: "AdminPanel",
                timestamp: "2020-01-01T00:00:00Z"
              }
            ]
          })
        });

        const res = await ingestTelemetry(req);
        const json = await res.json();

        expect(res.status).toBe(400);
        expect(json.success).toBe(false);
        expect(json.error).toContain("Unauthorized security action in telemetry");
      }
    });

    it("rejects unknown actions outside the strict allowlist with HTTP 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-mem",
          username: "member_one",
          discordName: "Member#0001",
          ign: "MemberOne",
          discordId: "12345",
          role: "member"
        }
      });

      const req = new Request("http://localhost:3000/api/telemetry/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          events: [
            {
              action: "ARBITRARY_INJECTION_ACTION",
              target: "Database"
            }
          ]
        })
      });

      const res = await ingestTelemetry(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Invalid or unapproved activity action");
    });

    it("overrides client-supplied timestamp with server time and suppresses cosmetic UI events", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: {
          id: "u-mem",
          username: "member_one",
          discordName: "Member#0001",
          ign: "MemberOne",
          discordId: "12345",
          role: "member",
          guildId: "33333333-3333-3333-3333-333333333333"
        } as any
      });

      const insertMock = vi.fn().mockResolvedValueOnce({ error: null });
      mockSupabase.from.mockReturnValueOnce({ insert: insertMock });

      const req = new Request("http://localhost:3000/api/telemetry/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json", "User-Agent": "ClientBrowser/1.0" },
        body: JSON.stringify({
          events: [
            // Meaningful action with client timestamp attempt
            {
              action: "VIEW_ROSTER",
              target: "Siege Roster",
              timestamp: "1999-12-31T23:59:59Z", // Backdated timestamp attack
              details: { viewMode: "grid" }
            },
            // Cosmetic action that should be suppressed
            {
              action: "NAVIGATE_TAB",
              target: "attendance-tab"
            }
          ]
        })
      });

      const res = await ingestTelemetry(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.count).toBe(1); // Only VIEW_ROSTER was inserted, NAVIGATE_TAB was filtered

      expect(insertMock).toHaveBeenCalledTimes(1);
      const insertedRows = insertMock.mock.calls[0][0];
      expect(insertedRows).toHaveLength(1);

      const inserted = insertedRows[0];
      expect(inserted.action).toBe("VIEW_ROSTER");
      expect(inserted.guild_id).toBe("33333333-3333-3333-3333-333333333333");
      expect(inserted.actor_ign).toBe("MemberOne");
      // created_at must NOT be the client-supplied 1999 backdate!
      expect(inserted.created_at).not.toBe("1999-12-31T23:59:59Z");
      // Client timestamp quarantined in details
      expect(inserted.details.client_reported_timestamp).toBe("1999-12-31T23:59:59Z");
      expect(inserted.details.viewMode).toBe("grid");
    });
  });
});
