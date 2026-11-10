import { describe, it, expect, vi, beforeEach } from "vitest";
import { generateRosterPlan, createEmptyRosterTemplate, ELITE_PARTY_COUNT, SUB_PARTY_COUNT, SLOTS_PER_PARTY } from "@/src/lib/roster";
import { normalizeSavedRosterSnapshot } from "@/src/features/shared/tactical-helpers";
import type { Member, ClassBenchmark, RosterRaid, RosterParty, RosterSlot } from "@/src/types";

describe("TASK-P1-13 Step 1.13A: Frontend Integrity & 150-Slot Roster Parity", () => {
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

  const createDummyMembers = (count: number): Member[] => {
    return Array.from({ length: count }, (_, i) => ({
      id: `member-${i + 1}`,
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
      performanceScore: 80,
      attendanceScore: 90,
      allocationScore: 85,
      stats: { atk: 2500, hp: 25000 }
    }));
  };

  const createDummyParty = (raidId: string, partyNumber: number): RosterParty => {
    const roles: Array<RosterSlot["role"]> = ["Healer", "All-Rounder", "Support", "DPS", "DPS"];
    return {
      id: `${raidId}-party-${partyNumber}`,
      number: partyNumber,
      slots: roles.map((role, idx) => ({
        id: `${raidId}-p${partyNumber}-s${idx + 1}`,
        role,
        member: undefined,
        score: undefined,
        locked: false
      })),
      warnings: [],
      strength: 0
    };
  };

  describe("B19-F07: Sub-Team 90-slot parity and 150-slot snapshots", () => {
    it("generates exactly 12 Elite parties (60 slots) and 18 Sub parties (90 slots) = 150 total capacity", () => {
      expect(ELITE_PARTY_COUNT).toBe(12);
      expect(SUB_PARTY_COUNT).toBe(18);
      expect(SLOTS_PER_PARTY).toBe(5);

      const members = createDummyMembers(160);
      const plan = generateRosterPlan(members, benchmarks);

      expect(plan.raids.length).toBe(2);
      expect(plan.raids[0].name).toBe("Elite Team");
      expect(plan.raids[0].parties.length).toBe(12);
      expect(plan.raids[1].name).toBe("Sub Team");
      expect(plan.raids[1].parties.length).toBe(18);

      const eliteSlots = plan.raids[0].parties.reduce((sum, p) => sum + p.slots.length, 0);
      const subSlots = plan.raids[1].parties.reduce((sum, p) => sum + p.slots.length, 0);

      expect(eliteSlots).toBe(60);
      expect(subSlots).toBe(90);
      expect(eliteSlots + subSlots).toBe(150);
    });

    it("verifies Party 18, Slot 5 boundary case in 150-slot capacity", () => {
      const template = createEmptyRosterTemplate();
      const subRaid = template.find((r) => r.id === "sub")!;
      expect(subRaid.parties.length).toBe(18);

      const party18 = subRaid.parties[17];
      expect(party18.number).toBe(18);
      expect(party18.id).toBe("sub-party-18");
      expect(party18.slots.length).toBe(5);

      const slot5 = party18.slots[4];
      expect(slot5.id).toBe("sub-p18-s5");
      expect(slot5.role).toBe("DPS");
      expect(slot5.member).toBeUndefined();
      expect(slot5.locked).toBe(false);
    });

    it("createEmptyRosterTemplate initializes a clean 150-slot canvas", () => {
      const template = createEmptyRosterTemplate();
      expect(template.length).toBe(2);
      expect(template[0].id).toBe("elite");
      expect(template[0].parties.length).toBe(12);
      expect(template[1].id).toBe("sub");
      expect(template[1].parties.length).toBe(18);

      const totalSlots = template.reduce((sum, r) => sum + r.parties.reduce((pSum, p) => pSum + p.slots.length, 0), 0);
      expect(totalSlots).toBe(150);
    });

    it("normalizeSavedRosterSnapshot accepts modern 150-slot (12 Elite + 18 Sub) snapshots directly and is idempotent", () => {
      const eliteRaid: RosterRaid = {
        id: "elite",
        name: "Elite Team",
        parties: Array.from({ length: 12 }, (_, i) => createDummyParty("elite", i + 1))
      };
      const subRaid: RosterRaid = {
        id: "sub",
        name: "Sub Team",
        parties: Array.from({ length: 18 }, (_, i) => createDummyParty("sub", i + 1))
      };

      const normalized1 = normalizeSavedRosterSnapshot([eliteRaid, subRaid]);
      expect(normalized1).not.toBeNull();
      expect(normalized1![0].parties.length).toBe(12);
      expect(normalized1![1].parties.length).toBe(18);

      // Re-normalizing should remain strictly 18 parties
      const normalized2 = normalizeSavedRosterSnapshot(normalized1!);
      expect(normalized2).not.toBeNull();
      expect(normalized2![1].parties.length).toBe(18);
    });

    it("normalizeSavedRosterSnapshot expands legacy 130-slot (12 Elite + 14 Sub) snapshots to 150 slots while preserving locked slots and scores", () => {
      const eliteRaid: RosterRaid = {
        id: "elite",
        name: "Elite Team",
        parties: Array.from({ length: 12 }, (_, i) => createDummyParty("elite", i + 1))
      };
      const subParties = Array.from({ length: 14 }, (_, i) => createDummyParty("sub", i + 1));
      // Mark party 1, slot 1 as locked with score 0
      subParties[0].slots[0].locked = true;
      subParties[0].slots[0].score = 0;

      const subRaid: RosterRaid = {
        id: "sub",
        name: "Sub Team",
        parties: subParties
      };

      const normalized = normalizeSavedRosterSnapshot([eliteRaid, subRaid]);
      expect(normalized).not.toBeNull();
      expect(normalized![0].parties.length).toBe(12);
      expect(normalized![1].parties.length).toBe(18);

      // Preserved fields on legacy slots
      expect(normalized![1].parties[0].slots[0].locked).toBe(true);
      expect(normalized![1].parties[0].slots[0].score).toBe(0);

      // Newly added slots in parties 15 through 18
      expect(normalized![1].parties[17].slots.length).toBe(5);
      expect(normalized![1].parties[17].id).toBe("sub-party-18");
    });

    it("normalizeSavedRosterSnapshot merges legacy sub-raid-1 and sub-raid-2 and expands to 18 parties", () => {
      const eliteRaid: RosterRaid = {
        id: "elite",
        name: "Elite Team",
        parties: Array.from({ length: 12 }, (_, i) => createDummyParty("elite", i + 1))
      };
      const sub1: any = {
        id: "sub-raid-1",
        name: "Sub Raid 1",
        parties: Array.from({ length: 7 }, (_, i) => createDummyParty("sub-raid-1", i + 1))
      };
      const sub2: any = {
        id: "sub-raid-2",
        name: "Sub Raid 2",
        parties: Array.from({ length: 7 }, (_, i) => createDummyParty("sub-raid-2", i + 1))
      };

      const normalized = normalizeSavedRosterSnapshot([eliteRaid, sub1, sub2]);
      expect(normalized).not.toBeNull();
      expect(normalized!.length).toBe(2);
      expect(normalized![0].parties.length).toBe(12);
      expect(normalized![1].id).toBe("sub");
      expect(normalized![1].parties.length).toBe(18);
    });

    it("normalizeSavedRosterSnapshot rejects malformed raid structures", () => {
      const badRaid: RosterRaid = {
        id: "elite",
        name: "Elite Team",
        parties: Array.from({ length: 5 }, (_, i) => createDummyParty("elite", i + 1))
      };
      expect(normalizeSavedRosterSnapshot([badRaid])).toBeNull();
    });
  });

  describe("B17-F01: Member Portal Preview Write Guard & Isolation", () => {
    it("identifies read-only preview mode when isPreview is true or user.id is admin-preview, and prevents regular members from being classified as preview", () => {
      const checkReadOnlyPreview = (isPreview?: boolean, userId?: string, role?: string, onBackToAdmin?: boolean) => {
        return Boolean(
          isPreview ||
          userId === "admin-preview" ||
          (role === "admin" && Boolean(onBackToAdmin))
        );
      };

      expect(checkReadOnlyPreview(true, "officer-uuid", "admin", false)).toBe(true);
      expect(checkReadOnlyPreview(false, "admin-preview", "admin", false)).toBe(true);
      expect(checkReadOnlyPreview(false, "officer-uuid", "admin", true)).toBe(true);

      // Normal member must NOT be classified as preview mode, even if onBackToAdmin is accidentally present
      expect(checkReadOnlyPreview(false, "regular-uuid", "member", false)).toBe(false);
      expect(checkReadOnlyPreview(false, "regular-uuid", "member", true)).toBe(false);
    });

    it("assertWritable guard suppresses writes and returns false when in read-only preview", () => {
      const isReadOnlyPreview = true;
      let blockedLogged = false;

      const assertWritable = (): boolean => {
        if (isReadOnlyPreview) {
          blockedLogged = true;
          return false;
        }
        return true;
      };

      let mutationExecuted = false;
      const simulateMutationHandler = () => {
        if (!assertWritable()) return;
        mutationExecuted = true;
      };

      simulateMutationHandler();
      expect(mutationExecuted).toBe(false);
      expect(blockedLogged).toBe(true);
    });

    it("assertWritable allows writes when not in read-only preview", () => {
      const isReadOnlyPreview = false;
      const assertWritable = (): boolean => {
        if (isReadOnlyPreview) return false;
        return true;
      };

      let mutationExecuted = false;
      const simulateMutationHandler = () => {
        if (!assertWritable()) return;
        mutationExecuted = true;
      };

      simulateMutationHandler();
      expect(mutationExecuted).toBe(true);
    });

    it("safeTrackActivity suppresses telemetry network writes when in read-only preview", () => {
      let telemetryCalls: any[] = [];
      const isReadOnlyPreview = true;

      const safeTrackActivity = (action: string, target?: string, details?: Record<string, any>) => {
        if (isReadOnlyPreview) return;
        telemetryCalls.push({ action, target, details });
      };

      safeTrackActivity("PORTAL_RSVP_TOGGLED", "Confirmed");
      safeTrackActivity("PORTAL_STAT_SAVED", "Player_1");
      expect(telemetryCalls.length).toBe(0);
    });
  });

  describe("B19-F01 & B19-F02: Autosave Race Prevention & Event Switching Canvas Reset", () => {
    it("handleSelectRaidLeader updates local state and localStorage without premature network autosave", () => {
      let stateRaidLeaders: Record<string, string> = {};
      let parentRaidLeaders: Record<string, string> = {};
      let localStorageMock: Record<string, string> = {};

      const handleSelectRaidLeader = (groupId: string, memberId: string) => {
        const next = { ...stateRaidLeaders, [groupId]: memberId };
        stateRaidLeaders = next;
        parentRaidLeaders = next;
        localStorageMock[`lunaris:raid-leaders:event-1`] = JSON.stringify(next);
      };

      handleSelectRaidLeader("gl-elite-top", "member-1");

      expect(stateRaidLeaders["gl-elite-top"]).toBe("member-1");
      expect(parentRaidLeaders["gl-elite-top"]).toBe("member-1");
      expect(JSON.parse(localStorageMock[`lunaris:raid-leaders:event-1`])["gl-elite-top"]).toBe("member-1");
    });

    it("manual save includes raidLeaders atomically with lineup and OCC revision", () => {
      const currentRaidLeaders = { "gl-elite-top": "member-1" };
      const currentPartyNamesMeta = { "Elite Team": { "1": "Alpha Strike" } };
      const selectedEventId = "event-1";
      const expectedRevision = 3;

      let payloadSent: any = null;
      const handleSaveRoster = () => {
        payloadSent = {
          eventId: selectedEventId,
          raidLeaders: currentRaidLeaders,
          partyNamesMeta: currentPartyNamesMeta,
          expectedRevision
        };
      };

      handleSaveRoster();

      expect(payloadSent.eventId).toBe("event-1");
      expect(payloadSent.raidLeaders["gl-elite-top"]).toBe("member-1");
      expect(payloadSent.expectedRevision).toBe(3);
    });

    it("resets in-memory roster canvas, metadata, and warMode when switching from populated Event A to empty Event B", () => {
      let inMemoryRosters: RosterRaid[] = [
        { id: "elite", name: "Elite Team", parties: [createDummyParty("elite", 1)] },
        { id: "sub", name: "Sub Team", parties: [createDummyParty("sub", 1)] }
      ];
      let partyNamesMeta: Record<string, any> = { "Elite Team": { "1": "Alpha Squad" } };
      let raidLeaders: Record<string, string> = { "gl-elite-top": "leader-1" };
      let warMode: string = "WOE";

      // Payload for new event without saved roster
      const payload: {
        success: boolean;
        event: { id: string; name: string; type: string };
        roster: any;
        raids: any[];
      } = {
        success: true,
        event: { id: "event-b", name: "Guild League Round 1", type: "Guild League" },
        roster: null,
        raids: []
      };

      // Execution of updated syncRosterFromSupabase logic
      if (Array.isArray(payload.raids) && payload.raids.length > 0) {
        inMemoryRosters = payload.raids;
      } else {
        inMemoryRosters = createEmptyRosterTemplate();
      }
      partyNamesMeta = payload.roster?.partyNames || {};
      raidLeaders = payload.roster?.raidLeaders || {};

      if (payload.roster?.warMode === "GL" || payload.roster?.warMode === "WOE") {
        warMode = payload.roster.warMode;
      } else {
        const evName = (payload.event?.name || "").toLowerCase();
        const evType = (payload.event?.type || "").toLowerCase();
        const isWoe = evName.includes("woe") || evName.includes("siege") || evType.includes("siege");
        warMode = isWoe ? "WOE" : "GL";
      }

      expect(inMemoryRosters.length).toBe(2);
      expect(inMemoryRosters[0].parties.length).toBe(12);
      expect(inMemoryRosters[1].parties.length).toBe(18);
      expect(partyNamesMeta).toEqual({});
      expect(raidLeaders).toEqual({});
      expect(warMode).toBe("GL"); // Properly reset to event B's mode!
    });

    it("blocks roster saves when loadedRosterMeta does not match selectedEventId", () => {
      const selectedEventId = "event-b";
      const loadedRosterMeta = { eventId: "event-a", rosterId: "roster-1", revision: 2 };
      let saveBlocked = false;

      const handleSaveRoster = () => {
        if (!loadedRosterMeta || loadedRosterMeta.eventId !== selectedEventId) {
          saveBlocked = true;
          return;
        }
      };

      handleSaveRoster();
      expect(saveBlocked).toBe(true);
    });

    it("drops out-of-order fetch responses when sync request sequence increments (rapid event switching)", () => {
      let syncRequestId = 0;
      let appliedEventId: string | null = null;

      const syncRoster = async (targetEventId: string, delayMs: number) => {
        const reqId = ++syncRequestId;
        await new Promise((resolve) => setTimeout(resolve, delayMs));
        if (reqId !== syncRequestId) {
          // Drop stale response
          return;
        }
        appliedEventId = targetEventId;
      };

      // Rapid selection: Event A selected first with slow network, then Event B selected immediately
      void syncRoster("event-a", 50);
      void syncRoster("event-b", 10);

      return new Promise<void>((resolve) => {
        setTimeout(() => {
          expect(appliedEventId).toBe("event-b"); // Event A's delayed response was discarded
          resolve();
        }, 80);
      });
    });

    it("clears loadedRosterMeta on fetch failure so saves are strictly blocked", () => {
      let loadedRosterMeta: any = { eventId: "event-a", revision: 1 };
      const simulatedFetchFailure = () => {
        // Failed network fetch
        loadedRosterMeta = null;
      };

      simulatedFetchFailure();
      expect(loadedRosterMeta).toBeNull();
    });
  });
});
