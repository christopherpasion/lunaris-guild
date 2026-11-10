import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { POST as postCreateMember } from "@/app/api/admin/member/create/route";
import { POST as postUpdateMember } from "@/app/api/admin/member/update/route";
import { GET as getJobChanges } from "@/app/api/admin/job-change/route";
import { MemberDetailModal } from "@/src/features/shared/MemberDetailModal";
import { AddMemberModal, JobChangeQueueModal } from "@/src/features/members/MembersView";
import type { Member, ClassBenchmark, RosterRaid } from "@/src/types";

// ============================================================================
// MOCKS & FIXTURES
// ============================================================================

vi.mock("next/headers", () => ({
  cookies: vi.fn().mockResolvedValue({
    get: vi.fn().mockReturnValue({ value: "mock-session-token" })
  })
}));

const mockSupabaseFrom = vi.fn();
const mockSupabaseRpc = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: any[]) => mockSupabaseFrom(...args),
    rpc: (...args: any[]) => mockSupabaseRpc(...args)
  }
}));

const mockValidateServerSession = vi.fn();
const mockBuildSessionFailureResponse = vi.fn();

vi.mock("@/src/lib/auth", () => ({
  SESSION_COOKIE_NAME: "lunaris_session",
  validateServerSession: (...args: any[]) => mockValidateServerSession(...args),
  buildSessionFailureResponse: (...args: any[]) => mockBuildSessionFailureResponse(...args)
}));

const mockLogAuditEvent = vi.fn().mockResolvedValue({ success: true });
vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: (...args: any[]) => mockLogAuditEvent(...args),
  extractClientIp: vi.fn().mockReturnValue("127.0.0.1")
}));

const GUILD_UUID = "11111111-1111-4111-8111-111111111111";

function createMockQueryChain(resolvedData: any = null, error: any = null, count: number | null = null) {
  const chain: any = {
    select: vi.fn().mockReturnThis(),
    insert: vi.fn().mockReturnThis(),
    update: vi.fn().mockReturnThis(),
    delete: vi.fn().mockReturnThis(),
    eq: vi.fn().mockReturnThis(),
    neq: vi.fn().mockReturnThis(),
    ilike: vi.fn().mockReturnThis(),
    order: vi.fn().mockReturnThis(),
    limit: vi.fn().mockReturnThis(),
    range: vi.fn().mockReturnThis(),
    maybeSingle: vi.fn().mockResolvedValue({ data: resolvedData, error, count }),
    single: vi.fn().mockResolvedValue({ data: resolvedData, error, count }),
    then: (resolve: any) => Promise.resolve({ data: resolvedData, error, count }).then(resolve)
  };
  return chain;
}

const sampleMember: Member = {
  id: "mem-uuid-101",
  ign: "ValkyriePrime",
  discord: "valk",
  discordId: "123456789012345678",
  mainClass: "Paladin",
  secondaryClass: undefined,
  buildType: "Grand Cross",
  joinDate: "2025-01-01",
  rank: "Member",
  status: "Active",
  mainTeamAssignment: "Elite",
  notes: "Tactical anchor",
  role: "Support",
  stats: { hp: 50000, def: 85 },
  attendanceScore: 95,
  allocationScore: 90,
  performanceScore: 92,
  previousIgns: ["OldValk"]
};

// ============================================================================
// TESTS
// ============================================================================

describe("TASK-P2-01 Step 2.01D: MembersView & MemberDetailModal Mutation Integrity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockValidateServerSession.mockResolvedValue({
      ok: true,
      user: { id: "officer-uuid-1", ign: "OfficerLead", role: "officer", guildId: GUILD_UUID },
      member: { guild_id: GUILD_UUID }
    });
    mockSupabaseFrom.mockImplementation(() => createMockQueryChain());
  });

  // --------------------------------------------------------------------------
  // B18-F01: Canonical Member Creation & Guild Capacity Guard
  // --------------------------------------------------------------------------
  describe("B18-F01: Member Creation (POST /api/admin/member/create)", () => {
    it("rejects unauthorized caller or session lacking verified guild scope", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: false,
        user: null,
        error: "Unauthorized"
      });
      mockBuildSessionFailureResponse.mockReturnValueOnce(
        new Response(JSON.stringify({ success: false, error: "Unauthorized" }), { status: 401 })
      );

      const req = new Request("http://localhost:3000/api/admin/member/create", {
        method: "POST",
        body: JSON.stringify({ ign: "NewRecruit", mainClass: "Sniper" })
      });
      const res = await postCreateMember(req);
      expect(res.status).toBe(401);
    });

    it("enforces strict 150-member capacity limit (returns 409 when guild is full)", async () => {
      mockSupabaseRpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "CAPACITY_REACHED",
          error: "Guild member capacity reached (150 active members limit)."
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/create", {
        method: "POST",
        body: JSON.stringify({ ign: "OverLimitRecruit", mainClass: "High Priest" })
      });
      const res = await postCreateMember(req);
      expect(res.status).toBe(409);
      const data = await res.json();
      expect(data.error).toMatch(/capacity reached.*150/i);
      expect(mockSupabaseRpc).toHaveBeenCalledWith(
        "create_member_atomic",
        expect.objectContaining({
          p_guild_id: GUILD_UUID,
          p_ign: "OverLimitRecruit",
          p_main_class: "High Priest"
        })
      );
    });

    it("rejects duplicate IGN in the same guild (returns 409)", async () => {
      mockSupabaseRpc.mockResolvedValueOnce({
        data: {
          success: false,
          code: "DUPLICATE_IGN",
          error: "A member with IGN 'valkyrieprime' already exists in this guild."
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/create", {
        method: "POST",
        body: JSON.stringify({ ign: "valkyrieprime", mainClass: "Paladin" })
      });
      const res = await postCreateMember(req);
      expect(res.status).toBe(409);
      const data = await res.json();
      expect(data.error).toMatch(/already exists in this guild/i);
    });

    it("creates member authoritatively with canonical UUID inside atomic transaction", async () => {
      const canonicalCreatedRow = {
        id: "mem-canonical-uuid-999",
        guild_id: GUILD_UUID,
        ign: "EliteSniper",
        main_class: "Sniper",
        build_type: "Falconer",
        role: "DPS",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Bench",
        discord_name: "sniper_pro",
        discord_id: "987654321098765432",
        notes: "Sharp marksman",
        join_date: "2026-10-31",
        attendance_score: 100,
        auction_allocation_score: 0,
        performance_score: 0,
        previous_igns: []
      };

      mockSupabaseRpc.mockResolvedValueOnce({
        data: {
          success: true,
          member: canonicalCreatedRow
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/create", {
        method: "POST",
        body: JSON.stringify({
          ign: "EliteSniper",
          mainClass: "Sniper",
          discord: "sniper_pro",
          discordId: "987654321098765432",
          notes: "Sharp marksman"
        })
      });
      const res = await postCreateMember(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.success).toBe(true);
      expect(data.member.id).toBe("mem-canonical-uuid-999");
      expect(data.member.ign).toBe("EliteSniper");
      expect(mockSupabaseRpc).toHaveBeenCalledWith(
        "create_member_atomic",
        expect.objectContaining({
          p_guild_id: GUILD_UUID,
          p_ign: "EliteSniper",
          p_main_class: "Sniper",
          p_discord_name: "sniper_pro",
          p_discord_id: "987654321098765432"
        })
      );
    });

    it("fails closed with 503 if Migration 14 create_member_atomic RPC is missing", async () => {
      mockSupabaseRpc.mockResolvedValueOnce({
        data: null,
        error: { code: "PGRST202", message: "function create_member_atomic does not exist" }
      });

      const req = new Request("http://localhost:3000/api/admin/member/create", {
        method: "POST",
        body: JSON.stringify({
          ign: "SafeFailRecruit",
          mainClass: "High Priest"
        })
      });
      const res = await postCreateMember(req);
      expect(res.status).toBe(503);
      const data = await res.json();
      expect(data.error).toMatch(/atomic member creation unavailable.*migration 14/i);
    });
  });

  // --------------------------------------------------------------------------
  // B18-F02: Persistent Field Mapping (POST /api/admin/member/update)
  // --------------------------------------------------------------------------
  describe("B18-F02: Field Persistence (POST /api/admin/member/update)", () => {
    it("persists discordId, discord, and writes raw stats atomically via update_member_atomic", async () => {
      const existingMemberRow = {
        id: "mem-uuid-101",
        guild_id: GUILD_UUID,
        ign: "ValkyriePrime",
        main_class: "Paladin",
        build_type: "Grand Cross",
        role: "Support",
        status: "Active",
        rank: "Member",
        discord_id: null,
        discord_name: null,
        previous_igns: []
      };

      const updatedRow = {
        ...existingMemberRow,
        discord_id: "888888888888888888",
        discord_name: "valk_prime"
      };

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          const chain = createMockQueryChain();
          chain.maybeSingle = vi.fn().mockResolvedValue({ data: existingMemberRow, error: null });
          return chain;
        }
        return createMockQueryChain();
      });

      mockSupabaseRpc.mockResolvedValueOnce({
        data: {
          success: true,
          member: updatedRow
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        body: JSON.stringify({
          memberId: "mem-uuid-101",
          ign: "ValkyriePrime",
          discord: "valk_prime",
          discordId: "888888888888888888",
          stats: { hp: 55000, def: 90, mdef: 60, has_ultimate: true, has_hydra: true, has_skel_worker: false }
        })
      });

      const res = await postUpdateMember(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.success).toBe(true);
      expect(data.member.discordId).toBe("888888888888888888");
      expect(data.member.discord).toBe("valk_prime");
      expect(data.member.stats.hp).toBe(55000);
      expect(data.member.stats.has_ultimate).toBe(true);
      expect(data.member.stats.has_hydra).toBe(true);
      expect(data.member.stats.has_skel_worker).toBe(false);

      // Verify update_member_atomic RPC was called with sanitized stats including booleans
      expect(mockSupabaseRpc).toHaveBeenCalledWith(
        "update_member_atomic",
        expect.objectContaining({
          p_member_id: "mem-uuid-101",
          p_guild_id: GUILD_UUID,
          p_discord_id: "888888888888888888",
          p_discord_name: "valk_prime",
          p_stats: { hp: 55000, def: 90, mdef: 60, has_ultimate: true, has_hydra: true, has_skel_worker: false }
        })
      );
    });

    it("fails closed with 503 if stats persistence requested but update_member_atomic is missing", async () => {
      const validMemberUuid = "33333333-3333-4333-8333-333333333333";
      const existingMemberRow = {
        id: validMemberUuid,
        guild_id: GUILD_UUID,
        ign: "ValkyriePrime",
        status: "Active"
      };

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          const chain = createMockQueryChain();
          chain.maybeSingle = vi.fn().mockResolvedValue({ data: existingMemberRow, error: null });
          return chain;
        }
        return createMockQueryChain();
      });

      mockSupabaseRpc.mockResolvedValueOnce({
        data: null,
        error: { code: "PGRST202", message: "function update_member_atomic does not exist" }
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        body: JSON.stringify({
          memberId: validMemberUuid,
          stats: { hp: 55000 }
        })
      });

      const res = await postUpdateMember(req);
      expect(res.status).toBe(503);
      const data = await res.json();
      expect(data.error).toMatch(/atomic.*update unavailable.*migration 14/i);
    });

    it("fails closed with 503 for profile-only update if update_member_atomic is missing (no non-atomic fallback)", async () => {
      const validMemberUuid = "44444444-4444-4444-8444-444444444444";
      const existingMemberRow = {
        id: validMemberUuid,
        guild_id: GUILD_UUID,
        ign: "OldProfile",
        status: "Active",
        main_class: "Knight"
      };

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          const chain = createMockQueryChain();
          chain.maybeSingle = vi.fn().mockResolvedValue({ data: existingMemberRow, error: null });
          return chain;
        }
        return createMockQueryChain();
      });

      mockSupabaseRpc.mockResolvedValueOnce({
        data: null,
        error: { code: "PGRST202", message: "function update_member_atomic does not exist" }
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        body: JSON.stringify({
          memberId: validMemberUuid,
          mainClass: "Lord Knight"
        })
      });

      const res = await postUpdateMember(req);
      expect(res.status).toBe(503);
      const data = await res.json();
      expect(data.error).toMatch(/atomic.*update unavailable.*migration 14/i);
    });

    it("records former IGN in previous_igns array via update_member_atomic RPC when renaming a member", async () => {
      const validMemberUuid = "22222222-2222-4222-8222-222222222222";
      const existingMemberRow = {
        id: validMemberUuid,
        guild_id: GUILD_UUID,
        ign: "OldValkyrie",
        main_class: "Paladin",
        build_type: "Grand Cross",
        role: "Support",
        status: "Active",
        rank: "Member",
        previous_igns: ["ValkV1"]
      };

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          const chain = createMockQueryChain();
          chain.maybeSingle = vi.fn().mockImplementation(() => {
            return Promise.resolve({ data: existingMemberRow, error: null });
          });
          return chain;
        }
        return createMockQueryChain();
      });

      mockSupabaseRpc.mockResolvedValueOnce({
        data: {
          success: true,
          member: {
            ...existingMemberRow,
            ign: "NewValkyrie",
            previous_igns: ["ValkV1", "OldValkyrie"]
          }
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        body: JSON.stringify({
          memberId: validMemberUuid,
          ign: "NewValkyrie"
        })
      });

      const res = await postUpdateMember(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.success).toBe(true);
      expect(data.member.previous_igns).toEqual(["ValkV1", "OldValkyrie"]);
      expect(mockSupabaseRpc).toHaveBeenCalledWith(
        "update_member_atomic",
        expect.objectContaining({
          p_member_id: validMemberUuid,
          p_ign: "NewValkyrie"
        })
      );
    });
  });

  // --------------------------------------------------------------------------
  // B18-F05: Job Change Discovery Partitioning (GET /api/admin/job-change)
  // --------------------------------------------------------------------------
  describe("B18-F05: Class Change Request Visibility (GET /api/admin/job-change)", () => {
    it("partitions pending requests from resolved history so pending requests are never truncated", async () => {
      // 3 pending requests, plus 50 resolved requests
      const pendingRows = [
        { id: "req-1", ign: "OldAura", current_class: "Knight", requested_class: "Lord Knight", status: "pending", created_at: "2026-10-01" },
        { id: "req-2", ign: "SniperBoi", current_class: "Hunter", requested_class: "Sniper", status: "pending", created_at: "2026-10-02" },
        { id: "req-3", ign: "HealBot", current_class: "Priest", requested_class: "High Priest", status: "pending", created_at: "2026-10-03" }
      ];
      const resolvedRows = Array.from({ length: 50 }, (_, i) => ({
        id: `resolved-${i}`,
        ign: `Member${i}`,
        status: "approved",
        created_at: "2026-10-20"
      }));

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "job_change_requests") {
          const chain = createMockQueryChain();
          chain.order = vi.fn().mockReturnThis();
          chain.limit = vi.fn().mockReturnThis();
          // We intercept based on whether eq("status", "pending") was called
          chain.eq = vi.fn().mockImplementation((col: string, val: any) => {
            if (col === "status" && val === "pending") {
              chain.then = (resolve: any) => Promise.resolve({ data: pendingRows, error: null }).then(resolve);
            }
            return chain;
          });
          chain.neq = vi.fn().mockImplementation((col: string, val: any) => {
            if (col === "status" && val === "pending") {
              chain.then = (resolve: any) => Promise.resolve({ data: resolvedRows, error: null }).then(resolve);
            }
            return chain;
          });
          return chain;
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/admin/job-change", { method: "GET" });
      const res = await getJobChanges(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.success).toBe(true);
      expect(data.totalPending).toBe(3);
      // All 3 pending requests MUST be present
      const returnedPending = data.requests.filter((r: any) => r.status === "pending");
      expect(returnedPending).toHaveLength(3);
    });

    it("handles pagination for >50 pending requests, returning exact totalPending and hasMorePending flag", async () => {
      const page1PendingRows = Array.from({ length: 50 }, (_, i) => ({
        id: `pending-${i}`,
        ign: `Applicant${i}`,
        current_class: "Knight",
        requested_class: "Lord Knight",
        status: "pending",
        created_at: `2026-10-${String((i % 28) + 1).padStart(2, "0")}`
      }));

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "job_change_requests") {
          const chain = createMockQueryChain();
          chain.order = vi.fn().mockReturnThis();
          chain.range = vi.fn().mockReturnThis();
          chain.limit = vi.fn().mockReturnThis();
          chain.eq = vi.fn().mockImplementation((col: string, val: any) => {
            if (col === "status" && val === "pending") {
              chain.then = (resolve: any) =>
                Promise.resolve({ data: page1PendingRows, error: null, count: 75 }).then(resolve);
            }
            return chain;
          });
          chain.neq = vi.fn().mockImplementation(() => {
            chain.then = (resolve: any) => Promise.resolve({ data: [], error: null, count: 0 }).then(resolve);
            return chain;
          });
          return chain;
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/admin/job-change?page=1&pageSize=50", { method: "GET" });
      const res = await getJobChanges(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.success).toBe(true);
      expect(data.totalPending).toBe(75);
      expect(data.hasMorePending).toBe(true);
      expect(data.page).toBe(1);
      expect(data.pageSize).toBe(50);
    });
  });

  // --------------------------------------------------------------------------
  // B18-F06: Attendance Precedence (MemberDetailModal)
  // --------------------------------------------------------------------------
  describe("B18-F06: Attendance Status Precedence (MemberDetailModal)", () => {
    const mockBenchmarks: ClassBenchmark[] = [
      {
        id: "bm-paladin",
        className: "Paladin",
        buildType: "Grand Cross",
        role: "Support",
        requirements: [{ key: "hp", label: "Max HP", min: 40000, recommended: 50000, weight: 100, priority: "Critical" }]
      }
    ];

    it("prefers duringStatus='Confirmed' over advance beforeStatus='Excused' and renders Confirmed", () => {
      const mockEvent: any = {
        id: "event-raid-1",
        name: "Saturday WoE GvG",
        type: "WoE",
        startsAt: "2026-10-31T20:00:00Z",
        teamSize: 30,
        partyCount: 5,
        attendanceRequirement: 1
      };

      const mockRecord: any = {
        eventId: "event-raid-1",
        memberId: sampleMember.id,
        beforeStatus: "Excused" as const, // Prior advance LOA
        duringStatus: "Confirmed" as const // Overridden live by officer/raid check
      };

      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMember}
          onClose={() => {}}
          classBenchmarks={mockBenchmarks}
          selectedEvent={mockEvent}
          attendanceRecord={mockRecord}
        />
      );

      // Must display Confirmed badge, NOT Absent
      expect(html).toContain("Confirmed");
      expect(html).not.toContain("bg-rose-500/20 text-rose-300");
      // Advance LOA is displayed as an advance annotation
      expect(html).toContain("Advance: Excused");
    });

    it("prefers duringStatus='Late' over beforeStatus='Excused' and renders Late", () => {
      const mockEvent: any = {
        id: "event-raid-2",
        name: "Sunday WoE GvG",
        type: "WoE",
        startsAt: "2026-11-01T20:00:00Z",
        teamSize: 30,
        partyCount: 5,
        attendanceRequirement: 1
      };

      const mockRecord: any = {
        eventId: "event-raid-2",
        memberId: sampleMember.id,
        beforeStatus: "Excused" as const,
        duringStatus: "Late" as const
      };

      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMember}
          onClose={() => {}}
          classBenchmarks={mockBenchmarks}
          selectedEvent={mockEvent}
          attendanceRecord={mockRecord}
        />
      );

      expect(html).toContain("Late");
      expect(html).toContain("Advance: Excused");
    });

    it("evaluates all 11 attendance statuses with duringStatus ?? status ?? beforeStatus precedence", () => {
      const mockEvent: any = {
        id: "event-raid-3",
        name: "Trial Raid",
        type: "WoE",
        startsAt: "2026-11-02T20:00:00Z",
        teamSize: 30,
        partyCount: 5,
        attendanceRequirement: 1
      };

      const allStatuses = [
        "Present",
        "Late",
        "Excused",
        "Absent",
        "Pending",
        "Confirmed",
        "Tentative",
        "Signed_Up",
        "Sub_Needed",
        "Bench",
        "Replacement"
      ] as const;

      for (const st of allStatuses) {
        const record: any = {
          eventId: "event-raid-3",
          memberId: sampleMember.id,
          status: st
        };

        const html = renderToStaticMarkup(
          <MemberDetailModal
            member={sampleMember}
            onClose={() => {}}
            classBenchmarks={mockBenchmarks}
            selectedEvent={mockEvent}
            attendanceRecord={record}
          />
        );
        expect(html.includes(st) || html.includes(st.replace(/_/g, " "))).toBe(true);
      }
    });
  });

  // --------------------------------------------------------------------------
  // B18-F01 & B18-F03: UI Modal Semantics & Draft Protection
  // --------------------------------------------------------------------------
  describe("B18-F01 & B18-F03: Modal Component Semantics", () => {
    it("AddMemberModal renders nothing when isOpen is false", () => {
      const html = renderToStaticMarkup(
        <AddMemberModal isOpen={false} onClose={() => {}} onAddMember={async () => {}} />
      );
      expect(html).toBe("");
    });

    it("AddMemberModal renders official inputs and does not contain fake mem-custom ID hints", () => {
      const html = renderToStaticMarkup(
        <AddMemberModal isOpen={true} onClose={() => {}} onAddMember={async () => {}} />
      );
      expect(html).toContain("Add Guild Member");
      expect(html).toContain("Official In-Game Name (IGN) *");
      expect(html).toContain("Discord User ID (Optional)");
      expect(html).toContain("18-digit numeric ID");
      expect(html).not.toContain("mem-custom-");
    });

    it("JobChangeQueueModal renders 'Load More Pending Requests' button and remaining count when hasMorePending is true (B18-F05)", () => {
      const pendingRequests = Array.from({ length: 50 }, (_, i) => ({
        id: `req-${i}`,
        ign: `Applicant${i}`,
        current_class: "Knight",
        requested_class: "Lord Knight",
        status: "pending",
        reason: "WoE build",
        created_at: "2026-10-31T00:00:00Z"
      }));

      const html = renderToStaticMarkup(
        <JobChangeQueueModal
          isOpen={true}
          onClose={() => {}}
          requests={pendingRequests}
          onApprove={async () => ({ success: true })}
          onDecline={async () => ({ success: true })}
          isLoading={false}
          totalPending={75}
          hasMorePending={true}
          onLoadMore={async () => {}}
        />
      );

      expect(html).toContain("Load More Pending Requests");
      expect(html).toContain("25 remaining");
    });

    it("JobChangeQueueModal renders nothing when isOpen is false", () => {
      const html = renderToStaticMarkup(
        <JobChangeQueueModal
          isOpen={false}
          onClose={() => {}}
          requests={[]}
          onApprove={async () => ({ success: true })}
          onDecline={async () => ({ success: true })}
          isLoading={false}
        />
      );
      expect(html).toBe("");
    });
  });
});
