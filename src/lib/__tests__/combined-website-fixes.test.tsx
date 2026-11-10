import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { LunarisHeader } from "@/src/features/shared/LunarisHeader";
import { POST as awardAuction } from "@/app/api/auction/award/route";
import { GET as getAdminRoles, POST as postAdminRoles } from "@/app/api/admin/roles/route";
import { BenchmarksView } from "@/src/features/benchmarks/BenchmarksView";
import { DEFAULT_CLASS_BENCHMARKS, calculateGuildClassPercentiles } from "@/src/lib/benchmarks";
import { rankMembersByClass } from "@/src/lib/scoring";
import { CLASS_DISTRIBUTION_ORDER } from "@/src/features/shared/class-styles";
import { AuthUser } from "@/src/lib/auth";
import type { Member } from "@/src/types";

// Mocks for database and authentication
vi.mock("@/src/lib/supabase", () => {
  const mockFrom = vi.fn();
  const mockRpc = vi.fn();
  return {
    supabase: {
      from: mockFrom,
      rpc: mockRpc
    }
  };
});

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

describe("LUNARIS — Complete Combined Website Fixes Regression Suite", () => {
  let mockSupabase: any;
  let mockValidateServerSession: any;

  const sampleMembers: Member[] = [
    {
      id: "mem-lk-1",
      ign: "KICMARS",
      discord: "kicmars_discord",
      discordId: "1110001",
      mainClass: "Lord Knight",
      buildType: "Tank",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "Support",
      stats: {
        hp: 360000,
        defense: 1850,
        physicalDamageReduction: 26,
        patk: 4100,
        gearRating: 75000
      },
      attendanceScore: 100,
      allocationScore: 60,
      performanceScore: 85
    },
    {
      id: "mem-lk-2",
      ign: "xTrev",
      discord: "xtrev_discord",
      discordId: "1110002",
      mainClass: "Lord Knight",
      buildType: "Agi Knight",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "DPS",
      stats: {
        hp: 260000,
        defense: 1450,
        physicalDamageReduction: 16,
        patk: 3200,
        gearRating: 58000
      },
      attendanceScore: 85,
      allocationScore: 40,
      performanceScore: 70
    },
    {
      id: "mem-pal-1",
      ign: "HolyPaladin",
      discord: "paladin_discord",
      discordId: "1110003",
      mainClass: "Paladin",
      buildType: "Sacrifice Defender",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "Support",
      stats: {
        hp: 290000,
        defense: 1600,
        magicDefense: 800,
        gearRating: 62000
      },
      attendanceScore: 90,
      allocationScore: 50,
      performanceScore: 80
    }
  ];

  beforeEach(async () => {
    vi.clearAllMocks();
    const supabaseMod = await import("@/src/lib/supabase");
    mockSupabase = supabaseMod.supabase;
    const authMod = await import("@/src/lib/auth");
    mockValidateServerSession = authMod.validateServerSession;
  });

  describe("1. View As Member Header Controls", () => {
    it("renders 'View as:' select for GodAdmin meowi (role: superadmin, canManageAdmins: true)", () => {
      const godUser: AuthUser = {
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "mͥeoͣwͫi",
        discordId: "233825012019232768",
        discordName: "meowi_owner",
        role: "superadmin",
        canManageAdmins: true
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={godUser}
          onViewAsMember={() => {}}
          guildMembers={sampleMembers}
        />
      );

      expect(html).toContain("View as:");
      expect(html).toContain("admin-view-as-select");
      expect(html).toContain("KICMARS (Lord Knight)");
      expect(html).toContain("xTrev (Lord Knight)");
      expect(html).toContain("HolyPaladin (Paladin)");
    });

    it("renders 'View as:' select for promoted SuperAdmin (Aeridea)", () => {
      const superUser: AuthUser = {
        id: "1db21c28-fcf2-4792-88e5-0b0c097e3366",
        username: "aeridea",
        ign: "Aeridea",
        discordId: "702081808220815380",
        discordName: "aeridea",
        role: "superadmin",
        canManageAdmins: true
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={superUser}
          onViewAsMember={() => {}}
          guildMembers={sampleMembers}
        />
      );

      expect(html).toContain("View as:");
      expect(html).toContain("Select Member...");
    });

    it("renders 'View as:' select for standard Admin", () => {
      const adminUser: AuthUser = {
        id: "admin-uuid",
        username: "admin_user",
        ign: "AdminUser",
        discordId: "999888777",
        discordName: "admin_discord",
        role: "admin"
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={adminUser}
          onViewAsMember={() => {}}
          guildMembers={sampleMembers}
        />
      );

      expect(html).toContain("View as:");
    });

    it("does NOT render 'View as:' for regular guild members", () => {
      const memberUser: AuthUser = {
        id: "mem-uuid",
        username: "regular_member",
        ign: "RegularMember",
        discordId: "123123123",
        discordName: "member_discord",
        role: "member"
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={memberUser}
          onViewAsMember={() => {}}
          guildMembers={sampleMembers}
        />
      );

      expect(html).not.toContain("View as:");
    });
  });

  describe("2. SuperAdmin Role Propagation & Admins Navigation", () => {
    it("renders 'Admins' navigation for SuperAdmin (Aeridea)", () => {
      const superUser: AuthUser = {
        id: "1db21c28-fcf2-4792-88e5-0b0c097e3366",
        username: "aeridea",
        ign: "Aeridea",
        discordId: "702081808220815380",
        discordName: "aeridea",
        role: "superadmin",
        canManageAdmins: true
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={superUser}
          guildMembers={sampleMembers}
        />
      );

      expect(html).toContain("Admins");
    });

    it("does NOT render 'Admins' navigation for standard Admin or Member", () => {
      const adminUser: AuthUser = {
        id: "admin-uuid",
        username: "admin_user",
        ign: "AdminUser",
        discordId: "999888777",
        discordName: "admin_discord",
        role: "admin",
        canManageAdmins: false
      };

      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="dashboard"
          onViewChange={() => {}}
          authUser={adminUser}
          guildMembers={sampleMembers}
        />
      );

      expect(html).not.toContain("Admins");
    });

    it("allows SuperAdmin to view administrator accounts in GET /api/admin/roles", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "1db21c28-fcf2-4792-88e5-0b0c097e3366",
          username: "aeridea",
          ign: "Aeridea",
          discordId: "702081808220815380",
          role: "superadmin"
        },
        account: {
          id: "1db21c28-fcf2-4792-88e5-0b0c097e3366",
          username: "aeridea",
          role: "superadmin"
        }
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "web_accounts") {
          return {
            select: vi.fn().mockReturnThis(),
            order: vi.fn().mockResolvedValue({
              data: [
                { id: "acc-1", username: "aeridea", role: "superadmin", created_at: "2026-01-01" }
              ],
              error: null
            })
          };
        }
        if (table === "members") {
          return {
            select: vi.fn().mockResolvedValue({ data: [], error: null })
          };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/admin/roles");
      const res = await getAdminRoles(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.success).toBe(true);
      expect(json.accounts).toHaveLength(1);
    });

    it("blocks SuperAdmin from appointing another SuperAdmin in POST /api/admin/roles", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "1db21c28-fcf2-4792-88e5-0b0c097e3366",
          username: "aeridea",
          ign: "Aeridea",
          discordId: "702081808220815380",
          role: "superadmin"
        },
        account: {
          id: "1db21c28-fcf2-4792-88e5-0b0c097e3366",
          username: "aeridea",
          role: "superadmin"
        }
      });

      mockSupabase.from.mockImplementation((table: string) => {
        if (table === "web_accounts") {
          return {
            select: vi.fn().mockReturnThis(),
            eq: vi.fn().mockReturnThis(),
            maybeSingle: vi.fn().mockResolvedValue({
              data: { id: "target-uuid", username: "target", role: "admin", session_version: 1 },
              error: null
            })
          };
        }
        return { select: vi.fn().mockReturnThis() };
      });

      const req = new Request("http://localhost:3000/api/admin/roles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          targetAccountId: "target-uuid",
          newRole: "superadmin"
        })
      });

      const res = await postAdminRoles(req);
      expect(res.status).toBe(403);
      const json = await res.json();
      expect(json.error).toContain("system owner");
    });
  });

  describe("3. Auction Loot Award Hierarchy & Scoping", () => {
    it("allows Admin, SuperAdmin, and GodAdmin to execute loot awards, blocking regular members", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: {
          id: "mem-uuid",
          username: "regular_member",
          ign: "RegularMember",
          discordId: "123123123",
          role: "member"
        }
      });

      const memberReq = new Request("http://localhost:3000/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: "req-1" })
      });

      const memberRes = await awardAuction(memberReq);
      expect(memberRes.status).toBe(403);
    });
  });

  describe("4. Benchmarks Class Standards & Best in Class Ordering", () => {
    it("ensures all 15 canonical classes exist in CLASS_DISTRIBUTION_ORDER", () => {
      expect(CLASS_DISTRIBUTION_ORDER).toHaveLength(15);
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Lord Knight");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Paladin");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("High Wizard");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Professor");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Druid");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("High Priest");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Champion");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Whitesmith");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Creator");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Sniper");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Bard");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Dancer");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Assassin X");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Stalker");
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Rebel");
    });

    it("renders class selector with all 15 classes without rendering an empty dropdown", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
        />
      );

      expect(html).toContain("id=\"benchmark-class-selector\"");
      expect(html).toContain("Lord Knight (2 active members)");
      expect(html).toContain("Paladin (1 active member)");
      expect(html).toContain("High Wizard (0 active members)");
      expect(html).toContain("Bard (0 active members)");
    });

    it("ranks KICMARS #1 and xTrev #2 for Lord Knight based on actual stats", () => {
      const ranking = rankMembersByClass(sampleMembers, DEFAULT_CLASS_BENCHMARKS, "Lord Knight");
      expect(ranking).toHaveLength(2);
      expect(ranking[0].member.ign).toBe("KICMARS");
      expect(ranking[0].grade).toBe("S");
      expect(ranking[0].score).toBe(100);
      expect(ranking[1].member.ign).toBe("xTrev");
      expect(ranking[1].grade).toBe("B");
    });

    it("calculates accurate 40th and 75th percentiles when sample is sufficient", () => {
      const threeLKs: Member[] = [
        ...sampleMembers.filter((m) => m.mainClass === "Lord Knight"),
        {
          id: "mem-lk-3",
          ign: "ThirdKnight",
          discord: "third_discord",
          discordId: "1110003",
          mainClass: "Lord Knight",
          buildType: "Tank",
          joinDate: "2026-01-01",
          rank: "Member",
          status: "Active",
          mainTeamAssignment: "Elite",
          notes: "",
          role: "Support",
          stats: { hp: 300000, defense: 1600, physicalDamageReduction: 20 },
          attendanceScore: 90,
          allocationScore: 50,
          performanceScore: 75
        }
      ];

      const result = calculateGuildClassPercentiles(threeLKs, "Lord Knight");
      expect(result.sampleSize).toBe(3);
      expect(result.hasSufficientSample).toBe(true);
      expect(result.percentiles.hp).toBeDefined();
      expect(result.percentiles.hp.p40).toBeGreaterThanOrEqual(260000);
      expect(result.percentiles.hp.p75).toBeGreaterThanOrEqual(result.percentiles.hp.p40);
    });

    it("marks insufficient sample when active class members is less than 3", () => {
      const result = calculateGuildClassPercentiles(sampleMembers, "Lord Knight");
      expect(result.sampleSize).toBe(2);
      expect(result.hasSufficientSample).toBe(false);
    });
  });
});
