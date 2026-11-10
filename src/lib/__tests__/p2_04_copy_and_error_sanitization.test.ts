/**
 * TASK-P2-04 Integration & Verification Suite
 * Next.js Portal & API Copy, Error Messages & Terminology Cleanup
 *
 * Covers findings:
 * - B01-F09: Auth route error sanitization & leak prevention
 * - B13-F07: Authentication (401) vs Authorization (403) distinct messaging & service unavailable (503)
 * - B14-F07: Scanner refine screen advice, leave footer & job-change temporary review copy
 * - B15-F17: Roster sync, auction award attribution & telemetry suppression copy
 * - B16-F11: Portal sign-in natural wording & 150-cap claim removal
 * - B17-F10: Member portal terminology, targets & item catalog copy
 * - B18-F07: Member deletion prompt & unassigned party copy
 * - B19-F11: Roster "Full" display, lane subtitles & absence copy
 * - B20-F12: Auction award attribution, queue label, benchmark percentiles & accessibility attributes
 */

import { describe, it, expect, vi, beforeEach } from "vitest";

// 1. Module imports
import { validateServerSession, type AuthUser } from "@/src/lib/auth";
import { getTacticalRaidGroups } from "@/src/features/shared/tactical-helpers";
import { POST as postRosterSyncSheet } from "@/app/api/roster/sync-sheet/route";
import { POST as postLogin } from "@/app/api/auth/login/route";
import { POST as postRegister } from "@/app/api/auth/register/route";
import { POST as postOtp } from "@/app/api/auth/otp/route";
import { POST as postScan } from "@/app/api/member/stats/scan/route";
import { POST as postJobChange } from "@/app/api/member/job-change/route";
import { POST as postTelemetry } from "@/app/api/telemetry/activity/route";
import { POST as postAdminMemberCreate } from "@/app/api/admin/member/create/route";
import { POST as postAdminMemberDelete } from "@/app/api/admin/member/delete/route";
import { POST as postAdminMemberUpdate } from "@/app/api/admin/member/update/route";
import { GET as getAdminLogs } from "@/app/api/admin/logs/route";
import { GET as getAdminJobChange } from "@/app/api/admin/job-change/route";

const mockAdminUser: AuthUser = {
  id: "u-admin-1",
  username: "adminuser",
  ign: "AdminTester",
  discordId: "111222333444555666",
  discordName: "AdminTester#0001",
  role: "admin"
};

const mockMemberUser: AuthUser = {
  id: "u-member-1",
  username: "memberuser",
  ign: "MemberTester",
  discordId: "777888999000111222",
  discordName: "MemberTester#0001",
  role: "member"
};

// Mock external services to isolate route execution
vi.mock("@/src/lib/supabase", () => {
  const memberRecord = { id: "m-1", ign: "MemberTester", main_class: "Sniper", discord_id: null };

  const memberBuilder: any = {
    select: vi.fn().mockReturnThis(),
    eq: vi.fn().mockReturnThis(),
    ilike: vi.fn().mockReturnThis(),
    limit: vi.fn().mockResolvedValue({
      data: [memberRecord],
      error: null
    }),
    update: vi.fn().mockReturnValue({
      eq: vi.fn().mockResolvedValue({ error: null })
    })
  };

  const rosterBuilder: any = {
    select: vi.fn().mockReturnThis(),
    order: vi.fn().mockReturnThis(),
    limit: vi.fn().mockReturnThis(),
    maybeSingle: vi.fn().mockResolvedValue({
      data: { id: "test-roster-1", name: "Roster 1", updated_at: new Date().toISOString() },
      error: null
    })
  };

  const defaultBuilder: any = {
    select: vi.fn().mockReturnThis(),
    eq: vi.fn().mockReturnThis(),
    order: vi.fn().mockReturnThis(),
    limit: vi.fn().mockReturnThis(),
    insert: vi.fn().mockResolvedValue({ error: null }),
    update: vi.fn().mockReturnThis()
  };

  return {
    supabase: {
      from: vi.fn((table: string) => {
        if (table === "members") return memberBuilder;
        if (table === "rosters") return rosterBuilder;
        return defaultBuilder;
      }),
      rpc: vi.fn().mockResolvedValue({
        data: { allowed: true, remaining: 10, attempt_count: 1 },
        error: null
      })
    }
  };
});

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    validateServerSession: vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      user: {
        id: "u-admin-1",
        username: "adminuser",
        ign: "AdminTester",
        discordId: "111222333444555666",
        discordName: "AdminTester#0001",
        role: "admin"
      }
    })
  };
});

describe("TASK-P2-04: API Error Sanitization & Copy Cleanup", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // ===========================================================================
  // Step 2.4A: API Error & Status Copy (B01-F09, B13-F07, B14-F07, B15-F17)
  // ===========================================================================
  describe("Step 2.4A: API Error Sanitization & Truthful Status Messages", () => {
    it("B01-F09: POST /api/auth/login sanitizes unexpected internal errors without leaking exceptions", async () => {
      // Force unexpected error during body parsing
      const req = new Request("http://localhost:3000/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "invalid-json"
      });

      const res = await postLogin(req);
      const json = await res.json();

      expect(res.status).toBe(400); // Handled by body parser type guard
      expect(json.success).toBe(false);
      // Ensure zero internal stack or module paths leak
      expect(JSON.stringify(json)).not.toMatch(/node_modules|at\s|Error:/);
    });

    it("B13-F07: validateServerSession returns distinct 401 unauthenticated and 403 forbidden messages with accurate officer requirements", async () => {
      const { validateServerSession: realValidate, createSessionToken } = await vi.importActual<any>("@/src/lib/auth");

      // Test 401 - Unauthenticated / missing session
      const unauthResult = await realValidate({ token: null });
      expect(unauthResult.ok).toBe(false);
      expect(unauthResult.status).toBe(401);
      expect(unauthResult.code).toBe("unauthenticated");
      expect(unauthResult.error).toBe("Sign in to continue.");

      // Test 401 - Revoked token
      const revokedResult = await realValidate({ token: "revoked.dummy.token" });
      expect(revokedResult.ok).toBe(false);
      expect(revokedResult.status).toBe(401);
      expect(unauthResult.error).not.toContain("Unauthorized:");

      const origFetch = global.fetch;
      const prevBotToken = process.env.DISCORD_BOT_TOKEN;
      process.env.DISCORD_BOT_TOKEN = "test_bot_token";
      global.fetch = vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          user: { id: "777888999000111222", username: "memberuser" },
          roles: ["999999999999999999"] // regular member role
        })
      } as any);

      try {
        const memberRecord = {
          id: "m-1",
          ign: "MemberTester",
          main_class: "Sniper",
          discord_id: "777888999000111222",
          status: "Active",
          rank: "Member",
          main_team_assignment: "Sub"
        };
        const accountRecord = {
          id: "u-member-1",
          username: "memberuser",
          ign: "MemberTester",
          role: "member",
          discord_id: "777888999000111222",
          session_version: 1
        };

        const mockSupabaseMember: any = {
          from: vi.fn((table: string) => {
            const dataRow = table === "members" ? memberRecord : accountRecord;
            return {
              select: vi.fn().mockReturnThis(),
              eq: vi.fn().mockReturnThis(),
              ilike: vi.fn().mockReturnThis(),
              limit: vi.fn().mockReturnThis(),
              maybeSingle: vi.fn().mockResolvedValue({ data: dataRow, error: null }),
              single: vi.fn().mockResolvedValue({ data: dataRow, error: null }),
              update: vi.fn().mockReturnValue({
                eq: vi.fn().mockResolvedValue({ error: null })
              })
            };
          })
        };

        // Test 403 - Member attempting admin/officer route (forbidden_admin_only)
        const memberToken = createSessionToken(mockMemberUser, 1);
        const memberAdminResult = await realValidate({
          token: memberToken,
          requireAdmin: true,
          supabaseClient: mockSupabaseMember
        });
        expect(memberAdminResult.ok).toBe(false);
        expect(memberAdminResult.status).toBe(403);
        expect(memberAdminResult.code).toBe("forbidden_admin_only");
        expect(memberAdminResult.error).toBe("Officer access is required.");

        // Test 403 - Officer role revoked (wasPreviouslyAdmin)
        const demotedToken = createSessionToken({
          ...mockAdminUser,
          id: "u-member-1",
          discordId: "777888999000111222",
          sessionVersion: 1
        }, 1);
        const revokedOfficerResult = await realValidate({
          token: demotedToken,
          requireAdmin: true,
          supabaseClient: mockSupabaseMember
        });
        expect(revokedOfficerResult.ok).toBe(false);
        expect(revokedOfficerResult.status).toBe(403);
        expect(revokedOfficerResult.code).toBe("officer_role_revoked");
        expect(revokedOfficerResult.error).toBe(
          "Your officer privileges are no longer active. Officer access is required."
        );
      } finally {
        global.fetch = origFetch;
        process.env.DISCORD_BOT_TOKEN = prevBotToken;
      }
    });

    it("B01-F09: OAuth callback redirects with generic discord_unavailable when credentials are unconfigured and AuthView displays safe copy", async () => {
      const { GET: getCallback } = await import("@/app/api/auth/discord/callback/route");
      const { createSignedOAuthState } = await import("@/src/lib/auth");
      const { resolveAuthError } = await import("@/src/components/AuthView");
      const { NextRequest } = await import("next/server");

      const prevId = process.env.DISCORD_CLIENT_ID;
      const prevSecret = process.env.DISCORD_CLIENT_SECRET;
      process.env.DISCORD_CLIENT_ID = "";
      process.env.DISCORD_CLIENT_SECRET = "";

      try {
        const state = createSignedOAuthState("http://localhost:3000/api/auth/discord/callback");
        const req = new NextRequest("http://localhost:3000/api/auth/discord/callback?code=mockcode&state=" + encodeURIComponent(state), {
          headers: {
            cookie: `lunaris_oauth_state=${state}`
          }
        });

        const res = await getCallback(req);
        expect(res.status).toBe(302);
        const location = res.headers.get("location") || "";
        expect(location).toContain("/?error=discord_unavailable");
        // Ensure internal environment variable names or credentials never leak into redirect URL
        expect(location).not.toContain("missing_discord_client_secret");
        expect(location).not.toContain("DISCORD_CLIENT_SECRET");

        // Verify frontend AuthView error handler displays safe copy and activates PIN fallback
        const displayed = resolveAuthError("discord_unavailable");
        expect(displayed).toEqual({
          message: "Discord sign-in is temporarily unavailable. Use a PIN or password.",
          mode: "pin"
        });

        // Verify legacy codes also safely map without leaking internals
        expect(resolveAuthError("oauth_unconfigured")).toEqual({
          message: "Discord sign-in is temporarily unavailable. Use a PIN or password.",
          mode: "pin"
        });
      } finally {
        process.env.DISCORD_CLIENT_ID = prevId;
        process.env.DISCORD_CLIENT_SECRET = prevSecret;
      }
    });

    it("B13-F07: Admin endpoints return 503 'The service is unavailable. Try again later.' when database is unconfigured", async () => {
      const supabaseModule = await import("@/src/lib/supabase");
      const spy = vi.spyOn(supabaseModule, "supabase", "get").mockReturnValue(null as any);

      try {
        const req = new Request("http://localhost:3000/api/admin/member/create", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ign: "TestUser", mainClass: "Paladin" })
        });

        const resCreate = await postAdminMemberCreate(req);
        const jsonCreate = await resCreate.json();
        expect(resCreate.status).toBe(503);
        expect(jsonCreate.error).toBe("The service is unavailable. Try again later.");

        const resDelete = await postAdminMemberDelete(req);
        const jsonDelete = await resDelete.json();
        expect(resDelete.status).toBe(503);
        expect(jsonDelete.error).toBe("The service is unavailable. Try again later.");

        const resUpdate = await postAdminMemberUpdate(req);
        const jsonUpdate = await resUpdate.json();
        expect(resUpdate.status).toBe(503);
        expect(jsonUpdate.error).toBe("The service is unavailable. Try again later.");

        const resLogs = await getAdminLogs(new Request("http://localhost:3000/api/admin/logs"));
        const jsonLogs = await resLogs.json();
        expect(resLogs.status).toBe(503);
        expect(jsonLogs.error).toBe("The service is unavailable. Try again later.");

        const resJob = await getAdminJobChange(new Request("http://localhost:3000/api/admin/job-change"));
        const jsonJob = await resJob.json();
        expect(resJob.status).toBe(503);
        expect(jsonJob.error).toBe("The service is unavailable. Try again later.");

        // B01-F09: Auth routes also return sanitized 503 instead of leaking "Database unconfigured"
        const reqLogin = new Request("http://localhost:3000/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ identifier: "TestUser", password: "Password123!" })
        });
        const resAuthLogin = await postLogin(reqLogin);
        const jsonAuthLogin = await resAuthLogin.json();
        expect(resAuthLogin.status).toBe(503);
        expect(jsonAuthLogin.error).toBe("The service is unavailable. Try again later.");

        const reqRegister = new Request("http://localhost:3000/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ign: "TestUser", password: "Password123!", code: "123456" })
        });
        const resAuthReg = await postRegister(reqRegister);
        const jsonAuthReg = await resAuthReg.json();
        expect(resAuthReg.status).toBe(503);
        expect(jsonAuthReg.error).toBe("The service is unavailable. Try again later.");

        const reqOtp = new Request("http://localhost:3000/api/auth/otp", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code: "123456" })
        });
        const resAuthOtp = await postOtp(reqOtp);
        const jsonAuthOtp = await resAuthOtp.json();
        expect(resAuthOtp.status).toBe(503);
        expect(jsonAuthOtp.error).toBe("The service is unavailable. Try again later.");
      } finally {
        spy.mockRestore();
      }
    });

    it("B14-F07: POST /api/member/stats/scan returns clean refine screen advice without false route-level retention claims", async () => {
      const prevEnv = process.env.GEMINI_API_KEYS;
      process.env.GEMINI_API_KEYS = "test-gemini-key";

      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: mockMemberUser
      });

      const req = new Request("http://localhost:3000/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        })
      });

      // Mock fetch to Google Gemini returning is_refine_screen: true
      const origFetch = global.fetch;
      global.fetch = vi.fn().mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          candidates: [
            {
              content: {
                parts: [
                  {
                    text: JSON.stringify({
                      is_refine_screen: true,
                      hp: 0,
                      base_atk: 0
                    })
                  }
                ]
              }
            }
          ]
        })
      } as any);

      try {
        const res = await postScan(req);
        const json = await res.json();

        expect(res.status).toBe(200);
        expect(json.isRefineScreen).toBe(true);
        expect(json.tipMessage).toBe(
          "This is the Refine screen. Upload the Enhance or Inventory screen to scan equipment enhancements."
        );
        expect(json.tipMessage).not.toContain("Previous enhancements were kept");
      } finally {
        global.fetch = origFetch;
        process.env.GEMINI_API_KEYS = prevEnv;
      }
    });

    it("B14-F07: POST /api/member/job-change uses temporary skill review text instead of claiming permanent confirmation", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: mockMemberUser
      });

      const req = new Request("http://localhost:3000/api/member/job-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          requestedClass: "Paladin",
          reason: "Need for ultimate skill rotation"
        })
      });

      const res = await postJobChange(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.message).toBe("Class changed to Paladin for temporary skill use.");
      expect(json.message).not.toContain("instantly swapped");
    });

    it("B15-F17: POST /api/roster/sync-sheet returns truthful datastore copy while preserving syncedAt client contract", async () => {
      const res = await postRosterSyncSheet();
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.message).toBe("Current roster loaded.");
      expect(json.message).not.toContain("Supabase primary data store");
      expect(typeof json.syncedAt).toBe("string"); // Preserves machine-readable client contract
    });

    it("B15-F17: POST /api/telemetry/activity suppresses cosmetic clicks with truthful 'No activity recorded.'", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: mockMemberUser
      });

      const req = new Request("http://localhost:3000/api/telemetry/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          events: [
            {
              action: "NAVIGATE_TAB",
              target: "attendance-tab"
            }
          ]
        })
      });

      const res = await postTelemetry(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.count).toBe(0);
      expect(json.notice).toBe("No activity recorded.");
      expect(json.notice).not.toContain("Cosmetic telemetry suppressed");
    });
  });

  // ===========================================================================
  // Step 2.4C: Roster & Tactical Group Terminology (B19-F11)
  // ===========================================================================
  describe("Step 2.4C: Roster & Tactical Group Terminology", () => {
    it("B19-F11: getTacticalRaidGroups returns clean non-military lane subtitles for GL and WOE", () => {
      // Guild League Elite groups (warMode, isElite, totalParties)
      const glElite = getTacticalRaidGroups("GL", true, 12);
      expect(glElite[0].subtitle).toBe("Top lane parties 1–4");
      expect(glElite[1].subtitle).toBe("Mid lane parties 1–4");
      expect(glElite[2].subtitle).toBe("Bot lane parties 1–4");

      // War of Emperium Elite groups
      const woeElite = getTacticalRaidGroups("WOE", true, 12);
      expect(woeElite[0].subtitle).toBe("Alpha and Bravo parties");
      expect(woeElite[1].subtitle).toBe("Charlie and Delta parties");

      // Verify elimination of military jargon
      for (const group of [...glElite, ...woeElite]) {
        expect(group.subtitle).not.toMatch(/Assault Battalions|Citadel Defense & Flex|Strike & Support Squads/);
      }
    });
  });

  // ===========================================================================
  // Step 2.4B & 2.4C: UI Component Truthful Copy & Accessibility Verification
  // ===========================================================================
  describe("Component Truthful Outcomes & Accessibility Attributes", () => {
    it("B16-F11 & B18-F07: preserves stable component interface contracts", async () => {
      const { AuthView } = await import("@/src/components/AuthView");
      expect(AuthView).toBeDefined();

      const { MembersView } = await import("@/src/features/members/MembersView");
      expect(MembersView).toBeDefined();

      const { RosterView } = await import("@/src/features/roster/RosterView");
      expect(RosterView).toBeDefined();

      const { AuctionView } = await import("@/src/features/auction/AuctionView");
      expect(AuctionView).toBeDefined();

      const { BenchmarksView } = await import("@/src/features/benchmarks/BenchmarksView");
      expect(BenchmarksView).toBeDefined();
    });

    it("B16-F11, B17-F10, B18-F07: verifies sanitized portal and member copy across active source files", async () => {
      const fs = await import("fs");
      const path = await import("path");

      // AuthView.tsx verification
      const authViewContent = fs.readFileSync(path.resolve("src/components/AuthView.tsx"), "utf-8");
      expect(authViewContent).toContain("LUNARIS Guild Portal");
      expect(authViewContent).toContain("Sign in with your guild account.");
      expect(authViewContent).not.toMatch(/150-cap|COMMAND PORTAL|Vercel environment/);

      // MemberPortalView.tsx verification
      const portalContent = fs.readFileSync(path.resolve("src/components/MemberPortalView.tsx"), "utf-8");
      expect(portalContent).toContain("Character stats and targets");
      expect(portalContent).toContain("Guild stat targets");
      expect(portalContent).toContain("Difference");
      expect(portalContent).toContain("Tell officers when you cannot attend.");
      expect(portalContent).not.toMatch(/Variance Delta|Benchmark Audit|Respec Desk|1556059862306259025/);

      // MembersView.tsx & MemberDetailModal.tsx verification
      const membersContent = fs.readFileSync(path.resolve("src/features/members/MembersView.tsx"), "utf-8");
      expect(membersContent).toContain("Remove this member from the guild roster?");
      expect(membersContent).toContain("Guild members");
      expect(membersContent).toContain("Discord user ID");
      expect(membersContent).not.toMatch(/purges them from the local roster|Snowflake ID/);

      const modalContent = fs.readFileSync(path.resolve("src/features/shared/MemberDetailModal.tsx"), "utf-8");
      expect(modalContent).toContain("This member has no active party assignment.");
      expect(modalContent).not.toContain("Guild Reserves (Bench / Unassigned)");
    });

    it("B19-F11 & B20-F12: verifies roster truthful status, auction labels and accessibility attributes", async () => {
      const fs = await import("fs");
      const path = await import("path");

      // RosterView.tsx verification
      const rosterContent = fs.readFileSync(path.resolve("src/features/roster/RosterView.tsx"), "utf-8");
      expect(rosterContent).toContain("All five slots are filled.");
      expect(rosterContent).toContain("Full");
      expect(rosterContent).toContain("No absence flags found");
      expect(rosterContent).toContain("Save lineup");
      expect(rosterContent).toContain("Export Sub Team PNG");
      expect(rosterContent).not.toMatch(/Save lineup to Supabase|Auto-syncing\.\.\.|Export Sub Corps PNG|All active members are available/);

      // AuctionView.tsx verification
      const auctionContent = fs.readFileSync(path.resolve("src/features/auction/AuctionView.tsx"), "utf-8");
      expect(auctionContent).toContain("Recorded guild loot awards");
      expect(auctionContent).toContain("Loot Queue:");
      expect(auctionContent).toContain("Awards unit 1 and rotates remaining units to queue tail");
      expect(auctionContent).toContain("Guild Records:");
      expect(auctionContent).toContain("Updates award status in guild auction records");
      expect(auctionContent).toContain('aria-label="Refresh auction queue"');
      expect(auctionContent).toContain('aria-label={`Drag to reorder ${ign}`}');
      expect(auctionContent).not.toMatch(/Awarded via Discord \/auction|Refresh queue from Supabase|Supabase: Awards unit 1/);

      // DashboardView.tsx verification
      const dashboardContent = fs.readFileSync(path.resolve("src/features/dashboard/DashboardView.tsx"), "utf-8");
      expect(dashboardContent).toContain("aria-expanded={!isEventsMinimized}");
      expect(dashboardContent).toContain('aria-label={isEventsMinimized ? "Expand events list" : "Minimize events list"}');
      expect(dashboardContent).toContain("aria-expanded={!isRosterPreviewMinimized}");

      // AttendanceView.tsx verification
      const attendanceContent = fs.readFileSync(path.resolve("src/features/attendance/AttendanceView.tsx"), "utf-8");
      expect(attendanceContent).toContain('aria-label="Close sheet"');

      // BenchmarksView.tsx verification
      const benchmarksContent = fs.readFileSync(path.resolve("src/features/benchmarks/BenchmarksView.tsx"), "utf-8");
      expect(benchmarksContent).toContain("Class stat targets (40th and 75th percentiles) for active guild members.");
    });
  });
});
