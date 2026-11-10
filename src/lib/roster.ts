import type {
  ClassBenchmark,
  Member,
  RoleName,
  RosterParty,
  RosterPlan,
  RosterRaid,
  RosterSlot
} from "@/src/types";
import { getBenchmarkForMember, rankMembersByClass, scoreMember } from "@/src/lib/scoring";

function compositeScore(member: Member, benchmarks: ClassBenchmark[]) {
  const benchmark = getBenchmarkForMember(member, benchmarks);
  // Auto-generate is benchmark-first: class standards ranking from highest to lowest.
  return scoreMember(member, benchmark).score;
}

function removeBest(
  candidates: Array<{ member: Member; score: number }>,
  predicate: (member: Member) => boolean
) {
  const index = candidates.findIndex(({ member }) => predicate(member));
  if (index === -1) return undefined;
  const [picked] = candidates.splice(index, 1);
  return picked;
}

function removeBestWithClassPreference(
  candidates: Array<{ member: Member; score: number }>,
  predicate: (member: Member) => boolean,
  usedClasses: Set<string>
) {
  const uniqueIndex = candidates.findIndex(
    ({ member }) => predicate(member) && !usedClasses.has(member.mainClass)
  );
  if (uniqueIndex !== -1) {
    const [picked] = candidates.splice(uniqueIndex, 1);
    return picked;
  }
  return removeBest(candidates, predicate);
}

function isAllRounder(role: RoleName) {
  return role === "All-Rounder";
}

function isSupport(role: RoleName) {
  return role === "Support";
}

function makeSlot(
  raidId: string,
  partyNumber: number,
  slotNumber: number,
  role: RoleName,
  picked?: { member: Member; score: number }
): RosterSlot {
  return {
    id: `${raidId}-p${partyNumber}-s${slotNumber}`,
    role,
    member: picked?.member,
    score: picked?.score,
    locked: false
  };
}

function getPartyWarnings(slots: RosterSlot[]) {
  const warnings: string[] = [];
  const members = slots.map((slot) => slot.member).filter(Boolean) as Member[];
  const classes = new Map<string, number>();

  members.forEach((member) => {
    classes.set(member.mainClass, (classes.get(member.mainClass) ?? 0) + 1);
  });

  if (!members.some((member) => member.role === "Healer")) {
    warnings.push("Missing healer");
  }
  if (!members.some((member) => isAllRounder(member.role))) {
    warnings.push("Missing all-rounder");
  }
  if (!members.some((member) => isSupport(member.role))) {
    warnings.push("Missing support");
  }

  classes.forEach((count, className) => {
    if (count > 1) warnings.push(`Duplicate ${className} x${count}`);
  });

  return warnings;
}

function buildRaid(
  name: RosterRaid["name"],
  raidId: string,
  pool: Array<{ member: Member; score: number }>,
  partyCount: number
): RosterRaid {
  const available = [...pool];
  const parties: RosterParty[] = [];
  const roles: RoleName[] = ["Healer", "All-Rounder", "Support", "DPS", "DPS"];

  for (let partyIndex = 0; partyIndex < partyCount; partyIndex += 1) {
    const partyNumber = partyIndex + 1;
    const usedClasses = new Set<string>();
    const rolePicked: Array<{ member: Member; score: number } | undefined> = roles.map((role) => {
      const picked =
        role === "Healer"
          ? removeBestWithClassPreference(available, (member) => member.role === "Healer", usedClasses)
          : role === "All-Rounder"
            ? removeBestWithClassPreference(available, (member) => isAllRounder(member.role), usedClasses)
            : role === "Support"
              ? removeBestWithClassPreference(available, (member) => isSupport(member.role), usedClasses)
              : removeBestWithClassPreference(available, (member) => member.role === "DPS", usedClasses);
      if (picked) usedClasses.add(picked.member.mainClass);
      return picked;
    });

    // Fill any missing slots with highest remaining scores.
    for (let slotIndex = 0; slotIndex < rolePicked.length; slotIndex += 1) {
      if (rolePicked[slotIndex]) continue;
      const slotRole = roles[slotIndex];
      const flex =
        slotRole === "Healer"
          ? removeBestWithClassPreference(available, () => true, usedClasses)
          : removeBestWithClassPreference(
              available,
              (member) => member.role !== "Healer",
              usedClasses
            ) ?? removeBestWithClassPreference(available, () => true, usedClasses);
      if (!flex) break;
      rolePicked[slotIndex] = flex;
      usedClasses.add(flex.member.mainClass);
    }

    const slots = roles.map((role, slotIndex) => makeSlot(raidId, partyNumber, slotIndex + 1, role, rolePicked[slotIndex]));
    const strength = Math.round(
      slots.reduce((total, slot) => total + (slot.score ?? 0), 0) /
        Math.max(1, slots.filter((slot) => slot.member).length)
    );

    parties.push({
      id: `${raidId}-party-${partyNumber}`,
      number: partyNumber,
      slots,
      warnings: getPartyWarnings(slots),
      strength
    });
  }

  return {
    id: raidId,
    name,
    parties
  };
}

export const ELITE_PARTY_COUNT = 12;
export const SUB_PARTY_COUNT = 18;
export const SLOTS_PER_PARTY = 5;

function getRecommendedMainIds(members: Member[], benchmarks: ClassBenchmark[]) {
  const mainIds = new Set<string>();
  const classNames = Array.from(new Set(members.map((member) => member.mainClass)));
  classNames.forEach((className) => {
    rankMembersByClass(members, benchmarks, className)
      .slice(0, 8)
      .forEach((entry) => mainIds.add(entry.member.id));
  });
  return mainIds;
}

export function generateRosterPlan(
  members: Member[],
  benchmarks: ClassBenchmark[],
  excludedMemberIds: string[] = []
): RosterPlan {
  const active = members
    .filter((member) => member.status === "Active" && !excludedMemberIds.includes(member.id))
    .map((member) => ({
      member,
      score: compositeScore(member, benchmarks)
    }))
    .sort((a, b) => b.score - a.score);

  const recommendedMainIds = getRecommendedMainIds(
    active.map((entry) => entry.member),
    benchmarks
  );

  // Elite: prioritize Main recommendations first, then highest-scoring Sub.
  let elitePool = [
    ...active.filter((entry) => recommendedMainIds.has(entry.member.id)),
    ...active.filter((entry) => !recommendedMainIds.has(entry.member.id))
  ].slice(0, ELITE_PARTY_COUNT * SLOTS_PER_PARTY);

  // Ensure enough healers in Elite to fill healer slots across all Elite parties when available.
  const requiredHealers = Math.min(
    ELITE_PARTY_COUNT,
    active.filter((entry) => entry.member.role === "Healer").length
  );
  const eliteHealers = elitePool.filter((entry) => entry.member.role === "Healer").length;
  if (eliteHealers < requiredHealers) {
    const needed = requiredHealers - eliteHealers;
    const missingHealers = active
      .filter(
        (entry) =>
          entry.member.role === "Healer" &&
          !elitePool.some((eliteEntry) => eliteEntry.member.id === entry.member.id)
      )
      .slice(0, needed);

    if (missingHealers.length > 0) {
      const replaceable = elitePool
        .filter((entry) => entry.member.role !== "Healer")
        .sort((a, b) => a.score - b.score);
      const replaceIds = new Set(replaceable.slice(0, missingHealers.length).map((entry) => entry.member.id));
      elitePool = [
        ...elitePool.filter((entry) => !replaceIds.has(entry.member.id)),
        ...missingHealers
      ].sort((a, b) => b.score - a.score);
    }
  }

  const eliteIds = new Set(elitePool.map((entry) => entry.member.id));

  // Sub team: prioritize Sub recommendations first from remaining pool.
  const remaining = active.filter((entry) => !eliteIds.has(entry.member.id));
  const subPool = [
    ...remaining.filter((entry) => !recommendedMainIds.has(entry.member.id)),
    ...remaining.filter((entry) => recommendedMainIds.has(entry.member.id))
  ];

  const raids = [
    buildRaid("Elite Team", "elite", elitePool, ELITE_PARTY_COUNT),
    buildRaid("Sub Team", "sub", subPool, SUB_PARTY_COUNT)
  ];

  return {
    raids,
    excluded: members.filter((member) => excludedMemberIds.includes(member.id)),
    generatedAt: new Date().toISOString()
  };
}

export function createEmptyRosterTemplate(): RosterRaid[] {
  return [
    buildRaid("Elite Team", "elite", [], ELITE_PARTY_COUNT),
    buildRaid("Sub Team", "sub", [], SUB_PARTY_COUNT)
  ];
}

export function getUnassignedMembers(rosters: RosterRaid[], members: Member[]) {
  const assigned = new Set(
    rosters.flatMap((raid) =>
      raid.parties.flatMap((party) =>
        party.slots.map((slot) => slot.member?.id).filter(Boolean) as string[]
      )
    )
  );

  return members.filter((member) => member.status === "Active" && !assigned.has(member.id));
}
