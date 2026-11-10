import type { Member, RoleName, RosterParty, RosterRaid, RosterSlot, WarMode } from "@/src/types";

export interface TacticalRaidGroup {
  id: string;
  name: string;
  subtitle: string;
  badgeClass: string;
  partyNumbers: number[];
}

export function getTacticalRaidGroups(
  warMode: WarMode,
  isElite: boolean,
  totalParties: number = 12
): TacticalRaidGroup[] {
  if (isElite) {
    if (warMode === "GL") {
      return [
        {
          id: "gl-elite-top",
          name: "TOP RAID",
          subtitle: "Top lane parties 1–4",
          badgeClass: "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shadow-sm",
          partyNumbers: [1, 4, 7, 10]
        },
        {
          id: "gl-elite-mid",
          name: "MID RAID",
          subtitle: "Mid lane parties 1–4",
          badgeClass: "bg-blue-500/20 text-blue-300 border border-blue-500/40 shadow-sm",
          partyNumbers: [2, 5, 8, 11]
        },
        {
          id: "gl-elite-bot",
          name: "BOT RAID",
          subtitle: "Bot lane parties 1–4",
          badgeClass: "bg-purple-500/20 text-purple-300 border border-purple-500/40 shadow-sm",
          partyNumbers: [3, 6, 9, 12]
        }
      ];
    } else {
      return [
        {
          id: "woe-raid-elite-1",
          name: "WOE RAID ELITE 1",
          subtitle: "Alpha and Bravo parties",
          badgeClass: "bg-indigo-500/25 text-indigo-200 border border-indigo-400/50 shadow-[0_0_15px_rgba(99,102,241,0.2)]",
          partyNumbers: [1, 2, 3, 4, 5, 6]
        },
        {
          id: "woe-raid-elite-2",
          name: "WOE RAID ELITE 2",
          subtitle: "Charlie and Delta parties",
          badgeClass: "bg-rose-500/25 text-rose-200 border border-rose-400/50 shadow-[0_0_15px_rgba(244,63,94,0.2)]",
          partyNumbers: [7, 8, 9, 10, 11, 12]
        }
      ];
    }
  } else {
    if (warMode === "GL") {
      const groups: TacticalRaidGroup[] = [
        {
          id: "gl-sub-top",
          name: "SUB TOP RAID",
          subtitle: "Top Lane Secondary Reserves (Parties 1, 4, 7, 10, 13, 16)",
          badgeClass: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
          partyNumbers: [1, 4, 7, 10, 13, 16]
        },
        {
          id: "gl-sub-mid",
          name: "SUB MID RAID",
          subtitle: "Mid Lane Secondary Reserves (Parties 2, 5, 8, 11, 14, 17)",
          badgeClass: "bg-blue-500/15 text-blue-300 border border-blue-500/30",
          partyNumbers: [2, 5, 8, 11, 14, 17]
        },
        {
          id: "gl-sub-bot",
          name: "SUB BOT RAID",
          subtitle: "Bot Lane Secondary Reserves (Parties 3, 6, 9, 12, 15, 18)",
          badgeClass: "bg-purple-500/15 text-purple-300 border border-purple-500/30",
          partyNumbers: [3, 6, 9, 12, 15, 18]
        }
      ];
      if (totalParties > 18) {
        const extra: number[] = [];
        for (let i = 19; i <= totalParties; i++) extra.push(i);
        groups.push({
          id: "gl-sub-overflow",
          name: "SUB RESERVES",
          subtitle: "Overflow Backup Squads",
          badgeClass: "bg-slate-700/40 text-slate-300 border border-slate-600",
          partyNumbers: extra
        });
      }
      return groups;
    } else {
      const groups: TacticalRaidGroup[] = [
        {
          id: "woe-sub-raid-1",
          name: "WOE SUB RAID 1",
          subtitle: "Frontline & Citadel Reserves (Parties 1–9)",
          badgeClass: "bg-indigo-500/20 text-indigo-300 border border-indigo-500/40",
          partyNumbers: [1, 2, 3, 4, 5, 6, 7, 8, 9]
        },
        {
          id: "woe-sub-raid-2",
          name: "WOE SUB RAID 2",
          subtitle: "Inner Castle & Emperium Flank (Parties 10–18)",
          badgeClass: "bg-rose-500/20 text-rose-300 border border-rose-500/40",
          partyNumbers: [10, 11, 12, 13, 14, 15, 16, 17, 18]
        }
      ];
      if (totalParties > 18) {
        const extra: number[] = [];
        for (let i = 19; i <= totalParties; i++) extra.push(i);
        groups.push({
          id: "woe-sub-overflow",
          name: "WOE AUXILIARY",
          subtitle: "Castle Reinforcement Reserves",
          badgeClass: "bg-slate-700/40 text-slate-300 border border-slate-600",
          partyNumbers: extra
        });
      }
      return groups;
    }
  }
}

export function getTacticalPartyRole(
  warMode: WarMode,
  isElite: boolean,
  partyNumber: number
): string {
  if (isElite) {
    if (warMode === "GL") {
      const glEliteRoles: Record<number, string> = {
        1: "TOP 1",
        4: "TOP 2",
        7: "TOP 3",
        10: "TOP 4",
        2: "MID 1",
        5: "MID 2",
        8: "MID 3",
        11: "MID 4",
        3: "BOT 1",
        6: "BOT 2",
        9: "BOT 3",
        12: "BOT 4"
      };
      return glEliteRoles[partyNumber] ?? `SQUAD ${partyNumber}`;
    } else {
      const woeEliteRoles: Record<number, string> = {
        1: "ALPHA 1",
        2: "ALPHA 2",
        3: "ALPHA 3",
        4: "BRAVO 1",
        5: "BRAVO 2",
        6: "BRAVO 3",
        7: "CHARLIE 1",
        8: "CHARLIE 2",
        9: "CHARLIE 3",
        10: "DELTA 1",
        11: "DELTA 2",
        12: "DELTA 3"
      };
      return woeEliteRoles[partyNumber] ?? `PARTY ${partyNumber}`;
    }
  } else {
    if (warMode === "GL") {
      const subRoles: Record<number, string> = {
        1: "SUB TOP 1",
        4: "SUB TOP 2",
        7: "SUB TOP 3",
        10: "SUB TOP 4",
        13: "SUB TOP MVP",
        16: "SUB FLEX TOP",
        2: "SUB MID 1",
        5: "SUB MID 2",
        8: "SUB MID 3",
        11: "SUB MID 4",
        14: "SUB MID MVP",
        17: "SUB FLEX MID",
        3: "SUB BOT 1",
        6: "SUB BOT 2",
        9: "SUB BOT 3",
        12: "SUB BOT 4",
        15: "SUB BOT MVP",
        18: "SUB FLEX BOT"
      };
      return subRoles[partyNumber] ?? `SUB RES ${partyNumber}`;
    } else {
      return `Party ${partyNumber}`;
    }
  }
}

export function getRosterPartyLabel(
  raid: RosterRaid,
  party: RosterParty,
  partyNamesMeta?: Record<string, Record<string, string>>,
  warMode: WarMode = "GL"
): string {
  const customName = partyNamesMeta?.[raid.name]?.[String(party.number)];
  const isGlLaneName = Boolean(customName && /^(sub\s+)?(top|mid|bot|flex|squad|party\s+\d+|woe\s+elite)/i.test(customName));
  const effectiveCustomName = warMode === "WOE" && isGlLaneName ? undefined : customName;
  if (effectiveCustomName) return effectiveCustomName;
  const isElite = raid.name === "Elite Team";
  return getTacticalPartyRole(warMode, isElite, party.number);
}

export function clearRosterAssignments(raids: RosterRaid[]): RosterRaid[] {
  return raids.map((raid) => ({
    ...raid,
    parties: raid.parties.map((party) => ({
      ...party,
      slots: party.slots.map((slot) => ({
        ...slot,
        member: undefined,
        score: undefined,
        locked: false
      })),
      warnings: [],
      strength: 0
    }))
  }));
}

export function computePartyMeta(slots: RosterSlot[]) {
  const members = slots.map((s) => s.member).filter(Boolean) as Member[];
  const warnings: string[] = [];

  if (members.length > 0) {
    if (!members.some((m) => m.role === 'Healer')) {
      warnings.push('Missing healer');
    }
    if (!members.some((m) => m.role === 'Support')) {
      warnings.push('Missing support');
    }
    if (!members.some((m) => m.role === 'All-Rounder')) {
      warnings.push('Missing all-rounder');
    }

    const classCounts = new Map<string, number>();
    for (const m of members) {
      classCounts.set(m.mainClass, (classCounts.get(m.mainClass) ?? 0) + 1);
    }
    for (const [cls, count] of classCounts.entries()) {
      if (count > 1) {
        warnings.push('Duplicate ' + cls + ' x' + count);
      }
    }
  }

  const strength = Math.round(
    slots.reduce((total, slot) => total + (slot.score ?? 0), 0) /
      Math.max(1, members.length)
  );

  return { warnings, strength };
}

export function isRecomputableCompositionWarning(w: string): boolean {
  return /^(Missing (healer|support|all-rounder)|Duplicate .+ x\d+)$/i.test(w.trim());
}

export function computeEffectivePartyWarnings(
  slots: RosterSlot[],
  existingWarnings: string[] = []
): string[] {
  const liveMeta = computePartyMeta(slots);
  const independentWarnings = (existingWarnings || []).filter(
    (w) => !isRecomputableCompositionWarning(w)
  );
  return Array.from(new Set([...(liveMeta.warnings || []), ...independentWarnings]));
}

export function renumberRosterParties(raidId: string, parties: RosterParty[]) {
  return parties.map((party, partyIndex) => {
    const partyNumber = partyIndex + 1;
    return {
      ...party,
      id: `${raidId}-party-${partyNumber}`,
      number: partyNumber,
      slots: party.slots.map((slot, slotIndex) => ({
        ...slot,
        id: `${raidId}-p${partyNumber}-s${slotIndex + 1}`
      }))
    };
  });
}

export function chunkPreviewParties(parties: RosterParty[], size = 4) {
  const rows: RosterParty[][] = [];
  for (let index = 0; index < parties.length; index += size) {
    rows.push(parties.slice(index, index + size));
  }
  return rows;
}

function createEmptyParty(raidId: string, partyNumber: number): RosterParty {
  const roles: RoleName[] = ["Healer", "All-Rounder", "Support", "DPS", "DPS"];
  const slots: RosterSlot[] = roles.map((role, slotIndex) => ({
    id: `${raidId}-p${partyNumber}-s${slotIndex + 1}`,
    role,
    member: undefined,
    score: undefined,
    locked: false
  }));
  return {
    id: `${raidId}-party-${partyNumber}`,
    number: partyNumber,
    slots,
    warnings: ["Missing healer", "Missing all-rounder", "Missing support"],
    strength: 0
  };
}

function expandSubPartiesTo18(existingParties: RosterParty[]): RosterParty[] {
  if (existingParties.length >= 18) {
    return existingParties.slice(0, 18);
  }
  const expanded = [...existingParties];
  for (let pNum = existingParties.length + 1; pNum <= 18; pNum++) {
    expanded.push(createEmptyParty("sub", pNum));
  }
  return expanded;
}

export function normalizeSavedRosterSnapshot(raids: RosterRaid[]): RosterRaid[] | null {
  const elite = raids.find((raid) => raid.id === "elite");
  const sub = raids.find((raid) => raid.id === "sub");
  if (elite?.parties.length === 12 && sub?.parties.length === 18) {
    return [elite, sub];
  }
  if (elite?.parties.length === 12 && sub?.parties.length === 14) {
    return [
      elite,
      {
        ...sub,
        parties: expandSubPartiesTo18(sub.parties)
      }
    ];
  }

  const oldSub1 = raids.find((raid) => raid.id === "sub-raid-1");
  const oldSub2 = raids.find((raid) => raid.id === "sub-raid-2");
  if (elite?.parties.length !== 12 || oldSub1?.parties.length !== 7 || oldSub2?.parties.length !== 7) {
    return null;
  }

  const mergedSubParties = [...oldSub1.parties, ...oldSub2.parties].map((party, index) => {
    const partyNumber = index + 1;
    const slots = party.slots.map((slot, slotIndex) => ({
      ...slot,
      id: `sub-p${partyNumber}-s${slotIndex + 1}`
    }));
    return {
      ...party,
      id: `sub-party-${partyNumber}`,
      number: partyNumber,
      slots,
      ...computePartyMeta(slots)
    };
  });

  const mergedSub: RosterRaid = {
    id: "sub",
    name: "Sub Team",
    parties: expandSubPartiesTo18(mergedSubParties)
  };

  return [
    elite,
    mergedSub
  ];
}

