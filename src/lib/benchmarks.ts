import type { ClassBenchmark, ClassName, Member } from "@/src/types";

export const statLabels: Record<string, string> = {
  gearRating: "Gear Rating",
  hp: "HP",
  patk: "Base ATK",
  matk: "Base MATK",
  defense: "DEF",
  magicDefense: "MDEF",
  physicalDamageBonus: "Physical Damage Bonus",
  magicDamageBonus: "Magic Damage Bonus",
  physicalAttackPercent: "Physical ATK %",
  magicAttackPercent: "Magic ATK %",
  demiHumanDamage: "Demi-Human Damage",
  mediumDamage: "Medium Damage",
  physicalDamageReduction: "Physical Damage Reduction",
  magicDamageReduction: "Magic Damage Reduction",
  mediumReduction: "Medium Reduction",
  demiHumanReduction: "Demi-Human Reduction",
  damageReductionDruid: "DMG Red Druid %",
  damageReductionMerch: "DMG Red Merch %",
  damageReductionMage: "DMG Red Mage %",
  aggressiveRating: "Aggressive Rating",
  defensiveRating: "Defensive Rating"
};

export interface MetricMeta {
  key: string;
  label: string;
  category: "core" | "offensive" | "defensive";
  unit: string;
  defaultPriority: "Critical" | "High" | "Medium";
  defaultWeight: number;
}

export const SUPPORTED_BENCHMARK_METRICS: MetricMeta[] = [
  // Core Combat
  { key: "hp", label: "Max HP", category: "core", unit: "HP", defaultPriority: "Critical", defaultWeight: 25 },
  { key: "gearRating", label: "Gear Rating", category: "core", unit: "Rating", defaultPriority: "High", defaultWeight: 20 },
  { key: "patk", label: "Base ATK", category: "core", unit: "ATK", defaultPriority: "Critical", defaultWeight: 25 },
  { key: "matk", label: "Base MATK", category: "core", unit: "MATK", defaultPriority: "Critical", defaultWeight: 25 },
  { key: "defense", label: "P.DEF", category: "core", unit: "DEF", defaultPriority: "High", defaultWeight: 20 },
  { key: "magicDefense", label: "M.DEF", category: "core", unit: "MDEF", defaultPriority: "High", defaultWeight: 20 },

  // Offensive
  { key: "physicalDamageBonus", label: "Physical Damage Bonus %", category: "offensive", unit: "%", defaultPriority: "High", defaultWeight: 20 },
  { key: "magicDamageBonus", label: "Magic Damage Bonus %", category: "offensive", unit: "%", defaultPriority: "High", defaultWeight: 20 },
  { key: "physicalAttackPercent", label: "Physical ATK %", category: "offensive", unit: "%", defaultPriority: "High", defaultWeight: 15 },
  { key: "magicAttackPercent", label: "Magic ATK %", category: "offensive", unit: "%", defaultPriority: "High", defaultWeight: 15 },
  { key: "demiHumanDamage", label: "Demi-Human DMG %", category: "offensive", unit: "%", defaultPriority: "Medium", defaultWeight: 10 },
  { key: "mediumDamage", label: "Medium DMG %", category: "offensive", unit: "%", defaultPriority: "Medium", defaultWeight: 10 },
  { key: "aggressiveRating", label: "Aggressive Rating", category: "offensive", unit: "Rating", defaultPriority: "Medium", defaultWeight: 10 },

  // Defensive
  { key: "physicalDamageReduction", label: "Physical DMG Reduction %", category: "defensive", unit: "%", defaultPriority: "High", defaultWeight: 20 },
  { key: "magicDamageReduction", label: "Magic DMG Reduction %", category: "defensive", unit: "%", defaultPriority: "High", defaultWeight: 20 },
  { key: "demiHumanReduction", label: "Demi-Human Reduction %", category: "defensive", unit: "%", defaultPriority: "Medium", defaultWeight: 10 },
  { key: "mediumReduction", label: "Medium Reduction %", category: "defensive", unit: "%", defaultPriority: "Medium", defaultWeight: 10 },
  { key: "damageReductionDruid", label: "DMG Red Druid %", category: "defensive", unit: "%", defaultPriority: "Medium", defaultWeight: 5 },
  { key: "damageReductionMerch", label: "DMG Red Merch %", category: "defensive", unit: "%", defaultPriority: "Medium", defaultWeight: 5 },
  { key: "damageReductionMage", label: "DMG Red Mage %", category: "defensive", unit: "%", defaultPriority: "Medium", defaultWeight: 5 },
  { key: "defensiveRating", label: "Defensive Rating", category: "defensive", unit: "Rating", defaultPriority: "Medium", defaultWeight: 10 }
];

export const DEFAULT_CLASS_BENCHMARKS: ClassBenchmark[] = ([
  {
    id: "default-lk",
    className: "Lord Knight",
    buildType: "Frontline Tank",
    role: "All-Rounder",
    requirements: [
      { key: "hp", label: "HP", min: 250000, recommended: 350000, weight: 25, priority: "Critical" },
      { key: "defense", label: "P.DEF", min: 1400, recommended: 1800, weight: 20, priority: "High" },
      { key: "physicalDamageReduction", label: "Physical DMG Reduction %", min: 15, recommended: 25, weight: 20, priority: "High" },
      { key: "patk", label: "Base ATK", min: 3000, recommended: 4000, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-paladin",
    className: "Paladin",
    buildType: "Sacrifice Defender",
    role: "All-Rounder",
    requirements: [
      { key: "hp", label: "HP", min: 280000, recommended: 400000, weight: 25, priority: "Critical" },
      { key: "defense", label: "P.DEF", min: 1500, recommended: 2000, weight: 20, priority: "High" },
      { key: "magicDefense", label: "M.DEF", min: 800, recommended: 1100, weight: 20, priority: "High" },
      { key: "physicalDamageReduction", label: "Physical DMG Reduction %", min: 20, recommended: 30, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-hw",
    className: "High Wizard",
    buildType: "AoE Magic Nuker",
    role: "DPS",
    requirements: [
      { key: "matk", label: "Base M.ATK", min: 4000, recommended: 5200, weight: 25, priority: "Critical" },
      { key: "magicDamageBonus", label: "Magic Damage Bonus %", min: 35, recommended: 50, weight: 20, priority: "High" },
      { key: "magicAttackPercent", label: "Magic ATK %", min: 30, recommended: 45, weight: 20, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 20, recommended: 35, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 55000, recommended: 62000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-prof",
    className: "Professor",
    buildType: "Support Dispel",
    role: "DPS",
    requirements: [
      { key: "hp", label: "HP", min: 180000, recommended: 240000, weight: 25, priority: "Critical" },
      { key: "matk", label: "Base MATK", min: 3200, recommended: 4200, weight: 20, priority: "High" },
      { key: "magicDefense", label: "M.DEF", min: 700, recommended: 950, weight: 20, priority: "High" },
      { key: "magicDamageReduction", label: "Magic DMG Reduction %", min: 15, recommended: 25, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-druid",
    className: "Druid",
    buildType: "Nature Healer",
    role: "Healer",
    requirements: [
      { key: "hp", label: "HP", min: 160000, recommended: 220000, weight: 25, priority: "Critical" },
      { key: "matk", label: "Base MATK", min: 3000, recommended: 4000, weight: 20, priority: "High" },
      { key: "magicDefense", label: "M.DEF", min: 750, recommended: 1000, weight: 20, priority: "High" },
      { key: "magicDamageReduction", label: "Magic DMG Reduction %", min: 15, recommended: 25, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-hp",
    className: "High Priest",
    buildType: "Support Healer",
    role: "Healer",
    requirements: [
      { key: "hp", label: "HP", min: 140000, recommended: 180000, weight: 25, priority: "Critical" },
      { key: "magicDefense", label: "M.DEF", min: 800, recommended: 1100, weight: 25, priority: "High" },
      { key: "defense", label: "P.DEF", min: 800, recommended: 1000, weight: 20, priority: "High" },
      { key: "magicDamageReduction", label: "Magic DMG Reduction %", min: 15, recommended: 25, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 45000, recommended: 55000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-champ",
    className: "Champion",
    buildType: "Asura Strike",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 4500, recommended: 6000, weight: 30, priority: "Critical" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 30, recommended: 45, weight: 25, priority: "High" },
      { key: "hp", label: "HP", min: 180000, recommended: 250000, weight: 20, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 20, recommended: 35, weight: 10, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-ws",
    className: "Whitesmith",
    buildType: "Cart Termination",
    role: "All-Rounder",
    requirements: [
      { key: "patk", label: "Base ATK", min: 4200, recommended: 5500, weight: 25, priority: "Critical" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 30, recommended: 45, weight: 20, priority: "High" },
      { key: "hp", label: "HP", min: 200000, recommended: 280000, weight: 20, priority: "High" },
      { key: "defense", label: "P.DEF", min: 900, recommended: 1200, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-creator",
    className: "Creator",
    buildType: "Acid Demonstration",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 3800, recommended: 5000, weight: 25, priority: "Critical" },
      { key: "matk", label: "Base MATK", min: 3000, recommended: 4000, weight: 20, priority: "High" },
      { key: "hp", label: "HP", min: 180000, recommended: 250000, weight: 20, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 20, recommended: 35, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 20, priority: "Medium" }
    ]
  },
  {
    id: "default-sniper",
    className: "Sniper",
    buildType: "Physical Burst DPS",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 4500, recommended: 6000, weight: 30, priority: "Critical" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 40, recommended: 55, weight: 25, priority: "High" },
      { key: "physicalAttackPercent", label: "Physical ATK %", min: 35, recommended: 50, weight: 20, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 20, recommended: 35, weight: 10, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 52000, recommended: 62000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-bard",
    className: "Bard",
    buildType: "Poem of Bragi",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 3800, recommended: 5000, weight: 25, priority: "Critical" },
      { key: "hp", label: "HP", min: 160000, recommended: 220000, weight: 25, priority: "High" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 25, recommended: 40, weight: 20, priority: "High" },
      { key: "defense", label: "P.DEF", min: 700, recommended: 950, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-dancer",
    className: "Dancer",
    buildType: "Service for You",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 3800, recommended: 5000, weight: 25, priority: "Critical" },
      { key: "hp", label: "HP", min: 160000, recommended: 220000, weight: 25, priority: "High" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 25, recommended: 40, weight: 20, priority: "High" },
      { key: "defense", label: "P.DEF", min: 700, recommended: 950, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-sin-x",
    className: "Assassin X",
    buildType: "Soul Destroyer",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 4800, recommended: 6200, weight: 30, priority: "Critical" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 40, recommended: 55, weight: 25, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 25, recommended: 40, weight: 20, priority: "High" },
      { key: "mediumDamage", label: "Medium DMG %", min: 20, recommended: 35, weight: 10, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 52000, recommended: 62000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-stalker",
    className: "Stalker",
    buildType: "Bow Stalker",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 4000, recommended: 5200, weight: 25, priority: "Critical" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 30, recommended: 45, weight: 25, priority: "High" },
      { key: "hp", label: "HP", min: 180000, recommended: 250000, weight: 20, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 20, recommended: 35, weight: 15, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 15, priority: "Medium" }
    ]
  },
  {
    id: "default-rebel",
    className: "Rebel",
    buildType: "Gunslinger Burst",
    role: "DPS",
    requirements: [
      { key: "patk", label: "Base ATK", min: 4500, recommended: 5800, weight: 30, priority: "Critical" },
      { key: "physicalDamageBonus", label: "Physical Damage Bonus %", min: 35, recommended: 50, weight: 25, priority: "High" },
      { key: "physicalAttackPercent", label: "Physical ATK %", min: 30, recommended: 45, weight: 20, priority: "High" },
      { key: "demiHumanDamage", label: "Demi-Human DMG %", min: 20, recommended: 35, weight: 10, priority: "Medium" },
      { key: "gearRating", label: "Gear Rating", min: 50000, recommended: 60000, weight: 15, priority: "Medium" }
    ]
  }
] as ClassBenchmark[]).map((bm): ClassBenchmark => ({ ...bm, isApproved: false }));

export interface GuildPercentileResult {
  key: string;
  label: string;
  p40: number;
  p75: number;
  sampleCount: number;
  min: number;
  max: number;
}

export function calculateGuildClassPercentiles(
  members: Member[],
  className: ClassName
): {
  percentiles: Record<string, GuildPercentileResult>;
  sampleSize: number;
  hasSufficientSample: boolean;
} {
  const classMembers = members.filter(
    (member) =>
      member.status === "Active" &&
      member.mainClass === className &&
      !member.notes?.toLowerCase().includes("archived") &&
      !member.notes?.toLowerCase().includes("left guild")
  );
  const sampleSize = classMembers.length;
  const hasSufficientSample = sampleSize >= 3;

  const percentiles: Record<string, GuildPercentileResult> = {};
  SUPPORTED_BENCHMARK_METRICS.forEach((metric) => {
    // Missing measurements (undefined/null/NaN) are excluded.
    // Legitimate zero values (e.g. 0% reduction or 0% damage bonus) are preserved.
    // Absolute stats where 0 indicates an unpopulated profile (HP, ATK, Gear Rating) are excluded.
    const isPercentageOrReduction = metric.unit === "%" || metric.category === "defensive";
    const values = classMembers
      .map((member) => (member.stats ? member.stats[metric.key] : undefined))
      .filter((v): v is number => {
        if (typeof v !== "number" || !Number.isFinite(v) || v < 0) return false;
        if (v === 0) return isPercentageOrReduction;
        return true;
      });
    if (values.length > 0) {
      percentiles[metric.key] = {
        key: metric.key,
        label: metric.label,
        p40: percentile(values, 0.4),
        p75: percentile(values, 0.75),
        sampleCount: values.length,
        min: Math.min(...values),
        max: Math.max(...values)
      };
    }
  });

  return { percentiles, sampleSize, hasSufficientSample };
}

const preferredStatOrder = [
  "gearRating",
  "hp",
  "patk",
  "matk",
  "physicalDamageBonus",
  "magicDamageBonus",
  "physicalAttackPercent",
  "magicAttackPercent",
  "defense",
  "magicDefense",
  "demiHumanDamage",
  "mediumDamage",
  "physicalDamageReduction",
  "magicDamageReduction",
  "mediumReduction",
  "demiHumanReduction"
];

function percentile(values: number[], ratio: number) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = (sorted.length - 1) * ratio;
  const lower = Math.floor(index);
  const upper = Math.ceil(index);
  const value = sorted[lower] + (sorted[upper] - sorted[lower]) * (index - lower);
  return value < 10 ? Number(value.toFixed(4)) : Math.round(value);
}

function mostCommonBuild(members: Member[], fallback: string) {
  const counts = new Map<string, number>();
  members.forEach((member) => {
    const build = member.buildType.trim();
    if (build) counts.set(build, (counts.get(build) ?? 0) + 1);
  });
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]?.[0] ?? fallback;
}

const excludedBenchmarkStats: Partial<Record<ClassName, string[]>> = {
  "High Priest": ["patk", "physicalAttackPercent", "magicDamageBonus"],
  "High Wizard": ["patk", "physicalAttackPercent"]
};

const requiredBenchmarkStats: Partial<Record<ClassName, string[]>> = {
  "Assassin X": ["patk", "matk"]
};

export const secondaryToPrimaryClassMap: Record<ClassName, ClassName> = {
  Paladin: "Lord Knight",
  Professor: "High Wizard",
  Druid: "High Wizard",
  Bard: "Sniper",
  Dancer: "Sniper",
  Champion: "High Priest",
  Stalker: "Assassin X",
  Creator: "Whitesmith",
  "Lord Knight": "Lord Knight",
  "High Wizard": "High Wizard",
  Sniper: "Sniper",
  "High Priest": "High Priest",
  "Assassin X": "Assassin X",
  Whitesmith: "Whitesmith",
  Rebel: "Rebel"
};

export const sharedBenchmarkSources: Partial<Record<ClassName, ClassName>> = {
  Paladin: "Lord Knight",
  Professor: "High Wizard",
  Druid: "High Wizard",
  Bard: "Sniper",
  Dancer: "Sniper",
  Champion: "High Priest",
  Stalker: "Assassin X",
  Creator: "Whitesmith"
};

const minimumGearRatingOverrides: Partial<Record<ClassName, number>> = {
  "High Wizard": 55000
};

export function applyGearRatingStandard(benchmark: ClassBenchmark): ClassBenchmark {
  const defaultRecommended = 60000;
  const minimumOverride = minimumGearRatingOverrides[benchmark.className];
  const gearRequirement = benchmark.requirements.find((requirement) => requirement.key === "gearRating");

  if (gearRequirement) {
    const min = minimumOverride ?? gearRequirement.min;
    // B20-F05: Ensure logical ordering: recommended must NEVER be lower than min
    const recommended = Math.max(defaultRecommended, gearRequirement.recommended, min);
    return {
      ...benchmark,
      requirements: benchmark.requirements.map((requirement) =>
        requirement.key === "gearRating"
          ? { ...requirement, min, recommended }
          : requirement
      )
    };
  }

  const min = minimumOverride ?? 55000;
  const recommended = Math.max(defaultRecommended, min);
  return {
    ...benchmark,
    requirements: [
      {
        key: "gearRating",
        label: "Gear Rating",
        min,
        recommended,
        weight: 20,
        priority: "Critical"
      },
      ...benchmark.requirements.map((requirement) => ({
        ...requirement,
        weight: Math.round(requirement.weight * 0.8)
      }))
    ]
  };
}

function populatedStatKeys(members: Member[], className: ClassName) {
  const minimumCoverage = Math.max(1, Math.ceil(members.length * 0.3));
  const excluded = new Set(excludedBenchmarkStats[className] ?? []);
  const populated = preferredStatOrder
    .filter((key) => !excluded.has(key))
    .map((key) => ({
      key,
      count: members.filter((member) => (member.stats[key] ?? 0) > 0).length
    }))
    .filter(({ count }) => count >= minimumCoverage)
    .sort((a, b) => b.count - a.count || preferredStatOrder.indexOf(a.key) - preferredStatOrder.indexOf(b.key))
    .map(({ key }) => key);
  const required = (requiredBenchmarkStats[className] ?? []).filter((key) =>
    members.some((member) => (member.stats[key] ?? 0) > 0)
  );
  return Array.from(new Set(["gearRating", ...required, ...populated])).slice(0, 6);
}

export function buildBenchmarksFromMembers(
  members: Member[],
  fallbackBenchmarks: ClassBenchmark[]
): ClassBenchmark[] {
  // If fallbackBenchmarks is provided and has items, use them; otherwise use DEFAULT_CLASS_BENCHMARKS
  const baseBenchmarks = fallbackBenchmarks && fallbackBenchmarks.length > 0
    ? fallbackBenchmarks
    : DEFAULT_CLASS_BENCHMARKS;

  // Build a benchmark map ensuring all classes are represented
  const benchmarkMap = new Map<ClassName, ClassBenchmark>();
  DEFAULT_CLASS_BENCHMARKS.forEach((def) => benchmarkMap.set(def.className, def));
  baseBenchmarks.forEach((bm) => benchmarkMap.set(bm.className, bm));

  const generated = Array.from(benchmarkMap.values()).map((fallback) => {
    // If the benchmark already has requirements configured (from DB or default), preserve them
    if (fallback.requirements && fallback.requirements.length > 0) {
      return applyGearRatingStandard({
        ...fallback,
        isApproved: fallback.isApproved ?? false
      });
    }

    const classMembers = members.filter(
      (member) => member.status === "Active" && member.mainClass === fallback.className
    );
    if (classMembers.length === 0) return applyGearRatingStandard(fallback);

    const keys = populatedStatKeys(classMembers, fallback.className);
    if (keys.length === 0) return applyGearRatingStandard(fallback);

    const baseWeight = Math.floor(100 / keys.length);
    const remainder = 100 - baseWeight * keys.length;
    return applyGearRatingStandard({
      id: `sheet-benchmark-${fallback.className.toLowerCase().replace(/\s+/g, "-")}`,
      className: fallback.className as ClassName,
      buildType: mostCommonBuild(classMembers, fallback.buildType),
      role: classMembers[0]?.role ?? fallback.role,
      requirements: keys.map((key, index) => {
        const values = classMembers
          .map((member) => member.stats[key])
          .filter((value): value is number => typeof value === "number" && value > 0);
        return {
          key,
          label: statLabels[key] ?? key,
          min: Math.min(percentile(values, 0.4), percentile(values, 0.75)),
          recommended: Math.max(percentile(values, 0.4), percentile(values, 0.75)),
          weight: baseWeight + (index < remainder ? 1 : 0),
          priority: index === 0 ? ("Critical" as const) : index < 3 ? ("High" as const) : ("Medium" as const)
        };
      })
    });
  });

  return generated;
}
