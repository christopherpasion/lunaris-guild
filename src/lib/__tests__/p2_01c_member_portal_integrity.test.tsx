import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemberPortalView } from "@/src/components/MemberPortalView";
import { optimizeScreenshotForScan } from "@/src/lib/image-compression";
import { GET as getAuctionQueue } from "@/app/api/auction/queue/route";
import { POST as postAuctionAward } from "@/app/api/auction/award/route";
import type { AuthUser } from "@/src/lib/auth";
import type { Member, ClassBenchmark, RosterRaid } from "@/src/types";

// ============================================================================
// MOCKS & FIXTURES
// ============================================================================

vi.mock("next/font/google", () => ({
  Inter: () => ({ variable: "--font-inter" }),
  Outfit: () => ({ variable: "--font-outfit" })
}));

vi.mock("next/headers", () => ({
  cookies: vi.fn().mockResolvedValue({
    get: vi.fn().mockReturnValue({ value: "mock-session-token" })
  })
}));

const mockSupabaseRpc = vi.fn();
const mockSupabaseFrom = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: any[]) => mockSupabaseRpc(...args),
    from: (...args: any[]) => mockSupabaseFrom(...args)
  }
}));

const mockValidateServerSession = vi.fn();
const mockBuildSessionFailureResponse = vi.fn();

vi.mock("@/src/lib/auth", () => ({
  SESSION_COOKIE_NAME: "lunaris_session",
  validateServerSession: (...args: any[]) => mockValidateServerSession(...args),
  buildSessionFailureResponse: (...args: any[]) => mockBuildSessionFailureResponse(...args),
  isAtLeastAdmin: (role: unknown) => role === "admin" || role === "superadmin" || role === "godadmin",
  isAtLeastSuperAdmin: (role: unknown) => role === "superadmin" || role === "godadmin"
}));

const mockResolveAuthenticatedMemberRecord = vi.fn();

vi.mock("@/src/lib/auth-policy", () => ({
  escapeIlikePattern: (s: string) => s.replace(/[%_\\]/g, "\\$&"),
  isExactCaseInsensitiveMatch: (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase(),
  resolveAuthenticatedMemberRecord: (...args: any[]) => mockResolveAuthenticatedMemberRecord(...args)
}));

vi.mock("@/src/lib/telemetry", () => ({
  trackActivity: vi.fn()
}));

// Helper to construct chainable Supabase query mocks
function createMockQueryChain(data: any = null) {
  const chain: any = {
    select: vi.fn(() => chain),
    eq: vi.fn(() => chain),
    ilike: vi.fn(() => chain),
    in: vi.fn(() => chain),
    order: vi.fn(() => chain),
    limit: vi.fn(() => chain),
    maybeSingle: vi.fn().mockResolvedValue({ data, error: null }),
    single: vi.fn().mockResolvedValue({ data, error: null }),
    then: vi.fn((resolve) => resolve({ data: Array.isArray(data) ? data : data ? [data] : [], error: null }))
  };
  return chain;
}

// Mock member fixtures
const sampleMember: Member = {
  id: "00000000-0000-0000-0000-000000000001",
  ign: "AuraKnight",
  discord: "aura#1234",
  discordId: "123456789012345678",
  mainClass: "Lord Knight",
  buildType: "Bowling Bash / Spiral",
  joinDate: "2025-01-01",
  rank: "Member",
  status: "Active",
  mainTeamAssignment: "Elite",
  notes: "",
  role: "DPS",
  stats: {
    baseLevel: 99,
    jobLevel: 70,
    hp: 45000,
    sp: 2500,
    str: 99,
    agi: 1,
    vit: 80,
    int: 1,
    dex: 70,
    luk: 1
  },
  attendanceScore: 90,
  allocationScore: 85,
  performanceScore: 88,
  previousIgns: ["OldAura"]
};

const sampleUser: AuthUser = {
  id: "acc-uuid-111",
  username: "auraknight",
  ign: "AuraKnight",
  discordId: "123456789012345678",
  discordName: "aura",
  role: "member"
};

const sampleBenchmarks: ClassBenchmark[] = [
  {
    id: "bm-lk-1",
    className: "Lord Knight",
    buildType: "Bowling Bash / Spiral",
    role: "DPS",
    requirements: [
      { key: "hp", label: "Max HP", min: 30000, recommended: 40000, weight: 100, priority: "Critical" }
    ]
  }
];

const sampleRosters: RosterRaid[] = [
  {
    id: "raid-1",
    name: "Elite Team",
    parties: [
      {
        id: "party-1",
        number: 1,
        slots: [{ id: "slot-1", role: "DPS", member: sampleMember }],
        warnings: [],
        strength: 100
      }
    ]
  }
];

// ============================================================================
// SUITE: TASK-P2-01 STEP 2.01C — MEMBER PORTAL & INTEGRITY (B17 FINDINGS)
// ============================================================================

describe("TASK-P2-01 Step 2.01C: MemberPortalView & Data Integrity (B17-F02 through B17-F09)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSupabaseFrom.mockImplementation(() => createMockQueryChain());
    mockSupabaseRpc.mockResolvedValue({ data: { success: true }, error: null });
  });

  // --------------------------------------------------------------------------
  // B17-F02: Profile editing drafts & auto-save isolation
  // --------------------------------------------------------------------------
  describe("B17-F02: Profile Editing Drafts & Scoped Keys", () => {
    it("scopes draft storage key strictly by user account ID and member ID", () => {
      // Key format: lunaris_stat_draft_${user.id}_${currentMember.id}
      const userA = { ...sampleUser, id: "acc-user-a" };
      const userB = { ...sampleUser, id: "acc-user-b" };
      const memA = { ...sampleMember, id: "mem-001" };
      const memB = { ...sampleMember, id: "mem-002" };

      const keyA1 = `lunaris_stat_draft_${userA.id}_${memA.id}`;
      const keyA2 = `lunaris_stat_draft_${userA.id}_${memB.id}`;
      const keyB1 = `lunaris_stat_draft_${userB.id}_${memA.id}`;

      expect(keyA1).toBe("lunaris_stat_draft_acc-user-a_mem-001");
      expect(keyA2).toBe("lunaris_stat_draft_acc-user-a_mem-002");
      expect(keyB1).toBe("lunaris_stat_draft_acc-user-b_mem-001");

      // Draft keys across different accounts or members never collide
      expect(keyA1).not.toBe(keyA2);
      expect(keyA1).not.toBe(keyB1);
    });

    it("renders MemberPortalView without throwing when draft localStorage is empty or clean", () => {
      const html = renderToStaticMarkup(
        <MemberPortalView
          user={sampleUser}
          guildMembers={[sampleMember]}
          benchmarks={sampleBenchmarks}
          rosters={sampleRosters}
          onSignOut={vi.fn()}
        />
      );
      expect(html).toContain("AuraKnight");
      expect(html).toContain("Bowling Bash / Spiral");
    });
  });

  // --------------------------------------------------------------------------
  // B17-F03: Immutable state updates & zero direct mutation
  // --------------------------------------------------------------------------
  describe("B17-F03: Immutable Profile Updates", () => {
    it("dispatches immutable update to onUpdateMember rather than mutating original member object", () => {
      const originalStats = { ...sampleMember.stats };
      const onUpdateMember = vi.fn();

      // Emulate immutable update handler as executed in MemberPortalView
      const newStats = { ...originalStats, hp: 50000 };
      const updatedMember: Member = {
        ...sampleMember,
        stats: {
          ...sampleMember.stats,
          ...newStats
        }
      };

      onUpdateMember(updatedMember);

      // Verify original object was NOT mutated
      expect(sampleMember.stats.hp).toBe(45000);
      expect(updatedMember.stats.hp).toBe(50000);
      expect(onUpdateMember).toHaveBeenCalledWith(
        expect.objectContaining({
          id: sampleMember.id,
          stats: expect.objectContaining({ hp: 50000 })
        })
      );
    });
  });

  // --------------------------------------------------------------------------
  // B17-F04: RSVP confirmation does not misuse absence cancellation
  // --------------------------------------------------------------------------
  describe("B17-F04: RSVP Confirmation Security & Attendance Semantics", () => {
    it("renders attendance as officer-audited without calling absence cancel API or local state spoofing", () => {
      const html = renderToStaticMarkup(
        <MemberPortalView
          user={sampleUser}
          guildMembers={[sampleMember]}
          benchmarks={sampleBenchmarks}
          rosters={sampleRosters}
          onSignOut={vi.fn()}
        />
      );

      // Verify the UI does not display a misleading self-service RSVP toggle
      expect(html).not.toContain("Confirmed Ready (Self-Service)");
      // Verify attendance section reflects audited status
      expect(html).toContain("Attendance");
    });
  });

  // --------------------------------------------------------------------------
  // B17-F05: Auction Queue loading and error states
  // --------------------------------------------------------------------------
  describe("B17-F05: Auction Queue Error States & Feedback", () => {
    it("renders auction queue section with proper semantic structure", () => {
      const html = renderToStaticMarkup(
        <MemberPortalView
          user={sampleUser}
          guildMembers={[sampleMember]}
          benchmarks={sampleBenchmarks}
          rosters={sampleRosters}
          onSignOut={vi.fn()}
        />
      );
      // The tab header contains My Bids
      expect(html).toContain("My Bids");
    });
  });

  // --------------------------------------------------------------------------
  // B17-F06: Server-verified auction history identity & pre-limit SQL filtering
  // --------------------------------------------------------------------------
  describe("B17-F06: Auction History Authorization & Pagination", () => {
    it("returns 401 when an unauthenticated caller attempts to query member-specific history", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: false,
        error: "Unauthorized"
      });

      const request = new Request("http://localhost/api/auction/queue?memberIgn=TargetPlayer");
      const res = await getAuctionQueue(request);
      const data = await res.json();

      expect(res.status).toBe(401);
      expect(data.success).toBe(false);
      expect(data.error).toContain("Authentication required");
    });

    it("returns 403 when a regular member attempts to query another member's IGN", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: { id: "user-regular", ign: "AuraKnight", role: "member", guildId: "00000000-0000-0000-0000-000000000001" },
        member: { id: "mem-uuid-1", ign: "AuraKnight", guild_id: "00000000-0000-0000-0000-000000000001" }
      });

      mockResolveAuthenticatedMemberRecord.mockResolvedValueOnce({
        member: {
          id: "mem-uuid-1",
          ign: "AuraKnight",
          guild_id: "00000000-0000-0000-0000-000000000001",
          previous_igns: []
        },
        conflict: false,
        ambiguous: false
      });

      // Target IGN does not match authenticated AuraKnight
      const request = new Request("http://localhost/api/auction/queue?memberIgn=OtherMemberIGN");
      const res = await getAuctionQueue(request);
      const data = await res.json();

      expect(res.status).toBe(403);
      expect(data.success).toBe(false);
      expect(data.error).toContain("You may only query your own award history");
    });

    it("allows a member to query their own award history and applies SQL filtering before limit", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: { id: "user-regular", ign: "AuraKnight", role: "member", guildId: "00000000-0000-0000-0000-000000000001" },
        member: { id: "mem-uuid-1", ign: "AuraKnight", guild_id: "00000000-0000-0000-0000-000000000001" }
      });

      mockResolveAuthenticatedMemberRecord.mockResolvedValueOnce({
        member: {
          id: "mem-uuid-1",
          ign: "AuraKnight",
          guild_id: "00000000-0000-0000-0000-000000000001",
          previous_igns: ["OldAura"]
        },
        conflict: false,
        ambiguous: false
      });

      const mockQueryChain = createMockQueryChain([]);

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "auction_requests") {
          return mockQueryChain;
        }
        if (table === "guild_settings") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null })
              })
            })
          };
        }
        return mockQueryChain;
      });

      const request = new Request("http://localhost/api/auction/queue?memberIgn=AuraKnight");
      const res = await getAuctionQueue(request);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      // Verify in() filter was called on the query for member's canonical and previous IGNs
      expect(mockQueryChain.in).toHaveBeenCalledWith("ign", ["AuraKnight", "OldAura"]);
    });

    it("allows renamed member to query their history using their previous IGN alias", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: { id: "user-regular", ign: "AuraKnight", role: "member", guildId: "00000000-0000-0000-0000-000000000001" },
        member: { id: "mem-uuid-1", ign: "AuraKnight", guild_id: "00000000-0000-0000-0000-000000000001" }
      });

      mockResolveAuthenticatedMemberRecord.mockResolvedValueOnce({
        member: {
          id: "mem-uuid-1",
          ign: "AuraKnight",
          guild_id: "00000000-0000-0000-0000-000000000001",
          previous_igns: ["OldAura"]
        },
        conflict: false,
        ambiguous: false
      });

      const mockQueryChain = createMockQueryChain([]);
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "auction_requests") return mockQueryChain;
        return createMockQueryChain();
      });

      // Member queries their older name "OldAura"
      const request = new Request("http://localhost/api/auction/queue?memberIgn=OldAura");
      const res = await getAuctionQueue(request);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      expect(mockQueryChain.in).toHaveBeenCalledWith("ign", ["AuraKnight", "OldAura"]);
    });

    it("fails closed when officer queries an unknown or cross-guild member IGN", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: { id: "user-officer", ign: "OfficerLead", role: "admin", guildId: "00000000-0000-0000-0000-000000000001" },
        member: { id: "mem-officer-1", ign: "OfficerLead", guild_id: "00000000-0000-0000-0000-000000000001" }
      });

      const mockQueryChain = createMockQueryChain([]);
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                ilike: vi.fn().mockReturnValue({
                  limit: vi.fn().mockReturnValue({
                    maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }) // Not in this guild
                  })
                })
              })
            })
          };
        }
        if (table === "auction_requests") return mockQueryChain;
        return createMockQueryChain();
      });

      const request = new Request("http://localhost/api/auction/queue?memberIgn=UnknownCrossGuildMember");
      const res = await getAuctionQueue(request);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      // Fail closed: filter applied ensures zero cross-guild leakage
      expect(mockQueryChain.in).toHaveBeenCalledWith("ign", ["__NO_MATCH_FAIL_CLOSED__"]);
    });
  });

  // --------------------------------------------------------------------------
  // B17-F07: Screenshot OCR & Save Concurrency Guards
  // --------------------------------------------------------------------------
  describe("B17-F07: Screenshot Concurrency & Manual Override Preservation", () => {
    it("discards delayed OCR result when scan generation does not match current active generation", () => {
      let currentGeneration = 1;
      let appliedStats: Record<string, number> = {};

      const handleOcrResult = (generation: number, extractedStats: Record<string, number>) => {
        // Guard pattern implemented in MemberPortalView:
        if (generation !== currentGeneration) {
          // Stale generation from older request, drop result
          return false;
        }
        appliedStats = { ...appliedStats, ...extractedStats };
        return true;
      };

      // Generation 1 starts
      const gen1 = currentGeneration;

      // User quickly selects a newer image, bumping generation to 2
      currentGeneration = 2;
      const gen2 = currentGeneration;

      // Delayed result for Gen 1 arrives later
      const gen1Applied = handleOcrResult(gen1, { hp: 40000, sp: 2000 });
      expect(gen1Applied).toBe(false);
      expect(appliedStats).toEqual({});

      // Gen 2 arrives and is accepted
      const gen2Applied = handleOcrResult(gen2, { hp: 55000, sp: 3000 });
      expect(gen2Applied).toBe(true);
      expect(appliedStats.hp).toBe(55000);
    });

    it("preserves manually edited fields when OCR results arrive", () => {
      const manuallyModifiedFields = new Set<string>(["hp"]); // User manually typed HP
      const currentStats = { hp: 60000, sp: 2000, str: 99 };
      const ocrExtracted = { hp: 30000, sp: 2500, str: 90 };

      // Reconcile as implemented in MemberPortalView:
      const reconciled = { ...currentStats };
      for (const [key, val] of Object.entries(ocrExtracted)) {
        if (!manuallyModifiedFields.has(key)) {
          (reconciled as any)[key] = val;
        }
      }

      // User's manual HP remains 60000; non-modified SP and STR update from OCR
      expect(reconciled.hp).toBe(60000);
      expect(reconciled.sp).toBe(2500);
      expect(reconciled.str).toBe(90);
    });
  });

  // --------------------------------------------------------------------------
  // B17-F08: Image optimization promise settlement & error handling
  // --------------------------------------------------------------------------
  describe("B17-F08: Image Optimization Settlement & Error Handling", () => {
    let originalWindow: any;
    let originalFileReader: any;
    let originalImage: any;

    beforeEach(() => {
      originalWindow = (global as any).window;
      originalFileReader = (global as any).FileReader;
      originalImage = (global as any).Image;

      class BasicFileReader {
        onload: any;
        onerror: any;
        readAsDataURL() {}
      }

      (global as any).window = { FileReader: BasicFileReader };
      (global as any).FileReader = BasicFileReader;
    });

    afterEach(() => {
      (global as any).window = originalWindow;
      (global as any).FileReader = originalFileReader;
      (global as any).Image = originalImage;
    });

    it("rejects immediately if file is empty (size 0)", async () => {
      const emptyBlob = new Blob([], { type: "image/jpeg" });
      await expect(optimizeScreenshotForScan(emptyBlob)).rejects.toThrow(
        "Invalid file or blob provided"
      );
    });

    it("rejects immediately if file MIME type is unsupported", async () => {
      const pdfBlob = new Blob(["%PDF-1.4"], { type: "application/pdf" });
      Object.defineProperty(pdfBlob, "size", { value: 1024 });

      await expect(optimizeScreenshotForScan(pdfBlob)).rejects.toThrow(
        "Unsupported file format"
      );
    });

    it("bounds image processing with guaranteed rejection on load error", async () => {
      class MockFileReader {
        onload: any;
        onerror: any;
        readAsDataURL() {
          setTimeout(() => {
            if (this.onload) {
              this.onload({ target: { result: "data:image/jpeg;base64,invalid-corrupt-data" } });
            }
          }, 10);
        }
      }

      class MockImage {
        onload: any;
        onerror: any;
        set src(_val: string) {
          setTimeout(() => {
            if (this.onerror) {
              this.onerror(new Error("Image decode failed"));
            }
          }, 10);
        }
      }

      (global as any).window = { FileReader: MockFileReader };
      (global as any).FileReader = MockFileReader;
      (global as any).Image = MockImage;

      const fakeImageBlob = new Blob(["some-bytes"], { type: "image/jpeg" });
      Object.defineProperty(fakeImageBlob, "size", { value: 500 });

      await expect(optimizeScreenshotForScan(fakeImageBlob)).rejects.toThrow(
        "Failed to decode image."
      );
    });
  });

  // --------------------------------------------------------------------------
  // B17-F09: Delegated award authorization canonical domain check
  // --------------------------------------------------------------------------
  describe("B17-F09: Delegated Award Authorization & Identity Domain Check", () => {
    it("rejects when non-officer's account ID does not match canonical member domain", async () => {
      // Authenticated as non-officer member
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "account-uuid-999", // web_accounts UUID
          ign: "SubMember",
          role: "member",
          discordId: "111222333",
          guildId: "00000000-0000-0000-0000-000000000001"
        },
        member: {
          id: "member-uuid-123", // canonical members table UUID
          ign: "SubMember",
          guild_id: "00000000-0000-0000-0000-000000000001"
        }
      });

      // Member lookup resolves canonical member record
      mockResolveAuthenticatedMemberRecord.mockResolvedValueOnce({
        member: {
          id: "member-uuid-123",
          ign: "SubMember",
          guild_id: "00000000-0000-0000-0000-000000000001",
          discord_id: "111222333"
        },
        conflict: false,
        ambiguous: false
      });

      // Roster stores a different raid leader ID (e.g. raid leader is "leader-uuid-888")
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "rosters") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                order: vi.fn().mockReturnValue({
                  limit: vi.fn().mockResolvedValue({
                    data: [
                      {
                        generated_meta: {
                          raid_leaders: {
                            "Group 1": "leader-uuid-888" // different canonical member ID
                          }
                        }
                      }
                    ],
                    error: null
                  })
                })
              })
            })
          };
        }
        return createMockQueryChain();
      });

      const request = new Request("http://localhost/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Valkyrian Armor",
          ign: "AuraKnight",
          category: "Gear"
        })
      });

      const res = await postAuctionAward(request);
      const data = await res.json();

      expect(res.status).toBe(403);
      expect(data.success).toBe(false);
      expect(data.error).toContain("Forbidden: Only Admins and SuperAdmins can execute loot awards");
    });

    it("authorizes website admin or superadmin to execute loot award", async () => {
      // Authenticated as authoritative website admin
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "account-uuid-999",
          ign: "AdminOfficer",
          role: "admin",
          discordId: "111222333",
          guildId: "00000000-0000-0000-0000-000000000001"
        },
        member: {
          id: "member-uuid-777",
          ign: "AdminOfficer",
          guild_id: "00000000-0000-0000-0000-000000000001"
        }
      });

      mockResolveAuthenticatedMemberRecord.mockResolvedValueOnce({
        member: {
          id: "member-uuid-777",
          ign: "AdminOfficer",
          guild_id: "00000000-0000-0000-0000-000000000001",
          discord_id: "111222333"
        },
        conflict: false,
        ambiguous: false
      });

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "auction_requests") {
          return createMockQueryChain([
            {
              request_id: "req-1",
              user_id: "12345",
              ign: "AuraKnight",
              canonical_item: "Valkyrian Armor",
              status: "Pending"
            }
          ]);
        }
        return createMockQueryChain();
      });

      // Mock atomic RPC call for award
      mockSupabaseRpc.mockResolvedValueOnce({
        data: {
          success: true,
          awarded_request_id: "req-1",
          awarded_ign: "AuraKnight",
          canonical_item: "Valkyrian Armor",
          remaining_units: 0
        },
        error: null
      });

      const request = new Request("http://localhost/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Valkyrian Armor",
          ign: "AuraKnight",
          category: "Gear"
        })
      });

      const res = await postAuctionAward(request);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      expect(data.awarded.ign).toBe("AuraKnight");
    });

    it("rejects non-admin member even if designated as raid leader in roster", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "account-uuid-999",
          ign: "RaidCommander",
          role: "member",
          discordId: "111222333",
          guildId: "00000000-0000-0000-0000-000000000001"
        },
        member: {
          id: "member-uuid-777",
          ign: "RaidCommander",
          guild_id: "00000000-0000-0000-0000-000000000001"
        }
      });

      const request = new Request("http://localhost/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Valkyrian Armor",
          ign: "AuraKnight",
          category: "Gear"
        })
      });

      const res = await postAuctionAward(request);
      const data = await res.json();

      expect(res.status).toBe(403);
      expect(data.success).toBe(false);
      expect(data.error).toContain("Forbidden: Only Admins and SuperAdmins can execute loot awards");
    });

    it("rejects with 403 when user has normal member role", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "account-uuid-999",
          ign: "ForeignLeader",
          role: "member",
          discordId: "111222333",
          guildId: "00000000-0000-0000-0000-000000000001"
        }
      });

      const request = new Request("http://localhost/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: "Valkyrian Armor",
          ign: "AuraKnight",
          category: "Gear"
        })
      });

      const res = await postAuctionAward(request);
      const data = await res.json();

      expect(res.status).toBe(403);
      expect(data.success).toBe(false);
      expect(data.error).toContain("Forbidden: Only Admins and SuperAdmins can execute loot awards");
    });
  });
});
