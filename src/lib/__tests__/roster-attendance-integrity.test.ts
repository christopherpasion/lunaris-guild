import { describe, it, expect, vi, beforeEach } from "vitest";

// Hoisted mocks for database client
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
    get: vi.fn(() => ({ value: "valid-session-token" })),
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
  SESSION_COOKIE_NAME: "lunaris_session"
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(undefined),
  extractClientIp: vi.fn().mockReturnValue("127.0.0.1")
}));

vi.mock("@/src/lib/members", () => ({
  fetchSupabaseMembers: vi.fn()
}));

vi.mock("@/src/lib/google-sheets", () => ({
  fetchGoogleSheetMembers: vi.fn().mockResolvedValue([
    { id: "sheets-1", ign: "SheetsPilot", status: "Active" }
  ])
}));

import { validateServerSession } from "@/src/lib/auth";
import { fetchSupabaseMembers } from "@/src/lib/members";
import { POST as postRosterActivity } from "@/app/api/roster/activity/route";
import { POST as saveRoster } from "@/app/api/roster/save/route";
import { GET as getRosterCurrent } from "@/app/api/roster/current/route";
import { GET as getAttendance, POST as postAttendance } from "@/app/api/attendance/route";
import { POST as submitAbsence } from "@/app/api/member/absence/route";
import { GET as getMembers } from "@/app/api/members/route";

describe("TASK-P1-12 Step 1.12C — Roster, Attendance, and Member-List Integrity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: true,
      user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "123", role: "admin" },
      member: { guild_id: "1313387745241989181" }
    } as any);
  });

  // ===========================================================================
  // 1. B15-F01 — POST /api/roster/activity Authorization & Actor Forgery
  // ===========================================================================
  describe("B15-F01: Roster Activity Authorization & Provenance", () => {
    it("rejects unauthenticated requests with 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 401,
        error: "Missing or invalid session"
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "SWAP", details: "Swapped slot 1 and 2" })
      });
      const res = await postRosterActivity(req);
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
    });

    it("rejects non-admin/non-officer member with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 403,
        error: "Forbidden: Officer or Admin privileges required."
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "SWAP", details: "Swapped slot 1 and 2" })
      });
      const res = await postRosterActivity(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
    });

    it("derives actor strictly from authenticated session, ignoring forged actor in body", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "legit_officer", discordName: "Officer#0001", ign: "LegitOfficer", discordId: "888", role: "admin" }
      });

      const insertMock = vi.fn().mockReturnValue({
        select: vi.fn().mockReturnValue({
          single: vi.fn().mockResolvedValueOnce({
            data: { id: "act-1", actor: "LegitOfficer", action: "SWAP", details: "Swapped", created_at: "2026-10-30T12:00:00Z" },
            error: null
          })
        })
      });

      mockSupabase.from.mockReturnValueOnce({ insert: insertMock });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          actor: "ForgedGuildLeader", // Malicious client claims Guild Leader did this
          action: "SWAP",
          details: "Swapped slot 1 and 2",
          memberName: "PlayerA"
        })
      });
      const res = await postRosterActivity(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertMock).toHaveBeenCalledWith(
        expect.objectContaining({
          actor: "LegitOfficer",
          action: "SWAP"
        })
      );
    });
  });

  // ===========================================================================
  // 2. B15-F02 & B15-F03 — Strict OCC, Elimination of NULL Bypass & Concurrency
  // ===========================================================================
  describe("B15-F02 & B15-F03: Atomic Roster Save RPC, Revision Guard & Strict OCC", () => {
    it("fails closed with 400 when expectedRevision is missing/null on existing roster updates", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" },
        member: { guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      // Existing event query
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { id: "ev-1", guild_id: "00000000-0000-0000-0000-000000000001" },
              error: null
            })
          })
        })
      });

      // Existing roster query: roster exists with revision 3
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "roster-1", generated_meta: { revision: 3 } }],
              error: null
            })
          })
        })
      });

      // Client omits expectedRevision
      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-1",
          raids: []
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.code).toBe("REVISION_REQUIRED");
      expect(json.serverRevision).toBe(3);
    });

    it("rejects concurrent update with 409 Conflict when expectedRevision is stale", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" },
        member: { guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { id: "ev-1", guild_id: "00000000-0000-0000-0000-000000000001" },
              error: null
            })
          })
        })
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "roster-1", generated_meta: { revision: 4 } }],
              error: null
            })
          })
        })
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          conflict: true,
          code: "CONCURRENCY_CONFLICT",
          error: "The lineup was updated by another officer. Please reload the latest lineup before saving.",
          serverRevision: 4
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-1",
          expectedRevision: 3, // Client has stale revision 3 while server is on revision 4
          raids: []
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.conflict).toBe(true);
      expect(json.serverRevision).toBe(4);
    });

    it("serializes concurrent first roster creation and rejects losing request with 409", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" },
        member: { guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { id: "ev-new", guild_id: "00000000-0000-0000-0000-000000000001" },
              error: null
            })
          })
        })
      });

      // No roster found initially on read
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({ data: [], error: null })
          })
        })
      });

      // Fallback query for empty roster
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          order: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({ data: [], error: null })
          })
        })
      });

      // Competitor won initial creation race; RPC returns conflict
      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          conflict: true,
          code: "CONCURRENCY_CONFLICT",
          error: "A competing transaction created the roster first. Please reload.",
          serverRevision: 1
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-new",
          expectedRevision: 0,
          raids: []
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.conflict).toBe(true);
      expect(json.serverRevision).toBe(1);
    });

    it("rejects attempt to modify roster for an event belonging to another guild (403)", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" },
        member: { guild_id: "00000000-0000-0000-0000-000000000001" } as any // Guild A
      });

      // Event belongs to Guild B!
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { id: "ev-cross", guild_id: "99999999-9999-9999-9999-999999999999" }, // Guild B
              error: null
            })
          })
        })
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-cross",
          expectedRevision: 1,
          raids: []
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("different guild");
    });
  });

  // ===========================================================================
  // 3. B15-F12 — Authoritative Score Semantics & Preservation Across Metrics
  // ===========================================================================
  describe("B15-F12: Authoritative Roster Score Semantics", () => {
    it("preserves explicit slot score = 0 and does not clobber with member attendance or performance", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" },
        member: { guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { id: "ev-1", guild_id: "00000000-0000-0000-0000-000000000001" },
              error: null
            })
          })
        })
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "roster-1", generated_meta: { revision: 1 } }],
              error: null
            })
          })
        })
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: true,
          rosterId: "roster-1",
          eventId: "ev-1",
          revision: 2,
          updatedAt: "2026-10-30T10:00:00Z",
          slotsSaved: 1
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-1",
          expectedRevision: 1,
          raids: [
            {
              id: "elite",
              name: "Elite Team",
              parties: [
                {
                  id: "p1",
                  number: 1,
                  slots: [
                    {
                      id: "s1",
                      role: "DPS",
                      score: 0, // Explicit zero score!
                      member: { id: "m-1", ign: "HighRanker", attendanceScore: 100, performanceScore: 90 }
                    }
                  ]
                }
              ]
            }
          ]
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "save_roster_lineup_atomic",
        expect.objectContaining({
          p_slots: [
            expect.objectContaining({
              score: 0 // Must remain exactly numeric 0, not 100, 90, or 95
            })
          ]
        })
      );
    });

    it("derives slot score as average of attendanceScore and performanceScore when explicit score is undefined", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" },
        member: { guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValueOnce({
              data: { id: "ev-1", guild_id: "00000000-0000-0000-0000-000000000001" },
              error: null
            })
          })
        })
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "roster-1", generated_meta: { revision: 1 } }],
              error: null
            })
          })
        })
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: { success: true, rosterId: "roster-1", revision: 2, slotsSaved: 1 },
        error: null
      });

      // Member with deliberately different values: attendanceScore=100, performanceScore=60
      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-1",
          expectedRevision: 1,
          raids: [
            {
              id: "elite",
              name: "Elite Team",
              parties: [
                {
                  id: "p1",
                  number: 1,
                  slots: [
                    {
                      id: "s1",
                      role: "DPS",
                      // score is omitted
                      member: { id: "m-1", ign: "TestPilot", attendanceScore: 100, performanceScore: 60 }
                    }
                  ]
                }
              ]
            }
          ]
        })
      });

      await saveRoster(req);

      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "save_roster_lineup_atomic",
        expect.objectContaining({
          p_slots: [
            expect.objectContaining({
              score: 80 // (100 + 60) / 2 = 80, matching RosterView.tsx line 805
            })
          ]
        })
      );
    });
  });

  // ===========================================================================
  // 4. B15-F13 — Upcoming & Active Event Selection
  // ===========================================================================
  describe("B15-F13: Upcoming & Active Event Selection", () => {
    it("selects currently active event within documented duration (45 min)", async () => {
      // 1. Roster without event_id
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          order: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "roster-1", event_id: null, name: "Active Mode Lineup", is_approved: true, generated_meta: { war_mode: "GL" } }],
              error: null
            })
          })
        })
      });

      // Event started 15 minutes ago (active!)
      const started15mAgo = new Date(Date.now() - 15 * 60 * 1000).toISOString();
      const lteMock = vi.fn().mockReturnValue({
        gte: vi.fn().mockReturnValue({
          order: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "ev-active", name: "Live Match", type: "Guild League", starts_at: started15mAgo }],
              error: null
            })
          })
        })
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            lte: lteMock
          })
        })
      });

      vi.mocked(fetchSupabaseMembers).mockResolvedValueOnce([]);

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            order: vi.fn().mockReturnValue({
              order: vi.fn().mockResolvedValueOnce({ data: [], error: null })
            })
          })
        })
      });

      const res = await getRosterCurrent();
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.event.id).toBe("ev-active");
    });

    it("returns event: null when no active and no upcoming events exist (no silent historical fallback)", async () => {
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          order: vi.fn().mockReturnValue({
            limit: vi.fn().mockResolvedValueOnce({
              data: [{ id: "roster-1", event_id: null, name: "Historical Lineup", is_approved: true, generated_meta: { war_mode: "GL" } }],
              error: null
            })
          })
        })
      });

      // No active event
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            lte: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                order: vi.fn().mockReturnValue({
                  limit: vi.fn().mockResolvedValueOnce({ data: [], error: null })
                })
              })
            })
          })
        })
      });

      // No upcoming event
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            gte: vi.fn().mockReturnValue({
              order: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValueOnce({ data: [], error: null })
              })
            })
          })
        })
      });

      vi.mocked(fetchSupabaseMembers).mockResolvedValueOnce([]);

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            order: vi.fn().mockReturnValue({
              order: vi.fn().mockResolvedValueOnce({ data: [], error: null })
            })
          })
        })
      });

      const res = await getRosterCurrent();
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.event).toBeNull(); // Explicit no-upcoming-event state!
    });
  });

  // ===========================================================================
  // 5. B15-F08, B15-F10 & B15-F11 — Missing Row & Partial Attendance Updates
  // ===========================================================================
  describe("B15-F10 & B15-F11: Missing Row & Partial Attendance Updates", () => {
    it("note-only update on a missing row inserts status 'RSVP' (never 'Confirmed')", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" }
      });

      const memberUuid = "11111111-1111-1111-1111-111111111111";

      // Row does not exist
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            eq: vi.fn().mockReturnValue({
              maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
            })
          })
        })
      });

      const insertMock = vi.fn().mockReturnValue({
        select: vi.fn().mockReturnValue({
          single: vi.fn().mockResolvedValueOnce({
            data: { event_id: "ev-100", member_id: memberUuid, status: "RSVP", penalty: 0, note: "Stuck in traffic" },
            error: null
          })
        })
      });
      mockSupabase.from.mockReturnValueOnce({ insert: insertMock });

      const req = new Request("http://localhost:3000/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-100",
          memberId: memberUuid,
          note: "Stuck in traffic"
          // duringStatus and beforeStatus omitted
        })
      });

      const res = await postAttendance(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertMock).toHaveBeenCalledWith(
        expect.objectContaining({
          status: "RSVP", // Must default to RSVP, NEVER Confirmed!
          penalty: 0,
          note: "Stuck in traffic"
        })
      );
    });

    it("status-only update does not overwrite existing notes", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-off", username: "officer", discordName: "Officer#0001", ign: "LeadOfficer", discordId: "888", role: "admin" }
      });

      const memberUuid = "11111111-1111-1111-1111-111111111111";

      // Existing row has pre-existing note "Prior important note"
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            eq: vi.fn().mockReturnValue({
              maybeSingle: vi.fn().mockResolvedValueOnce({
                data: { status: "Confirmed", penalty: 0, note: "Prior important note" },
                error: null
              })
            })
          })
        })
      });

      const updateMock = vi.fn().mockReturnValue({
        eq: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            select: vi.fn().mockReturnValue({
              single: vi.fn().mockResolvedValueOnce({
                data: { event_id: "ev-100", member_id: memberUuid, status: "Late", penalty: 5, note: "Prior important note" },
                error: null
              })
            })
          })
        })
      });
      mockSupabase.from.mockReturnValueOnce({ update: updateMock });

      const req = new Request("http://localhost:3000/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-100",
          memberId: memberUuid,
          duringStatus: "Late"
          // note is omitted
        })
      });

      const res = await postAttendance(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      // Update payload must NOT include note, keeping existing note intact
      expect(updateMock).toHaveBeenCalledWith(
        expect.objectContaining({
          status: "Late",
          penalty: 5
        })
      );
      expect(updateMock).not.toHaveBeenCalledWith(
        expect.objectContaining({
          note: expect.anything()
        })
      );
    });
  });

  // ===========================================================================
  // 6. Step 1.12B LOA Cancellation Provenance
  // ===========================================================================
  describe("Step 1.12B LOA Cancellation Provenance Safety", () => {
    it("does NOT delete independently verified attendance where updated_by is set by an officer", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-mem", username: "player", discordName: "Player#0001", ign: "PlayerOne", discordId: "111", role: "member" },
        member: { id: "m-1", ign: "PlayerOne", guild_id: "g-1", discord_id: "111" } as any
      });

      // Member lookup
      const memberQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { id: "m-1", ign: "PlayerOne", guild_id: "g-1", discord_id: "111" },
          error: null
        })
      };

      // LOA update
      const loaUpdateQuery = {
        update: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            eq: vi.fn().mockResolvedValueOnce({ error: null })
          })
        })
      };

      // Matching event
      const eventQuery = {
        select: vi.fn().mockReturnValue({
          gte: vi.fn().mockReturnValue({
            lte: vi.fn().mockResolvedValueOnce({
              data: [{ id: "ev-1", name: "Guild League", starts_at: "2026-10-30T12:00:00Z" }],
              error: null
            })
          })
        })
      };

      // Existing attendance record was manually modified by an officer (updated_by is set!)
      const attLookupQuery = {
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            eq: vi.fn().mockReturnValue({
              maybeSingle: vi.fn().mockResolvedValueOnce({
                data: { id: "att-1", status: "Excused", note: "Officer verified sick leave", updated_by: "officer-profile-uuid" },
                error: null
              })
            })
          })
        })
      };

      const deleteMock = vi.fn();
      mockSupabase.from
        .mockReturnValueOnce(memberQuery)
        .mockReturnValueOnce(loaUpdateQuery)
        .mockReturnValueOnce(eventQuery)
        .mockReturnValueOnce(attLookupQuery)
        .mockReturnValueOnce({ delete: deleteMock });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-10-30"],
          status: "CANCEL",
          reason: "Feeling better, will attend"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      // Must NOT have called delete because updated_by was set by an officer!
      expect(deleteMock).not.toHaveBeenCalled();
    });
  });

  // ===========================================================================
  // 7. B15-F15 — Authoritative Database Member Parity (Fail-Closed, No Sheets Fallback)
  // ===========================================================================
  describe("B15-F15: Authoritative Database Member Parity & Fail-Closed Protection", () => {
    it("rejects unauthenticated requests to /api/members with HTTP 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        error: "Sign in to continue."
      } as any);

      const res = await getMembers();
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.error).toContain("Authentication required");
      expect(json.data).toEqual([]);
    });

    it("rejects unauthenticated requests to /api/roster/current with HTTP 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        error: "Sign in to continue."
      } as any);

      const res = await getRosterCurrent();
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Authentication required");
      expect(json.raids).toEqual([]);
    });

    it("returns empty array with source 'Database' when DB query succeeds with [], bypassing Sheets fallback", async () => {
      vi.mocked(fetchSupabaseMembers).mockResolvedValueOnce([]);

      const res = await getMembers();
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.source).toBe("Database");
      expect(json.data).toEqual([]);
    });

    it("fails clearly with status 502 when DB query throws an exception, removing silent Sheets fallback", async () => {
      vi.mocked(fetchSupabaseMembers).mockRejectedValueOnce(new Error("Supabase connection timeout"));

      const res = await getMembers();
      const json = await res.json();

      expect(res.status).toBe(502);
      expect(json.error).toContain("Supabase connection timeout");
      expect(json.data).toEqual([]);
    });

    it("redacts notes, other members' discord identifiers and census data for non-officer members", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        user: { id: "u-member", username: "regular_member", ign: "RegularMember", discordId: "111222333", role: "member" },
        member: { guild_id: "1313387745241989181" }
      } as any);

      vi.mocked(fetchSupabaseMembers).mockResolvedValueOnce([
        {
          id: "m-self",
          ign: "RegularMember",
          discordId: "111222333",
          status: "Active",
          notes: "Confidential disciplinary note",
          censusResponse: "Self census",
          rank: "Member",
          role: "DPS",
          mainClass: "Ranger"
        } as any,
        {
          id: "m-other",
          ign: "OtherPlayer",
          discordId: "999888777",
          status: "Active",
          notes: "Secret officer note about other player",
          censusResponse: "Other census",
          rank: "Member",
          role: "Healer",
          mainClass: "Priest"
        } as any
      ]);

      const res = await getMembers();
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.data).toHaveLength(2);

      // Self member: own notes cleared (officer-only), own discordId preserved
      const selfMember = json.data.find((m: any) => m.ign === "RegularMember");
      expect(selfMember.notes).toBe("");
      expect(selfMember.discordId).toBe("111222333");
      expect(selfMember.censusResponse).toBe("Self census");

      // Other member: notes, discordId, and censusResponse completely stripped!
      const otherMember = json.data.find((m: any) => m.ign === "OtherPlayer");
      expect(otherMember.notes).toBe("");
      expect(otherMember.discordId).toBe("");
      expect(otherMember.censusResponse).toBe("");
    });
  });
});
