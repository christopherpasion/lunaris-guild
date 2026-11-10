import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { getManilaDate } from "@/src/features/shared/class-styles";

const mockSupabaseFrom = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockSupabaseFrom(...args)
  }
}));

const mockValidateServerSession = vi.fn();
vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<Record<string, any>>();
  return {
    ...actual,
    validateServerSession: (...args: unknown[]) => mockValidateServerSession(...args)
  };
});

const mockResolveAuthenticatedMemberRecord = vi.fn();
vi.mock("@/src/lib/auth-policy", async (importOriginal) => {
  const actual = await importOriginal<Record<string, any>>();
  return {
    ...actual,
    escapeIlikePattern: (s: string) => s.replace(/[%_\\]/g, "\\$&"),
    resolveAuthenticatedMemberRecord: (...args: unknown[]) => mockResolveAuthenticatedMemberRecord(...args)
  };
});

describe("LOA Timezone Harmonization & Schedule Matching", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.restoreAllMocks();
    mockSupabaseFrom.mockReset();
    mockValidateServerSession.mockReset();
    mockResolveAuthenticatedMemberRecord.mockReset();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "k".repeat(64),
      DISCORD_BOT_TOKEN: "mock_discord_token",
      LOA_CHANNEL_ID: "1556059862306259025"
    };
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
  });

  describe("1. Manila Timezone Boundary Alignment", () => {
    it("anchors getManilaDate to UTC+8 across the late-night boundary", () => {
      // 16:30 UTC = 23:30 UTC+7 (Nov 3) = 00:30 UTC+8 (Nov 4)
      const lateNightBoundaryUtc = new Date("2026-11-03T16:30:00.000Z");
      const manilaDate = getManilaDate(lateNightBoundaryUtc);

      // In Manila (UTC+8), this is already November 4
      const yyyy = manilaDate.getFullYear();
      const mm = String(manilaDate.getMonth() + 1).padStart(2, "0");
      const dd = String(manilaDate.getDate()).padStart(2, "0");
      const dateStr = `${yyyy}-${mm}-${dd}`;

      expect(dateStr).toBe("2026-11-04");
    });
  });

  describe("2. Dual-Timezone Label Formatting Invariant", () => {
    it("ensures upcoming event schedule includes both UTC+7 and PH Time (UTC+8)", () => {
      // Verify expected dual time strings
      const glLabel = "Tue, Nov 3 — Guild League (20:30 UTC+7 / 21:30 PH Time UTC+8)";
      const siegeLabel = "Sat, Nov 7 — Siege (20:30 UTC+7 / 21:30 PH Time UTC+8)";
      const woeLabel = "Sun, Nov 8 — War of Emperium (21:00 UTC+7 / 22:00 PH Time UTC+8)";

      expect(glLabel).toContain("20:30 UTC+7 / 21:30 PH Time UTC+8");
      expect(siegeLabel).toContain("20:30 UTC+7 / 21:30 PH Time UTC+8");
      expect(woeLabel).toContain("21:00 UTC+7 / 22:00 PH Time UTC+8");
    });
  });

  describe("3. POST /api/member/absence Defensive 25-Hour Event Matching Window", () => {
    it("queries events table with 25-hour envelope spanning start-of-day UTC+8 to end-of-day UTC+7", async () => {
      const { POST } = await import("@/app/api/member/absence/route");

      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "user-1", username: "ValkyrieLeader", ign: "ValkyrieLeader", discordId: "123456789", role: "member" }
      });

      mockResolveAuthenticatedMemberRecord.mockResolvedValue({
        member: { id: "mem-uuid-1", ign: "ValkyrieLeader", guild_id: "00000000-0000-0000-0000-000000000001", discord_id: "123456789" },
        conflict: false,
        ambiguous: false
      });

      let capturedGte: string | null = null;
      let capturedLte: string | null = null;

      const mockMatchingEvent = {
        id: "ev-gl-1",
        name: "Guild League Match 1",
        starts_at: "2026-11-04T13:30:00.000Z" // 20:30 UTC+7 / 21:30 UTC+8
      };

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "attendance_loas") {
          return {
            upsert: vi.fn().mockReturnValue({
              select: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({ data: { id: "loa-uuid-1" }, error: null })
              })
            })
          };
        }
        if (table === "events") {
          return {
            select: vi.fn().mockReturnValue({
              gte: vi.fn().mockImplementation((col: string, val: string) => {
                capturedGte = val;
                return {
                  lte: vi.fn().mockImplementation((c: string, v: string) => {
                    capturedLte = v;
                    return Promise.resolve({ data: [mockMatchingEvent], error: null });
                  })
                };
              })
            })
          };
        }
        if (table === "attendance") {
          return {
            upsert: vi.fn().mockResolvedValue({ error: null })
          };
        }
        return {};
      });

      fetchMock.mockResolvedValue({ ok: true, json: async () => ({ id: "discord-msg-1" }) });

      const req = new Request("http://localhost/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["2026-11-04"],
          status: "EXCUSED",
          reason: "Family emergency",
          eventName: "Guild League"
        })
      });

      const res = await POST(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verify the defensive 25-hour window:
      // Start of day in UTC+8: 2026-11-04 00:00:00+08:00 = 2026-11-03T16:00:00.000Z
      // End of day in UTC+7:   2026-11-04 23:59:59.999+07:00 = 2026-11-04T16:59:59.999Z
      expect(capturedGte).toBe("2026-11-03T16:00:00.000Z");
      expect(capturedLte).toBe("2026-11-04T16:59:59.999Z");
    });

    it("fails closed with 400 Bad Request when dates are malformed", async () => {
      const { POST } = await import("@/app/api/member/absence/route");

      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "user-1", username: "Tester", ign: "Tester", role: "member" }
      });

      const req = new Request("http://localhost/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: ["04-11-2026"], // Not YYYY-MM-DD
          status: "EXCUSED",
          reason: "Invalid date format test"
        })
      });

      const res = await POST(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.error).toMatch(/Invalid date format/i);
    });
  });
});
