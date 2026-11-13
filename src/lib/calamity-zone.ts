export const CALAMITY_CHANNEL_ID =
  process.env.CALAMITY_CHANNEL_ID ||
  process.env.NEXT_PUBLIC_CALAMITY_CHANNEL_ID ||
  "1567819500416536678";
export const CALAMITY_RUNNER_ROLE_ID =
  process.env.CALAMITY_RUNNER_ROLE_ID ||
  process.env.NEXT_PUBLIC_CALAMITY_RUNNER_ROLE_ID ||
  "1567821423710437459";

export type CalamityDifficulty = "Common" | "Hard" | "Nightmare" | "Hell" | "Endless";

export const CANONICAL_CALAMITY_BOSSES = [
  "Amon Ra",
  "Pharaoh",
  "Bloody Knight",
  "Dark Lord",
  "Anubis"
] as const;

export type CalamityBossName = (typeof CANONICAL_CALAMITY_BOSSES)[number];

export function getCalamityBossSortIndex(bossScope: string): number {
  const lower = String(bossScope || "").trim().toLowerCase();
  const idx = CANONICAL_CALAMITY_BOSSES.findIndex(
    (b) => b.toLowerCase() === lower
  );
  return idx >= 0 ? idx : 999;
}

export interface CalamityTierRequirement {
  aggressive: number | null;
  defensive: number | null;
}

export interface CalamityBossRow {
  boss: CalamityBossName;
  common: CalamityTierRequirement | null;
  hard: CalamityTierRequirement;
  nightmare: CalamityTierRequirement;
  hell: CalamityTierRequirement;
  endless: CalamityTierRequirement;
}

export const CALAMITY_BOSS_TABLE: readonly CalamityBossRow[] = [
  {
    boss: "Amon Ra",
    common: null,
    hard: { aggressive: 320, defensive: 240 },
    nightmare: { aggressive: 560, defensive: 480 },
    hell: { aggressive: 720, defensive: 640 },
    endless: { aggressive: 800, defensive: 720 }
  },
  {
    boss: "Pharaoh",
    common: { aggressive: 80, defensive: 80 },
    hard: { aggressive: 320, defensive: 240 },
    nightmare: { aggressive: 560, defensive: 480 },
    hell: { aggressive: 720, defensive: 640 },
    endless: { aggressive: 800, defensive: 720 }
  },
  {
    boss: "Bloody Knight",
    common: { aggressive: 160, defensive: 80 },
    hard: { aggressive: 480, defensive: 320 },
    nightmare: { aggressive: 640, defensive: 560 },
    hell: { aggressive: 760, defensive: 680 },
    endless: { aggressive: 800, defensive: 720 }
  },
  {
    boss: "Dark Lord",
    common: { aggressive: 160, defensive: 160 },
    hard: { aggressive: 480, defensive: 320 },
    nightmare: { aggressive: 640, defensive: 560 },
    hell: { aggressive: 760, defensive: 680 },
    endless: { aggressive: 800, defensive: 720 }
  },
  {
    boss: "Anubis",
    common: { aggressive: 240, defensive: 160 },
    hard: { aggressive: 480, defensive: 320 },
    nightmare: { aggressive: 640, defensive: 560 },
    hell: { aggressive: 800, defensive: 720 },
    endless: { aggressive: 800, defensive: 720 }
  }
] as const;

export const CALAMITY_BOSS_SCOPES = [
  "All Bosses",
  ...CANONICAL_CALAMITY_BOSSES
] as const;

export function expandBossSelection(input: unknown): CalamityBossName[] {
  const rawItems: string[] = Array.isArray(input)
    ? input.map((v) => String(v || "").trim()).filter(Boolean)
    : typeof input === "string" && input.trim()
      ? [input.trim()]
      : [];

  if (rawItems.length === 0) {
    return [...CANONICAL_CALAMITY_BOSSES];
  }

  const selected = new Set<CalamityBossName>();
  for (const item of rawItems) {
    const lower = item.toLowerCase();
    if (lower === "all" || lower === "all bosses") {
      return [...CANONICAL_CALAMITY_BOSSES];
    }
    if (lower === "amon ra & pharaoh") {
      selected.add("Amon Ra");
      selected.add("Pharaoh");
      continue;
    }
    if (lower === "bloody knight / dark lord / anubis") {
      selected.add("Bloody Knight");
      selected.add("Dark Lord");
      selected.add("Anubis");
      continue;
    }
    for (const canonical of CANONICAL_CALAMITY_BOSSES) {
      if (canonical.toLowerCase() === lower) {
        selected.add(canonical);
      }
    }
  }

  if (selected.size === 0) {
    return [...CANONICAL_CALAMITY_BOSSES];
  }

  return CANONICAL_CALAMITY_BOSSES.filter((b) => selected.has(b));
}

export interface CalamityCoRunner {
  ign: string;
  discordId: string;
  mainClass: string;
}

export interface CalamityRunnerLeaderboardEntry {
  ign: string;
  discordId: string;
  mainClass: string;
  totalBossesHelped: number;
  leadClears: number;
  assistClears: number;
  uniqueMembersHelped: number;
}

export type CalamityLeaderboardTimeframe = "week" | "all_time";

export function parseCalamityCoRunnersFromNotes(notesRaw: unknown): CalamityCoRunner[] {
  if (typeof notesRaw !== "string" || !notesRaw.trim().startsWith("{")) {
    return [];
  }
  try {
    const parsed = JSON.parse(notesRaw);
    if (!parsed || !Array.isArray(parsed.coRunners)) {
      return [];
    }
    const list: CalamityCoRunner[] = [];
    for (const item of parsed.coRunners) {
      if (item && typeof item.ign === "string" && item.ign.trim()) {
        list.push({
          ign: item.ign.trim(),
          discordId: typeof item.discordId === "string" ? item.discordId.trim() : "",
          mainClass:
            typeof item.mainClass === "string" && item.mainClass.trim()
              ? item.mainClass.trim()
              : "Adventurer"
        });
      }
    }
    return list;
  } catch {
    return [];
  }
}

export interface CalamityQueueEntry {
  id: string;
  discordId: string;
  ign: string;
  mainClass: string;
  difficulty: CalamityDifficulty;
  bossScope: string;
  aggressiveStat: number;
  defensiveStat: number;
  eabTier: string;
  gearRating: number;
  status: "Queued" | "In Run" | "Completed" | "Cancelled";
  notes: string;
  runnerIgn: string | null;
  runnerDiscordId: string | null;
  coRunners?: CalamityCoRunner[];
  source: "discord" | "web";
  createdAt: string;
  updatedAt: string;
  completedAt: string | null;
  weeklyClears?: number;
}

export function formatTierRequirementLines(req: CalamityTierRequirement | null): string[] {
  if (!req || req.aggressive === null || req.defensive === null) {
    return ["—"];
  }
  return [`A ${req.aggressive}`, `D ${req.defensive}`];
}

export function canUserCompleteCalamityRun(
  portalRole: string | null | undefined,
  discordRoles: readonly string[] | null | undefined
): boolean {
  if (
    portalRole === "admin" ||
    portalRole === "superadmin" ||
    portalRole === "godadmin"
  ) {
    return true;
  }
  if (Array.isArray(discordRoles) && discordRoles.includes(CALAMITY_RUNNER_ROLE_ID)) {
    return true;
  }
  return false;
}

export function getStartOfCurrentWeekUtc8Iso(now: Date = new Date()): string {
  // Compute Monday 06:00:00 in UTC+8 (Manila / Weekly CZ Reset Time)
  const utc8OffsetMs = 8 * 60 * 60 * 1000;
  const utc8Date = new Date(now.getTime() + utc8OffsetMs);
  const dayOfWeek = utc8Date.getUTCDay(); // 0 = Sun, 1 = Mon, ... 6 = Sat
  let daysSinceMonday = dayOfWeek === 0 ? 6 : dayOfWeek - 1;
  if (dayOfWeek === 1 && utc8Date.getUTCHours() < 6) {
    daysSinceMonday = 7;
  }
  const mondayUtc8 = new Date(
    Date.UTC(
      utc8Date.getUTCFullYear(),
      utc8Date.getUTCMonth(),
      utc8Date.getUTCDate() - daysSinceMonday,
      6,
      0,
      0,
      0
    ) - utc8OffsetMs
  );
  return mondayUtc8.toISOString();
}

export function getStartOfCurrentDayUtc8Iso(now: Date = new Date()): string {
  // Compute Today 00:00:00 in UTC+8 (Manila / Server Daily Reset Time)
  const utc8OffsetMs = 8 * 60 * 60 * 1000;
  const utc8Date = new Date(now.getTime() + utc8OffsetMs);
  const midnightUtc8 = new Date(
    Date.UTC(
      utc8Date.getUTCFullYear(),
      utc8Date.getUTCMonth(),
      utc8Date.getUTCDate(),
      0,
      0,
      0,
      0
    ) - utc8OffsetMs
  );
  return midnightUtc8.toISOString();
}
