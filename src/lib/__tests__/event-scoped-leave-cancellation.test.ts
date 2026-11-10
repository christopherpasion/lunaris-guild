import { describe, it, expect, vi, beforeEach } from "vitest";
import { NextRequest } from "next/server";

const mockUpsert = vi.fn().mockResolvedValue({ error: null });
const mockLoasUpsert = vi.fn().mockResolvedValue({ error: null });
const mockEventsSelect = vi.fn();
const mockMembersSelect = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (table: string) => {
      if (table === "events") {
        return {
          select: () => ({
            gte: () => ({
              lte: () => mockEventsSelect()
            })
          })
        };
      }
      if (table === "members") {
        return {
          select: () => ({
            ilike: () => ({
              maybeSingle: () => mockMembersSelect()
            })
          })
        };
      }
      if (table === "attendance") {
        return {
          upsert: (...args: any[]) => mockUpsert(...args)
        };
      }
      if (table === "attendance_loas") {
        return {
          upsert: (...args: any[]) => mockLoasUpsert(...args),
          update: () => ({
            eq: () => ({
              eq: () => Promise.resolve({ error: null })
            })
          })
        };
      }
      return {};
    }
  }
}));

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn().mockResolvedValue({
    ok: true,
    user: { ign: "ValkyrieLeader", discordId: "123456789" }
  }),
  buildSessionFailureResponse: vi.fn()
}));

vi.mock("@/src/lib/auth-policy", () => ({
  resolveAuthenticatedMemberRecord: vi.fn().mockResolvedValue({
    member: {
      id: "mem-uuid-1",
      ign: "ValkyrieLeader",
      discord_id: "123456789"
    },
    conflict: false,
    ambiguous: false
  })
}));

describe("POST /api/member/absence Event Scoping (B07-F07)", () => {
  beforeEach(() => {
    mockUpsert.mockClear();
    mockEventsSelect.mockReset();
    mockMembersSelect.mockReset();
  });

  it("updates only matching event when specific eventName is provided, avoiding cross-event overwrite", async () => {
    const { POST } = await import("@/app/api/member/absence/route");

    mockEventsSelect.mockResolvedValue({
      data: [
        { id: "ev-gl-1", name: "Guild League Match 1", starts_at: "2026-11-03T12:00:00Z" },
        { id: "ev-gl-2", name: "Guild League Match 2", starts_at: "2026-11-03T12:30:00Z" }
      ],
      error: null
    });

    const req = new NextRequest("http://localhost:3000/api/member/absence", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dates: ["2026-11-03"],
        status: "EXCUSED",
        reason: "Late from work, can only make Match 2",
        eventName: "Guild League Match 1"
      })
    });

    const res = await POST(req);
    const data = await res.json();

    expect(res.status).toBe(200);
    expect(data.success).toBe(true);

    // Only 1 event (Match 1) should be upserted, NOT Match 2
    expect(mockUpsert).toHaveBeenCalledTimes(1);
    expect(mockUpsert).toHaveBeenCalledWith(
      expect.objectContaining({
        event_id: "ev-gl-1",
        member_id: "mem-uuid-1",
        status: "Excused"
      }),
      { onConflict: "event_id,member_id" }
    );
  });

  it("updates all events on target date when eventName is ALL", async () => {
    const { POST } = await import("@/app/api/member/absence/route");

    mockEventsSelect.mockResolvedValue({
      data: [
        { id: "ev-gl-1", name: "Guild League Match 1", starts_at: "2026-11-03T12:00:00Z" },
        { id: "ev-gl-2", name: "Guild League Match 2", starts_at: "2026-11-03T12:30:00Z" }
      ],
      error: null
    });

    const req = new NextRequest("http://localhost:3000/api/member/absence", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dates: ["2026-11-03"],
        status: "EXCUSED",
        reason: "Out of town all evening",
        eventName: "ALL"
      })
    });

    const res = await POST(req);
    const data = await res.json();

    expect(res.status).toBe(200);
    expect(data.success).toBe(true);

    // Both Match 1 and Match 2 should be upserted
    expect(mockUpsert).toHaveBeenCalledTimes(2);
    expect(mockUpsert).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({ event_id: "ev-gl-1", member_id: "mem-uuid-1" }),
      { onConflict: "event_id,member_id" }
    );
    expect(mockUpsert).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ event_id: "ev-gl-2", member_id: "mem-uuid-1" }),
      { onConflict: "event_id,member_id" }
    );
  });
});
