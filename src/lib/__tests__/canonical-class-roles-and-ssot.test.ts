import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { CANONICAL_CLASS_NAMES, getClassRole, getClassBuildType, normalizeSavedClassName, type ClassName } from "@/src/lib/class-names";

const mockSupabaseFrom = vi.fn();
const mockSupabaseRpc = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockSupabaseFrom(...args),
    rpc: (...args: unknown[]) => mockSupabaseRpc(...args),
  },
  supabaseAdmin: {
    from: (...args: unknown[]) => mockSupabaseFrom(...args),
    rpc: (...args: unknown[]) => mockSupabaseRpc(...args),
  }
}));

const mockValidateServerSession = vi.fn();
vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<Record<string, any>>();
  return {
    ...actual,
    validateServerSession: (...args: unknown[]) => mockValidateServerSession(...args),
  };
});

describe("Canonical Class Roles & Single Source of Truth (SSOT)", () => {
  const ORIGINAL_ENV = { ...process.env };

  beforeEach(() => {
    vi.restoreAllMocks();
    mockSupabaseFrom.mockReset();
    mockSupabaseRpc.mockReset();
    mockValidateServerSession.mockReset();
    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "k".repeat(64),
      DISCORD_BOT_TOKEN: "mock_token",
      GUILD_ID: "1313387745241989181"
    };
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
  });

  describe("1. Pure Function Role Mapping (getClassRole)", () => {
    it("canonical class list contains all 15 expected classes", () => {
      expect(CANONICAL_CLASS_NAMES).toHaveLength(15);
      expect(CANONICAL_CLASS_NAMES).toContain("Professor");
      expect(CANONICAL_CLASS_NAMES).toContain("Bard");
      expect(CANONICAL_CLASS_NAMES).toContain("Dancer");
      expect(CANONICAL_CLASS_NAMES).toContain("High Priest");
      expect(CANONICAL_CLASS_NAMES).toContain("Lord Knight");
      expect(CANONICAL_CLASS_NAMES).toContain("Paladin");
      expect(CANONICAL_CLASS_NAMES).toContain("Whitesmith");
      expect(CANONICAL_CLASS_NAMES).toContain("Sniper");
      expect(CANONICAL_CLASS_NAMES).toContain("High Wizard");
      expect(CANONICAL_CLASS_NAMES).toContain("Assassin X");
      expect(CANONICAL_CLASS_NAMES).toContain("Champion");
      expect(CANONICAL_CLASS_NAMES).toContain("Creator");
      expect(CANONICAL_CLASS_NAMES).toContain("Stalker");
      expect(CANONICAL_CLASS_NAMES).toContain("Rebel");
      expect(CANONICAL_CLASS_NAMES).toContain("Druid");
    });

    it("maps Support classes accurately including Professor, Bard, Dancer, Paladin, Lord Knight, and Whitesmith", () => {
      expect(getClassRole("Professor")).toBe("Support");
      expect(getClassRole("Bard")).toBe("Support");
      expect(getClassRole("Dancer")).toBe("Support");
      expect(getClassRole("Lord Knight")).toBe("Support");
      expect(getClassRole("Paladin")).toBe("Support");
      expect(getClassRole("Whitesmith")).toBe("Support");
    });

    it("maps Healer class accurately", () => {
      expect(getClassRole("High Priest")).toBe("Healer");
    });

    it("maps DPS classes accurately", () => {
      expect(getClassRole("Sniper")).toBe("DPS");
      expect(getClassRole("High Wizard")).toBe("DPS");
      expect(getClassRole("Assassin X")).toBe("DPS");
      expect(getClassRole("Champion")).toBe("DPS");
      expect(getClassRole("Creator")).toBe("DPS");
      expect(getClassRole("Stalker")).toBe("DPS");
      expect(getClassRole("Rebel")).toBe("DPS");
      expect(getClassRole("Druid")).toBe("DPS");
    });

    it("normalizes legacy class aliases", () => {
      expect(normalizeSavedClassName("Clown")).toBe("Bard");
      expect(normalizeSavedClassName("clown")).toBe("Bard");
      expect(normalizeSavedClassName("Gypsy")).toBe("Dancer");
      expect(normalizeSavedClassName("Scholar")).toBe("Professor");
      expect(normalizeSavedClassName("Knight")).toBe("Lord Knight");
      expect(normalizeSavedClassName("Hunter")).toBe("Sniper");
    });
  });

  describe("2. Member Job Change Route (/api/member/job-change)", () => {
    it("assigns Support role when switching to Professor via ult auto-approval", async () => {
      const { POST } = await import("@/app/api/member/job-change/route");

      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "user-1", username: "ProfTest", ign: "ProfTest", role: "member", discordId: "123456" }
      });

      const memberRecord = {
        id: "mem-uuid-1",
        ign: "ProfTest",
        main_class: "Sniper",
        discord_id: "123456"
      };

      const updatePayloadCapture: Record<string, any>[] = [];

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({ data: memberRecord, error: null })
              }),
              ilike: vi.fn().mockReturnValue({
                limit: vi.fn().mockReturnValue({
                  maybeSingle: vi.fn().mockResolvedValue({ data: memberRecord, error: null })
                })
              })
            }),
            update: vi.fn().mockImplementation((payload) => {
              updatePayloadCapture.push(payload);
              return {
                eq: vi.fn().mockResolvedValue({ data: [payload], error: null })
              };
            })
          };
        }
        if (table === "job_change_requests") {
          return {
            insert: vi.fn().mockResolvedValue({ data: [], error: null })
          };
        }
        return {};
      });

      const req = new Request("http://localhost/api/member/job-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          requestedClass: "Professor",
          reason: "Switching to Dispel for Guild League ult skill"
        })
      });

      const res = await POST(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(updatePayloadCapture.length).toBeGreaterThan(0);
      expect(updatePayloadCapture[0].main_class).toBe("Professor");
      expect(updatePayloadCapture[0].role).toBe("Support");
    });

    it("rejects invalid/non-canonical class with 400 Bad Request", async () => {
      const { POST } = await import("@/app/api/member/job-change/route");

      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "user-1", username: "FakeClassTest", ign: "FakeClassTest", role: "member" }
      });

      const req = new Request("http://localhost/api/member/job-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          requestedClass: "Super Novice",
          reason: "Need novel build"
        })
      });

      const res = await POST(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.error).toMatch(/Invalid Ragnarok Job Class specified/i);
    });
  });

  describe("3. Admin Job Change Approval Route (/api/admin/job-change)", () => {
    it("assigns Support role when officer approves a Bard class change request", async () => {
      const { POST } = await import("@/app/api/admin/job-change/route");

      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "admin-1", username: "OfficerMeowi", ign: "OfficerMeowi", role: "admin" }
      });

      const jobReqRecord = {
        id: "req-123",
        status: "pending",
        ign: "BardPlayer",
        requested_class: "Bard",
        discord_id: "789012"
      };

      const memberUpdatePayloadCapture: Record<string, any>[] = [];

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "job_change_requests") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({ data: jobReqRecord, error: null })
              })
            }),
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                eq: vi.fn().mockReturnValue({
                  select: vi.fn().mockResolvedValue({ data: [{ id: "req-123" }], error: null })
                })
              })
            })
          };
        }
        if (table === "members") {
          return {
            update: vi.fn().mockImplementation((payload) => {
              memberUpdatePayloadCapture.push(payload);
              return {
                eq: vi.fn().mockResolvedValue({ data: [payload], error: null }),
                ilike: vi.fn().mockResolvedValue({ data: [payload], error: null })
              };
            })
          };
        }
        return {};
      });

      const req = new Request("http://localhost/api/admin/job-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          requestId: "req-123",
          action: "approve"
        })
      });

      const res = await POST(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(memberUpdatePayloadCapture.length).toBeGreaterThan(0);
      expect(memberUpdatePayloadCapture[0].main_class).toBe("Bard");
      expect(memberUpdatePayloadCapture[0].role).toBe("Support");
      expect(memberUpdatePayloadCapture[0].build_type).toBe("");
    });
  });

  describe("4. Admin Member Profile Update Route (/api/admin/member/update)", () => {
    it("passes Support role to update_member_atomic when officer changes class to Dancer", async () => {
      const { POST } = await import("@/app/api/admin/member/update/route");

      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "admin-1", username: "OfficerMeowi", ign: "OfficerMeowi", role: "admin" }
      });

      const existingMember = {
        id: "44444444-4444-4444-4444-444444444444",
        ign: "DancerPlayer",
        main_class: "Sniper",
        role: "DPS",
        status: "Active",
        guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
      };

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "members") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({ data: existingMember, error: null })
              })
            })
          };
        }
        return {};
      });

      let capturedRpcArgs: Record<string, any> | null = null;
      mockSupabaseRpc.mockImplementation((fnName: string, args: Record<string, any>) => {
        if (fnName === "update_member_atomic") {
          capturedRpcArgs = args;
          return Promise.resolve({
            data: {
              success: true,
              member: { ...existingMember, main_class: "Dancer", role: args.p_role }
            },
            error: null
          });
        }
        return Promise.resolve({ data: null, error: null });
      });

      const req = new Request("http://localhost/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: existingMember.id,
          mainClass: "Dancer"
        })
      });

      const res = await POST(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(capturedRpcArgs).not.toBeNull();
      expect(capturedRpcArgs!.p_main_class).toBe("Dancer");
      expect(capturedRpcArgs!.p_role).toBe("Support");
    });
  });
});
