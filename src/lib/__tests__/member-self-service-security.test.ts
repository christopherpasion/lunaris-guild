import { describe, it, expect, vi, beforeEach } from "vitest";

// Hoisted mocks for auth and database
const { mockSupabase } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn()
    }
  };
});

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) => {
    return new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
      status: validated.status || 401,
      headers: { "Content-Type": "application/json" }
    });
  }),
  isAtLeastAdmin: (role: any) => role === "admin" || role === "superadmin" || role === "godadmin",
  isAtLeastSuperAdmin: (role: any) => role === "superadmin" || role === "godadmin",
  SESSION_COOKIE_NAME: "lunaris_session"
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(undefined),
  extractClientIp: vi.fn().mockReturnValue("127.0.0.1")
}));

import { validateServerSession } from "@/src/lib/auth";
import { parseStrictNumeric } from "@/src/lib/numeric-stats";
import { POST as cancelAuctionBid } from "@/app/api/member/auction/cancel/route";
import { POST as awardAuctionItem } from "@/app/api/auction/award/route";
import { POST as fileAbsence } from "@/app/api/member/absence/route";
import { POST as updateMemberStats } from "@/app/api/member/stats/route";
import { POST as scanMemberStats } from "@/app/api/member/stats/scan/route";

describe("TASK-P1-12 Step 1.12B — Member Self-Service Security & Integrity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSupabase.from.mockReset();
    mockSupabase.rpc.mockReset();
  });

  // ===========================================================================
  // 1. B14-F04 — Strict Numeric Parsing
  // ===========================================================================
  describe("B14-F04: Strict Numeric Statistics Parsing", () => {
    it("accepts valid comma-separated integers and decimals", () => {
      const resInt = parseStrictNumeric("12,345", { allowDecimal: false });
      expect(resInt.ok).toBe(true);
      expect(resInt.value).toBe(12345);

      const resDec = parseStrictNumeric("1,234.56", { allowDecimal: true });
      expect(resDec.ok).toBe(true);
      expect(resDec.value).toBe(1234.56);

      const resNum = parseStrictNumeric(45000);
      expect(resNum.ok).toBe(true);
      expect(resNum.value).toBe(45000);
    });

    it("preserves legitimate zero values (0, '0', '0.0', '0%')", () => {
      expect(parseStrictNumeric(0).value).toBe(0);
      expect(parseStrictNumeric("0").value).toBe(0);
      expect(parseStrictNumeric("0.0").value).toBe(0);
      expect(parseStrictNumeric("0%").value).toBe(0);
    });

    it("preserves supported negative values and decimals when allowed", () => {
      const resNeg = parseStrictNumeric("-15.5%", { allowNegative: true, allowDecimal: true });
      expect(resNeg.ok).toBe(true);
      expect(resNeg.value).toBe(-15.5);
    });

    it("rejects malformed grouping such as '12,34,5'", () => {
      const res = parseStrictNumeric("12,34,5");
      expect(res.ok).toBe(false);
      expect(res.error).toContain("invalid number format");
    });

    it("rejects trailing garbage such as '100px' and '50abc'", () => {
      expect(parseStrictNumeric("100px").ok).toBe(false);
      expect(parseStrictNumeric("50abc").ok).toBe(false);
    });

    it("rejects NaN, Infinity, and -Infinity", () => {
      expect(parseStrictNumeric(NaN).ok).toBe(false);
      expect(parseStrictNumeric(Infinity).ok).toBe(false);
      expect(parseStrictNumeric("-Infinity").ok).toBe(false);
    });

    it("distinguishes missing optional values from malformed values", () => {
      const missingUndefined = parseStrictNumeric(undefined);
      expect(missingUndefined.ok).toBe(true);
      expect(missingUndefined.isMissing).toBe(true);
      expect(missingUndefined.value).toBeUndefined();

      const missingEmpty = parseStrictNumeric("");
      expect(missingEmpty.ok).toBe(true);
      expect(missingEmpty.isMissing).toBe(true);

      const malformed = parseStrictNumeric("invalid_str");
      expect(malformed.ok).toBe(false);
      expect(malformed.isMissing).toBe(false);
      expect(malformed.error).toBeDefined();
    });
  });

  // ===========================================================================
  // 2. B14-F01 — Atomic Auction Cancellation
  // ===========================================================================
  describe("B14-F01: Atomic Auction Cancellation Gate", () => {
    it("rejects cancellation if the request belongs to another member and caller is not admin (403)", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      // Target row belongs to PlayerTwo
      const existingReq = {
        request_id: "req-123",
        user_id: "222",
        ign: "PlayerTwo",
        canonical_item: "Ghostring Card",
        status: "Pending"
      };

      const selectQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingReq, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(selectQuery);

      const req = new Request("http://localhost:3000/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "req-123" })
      });
      const res = await cancelAuctionBid(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Forbidden");
    });

    it("rejects cancellation with 409 if request is already non-Pending (e.g. Awarded)", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      const existingReq = {
        request_id: "req-123",
        user_id: "111",
        ign: "PlayerOne",
        canonical_item: "Ghostring Card",
        status: "Awarded"
      };

      const selectQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingReq, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(selectQuery);

      const req = new Request("http://localhost:3000/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "req-123" })
      });
      const res = await cancelAuctionBid(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toContain("already awarded");
    });

    it("fails with 409 if a concurrent award mutated status to Awarded before cancel update executed", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      const existingReq = {
        request_id: "req-123",
        user_id: "111",
        ign: "PlayerOne",
        canonical_item: "Ghostring Card",
        status: "Pending"
      };

      const selectQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingReq, error: null })
      };

      // Atomic update finds 0 rows because concurrent award changed status to Awarded
      mockSupabase.from.mockReturnValueOnce(selectQuery);
      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          conflict: true,
          code: "CONFLICT",
          error: "Cannot cancel: Auction request is no longer pending (current status: Awarded)."
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "req-123" })
      });
      const res = await cancelAuctionBid(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toContain("no longer pending");
      expect(json.error).toContain("Awarded");
    });

    it("Order 2: Cancel wins first, Award attempts second -> Award rejected with 409", async () => {
      // Officer sessions
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer_alice", discordName: "Alice#0001", ign: "OfficerAlice", discordId: "999", role: "admin", guildId: "11111111-1111-1111-1111-111111111111" } as any
      });

      // Award route attempts to atomically claim the request, but it was already cancelled
      const claimQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        select: vi.fn().mockResolvedValueOnce({ data: [], error: null }) // 0 rows matched because status was Cancelled
      };

      mockSupabase.from.mockReturnValueOnce(claimQuery);
      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "ALREADY_PROCESSED",
          error: "Auction request is no longer pending or was already awarded."
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Ghostring Card",
          ign: "PlayerOne",
          requestId: "req-123",
          discordId: "111"
        })
      });

      const res = await awardAuctionItem(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toContain("no longer pending");
    });

    it("executes cancel_auction_request_atomic RPC when Migration 10 is available", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      const existingReq = {
        request_id: "req-123",
        user_id: "111",
        ign: "PlayerOne",
        canonical_item: "Ghostring Card",
        status: "Pending"
      };

      const selectQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingReq, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(selectQuery);
      mockSupabase.rpc.mockResolvedValueOnce({
        data: { success: true, message: "Cancelled successfully" },
        error: null
      });

      const req = new Request("http://localhost:3000/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "req-123" })
      });
      const res = await cancelAuctionBid(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "cancel_auction_request_atomic",
        expect.objectContaining({
          p_request_id: "req-123",
          p_actor_ign: "PlayerOne",
          p_is_admin: false
        })
      );
    });

    it("fails closed with 500 without mutating state if cancel RPC encounters an error", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      const existingReq = {
        request_id: "req-123",
        user_id: "111",
        ign: "PlayerOne",
        canonical_item: "Ghostring Card",
        status: "Pending"
      };

      const selectQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingReq, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(selectQuery);
      mockSupabase.rpc.mockResolvedValueOnce({
        data: null,
        error: { message: "connection to server at 127.0.0.1 failed" }
      });

      const req = new Request("http://localhost:3000/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "req-123" })
      });
      const res = await cancelAuctionBid(req);
      const json = await res.json();

      expect(res.status).toBe(500);
      expect(json.success).toBe(false);
      expect(json.error).toContain("connection to server");
    });
  });

  // ===========================================================================
  // 3. B14-F03 — Future Absence Persistence
  // ===========================================================================
  describe("B14-F03: Future Absence Persistence without Fictitious Events", () => {
    it("persists future absence in public.attendance_loas even when matching events do not exist", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "admin" },
        member: { id: "m-1", ign: "PlayerOne", guild_id: "g-uuid-1", discord_id: "111" } as any
      });

      const memberQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { id: "m-1", ign: "PlayerOne", guild_id: "g-uuid-1", discord_id: "111" },
          error: null
        })
      };

      const loasUpsertQuery = {
        upsert: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      // Events query returns 0 matching events (future date without scheduled raid event)
      const eventsQuery = {
        select: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        lte: vi.fn().mockResolvedValueOnce({ data: [], error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(memberQuery)
        .mockReturnValueOnce(loasUpsertQuery)
        .mockReturnValueOnce(eventsQuery);

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-12-25"],
          status: "EXCUSED",
          reason: "Family Holiday",
          eventName: "Guild League"
        })
      });
      const res = await fileAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verifies public.attendance_loas received the future absence
      expect(loasUpsertQuery.upsert).toHaveBeenCalledWith(
        expect.objectContaining({
          guild_id: "g-uuid-1",
          member_id: "m-1",
          target_date: "2026-12-25",
          status: "Excused",
          reason: "Family Holiday",
          is_active: true
        }),
        expect.any(Object)
      );
    });

    it("marks attendance_loas inactive when member submits CANCEL or PRESENT status", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "admin" },
        member: { id: "m-1", ign: "PlayerOne", guild_id: "g-uuid-1", discord_id: "111" } as any
      });

      const memberQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { id: "m-1", ign: "PlayerOne", guild_id: "g-uuid-1", discord_id: "111" },
          error: null
        })
      };

      const loasUpdateQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis()
      };

      const eventsQuery = {
        select: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        lte: vi.fn().mockResolvedValueOnce({ data: [], error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(memberQuery)
        .mockReturnValueOnce(loasUpdateQuery)
        .mockReturnValueOnce(eventsQuery);

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-12-25"],
          status: "CANCEL",
          reason: "Plans changed, will attend"
        })
      });
      const res = await fileAbsence(req);

      expect(res.status).toBe(200);
      expect(loasUpdateQuery.update).toHaveBeenCalledWith(
        expect.objectContaining({
          is_active: false
        })
      );
    });
  });

  // ===========================================================================
  // 4. B14-F05 — Partial Stat Scans & Preserving Unmentioned Fields
  // ===========================================================================
  describe("B14-F05: Partial Stat Updates & Retaining Secondary PvP Fields", () => {
    it("preserves previous combat stats when a member submits a partial stats update", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "admin" }
      });

      const memberQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { id: "m-1", ign: "PlayerOne", build_type: "ADL", discord_id: "111" },
          error: null
        })
      };

      // Previous stat record has high HP, ATK, and secondary stats
      const prevStats = {
        hp: 85000,
        patk: 12000,
        matk: 0,
        defense: 3500,
        gearRating: 52000,
        pdmgReduction: 45.5,
        mediumReduction: 30.0
      };

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: { stats: prevStats }, error: null })
      };

      const insertStatQuery = {
        insert: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(memberQuery)
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      // User submits ONLY gear rating and physical damage reduction update
      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            gearRating: "54,500",
            physicalDamageReduction: "48.2%"
          }
        })
      });
      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verifies newly submitted stats were updated
      expect(json.stats.gearRating).toBe(54500);
      expect(json.stats.physicalDamageReduction).toBe(48.2);

      // Verifies unmentioned previous stats were PRESERVED instead of wiped out to 0
      expect(json.stats.hp).toBe(85000);
      expect(json.stats.patk).toBe(12000);
      expect(json.stats.defense).toBe(3500);
      expect(json.stats.mediumReduction).toBe(30.0);
    });

    it("rejects malformed stat values with 400 Bad Request instead of silently converting to 0", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "admin" }
      });

      const memberQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { id: "m-1", ign: "PlayerOne", build_type: "ADL", discord_id: "111" },
          error: null
        })
      };

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(memberQuery)
        .mockReturnValueOnce(prevStatQuery);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: "12,34,56" // Malformed commas
          }
        })
      });
      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("invalid number format");
    });
  });

  // ===========================================================================
  // 5. B14-F06 — AI Vision Provider Errors & Quota Classification
  // ===========================================================================
  describe("B14-F06: AI Vision Provider Error Classification", () => {
    it("returns 503 with Retry-After when upstream AI provider reports daily quota exhaustion", async () => {
      process.env.GEMINI_API_KEY = "test-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      // Mock fetch returning 429 ResourceExhausted
      const originalFetch = global.fetch;
      global.fetch = vi.fn().mockResolvedValue({
        ok: false,
        status: 429,
        headers: new Headers({ "Retry-After": "3600" }),
        text: vi.fn().mockResolvedValue("Quota exceeded: RESOURCE_EXHAUSTED for project 12345")
      } as any);

      try {
        const req = new Request("http://localhost:3000/api/member/stats/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            image: "data:image/jpeg;base64,mockBase64Data"
          })
        });
        const res = await scanMemberStats(req);
        const json = await res.json();

        expect(res.status).toBe(503);
        expect(json.success).toBe(false);
        expect(json.error).toContain("quota is currently exhausted");
        expect(res.headers.get("Retry-After")).toBe("3600");
      } finally {
        global.fetch = originalFetch;
      }
    });

    it("returns 422 Unprocessable Entity when image scan succeeds (200) but no combat stats are detectable", async () => {
      process.env.GEMINI_API_KEY = "test-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player_one", discordName: "PlayerOne#0001", ign: "PlayerOne", discordId: "111", role: "member" }
      });

      // Mock fetch returning valid JSON with all zeroes/unrecognized
      const originalFetch = global.fetch;
      global.fetch = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: vi.fn().mockResolvedValue({
          candidates: [
            {
              content: {
                parts: [
                  { text: JSON.stringify({ hp: 0, base_atk: 0, gear_rating: 0, is_refine_screen: false }) }
                ]
              }
            }
          ]
        })
      } as any);

      try {
        const req = new Request("http://localhost:3000/api/member/stats/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            image: "data:image/jpeg;base64,mockBase64Data"
          })
        });
        const res = await scanMemberStats(req);
        const json = await res.json();

        expect(res.status).toBe(422);
        expect(json.success).toBe(false);
        expect(json.error).toContain("Could not detect combat stats");
      } finally {
        global.fetch = originalFetch;
      }
    });
  });
});
