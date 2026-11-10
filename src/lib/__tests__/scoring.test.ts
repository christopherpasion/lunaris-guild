import { describe, it, expect } from "vitest";
import { formatNumber, gradeFromScore, getBenchmarkForMember, scoreMember, rankMembersByClass, getReadinessSummary } from "@/src/lib/scoring";
import { applyGearRatingStandard } from "@/src/lib/benchmarks";
import type { Member, ClassBenchmark } from "@/src/types";

describe("scoring.ts unit tests", () => {
  it("formatNumber formats numbers with commas", () => {
    expect(formatNumber(1000)).toBe("1,000");
    expect(formatNumber(1234567)).toBe("1,234,567");
    expect(formatNumber(0)).toBe("0");
  });

  it("gradeFromScore assigns correct academic tiers", () => {
    expect(gradeFromScore(95)).toBe("S");
    expect(gradeFromScore(85)).toBe("A");
    expect(gradeFromScore(75)).toBe("B");
    expect(gradeFromScore(60)).toBe("C");
    expect(gradeFromScore(50)).toBe("Needs Improvement");
  });

  const mockMember: Member = {
    id: "m-1",
    ign: "TestHero",
    discord: "TestHero#0001",
    discordId: "123",
    mainClass: "Sniper",
    buildType: "ADL",
    joinDate: "2026-01-01",
    rank: "Member",
    status: "Active",
    mainTeamAssignment: "Elite",
    notes: "",
    role: "DPS",
    stats: {
      hp: 120000,
      atk: 4500,
      def: 700,
    },
    attendanceScore: 90,
    allocationScore: 80,
    performanceScore: 80,
  };

  const mockBenchmark: ClassBenchmark = {
    id: "b-1",
    className: "Sniper",
    buildType: "ADL",
    role: "DPS",
    requirements: [
      {
        key: "hp",
        label: "Max HP",
        min: 100000,
        recommended: 110000,
        weight: 10,
        priority: "Critical"
      },
      {
        key: "atk",
        label: "Base ATK",
        min: 4000,
        recommended: 4500,
        weight: 10,
        priority: "Critical"
      }
    ]
  };

  it("getBenchmarkForMember resolves matching benchmark", () => {
    const found = getBenchmarkForMember(mockMember, [mockBenchmark]);
    expect(found).toBeDefined();
    expect(found?.className).toBe("Sniper");
  });

  it("scoreMember calculates accurate scores based on benchmark requirements", () => {
    const result = scoreMember(mockMember, mockBenchmark);
    expect(result.score).toBeGreaterThan(90);
    expect(result.grade).toBe("S");
    expect(result.missingCritical).toBe(0);
    expect(result.results.length).toBe(2);
    expect(result.results[0].passed).toBe(true);
    expect(result.results[1].passed).toBe(true);
  });

  it("scoreMember penalizes missing critical requirements", () => {
    const weakMember: Member = {
      ...mockMember,
      stats: { hp: 50000, atk: 2000 }
    };
    const result = scoreMember(weakMember, mockBenchmark);
    expect(result.missingCritical).toBe(2);
    expect(result.score).toBeLessThan(70);
  });

  it("rankMembersByClass filters archived and sorts by score", () => {
    const memberA: Member = { ...mockMember, id: "a", ign: "A", performanceScore: 90, attendanceScore: 95 };
    const memberB: Member = { ...mockMember, id: "b", ign: "B", performanceScore: 70, attendanceScore: 80 };
    const archived: Member = { ...mockMember, id: "c", ign: "C", notes: "Left Guild" };

    const ranked = rankMembersByClass([memberB, memberA, archived], [mockBenchmark], "Sniper");
    expect(ranked.length).toBe(2);
    expect(ranked[0].member.ign).toBe("A");
    expect(ranked[1].member.ign).toBe("B");
  });

  it("scoreMember supports dynamic aggressive and defensive benchmark keys", () => {
    const ratedMember: Member = {
      ...mockMember,
      stats: { aggressive: 504, defensive: 620 }
    };
    const ratingBenchmark: ClassBenchmark = {
      id: "b-ratings",
      className: "Sniper",
      buildType: "ADL",
      role: "DPS",
      requirements: [
        { key: "aggressive", label: "Aggressive Rating", min: 400, recommended: 500, weight: 1, priority: "High" },
        { key: "defensive", label: "Defensive Rating", min: 500, recommended: 600, weight: 1, priority: "High" }
      ]
    };
    const result = scoreMember(ratedMember, ratingBenchmark);
    expect(result.results[0].passed).toBe(true);
    expect(result.results[1].passed).toBe(true);
    expect(result.score).toBeGreaterThanOrEqual(100);
  });

  it("getReadinessSummary handles empty roster cleanly without NaN or division by zero", () => {
    const summary = getReadinessSummary([], [mockBenchmark]);
    expect(summary.activeCount).toBe(0);
    expect(summary.eliteReady).toBe(0);
    expect(summary.needsStats).toBe(0);
    expect(summary.averageAttendance).toBe(0);
    expect(summary.averagePerformance).toBe(0);
    expect(Number.isNaN(summary.averageAttendance)).toBe(false);
    expect(Number.isNaN(summary.averagePerformance)).toBe(false);
  });

  it("scoreMember handles empty requirements and zero weights without NaN or Infinity", () => {
    const emptyBench: ClassBenchmark = {
      id: "b-empty",
      className: "Sniper",
      buildType: "ADL",
      role: "DPS",
      requirements: []
    };
    const res1 = scoreMember(mockMember, emptyBench);
    expect(res1.score).toBe(mockMember.performanceScore);
    expect(Number.isFinite(res1.score)).toBe(true);

    const zeroWeightBench: ClassBenchmark = {
      id: "b-zero-wt",
      className: "Sniper",
      buildType: "ADL",
      role: "DPS",
      requirements: [
        { key: "atk", label: "ATK", min: 1000, recommended: 2000, weight: 0, priority: "Medium" }
      ]
    };
    const res2 = scoreMember(mockMember, zeroWeightBench);
    expect(res2.score).toBe(0);
    expect(Number.isFinite(res2.score)).toBe(true);
    expect(Number.isNaN(res2.score)).toBe(false);
  });

  it("applyGearRatingStandard strictly guarantees min <= recommended", () => {
    const invertedBenchmark: ClassBenchmark = {
      id: "b-invert",
      className: "Sniper",
      buildType: "ADL",
      role: "DPS",
      requirements: [
        { key: "gearRating", label: "Gear Rating", min: 65000, recommended: 60000, weight: 10, priority: "Critical" }
      ]
    };
    const normalized = applyGearRatingStandard(invertedBenchmark);
    const grReq = normalized.requirements.find((r) => r.key === "gearRating");
    expect(grReq).toBeDefined();
    expect(grReq!.recommended).toBeGreaterThanOrEqual(grReq!.min);
    expect(grReq!.recommended).toBeGreaterThanOrEqual(65000);
  });

  it("scoreMember handles non-finite and negative stat inputs safely", () => {
    const corruptedMember: Member = {
      ...mockMember,
      stats: {
        hp: -5000,
        atk: NaN
      }
    };
    const res = scoreMember(corruptedMember, mockBenchmark);
    expect(Number.isFinite(res.score)).toBe(true);
    expect(Number.isNaN(res.score)).toBe(false);
    expect(res.results[0].actual).toBe(0);
    expect(res.results[1].actual).toBe(0);
  });
});
