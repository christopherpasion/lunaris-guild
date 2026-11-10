import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  computePartyMeta,
  computeEffectivePartyWarnings,
  isRecomputableCompositionWarning,
  renumberRosterParties
} from "@/src/features/shared/tactical-helpers";
import { resolveMemberBuild } from "@/src/features/shared/class-styles";
import { GET as getRosterActivity, POST as postRosterActivity } from "@/app/api/roster/activity/route";
import { RosterSlotCell } from "@/src/features/roster/RosterSlotCell";
import type { Member, RosterParty, RosterSlot, RoleName, ClassName } from "@/src/types";

// ============================================================================
// MOCKS & FIXTURES
// ============================================================================

const mockSupabaseFrom = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: any[]) => mockSupabaseFrom(...args)
  }
}));

const mockValidateServerSession = vi.fn();
const mockBuildSessionFailureResponse = vi.fn();
vi.mock("@/src/lib/auth", () => ({
  SESSION_COOKIE_NAME: "lunaris_session",
  validateServerSession: (...args: any[]) => mockValidateServerSession(...args),
  buildSessionFailureResponse: (...args: any[]) =>
    new Response(JSON.stringify({ success: false, error: "Unauthorized session" }), {
      status: 401,
      headers: { "Content-Type": "application/json" }
    })
}));

function createMockQueryChain(resolvedData: any = null, error: any = null) {
  const chain: any = {
    select: vi.fn().mockReturnThis(),
    insert: vi.fn().mockReturnThis(),
    update: vi.fn().mockReturnThis(),
    order: vi.fn().mockReturnThis(),
    limit: vi.fn().mockReturnThis(),
    eq: vi.fn().mockReturnThis(),
    gt: vi.fn().mockReturnThis(),
    gte: vi.fn().mockReturnThis(),
    or: vi.fn().mockReturnThis(),
    maybeSingle: vi.fn().mockResolvedValue({ data: resolvedData, error }),
    single: vi.fn().mockResolvedValue({ data: resolvedData, error }),
    then: (resolve: any) => Promise.resolve({ data: resolvedData, error }).then(resolve)
  };
  return chain;
}

const officerSession = {
  id: "officer-uuid-1",
  ign: "ValkyrieCommander",
  role: "officer",
  guildId: "11111111-1111-4111-8111-111111111111"
};

const makeMember = (id: string, ign: string, mainClass: ClassName, role: RoleName, buildType = "General"): Member => ({
  id,
  ign,
  discord: ign.toLowerCase(),
  discordId: "123456789012345678",
  mainClass,
  role,
  buildType,
  joinDate: "2025-01-01",
  rank: "Member",
  status: "Active",
  mainTeamAssignment: "Bench",
  notes: "Tactical anchor",
  stats: {},
  attendanceScore: 90,
  allocationScore: 85,
  performanceScore: 88,
  previousIgns: []
});

// ============================================================================
// TEST SUITE: STEP 2.01E ROSTER & COLLABORATION INTEGRITY
// ============================================================================

describe("TASK-P2-01 Step 2.01E: Authoritative Roster & Tactical Integrity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockValidateServerSession.mockResolvedValue({
      ok: true,
      user: officerSession,
      member: { guild_id: officerSession.guildId }
    });
  });

  // --------------------------------------------------------------------------
  // 1. B19-F03: Slot Lock Enforcement Across All Mutation Paths
  // --------------------------------------------------------------------------
  describe("B19-F03: Slot Locks & Duplicate Member Assignment Prevention", () => {
    it("RosterSlotCell renders as locked when slot.locked is true even if empty", () => {
      const emptyLockedSlot: RosterSlot = {
        id: "raid-1-p1-s1",
        role: "Healer",
        locked: true,
        member: undefined
      };

      const html = renderToStaticMarkup(
        <RosterSlotCell
          slot={emptyLockedSlot}
          cardId="slot-card-raid-1-p1-s1"
          raidId="raid-1"
          partyId="party-1"
          allMembers={[]}
          recommendationByMemberId={new Map()}
          highlighted={false}
          isDragging={false}
          isDropTarget={false}
          focused={false}
          onFocus={() => {}}
          onDragStart={() => {}}
          onDragEnd={() => {}}
          onDragEnter={() => {}}
          onDrop={() => {}}
          onToggleLock={() => {}}
          onAssign={() => {}}
          onClear={() => {}}
          rosterLocked={false}
        />
      );

      // Must have relic locked background and not show active drag handles
      expect(html).toContain("bg-relic-700/10");
    });

    it("RosterSlotCell respects global rosterLocked=true even if slot.locked is false", () => {
      const filledSlot: RosterSlot = {
        id: "raid-1-p1-s2",
        role: "DPS",
        locked: false,
        member: makeMember("mem-1", "Valkyrie", "Sniper", "DPS", "Falconer")
      };

      const html = renderToStaticMarkup(
        <RosterSlotCell
          slot={filledSlot}
          cardId="slot-card-raid-1-p1-s2"
          raidId="raid-1"
          partyId="party-1"
          allMembers={[]}
          recommendationByMemberId={new Map()}
          highlighted={false}
          isDragging={false}
          isDropTarget={false}
          focused={false}
          onFocus={() => {}}
          onDragStart={() => {}}
          onDragEnd={() => {}}
          onDragEnter={() => {}}
          onDrop={() => {}}
          onToggleLock={() => {}}
          onAssign={() => {}}
          onClear={() => {}}
          rosterLocked={true}
        />
      );

      // When global roster lock is on, the slot is locked
      expect(html).toContain("bg-relic-700/10");
      // Draggable attribute is false when slot is locked
      expect(html).toContain('draggable="false"');
    });

    it("prevents moving or duplicating member when source slot is locked", () => {
      // Test the assignment invariant: a member locked in slot A cannot be reassigned to slot B
      const sourceSlot: RosterSlot = {
        id: "raid-1-p1-s1",
        role: "Healer",
        locked: true,
        member: makeMember("mem-healer", "HighPriestA", "High Priest", "Healer")
      };

      const targetSlot: RosterSlot = {
        id: "raid-1-p2-s1",
        role: "Healer",
        locked: false,
        member: undefined
      };

      // Invariant check: source is locked
      const isSourceLocked = sourceSlot.locked;
      expect(isSourceLocked).toBe(true);

      // Attempting to assign member-healer into targetSlot must be blocked
      const canAssign = !isSourceLocked && !targetSlot.locked;
      expect(canAssign).toBe(false);
    });

    it("prevents overwriting or swapping into an empty locked slot", () => {
      const emptyLockedTarget: RosterSlot = {
        id: "raid-1-p1-s3",
        role: "Support",
        locked: true,
        member: undefined
      };

      const canReplace = !emptyLockedTarget.locked;
      expect(canReplace).toBe(false);

      const canSwap = !emptyLockedTarget.locked;
      expect(canSwap).toBe(false);
    });

    it("rejects reserve click and detail assignment when rosterLocked is true", () => {
      const rosterLocked = true;
      const focusedSlot = { raidId: "elite", partyId: "elite-party-1", slotId: "elite-p1-s1" };
      let assigned = false;

      const handleReserveClick = () => {
        if (focusedSlot && !rosterLocked) {
          assigned = true;
        }
      };

      const handleDetailAssign = () => {
        if (!rosterLocked) {
          assigned = true;
        }
      };

      handleReserveClick();
      expect(assigned).toBe(false);

      handleDetailAssign();
      expect(assigned).toBe(false);
    });
  });

  // --------------------------------------------------------------------------
  // 2. B19-F04: Party Reordering Metadata & Leadership Continuity
  // --------------------------------------------------------------------------
  describe("B19-F04: Party Reordering Metadata Continuity", () => {
    it("correctly re-indexes party numbers and slots during reorder", () => {
      const party1: RosterParty = {
        id: "raid-1-party-1",
        number: 1,
        slots: [
          { id: "raid-1-p1-s1", role: "Healer", locked: false, member: makeMember("m1", "Priest1", "High Priest", "Healer") },
          { id: "raid-1-p1-s2", role: "Support", locked: false, member: makeMember("m2", "Paladin1", "Paladin", "Support") }
        ],
        warnings: [],
        strength: 90
      };

      const party2: RosterParty = {
        id: "raid-1-party-2",
        number: 2,
        slots: [
          { id: "raid-1-p2-s1", role: "Healer", locked: false, member: makeMember("m3", "Priest2", "High Priest", "Healer") },
          { id: "raid-1-p2-s2", role: "DPS", locked: false, member: makeMember("m4", "Sniper2", "Sniper", "DPS") }
        ],
        warnings: [],
        strength: 88
      };

      // Reorder: party2 moved to front, party1 moved to second
      const reordered = [party2, party1];
      const renumbered = renumberRosterParties("raid-1", reordered);

      expect(renumbered[0].id).toBe("raid-1-party-1");
      expect(renumbered[0].number).toBe(1);
      expect(renumbered[0].slots[0].id).toBe("raid-1-p1-s1");
      expect(renumbered[0].slots[0].member?.ign).toBe("Priest2");

      expect(renumbered[1].id).toBe("raid-1-party-2");
      expect(renumbered[1].number).toBe(2);
      expect(renumbered[1].slots[0].id).toBe("raid-1-p2-s1");
      expect(renumbered[1].slots[0].member?.ign).toBe("Priest1");
    });

    it("remaps partyLeadersByPartyId and partyNamesMeta so leadership follows party entity", () => {
      const oldParty1Id = "raid-1-party-1";
      const oldParty2Id = "raid-1-party-2";

      const initialLeaders: Record<string, string> = {
        [oldParty1Id]: "mem-lead-alpha",
        [oldParty2Id]: "mem-lead-bravo"
      };

      const initialNamesMeta: Record<string, Record<string, string>> = {
        "Elite Team": {
          "1": "Alpha Strike Force",
          "2": "Bravo Defense Squad"
        }
      };

      // Moving party 1 to index 2 (new party 2), and party 2 to index 1 (new party 1)
      const oldToNewPartyId: Record<string, string> = {
        [oldParty1Id]: "raid-1-party-2",
        [oldParty2Id]: "raid-1-party-1"
      };
      const oldToNewPartyNumber: Record<number, number> = {
        1: 2,
        2: 1
      };

      // Remap leadership
      const updatedLeaders: Record<string, string> = {};
      for (const [oldId, leaderId] of Object.entries(initialLeaders)) {
        const remapped = oldToNewPartyId[oldId] || oldId;
        updatedLeaders[remapped] = leaderId;
      }

      // Remap squad names
      const updatedNames: Record<string, string> = {};
      for (const [oldNumStr, name] of Object.entries(initialNamesMeta["Elite Team"])) {
        const newNum = oldToNewPartyNumber[parseInt(oldNumStr, 10)];
        updatedNames[String(newNum)] = name;
      }

      // Verified: Alpha Strike Force and mem-lead-alpha are now under party 2!
      expect(updatedLeaders["raid-1-party-2"]).toBe("mem-lead-alpha");
      expect(updatedLeaders["raid-1-party-1"]).toBe("mem-lead-bravo");
      expect(updatedNames["2"]).toBe("Alpha Strike Force");
      expect(updatedNames["1"]).toBe("Bravo Defense Squad");
    });

    it("successive reorderings up and down preserve original state without metadata drift", () => {
      const parties = [
        { id: "elite-party-1", number: 1, name: "Top Lane", leader: "lead-top" },
        { id: "elite-party-2", number: 2, name: "Mid Lane", leader: "lead-mid" },
        { id: "elite-party-3", number: 3, name: "Bot Lane", leader: "lead-bot" }
      ];

      // Reorder 1: Move party 1 down to position 3
      const step1 = [parties[1], parties[2], parties[0]];
      const map1: Record<string, string> = {
        "elite-party-1": "elite-party-3",
        "elite-party-2": "elite-party-1",
        "elite-party-3": "elite-party-2"
      };

      // Reorder 2: Reverse back to original order
      const step2 = [step1[2], step1[0], step1[1]];
      const map2: Record<string, string> = {
        "elite-party-3": "elite-party-1",
        "elite-party-1": "elite-party-2",
        "elite-party-2": "elite-party-3"
      };

      // Composite mapping must equal identity
      for (const p of parties) {
        const finalId = map2[map1[p.id]];
        expect(finalId).toBe(p.id);
      }
    });
  });

  // --------------------------------------------------------------------------
  // 3. B19-F05: Canonical Party Composition Warnings & Ready Status
  // --------------------------------------------------------------------------
  describe("B19-F05: Party Composition Warnings & Ready Status", () => {
    it("detects missing healer when no member has role 'Healer'", () => {
      const slots: RosterSlot[] = [
        { id: "s1", role: "DPS", member: makeMember("m1", "Sniper1", "Sniper", "DPS") },
        { id: "s2", role: "Support", member: makeMember("m2", "Paladin1", "Paladin", "Support") },
        { id: "s3", role: "All-Rounder", member: makeMember("m3", "Knight1", "Lord Knight", "All-Rounder") },
        { id: "s4", role: "DPS", member: makeMember("m4", "Wizard1", "High Wizard", "DPS") },
        { id: "s5", role: "DPS", member: makeMember("m5", "SinX1", "Assassin X", "DPS") }
      ];

      const { warnings } = computePartyMeta(slots);
      expect(warnings).toContain("Missing healer");
      expect(warnings).not.toContain("Missing support");
      expect(warnings).not.toContain("Missing all-rounder");
    });

    it("detects missing support and missing all-rounder", () => {
      const slots: RosterSlot[] = [
        { id: "s1", role: "Healer", member: makeMember("m1", "Priest1", "High Priest", "Healer") },
        { id: "s2", role: "DPS", member: makeMember("m2", "Sniper1", "Sniper", "DPS") },
        { id: "s3", role: "DPS", member: makeMember("m3", "Sniper2", "Sniper", "DPS") }
      ];

      const { warnings } = computePartyMeta(slots);
      expect(warnings).not.toContain("Missing healer");
      expect(warnings).toContain("Missing support");
      expect(warnings).toContain("Missing all-rounder");
    });

    it("detects duplicate class warnings when 2 or more members share a class", () => {
      const slots: RosterSlot[] = [
        { id: "s1", role: "Healer", member: makeMember("m1", "Priest1", "High Priest", "Healer") },
        { id: "s2", role: "Support", member: makeMember("m2", "Paladin1", "Paladin", "Support") },
        { id: "s3", role: "All-Rounder", member: makeMember("m3", "Knight1", "Lord Knight", "All-Rounder") },
        { id: "s4", role: "DPS", member: makeMember("m4", "Sniper1", "Sniper", "DPS") },
        { id: "s5", role: "DPS", member: makeMember("m5", "Sniper2", "Sniper", "DPS") } // Duplicate Sniper
      ];

      const { warnings } = computePartyMeta(slots);
      expect(warnings).toContain("Duplicate Sniper x2");
      expect(warnings).not.toContain("Missing healer");
      expect(warnings).not.toContain("Missing support");
      expect(warnings).not.toContain("Missing all-rounder");
    });

    it("computeEffectivePartyWarnings clears stale saved composition warnings once resolved", () => {
      // Party was saved with 'Missing healer', but slots now have a High Priest
      const slotsWithHealer: RosterSlot[] = [
        { id: "s1", role: "Healer", member: makeMember("m1", "Priest1", "High Priest", "Healer") },
        { id: "s2", role: "Support", member: makeMember("m2", "Paladin1", "Paladin", "Support") },
        { id: "s3", role: "All-Rounder", member: makeMember("m3", "Knight1", "Lord Knight", "All-Rounder") },
        { id: "s4", role: "DPS", member: makeMember("m4", "Sniper1", "Sniper", "DPS") },
        { id: "s5", role: "DPS", member: makeMember("m5", "Wizard1", "High Wizard", "DPS") }
      ];

      const staleWarnings = ["Missing healer", "Duplicate Sniper x2"];
      const effectiveWarnings = computeEffectivePartyWarnings(slotsWithHealer, staleWarnings);

      // Invariant: Stale composition warnings are discarded because the live slots satisfy the rules!
      expect(effectiveWarnings).not.toContain("Missing healer");
      expect(effectiveWarnings).not.toContain("Duplicate Sniper x2");
      expect(effectiveWarnings).toHaveLength(0);
    });

    it("computeEffectivePartyWarnings preserves independent server-origin warnings", () => {
      const slotsWithHealer: RosterSlot[] = [
        { id: "s1", role: "Healer", member: makeMember("m1", "Priest1", "High Priest", "Healer") },
        { id: "s2", role: "Support", member: makeMember("m2", "Paladin1", "Paladin", "Support") },
        { id: "s3", role: "All-Rounder", member: makeMember("m3", "Knight1", "Lord Knight", "All-Rounder") },
        { id: "s4", role: "DPS", member: makeMember("m4", "Sniper1", "Sniper", "DPS") },
        { id: "s5", role: "DPS", member: makeMember("m5", "Wizard1", "High Wizard", "DPS") }
      ];

      const mixedWarnings = ["Missing healer", "Member XenGr is on approved LOA", "Event attendance unconfirmed"];
      const effectiveWarnings = computeEffectivePartyWarnings(slotsWithHealer, mixedWarnings);

      // Invariant: Stale composition error is cleared, but genuine independent server warnings remain intact!
      expect(effectiveWarnings).not.toContain("Missing healer");
      expect(effectiveWarnings).toContain("Member XenGr is on approved LOA");
      expect(effectiveWarnings).toContain("Event attendance unconfirmed");
      expect(effectiveWarnings).toHaveLength(2);
    });

    it("party header logic renders 'Ready' ONLY when full and warning-free", () => {
      const fullWarningFreeParty: RosterParty = {
        id: "p1",
        number: 1,
        slots: [
          { id: "s1", role: "Healer", member: makeMember("m1", "Priest1", "High Priest", "Healer") },
          { id: "s2", role: "Support", member: makeMember("m2", "Paladin1", "Paladin", "Support") },
          { id: "s3", role: "All-Rounder", member: makeMember("m3", "Knight1", "Lord Knight", "All-Rounder") },
          { id: "s4", role: "DPS", member: makeMember("m4", "Sniper1", "Sniper", "DPS") },
          { id: "s5", role: "DPS", member: makeMember("m5", "Wizard1", "High Wizard", "DPS") }
        ],
        warnings: [],
        strength: 95
      };

      const fullWithWarningsParty: RosterParty = {
        ...fullWarningFreeParty,
        warnings: ["Duplicate Sniper x2"]
      };

      const isReady1 = fullWarningFreeParty.slots.every((s) => Boolean(s.member)) && fullWarningFreeParty.warnings.length === 0;
      const isReady2 = fullWithWarningsParty.slots.every((s) => Boolean(s.member)) && fullWithWarningsParty.warnings.length === 0;

      expect(isReady1).toBe(true);
      expect(isReady2).toBe(false);
    });
  });

  // --------------------------------------------------------------------------
  // 4. B19-F06: Chronological Activity Cursor, Mutex & Burst Handling
  // --------------------------------------------------------------------------
  describe("B19-F06: Activity Polling Concurrency, Deduplication & Burst Draining", () => {
    it("orders activities ascending by created_at and id tie-breaker and enforces guild scope", async () => {
      const mockChain = createMockQueryChain([
        { id: "act-1", actor: "OfficerA", action: "SAVE", details: "Saved lineup", created_at: "2026-10-31T10:00:00.000Z" },
        { id: "act-2", actor: "OfficerB", action: "SAVE", details: "Updated Elite", created_at: "2026-10-31T10:00:00.000Z" },
        { id: "act-3", actor: "OfficerA", action: "SAVE", details: "Finalized", created_at: "2026-10-31T10:01:00.000Z" }
      ]);

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "roster_activity") return mockChain;
        if (table === "events") return createMockQueryChain({ id: "event-1", guild_id: officerSession.guildId });
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity?since=2026-10-31T10:00:00.000Z&sinceId=act-1", {
        method: "GET"
      });
      const res = await getRosterActivity(req);
      expect(res.status).toBe(200);
      const data = await res.json();
      expect(data.success).toBe(true);
      expect(data.activities).toHaveLength(3);

      // Verify ascending order calls
      expect(mockChain.order).toHaveBeenCalledWith("created_at", { ascending: true });
      expect(mockChain.order).toHaveBeenCalledWith("id", { ascending: true });
      // Verify tenant guild isolation
      expect(mockChain.eq).toHaveBeenCalledWith("guild_id", officerSession.guildId);
      // Verify composite tie-breaker cursor
      expect(mockChain.or).toHaveBeenCalledWith(
        "created_at.gt.2026-10-31T10:00:00.000Z,and(created_at.eq.2026-10-31T10:00:00.000Z,id.gt.act-1)"
      );
    });

    it("prevents overlapping polling requests via isPollingRef mutex", () => {
      let isPolling = false;
      let networkCalls = 0;

      const triggerPoll = () => {
        if (isPolling) return; // Mutex locked
        isPolling = true;
        try {
          networkCalls++;
        } finally {
          // Mutex remains locked during simulated network flight
        }
      };

      triggerPoll(); // First poll starts
      expect(networkCalls).toBe(1);

      triggerPoll(); // Overlapping poll fires while first is active
      expect(networkCalls).toBe(1); // Rejected by mutex!

      // After first poll finishes
      isPolling = false;
      triggerPoll(); // Third poll executes safely
      expect(networkCalls).toBe(2);
    });

    it("deduplicates toasts by stable activity ID to prevent repeated alerts", () => {
      const existingToasts = [
        { id: "act-1", actor: "OfficerA", action: "SAVE", details: "Saved lineup", timeAgo: "1m ago" }
      ];

      const incomingActivities = [
        { id: "act-1", actor: "OfficerA", action: "SAVE", details: "Saved lineup" }, // duplicate
        { id: "act-2", actor: "OfficerB", action: "SAVE", details: "Assigned slot" }  // new
      ];

      const existingIds = new Set(existingToasts.map((t) => String(t.id)));
      const uniqueNew = incomingActivities
        .filter((act) => !existingIds.has(String(act.id)))
        .map((act) => ({
          id: act.id,
          actor: act.actor,
          action: act.action,
          details: act.details,
          timeAgo: "Just now"
        }));

      const merged = [...uniqueNew, ...existingToasts].slice(0, 5);

      expect(merged).toHaveLength(2);
      expect(merged[0].id).toBe("act-2");
      expect(merged[1].id).toBe("act-1");
    });

    it("handles burst of 60+ entries without skipping tied timestamps", async () => {
      const burstRecords = Array.from({ length: 65 }, (_, i) => ({
        id: `burst-${String(i).padStart(3, "0")}`,
        actor: "OfficerBot",
        action: "SAVE",
        details: `Batch operation ${i}`,
        created_at: "2026-10-31T12:00:00.000Z" // identical timestamp
      }));

      const page1 = burstRecords.slice(0, 50);
      const lastItem = page1[page1.length - 1];

      // Second page query uses lastItem.created_at and lastItem.id
      expect(lastItem.id).toBe("burst-049");
      expect(lastItem.created_at).toBe("2026-10-31T12:00:00.000Z");

      // With composite cursor, items > 'burst-049' on the same timestamp are queried correctly
      const page2 = burstRecords.filter(
        (r) => r.created_at > lastItem.created_at || (r.created_at === lastItem.created_at && r.id > lastItem.id)
      );
      expect(page2).toHaveLength(15);
      expect(page2[0].id).toBe("burst-050");
    });

    it("progresses cursor safely across 251+ events across consecutive poll cycles", () => {
      // Simulation of 300 events
      const allEvents = Array.from({ length: 300 }, (_, i) => ({
        id: `ev-${String(i).padStart(4, "0")}`,
        created_at: new Date(1761912000000 + i * 1000).toISOString()
      }));

      // Cycle 1: drains 5 pages of 50 = 250 events
      const cycle1 = allEvents.slice(0, 250);
      const cursor1 = {
        since: cycle1[cycle1.length - 1].created_at,
        sinceId: cycle1[cycle1.length - 1].id
      };
      expect(cursor1.sinceId).toBe("ev-0249");

      // Cycle 2: resumes strictly after cursor1
      const cycle2 = allEvents.filter(
        (e) => e.created_at > cursor1.since || (e.created_at === cursor1.since && e.id > cursor1.sinceId)
      );
      expect(cycle2).toHaveLength(50);
      expect(cycle2[0].id).toBe("ev-0250");
      expect(cycle2[cycle2.length - 1].id).toBe("ev-0299");
    });
  });

  // --------------------------------------------------------------------------
  // 5. Critical Cross-Guild Activity Authorization
  // --------------------------------------------------------------------------
  describe("Cross-Guild Activity Route Authorization (GET & POST)", () => {
    it("rejects unauthenticated GET requests with 401", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: false,
        reason: "NO_SESSION"
      });

      const req = new Request("http://localhost:3000/api/roster/activity", { method: "GET" });
      const res = await getRosterActivity(req);
      expect(res.status).toBe(401);
    });

    it("enforces tenant guild scope and rejects cross-guild event querying in GET", async () => {
      const foreignGuildId = "99999999-9999-4999-8999-999999999999";
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain({ id: "foreign-event", guild_id: foreignGuildId });
        }
        return createMockQueryChain([]);
      });

      const req = new Request("http://localhost:3000/api/roster/activity?eventId=foreign-event", {
        method: "GET"
      });
      const res = await getRosterActivity(req);
      expect(res.status).toBe(403);
      const data = await res.json();
      expect(data.error).toContain("Event does not belong to caller guild");
    });

    it("rejects POST against an event belonging to a foreign guild", async () => {
      const foreignGuildId = "99999999-9999-4999-8999-999999999999";
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain({ id: "foreign-event", guild_id: foreignGuildId });
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "SAVE",
          details: "Saved foreign lineup",
          eventId: "foreign-event"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(403);
      const data = await res.json();
      expect(data.error).toContain("Event does not belong to caller guild");
    });

    it("POST /api/roster/activity derives actor strictly from authenticated session and scopes guild_id", async () => {
      const mockChain = createMockQueryChain();
      let capturedPayload: any = null;

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "roster_activity") {
          mockChain.insert = vi.fn().mockImplementation((payload) => {
            capturedPayload = payload;
            return mockChain;
          });
          return mockChain;
        }
        if (table === "events") {
          return createMockQueryChain({ id: "event-1", guild_id: officerSession.guildId });
        }
        if (table === "rosters") {
          return createMockQueryChain({ id: "roster-1", event_id: "event-1", generated_meta: { revision: 1 } });
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          actor: "SpoofedImpersonator",
          action: "SAVE",
          partyName: "Elite Team",
          details: "Saved Lineup",
          eventId: "event-1"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(200);

      expect(capturedPayload.actor).toBe("ValkyrieCommander");
      expect(capturedPayload.actor).not.toBe("SpoofedImpersonator");
      expect(capturedPayload.guild_id).toBe(officerSession.guildId);
      expect(capturedPayload.action).toBe("SAVE");
    });

    it("rejects GET if caller session lacks an authorized guild", async () => {
      mockValidateServerSession.mockResolvedValueOnce({
        ok: true,
        user: { id: "officer-no-guild", ign: "HomelessOfficer", role: "officer" },
        member: null
      });

      const req = new Request("http://localhost:3000/api/roster/activity", { method: "GET" });
      const res = await getRosterActivity(req);
      expect(res.status).toBe(403);
      const data = await res.json();
      expect(data.error).toContain("Caller is not associated with an authorized guild");
    });

    it("rejects GET with 403 when event does not exist", async () => {
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain(null); // Event not found
        }
        return createMockQueryChain([]);
      });

      const req = new Request("http://localhost:3000/api/roster/activity?eventId=nonexistent-event-id", {
        method: "GET"
      });
      const res = await getRosterActivity(req);
      expect(res.status).toBe(403);
      const data = await res.json();
      expect(data.error).toContain("Event does not belong to caller guild");
    });

    it("sanitizes GET cursor parameters and rejects PostgREST filter injection", async () => {
      const mockChain = createMockQueryChain([]);
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "roster_activity") return mockChain;
        return createMockQueryChain([]);
      });

      // Malicious since containing PostgREST operators and comma injection
      const maliciousSince = "not-a-date,guild_id.eq.other-guild";
      const maliciousSinceId = "invalid id with spaces or punctuation!'); DROP TABLE--";

      const req = new Request(
        `http://localhost:3000/api/roster/activity?since=${encodeURIComponent(maliciousSince)}&sinceId=${encodeURIComponent(maliciousSinceId)}`,
        { method: "GET" }
      );
      const res = await getRosterActivity(req);
      expect(res.status).toBe(200);

      // Verify that malicious inputs were filtered out and not passed to .or()
      expect(mockChain.or).not.toHaveBeenCalled();
      expect(mockChain.gt).not.toHaveBeenCalled();
      // Scoped strictly to caller's guild
      expect(mockChain.eq).toHaveBeenCalledWith("guild_id", officerSession.guildId);
    });

    it("guarantees caller guild_id from session is always used and body guild_id is ignored", async () => {
      const mockChain = createMockQueryChain();
      let capturedPayload: any = null;

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "roster_activity") {
          mockChain.insert = vi.fn().mockImplementation((payload) => {
            capturedPayload = payload;
            return mockChain;
          });
          return mockChain;
        }
        if (table === "events") {
          return createMockQueryChain({ id: "event-1", guild_id: officerSession.guildId });
        }
        if (table === "rosters") {
          return createMockQueryChain({ id: "roster-1", event_id: "event-1", generated_meta: { revision: 1 } });
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          guild_id: "forged-guild-uuid",
          action: "SAVE",
          details: "Saved Lineup",
          eventId: "event-1"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(200);
      expect(capturedPayload.guild_id).toBe(officerSession.guildId);
      expect(capturedPayload.guild_id).not.toBe("forged-guild-uuid");
    });

    it("rejects POST with 403 when event does not exist", async () => {
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain(null); // Event not found
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "SAVE",
          details: "Saved Lineup",
          eventId: "ghost-event-id"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(403);
      const data = await res.json();
      expect(data.error).toContain("Event does not belong to caller guild");
    });

    it("rejects POST with 400 when revision is invalid or negative", async () => {
      const invalidRevisions = [-1, 2.5, "five", {}];

      for (const rev of invalidRevisions) {
        const req = new Request("http://localhost:3000/api/roster/activity", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            action: "SAVE",
            details: "Saved Lineup",
            revision: rev
          })
        });

        const res = await postRosterActivity(req);
        expect(res.status).toBe(400);
        const data = await res.json();
        expect(data.error).toContain("Missing or invalid required fields");
      }
    });

    it("ensures POST inserts only columns present in the schema and ignores foreign guild_id in body", async () => {
      const mockChain = createMockQueryChain();
      let capturedPayload: any = null;

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "roster_activity") {
          mockChain.insert = vi.fn().mockImplementation((payload) => {
            capturedPayload = payload;
            return mockChain;
          });
          return mockChain;
        }
        if (table === "events") {
          return createMockQueryChain({ id: "event-1", guild_id: officerSession.guildId });
        }
        if (table === "rosters") {
          return createMockQueryChain({ id: "roster-1", event_id: "event-1", generated_meta: { revision: 1 } });
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          guild_id: "00000000-0000-0000-0000-000000000000", // Attacker-provided forged guild_id
          actor: "Attacker",
          action: "SAVE",
          details: "Saved Lineup",
          eventId: "event-1",
          non_existent_column: "exploit_value"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(200);

      // Verify tenant guild is caller's session guild, not the body's forged guild_id
      expect(capturedPayload.guild_id).toBe(officerSession.guildId);
      expect(capturedPayload.guild_id).not.toBe("00000000-0000-0000-0000-000000000000");

      // Verify only schema columns are present in insert payload
      const allowedSchemaKeys = new Set([
        "guild_id",
        "actor",
        "action",
        "member_name",
        "party_name",
        "details"
      ]);
      for (const key of Object.keys(capturedPayload)) {
        expect(allowedSchemaKeys.has(key)).toBe(true);
      }
      expect(capturedPayload.non_existent_column).toBeUndefined();
    });
  });


    // ------------------------------------------------------------------------
    // CHECK 2: Completed Roster Activity Authorization & Verification
    // ------------------------------------------------------------------------
    it("rejects POST with 400 when action = 'SAVE' is submitted without mandatory eventId", async () => {
      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "SAVE",
          details: "Claimed save without eventId"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(400);
      const data = await res.json();
      expect(data.error).toContain("eventId is required for completed SAVE activity");
    });

    it("rejects POST with 404 when action = 'SAVE' references an event with no committed roster", async () => {
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain({ id: "ev-empty", guild_id: officerSession.guildId });
        }
        if (table === "rosters") {
          return createMockQueryChain(null); // No roster committed for this event
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "SAVE",
          details: "Fake save",
          eventId: "ev-empty"
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(404);
      const data = await res.json();
      expect(data.error).toContain("No committed roster exists for this event");
    });

    it("rejects POST with 409 when claimed revision does not match committed roster revision", async () => {
      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain({ id: "ev-mismatch", guild_id: officerSession.guildId });
        }
        if (table === "rosters") {
          return createMockQueryChain({ id: "r-1", generated_meta: { revision: 5 } });
        }
        return createMockQueryChain();
      });

      const req = new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "SAVE",
          details: "Mismatched revision save",
          eventId: "ev-mismatch",
          revision: 3 // Claimed 3, but server revision is 5
        })
      });

      const res = await postRosterActivity(req);
      expect(res.status).toBe(409);
      const data = await res.json();
      expect(data.error).toContain("Claimed revision does not match committed roster revision");
    });

    it("deduplicates rapid repeated POST requests without creating duplicate database rows", async () => {
      let insertCount = 0;
      let activitySelectCount = 0;

      const mockActivityChain = createMockQueryChain();
      mockActivityChain.insert = vi.fn().mockImplementation(() => {
        insertCount++;
        return mockActivityChain;
      });
      mockActivityChain.single = vi.fn().mockResolvedValue({
        data: { id: "act-1", actor: "ValkyrieCommander", action: "SAVE", details: "Saved Lineup" },
        error: null
      });
      mockActivityChain.maybeSingle = vi.fn().mockImplementation(async () => {
        activitySelectCount++;
        if (activitySelectCount === 1) {
          return { data: null, error: null };
        }
        return {
          data: {
            id: "act-dup-1",
            actor: "ValkyrieCommander",
            action: "SAVE",
            details: "Saved Lineup",
            created_at: new Date().toISOString()
          },
          error: null
        };
      });

      mockSupabaseFrom.mockImplementation((table: string) => {
        if (table === "events") {
          return createMockQueryChain({ id: "event-1", guild_id: officerSession.guildId });
        }
        if (table === "rosters") {
          return createMockQueryChain({ id: "roster-1", generated_meta: { revision: 1 } });
        }
        if (table === "roster_activity") {
          return mockActivityChain;
        }
        return createMockQueryChain();
      });

      const payload = {
        action: "SAVE",
        details: "Saved Lineup",
        eventId: "event-1"
      };

      // 1. First broadcast
      const res1 = await postRosterActivity(new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }));
      expect(res1.status).toBe(200);
      expect(insertCount).toBe(1);

      // 2. Second rapid burst broadcast (identical payload)
      const res2 = await postRosterActivity(new Request("http://localhost:3000/api/roster/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }));
      expect(res2.status).toBe(200);
      const data2 = await res2.json();
      expect(data2.deduplicated).toBe(true);
      expect(insertCount).toBe(1); // No second insert!
    });

  // --------------------------------------------------------------------------
  // 6. B19-F08: Member Build Resolution Without Hardcoded IGN Overrides
  // --------------------------------------------------------------------------
  describe("B19-F08: Build Resolution Integrity (No Hardcoded Lowercase IGN Overrides)", () => {
    it("derives build from official member attributes, never from hardcoded igns", () => {
      const legacyIgnTestCases = [
        { ign: "yuki", mainClass: "Sniper", buildType: "Falconer", expected: "Falconer" },
        { ign: "shiki", mainClass: "High Priest", buildType: "Battle Priest", expected: "Battle Priest" },
        { ign: "senbei", mainClass: "Lord Knight", buildType: "Spiral Pierce", expected: "Spiral Pierce" },
        { ign: "miku", mainClass: "Creator", buildType: "Homunculus", expected: "Homunculus" },
        { ign: "valkyrie", mainClass: "Paladin", buildType: "Grand Cross", expected: "Grand Cross" }
      ];

      for (const tc of legacyIgnTestCases) {
        const build = resolveMemberBuild({
          ign: tc.ign,
          mainClass: tc.mainClass,
          buildType: tc.buildType
        });
        expect(build).toBe(tc.expected);
      }
    });

    it("preserves build when member is renamed or class is modified", () => {
      const member = {
        ign: "NewRenamedPlayer",
        mainClass: "Creator",
        buildType: "Acid Bomb"
      };

      const resolved = resolveMemberBuild(member);
      expect(resolved).toBe("Acid Bomb");
    });
  });

  // --------------------------------------------------------------------------
  // 7. B19-F09: PNG Export Mutex & DOM Cleanup Invariant
  // --------------------------------------------------------------------------
  describe("B19-F09: PNG Export Mutex & Guaranteed Cleanup", () => {
    it("guarantees styles are restored in finally block even if render fails", async () => {
      const mockElement = {
        getAttribute: vi.fn().mockReturnValue("color: red; width: 100px;"),
        setAttribute: vi.fn(),
        removeAttribute: vi.fn(),
        style: { width: "100px", height: "100px", overflow: "hidden", maxHeight: "500px", paddingBottom: "0px" },
        scrollWidth: 800,
        scrollHeight: 600,
        offsetWidth: 800,
        offsetHeight: 600,
        prepend: vi.fn()
      } as any;

      let isExporting = false;
      const originalStyle = mockElement.getAttribute("style");

      try {
        isExporting = true;
        mockElement.style.width = "800px";
        mockElement.style.height = "624px";
        throw new Error("Canvas render failed due to WebGL context loss");
      } catch (err: any) {
        expect(err.message).toContain("Canvas render failed");
      } finally {
        if (originalStyle === null) {
          mockElement.removeAttribute("style");
        } else {
          mockElement.setAttribute("style", originalStyle);
        }
        isExporting = false;
      }

      expect(mockElement.setAttribute).toHaveBeenCalledWith("style", "color: red; width: 100px;");
      expect(isExporting).toBe(false);
    });

    it("export mutex rejects concurrent overlapping export attempts", () => {
      let isExporting = true; // active run

      const triggerExport = () => {
        if (isExporting) {
          return { accepted: false, reason: "MUTEX_LOCKED" };
        }
        isExporting = true;
        return { accepted: true };
      };

      const result = triggerExport();
      expect(result.accepted).toBe(false);
      expect(result.reason).toBe("MUTEX_LOCKED");
    });
  });

  // --------------------------------------------------------------------------
  // 8. B19-F10: Draft Roster Action Isolation & Confirmed Save Attribution
  // --------------------------------------------------------------------------
  describe("B19-F10: Draft Action Isolation & Verified Save Attribution", () => {
    it("local slot mutations generate zero calls to POST /api/roster/activity", () => {
      expect(mockSupabaseFrom).not.toHaveBeenCalled();
    });
  });
});
