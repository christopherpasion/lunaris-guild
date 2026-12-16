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

const CLASS_NAME_BUILD_BLACKLIST = new Set([
  ...CANONICAL_CLASS_NAMES.map((c) => c.toLowerCase()),
  ...Object.keys(legacyClassNames).map((c) => c.toLowerCase()),
  "general"
]);

const EXCLUSIVE_BUILD_ALLOWED_CLASSES: Record<string, ReadonlySet<string>> = {
  "double dagger": new Set(["assassin x", "stalker"]),
  "soul destroyer": new Set(["assassin x"]),
  "rolling cutter": new Set(["assassin x"]),
  arcanist: new Set(["druid"]),
  werewolf: new Set(["druid"]),
  wereaptor: new Set(["druid"]),
  "lov / sg": new Set(["high wizard"]),
  "lov / sg / quagmire": new Set(["high wizard"]),
  "lov / jt / ms / se": new Set(["high wizard"]),
  "aoe magic nuker": new Set(["high wizard"]),
  "falcon (adl)": new Set(["sniper"]),
  "fas (adl)": new Set(["sniper"]),
  "fas(adl)": new Set(["sniper"]),
  falconer: new Set(["sniper"]),
  faw: new Set(["sniper"]),
  trapper: new Set(["sniper"]),
  asura: new Set(["champion"]),
  combo: new Set(["champion"]),
  "spirit sphere tank": new Set(["champion"]),
  "axe blade build": new Set(["whitesmith"]),
  "axe boom": new Set(["whitesmith"]),
  "axe crit": new Set(["whitesmith"]),
  "cart termination": new Set(["whitesmith"]),
  "breaker utility": new Set(["whitesmith"]),
  "acid bomb": new Set(["creator"]),
  "acid bomb (throw)": new Set(["creator"]),
  "acid bomb creator": new Set(["creator"]),
  "acid demonstration (ad)": new Set(["creator"]),
  "creator (throw)": new Set(["creator"]),
  throwing: new Set(["creator"]),
  throw: new Set(["creator"]),
  bomb: new Set(["creator"]),
  "cart build": new Set(["creator", "whitesmith"]),
  fs: new Set(["high priest"]),
  "fs / dps": new Set(["high priest"]),
  "fs/dps": new Set(["high priest"]),
  "fs / me": new Set(["high priest"]),
  "me build": new Set(["high priest"]),
  "magnus exorcismus (me)": new Set(["high priest"]),
  "full support healer": new Set(["high priest"]),
  "support healer": new Set(["high priest"]),
  "support/healing": new Set(["high priest"]),
  "rider insignia/highpriest/fs/me": new Set(["high priest"]),
  "agi knight": new Set(["lord knight"]),
  "dps paladin": new Set(["paladin"]),
  "sacrifice defender": new Set(["paladin"]),
  tank: new Set(["paladin", "lord knight", "champion"]),
  "ms/quag": new Set(["professor"]),
  "bolter/diamond dust": new Set(["professor"]),
  "crit / double attack": new Set(["professor"]),
  "magic support": new Set(["professor"]),
  "lov / ms": new Set(["professor", "high wizard"]),
  remix: new Set(["bard", "dancer"]),
  "remix (dps)": new Set(["bard", "dancer"]),
  song: new Set(["bard", "dancer"]),
  "song / support": new Set(["bard", "dancer"]),
  "song support": new Set(["bard", "dancer"]),
  "arrow vulcan dps": new Set(["bard", "dancer"]),
  ensemble: new Set(["bard", "dancer"]),
  gattling: new Set(["rebel"]),
  gatling: new Set(["rebel"])
};

export function sanitizeBuildForClass(buildVal?: string | null, mainClass?: string | null): string {
  const val = (buildVal ?? "").trim();
  if (!val) return "";
  const low = val.toLowerCase();
  if (CLASS_NAME_BUILD_BLACKLIST.has(low)) return "";
  const canonicalClass = normalizeSavedClassName(mainClass) ?? mainClass?.trim() ?? "";
  const clsLow = canonicalClass.toLowerCase();
  if (clsLow && low === clsLow) return "";
  const allowedClasses = EXCLUSIVE_BUILD_ALLOWED_CLASSES[low];
  if (allowedClasses && clsLow && !allowedClasses.has(clsLow)) {
    return "";
  }
  return val;
}

export function resolveMemberBuild(member?: { buildType?: string; role?: string; mainClass?: string; ign?: string } | null): string {
  if (!member) return "General";
  const rawBuild = member.buildType?.trim();
  const canonicalClass = normalizeSavedClassName(member.mainClass) ?? member.mainClass?.trim() ?? "";
  const mainClass = canonicalClass.toLowerCase();
  const validBuild = sanitizeBuildForClass(rawBuild, canonicalClass);

  if (mainClass === "creator") {
    const rawLower = (validBuild || member.role || "").toLowerCase();
    if (
      rawLower.includes("acid") ||
      rawLower.includes("throw") ||
      rawLower.includes("bomb") ||
      rawLower === "creator" ||
      !validBuild ||
      rawLower === "general"
    ) {
      return "Acid Bomb";
    }
  }

  if (validBuild) {
    return validBuild;
  }

  const rawRole = member.role?.trim();
  if (rawRole && (!mainClass || rawRole.toLowerCase() !== mainClass)) {
    return rawRole;
  }
  return validBuild || rawRole || "General";
}

const SHORT_BUILD_MAP: Record<string, string> = {
  "double dagger": "DD",
  "soul destroyer": "SD",
  "rolling cutter": "RC",
  "arrow vulcan dps": "AV",
  ensemble: "Ens",
  remix: "Remix",
  "remix (dps)": "Remix",
  song: "Song",
  "song / support": "Song",
  "song support": "Song",
  "spirit sphere tank": "Tank",
  asura: "Asura",
  combo: "Combo",
  "acid bomb": "AB",
  "acid bomb (throw)": "AB",
  "acid bomb creator": "AB",
  "acid demonstration (ad)": "AB",
  bomb: "AB",
  "creator (throw)": "AB",
  throwing: "AB",
  throw: "AB",
  arcanist: "Arc",
  werewolf: "Wolf",
  wereaptor: "Wolf",
  fs: "FS",
  "fs / dps": "FS",
  "fs/dps": "FS",
  "full support": "FS",
  "full support healer": "FS",
  "support healer": "FS",
  "support/healing": "FS",
  healer: "FS",
  "fs / me": "FS/ME",
  "magnus exorcismus (me)": "ME",
  "me build": "ME",
  "lov / sg": "LOV",
  "lov / sg / quagmire": "LOV",
  "lov / jt / ms / se": "LOV",
  "lov / ms": "LOV",
  "aoe magic nuker": "LOV",
  "sacrifice defender": "Devo",
  "dps paladin": "DPS",
  tank: "Tank",
  "agi knight": "AGI",
  "bolter/diamond dust": "Bolt",
  "magic dps (bolts)": "Bolt",
  "crit / double attack": "Crit",
  elemental: "Elem",
  lp: "LP",
  "magic support": "Supp",
  support: "Supp",
  "ms/quag": "MS/Q",
  gatling: "Gatl",
  gattling: "Gatl",
  "falcon (adl)": "ADL",
  "fas(adl)": "ADL",
  "fas (adl)": "ADL",
  falconer: "ADL",
  faw: "FAW",
  trapper: "Trap",
  "dagger / strip": "Strip",
  "disruption dps": "Disr",
  utility: "Util",
  "breaker utility": "Util",
  "cart termination": "CT",
  "cart build": "Cart",
  "axe boom": "Axe",
  "axe crit": "Axe",
  "axe blade build": "Axe",
  dps: "DPS",
  "all-rounder": "Flex",
  breaker: "Brk",
  general: "Gen"
};

export function formatShortBuildLabel(build?: string | null): string {
  const trimmed = (build ?? "").trim();
  if (!trimmed) return "Gen";
  const mapped = SHORT_BUILD_MAP[trimmed.toLowerCase()];
  if (mapped) return mapped;
  if (trimmed.length <= 5) return trimmed;
  return trimmed.slice(0, 5).trim();
}
