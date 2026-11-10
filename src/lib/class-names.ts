import type { ClassName, RoleName } from "@/src/types";
export type { ClassName, RoleName };
import { benchmarks as fallbackBenchmarks } from "@/src/data/mock-data";

export const CANONICAL_CLASS_NAMES: readonly ClassName[] = [
  "Lord Knight",
  "Paladin",
  "High Wizard",
  "Professor",
  "Druid",
  "Sniper",
  "Bard",
  "Dancer",
  "High Priest",
  "Champion",
  "Assassin X",
  "Stalker",
  "Whitesmith",
  "Creator",
  "Rebel"
] as const;

export const legacyClassNames: Record<string, ClassName> = {
  Knight: "Lord Knight",
  Wizard: "High Wizard",
  Hunter: "Sniper",
  Priest: "High Priest",
  Assassin: "Assassin X",
  Blacksmith: "Whitesmith",
  Rebel: "Rebel",
  Clown: "Bard",
  clown: "Bard",
  Alithea: "Druid",
  alithea: "Druid",
  Scholar: "Professor",
  scholar: "Professor",
  Gypsy: "Dancer",
  gypsy: "Dancer",
  "Assassin Cross": "Assassin X",
  "assassin cross": "Assassin X",
  "Night Watch": "Rebel",
  "night watch": "Rebel"
};

export function normalizeSavedClassName(value: unknown): ClassName | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (CANONICAL_CLASS_NAMES.includes(trimmed as ClassName)) return trimmed as ClassName;
  const lower = trimmed.toLowerCase();
  if (lower === "clown" || lower === "bard") return "Bard";
  for (const name of CANONICAL_CLASS_NAMES) {
    if (name.toLowerCase() === lower) return name;
  }
  for (const [legacyKey, targetClass] of Object.entries(legacyClassNames)) {
    if (legacyKey.toLowerCase() === lower) return targetClass;
  }
  return null;
}

export function getClassBuildType(className: ClassName): string {
  return fallbackBenchmarks.find((entry) => entry.className === className)?.buildType ?? "";
}

export function getClassBuildOptions(className: ClassName, currentBuildType?: string): string[] {
  const options = new Set(
    fallbackBenchmarks
      .filter((entry) => entry.className === className)
      .map((entry) => entry.buildType)
      .filter(Boolean)
  );
  if (currentBuildType && currentBuildType.trim()) {
    options.add(currentBuildType.trim());
  }
  return Array.from(options);
}

export function getClassRole(className: ClassName): RoleName {
  if (className === "High Priest") return "Healer";
  if (className === "Lord Knight" || className === "Paladin" || className === "Whitesmith") {
    return "Support";
  }
  if (className === "Professor" || className === "Bard" || className === "Dancer") return "Support";
  return "DPS";
}

export function resolveMemberBuild(member?: { buildType?: string; role?: string; mainClass?: string; ign?: string } | null): string {
  if (!member) return "General";
  const rawBuild = member.buildType?.trim();
  const mainClass = member.mainClass?.trim().toLowerCase();

  if (mainClass === "creator") {
    const rawLower = (rawBuild || member.role || "").toLowerCase();
    if (
      rawLower.includes("acid") ||
      rawLower.includes("throw") ||
      rawLower.includes("bomb") ||
      rawLower === "creator" ||
      !rawBuild ||
      rawLower === "general"
    ) {
      return "Acid Bomb";
    }
  }

  if (rawBuild && mainClass && rawBuild.toLowerCase() !== mainClass && rawBuild.toLowerCase() !== "general") {
    return rawBuild;
  }

  const rawRole = member.role?.trim();
  if (rawRole && mainClass && rawRole.toLowerCase() !== mainClass) {
    return rawRole;
  }
  return rawBuild || rawRole || "General";
}
