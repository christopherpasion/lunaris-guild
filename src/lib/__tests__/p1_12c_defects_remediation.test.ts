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
  fetchSupabaseMembers: vi.fn().mockResolvedValue([
    {
      id: "mem-1",
      ign: "ValkyrieLeader",
      status: "Active",
      role: "DPS",
      attendanceScore: 90,
      performanceScore: 80
    }
  ])
}));

vi.mock("@/src/lib/auth-policy", () => ({
  resolveAuthenticatedMemberRecord: vi.fn().mockResolvedValue({
    member: {
      id: "mem-1",
      ign: "ValkyrieLeader",
      discord_id: "123456789"
    },
    conflict: false,
    ambiguous: false
  }),
  escapeIlikePattern: (s: string) => s
}));

import { validateServerSession } from "@/src/lib/auth";
import { logAuditEvent } from "@/src/lib/audit";
import { POST as saveRoster } from "@/app/api/roster/save/route";
import { GET as getRosterCurrent } from "@/app/api/roster/current/route";
import { POST as submitAbsence } from "@/app/api/member/absence/route";

describe("TASK-P1-12C Defect Remediation Regression Suite", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: true,
      user: { id: "user-1", username: "valkyrie_leader", ign: "ValkyrieLeader", discordId: "123456789", role: "admin" }
    } as any);
  });

  // ===========================================================================
  // DEFECT 1 — Roster Revision Hydration and Concurrency
  // ===========================================================================
  describe("Defect 1: Roster Revision Hydration & Concurrency Lifecycle", () => {
    it("rejects unauthenticated requests with HTTP 401 without returning roster data", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        error: "Sign in to continue."
      } as any);

      const res = await getRosterCurrent(new Request("http://localhost:3000/api/roster/current"));
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Authentication required");
      expect(json.raids).toEqual([]);
    });

    it("1. loads authoritative revision from /api/roster/current for an existing roster", async () => {
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "rosters") {
          return {
            select: vi.fn().mockReturnValue({
              order: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [
                    {
                      id: "roster-uuid-1",
                      event_id: "ev-uuid-1",
                      name: "Official Guild Lineup",
                      is_approved: true,
                      created_at: "2026-11-01T10:00:00Z",
                      generated_meta: {
                        revision: 5,
                        war_mode: "GL",
                        party_names: {},
                        raid_leaders: {},
                        party_leaders: {}
                      }
                    }
                  ],
                  error: null
                })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-uuid-1", name: "Guild League Finals", type: "Guild League", starts_at: "2026-11-01T12:00:00Z" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "roster_slots") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                order: vi.fn().mockReturnValue({
                  order: vi.fn().mockResolvedValue({
                    data: [],
                    error: null
                  })
                })
              })
            })
          };
        }
        return {};
      });

      const res = await getRosterCurrent(new Request("http://localhost:3000/api/roster/current"));
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.roster).not.toBeNull();
      expect(json.roster.revision).toBe(5);
      expect(json.roster.id).toBe("roster-uuid-1");
      expect(json.event.id).toBe("ev-uuid-1");
    });

    it("2. returns roster: null when event exists without an existing roster (genuine new roster)", async () => {
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "rosters") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [],
                  error: null
                })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-new-1", name: "Guild League Match 3", type: "Guild League", starts_at: "2026-11-03T12:00:00Z" }],
                  error: null
                })
              })
            })
          };
        }
        return {};
      });

      const res = await getRosterCurrent(new Request("http://localhost:3000/api/roster/current?eventId=ev-new-1"));
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.event.id).toBe("ev-new-1");
      expect(json.roster).toBeNull();
      expect(json.raids).toEqual([]);
    });

    it("3. first save of existing roster succeeds with expected revision", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ArchOfficer", role: "officer" },
        member: { guild_id: "guild-uuid-1" }
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({
                  data: { id: "ev-uuid-1", guild_id: "guild-uuid-1", name: "GL" },
                  error: null
                })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockResolvedValue({ error: null })
            })
          };
        }
        if (table === "rosters") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [{ id: "roster-uuid-1", generated_meta: { revision: 5 } }],
                  error: null
                })
              })
            })
          };
        }
        return {};
      });

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: true,
          rosterId: "roster-uuid-1",
          eventId: "ev-uuid-1",
          revision: 6,
          updatedAt: "2026-11-01T10:05:00Z",
          slotsSaved: 1
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-uuid-1",
          expectedRevision: 5,
          raids: [
            {
              id: "elite",
              name: "Elite Team",
              parties: [
                {
                  id: "p1",
                  number: 1,
                  slots: [{ role: "DPS", member: { id: "mem-1", attendanceScore: 90, performanceScore: 80 } }]
                }
              ]
            }
          ]
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.revision).toBe(6);
      expect(json.serverRevision).toBe(6);
      expect(mockSupabase.rpc).toHaveBeenCalledWith(
        "save_roster_lineup_atomic",
        expect.objectContaining({
          p_event_id: "ev-uuid-1",
          p_expected_revision: 5
        })
      );
    });

    it("4. rejects save of existing roster when expectedRevision is missing/null (REVISION_REQUIRED)", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ArchOfficer", role: "officer" },
        member: { guild_id: "guild-uuid-1" }
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({
                  data: { id: "ev-uuid-1", guild_id: "guild-uuid-1", name: "GL" },
                  error: null
                })
              })
            })
          };
        }
        if (table === "rosters") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [{ id: "roster-uuid-1", generated_meta: { revision: 5 } }],
                  error: null
                })
              })
            })
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-uuid-1",
          raids: [{ id: "elite", name: "Elite Team", parties: [] }]
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.conflict).toBe(true);
      expect(json.code).toBe("REVISION_REQUIRED");
      expect(json.serverRevision).toBe(5);
    });

    it("5. two officers save race: Officer B sending stale revision receives 409 Conflict without overwriting", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-2", ign: "OfficerB", role: "officer" },
        member: { guild_id: "guild-uuid-1" }
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({
                  data: { id: "ev-uuid-1", guild_id: "guild-uuid-1", name: "GL" },
                  error: null
                })
              })
            })
          };
        }
        if (table === "rosters") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                limit: vi.fn().mockResolvedValue({
                  data: [{ id: "roster-uuid-1", generated_meta: { revision: 6 } }], // Officer A already advanced to 6
                  error: null
                })
              })
            })
          };
        }
        return {};
      });

      // RPC detects stale revision 5 vs current 6
      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: false,
          conflict: true,
          code: "CONCURRENCY_CONFLICT",
          error: "The lineup was updated by another officer. Please reload the latest lineup before saving.",
          serverRevision: 6
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: "ev-uuid-1",
          expectedRevision: 5, // Officer B had loaded revision 5
          raids: [{ id: "elite", name: "Elite Team", parties: [] }]
        })
      });

      const res = await saveRoster(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.conflict).toBe(true);
      expect(json.serverRevision).toBe(6);
      expect(json.error).toContain("updated by another officer");
    });
  });

  // ===========================================================================
  // DEFECT 2 — Authoritative LOA Cancellation Attendance Provenance
  // ===========================================================================
  describe("Defect 2: LOA Cancellation Attendance Provenance Safety", () => {
    it("1. cancels LOA without deleting when no attendance row exists", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ValkyrieLeader", discordId: "123456789" }
      });

      const mockLoaUpdate = vi.fn().mockReturnValue({
        eq: vi.fn().mockReturnValue({
          eq: vi.fn().mockResolvedValue({ error: null })
        })
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  eq: vi.fn().mockResolvedValue({
                    data: [{ id: "loa-uuid-1", target_date: "2026-11-05", status: "Excused" }],
                    error: null
                  })
                })
              })
            }),
            update: mockLoaUpdate
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                lte: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-1", name: "Guild League" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }) // No attendance row
                })
              })
            }),
            delete: vi.fn()
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-05"],
          status: "CANCEL",
          reason: "Emergency over, can attend"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.reconciliationRequired).toBe(false);
      expect(mockLoaUpdate).toHaveBeenCalled();
    });

    it("2. deletes attendance row ONLY when explicit loa_id link matches and untouched by officer", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ValkyrieLeader", discordId: "123456789" }
      });

      const mockAttDelete = vi.fn().mockReturnValue({
        eq: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            is: vi.fn().mockResolvedValue({ error: null })
          })
        })
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  eq: vi.fn().mockResolvedValue({
                    data: [{ id: "loa-uuid-active", target_date: "2026-11-05", status: "Excused", reason: "Family emergency" }],
                    error: null
                  })
                })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockResolvedValue({ error: null })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                lte: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-1", name: "Guild League" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({
                    data: {
                      id: "att-row-1",
                      status: "Excused",
                      note: "Family emergency",
                      updated_by: null,
                      loa_id: "loa-uuid-active" // EXPLICIT LINK TO ACTIVE LOA
                    },
                    error: null
                  })
                })
              })
            }),
            delete: mockAttDelete
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-05"],
          status: "CANCEL",
          reason: "Emergency resolved"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(mockAttDelete).toHaveBeenCalled();
    });

    it("3. PRESERVES attendance row when officer independently marked Late (no loa_id link)", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ValkyrieLeader", discordId: "123456789" }
      });

      const mockAttDelete = vi.fn();

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  eq: vi.fn().mockResolvedValue({
                    data: [{ id: "loa-uuid-1", target_date: "2026-11-05" }],
                    error: null
                  })
                })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockResolvedValue({ error: null })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                lte: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-1", name: "Guild League" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({
                    data: {
                      id: "att-row-officer-mark",
                      status: "Late",
                      note: "Arrived 10 min into match",
                      updated_by: null,
                      loa_id: null // NO LOA ID (independent Discord or officer mark)
                    },
                    error: null
                  })
                })
              })
            }),
            delete: mockAttDelete
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-05"],
          status: "CANCEL",
          reason: "Cancelled my leave"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.reconciliationRequired).toBe(true);
      expect(json.message).toContain("flagged for officer review");
      expect(mockAttDelete).not.toHaveBeenCalled(); // MUST NOT DELETE
      expect(logAuditEvent).toHaveBeenCalledWith(
        expect.objectContaining({
          action: "LOA_CANCELLATION_RECONCILIATION_REQUIRED"
        })
      );
    });

    it("4. PRESERVES attendance row when note is empty or happens to contain 'LOA'", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ValkyrieLeader", discordId: "123456789" }
      });

      const mockAttDelete = vi.fn();

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  eq: vi.fn().mockResolvedValue({
                    data: [{ id: "loa-uuid-1", target_date: "2026-11-05" }],
                    error: null
                  })
                })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockResolvedValue({ error: null })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                lte: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-1", name: "Guild League" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({
                    data: {
                      id: "att-row-unnoted",
                      status: "Excused",
                      note: "", // EMPTY NOTE must NOT trigger deletion!
                      updated_by: null,
                      loa_id: null
                    },
                    error: null
                  })
                })
              })
            }),
            delete: mockAttDelete
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-05"],
          status: "CANCEL",
          reason: "Emergency over"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(mockAttDelete).not.toHaveBeenCalled();
      expect(json.reconciliationRequired).toBe(true);
    });

    it("5. PRESERVES attendance row when updated_by is set (officer edited row)", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ValkyrieLeader", discordId: "123456789" }
      });

      const mockAttDelete = vi.fn();

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  eq: vi.fn().mockResolvedValue({
                    data: [{ id: "loa-uuid-active", target_date: "2026-11-05" }],
                    error: null
                  })
                })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockResolvedValue({ error: null })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                lte: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-1", name: "Guild League" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({
                    data: {
                      id: "att-row-edited",
                      status: "Excused",
                      note: "Officer approved",
                      updated_by: "officer-profile-uuid", // OFFICER EDITED
                      loa_id: "loa-uuid-active"
                    },
                    error: null
                  })
                })
              })
            }),
            delete: mockAttDelete
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-05"],
          status: "CANCEL",
          reason: "Emergency over"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(mockAttDelete).not.toHaveBeenCalled();
      expect(json.reconciliationRequired).toBe(true);
    });

    it("6. PRESERVES attendance row when status is Confirmed (audited presence)", async () => {
      (validateServerSession as any).mockResolvedValueOnce({
        ok: true,
        user: { id: "user-1", ign: "ValkyrieLeader", discordId: "123456789" }
      });

      const mockAttDelete = vi.fn();

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  eq: vi.fn().mockResolvedValue({
                    data: [{ id: "loa-uuid-active", target_date: "2026-11-05" }],
                    error: null
                  })
                })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockResolvedValue({ error: null })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockReturnValue({
                lte: vi.fn().mockResolvedValue({
                  data: [{ id: "ev-1", name: "Guild League" }],
                  error: null
                })
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({
                    data: {
                      id: "att-row-confirmed",
                      status: "Confirmed", // Audited or confirmed presence
                      note: "Present in VC",
                      updated_by: null,
                      loa_id: "loa-uuid-active"
                    },
                    error: null
                  })
                })
              })
            }),
            delete: mockAttDelete
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-05"],
          status: "CANCEL",
          reason: "Cancel"
        })
      });

      const res = await submitAbsence(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(mockAttDelete).not.toHaveBeenCalled();
      expect(json.reconciliationRequired).toBe(true);
    });
  });
});
