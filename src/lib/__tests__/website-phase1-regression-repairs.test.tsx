import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

// Mocks for database and auth
const { mockSupabase } = vi.hoisted(() => ({
  mockSupabase: {
    from: vi.fn(),
    rpc: vi.fn()
  }
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth")>();
  return {
    ...actual,
    validateServerSession: vi.fn(),
    buildSessionFailureResponse: vi.fn((validatedSession: any) => {
      const { NextResponse } = require("next/server");
      return NextResponse.json(
        { success: false, error: validatedSession.error || "Authentication required." },
        { status: validatedSession.status || 401 }
      );
    })
  };
});

import { GET as getBenchmarks } from "@/app/api/benchmarks/route";
import { GET as getAdminRoles, POST as postAdminRoles } from "@/app/api/admin/roles/route";
import { BenchmarksView } from "@/src/features/benchmarks/BenchmarksView";
import { LunarisHeader } from "@/src/features/shared/LunarisHeader";
import { AdministratorManagementView } from "@/src/features/admin/AdministratorManagementView";
import { DEFAULT_CLASS_BENCHMARKS, calculateGuildClassPercentiles } from "@/src/lib/benchmarks";
import { CLASS_DISTRIBUTION_ORDER } from "@/src/features/shared/class-styles";
import { validateServerSession } from "@/src/lib/auth";
import type { AuthUser, Member } from "@/src/types";

describe("LUNARIS — Website Regression Repair (Phase 1)", () => {
  let mockValidateServerSession: any;

  const sampleMembers: Member[] = [
    {
      id: "mem-1",
      ign: "Kicmars",
      discord: "kicmars",
      discordId: "12345678901",
      mainClass: "Lord Knight",
      buildType: "Tank",
      joinDate: "2026-01-01",
      rank: "Officer",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "All-Rounder",
      stats: { hp: 300000, patk: 4000, defense: 1800, gearRating: 80000 },
      attendanceScore: 100,
      allocationScore: 90,
      performanceScore: 95
    },
    {
      id: "mem-2",
      ign: "Floor",
      discord: "floor_discord",
      discordId: "12345678902",
      mainClass: "High Priest",
      buildType: "Support",
      joinDate: "2026-11-03",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Sub Raid 1",
      notes: "",
      role: "Support",
      stats: { hp: 150000, matk: 3500, defense: 1200, gearRating: 66671 },
      attendanceScore: 100,
      allocationScore: 50,
      performanceScore: 80
    }
  ];

  const adminUser: AuthUser = {
    id: "admin-uuid",
    username: "officer_bob",
    ign: "OfficerBob",
    role: "admin",
    discordId: "99887766",
    discordName: "officer_bob"
  };

  const godAdminUser: AuthUser = {
    id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
    username: "meowi",
    ign: "meowi",
    role: "superadmin",
    canManageAdmins: true,
    discordId: "233825012019232768",
    discordName: "meowi"
  };

  beforeEach(async () => {
    vi.clearAllMocks();
    const authMod = await import("@/src/lib/auth");
    mockValidateServerSession = authMod.validateServerSession;

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "class_benchmarks") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockResolvedValue({
            data: DEFAULT_CLASS_BENCHMARKS.map((b) => ({
              id: b.id,
              class_name: b.className,
              build_type: b.buildType,
              role: b.role,
              requirements: b.requirements
            })),
            error: null
          })
        };
      }
      if (table === "guilds") {
        return {
          select: vi.fn().mockReturnThis(),
          limit: vi.fn().mockReturnThis(),
          maybeSingle: vi.fn().mockResolvedValue({
            data: { id: "43b55ccb-50e0-4482-8cb4-63670be1ebb7" },
            error: null
          })
        };
      }
      return { select: vi.fn().mockReturnThis(), eq: vi.fn().mockReturnThis() };
    });
  });

  // =========================================================================
  // FIX 1 — BENCHMARKS
  // =========================================================================
  describe("FIX 1 — Benchmarks API & Page Restoration", () => {
    it("GET /api/benchmarks returns HTTP 200 with all 15 supported classes", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: adminUser,
        member: { guild_id: "43b55ccb-50e0-4482-8cb4-63670be1ebb7" }
      });

      const req = new Request("http://localhost:3000/api/benchmarks");
      const res = await getBenchmarks(req);
      expect(res.status).toBe(200);

      const json = await res.json();
      expect(json.success).toBe(true);
      expect(Array.isArray(json.benchmarks)).toBe(true);
      expect(json.benchmarks.length).toBe(15);

      const returnedClasses = json.benchmarks.map((b: any) => b.className);
      CLASS_DISTRIBUTION_ORDER.forEach((c) => {
        expect(returnedClasses).toContain(c);
      });
    });

    it("GET /api/benchmarks returns HTTP 200 even when database is empty (safe baseline fallback)", async () => {
      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "class_benchmarks") {
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockResolvedValue({ data: [], error: null })
          };
        }
        return { select: vi.fn().mockReturnThis(), limit: vi.fn().mockReturnThis(), maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }) };
      });

      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: adminUser
      });

      const req = new Request("http://localhost:3000/api/benchmarks");
      const res = await getBenchmarks(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.success).toBe(true);
      expect(json.benchmarks.length).toBe(15);
    });

    it("renders BenchmarksView with all 15 classes in selector and correct member metrics", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={adminUser}
        />
      );

      expect(html).toContain("id=\"benchmark-class-selector\"");
      expect(html).toContain("Lord Knight (1 active member)");
      expect(html).toContain("High Priest (1 active member)");
      expect(html).toContain("Bard (0 active members)");
      expect(html).toContain("Kicmars");
    });
  });

  // =========================================================================
  // FIX 2 — VIEW AS MEMBER (RESPONSIVE BEHAVIOR)
  // =========================================================================
  describe("FIX 2 — Responsive View As Member Impersonation Selector", () => {
    it("enforces the same responsive breakpoint ('xl') between desktop selector and hamburger button", () => {
      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={adminUser}
          onViewAsMember={() => {}}
          guildMembers={sampleMembers}
        />
      );

      // 1. Desktop selector must use 'hidden xl:flex' so it hides at < xl
      expect(html).toContain("hidden xl:flex items-center gap-1.5 border-r border-blue-500/20 pr-2 2xl:pr-3");
      expect(html).toContain('id="admin-view-as-select"');
      expect(html).toContain('aria-label="View portal as member"');

      // 2. Hamburger button container must use 'xl:hidden' so it displays at < xl
      expect(html).toContain("relative xl:hidden");
      expect(html).toContain('id="lunaris-nav-trigger"');

      // 3. Navigation bar must use 'xl:flex'
      expect(html).toContain("hidden items-center gap-0.5 2xl:gap-1 xl:flex");
    });

    it("hides View As Member selector when user is not an administrator", () => {
      const normalUser: AuthUser = {
        ...adminUser,
        role: "member"
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={normalUser}
          onViewAsMember={() => {}}
          guildMembers={sampleMembers}
        />
      );

      expect(html).not.toContain('id="admin-view-as-select"');
      expect(html).not.toContain("View as:");
    });
  });

  // =========================================================================
  // FIX 3 — SUPERADMIN LABELS
  // =========================================================================
  describe("FIX 3 — Neutral SuperAdmin Presentation & Authority Guard", () => {
    it("displays solely 'SuperAdmin' on header and admins page with zero Owner badges", () => {
      const headerHtml = renderToStaticMarkup(
        <LunarisHeader
          activeView="roles"
          onViewChange={() => {}}
          authUser={godAdminUser}
        />
      );

      // Header must display 'SuperAdmin', never '(Owner)' or 'System Owner'
      expect(headerHtml).toContain("SuperAdmin");
      expect(headerHtml).not.toContain("SuperAdmin (Owner)");
      expect(headerHtml).not.toContain("Protected System Owner");

      const adminViewHtml = renderToStaticMarkup(
        <AdministratorManagementView authUser={godAdminUser} />
      );

      // Admins view must not render any Owner label
      expect(adminViewHtml).not.toContain("SuperAdmin (Owner)");
      expect(adminViewHtml).not.toContain("Protected System Owner");
      expect(adminViewHtml).not.toContain("System Owner");
      expect(adminViewHtml).not.toContain("Owner & Appointed");
      expect(adminViewHtml).not.toMatch(/>\s*Owner\s*</);
      expect(adminViewHtml).toContain("SuperAdmin");

      const fs = require("fs");
      const path = require("path");
      const adminViewSource = fs.readFileSync(
        path.resolve(process.cwd(), "src/features/admin/AdministratorManagementView.tsx"),
        "utf-8"
      );
      expect(adminViewSource).not.toContain("System Owner");
      expect(adminViewSource).not.toContain("Owner & Appointed");
    });

    it("preserves server authorization: only GodAdmin can appoint SuperAdmins", async () => {
      // 1. Regular SuperAdmin (non-GodAdmin) attempts to appoint a SuperAdmin -> 403
      const regularSuperAdmin: AuthUser = {
        id: "superadmin-uuid-2",
        username: "regular_super",
        discordName: "RegularSuper#0001",
        ign: "RegularSuper",
        role: "superadmin",
        discordId: "5544332211"
      };

      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: regularSuperAdmin,
        account: { id: "superadmin-uuid-2", username: "regular_super", role: "superadmin" }
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "web_accounts") {
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            maybeSingle: vi.fn().mockResolvedValue({
              data: { id: "target-account-id", username: "candidate", role: "admin", session_version: 1 },
              error: null
            })
          };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const promoteReq = new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "target-account-id",
          newRole: "superadmin"
        })
      });

      const res = await postAdminRoles(promoteReq);
      expect(res.status).toBe(403);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("system owner");
    });
  });
});
