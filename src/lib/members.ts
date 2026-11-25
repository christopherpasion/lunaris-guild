import { supabase } from "@/src/lib/supabase";
import { normalizeSavedClassName } from "@/src/lib/class-names";
import { isTrailblazerOrHigherTitle } from "@/src/lib/guild-import";
import type { Member, ClassName, RoleName, StatBlock } from "@/src/types";

export const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isAuthoritativeUuid(val: unknown): boolean {
  return typeof val === "string" && UUID_REGEX.test(val.trim());
}

export function parseNumericScore(val: unknown, fallback: number): number {
  if (val === null || val === undefined) return fallback;
  if (typeof val === "boolean") return fallback;
  if (typeof val === "string" && val.trim() === "") return fallback;
  const num = Number(val);
  return !Number.isNaN(num) && Number.isFinite(num) ? num : fallback;
}

export function normalizeMemberRow(row: any): Member {
  let stats: StatBlock = {};
  const statList: any[] = Array.isArray(row.member_stats)
    ? row.member_stats
    : row.member_stats
    ? [row.member_stats]
    : [];

  // The latest stat snapshot is directly authoritative for the member (no officer approval bottleneck)
  const effectiveStat = statList.length > 0 ? statList[0] : null;
  if (effectiveStat?.stats) {
    stats = { ...effectiveStat.stats };
    const hp = Number(stats.hp ?? stats.maxHp ?? 0);
    const def = Number(stats.defense ?? stats.pdef ?? stats.def ?? 0);
    const mdef = Number(stats.magicDefense ?? stats.mdef ?? 0);
    stats.hp = hp;
    stats.maxHp = hp;
    stats.defense = def;
    stats.pdef = def;
    stats.magicDefense = mdef;
    stats.mdef = mdef;
  }

  const rawStatus = typeof row.status === "string" ? row.status.trim() : "";
  const isArchivedFallback = Boolean(
    !rawStatus &&
    row.notes &&
    (row.notes.includes("Archived") || row.notes.includes("Left Guild"))
  );
  const status: "Active" | "Inactive" | "Retired" =
    rawStatus === "Active" || rawStatus === "Inactive" || rawStatus === "Retired"
      ? rawStatus
      : isArchivedFallback
      ? "Inactive"
      : "Active";

  const rawRank = String(row.rank || "Member").trim();
  const VALID_RANKS = ["Guild Leader", "Officer", "Core", "Member", "Trial", "Leadership"];
  const rank: any = VALID_RANKS.includes(rawRank) ? rawRank : "Member";

  const rawRole = String(row.role || "DPS").trim();
  const VALID_ROLES = ["Healer", "All-Rounder", "DPS", "Support", "Breaker"];
  const role: RoleName = (VALID_ROLES.includes(rawRole) ? rawRole : "DPS") as RoleName;

  const cleanIgn = typeof row.ign === "string" ? row.ign.trim() : String(row.ign || "").trim();

  return {
    id: String(row.id || "").trim() || row.id,
    ign: cleanIgn,
    discord: typeof row.discord_name === "string" ? row.discord_name.trim() : "",
    discordId: typeof row.discord_id === "string" ? row.discord_id.trim() : "",
    mainClass: (normalizeSavedClassName(row.main_class) ?? row.main_class) as ClassName,
    secondaryClass: (normalizeSavedClassName(row.secondary_class) ?? row.secondary_class) as ClassName || undefined,
    buildType: row.build_type || "General",
    joinDate: row.join_date || "",
    rank,
    status,
    mainTeamAssignment: (row.main_team_assignment || "Bench") as any,
    notes: row.notes || "",
    role,
    stats,
    attendanceScore:
      row.attendance_score !== null &&
      row.attendance_score !== undefined &&
      !Number.isNaN(Number(row.attendance_score))
        ? parseNumericScore(row.attendance_score, 100)
        : 100,
    allocationScore:
      row.auction_allocation_score !== null && row.auction_allocation_score !== undefined
        ? parseNumericScore(row.auction_allocation_score, 0)
        : 0,
    performanceScore:
      row.performance_score !== null && row.performance_score !== undefined
        ? parseNumericScore(row.performance_score, 0)
        : 0,
    hasUltimate:
      Boolean(row.has_ultimate ?? (stats as any).has_ultimate) ||
      isTrailblazerOrHigherTitle(typeof (stats as any).title === "string" ? (stats as any).title : null),
    hasHydra: Boolean(row.has_hydra ?? (stats as any).has_hydra),
    hasSkelWorker: Boolean(row.has_skel_worker ?? (stats as any).has_skel_worker),
    censusResponse:
      row.census_response ||
      (typeof (stats as any).census_response === "string" ? (stats as any).census_response : ""),
    previousIgns: Array.isArray(row.previous_igns) ? row.previous_igns : [],
    pendingProofUrl: Boolean(effectiveStat?.stats?.proof_expired)
      ? null
      : (Array.isArray(effectiveStat?.screenshot_urls) && effectiveStat.screenshot_urls[0]) ||
        (Array.isArray(effectiveStat?.stats?.screenshot_urls) && effectiveStat.stats.screenshot_urls[0]) ||
        effectiveStat?.screenshot_url ||
        effectiveStat?.stats?.screenshot_url ||
        null,
    pendingProofUrls: Boolean(effectiveStat?.stats?.proof_expired)
      ? []
      : Array.isArray(effectiveStat?.screenshot_urls)
      ? effectiveStat.screenshot_urls.filter((u: any) => typeof u === "string" && Boolean(u.trim()))
      : Array.isArray(effectiveStat?.stats?.screenshot_urls)
      ? effectiveStat.stats.screenshot_urls.filter((u: any) => typeof u === "string" && Boolean(u.trim()))
      : effectiveStat?.screenshot_url
      ? [effectiveStat.screenshot_url]
      : effectiveStat?.stats?.screenshot_url
      ? [effectiveStat.stats.screenshot_url]
      : [],
    pendingProofCapturedAt: effectiveStat?.captured_at || null,
    pendingStats: null,
  };
}

export function normalizeMemberRows(rows: any[]): Member[] {
  if (!Array.isArray(rows) || rows.length === 0) return [];
  const seenUuids = new Set<string>();
  const seenSyntheticKeys = new Set<string>();
  const result: Member[] = [];

  for (const row of rows) {
    if (!row) continue;
    const member = normalizeMemberRow(row);
    if (!member.ign) continue;

    if (isAuthoritativeUuid(member.id)) {
      // Authoritative database UUID: deduplicate exact duplicate records with the same UUID
      const cleanUuid = String(member.id).toLowerCase().trim();
      if (seenUuids.has(cleanUuid)) {
        continue;
      }
      seenUuids.add(cleanUuid);
      result.push(member);
    } else {
      // Fallback/synthetic identity without authoritative UUID: deduplicate by tenant-scoped IGN
      const tenantKey = row.guild_id
        ? `${row.guild_id}:${member.ign.toLowerCase().trim()}`
        : member.ign.toLowerCase().trim();
      if (seenSyntheticKeys.has(tenantKey)) {
        continue;
      }
      seenSyntheticKeys.add(tenantKey);
      result.push(member);
    }
  }
  return result;
}

let inFlightFetchMembersPromise: Promise<Member[]> | null = null;

export async function fetchSupabaseMembers(): Promise<Member[]> {
  if (!supabase) {
    throw new Error("Supabase client is not configured");
  }
  const db = supabase;

  if (inFlightFetchMembersPromise) {
    return inFlightFetchMembersPromise;
  }

  const runFetch = async (): Promise<Member[]> => {
    const orderedQuery: any = db
      .from("members")
      .select(`
        id,
        ign,
        discord_name,
        discord_id,
        main_class,
        secondary_class,
        build_type,
        join_date,
        rank,
        status,
        main_team_assignment,
        notes,
        role,
        attendance_score,
        auction_allocation_score,
        performance_score,
        has_ultimate,
        has_hydra,
        has_skel_worker,
        census_response,
        previous_igns,
        member_stats (
          stats,
          source,
          screenshot_url,
          captured_at
        )
      `)
      .order("captured_at", { referencedTable: "member_stats", ascending: false })
      .order("ign", { ascending: true });

    const finalQuery =
      orderedQuery && typeof orderedQuery.limit === "function"
        ? orderedQuery.limit(1, { referencedTable: "member_stats" })
        : orderedQuery;

    const { data, error } = await finalQuery;

    if (error) {
      throw error;
    }

    return normalizeMemberRows(data);
  };

  const p = runFetch();
  inFlightFetchMembersPromise = p;
  try {
    return await p;
  } finally {
    if (inFlightFetchMembersPromise === p) {
      inFlightFetchMembersPromise = null;
    }
  }
}
