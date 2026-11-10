import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { BenchmarksView } from "@/src/features/benchmarks/BenchmarksView";
import {
  DEFAULT_CLASS_BENCHMARKS,
  SUPPORTED_BENCHMARK_METRICS,
  calculateGuildClassPercentiles,
  buildBenchmarksFromMembers
} from "@/src/lib/benchmarks";
import { CLASS_DISTRIBUTION_ORDER } from "@/src/features/shared/class-styles";
import type { AuthUser } from "@/src/lib/auth";
import type { ClassBenchmark, ClassName, Member } from "@/src/types";

describe("Class Standards and Recommended Benchmarks System", () => {
  const sampleMembers: Member[] = [
    {
      id: "m-pal-1",
      ign: "Koreanimport",
      discord: "koreanimport.",
      discordId: "12345678901",
      mainClass: "Paladin",
      buildType: "Sacrifice Defender",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "All-Rounder",
      stats: {
        hp: 200833,
        patk: 3202,
        matk: 1043,
        defense: 1600,
        magicDefense: 850,
        physicalDamageReduction: 22,
        gearRating: 61908
      },
      attendanceScore: 100,
      allocationScore: 50,
      performanceScore: 77
    },
    {
      id: "m-pal-2",
      ign: "HolyShield",
      discord: "holyshield",
      discordId: "12345678902",
      mainClass: "Paladin",
      buildType: "Sacrifice Defender",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "All-Rounder",
      stats: {
        hp: 290000,
        patk: 3100,
        matk: 1000,
        defense: 1700,
        magicDefense: 900,
        physicalDamageReduction: 25,
        gearRating: 63000
      },
      attendanceScore: 95,
      allocationScore: 40,
      performanceScore: 82
    },
    {
      id: "m-pal-3",
      ign: "AegisWall",
      discord: "aegiswall",
      discordId: "12345678903",
      mainClass: "Paladin",
      buildType: "Sacrifice Defender",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Sub Raid 1",
      notes: "",
      role: "All-Rounder",
      stats: {
        hp: 310000,
        patk: 3300,
        matk: 1100,
        defense: 1800,
        magicDefense: 950,
        physicalDamageReduction: 28,
        gearRating: 65000
      },
      attendanceScore: 90,
      allocationScore: 30,
      performanceScore: 88
    },
    {
      id: "m-lk-1",
      ign: "Kicmars",
      discord: "kicmars",
      discordId: "12345678904",
      mainClass: "Lord Knight",
      buildType: "Frontline Tank",
      joinDate: "2026-01-01",
      rank: "Officer",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "All-Rounder",
      stats: {
        hp: 320000,
        patk: 4100,
        defense: 1650,
        physicalDamageReduction: 24,
        gearRating: 62000
      },
      attendanceScore: 100,
      allocationScore: 80,
      performanceScore: 95
    }
  ];

  const adminUser: AuthUser = {
    id: "admin-uuid-1",
    ign: "admin_user",
    username: "admin_user",
    discordId: "11111111111",
    discordName: "AdminUser",
    role: "admin"
  };

  const superAdminUser: AuthUser = {
    id: "superadmin-uuid-1",
    ign: "meowi",
    username: "meowi",
    discordId: "22222222222",
    discordName: "Meowi",
    role: "superadmin"
  };

  const ordinaryMember: AuthUser = {
    id: "member-uuid-1",
    ign: "guild_member",
    username: "guild_member",
    discordId: "33333333333",
    discordName: "GuildMember",
    role: "member"
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe("Part 1: Class Standards Selector and 15-Class Coverage", () => {
    it("provides baseline benchmarks for all 15 supported classes", () => {
      expect(DEFAULT_CLASS_BENCHMARKS).toHaveLength(15);
      const defaultNames = DEFAULT_CLASS_BENCHMARKS.map((b) => b.className);
      CLASS_DISTRIBUTION_ORDER.forEach((cName) => {
        expect(defaultNames).toContain(cName);
      });
    });

    it("renders class selector with all 15 classes and active member counts in dark navy styling", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={adminUser}
        />
      );

      // Verify select element and styling
      expect(html).toContain('aria-label="Select Class Standard"');
      expect(html).toContain("bg-slate-900/90");
      expect(html).toContain("border-slate-700/80");
      expect(html).toContain("rounded-lg");
      expect(html).toContain("appearance-none");

      // Verify options and member counts
      CLASS_DISTRIBUTION_ORDER.forEach((cName) => {
        expect(html).toContain(`value="${cName}"`);
      });
      expect(html).toContain("Paladin (3 active members)");
      expect(html).toContain("Lord Knight (1 active member)");
      expect(html).toContain("High Wizard (0 active members)");
    });

    it("does not pollute secondary classes with unrelated primary class standards", () => {
      const paladinBenchmark = DEFAULT_CLASS_BENCHMARKS.find((b) => b.className === "Paladin")!;
      const lkBenchmark = DEFAULT_CLASS_BENCHMARKS.find((b) => b.className === "Lord Knight")!;

      // Paladin has MDEF requirement (defender role), LK has ATK focus
      const paladinHasMdef = paladinBenchmark.requirements.some((r) => r.key === "magicDefense");
      const lkHasMdef = lkBenchmark.requirements.some((r) => r.key === "magicDefense");

      expect(paladinHasMdef).toBe(true);
      expect(lkHasMdef).toBe(false);

      // High Wizard vs Professor
      const hwBenchmark = DEFAULT_CLASS_BENCHMARKS.find((b) => b.className === "High Wizard")!;
      const profBenchmark = DEFAULT_CLASS_BENCHMARKS.find((b) => b.className === "Professor")!;
      expect(hwBenchmark.requirements.some((r) => r.key === "magicAttackPercent")).toBe(true);
      expect(profBenchmark.requirements.some((r) => r.key === "magicAttackPercent")).toBe(false);
    });
  });

  describe("Part 2 & 3: Authorization and Standards Editor", () => {
    it("renders 'Edit Standards' button for SuperAdmin (including GodAdmin meowi)", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={superAdminUser}
        />
      );

      expect(html).toContain("Edit Standards");
    });

    it("renders 'Edit Standards' button for Admin", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={adminUser}
        />
      );

      expect(html).toContain("Edit Standards");
    });

    it("does NOT render 'Edit Standards' button for ordinary guild members", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={ordinaryMember}
        />
      );

      expect(html).not.toContain("Edit Standards");
    });

    it("does NOT render 'Edit Standards' button for unauthenticated users", () => {
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={null}
        />
      );

      expect(html).not.toContain("Edit Standards");
    });
  });

  describe("Part 4: Calculated Percentiles vs Authoritative Standards", () => {
    it("calculates 40th and 75th percentiles from active members with sample >= 3", () => {
      const result = calculateGuildClassPercentiles(sampleMembers, "Paladin");
      expect(result.sampleSize).toBe(3);
      expect(result.hasSufficientSample).toBe(true);

      // HP values: 200833, 290000, 310000
      expect(result.percentiles["hp"]).toBeDefined();
      expect(result.percentiles["hp"].p40).toBeGreaterThanOrEqual(200833);
      expect(result.percentiles["hp"].p75).toBeGreaterThanOrEqual(result.percentiles["hp"].p40);
      expect(result.percentiles["hp"].sampleCount).toBe(3);
    });

    it("marks insufficient sample when active member count is less than 3", () => {
      const result = calculateGuildClassPercentiles(sampleMembers, "Lord Knight");
      expect(result.sampleSize).toBe(1);
      expect(result.hasSufficientSample).toBe(false);
    });

    it("populates default benchmarks when buildBenchmarksFromMembers is called with empty array", () => {
      const benchmarks = buildBenchmarksFromMembers(sampleMembers, []);
      expect(benchmarks).toHaveLength(15);
      const lk = benchmarks.find((b) => b.className === "Lord Knight");
      expect(lk).toBeDefined();
      expect(lk?.requirements.length).toBeGreaterThan(0);
    });
  });

  describe("Part 5 & 6: Truthful Standards and Best In Class Evaluation", () => {
    it("does not award false 'Meets standards' when a class has empty benchmark requirements", () => {
      const emptyLkBenchmark: ClassBenchmark = {
        id: "empty-lk",
        className: "Lord Knight",
        buildType: "Frontline Tank",
        role: "All-Rounder",
        requirements: []
      };

      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={[emptyLkBenchmark]}
          authUser={ordinaryMember}
        />
      );

      // Should display "No Standards Configured" instead of false Grade S · 100%
      expect(html).toContain("No Standards Configured");

      // Best in class table should render "No standards set", NOT "Meets standards"
      expect(html).toContain("No standards set");
      expect(html).not.toContain("Meets standards");
    });

    it("awards 'Meets standards' when a member genuinely passes all requirements", () => {
      // Benchmark where Kicmars passes all requirements (HP >= 250k, DEF >= 1400, ATK >= 3000)
      const lkBenchmark: ClassBenchmark = {
        id: "lk-pass",
        className: "Lord Knight",
        buildType: "Frontline Tank",
        role: "All-Rounder",
        requirements: [
          { key: "hp", label: "HP", min: 250000, recommended: 300000, weight: 50, priority: "Critical" },
          { key: "patk", label: "Base ATK", min: 3000, recommended: 4000, weight: 50, priority: "High" }
        ]
      };

      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={[lkBenchmark]}
          authUser={ordinaryMember}
        />
      );

      // Kicmars has 320,000 HP (exceeds 300,000) and 4,100 ATK (exceeds 4,000), passing both requirements!
      expect(html).toContain("Meets standards");
      expect(html).toContain("Kicmars");
    });
  });
});
