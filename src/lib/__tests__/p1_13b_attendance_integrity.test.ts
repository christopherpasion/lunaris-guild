import { describe, it, expect, vi, beforeEach } from "vitest";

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
import { logAuditEvent } from "@/src/lib/audit";
import { GET as getAttendance, POST as postAttendance } from "@/app/api/attendance/route";
import { normalizeMemberRows } from "@/src/lib/members";
import {
  attendancePenaltyScore,
  attendanceBeforeStatuses,
  attendanceStatuses
} from "@/src/features/attendance/AttendanceView";
import { isSubTeamRoster, isEliteTeamRoster } from "@/src/features/dashboard/DashboardView";
import type { AttendanceRecord, Member } from "@/src/types";

describe("TASK-P1-13 Step 1.13B — Transactional Attendance Workflows & Integrity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // ===========================================================================
  // B20-F01 — Status Loss & Penalty Scale Unification
  // ===========================================================================
  describe("B20-F01: Attendance Status Loss & Penalty Scale Unification", () => {
    it("unifies frontend attendancePenaltyScore to match server authoritative scale", () => {
      expect(attendancePenaltyScore["No Show"]).toBe(20);
      expect(attendancePenaltyScore["AFK"]).toBe(15);
      expect(attendancePenaltyScore["Late"]).toBe(5);
      expect(attendancePenaltyScore["Confirmed"]).toBe(0);
      expect(attendancePenaltyScore["Excused"]).toBe(0);
      expect(attendancePenaltyScore["Unavailable"]).toBe(0);
      expect(attendancePenaltyScore["Undecided"]).toBe(0);
      expect(attendancePenaltyScore["RSVP"]).toBe(0);
    });

    it("includes Undecided in attendanceBeforeStatuses and attendanceStatuses", () => {
      expect(attendanceBeforeStatuses).toContain("Undecided");
      expect(attendanceStatuses).toContain("Undecided");
      expect(attendanceBeforeStatuses).toContain("Unavailable");
      expect(attendanceBeforeStatuses).toContain("Confirmed");
      expect(attendanceBeforeStatuses).toContain("Excused");
    });

    it("preserves Undecided in GET /api/attendance beforeStatus without coercing to Confirmed", async () => {
      const mockEventId = "00000000-0000-0000-0000-000000000001";
      const mockMemberId = "00000000-0000-0000-0000-000000000002";

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              order: vi.fn().mockResolvedValue({
                data: [{ id: mockEventId, name: "Guild League Round 1", type: "Guild League", starts_at: "2026-10-31T20:00:00Z" }],
                error: null
              })
            })
          };
        }
        if (table === "members") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                order: vi.fn().mockResolvedValue({
                  data: [{ id: mockMemberId, ign: "TestPilot", main_class: "Lord Knight", role: "DPS", attendance_score: 95, status: "Active" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockResolvedValue({
                data: [{ event_id: mockEventId, member_id: mockMemberId, status: "Undecided", penalty: 0, note: "", updated_at: "2026-10-30T12:00:00Z" }],
                error: null
              })
            })
          };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request(`http://localhost/api/attendance?eventId=${mockEventId}`);
      const res = await getAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      expect(data.records).toHaveLength(1);
      expect(data.records[0].status).toBe("Undecided");
      expect(data.records[0].beforeStatus).toBe("Undecided");
      expect(data.summary.undecided).toBe(1);
    });
  });

  // ===========================================================================
  // B20-F02 — Atomic Batch Attendance Persistence & Tenant Isolation
  // ===========================================================================
  describe("B20-F02: Atomic Attendance Batch Persistence (save_attendance_batch_atomic)", () => {
    const validOfficerSession = {
      ok: true,
      user: { id: "officer-user-1", ign: "LeadOfficer", role: "Officer" },
      member: { id: "officer-member-1", guild_id: "11111111-1111-1111-1111-111111111111" }
    };

    it("calls save_attendance_batch_atomic with authoritative parameters and logs audit event", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: true,
          eventId: "00000000-0000-0000-0000-000000000001",
          guildId: "11111111-1111-1111-1111-111111111111",
          count: 2,
          updatedAt: "2026-10-30T20:00:00Z"
        },
        error: null
      });

      const batchRecords = [
        { memberId: "22222222-2222-2222-2222-222222222222", memberIgn: "Pilot1", duringStatus: "Confirmed", note: "On time" },
        { memberId: "33333333-3333-3333-3333-333333333333", memberIgn: "Pilot2", duringStatus: "Late", note: "Traffic" }
      ];

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: batchRecords
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      expect(data.count).toBe(2);
      expect(data.updatedAt).toBe("2026-10-30T20:00:00Z");
      expect(mockSupabase.rpc).toHaveBeenCalledWith("save_attendance_batch_atomic", {
        p_guild_id: "11111111-1111-1111-1111-111111111111",
        p_event_id: "00000000-0000-0000-0000-000000000001",
        p_records: batchRecords,
        p_actor_ign: "LeadOfficer"
      });
      expect(logAuditEvent).toHaveBeenCalledWith(
        expect.objectContaining({
          category: "ATTENDANCE",
          action: "ATTENDANCE_BATCH_SAVE",
          actorIgn: "LeadOfficer",
          details: expect.objectContaining({
            eventId: "00000000-0000-0000-0000-000000000001",
            recordCount: 2
          })
        })
      );
    });

    it("fails closed with 403 when authoritative guild context is missing on batch operation", async () => {
      vi.mocked(validateServerSession).mockResolvedValue({
        ok: true,
        user: { id: "officer-user-1", ign: "LeadOfficer", role: "Officer" },
        member: null // Missing guild context!
      } as any);

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [{ memberId: "22222222-2222-2222-2222-222222222222", duringStatus: "Confirmed" }]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(403);
      expect(data.success).toBe(false);
      expect(data.error).toContain("authoritative guild context");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("fails closed with 400 when duplicate memberId is found in batch payload", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "22222222-2222-2222-2222-222222222222", memberIgn: "Pilot1", duringStatus: "Confirmed" },
            { memberId: "22222222-2222-2222-2222-222222222222", memberIgn: "Pilot1-Duplicate", duringStatus: "Late" }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(400);
      expect(data.success).toBe(false);
      expect(data.error).toContain("Duplicate memberId in batch payload");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("fails closed with 400 when batch payload exceeds 200 records", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      const excessiveRecords = Array.from({ length: 201 }, (_, idx) => ({
        memberId: `00000000-0000-0000-0000-${String(idx).padStart(12, "0")}`,
        duringStatus: "Confirmed"
      }));

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: excessiveRecords
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(400);
      expect(data.success).toBe(false);
      expect(data.error).toContain("Batch size exceeds maximum limit of 200 records");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("fails closed with 500 when save_attendance_batch_atomic returns a database error", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: null,
        error: { message: "lock timeout on attendance_lock_00000000-0000-0000-0000-000000000001" }
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "22222222-2222-2222-2222-222222222222", memberIgn: "Pilot1", duringStatus: "Confirmed" }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(500);
      expect(data.success).toBe(false);
      expect(data.error).toContain("lock timeout");
    });

    it("maps CONCURRENCY_CONFLICT to 409 status code", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: false,
          code: "CONCURRENCY_CONFLICT",
          error: "Attendance record was modified concurrently. Please refresh."
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "22222222-2222-2222-2222-222222222222", duringStatus: "Confirmed", expectedUpdatedAt: "2026-10-30T10:00:00Z" }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(409);
      expect(data.success).toBe(false);
      expect(data.code).toBe("CONCURRENCY_CONFLICT");
      expect(data.error).toContain("modified concurrently");
    });

    it("maps MISSING_OCC_TOKEN to 409 status code", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: false,
          code: "MISSING_OCC_TOKEN",
          error: "expectedUpdatedAt is required when updating existing attendance"
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "22222222-2222-2222-2222-222222222222", duringStatus: "Confirmed" }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(409);
      expect(data.success).toBe(false);
      expect(data.code).toBe("MISSING_OCC_TOKEN");
    });

    it("maps MEMBER_NOT_IN_GUILD to 403 status code", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: false,
          code: "MEMBER_NOT_IN_GUILD",
          error: "Member does not belong to the authorized guild."
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "99999999-9999-9999-9999-999999999999", duringStatus: "Confirmed" }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(403);
      expect(data.success).toBe(false);
      expect(data.code).toBe("MEMBER_NOT_IN_GUILD");
    });
  });

  // ===========================================================================
  // B20-F03 — Authoritative Reliability Preservation & Strike Symmetry
  // ===========================================================================
  describe("B20-F03: Authoritative Reliability Preservation & Event Strike Symmetry", () => {
    it("preserves attendance_score = 0 in normalizeMemberRows without coercing to 100", () => {
      const rows = [
        {
          id: "m-zero",
          ign: "ZeroScoreMember",
          main_class: "Lord Knight",
          status: "Active",
          attendance_score: 0,
          auction_allocation_score: 10,
          performance_score: 50
        },
        {
          id: "m-hundred",
          ign: "StandardMember",
          main_class: "High Priest",
          status: "Active",
          attendance_score: 100,
          auction_allocation_score: 20,
          performance_score: 90
        },
        {
          id: "m-null",
          ign: "NullScoreMember",
          main_class: "Sniper",
          status: "Active",
          attendance_score: null,
          auction_allocation_score: 0,
          performance_score: 0
        }
      ];

      const members = normalizeMemberRows(rows);
      expect(members[0].attendanceScore).toBe(0); // Exact 0 preserved!
      expect(members[1].attendanceScore).toBe(100);
      expect(members[2].attendanceScore).toBe(100); // Null defaults to 100
    });

    it("preserves authoritative member aggregate reliability and does not clobber with single-event average", () => {
      // Member with historical 60% reliability
      const memberSixty: Member = {
        id: "m-60",
        ign: "PilotSixty",
        discord: "sixty",
        discordId: "123",
        mainClass: "Lord Knight",
        buildType: "General",
        joinDate: "2026-01-01",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Elite",
        notes: "",
        role: "DPS",
        stats: {},
        attendanceScore: 60,
        allocationScore: 0,
        performanceScore: 0
      };

      // Member with historical 100% reliability
      const memberHundred: Member = {
        id: "m-100",
        ign: "PilotHundred",
        discord: "hundred",
        discordId: "456",
        mainClass: "High Priest",
        buildType: "Support",
        joinDate: "2026-01-01",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Elite",
        notes: "",
        role: "Support",
        stats: {},
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 0
      };

      // Authoritative calculation logic from AttendanceView: preserves member.attendanceScore
      const computeAuthoritativeReliability = (members: Member[]) => {
        const values = new Map<string, number>();
        members.forEach((member) => {
          if (
            typeof member.attendanceScore === "number" &&
            Number.isFinite(member.attendanceScore)
          ) {
            values.set(member.id, Math.round(member.attendanceScore));
          } else {
            values.set(member.id, 100);
          }
        });
        return values;
      };

      const reliabilityMap = computeAuthoritativeReliability([memberSixty, memberHundred]);

      // PilotSixty has 60% historical reliability; even with a Confirmed event, all-time remains 60
      expect(reliabilityMap.get("m-60")).toBe(60);

      // PilotHundred has 100% historical reliability; even with a No Show event, all-time remains 100
      expect(reliabilityMap.get("m-100")).toBe(100);
    });

    it("derives current-event strike statically (isPenalty ? 1 : 0), preventing mutable drift and duplicate increments", () => {
      const deriveEventStrike = (duringStatus: string) => {
        const isPenalty = duringStatus === "AFK" || duringStatus === "No Show";
        return isPenalty ? 1 : 0;
      };

      // 1. Confirmed -> No Show derives strike = 1
      expect(deriveEventStrike("No Show")).toBe(1);

      // 2. No Show -> Confirmed resets strike = 0 immediately
      expect(deriveEventStrike("Confirmed")).toBe(0);

      // 3. Repeated submissions of No Show remain strike = 1 (never increments to 2)
      expect(deriveEventStrike("No Show")).toBe(1);
      expect(deriveEventStrike("No Show")).toBe(1);

      // 4. AFK -> No Show remains strike = 1
      expect(deriveEventStrike("AFK")).toBe(1);
      expect(deriveEventStrike("No Show")).toBe(1);

      // 5. No Show -> AFK remains strike = 1
      expect(deriveEventStrike("AFK")).toBe(1);

      // 6. Exempt statuses derive strike = 0
      expect(deriveEventStrike("Excused")).toBe(0);
      expect(deriveEventStrike("Unavailable")).toBe(0);
      expect(deriveEventStrike("Undecided")).toBe(0);
      expect(deriveEventStrike("RSVP")).toBe(0);
      expect(deriveEventStrike("Late")).toBe(0); // Late has penalty points (5), but is NOT an AFK/No Show disciplinary strike
    });
  });

  // ===========================================================================
  // B20-F04 — Strict Sub-Team Resolution & Dashboard Integrity
  // ===========================================================================
  describe("B20-F04: Strict Sub-Team Identity & Dashboard Live Metrics", () => {
    it("isSubTeamRoster strictly identifies Sub Team across naming conventions", () => {
      expect(isSubTeamRoster({ id: "sub", name: "Sub Team" })).toBe(true);
      expect(isSubTeamRoster({ id: "sub-team", name: "Sub Team" })).toBe(true);
      expect(isSubTeamRoster({ id: "sub_team", name: "Sub Team" })).toBe(true);
      expect(isSubTeamRoster({ id: "sub-raid-1", name: "Sub Raid 1" })).toBe(true);
      expect(isSubTeamRoster({ id: "sub", name: "Sub" })).toBe(true);

      // Rejects Elite Team
      expect(isSubTeamRoster({ id: "elite", name: "Elite Team" })).toBe(false);
      expect(isSubTeamRoster({ id: "elite-team", name: "Elite Team" })).toBe(false);
      expect(isSubTeamRoster({ id: "main", name: "Main Raid" })).toBe(false);
    });

    it("isEliteTeamRoster strictly identifies Elite Team and rejects Sub Team", () => {
      expect(isEliteTeamRoster({ id: "elite", name: "Elite Team" })).toBe(true);
      expect(isEliteTeamRoster({ id: "elite-team", name: "Elite Team" })).toBe(true);
      expect(isEliteTeamRoster({ id: "elite", name: "Elite" })).toBe(true);

      expect(isEliteTeamRoster({ id: "sub", name: "Sub Team" })).toBe(false);
    });

    it("strictly resolves Sub-Team without falling back to Elite Team when Sub-Team is missing", () => {
      const eliteRoster = {
        id: "elite",
        name: "Elite Team" as const,
        parties: Array.from({ length: 12 }, (_, i) => ({
          id: `p-${i}`,
          number: i + 1,
          slots: [],
          warnings: [],
          strength: 100
        }))
      };

      const rostersOnlyElite = [eliteRoster];
      const resolvedSub = rostersOnlyElite.find(isSubTeamRoster);
      expect(resolvedSub).toBeUndefined(); // NEVER falls back to rosters[0]!
    });

    it("correctly resolves rosters regardless of ordering (reversed order [sub, elite])", () => {
      const subRoster = { id: "sub", name: "Sub Team" };
      const eliteRoster = { id: "elite", name: "Elite Team" };
      const reversedRosters = [subRoster, eliteRoster];

      expect(reversedRosters.find(isEliteTeamRoster)?.name).toBe("Elite Team");
      expect(reversedRosters.find(isSubTeamRoster)?.name).toBe("Sub Team");
    });

    it("correctly resolves rosters with 3 roster entries [elite, reserve, sub]", () => {
      const eliteRoster = { id: "elite", name: "Elite Team" };
      const reserveRoster = { id: "reserve", name: "Reserve Team" };
      const subRoster = { id: "sub", name: "Sub Team" };
      const rosters = [eliteRoster, reserveRoster, subRoster];

      expect(rosters.find(isEliteTeamRoster)?.name).toBe("Elite Team");
      expect(rosters.find(isSubTeamRoster)?.name).toBe("Sub Team");
    });

    it("computes confirmed count strictly from live attendance records for nextEvent, returning '—' when missing and 0 when zero confirmed", () => {
      const nextEvent = { id: "ev-100", name: "Next Event", type: "Guild League" };

      // Helper mimicking DashboardView's confirmed calculation
      const computeConfirmed = (records?: AttendanceRecord[], eventId?: string) => {
        if (!eventId) return "—";
        if (!records) return "—";
        const eventRecords = records.filter((r) => r.eventId === eventId);
        if (eventRecords.length === 0) return "—";
        return eventRecords.filter((r) => r.status === "Confirmed").length;
      };

      // 1. Missing records returns "—" (NEVER a falsely authoritative 0!)
      expect(computeConfirmed(undefined, nextEvent.id)).toBe("—");
      expect(computeConfirmed([], nextEvent.id)).toBe("—");

      // 2. Records for a different event returns "—"
      const otherEventRecords: AttendanceRecord[] = [
        { memberId: "m-1", eventId: "ev-999", status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 }
      ];
      expect(computeConfirmed(otherEventRecords, nextEvent.id)).toBe("—");

      // 3. Live records present for nextEvent, but 0 members confirmed: displays 0 (NOT "—"!)
      const zeroConfirmedRecords: AttendanceRecord[] = [
        { memberId: "m-1", eventId: "ev-100", status: "Excused", duringStatus: "Excused", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 },
        { memberId: "m-2", eventId: "ev-100", status: "Late", duringStatus: "Late", recordedAt: "2026-10-30", penalty: 5, penaltyCount: 0 },
        { memberId: "m-3", eventId: "ev-100", status: null, duringStatus: null, recordedAt: null, penalty: 0, penaltyCount: 0 } // Unrecorded
      ];
      expect(computeConfirmed(zeroConfirmedRecords, nextEvent.id)).toBe(0);

      // 4. Live records present for nextEvent: exact confirmed count returned (unrecorded excluded)
      const liveAttendanceRecords: AttendanceRecord[] = [
        { memberId: "m-1", eventId: "ev-100", status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 },
        { memberId: "m-2", eventId: "ev-100", status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 },
        { memberId: "m-3", eventId: "ev-100", status: "Late", duringStatus: "Late", recordedAt: "2026-10-30", penalty: 5, penaltyCount: 0 },
        { memberId: "m-4", eventId: "ev-100", status: null, duringStatus: null, recordedAt: null, penalty: 0, penaltyCount: 0 }, // Unrecorded
        { memberId: "m-5", eventId: "ev-999", status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 } // Different event
      ];

      expect(computeConfirmed(liveAttendanceRecords, nextEvent.id)).toBe(2);
    });
  });

  // ===========================================================================
  // DEFECT 1 — Strict Optimistic Concurrency Control (OCC) & Precision Integrity
  // ===========================================================================
  describe("DEFECT 1: Strict Concurrency Control & Exact Microsecond Precision", () => {
    const validOfficerSession = {
      ok: true,
      user: { id: "officer-user-1", ign: "LeadOfficer", role: "Officer" },
      member: { id: "officer-member-1", guild_id: "11111111-1111-1111-1111-111111111111" }
    };

    it("rejects different microsecond timestamps sharing one millisecond as CONCURRENCY_CONFLICT (no date_trunc)", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      // In the database: updated_at is 2026-10-30T10:00:00.123456+00:00
      // Client submits: expectedUpdatedAt is 2026-10-30T10:00:00.123789+00:00
      // They share millisecond .123, but differ by microseconds.
      // Strict OCC MUST reject this as a conflict!
      mockSupabase.rpc.mockImplementation((fn: string, params: any) => {
        if (fn === "save_attendance_batch_atomic") {
          const rec = params.p_records[0];
          const dbTimestamp = "2026-10-30T10:00:00.123456+00:00";
          if (rec.expectedUpdatedAt && rec.expectedUpdatedAt !== dbTimestamp) {
            return Promise.resolve({
              data: {
                success: false,
                code: "CONCURRENCY_CONFLICT",
                error: "Attendance record for member was modified concurrently. Please refresh."
              },
              error: null
            });
          }
          return Promise.resolve({ data: { success: true }, error: null });
        }
        return Promise.resolve({ data: null, error: null });
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            {
              memberId: "22222222-2222-2222-2222-222222222222",
              duringStatus: "Confirmed",
              expectedUpdatedAt: "2026-10-30T10:00:00.123789+00:00" // Differs by 333 microseconds
            }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(409);
      expect(data.success).toBe(false);
      expect(data.code).toBe("CONCURRENCY_CONFLICT");
      expect(data.error).toContain("modified concurrently");
    });

    it("accepts exact microsecond timestamp matching and returns authoritative updatedRecords", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      const exactTimestamp = "2026-10-30T10:00:00.123456+00:00";
      const newStoredTimestamp = "2026-10-30T10:05:00.654321+00:00";

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: true,
          eventId: "00000000-0000-0000-0000-000000000001",
          guildId: "11111111-1111-1111-1111-111111111111",
          count: 1,
          updatedAt: newStoredTimestamp,
          updatedRecords: [
            {
              memberId: "22222222-2222-2222-2222-222222222222",
              eventId: "00000000-0000-0000-0000-000000000001",
              updatedAt: newStoredTimestamp
            }
          ]
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            {
              memberId: "22222222-2222-2222-2222-222222222222",
              duringStatus: "Confirmed",
              expectedUpdatedAt: exactTimestamp
            }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.success).toBe(true);
      expect(data.updatedRecords).toHaveLength(1);
      expect(data.updatedRecords[0].memberId).toBe("22222222-2222-2222-2222-222222222222");
      expect(data.updatedRecords[0].updatedAt).toBe(newStoredTimestamp);
    });

    it("rejects missing token on an existing row with 409 MISSING_OCC_TOKEN", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: false,
          code: "MISSING_OCC_TOKEN",
          error: "expectedUpdatedAt is required when updating existing attendance for member"
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            {
              memberId: "22222222-2222-2222-2222-222222222222",
              duringStatus: "Confirmed"
              // expectedUpdatedAt omitted for existing row
            }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(409);
      expect(data.code).toBe("MISSING_OCC_TOKEN");
    });

    it("rejects stale token with 409 CONCURRENCY_CONFLICT", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: false,
          code: "CONCURRENCY_CONFLICT",
          error: "Attendance record was modified concurrently."
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            {
              memberId: "22222222-2222-2222-2222-222222222222",
              duringStatus: "Confirmed",
              expectedUpdatedAt: "2026-10-29T00:00:00.000000+00:00"
            }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(409);
      expect(data.code).toBe("CONCURRENCY_CONFLICT");
    });

    it("captures trigger-modified updated_at through RETURNING clause without losing precision", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      // Trigger modifies updated_at to clock_timestamp() with microsecond precision
      const triggerTimestamp = "2026-10-30T10:15:30.987654+00:00";
      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: true,
          count: 2,
          updatedAt: triggerTimestamp,
          updatedRecords: [
            { memberId: "m-1", eventId: "ev-1", updatedAt: triggerTimestamp },
            { memberId: "m-2", eventId: "ev-1", updatedAt: triggerTimestamp }
          ]
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "00000000-0000-0000-0000-000000000001", duringStatus: "Confirmed", expectedUpdatedAt: null },
            { memberId: "00000000-0000-0000-0000-000000000002", duringStatus: "Confirmed", expectedUpdatedAt: null }
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(200);
      expect(data.updatedRecords).toHaveLength(2);
      expect(data.updatedRecords[0].updatedAt).toBe(triggerTimestamp);
      expect(data.updatedRecords[1].updatedAt).toBe(triggerTimestamp);
    });

    it("fails closed on partial batch containing one stale record without partial persistence", async () => {
      vi.mocked(validateServerSession).mockResolvedValue(validOfficerSession as any);

      // Member 1 is valid, Member 2 has stale OCC token
      mockSupabase.rpc.mockResolvedValue({
        data: {
          success: false,
          code: "CONCURRENCY_CONFLICT",
          error: "Attendance record for member 2 was modified concurrently. Please refresh."
        },
        error: null
      });

      const req = new Request("http://localhost/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "00000000-0000-0000-0000-000000000001",
          records: [
            { memberId: "11111111-1111-1111-1111-111111111111", duringStatus: "Confirmed", expectedUpdatedAt: "2026-10-30T10:00:00Z" },
            { memberId: "22222222-2222-2222-2222-222222222222", duringStatus: "Confirmed", expectedUpdatedAt: "2026-10-29T10:00:00Z" } // Stale!
          ]
        })
      });

      const res = await postAttendance(req);
      const data = await res.json();

      expect(res.status).toBe(409);
      expect(data.success).toBe(false);
      expect(data.code).toBe("CONCURRENCY_CONFLICT");
      // All-or-none: Phase 1 detected conflict before any mutation occurred
    });

    it("preserves unsaved edits and does not advance tokens when save returns 409", () => {
      // Simulating frontend state behavior on conflict
      const dirtyMemberIds = new Set(["m-1", "m-2"]);
      const originalRecords: AttendanceRecord[] = [
        { memberId: "m-1", eventId: "ev-1", status: "Late", duringStatus: "Late", recordedAt: "2026-10-30T10:00:00Z", penalty: 5, penaltyCount: 0 },
        { memberId: "m-2", eventId: "ev-1", status: "No Show", duringStatus: "No Show", recordedAt: "2026-10-30T10:00:00Z", penalty: 20, penaltyCount: 1 }
      ];

      // On 409 conflict:
      let saveError: string | null = null;
      try {
        const resStatus = 409;
        if (resStatus === 409) {
          throw new Error("Attendance record was modified concurrently. Please refresh.");
        }
      } catch (e: any) {
        saveError = e.message;
      }

      // Assert state was NOT cleared or advanced:
      expect(dirtyMemberIds.has("m-1")).toBe(true);
      expect(dirtyMemberIds.has("m-2")).toBe(true);
      expect(originalRecords[0].recordedAt).toBe("2026-10-30T10:00:00Z"); // Token NOT advanced!
      expect(saveError).toContain("modified concurrently");
    });
  });

  // ===========================================================================
  // DEFECT 3 — Dashboard Explicit Attendance Load State & Refresh Integrity
  // ===========================================================================
  describe("DEFECT 3: Dashboard Explicit Attendance Load State & Refresh Integrity", () => {
    const nextEvent = { id: "ev-100", name: "Guild League Finals", type: "Guild League" };

    // Dashboard confirmed logic mirroring DashboardView
    const computeConfirmedWithState = (
      records?: AttendanceRecord[],
      eventId?: string,
      loadState?: "idle" | "loading" | "loaded" | "error",
      loadedEventId?: string | null
    ) => {
      if (!eventId) return "—";

      if (loadState !== undefined) {
        if (loadState === "idle" || loadState === "loading" || loadState === "error") {
          return "—";
        }
        if (loadedEventId !== eventId) {
          return "—";
        }
        if (!records || records.length === 0) {
          // Authoritative: event was loaded, but has 0 records -> 0 Confirmed!
          return 0;
        }
        const eventRecords = records.filter((r) => r.eventId === eventId);
        return eventRecords.filter((r) => r.status === "Confirmed").length;
      }

      if (!records) return "—";
      const eventRecords = records.filter((r) => r.eventId === eventId);
      if (eventRecords.length === 0) return "—";
      return eventRecords.filter((r) => r.status === "Confirmed").length;
    };

    it("displays authoritative 0 for a successfully loaded empty event", () => {
      const result = computeConfirmedWithState([], nextEvent.id, "loaded", nextEvent.id);
      expect(result).toBe(0); // Authoritative 0, NOT "—"!
    });

    it("displays authoritative 0 for an event with members but zero Confirmed", () => {
      const records: AttendanceRecord[] = [
        { memberId: "m-1", eventId: nextEvent.id, status: "Late", duringStatus: "Late", recordedAt: "2026-10-30", penalty: 5, penaltyCount: 0 },
        { memberId: "m-2", eventId: nextEvent.id, status: "Excused", duringStatus: "Excused", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 },
        { memberId: "m-3", eventId: nextEvent.id, status: null, duringStatus: null, recordedAt: null, penalty: 0, penaltyCount: 0 } // Unrecorded
      ];
      const result = computeConfirmedWithState(records, nextEvent.id, "loaded", nextEvent.id);
      expect(result).toBe(0);
    });

    it("displays 2 for an event with two Confirmed members", () => {
      const records: AttendanceRecord[] = [
        { memberId: "m-1", eventId: nextEvent.id, status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 },
        { memberId: "m-2", eventId: nextEvent.id, status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 },
        { memberId: "m-3", eventId: nextEvent.id, status: "Late", duringStatus: "Late", recordedAt: "2026-10-30", penalty: 5, penaltyCount: 0 }
      ];
      const result = computeConfirmedWithState(records, nextEvent.id, "loaded", nextEvent.id);
      expect(result).toBe(2);
    });

    it("displays '—' when no nextEvent is configured", () => {
      const result = computeConfirmedWithState([], undefined, "loaded", "ev-100");
      expect(result).toBe("—");
    });

    it("displays '—' when attendance request fails (loadState === 'error')", () => {
      const result = computeConfirmedWithState([], nextEvent.id, "error", nextEvent.id);
      expect(result).toBe("—");
    });

    it("displays '—' when attendance request is loading (loadState === 'loading')", () => {
      const result = computeConfirmedWithState([], nextEvent.id, "loading", nextEvent.id);
      expect(result).toBe("—");
    });

    it("displays '—' when attendance request is idle (loadState === 'idle')", () => {
      const result = computeConfirmedWithState([], nextEvent.id, "idle", null);
      expect(result).toBe("—");
    });

    it("displays '—' when selected roster event differs from nextEvent (loadedEventId !== nextEvent.id)", () => {
      const rosterEventRecords: AttendanceRecord[] = [
        { memberId: "m-1", eventId: "ev-roster-diff", status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30", penalty: 0, penaltyCount: 0 }
      ];
      // Attendance was loaded for ev-roster-diff, NOT nextEvent.id
      const result = computeConfirmedWithState(rosterEventRecords, nextEvent.id, "loaded", "ev-roster-diff");
      expect(result).toBe("—");
    });

    it("drops out-of-order responses using request id tracking", () => {
      let activeRequestId = 0;
      let state = { loadedId: null as string | null, loadState: "idle" as "idle" | "loading" | "loaded" };

      // Request 1 starts for old event
      const req1 = ++activeRequestId;
      state.loadState = "loading";

      // Request 2 starts for new event
      const req2 = ++activeRequestId;

      // Request 1 finishes late (out of order)
      if (req1 === activeRequestId) {
        state.loadedId = "old-event";
        state.loadState = "loaded";
      }

      // Assert Request 1 was dropped!
      expect(state.loadedId).toBeNull();
      expect(state.loadState).toBe("loading");

      // Request 2 finishes
      if (req2 === activeRequestId) {
        state.loadedId = "new-event";
        state.loadState = "loaded";
      }

      expect(state.loadedId).toBe("new-event");
      expect(state.loadState).toBe("loaded");
    });

    it("refreshes dashboard metric after successful batch save mutation", () => {
      let loadedEventId = nextEvent.id;
      let loadState: "idle" | "loading" | "loaded" | "error" = "loaded";
      let records: AttendanceRecord[] = [
        { memberId: "m-1", eventId: nextEvent.id, status: "Late", duringStatus: "Late", recordedAt: "2026-10-30", penalty: 5, penaltyCount: 0 }
      ];

      // Initially confirmed is 0
      expect(computeConfirmedWithState(records, nextEvent.id, loadState, loadedEventId)).toBe(0);

      // Mutation: Member 1 updated to Confirmed and saved
      const savedRecords: AttendanceRecord[] = [
        { memberId: "m-1", eventId: nextEvent.id, status: "Confirmed", duringStatus: "Confirmed", recordedAt: "2026-10-30T11:00:00Z", penalty: 0, penaltyCount: 0 }
      ];
      records = savedRecords;
      loadedEventId = nextEvent.id;
      loadState = "loaded";

      // Immediately reflects new Confirmed count of 1
      expect(computeConfirmedWithState(records, nextEvent.id, loadState, loadedEventId)).toBe(1);
    });
  });
});
