import { describe, it, expect } from "vitest";
import { generateRosterPlan, getUnassignedMembers, createEmptyRosterTemplate } from "@/src/lib/roster";
import { normalizeSavedRosterSnapshot } from "@/src/features/shared/tactical-helpers";
import type { Member, ClassBenchmark } from "@/src/types";

describe("roster.ts unit tests", () => {
  const benchmarks: ClassBenchmark[] = [
    {
      id: "b-dps",
      className: "Sniper",
      buildType: "ADL",
      role: "DPS",
      requirements: [{ key: "atk", label: "ATK", min: 1000, recommended: 2000, weight: 10, priority: "Critical" }]
    },
    {
      id: "b-healer",
      className: "High Priest",
      buildType: "Support",
      role: "Healer",
      requirements: [{ key: "hp", label: "HP", min: 10000, recommended: 20000, weight: 10, priority: "Critical" }]
    }
  ];

  const createMembers = (count: number): Member[] => {
    return Array.from({ length: count }, (_, i) => ({
      id: `m-${i + 1}`,
      ign: `Player_${i + 1}`,
      discord: `Player_${i + 1}#0001`,
      discordId: `disc-${i + 1}`,
      role: i % 4 === 0 ? "Healer" : "DPS",
      mainClass: i % 4 === 0 ? "High Priest" : "Sniper",
      buildType: i % 4 === 0 ? "Support" : "ADL",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      performanceScore: 70 + (i % 25),
      attendanceScore: 80 + (i % 20),
      allocationScore: 75,
      stats: { atk: 1500, hp: 15000 },
    }));
  };

  it("generateRosterPlan builds Elite Team and Sub Team raids", () => {
    const members = createMembers(60);
    const plan = generateRosterPlan(members, benchmarks);

    expect(plan.raids.length).toBe(2);
    expect(plan.raids[0].name).toBe("Elite Team");
    expect(plan.raids[1].name).toBe("Sub Team");
    expect(plan.raids[0].parties.length).toBe(12);
    expect(plan.raids[1].parties.length).toBe(18);
    const totalSlots = plan.raids.reduce((sum, r) => sum + r.parties.reduce((pSum, p) => pSum + p.slots.length, 0), 0);
    expect(totalSlots).toBe(150);
  });

  it("generateRosterPlan respects excludedMemberIds", () => {
    const members = createMembers(10);
    const plan = generateRosterPlan(members, benchmarks, ["m-1", "m-2"]);

    expect(plan.excluded.map((m) => m.id)).toEqual(["m-1", "m-2"]);
    const assignedIds = plan.raids.flatMap((r) =>
      r.parties.flatMap((p) => p.slots.map((s) => s.member?.id).filter(Boolean))
    );
    expect(assignedIds).not.toContain("m-1");
    expect(assignedIds).not.toContain("m-2");
  });

  it("getUnassignedMembers correctly returns members not assigned to slots", () => {
    const members = createMembers(10);
    const plan = generateRosterPlan(members.slice(0, 5), benchmarks);
    const unassigned = getUnassignedMembers(plan.raids, members);

    expect(unassigned.length).toBeGreaterThan(0);
    expect(unassigned.map((m) => m.id)).toContain("m-10");
  });

  it("verifies Party 18 Slot 5 exists in Sub Team with DPS role", () => {
    const emptyTemplate = createEmptyRosterTemplate();
    const subTeam = emptyTemplate.find((r) => r.id === "sub");
    expect(subTeam).toBeDefined();
    expect(subTeam?.parties.length).toBe(18);

    const party18 = subTeam?.parties[17];
    expect(party18?.number).toBe(18);
    expect(party18?.slots.length).toBe(5);

    const slot5 = party18?.slots[4];
    expect(slot5?.id).toBe("sub-p18-s5");
    expect(slot5?.role).toBe("DPS");
  });

  it("normalizes historical 130-slot snapshot expanding Sub Team to 18 parties (150 total capacity)", () => {
    // Construct legacy snapshot: 12 Elite (60 slots) + 14 Sub (70 slots)
    const empty150 = createEmptyRosterTemplate();
    const elite = empty150[0];
    const legacySub = {
      ...empty150[1],
      parties: empty150[1].parties.slice(0, 14)
    };

    expect(legacySub.parties.length).toBe(14);
    const legacySnapshot = [elite, legacySub];

    const normalized = normalizeSavedRosterSnapshot(legacySnapshot);
    expect(normalized).not.toBeNull();
    expect(normalized![0].parties.length).toBe(12);
    expect(normalized![1].parties.length).toBe(18);

    const totalSlots = normalized!.reduce((sum, r) => sum + r.parties.reduce((pSum, p) => pSum + p.slots.length, 0), 0);
    expect(totalSlots).toBe(150);
  });

  it("ensures 150-slot snapshot normalization is idempotent", () => {
    const template = createEmptyRosterTemplate();
    const once = normalizeSavedRosterSnapshot(template);
    expect(once).not.toBeNull();
    const twice = normalizeSavedRosterSnapshot(once!);
    expect(twice).not.toBeNull();
    expect(twice![0].parties.length).toBe(12);
    expect(twice![1].parties.length).toBe(18);
  });

  it("preserves locked slots and zero attendance/PvP scores in roster assignments", () => {
    const zeroMember: Member = {
      id: "m-zero-score",
      ign: "ZeroPlayer",
      discord: "",
      discordId: "",
      mainClass: "High Priest",
      buildType: "Support",
      joinDate: "",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "Healer",
      attendanceScore: 0,
      allocationScore: 0,
      performanceScore: 0,
      stats: { hp: 50000 }
    };

    const plan = generateRosterPlan([zeroMember], benchmarks);
    const assignedSlot = plan.raids
      .flatMap((r) => r.parties.flatMap((p) => p.slots))
      .find((s) => s.member?.id === "m-zero-score");

    expect(assignedSlot).toBeDefined();
    expect(assignedSlot?.member?.attendanceScore).toBe(0);
    expect(assignedSlot?.member?.performanceScore).toBe(0);
    expect(assignedSlot?.member?.allocationScore).toBe(0);
  });
});
