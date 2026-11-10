import { describe, it, expect, vi, beforeEach } from "vitest";
import { POST as priorityPost } from "@/app/api/auction/priority/route";
import { createEmptyRosterTemplate } from "@/src/lib/roster";
import { normalizeSavedRosterSnapshot } from "@/src/features/shared/tactical-helpers";
import type { Member } from "@/src/types";

// Mock Supabase client
const mockRpc = vi.fn();
const mockFrom = vi.fn();
const mockSelect = vi.fn();
const mockEq = vi.fn();
const mockMaybeSingle = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: any[]) => mockRpc(...args),
    from: (...args: any[]) => mockFrom(...args)
  }
}));

// Mock validateServerSession to simulate authenticated officer
vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn().mockResolvedValue({
    ok: true,
    user: { id: "officer-uuid-1", ign: "GuildOfficer", role: "admin", guildId: "00000000-0000-0000-0000-000000000001" },
    member: { id: "officer-uuid-1", ign: "GuildOfficer", role: "admin", guild_id: "00000000-0000-0000-0000-000000000001" }
  }),
  buildSessionFailureResponse: vi.fn()
}));

describe("TASK-P1-13 Step 1.13D — Auction UI & Priority Member Validation (B20-F09, B20-F10, B20-F11)", () => {
  beforeEach(() => {
    vi.clearAllMocks();

    mockFrom.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: vi.fn().mockReturnValue({
            eq: vi.fn().mockResolvedValue({
              data: [
                { id: "mem-1", ign: "Alice", status: "Active" },
                { id: "mem-2", ign: "Bob", status: "Active" },
                { id: "mem-3", ign: "Charlie", status: "Active" }
              ],
              error: null
            })
          })
        };
      }
      if (table === "guild_settings") {
        return {
          select: vi.fn().mockReturnValue({
            eq: vi.fn().mockReturnValue({
              maybeSingle: vi.fn().mockResolvedValue({
                data: {
                  key: "auction_priority_categories",
                  value: JSON.stringify({ Card: ["HistoricalPlayer"], Relic: [], Gear: [] })
                },
                error: null
              })
            })
          })
        };
      }
      return {
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null })
          })
        })
      };
    });

    mockRpc.mockResolvedValue({
      data: {
        success: true,
        priorities: { Card: ["Alice"], Relic: [], Gear: [] },
        updatedAt: new Date().toISOString()
      },
      error: null
    });
  });

  describe("B20-F10: Authoritative Priority Member Validation", () => {
    it("rejects addition of an unknown or non-guild member", async () => {
      const req = new Request("http://localhost/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "IntruderNotFromGuild"
        })
      });

      const res = await priorityPost(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("is not an active member of this guild");
      expect(mockRpc).not.toHaveBeenCalled();
    });

    it("rejects empty and whitespace-only IGN values", async () => {
      const req = new Request("http://localhost/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "   "
        })
      });

      const res = await priorityPost(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(mockRpc).not.toHaveBeenCalled();
    });

    it("accepts valid guild member and normalizes casing to canonical IGN", async () => {
      const req = new Request("http://localhost/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "add",
          category: "Card",
          ign: "alice" // lower-case entered
        })
      });

      const res = await priorityPost(req);
      expect(res.status).toBe(200);
      expect(mockRpc).toHaveBeenCalledWith("update_auction_priority_atomic", expect.objectContaining({
        p_ign: "Alice", // normalized to canonical casing from members table
        p_action: "add",
        p_category: "Card"
      }));
    });

    it("rejects case-only duplicate entries in full priority set payload", async () => {
      const req = new Request("http://localhost/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "set",
          priorities: {
            Card: ["Alice", "alice"], // duplicate with different casing
            Relic: [],
            Gear: []
          }
        })
      });

      const res = await priorityPost(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("Duplicate member 'alice' in Card priority list");
    });

    it("preserves valid historical priority entries not present in current members table", async () => {
      const req = new Request("http://localhost/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "set",
          priorities: {
            Card: ["HistoricalPlayer", "Bob"], // HistoricalPlayer was in existing settings
            Relic: [],
            Gear: []
          }
        })
      });

      const res = await priorityPost(req);
      expect(res.status).toBe(200);
      expect(mockRpc).toHaveBeenCalledWith("update_auction_priority_atomic", expect.objectContaining({
        p_action: "set",
        p_priorities: expect.objectContaining({
          Card: ["HistoricalPlayer", "Bob"]
        })
      }));
    });

    it("rejects arbitrary new non-guild members in set action", async () => {
      const req = new Request("http://localhost/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "set",
          priorities: {
            Card: ["Alice", "UnregisteredPlayer99"],
            Relic: [],
            Gear: []
          }
        })
      });

      const res = await priorityPost(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("does not belong to this guild");
    });
  });

  describe("B20-F09 & B20-F11: Roster 150-Slot Parity & Boundary Assertions", () => {
    it("creates empty template with exactly 150 slots across 12 Elite and 18 Sub parties", () => {
      const template = createEmptyRosterTemplate();
      expect(template.length).toBe(2);

      const elite = template[0];
      const sub = template[1];
      expect(elite.parties.length).toBe(12);
      expect(sub.parties.length).toBe(18);

      const totalSlots = template.reduce((acc, raid) => acc + raid.parties.reduce((pAcc, p) => pAcc + p.slots.length, 0), 0);
      expect(totalSlots).toBe(150);
    });

    it("guarantees boundary slot Sub Party 18 Slot 5 is correctly indexed and assigned DPS role", () => {
      const template = createEmptyRosterTemplate();
      const sub = template[1];
      const p18 = sub.parties[17];
      expect(p18.number).toBe(18);
      expect(p18.slots.length).toBe(5);

      const s5 = p18.slots[4];
      expect(s5.id).toBe("sub-p18-s5");
      expect(s5.role).toBe("DPS");
    });

    it("expands legacy 130-slot snapshot to 150 slots preserving slot data", () => {
      const template = createEmptyRosterTemplate();
      const legacySnapshot = [
        template[0],
        { ...template[1], parties: template[1].parties.slice(0, 14) }
      ];
      expect(legacySnapshot[1].parties.length).toBe(14);

      const normalized = normalizeSavedRosterSnapshot(legacySnapshot);
      expect(normalized).not.toBeNull();
      expect(normalized![1].parties.length).toBe(18);

      const totalSlots = normalized!.reduce((acc, raid) => acc + raid.parties.reduce((pAcc, p) => pAcc + p.slots.length, 0), 0);
      expect(totalSlots).toBe(150);
    });
  });
});
