import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { POST as updateMemberStats } from "@/app/api/member/stats/route";
import { POST as scanMemberStats } from "@/app/api/member/stats/scan/route";
import { GET as getMemberProof, POST as createSignedUploadUrlEndpoint, DELETE as deleteMemberProof, PATCH as reviewMemberProof } from "@/app/api/member/stats/proof/route";
import { POST as scheduledStorageRetentionEndpoint } from "@/app/api/admin/maintenance/storage-retention/route";
import { runStorageRetentionLifecycle, deleteTemporaryUploads } from "@/src/lib/storage-lifecycle";
import { validateServerSession } from "@/src/lib/auth";
import { resolveAuthenticatedMemberRecord } from "@/src/lib/auth-policy";
import { normalizeMemberRow } from "@/src/lib/members";
import { supabase, supabaseAdmin } from "@/src/lib/supabase";
import fs from "fs";
import path from "path";

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth")>();
  return {
    ...actual,
    validateServerSession: vi.fn(),
    isAtLeastAdmin: (role: unknown) => role === "admin" || role === "superadmin" || role === "godadmin"
  };
});

vi.mock("@/src/lib/auth-policy", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth-policy")>();
  return {
    ...actual,
    resolveAuthenticatedMemberRecord: vi.fn()
  };
});

vi.mock("@/src/lib/supabase", () => {
  const mockFrom = vi.fn();
  const mockStorageFrom = vi.fn().mockReturnValue({
    upload: vi.fn().mockResolvedValue({ data: { path: "proofs/test.jpg" }, error: null }),
    getPublicUrl: vi.fn().mockReturnValue({ data: { publicUrl: "https://storage.lunaris-guild.test/gear-screenshots/proofs/test.jpg" } }),
    createSignedUrl: vi.fn().mockResolvedValue({ data: { signedUrl: "https://storage.lunaris-guild.test/signed/proofs/test.jpg" }, error: null }),
    createSignedUploadUrl: vi.fn().mockImplementation((filePath: string) =>
      Promise.resolve({
        data: {
          signedUrl: `https://storage.lunaris-guild.test/upload/sign/${filePath}?token=test-tok`,
          path: filePath,
          token: "test-tok"
        },
        error: null
      })
    ),
    download: vi.fn().mockImplementation((_filePath: string) =>
      Promise.resolve({
        data: new Blob([Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46])], { type: "image/jpeg" }),
        error: null
      })
    )
  });
  return {
    supabase: {
      from: mockFrom,
      storage: {
        from: mockStorageFrom
      }
    },
    supabaseAdmin: {
      from: mockFrom,
      storage: {
        from: mockStorageFrom
      }
    }
  };
});

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(true)
}));

vi.mock("@/src/lib/rate-limit", () => ({
  enforceAuthRateLimit: vi.fn().mockResolvedValue({ ok: true }),
  resolveRateLimitClientSource: vi.fn().mockReturnValue({ sourceId: "test-client-ip" }),
  buildRateLimitFailureResponse: vi.fn()
}));

describe("Member Stats Proof & Scanner Robustness (TASK-STATS-PROOF-FIX)", () => {
  const mockSupabase = supabase as any;

  let mockStorageInstance: any;

  beforeEach(() => {
    vi.clearAllMocks();
    process.env.ENABLE_STORAGE_RETENTION_DELETION = "true";
    mockSupabase.from = vi.fn();
    mockStorageInstance = {
      upload: vi.fn().mockResolvedValue({ data: { path: "proofs/test.jpg" }, error: null }),
      getPublicUrl: vi.fn().mockReturnValue({ data: { publicUrl: "https://storage.lunaris-guild.test/gear-screenshots/proofs/test.jpg" } }),
      createSignedUrl: vi.fn().mockResolvedValue({ data: { signedUrl: "https://storage.lunaris-guild.test/signed/proofs/test.jpg" }, error: null }),
      createSignedUploadUrl: vi.fn().mockImplementation((filePath: string) =>
        Promise.resolve({
          data: {
            signedUrl: `https://storage.lunaris-guild.test/upload/sign/${filePath}?token=test-tok`,
            path: filePath,
            token: "test-tok"
          },
          error: null
        })
      ),
      download: vi.fn().mockImplementation((_filePath: string) =>
        Promise.resolve({
          data: new Blob([Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46])], { type: "image/jpeg" }),
          error: null
        })
      ),
      list: vi.fn().mockResolvedValue({ data: [], error: null }),
      remove: vi.fn().mockResolvedValue({ data: [], error: null })
    };
    mockSupabase.storage = {
      from: vi.fn().mockReturnValue(mockStorageInstance)
    };
    if (supabaseAdmin) {
      (supabaseAdmin as any).from = mockSupabase.from;
      (supabaseAdmin as any).storage = mockSupabase.storage;
    }
  });

  afterEach(() => {
    delete process.env.GEMINI_API_KEY;
    delete process.env.GEMINI_API_KEYS;
    delete process.env.GEMINI_API_KEY_FALLBACK;
  });

  describe("1. Scanner Service Configuration & Fallback", () => {
    it("returns 503 with exact error when Gemini API keys are missing", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "guild_member", discordName: "Member#0001", ign: "MemberOne", discordId: "111", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
          knownClass: "Bard"
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(503);
      expect(json.success).toBe(false);
      expect(json.error).toBe("Scanner service is not configured. Please enter your stats manually.");
    });

    it("returns 400 when screenshot image is omitted", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "guild_member", discordName: "Member#0001", ign: "MemberOne", discordId: "111", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({})
      });

      const res = await scanMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toBe("No screenshot image provided.");
    });
  });

  describe("2. Valid Manual Statistics & Screenshot Proof Submission", () => {
    it("allows ordinary guild member to submit manual stats with screenshot proof (reproducing operator scenario)", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "t0pgunner", discordName: "t0pGunner#0001", ign: "t0pGunner", discordId: "999", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-t0pgunner-uuid", ign: "t0pGunner", build_type: "Bard Support", discord_id: "999" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { stats: { hp: 160000, gearRating: 68000, patk: 3500 }, captured_at: "2026-11-01T10:00:00Z" },
          error: null
        })
      };

      let insertedPayload: any = null;
      const insertStatQuery = {
        insert: vi.fn().mockImplementation((payload) => {
          insertedPayload = payload;
          return Promise.resolve({ data: null, error: null });
        })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      // Valid JPEG header: /9j/4AAQSkZJRg==
      const validJpegBase64 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "A".repeat(5000);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: 174855,
            gearRating: 74228,
            patk: 3992,
            matk: 999,
            defense: 1081,
            magicDefense: 549
          },
          screenshotUrl: validJpegBase64,
          buildType: "Bard Support",
          hasUltimate: false,
          hasHydra: false,
          hasSkelWorker: false
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.stats.hp).toBe(174855);
      expect(json.stats.gearRating).toBe(74228);
      expect(json.stats.patk).toBe(3992);
      expect(json.stats.matk).toBe(999);
      expect(json.stats.defense).toBe(1081);
      expect(json.stats.magicDefense).toBe(549);

      // Verifies durable private storage path is persisted, NOT the enormous raw base64 data URL
      expect(insertedPayload).toBeDefined();
      expect(insertedPayload.member_id).toBe("mem-t0pgunner-uuid");
      expect(insertedPayload.screenshot_url).toMatch(/^proofs\/mem-t0pgunner-uuid\//);
      expect(insertedPayload.screenshot_url).not.toContain("data:image");
      expect(insertedPayload.source).toBe("member_proof");

      // Verifies public.members is updated directly for trusted member submissions
      expect(mockSupabase.from).toHaveBeenCalledWith("members");
    });

    it("parses formatted numeric strings, percentages, and commas correctly", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-player-uuid", ign: "Player", build_type: "DPS", discord_id: "111" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      const insertStatQuery = {
        insert: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: "185,780",
            gearRating: "68,366",
            physicalAttackPercent: "+46.34%",
            physicalDamageBonus: "53.13%",
            enhancement_weapon_main: 63,
            enhancement_weapon_offhand: 0
          }
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.stats.hp).toBe(185780);
      expect(json.stats.gearRating).toBe(68366);
      expect(json.stats.physicalAttackPercent).toBe(46.34);
      expect(json.stats.physicalDamageBonus).toBe(53.13);
      expect(json.stats.enhancement_weapon).toBe("63");
    });
  });

  describe("3. Security & Cross-Member Authorization Integrity", () => {
    it("rejects non-admin member attempting to mutate another member's statistics with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "regular_user", discordName: "regular#0001", ign: "RegularUser", discordId: "111", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "victim-member-uuid", // Different member ID!
          stats: { hp: 50000 }
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Only administrators can update member statistics by memberId");
    });

    it("allows Admin to update any member's stats by memberId", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-admin", username: "admin_user", discordName: "admin#0001", ign: "AdminUser", discordId: "000", role: "admin" }
      });

      const findMemberQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: { id: "target-member-uuid", ign: "TargetMember", build_type: "ADL", discord_id: "555" },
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

      const insertStatQuery = {
        insert: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(findMemberQuery)
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "target-member-uuid",
          stats: { hp: 99000 }
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.stats.hp).toBe(99000);
    });

    it("returns 401 when user session is missing or unauthenticated", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 401,
        code: "unauthenticated",
        error: "Sign in to continue."
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stats: { hp: 50000 } })
      });

      const res = await updateMemberStats(req);
      expect(res.status).toBe(401);
    });
  });

  describe("4. Field-Specific Validation & Sanitization", () => {
    it("returns specific field error when screenshotUrl exceeds size limits", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      const hugeScreenshot = "data:image/jpeg;base64," + "A".repeat(16 * 1024 * 1024);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrl: hugeScreenshot
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toBe("screenshotUrl exceeds the maximum allowed size of 15MB.");
    });

    it("returns specific field error when screenshotUrl is neither an HTTP URL nor image data URL", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrl: "javascript:alert(1)"
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("screenshotUrl must be a valid HTTP(S) URL or base64 image data URL");
    });

    it("returns specific field error when a stat field contains a nested object", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: { nested: 12345 }
          }
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Invalid value for stat field 'hp'");
    });

    it("ignores server-managed metadata fields like screenshot_urls in scalar stat validation and preserves previous proofs", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-player-uuid", ign: "Player", build_type: "DPS", discord_id: "111" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({
          data: {
            stats: { hp: 100000, screenshot_urls: ["proofs/mem-player-uuid/old-proof.png"] },
            source: "member_portal",
            captured_at: new Date().toISOString()
          },
          error: null
        })
      };

      const insertStatQuery = {
        insert: vi.fn().mockReturnThis(),
        select: vi.fn().mockReturnThis(),
        single: vi.fn().mockResolvedValueOnce({ data: { id: "stat-123" }, error: null })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        select: vi.fn().mockReturnThis(),
        single: vi.fn().mockResolvedValueOnce({ data: { id: "mem-player-uuid" }, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: 120000,
            screenshot_urls: ["proofs/mem-player-uuid/old-proof.png"]
          },
          hasUltimate: true,
          hasHydra: true
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertStatQuery.insert).toHaveBeenCalledWith(
        expect.objectContaining({
          stats: expect.objectContaining({
            screenshot_urls: ["proofs/mem-player-uuid/old-proof.png"]
          })
        })
      );
    });

    it("returns specific numeric error when number format is malformed", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-player-uuid", ign: "Player", build_type: "DPS", discord_id: "111" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(prevStatQuery);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: "12,34,56" // Malformed comma grouping
          }
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("hp contains an invalid number format");
    });

    it("rejects screenshot payload when image file signature does not match declared MIME type", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      // Declared as image/jpeg, but payload starts with plaintext "NOT_A_JPEG_FILE"
      const fakeScreenshot = "data:image/jpeg;base64," + Buffer.from("NOT_A_JPEG_FILE_CONTENT").toString("base64");

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrl: fakeScreenshot
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Invalid screenshot file signature");
    });

    it("fails closed with 503 when durable storage upload fails without persisting raw base64", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "player", discordName: "player#0001", ign: "Player", discordId: "111", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-player-uuid", ign: "Player", build_type: "DPS", discord_id: "111" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(prevStatQuery);

      // Mock storage upload failure (e.g. Bucket not found)
      mockSupabase.storage.from.mockReturnValueOnce({
        upload: vi.fn().mockResolvedValueOnce({ data: null, error: { message: "Bucket not found" } }),
        getPublicUrl: vi.fn()
      });

      const validJpeg = "data:image/jpeg;base64,/9j/4AAQSkZJRg==";

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrl: validJpeg
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(503);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Durable screenshot storage failed");
    });
  });

  describe("5. Private Storage & Secure Proof Retrieval (/api/member/stats/proof)", () => {
    it("allows Admin to access any member's proof screenshot and returns signed URL", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-admin", username: "admin", discordName: "admin#0001", ign: "Admin", discordId: "000", role: "admin" }
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof?path=proofs/mem-target/test.jpg", {
        method: "GET",
        headers: { Accept: "application/json" }
      });

      const res = await getMemberProof(req);
      const json = await res.json();
      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.signedUrl).toContain("https://storage.lunaris-guild.test/signed/proofs/test.jpg");
    });

    it("allows ordinary member to retrieve signed URL for their own proof screenshot", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-member", username: "member", discordName: "member#0001", ign: "Member", discordId: "111", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-own-uuid", ign: "Member", build_type: "DPS", discord_id: "111" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof?path=proofs/mem-own-uuid/screenshot.jpg", {
        method: "GET",
        headers: { Accept: "application/json" }
      });

      const res = await getMemberProof(req);
      const json = await res.json();
      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.signedUrl).toBeDefined();
    });

    it("rejects non-admin attempting to retrieve another member's screenshot proof with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-member", username: "member", discordName: "member#0001", ign: "Member", discordId: "111", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-own-uuid", ign: "Member", build_type: "DPS", discord_id: "111" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      // Target path belongs to a victim member
      const req = new Request("http://localhost:3000/api/member/stats/proof?path=proofs/victim-uuid/screenshot.jpg", {
        method: "GET"
      });

      const res = await getMemberProof(req);
      expect(res.status).toBe(403);
      const json = await res.json();
      expect(json.error).toContain("Access Denied: You may only view your own screenshot proof");
    });

    it("rejects path traversal attempts with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-admin", username: "admin", discordName: "admin#0001", ign: "Admin", discordId: "000", role: "admin" }
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof?path=../etc/passwd", {
        method: "GET"
      });

      const res = await getMemberProof(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.error).toContain("Invalid path parameter");
    });
  });

  describe("6. Multi-Screenshot Support & Durable Storage Persistence", () => {
    it("allows uploading multiple screenshots in a single proof, persists each to storage, and links all paths", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "multishot", discordName: "multi#0001", ign: "MultiShot", discordId: "777", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-multi-uuid", ign: "MultiShot", build_type: "Hunter", discord_id: "777" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      let insertedRow: any = null;
      const insertStatQuery = {
        insert: vi.fn().mockImplementation((payload) => {
          insertedRow = payload;
          return Promise.resolve({ data: null, error: null });
        })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      const shot1 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "B".repeat(2000);
      const shot2 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "C".repeat(2000);
      const shot3 = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==";

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: 195000,
            gearRating: 82500,
            physicalDamageBonus: 6.90,
            magicDamageBonus: 60.30
          },
          screenshotUrls: [shot1, shot2, shot3],
          buildType: "ADL Sniper"
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.stats.physicalDamageBonus).toBe(6.9);
      expect(json.stats.magicDamageBonus).toBe(60.3);

      expect(mockStorageInstance.upload).toHaveBeenCalledTimes(3);
      expect(insertedRow).toBeDefined();
      expect(insertedRow.member_id).toBe("mem-multi-uuid");
      expect(insertedRow.screenshot_url).toMatch(/^proofs\/mem-multi-uuid\//);
      expect(insertedRow.stats.screenshot_urls).toBeDefined();
      expect(insertedRow.stats.screenshot_urls).toHaveLength(3);
      insertedRow.stats.screenshot_urls.forEach((p: string) => {
        expect(p).toMatch(/^proofs\/mem-multi-uuid\//);
      });
    });

    it("cleans up previously uploaded storage files when a later image upload fails", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "multishot", discordName: "multi#0001", ign: "MultiShot", discordId: "777", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-multi-uuid", ign: "MultiShot", build_type: "Hunter", discord_id: "777" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(prevStatQuery);

      const mockRemove = vi.fn().mockResolvedValue({ data: null, error: null });
      mockSupabase.storage.from = vi.fn().mockReturnValue({
        upload: vi
          .fn()
          .mockResolvedValueOnce({ data: { path: "proofs/mem-multi-uuid/1.jpg" }, error: null })
          .mockResolvedValueOnce({ data: null, error: { message: "Disk full" } }),
        remove: mockRemove
      });

      const shot1 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "B".repeat(2000);
      const shot2 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "C".repeat(2000);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrls: [shot1, shot2]
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(503);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Durable screenshot storage failed");
      expect(mockRemove).toHaveBeenCalledWith([expect.stringMatching(/^proofs\/mem-multi-uuid\//)]);
    });

    it("purges newly uploaded storage files if database insertion fails, preventing orphaned uploads", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "multishot", discordName: "multi#0001", ign: "MultiShot", discordId: "777", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-multi-uuid", ign: "MultiShot", build_type: "Hunter", discord_id: "777" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      // Mock database insert failure
      const insertStatQuery = {
        insert: vi.fn().mockResolvedValue({ data: null, error: { message: "Database write failed: connection lost" } })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      const mockRemove = vi.fn().mockResolvedValue({ data: null, error: null });
      mockSupabase.storage.from = vi.fn().mockReturnValue({
        upload: vi
          .fn()
          .mockResolvedValueOnce({ data: { path: "proofs/mem-multi-uuid/1.jpg" }, error: null })
          .mockResolvedValueOnce({ data: { path: "proofs/mem-multi-uuid/2.jpg" }, error: null }),
        remove: mockRemove
      });

      const shot1 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "B".repeat(2000);
      const shot2 = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/" + "C".repeat(2000);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrls: [shot1, shot2]
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(500);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Database write failed");

      // Verifies storage.remove was called to purge newly uploaded files
      expect(mockRemove).toHaveBeenCalled();
      const removedFiles = mockRemove.mock.calls[0][0];
      expect(removedFiles).toHaveLength(2);
      expect(removedFiles[0]).toMatch(/^proofs\/mem-multi-uuid\//);
      expect(removedFiles[1]).toMatch(/^proofs\/mem-multi-uuid\//);
    });

    it("rejects non-admin member attempting to attach another member's stored private proof path with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "multishot", discordName: "multi#0001", ign: "MultiShot", discordId: "777", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-own-uuid", ign: "MultiShot", build_type: "Hunter", discord_id: "777" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(prevStatQuery);

      // Target path belongs to a victim member
      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrls: ["proofs/victim-uuid/secret-stats.jpg"]
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Access Denied: You cannot attach screenshot proofs belonging to another member");
    });
  });

  describe("7. Exact OCR Mapping & Disambiguation (/api/member/stats/scan)", () => {
    it("correctly maps PDMG Bonus 6.90% and MDMG Bonus 60.30% to their exact respective fields without confusing other damage attributes", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "scanuser", discordName: "scan#0001", ign: "ScanUser", discordId: "123", role: "member" }
      });

      const mockGeminiJson = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    gear_rating: 64500,
                    hp: 175000,
                    base_atk: 4200,
                    base_matk: 1200,
                    def: 1100,
                    mdef: 600,
                    pdmg_bonus: "6.90%",
                    mdmg_bonus: "60.30%",
                    pdmg_reduction: "12.50%",
                    mdmg_reduction: "15.00%",
                    atk_percent: "45.00%",
                    matk_percent: "12.00%",
                    demi_human_dmg: "8.50%",
                    medium_dmg: "10.00%",
                    enhancement_weapon_main: 65,
                    enhancement_weapon_offhand: 0
                  })
                }
              ]
            }
          }
        ]
      };

      const originalFetch = global.fetch;
      global.fetch = vi.fn().mockResolvedValueOnce({
        ok: true,
        json: vi.fn().mockResolvedValueOnce(mockGeminiJson)
      } as any);

      try {
        const req = new Request("http://localhost:3000/api/member/stats/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            image: "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
            knownClass: "Sniper"
          })
        });

        const res = await scanMemberStats(req);
        const json = await res.json();

        expect(res.status).toBe(200);
        expect(json.success).toBe(true);

        // AREA 1 Verification: Exact OCR Mapping
        expect(json.stats.physicalDamageBonus).toBe(6.9);
        expect(json.stats.magicDamageBonus).toBe(60.3);
        expect(json.stats.pdmg_bonus).toBe(6.9);
        expect(json.stats.mdmg_bonus).toBe(60.3);

        // Ensure defensive reductions and attack percentages are NOT confused with damage bonuses
        expect(json.stats.physicalDamageReduction).toBe(12.5);
        expect(json.stats.magicDamageReduction).toBe(15);
        expect(json.stats.physicalAttackPercent).toBe(45);
        expect(json.stats.magicAttackPercent).toBe(12);

        expect(json.stats.gearRating).toBe(64500);
        expect(json.stats.hp).toBe(175000);
      } finally {
        global.fetch = originalFetch;
      }
    });

    it("supports multi-image batch scan via images array", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "scanuser", discordName: "scan#0001", ign: "ScanUser", discordId: "123", role: "member" }
      });

      const mockGeminiJson = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    gear_rating: 72000,
                    hp: 200000,
                    pdmg_bonus: 6.90,
                    mdmg_bonus: 60.30
                  })
                }
              ]
            }
          }
        ]
      };

      let capturedPayload: any = null;
      const originalFetch = global.fetch;
      global.fetch = vi.fn().mockImplementation((_url, opts) => {
        capturedPayload = JSON.parse(opts.body);
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(mockGeminiJson)
        });
      });

      try {
        const req = new Request("http://localhost:3000/api/member/stats/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            images: [
              "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
              "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
            ],
            knownClass: "Sniper"
          })
        });

        const res = await scanMemberStats(req);
        const json = await res.json();

        expect(res.status).toBe(200);
        expect(json.success).toBe(true);
        expect(json.stats.gearRating).toBe(72000);
        expect(json.stats.physicalDamageBonus).toBe(6.9);
        expect(json.stats.magicDamageBonus).toBe(60.3);

        // Verifies both images were bundled into parts for Gemini
        expect(capturedPayload).toBeDefined();
        const parts = capturedPayload.contents[0].parts;
        const inlineDataParts = parts.filter((p: any) => p.inlineData);
        expect(inlineDataParts).toHaveLength(2);
      } finally {
        global.fetch = originalFetch;
      }
    });
  });

  describe("8. Vercel 4.5MB Payload Compatibility & Presigned Storage Uploads (TASK-UPLOAD-SIZE-FIX)", () => {
    it("creates scoped signed upload URL in POST /api/member/stats/proof without sending image binary through Vercel", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      // Client requests presigned upload URL for an 8MB PNG screenshot
      const req = new Request("http://localhost:3000/api/member/stats/proof", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileName: "gear-full-8mb.png",
          contentType: "image/png",
          fileSize: 8 * 1024 * 1024 // 8MB
        })
      });

      const res = await createSignedUploadUrlEndpoint(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.signedUrl).toContain("https://storage.lunaris-guild.test/upload/sign/proofs/mem-big-uuid/");
      expect(json.path).toMatch(/^proofs\/mem-big-uuid\/\d+-\d+-[a-z0-9]+\.png$/);
      expect(json.token).toBe("test-tok");
      expect(json.expiresIn).toBe(7200);

      // Verify createSignedUploadUrl was called with the scoped member path
      expect(mockStorageInstance.createSignedUploadUrl).toHaveBeenCalledWith(
        expect.stringMatching(/^proofs\/mem-big-uuid\//),
        { upsert: false }
      );
    });

    it("rejects screenshot size exceeding 15MB with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileName: "too-large.png",
          contentType: "image/png",
          fileSize: 16 * 1024 * 1024 // 16MB > 15MB limit
        })
      });

      const res = await createSignedUploadUrlEndpoint(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("exceeds the maximum allowed size of 15MB");
    });

    it("rejects unsupported MIME format with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileName: "document.pdf",
          contentType: "application/pdf"
        })
      });

      const res = await createSignedUploadUrlEndpoint(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Unsupported image format");
    });

    it("submits proof with single screenshot reference representing > 4.5MB with tiny request payload (< 1KB)", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      let insertedPayload: any = null;
      const insertStatQuery = {
        insert: vi.fn().mockImplementation((payload) => {
          insertedPayload = payload;
          return Promise.resolve({ data: null, error: null });
        })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      const jsonPayloadString = JSON.stringify({
        stats: {
          hp: 195000,
          gearRating: 82500,
          physicalDamageBonus: 6.90,
          magicDamageBonus: 60.30
        },
        screenshotUrl: "proofs/mem-big-uuid/direct-8mb-screenshot.png",
        buildType: "Sniper"
      });

      // Proves the actual network payload sent to Vercel is tiny (< 1KB), avoiding 4.5MB HTTP 413
      const payloadBytes = Buffer.byteLength(jsonPayloadString, "utf8");
      expect(payloadBytes).toBeLessThan(1024);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: jsonPayloadString
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertedPayload.screenshot_url).toBe("proofs/mem-big-uuid/direct-8mb-screenshot.png");
    });

    it("submits proof with multiple screenshot references representing > 4.5MB combined size with request payload < 1.5KB", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      let insertedPayload: any = null;
      const insertStatQuery = {
        insert: vi.fn().mockImplementation((payload) => {
          insertedPayload = payload;
          return Promise.resolve({ data: null, error: null });
        })
      };

      const updateMemberQuery = {
        update: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(prevStatQuery)
        .mockReturnValueOnce(insertStatQuery)
        .mockReturnValueOnce(updateMemberQuery);

      // Three screenshots representing 15MB total in storage
      const jsonPayloadString = JSON.stringify({
        stats: {
          hp: 210000,
          gearRating: 95000,
          physicalDamageBonus: 6.90,
          magicDamageBonus: 60.30
        },
        screenshotUrls: [
          "proofs/mem-big-uuid/shot-combat-5mb.png",
          "proofs/mem-big-uuid/shot-multipliers-5mb.png",
          "proofs/mem-big-uuid/shot-enhancements-5mb.png"
        ],
        buildType: "Sniper"
      });

      // Proves combined multi-screenshot payload is tiny (< 1.5KB) across Vercel Functions
      const payloadBytes = Buffer.byteLength(jsonPayloadString, "utf8");
      expect(payloadBytes).toBeLessThan(1536);

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: jsonPayloadString
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertedPayload.screenshot_url).toBe("proofs/mem-big-uuid/shot-combat-5mb.png");
      expect(insertedPayload.stats.screenshot_urls).toHaveLength(3);
    });

    it("performs OCR on private storage path reference with request payload < 200 bytes", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const mockGeminiJson = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    gear_rating: 88000,
                    hp: 220000,
                    pdmg_bonus: 6.90,
                    mdmg_bonus: 60.30
                  })
                }
              ]
            }
          }
        ]
      };

      const originalFetch = global.fetch;
      global.fetch = vi.fn().mockImplementation((_url, _opts) => {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(mockGeminiJson)
        });
      });

      try {
        const jsonPayloadString = JSON.stringify({
          storagePath: "proofs/mem-big-uuid/direct-8mb-screenshot.png",
          knownClass: "Sniper"
        });

        // Proves request to Vercel is under 200 bytes
        expect(Buffer.byteLength(jsonPayloadString, "utf8")).toBeLessThan(200);

        const req = new Request("http://localhost:3000/api/member/stats/scan", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: jsonPayloadString
        });

        const res = await scanMemberStats(req);
        const json = await res.json();

        expect(res.status).toBe(200);
        expect(json.success).toBe(true);
        expect(json.stats.gearRating).toBe(88000);
        expect(json.stats.physicalDamageBonus).toBe(6.9);
        expect(json.stats.magicDamageBonus).toBe(60.3);

        // Verifies server downloaded the file from private Supabase Storage
        expect(mockStorageInstance.download).toHaveBeenCalledWith("proofs/mem-big-uuid/direct-8mb-screenshot.png");
      } finally {
        global.fetch = originalFetch;
      }
    });

    it("rejects non-admin attempting to perform OCR on another member's private storage screenshot with 403", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "regular", discordName: "reg#0001", ign: "RegularUser", discordId: "123", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-own-uuid", ign: "RegularUser", build_type: "Hunter", discord_id: "123" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      // Target path belongs to another member
      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          storagePath: "proofs/victim-uuid/private-stats.png"
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Access Denied: You cannot scan screenshot proof belonging to another member");
    });

    it("rejects submission exceeding 10 screenshots with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrls: [
            "proofs/mem-big-uuid/1.png",
            "proofs/mem-big-uuid/2.png",
            "proofs/mem-big-uuid/3.png",
            "proofs/mem-big-uuid/4.png",
            "proofs/mem-big-uuid/5.png",
            "proofs/mem-big-uuid/6.png",
            "proofs/mem-big-uuid/7.png",
            "proofs/mem-big-uuid/8.png",
            "proofs/mem-big-uuid/9.png",
            "proofs/mem-big-uuid/10.png",
            "proofs/mem-big-uuid/11.png" // 11 > 10 limit
          ]
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("at most 10 screenshots");
    });

    it("rejects scanner submission exceeding 10 screenshots with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          storagePaths: [
            "proofs/u-1/1.png",
            "proofs/u-1/2.png",
            "proofs/u-1/3.png",
            "proofs/u-1/4.png",
            "proofs/u-1/5.png",
            "proofs/u-1/6.png",
            "proofs/u-1/7.png",
            "proofs/u-1/8.png",
            "proofs/u-1/9.png",
            "proofs/u-1/10.png",
            "proofs/u-1/11.png"
          ]
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("A maximum of 10 screenshots can be scanned at once.");
    });

    it("rejects referenced screenshot when stored file magic bytes are invalid/corrupt with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "bigshot", discordName: "big#0001", ign: "BigShot", discordId: "888", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-big-uuid", ign: "BigShot", build_type: "Sniper", discord_id: "888" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      const prevStatQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };
      mockSupabase.from.mockReturnValueOnce(prevStatQuery);

      // Storage download returns corrupted / fake file
      mockStorageInstance.download = vi.fn().mockResolvedValueOnce({
        data: new Blob([Buffer.from("PLAIN_TEXT_NOT_AN_IMAGE_FILE")], { type: "text/plain" }),
        error: null
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: { hp: 100000 },
          screenshotUrls: ["proofs/mem-big-uuid/fake.jpg"]
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("invalid image signature: genuine PNG, JPEG or WEBP required");
    });

    // =========================================================================
    // SECTION 8 & 9: 18 FOCUSED RETENTION, LIFECYCLE & OCR VERIFICATIONS
    // =========================================================================

    // Test 1: Failed / cancelled screenshot cleanup via deleteTemporaryUploads
    it("1. Failed/cancelled screenshot cleanup: immediately deletes unsubmitted cancelled uploads but refuses submitted proofs", async () => {
      const memberId = "mem-user-1";
      const submittedPath = `proofs/${memberId}/submitted.png`;
      const cancelledPath = `proofs/${memberId}/cancelled.png`;

      const mockClient = {
        from: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockResolvedValueOnce({
            data: [{ screenshot_url: submittedPath }],
            error: null
          })
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await deleteTemporaryUploads(mockClient, memberId, [
        submittedPath,
        cancelledPath,
        "proofs/other-member/hack.png"
      ]);

      expect(result.success).toBe(true);
      expect(result.deleted).toEqual([cancelledPath]);
      expect(mockClient.storage.from("gear-screenshots").remove).toHaveBeenCalledWith([cancelledPath]);
    });

    // Test 2: Immediate deletion after individual attachment removal
    it("2. Immediate deletion after individual attachment removal: DELETE /api/member/stats/proof removes unsubmitted attachment", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "user1", discordName: "u1#0001", ign: "UserOne", discordId: "123", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-user-1", ign: "UserOne", build_type: "Lord Knight", discord_id: "123" },
        conflict: false,
        ambiguous: false,
        error: null
      });

      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockResolvedValueOnce({ data: [], error: null })
      });

      mockStorageInstance.remove = vi.fn().mockResolvedValueOnce({ error: null });

      const req = new Request("http://localhost:3000/api/member/stats/proof", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          paths: ["proofs/mem-user-1/removed-screenshot.png"]
        })
      });

      const res = await deleteMemberProof(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.deleted).toEqual(["proofs/mem-user-1/removed-screenshot.png"]);
    });

    // Test 3: Automatic abandoned-upload deletion after 2 hours
    it("3. Automatic abandoned-upload deletion after 2 hours: deletes orphaned uploads while preserving in-progress uploads under 2h", async () => {
      const now = Date.now();
      const threeHoursAgo = now - 3 * 3600 * 1000;
      const thirtyMinsAgo = now - 30 * 60 * 1000;

      const mockClient = {
        from: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValueOnce({ data: [], error: null })
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockImplementation((path: string) => {
              if (path === "proofs") {
                return Promise.resolve({ data: [{ name: "mem-abandon" }], error: null });
              }
              if (path === "proofs/mem-abandon") {
                return Promise.resolve({
                  data: [
                    { name: `${threeHoursAgo}-0-abandoned.png` },
                    { name: `${thirtyMinsAgo}-0-in-progress.png` }
                  ],
                  error: null
                });
              }
              return Promise.resolve({ data: [], error: null });
            }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        abandonedOlderThanMs: 2 * 3600 * 1000
      });

      expect(result.abandonedPurged).toEqual([`proofs/mem-abandon/${threeHoursAgo}-0-abandoned.png`]);
      expect(mockClient.storage.from("gear-screenshots").remove).toHaveBeenCalledWith([
        `proofs/mem-abandon/${threeHoursAgo}-0-abandoned.png`
      ]);
    });

    // Test 4: Automatic screenshot deletion 24 hours after approval
    it("4. Automatic screenshot deletion 24 hours after approval: deletes physical screenshot 24h post-approval while preserving stats", async () => {
      const now = Date.now();
      const thirtyHoursAgo = new Date(now - 30 * 3600 * 1000).toISOString();

      const approvedStat = {
        id: "stat-approved-1",
        member_id: "mem-appr",
        screenshot_url: "proofs/mem-appr/approved-proof.png",
        stats: { hp: 145000, atk: 4500, proof_status: "approved", decided_at: thirtyHoursAgo },
        source: "member_proof",
        captured_at: thirtyHoursAgo
      };

      const mockClient = {
        from: vi.fn().mockImplementation((table: string) => {
          if (table === "member_stats") {
            return {
              select: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({ data: [approvedStat], error: null }),
              eq: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValueOnce({ data: approvedStat, error: null }),
              update: vi.fn().mockReturnThis()
            };
          }
          if (table === "audit_logs") {
            return {
              insert: vi.fn().mockResolvedValue({ error: null })
            };
          }
          return {};
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      expect(result.postDecisionPurged).toEqual(["proofs/mem-appr/approved-proof.png"]);
      expect(mockClient.storage.from("gear-screenshots").remove).toHaveBeenCalledWith([
        "proofs/mem-appr/approved-proof.png"
      ]);
    });

    // Test 5: Automatic screenshot deletion 24 hours after rejection
    it("5. Automatic screenshot deletion 24 hours after rejection: deletes physical screenshot 24h post-rejection", async () => {
      const now = Date.now();
      const twentySixHoursAgo = new Date(now - 26 * 3600 * 1000).toISOString();

      const rejectedStat = {
        id: "stat-rejected-1",
        member_id: "mem-rej",
        screenshot_url: "proofs/mem-rej/rejected-proof.png",
        stats: { hp: 120000, proof_status: "rejected", decided_at: twentySixHoursAgo },
        source: "member_proof",
        captured_at: twentySixHoursAgo
      };

      const mockClient = {
        from: vi.fn().mockImplementation((table: string) => {
          if (table === "member_stats") {
            return {
              select: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({ data: [rejectedStat], error: null }),
              eq: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValueOnce({ data: rejectedStat, error: null }),
              update: vi.fn().mockReturnThis()
            };
          }
          if (table === "audit_logs") {
            return {
              insert: vi.fn().mockResolvedValue({ error: null })
            };
          }
          return {};
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      expect(result.postDecisionPurged).toEqual(["proofs/mem-rej/rejected-proof.png"]);
      expect(mockClient.storage.from("gear-screenshots").remove).toHaveBeenCalledWith([
        "proofs/mem-rej/rejected-proof.png"
      ]);
    });

    // Test 6: Pending reviews remain protected regardless of age
    it("6. Pending reviews remain protected regardless of age: retains unreviewed proofs older than 24 hours", async () => {
      const now = Date.now();
      const fortyDaysAgo = new Date(now - 40 * 24 * 3600 * 1000).toISOString();

      const pendingStat = {
        id: "stat-pending-old",
        member_id: "mem-pending",
        screenshot_url: "proofs/mem-pending/old-unreviewed-proof.png",
        stats: { hp: 155000, proof_status: "pending" },
        source: "member_proof",
        captured_at: fortyDaysAgo
      };

      const mockClient = {
        from: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValueOnce({ data: [pendingStat], error: null })
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      expect(result.preservedPendingCount).toBe(1);
      expect(result.postDecisionPurged).toEqual([]);
      expect(mockClient.storage.from("gear-screenshots").remove).not.toHaveBeenCalled();
    });

    // Test 7: Another pending proof's attachment cannot be deleted
    it("7. Another pending proof's attachment cannot be deleted: protects shared attachment even if decided in another record", async () => {
      const now = Date.now();
      const thirtyHoursAgo = new Date(now - 30 * 3600 * 1000).toISOString();
      const sharedPath = "proofs/mem-a/shared-attachment.png";

      const mockStats = [
        {
          id: "stat-decided",
          member_id: "mem-a",
          screenshot_url: sharedPath,
          stats: { hp: 140000, proof_status: "approved", decided_at: thirtyHoursAgo },
          source: "member_proof",
          captured_at: thirtyHoursAgo
        },
        {
          id: "stat-pending",
          member_id: "mem-b",
          screenshot_url: sharedPath,
          stats: { hp: 142000, proof_status: "pending" },
          source: "member_proof",
          captured_at: new Date(now - 2 * 3600 * 1000).toISOString()
        }
      ];

      const mockClient = {
        from: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValueOnce({ data: mockStats, error: null })
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      // The shared attachment must NEVER be deleted because it is still pending in stat-pending!
      expect(result.postDecisionPurged).not.toContain(sharedPath);
      expect(result.postDecisionPurged.length).toBe(0);
      expect(mockClient.storage.from("gear-screenshots").remove).not.toHaveBeenCalled();
    });

    // Test 8: Missing authoritative decision timestamps fail closed
    it("8. Missing authoritative decision timestamps fail closed: treats approved records with missing dates as pending", async () => {
      const approvedWithoutDate = {
        id: "stat-no-date",
        member_id: "mem-no-date",
        screenshot_url: "proofs/mem-no-date/proof.png",
        stats: { hp: 130000, proof_status: "approved" }, // missing decided_at!
        source: "member_proof",
        captured_at: new Date(Date.now() - 48 * 3600 * 1000).toISOString()
      };

      const mockClient = {
        from: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValueOnce({ data: [approvedWithoutDate], error: null })
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      // Fails closed as pending proof -> strictly preserved!
      expect(result.preservedPendingCount).toBe(1);
      expect(result.postDecisionPurged).toEqual([]);
      expect(mockClient.storage.from("gear-screenshots").remove).not.toHaveBeenCalled();
    });

    // Test 9: Cleanup retries safely after errors
    it("9. Cleanup retries safely after errors: records partial storage failures without throwing fatal crashes", async () => {
      const now = Date.now();
      const thirtyHoursAgo = new Date(now - 30 * 3600 * 1000).toISOString();

      const approvedStat = {
        id: "stat-err-1",
        member_id: "mem-err",
        screenshot_url: "proofs/mem-err/err-proof.png",
        stats: { hp: 120000, proof_status: "approved", decided_at: thirtyHoursAgo },
        source: "member_proof",
        captured_at: thirtyHoursAgo
      };

      const mockClient = {
        from: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValueOnce({ data: [approvedStat], error: null })
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValueOnce({ error: { message: "503 Service Unavailable: Storage timeout" } })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      expect(result.postDecisionPurged).toEqual([]);
      expect(result.errors.length).toBeGreaterThan(0);
      expect(result.errors[0].error).toContain("503 Service Unavailable");
    });

    // Test 10: Existing stats and audit records survive screenshot deletion
    it("10. Existing stats and audit records survive screenshot deletion: numeric stats remain intact in database", async () => {
      const now = Date.now();
      const thirtyHoursAgo = new Date(now - 30 * 3600 * 1000).toISOString();

      let persistedStats = {
        hp: 175000,
        base_atk: 5200,
        def: 820,
        proof_status: "approved",
        decided_at: thirtyHoursAgo
      };

      const mockClient = {
        from: vi.fn().mockImplementation((table: string) => {
          if (table === "member_stats") {
            return {
              select: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({
                data: [{
                  id: "stat-survive-1",
                  member_id: "mem-survive",
                  screenshot_url: "proofs/mem-survive/proof.png",
                  stats: persistedStats,
                  captured_at: thirtyHoursAgo
                }],
                error: null
              }),
              eq: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValueOnce({
                data: { stats: persistedStats },
                error: null
              }),
              update: vi.fn().mockImplementation((payload: any) => ({
                eq: vi.fn().mockImplementation(() => {
                  persistedStats = { ...persistedStats, ...payload.stats };
                  return Promise.resolve({ error: null });
                })
              }))
            };
          }
          if (table === "audit_logs") {
            return {
              insert: vi.fn().mockResolvedValue({ error: null })
            };
          }
          return {};
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      // Verify numeric combat stats survived unchanged
      expect(persistedStats.hp).toBe(175000);
      expect(persistedStats.base_atk).toBe(5200);
      expect(persistedStats.def).toBe(820);
      // Expiration indicator flag is added
      expect((persistedStats as any).proof_expired).toBe(true);
    });

    // Test 11: Historical proof UI correctly indicates expired attachments
    it("11. Historical proof UI correctly indicates expired attachments: GET /api/member/stats/proof returns expired flag with 404", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "user1", discordName: "u1#0001", ign: "UserOne", discordId: "123", role: "admin" }
      });

      mockStorageInstance.createSignedUrl = vi.fn().mockResolvedValueOnce({
        data: null,
        error: { message: "Object not found" }
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof?path=proofs/mem-1/purged.png", {
        method: "GET",
        headers: { Accept: "application/json" }
      });

      const res = await getMemberProof(req);
      const json = await res.json();

      expect(res.status).toBe(404);
      expect(json.success).toBe(false);
      expect(json.expired).toBe(true);
      expect(json.error).toContain("24-hour post-decision storage retention policy");
    });

    // Test 12: OCR returns null for missing attributes
    it("12. OCR returns null for missing attributes: returns strictly null for pdmg_bonus and mdmg_bonus when omitted", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "user1", discordName: "u1#0001", ign: "UserOne", discordId: "123", role: "member" }
      });

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    {
                      text: JSON.stringify({
                        gear_rating: 45000,
                        hp: 125000,
                        base_atk: 900,
                        base_matk: 4800,
                        def: 750,
                        mdef: 460,
                        pdmg_bonus: null,
                        mdmg_bonus: null,
                        atk_percent: 10.0,
                        matk_percent: 32.5,
                        aggressive: 510,
                        defensive: 630
                      })
                    }
                  ]
                }
              }
            ]
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      // Strictly null, NEVER 0.0 when omitted!
      expect(json.stats.physicalDamageBonus).toBeNull();
      expect(json.stats.magicDamageBonus).toBeNull();
      expect(json.stats.pdmg_bonus).toBeNull();
      expect(json.stats.mdmg_bonus).toBeNull();
    });

    // Test 13: OCR preserves genuinely visible zero values
    it("13. OCR preserves genuinely visible zero values: extracts numeric 0.0 when explicitly visible as 0%", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "user1", discordName: "u1#0001", ign: "UserOne", discordId: "123", role: "member" }
      });

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    {
                      text: JSON.stringify({
                        gear_rating: 42000,
                        hp: 110000,
                        pdmg_bonus: 0.0,
                        mdmg_bonus: 0.0,
                        atk_percent: 0.0,
                        matk_percent: 25.0
                      })
                    }
                  ]
                }
              }
            ]
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      // Genuine 0 is preserved as 0!
      expect(json.stats.physicalDamageBonus).toBe(0);
      expect(json.stats.magicDamageBonus).toBe(0);
      expect(json.stats.pdmg_bonus).toBe(0);
      expect(json.stats.mdmg_bonus).toBe(0);
    });

    // Test 14: OCR dynamically extracts different values from different screenshots
    it("14. OCR dynamically extracts different values from different screenshots: avoids hardcoded fallbacks", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      // Scan A: Player A (Sniper, Physical DPS)
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-a", username: "sniper1", discordName: "snip#0001", ign: "Deadshot", discordId: "111", role: "member" }
      });

      const spyA = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            candidates: [{ content: { parts: [{ text: JSON.stringify({ hp: 115000, base_atk: 4800, pdmg_bonus: 45.2, mdmg_bonus: null }) }] } }]
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

      const resA = await scanMemberStats(new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==" })
      }));
      const jsonA = await resA.json();
      spyA.mockRestore();

      // Scan B: Player B (High Priest, Support)
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-b", username: "priest1", discordName: "priest#0001", ign: "HolyLight", discordId: "222", role: "member" }
      });

      const spyB = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            candidates: [{ content: { parts: [{ text: JSON.stringify({ hp: 198000, base_matk: 3200, pdmg_bonus: null, mdmg_bonus: 8.5 }) }] } }]
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

      const resB = await scanMemberStats(new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==" })
      }));
      const jsonB = await resB.json();
      spyB.mockRestore();

      expect(jsonA.stats.hp).toBe(115000);
      expect(jsonA.stats.physicalDamageBonus).toBe(45.2);
      expect(jsonA.stats.magicDamageBonus).toBeNull();

      expect(jsonB.stats.hp).toBe(198000);
      expect(jsonB.stats.physicalDamageBonus).toBeNull();
      expect(jsonB.stats.magicDamageBonus).toBe(8.5);

      // Verify Player A and Player B have completely different dynamically extracted stats
      expect(jsonA.stats.hp).not.toBe(jsonB.stats.hp);
    });

    // Test 15: PDMG 6.90 and MDMG 60.30 map correctly when actually visible
    it("15. PDMG 6.90 and MDMG 60.30 map correctly when actually visible: strictly maps to respective fields", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "user1", discordName: "u1#0001", ign: "UserOne", discordId: "123", role: "member" }
      });

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    {
                      text: JSON.stringify({
                        pdmg_bonus: "6.90%",
                        mdmg_bonus: "60.30%",
                        pdmg_reduction: "12.50%",
                        mdmg_reduction: "15.00%",
                        elemental_dmg: "19.70%"
                      })
                    }
                  ]
                }
              }
            ]
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.stats.physicalDamageBonus).toBe(6.9);
      expect(json.stats.magicDamageBonus).toBe(60.3);
      expect(json.stats.pdmg_reduction).toBe(12.5);
      expect(json.stats.mdmg_reduction).toBe(15);
    });

    // Test 16: No screenshot-specific player values are hardcoded in production logic
    it("16. No screenshot-specific player values are hardcoded in production logic: scans source files", () => {
      const prodFiles = [
        path.resolve(process.cwd(), "app/api/member/stats/scan/route.ts"),
        path.resolve(process.cwd(), "app/api/member/stats/route.ts"),
        path.resolve(process.cwd(), "src/lib/storage-lifecycle.ts"),
        path.resolve(process.cwd(), "src/components/MemberPortalView.tsx")
      ];

      const forbiddenStrings = ["6.90%", "60.30%", "139731", "5378"];

      for (const file of prodFiles) {
        if (!fs.existsSync(file)) continue;
        const content = fs.readFileSync(file, "utf8");
        for (const forbidden of forbiddenStrings) {
          expect(content.includes(forbidden)).toBe(false);
        }
      }
    });

    // Test 17: Elemental DMG% remains excluded
    it("17. Elemental DMG% remains excluded: strictly omitted from OCR results and damage bonus mapping", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-1", username: "user1", discordName: "u1#0001", ign: "UserOne", discordId: "123", role: "member" }
      });

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    {
                      text: JSON.stringify({
                        hp: 120000,
                        pdmg_bonus: null,
                        mdmg_bonus: null,
                        elemental_dmg: "19.70%"
                      })
                    }
                  ]
                }
              }
            ]
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        })
      });

      const res = await scanMemberStats(req);
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.stats.elemental_dmg).toBeUndefined();
      expect(json.stats.elementalDmg).toBeUndefined();
      expect(json.stats.physicalDamageBonus).toBeNull();
      expect(json.stats.magicDamageBonus).toBeNull();
    });

    // Test 18: The scheduled cleanup entry point actually invokes the retention engine
    it("18. The scheduled cleanup entry point actually invokes the retention engine: POST /api/admin/maintenance/storage-retention", async () => {
      const prevSecret = process.env.CRON_SECRET;
      process.env.CRON_SECRET = "super-secret-cron-token";

      const req = new Request("http://localhost:3000/api/admin/maintenance/storage-retention", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer super-secret-cron-token"
        },
        body: JSON.stringify({ dryRun: true })
      });

      const res = await scheduledStorageRetentionEndpoint(req);
      const json = await res.json();

      process.env.CRON_SECRET = prevSecret;

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.actor).toBe("CronScheduler");
      expect(json.result).toBeDefined();
      expect(Array.isArray(json.result.abandonedPurged)).toBe(true);
      expect(Array.isArray(json.result.postDecisionPurged)).toBe(true);
    });

    // Test 19: Authoritative Proof Decision Handler (PATCH /api/member/stats/proof)
    it("19. Authoritative Proof Decision: PATCH records explicit approval or rejection with decided_at timestamp", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-officer", username: "guild_officer", discordName: "off#0001", ign: "Commander", discordId: "999", role: "admin" }
      });

      let updatedRecordStats: any = null;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "member_stats") {
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockImplementation((col: string, val: string) => {
              if (col === "member_id") return { eq: vi.fn().mockReturnThis(), order: vi.fn().mockResolvedValueOnce({
                data: [{
                  id: "pending-stat-row-1",
                  stats: { hp: 160000, pdmg_bonus: 25.0, screenshot_url: "proofs/mem-123/proof.png" },
                  source: "member_proof",
                  captured_at: new Date(Date.now() - 48 * 3600 * 1000).toISOString()
                }],
                error: null
              })};
              return { order: vi.fn().mockResolvedValueOnce({ data: [], error: null }) };
            }),
            update: vi.fn().mockImplementation((payload: any) => {
              updatedRecordStats = payload.stats;
              return { eq: vi.fn().mockResolvedValue({ error: null }) };
            })
          };
        }
        return {};
      });

      const req = new Request("http://localhost:3000/api/member/stats/proof", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "mem-123",
          action: "approve"
        })
      });

      const res = await reviewMemberProof(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.decision).toBe("approved");
      expect(typeof json.decidedAt).toBe("string");

      // Verify that authoritative status and decision timestamp were durably written to record
      expect(updatedRecordStats.proof_status).toBe("approved");
      expect(updatedRecordStats.decided_by).toBe("Commander");
      expect(typeof updatedRecordStats.decided_at).toBe("string");
    });

    // Test 20: Maintenance endpoint security rejects service_role credential and invalid tokens
    it("20. Maintenance endpoint security: strictly rejects SUPABASE_SERVICE_ROLE_KEY and invalid tokens with 401", async () => {
      process.env.CRON_SECRET = "legitimate-cron-secret";
      process.env.SUPABASE_SERVICE_ROLE_KEY = "sensitive-service-role-key-do-not-accept-via-http";

      // Case A: Attempting to use service_role key must be strictly rejected
      const reqServiceRole = new Request("http://localhost:3000/api/admin/maintenance/storage-retention", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer sensitive-service-role-key-do-not-accept-via-http"
        },
        body: JSON.stringify({})
      });

      const resServiceRole = await scheduledStorageRetentionEndpoint(reqServiceRole);
      expect(resServiceRole.status).toBe(401);
      const jsonServiceRole = await resServiceRole.json();
      expect(jsonServiceRole.success).toBe(false);

      // Case B: Invalid/arbitrary token
      const reqInvalid = new Request("http://localhost:3000/api/admin/maintenance/storage-retention", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "Bearer bogus-token-123"
        },
        body: JSON.stringify({})
      });

      const resInvalid = await scheduledStorageRetentionEndpoint(reqInvalid);
      expect(resInvalid.status).toBe(401);

      // Case C: Officer/Admin session without CRON_SECRET Bearer token must be strictly rejected
      const reqSessionOnly = new Request("http://localhost:3000/api/admin/maintenance/storage-retention", {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({})
      });

      const resSessionOnly = await scheduledStorageRetentionEndpoint(reqSessionOnly);
      expect(resSessionOnly.status).toBe(401);
      const jsonSessionOnly = await resSessionOnly.json();
      expect(jsonSessionOnly.success).toBe(false);
      expect(jsonSessionOnly.error).toContain("Dedicated CRON_SECRET");
    });

    // Test 21: Full integration: authoritative decision state is directly consumed by retention engine
    it("21. Decision state integration: runStorageRetentionLifecycle purges physical files 24h after decision", async () => {
      const prevGate = process.env.ENABLE_STORAGE_RETENTION_DELETION;
      process.env.ENABLE_STORAGE_RETENTION_DELETION = "true";

      const now = Date.now();
      const twentyFiveHoursAgo = new Date(now - 25 * 3600 * 1000).toISOString();
      const tenHoursAgo = new Date(now - 10 * 3600 * 1000).toISOString();

      // Proof 1: Approved 25 hours ago -> eligible for 24h purge
      // Proof 2: Approved 10 hours ago -> NOT eligible yet (< 24h)
      // Proof 3: Still pending review -> NEVER eligible
      const mockStats = [
        {
          id: "stat-approved-old",
          member_id: "mem-e2e",
          screenshot_url: "proofs/mem-e2e/old-proof.png",
          stats: {
            hp: 170000,
            proof_status: "approved",
            decided_at: twentyFiveHoursAgo
          },
          source: "member_proof",
          captured_at: new Date(now - 48 * 3600 * 1000).toISOString()
        },
        {
          id: "stat-approved-recent",
          member_id: "mem-e2e",
          screenshot_url: "proofs/mem-e2e/recent-proof.png",
          stats: {
            hp: 172000,
            proof_status: "approved",
            decided_at: tenHoursAgo
          },
          source: "member_proof",
          captured_at: new Date(now - 20 * 3600 * 1000).toISOString()
        },
        {
          id: "stat-pending-indefinite",
          member_id: "mem-e2e",
          screenshot_url: "proofs/mem-e2e/pending-proof.png",
          stats: {
            hp: 175000,
            proof_status: "pending"
          },
          source: "member_proof",
          captured_at: new Date(now - 100 * 3600 * 1000).toISOString() // 100 hours old but pending!
        }
      ];

      const mockClient = {
        from: vi.fn().mockImplementation((table: string) => {
          if (table === "member_stats") {
            return {
              select: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({ data: mockStats, error: null }),
              eq: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValue({ data: mockStats[0], error: null }),
              update: vi.fn().mockImplementation(() => ({ eq: vi.fn().mockResolvedValue({ error: null }) }))
            };
          }
          if (table === "audit_logs") {
            return { insert: vi.fn().mockResolvedValue({ error: null }) };
          }
          return {};
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      // ONLY the proof approved > 25h ago is purged
      expect(result.postDecisionPurged).toEqual(["proofs/mem-e2e/old-proof.png"]);
      // The pending proof (100h old) is preserved
      expect(result.preservedPendingCount).toBe(1);
      // Storage remove was called with only the 24h+ approved file
      expect(mockClient.storage.from("gear-screenshots").remove).toHaveBeenCalledWith(["proofs/mem-e2e/old-proof.png"]);

      process.env.ENABLE_STORAGE_RETENTION_DELETION = prevGate;
    });

    // Test 22: Simplified Member Submissions: direct submissions without officer queue delete physical file 24h post-submission
    it("22. Simplified Direct Member Submission: deletes uploaded screenshot 24h post-submission without requiring officer approval queue", async () => {
      const prevGate = process.env.ENABLE_STORAGE_RETENTION_DELETION;
      process.env.ENABLE_STORAGE_RETENTION_DELETION = "true";

      const now = Date.now();
      const twentySixHoursAgo = new Date(now - 26 * 3600 * 1000).toISOString();
      const oneHourAgo = new Date(now - 1 * 3600 * 1000).toISOString();

      // Submission 1: Direct member submission 26h ago -> eligible for 24h post-submission purge
      // Submission 2: Direct member submission 1h ago -> NOT eligible yet (< 24h)
      const mockDirectSubmissions = [
        {
          id: "stat-direct-old",
          member_id: "mem-trusted-1",
          screenshot_url: "proofs/mem-trusted-1/old-direct.png",
          stats: {
            hp: 195000,
            gearRating: 75000,
            submitted_at: twentySixHoursAgo
          },
          source: "member_submission",
          captured_at: twentySixHoursAgo
        },
        {
          id: "stat-direct-recent",
          member_id: "mem-trusted-2",
          screenshot_url: "proofs/mem-trusted-2/recent-direct.png",
          stats: {
            hp: 180000,
            gearRating: 72000,
            submitted_at: oneHourAgo
          },
          source: "member_submission",
          captured_at: oneHourAgo
        }
      ];

      let markedExpiredId: string | null = null;
      const mockClient = {
        from: vi.fn().mockImplementation((table: string) => {
          if (table === "member_stats") {
            return {
              select: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({ data: mockDirectSubmissions, error: null }),
              eq: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValue({ data: mockDirectSubmissions[0], error: null }),
              update: vi.fn().mockImplementation((payload) => {
                if (payload.stats?.proof_expired) {
                  markedExpiredId = "stat-direct-old";
                }
                return { eq: vi.fn().mockResolvedValue({ error: null }) };
              })
            };
          }
          if (table === "audit_logs") {
            return { insert: vi.fn().mockResolvedValue({ error: null }) };
          }
          return {};
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [], error: null }),
            remove: vi.fn().mockResolvedValue({ error: null })
          })
        }
      };

      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      // Old direct submission is purged 24h post-submission
      expect(result.postDecisionPurged).toEqual(["proofs/mem-trusted-1/old-direct.png"]);
      // Storage remove was called with only the 24h+ submitted screenshot
      expect(mockClient.storage.from("gear-screenshots").remove).toHaveBeenCalledWith(["proofs/mem-trusted-1/old-direct.png"]);
      // Verified DB update recorded proof_expired while preserving numeric stats
      expect(markedExpiredId).toBe("stat-direct-old");

      process.env.ENABLE_STORAGE_RETENTION_DELETION = prevGate;
    });

    // Test 23: Master Retention-Write Safety Gate (DEFAULT OFF)
    it("23. Critical Storage Retention-Write Gate (DEFAULT OFF): globally blocks physical storage deletion when gate is inactive", async () => {
      // Ensure gate is OFF (default state)
      delete process.env.ENABLE_STORAGE_RETENTION_DELETION;

      const now = Date.now();
      const threeDaysAgo = new Date(now - 72 * 3600 * 1000).toISOString();

      const mockOldRecord = [
        {
          id: "stat-ancient-1",
          member_id: "mem-safety-gate",
          screenshot_url: "proofs/mem-safety-gate/ancient-proof.png",
          stats: {
            hp: 200000,
            gearRating: 80000,
            proof_status: "approved",
            decided_at: threeDaysAgo
          },
          source: "member_proof",
          captured_at: threeDaysAgo
        }
      ];

      const removeSpy = vi.fn().mockResolvedValue({ error: null });
      const updateSpy = vi.fn().mockImplementation(() => ({ eq: vi.fn().mockResolvedValue({ error: null }) }));

      const mockClient = {
        from: vi.fn().mockImplementation((table: string) => {
          if (table === "member_stats") {
            return {
              select: vi.fn().mockReturnThis(),
              order: vi.fn().mockResolvedValueOnce({ data: mockOldRecord, error: null }),
              eq: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValue({ data: mockOldRecord[0], error: null }),
              update: updateSpy
            };
          }
          return {};
        }),
        storage: {
          from: vi.fn().mockReturnValue({
            list: vi.fn().mockResolvedValue({ data: [{ name: "ancient-proof.png", created_at: threeDaysAgo }], error: null }),
            remove: removeSpy
          })
        }
      };

      // Execute sweep without explicit dryRun (caller requests normal run)
      const result = await runStorageRetentionLifecycle({
        supabaseClient: mockClient,
        retentionWindowMs: 24 * 3600 * 1000
      });

      // Evaluates candidates in read-only dry-run mode
      expect(result.postDecisionPurged).toEqual(["proofs/mem-safety-gate/ancient-proof.png"]);

      // CRITICAL VERIFICATION: Physical storage remove MUST NOT be called!
      expect(removeSpy).not.toHaveBeenCalled();

      // CRITICAL VERIFICATION: Database update MUST NOT be called!
      expect(updateSpy).not.toHaveBeenCalled();
    });

    // Test 24: Universal Nullable Stats: unobserved/out-of-frame fields return null across ALL stat categories, never defaulting to 0
    it("24. Universal Nullable Stats: unobserved/out-of-frame fields return null across ALL stat categories without converting to 0", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-all-null", username: "nulltester", discordName: "null#0001", ign: "NullTester", discordId: "888", role: "member" }
      });

      // Partial crop showing ONLY Base HP and Base M.ATK; all other fields are unobserved/out-of-frame
      const mockGeminiPartial = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    hp: 139731,
                    base_matk: 5378,
                    base_atk: 861,
                    def: 786,
                    mdef: 493,
                    atk_percent: 12.0,
                    matk_percent: 37.81,
                    demi_human_dmg: 12.86,
                    medium_dmg: 4.45,
                    demi_human_reduction: 10.87,
                    reduction_druid: 2.81,
                    reduction_mage: 7.18,
                    aggressive: 538,
                    defensive: 658,
                    // Unobserved fields strictly null:
                    gear_rating: null,
                    pdmg_bonus: null,
                    mdmg_bonus: null,
                    pdmg_reduction: null,
                    medium_reduction: null,
                    reduction_merchant: null,
                    enhancement_weapon_main: null,
                    enhancement_weapon_offhand: null,
                    enhancement_accessory_right: null,
                    enhancement_accessory_left: null,
                    enhancement_armor_body: null,
                    enhancement_garment: null,
                    enhancement_shoes: null
                  })
                }
              ]
            }
          }
        ]
      };

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(JSON.stringify(mockGeminiPartial), { status: 200, headers: { "Content-Type": "application/json" } })
      );

      const res = await scanMemberStats(new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==" })
      }));
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Confirmed visible stats are correctly populated
      expect(json.stats.hp).toBe(139731);
      expect(json.stats.base_matk).toBe(5378);
      expect(json.stats.demiHumanReduction).toBe(10.87);

      // CRITICAL: Unobserved fields MUST remain null, NEVER converted to 0 or 0.0!
      expect(json.stats.gearRating).toBeNull();
      expect(json.stats.physicalDamageBonus).toBeNull();
      expect(json.stats.magicDamageBonus).toBeNull();
      expect(json.stats.physicalDamageReduction).toBeNull();
      expect(json.stats.mediumReduction).toBeNull();
      expect(json.stats.dmgRedMerch).toBeNull();
      expect(json.stats.enhancement_weapon_main).toBeNull();
      expect(json.stats.enhancement_shoes).toBeNull();
    });

    // Test 25: Clipped label recognition: extracts MDMG Reduction 13.96% dynamically without confusing other fields
    it("25. Clipped label recognition: extracts MDMG Reduction 13.96% dynamically without confusing other fields", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-mdmg-red", username: "redtester", discordName: "red#0001", ign: "RedTester", discordId: "999", role: "member" }
      });

      const mockGeminiClipped = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    hp: 139731,
                    base_matk: 5378,
                    // MDMG Reduction resolved dynamically from visual position (IG Reductio -> mdmg_reduction)
                    mdmg_reduction: 13.96,
                    pdmg_bonus: null,
                    mdmg_bonus: null,
                    pdmg_reduction: null,
                    aggressive: 538,
                    defensive: 658
                  })
                }
              ]
            }
          }
        ]
      };

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(JSON.stringify(mockGeminiClipped), { status: 200, headers: { "Content-Type": "application/json" } })
      );

      const res = await scanMemberStats(new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==" })
      }));
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Exactly extracts 13.96 for mdmgReduction
      expect(json.stats.magicDamageReduction).toBe(13.96);
      expect(json.stats.mdmg_reduction).toBe(13.96);

      // Unobserved bonuses remain null, NOT confused with 13.96
      expect(json.stats.magicDamageBonus).toBeNull();
      expect(json.stats.physicalDamageBonus).toBeNull();
      expect(json.stats.physicalDamageReduction).toBeNull();
    });

    // Test 26: Distinct-value dynamic extraction: verifies different character stats with different numbers (zero hardcoding)
    it("26. Distinct-value dynamic extraction: verifies different character stats with different numbers (zero hardcoding)", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-distinct", username: "distinct", discordName: "dist#0001", ign: "DistinctChar", discordId: "777", role: "member" }
      });

      // Different player with completely different numbers: MDMG Reduction = 24.50%, PDMG Reduction = 18.25%, HP = 182000
      const mockGeminiDifferent = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    gear_rating: 72500,
                    hp: 182000,
                    base_atk: 4100,
                    base_matk: 1100,
                    def: 1250,
                    mdef: 680,
                    pdmg_bonus: 32.5,
                    mdmg_bonus: null,
                    pdmg_reduction: 18.25,
                    mdmg_reduction: 24.50,
                    medium_reduction: 8.50,
                    demi_human_reduction: 14.20,
                    reduction_druid: 5.10,
                    reduction_merchant: 3.20,
                    reduction_mage: 4.80,
                    aggressive: 610,
                    defensive: 740
                  })
                }
              ]
            }
          }
        ]
      };

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(JSON.stringify(mockGeminiDifferent), { status: 200, headers: { "Content-Type": "application/json" } })
      );

      const res = await scanMemberStats(new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==" })
      }));
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verifies distinct numbers are returned dynamically
      expect(json.stats.gearRating).toBe(72500);
      expect(json.stats.hp).toBe(182000);
      expect(json.stats.magicDamageReduction).toBe(24.5);
      expect(json.stats.physicalDamageReduction).toBe(18.25);
      expect(json.stats.physicalDamageBonus).toBe(32.5);
      expect(json.stats.magicDamageBonus).toBeNull();
      expect(json.stats.dmgRedMerch).toBe(3.2);
    });

    // Test 27: Explicit zero vs null distinction: preserves explicit 0.0% while keeping omitted fields null
    it("27. Explicit zero vs null distinction: preserves explicit 0.0% while keeping omitted fields null", async () => {
      process.env.GEMINI_API_KEY = "mock-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-zero-vs-null", username: "zerovsnull", discordName: "zvn#0001", ign: "ZeroVsNull", discordId: "666", role: "member" }
      });

      const mockGeminiZeroAndNull = {
        candidates: [
          {
            content: {
              parts: [
                {
                  text: JSON.stringify({
                    hp: 120000,
                    // Explicitly 0% visible in crop:
                    pdmg_reduction: 0.0,
                    mdmg_reduction: 0.0,
                    pdmg_bonus: 0.0,
                    // Completely unobserved in crop:
                    mdmg_bonus: null,
                    medium_reduction: null,
                    gear_rating: null
                  })
                }
              ]
            }
          }
        ]
      };

      const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValueOnce(
        new Response(JSON.stringify(mockGeminiZeroAndNull), { status: 200, headers: { "Content-Type": "application/json" } })
      );

      const res = await scanMemberStats(new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==" })
      }));
      const json = await res.json();
      fetchSpy.mockRestore();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Explicit zeroes preserved as 0
      expect(json.stats.physicalDamageReduction).toBe(0);
      expect(json.stats.magicDamageReduction).toBe(0);
      expect(json.stats.physicalDamageBonus).toBe(0);

      // Omitted stats remain strictly null
      expect(json.stats.magicDamageBonus).toBeNull();
      expect(json.stats.mediumReduction).toBeNull();
      expect(json.stats.gearRating).toBeNull();
    });

    // Test 26: Direct member self-service without screenshots assigns source: 'member_edit'
    it("26. Direct member self-service without screenshots assigns source: 'member_edit'", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-oinkie", username: "oinkie", discordName: "oinkie#0001", ign: "Oinkie", discordId: "386404730953269253", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-oinkie-uuid", ign: "Oinkie", guild_id: "guild-uuid" },
        error: null,
        status: 200
      } as any);

      let insertedPayload: any = null;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "member_stats") {
          return {
            insert: vi.fn().mockImplementation((payload: any) => {
              insertedPayload = payload;
              return Promise.resolve({ error: null });
            }),
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            order: vi.fn().mockReturnThis(),
            limit: vi.fn().mockReturnThis(),
            maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null })
          };
        }
        if (table === "members") {
          return {
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockResolvedValue({ error: null })
            })
          };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: 142742,
            gearRating: 68061,
            patk: 870,
            matk: 5523,
            defense: 783,
            magicDefense: 499,
            aggressive: 821,
            defensive: 763
          },
          buildType: "LOV / SG",
          hasUltimate: true
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertedPayload).toBeDefined();
      expect(insertedPayload.source).toBe("member_edit");
      expect(insertedPayload.stats.aggressive).toBe(821);
      expect(insertedPayload.stats.defensive).toBe(763);
    });

    // Test 27: normalizeMemberRow accepts direct member_edit and approved member_proof as authoritative stats
    it("27. normalizeMemberRow accepts direct member_edit and approved member_proof as authoritative stats, preserving aggressive and defensive ratings", () => {
      const mockDbRow = {
        id: "mem-oinkie-uuid",
        ign: "Oinkie",
        discord_name: "oinkie5",
        main_class: "High Wizard",
        status: "Active",
        rank: "Member",
        role: "DPS",
        member_stats: [
          {
            source: "member_edit",
            stats: {
              hp: 142742,
              gearRating: 68061,
              patk: 870,
              matk: 5523,
              defense: 783,
              magicDefense: 499,
              aggressive: 821,
              defensive: 763,
              proof_status: "approved"
            },
            captured_at: "2026-11-04T09:36:42Z"
          },
          {
            source: "official_csv_import",
            stats: {
              hp: 97677,
              gearRating: 66549,
              patk: 804,
              matk: 3820,
              defense: 615,
              magicDefense: 380
            },
            captured_at: "2026-11-03T08:59:18Z"
          }
        ]
      };

      const normalized = normalizeMemberRow(mockDbRow);
      expect(normalized.stats.aggressive).toBe(821);
      expect(normalized.stats.defensive).toBe(763);
      expect(normalized.stats.hp).toBe(142742);
      expect(normalized.stats.gearRating).toBe(68061);
      expect(normalized.pendingProofUrl).toBeNull();
    });

    it("28. Partial stat update preserves previousStats when latest snapshot has source: 'member_proof'", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "u-oinkie", username: "oinkie", discordName: "oinkie#0001", ign: "Oinkie", discordId: "386404730953269253", role: "member" }
      });

      vi.mocked(resolveAuthenticatedMemberRecord).mockResolvedValueOnce({
        member: { id: "mem-oinkie-uuid", ign: "Oinkie", guild_id: "guild-uuid" },
        error: null,
        status: 200
      } as any);

      let insertedPayload: any = null;
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "member_stats") {
          return {
            insert: vi.fn().mockImplementation((payload: any) => {
              insertedPayload = payload;
              return Promise.resolve({ error: null });
            }),
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            order: vi.fn().mockReturnThis(),
            limit: vi.fn().mockReturnThis(),
            maybeSingle: vi.fn().mockResolvedValue({
              data: {
                source: "member_proof",
                captured_at: "2026-11-05T10:00:00Z",
                stats: {
                  hp: 142742,
                  gearRating: 68061,
                  patk: 870,
                  matk: 5523,
                  defense: 783,
                  magicDefense: 499,
                  aggressive: 821,
                  defensive: 763,
                  title: "Archmage"
                }
              },
              error: null
            })
          };
        }
        if (table === "members") {
          return {
            update: vi.fn().mockReturnValue({
              eq: vi.fn().mockResolvedValue({ error: null })
            })
          };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stats: {
            hp: 145000
          }
        })
      });

      const res = await updateMemberStats(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertedPayload.stats.hp).toBe(145000);
      expect(insertedPayload.stats.gearRating).toBe(68061);
      expect(insertedPayload.stats.aggressive).toBe(821);
      expect(insertedPayload.stats.defensive).toBe(763);
      expect(insertedPayload.stats.title).toBe("Archmage");
    });

    it("29. normalizeMemberRow suppresses pendingProofUrl and pendingProofUrls when stats.proof_expired is true", () => {
      const mockExpiredRow = {
        id: "mem-expired-uuid",
        ign: "Oinkie",
        main_class: "High Wizard",
        role: "DPS",
        status: "Active",
        member_stats: [
          {
            source: "member_edit",
            screenshot_url: "proofs/mem-expired-uuid/stale.jpg",
            stats: {
              hp: 142742,
              gearRating: 68061,
              aggressive: 821,
              defensive: 763,
              proof_expired: true,
              proof_expired_at: "2026-11-15T20:00:00Z",
              screenshot_url: "proofs/mem-expired-uuid/stale.jpg",
              screenshot_urls: ["proofs/mem-expired-uuid/stale.jpg"]
            },
            captured_at: "2026-11-04T09:36:42Z"
          }
        ]
      };

      const normalized = normalizeMemberRow(mockExpiredRow);
      expect(normalized.stats.hp).toBe(142742);
      expect(normalized.stats.gearRating).toBe(68061);
      expect((normalized.stats as any).proof_expired).toBe(true);
      expect(normalized.pendingProofUrl).toBeNull();
      expect(normalized.pendingProofUrls).toEqual([]);
    });
  });
});


