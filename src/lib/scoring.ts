import type {
  ClassBenchmark,
  ClassName,
  Grade,
  Member,
  MemberBenchmarkScore,
  RequirementResult
} from "@/src/types";
import { secondaryToPrimaryClassMap } from "./benchmarks";

export function formatNumber(value: number) {
  return new Intl.NumberFormat("en-US").format(value);
}

export function gradeFromScore(score: number): Grade {
  if (score >= 94) return "S";
  if (score >= 84) return "A";
  if (score >= 70) return "B";
  if (score >= 56) return "C";
  return "Needs Improvement";
}

export function getBenchmarkForMember(member: Member, benchmarks: ClassBenchmark[]): ClassBenchmark | undefined {
  if (!member || !Array.isArray(benchmarks) || benchmarks.length === 0) return undefined;

  // 1. Direct class match
  const exact = benchmarks.find((benchmark) => benchmark.className === member.mainClass);
  if (exact) return exact;

  // 2. Secondary class inheritance from parent class (B20-F06)
  const parentClassName = secondaryToPrimaryClassMap[member.mainClass];
  if (parentClassName) {
    const parentBenchmark = benchmarks.find((benchmark) => benchmark.className === parentClassName);
    if (parentBenchmark) return parentBenchmark;
  }

  // 3. Check member.secondaryClass if populated
  if (member.secondaryClass) {
    const secExact = benchmarks.find((benchmark) => benchmark.className === member.secondaryClass);
    if (secExact) return secExact;
    const secParent = secondaryToPrimaryClassMap[member.secondaryClass];
    if (secParent) {
      const secParentBenchmark = benchmarks.find((benchmark) => benchmark.className === secParent);
      if (secParentBenchmark) return secParentBenchmark;
    }
  }

  return undefined;
}

export function scoreMember(
  member: Member,
  benchmark?: ClassBenchmark
): MemberBenchmarkScore {
  if (!benchmark || !Array.isArray(benchmark.requirements) || benchmark.requirements.length === 0) {
    const fallbackScore =
      typeof member.performanceScore === "number" && Number.isFinite(member.performanceScore)
        ? Math.max(0, Math.min(100, Math.round(member.performanceScore)))
        : 0;
    return {
      member,
      score: fallbackScore,
      grade: gradeFromScore(fallbackScore),
      missingCritical: 0,
      results: []
    };
  }

  const totalWeight = benchmark.requirements.reduce(
    (total, requirement) => total + (Number.isFinite(requirement.weight) && requirement.weight > 0 ? requirement.weight : 0),
    0
  );

  const results: RequirementResult[] = benchmark.requirements.map((requirement) => {
    const rawActual = member.stats ? member.stats[requirement.key] : undefined;
    const actual =
      typeof rawActual === "number" && Number.isFinite(rawActual) && rawActual >= 0
        ? rawActual
        : 0;

    const minThreshold = Number.isFinite(requirement.min) && requirement.min > 0 ? requirement.min : 0;
    const recThreshold = Number.isFinite(requirement.recommended) && requirement.recommended > 0 ? requirement.recommended : 0;

    let ratio = 0;
    let passed = false;

    if (recThreshold > 0) {
      ratio = Math.min(actual / recThreshold, 1.15);
      passed = minThreshold > 0 ? actual >= minThreshold : actual >= recThreshold;
    } else if (minThreshold > 0) {
      // Non-positive recommended target, but positive minimum threshold exists:
      // Evaluate against minimum without automatically awarding full credit.
      ratio = Math.min(actual / minThreshold, 1.0);
      passed = actual >= minThreshold;
    } else {
      // Invalid benchmark target (both recommended and min <= 0): fail closed, award no credit
      ratio = 0;
      passed = false;
    }

    return {
      ...requirement,
      actual,
      ratio,
      passed
    };
  });

  const weighted = results.reduce((total, result) => {
    const floorPenalty = result.passed ? 1 : 0.78;
    const weight = Number.isFinite(result.weight) && result.weight > 0 ? result.weight : 0;
    return total + result.ratio * weight * floorPenalty;
  }, 0);

  const rawScore = totalWeight > 0 ? Math.round((weighted / totalWeight) * 100) : 0;
  const missingCritical = results.filter(
    (result) => result.priority === "Critical" && !result.passed
  ).length;
  const score = Math.max(0, Math.min(100, rawScore - missingCritical * 8));

  return {
    member,
    score,
    grade: gradeFromScore(score),
    missingCritical,
    results
  };
}

export function scoreAllMembers(members: Member[], benchmarks: ClassBenchmark[]) {
  return members.map((member) => scoreMember(member, getBenchmarkForMember(member, benchmarks)));
}

export function rankMembersByClass(
  members: Member[],
  benchmarks: ClassBenchmark[],
  className?: ClassName
) {
  return scoreAllMembers(
    members.filter(
      (member) =>
        member.status === "Active" &&
        !member.notes?.toLowerCase().includes("archived") &&
        !member.notes?.toLowerCase().includes("left guild") &&
        (!className || member.mainClass === className)
    ),
    benchmarks
  ).sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    if (b.member.attendanceScore !== a.member.attendanceScore) {
      return b.member.attendanceScore - a.member.attendanceScore;
    }
    return b.member.performanceScore - a.member.performanceScore;
  });
}

export function getReadinessSummary(members: Member[], benchmarks: ClassBenchmark[]) {
  if (!Array.isArray(members) || members.length === 0) {
    return {
      activeCount: 0,
      eliteReady: 0,
      needsStats: 0,
      averageAttendance: 0,
      averagePerformance: 0
    };
  }

  const active = members.filter(
    (member) =>
      member &&
      member.status === "Active" &&
      !member.notes?.toLowerCase().includes("archived") &&
      !member.notes?.toLowerCase().includes("left guild")
  );

  if (active.length === 0) {
    return {
      activeCount: 0,
      eliteReady: 0,
      needsStats: 0,
      averageAttendance: 0,
      averagePerformance: 0
    };
  }

  const scored = scoreAllMembers(active, benchmarks);
  const eliteReady = scored.filter(
    (entry) =>
      typeof entry.score === "number" &&
      entry.score >= 80 &&
      typeof entry.member.attendanceScore === "number" &&
      entry.member.attendanceScore >= 80
  ).length;
  const needsStats = scored.filter((entry) => entry.missingCritical > 0).length;

  const validAttendanceCount = active.filter(
    (m) => typeof m.attendanceScore === "number" && Number.isFinite(m.attendanceScore)
  ).length;
  const totalAttendance = active.reduce(
    (total, member) =>
      total + (typeof member.attendanceScore === "number" && Number.isFinite(member.attendanceScore) ? member.attendanceScore : 0),
    0
  );
  const averageAttendance =
    validAttendanceCount > 0 ? Math.round(totalAttendance / active.length) : 0;

  const validPerformanceCount = scored.filter(
    (e) => typeof e.score === "number" && Number.isFinite(e.score)
  ).length;
  const totalPerformance = scored.reduce(
    (total, entry) =>
      total + (typeof entry.score === "number" && Number.isFinite(entry.score) ? entry.score : 0),
    0
  );
  const averagePerformance =
    validPerformanceCount > 0 ? Math.round(totalPerformance / scored.length) : 0;

  return {
    activeCount: active.length,
    eliteReady,
    needsStats,
    averageAttendance,
    averagePerformance
  };
}
