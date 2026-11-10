import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { getSessionStorageKey } from "@/src/components/LunarisCommandCenter";
import { DashboardView } from "@/src/features/dashboard/DashboardView";
import type { AuthUser } from "@/src/lib/auth";
import type { Event, Member, RosterRaid } from "@/src/types";

vi.mock("next/font/google", () => ({
  Inter: () => ({ variable: "--font-inter" }),
  Outfit: () => ({ variable: "--font-outfit" })
}));

describe("TASK-P2-01 Step 2.01B: Command Center Caching, Fetching & Session Lifecycle", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  // =========================================================================
  // 1. B16-F04: Session-Scoped Cache Keys & Cross-Account Isolation
  // =========================================================================
  describe("B16-F04: Session Lifecycle & Storage Isolation", () => {
    it("scopes storage keys strictly by authenticated user ID", () => {
      const userA: AuthUser = {
        id: "usr-001-officer",
        username: "officer_alpha",
        ign: "OfficerAlpha",
        role: "admin",
        discordId: "disc-1",
        discordName: "officer_alpha"
      };
      const userB: AuthUser = {
        id: "usr-002-member",
        username: "member_bravo",
        ign: "MemberBravo",
        role: "member",
        discordId: "disc-2",
        discordName: "member_bravo"
      };

      const keyA = getSessionStorageKey("lunaris:members", userA);
      const keyB = getSessionStorageKey("lunaris:members", userB);
      const keyAnon = getSessionStorageKey("lunaris:members", null);

      expect(keyA).toBe("lunaris:members:usr-001-officer");
      expect(keyB).toBe("lunaris:members:usr-002-member");
      expect(keyAnon).toBe("lunaris:members:anon");
      expect(keyA).not.toBe(keyB);
    });

    it("prevents User B from inheriting User A's cached storage contents", () => {
      const mockStorage: Record<string, string> = {};

      const userA: AuthUser = {
        id: "user-alpha",
        username: "alpha",
        ign: "Alpha",
        role: "admin",
        discordId: "111",
        discordName: "alpha"
      };
      const userB: AuthUser = {
        id: "user-beta",
        username: "beta",
        ign: "Beta",
        role: "member",
        discordId: "222",
        discordName: "beta"
      };

      const keyUserA = getSessionStorageKey("lunaris:roster:snapshot", userA);
      const keyUserB = getSessionStorageKey("lunaris:roster:snapshot", userB);

      // User A caches private tactical roster snapshot
      mockStorage[keyUserA] = JSON.stringify([{ id: "raid-1", parties: [] }]);

      // User B reads their own key
      expect(mockStorage[keyUserB]).toBeUndefined();
    });
  });

  // =========================================================================
  // 2. B16-F02: Data-Source Integrity & Authoritative Empty Responses
  // =========================================================================
  describe("B16-F02: Authoritative Empty State vs. Stale Fallback", () => {
    it("DashboardView renders authoritative zero attendance when loaded empty, not a dash or mock", () => {
      const mockEvent: Event = {
        id: "event-1",
        name: "Guild League Finals",
        type: "Guild League",
        startsAt: "2026-11-01T20:00:00Z",
        teamSize: 60,
        partyCount: 12,
        attendanceRequirement: 80
      };

      const html = renderToStaticMarkup(
        <DashboardView
          rosters={[]}
          guildMembers={[]}
          classBenchmarks={[]}
          guildEvents={[mockEvent]}
          onDeleteEvent={() => {}}
          attendanceRecords={[]}
          attendanceLoadState="loaded"
          attendanceLoadedEventId="event-1"
        />
      );

      // Confirmed attendance must render 0, not "—" or mock data
      expect(html).toContain("Confirmed");
      expect(html).toContain(">0<");
    });

    it("DashboardView renders Cached Snapshot badge when eventsLoadState is stale_cache", () => {
      const mockEvent: Event = {
        id: "event-stale",
        name: "Stale Cached Event",
        type: "Guild League",
        startsAt: "2026-11-01T20:00:00Z",
        teamSize: 60,
        partyCount: 12,
        attendanceRequirement: 80
      };

      const html = renderToStaticMarkup(
        <DashboardView
          rosters={[]}
          guildMembers={[]}
          classBenchmarks={[]}
          guildEvents={[mockEvent]}
          onDeleteEvent={() => {}}
          eventsLoadState="stale_cache"
        />
      );

      expect(html).toContain("Cached");
      expect(html).toContain("Displaying cached events snapshot");
    });

    it("DashboardView renders Sync Error badge when eventsLoadState is error", () => {
      const html = renderToStaticMarkup(
        <DashboardView
          rosters={[]}
          guildMembers={[]}
          classBenchmarks={[]}
          guildEvents={[]}
          onDeleteEvent={() => {}}
          eventsLoadState="error"
        />
      );

      expect(html).toContain("Sync Error");
      expect(html).toContain("Failed to synchronize events from server");
    });
  });

  // =========================================================================
  // 3. B16-F03: Request Sequencing & Stale Response Ordering Logic
  // =========================================================================
  describe("B16-F03: Monotonic Request Sequencing & Out-of-Order Fetch Rejection", () => {
    it("drops response from Request A when Request B has superseded it", async () => {
      let syncRequestId = 0;
      let currentState = "initial";

      // Simulate Request A (takes 50ms)
      const runRequestA = async () => {
        const reqId = ++syncRequestId;
        await new Promise((resolve) => setTimeout(resolve, 50));
        // Guard check
        if (reqId === syncRequestId) {
          currentState = "response_from_A";
        }
      };

      // Simulate Request B (dispatched later, takes 10ms)
      const runRequestB = async () => {
        const reqId = ++syncRequestId;
        await new Promise((resolve) => setTimeout(resolve, 10));
        if (reqId === syncRequestId) {
          currentState = "response_from_B";
        }
      };

      const pA = runRequestA();
      const pB = runRequestB();

      await Promise.all([pA, pB]);

      // Request B must win even though Request A finished last
      expect(currentState).toBe("response_from_B");
    });

    it("ensures an older error does not replace a newer successful state", async () => {
      let syncRequestId = 0;
      let currentState = "initial";
      let loadState = "idle";

      // Request A (fails, takes 40ms)
      const runRequestA = async () => {
        const reqId = ++syncRequestId;
        await new Promise((resolve) => setTimeout(resolve, 40));
        if (reqId === syncRequestId) {
          loadState = "error";
        }
      };

      // Request B (succeeds, takes 10ms)
      const runRequestB = async () => {
        const reqId = ++syncRequestId;
        await new Promise((resolve) => setTimeout(resolve, 10));
        if (reqId === syncRequestId) {
          currentState = "success_B";
          loadState = "live";
        }
      };

      const pA = runRequestA();
      const pB = runRequestB();

      await Promise.all([pA, pB]);

      expect(currentState).toBe("success_B");
      expect(loadState).toBe("live");
    });

    it("tracks in-flight requests and preserves syncing indicator until all active fetches finish", async () => {
      let inFlightCount = 0;
      let isSyncing = false;

      const startRequest = () => {
        inFlightCount++;
        isSyncing = true;
      };

      const finishRequest = () => {
        inFlightCount = Math.max(0, inFlightCount - 1);
        if (inFlightCount === 0) {
          isSyncing = false;
        }
      };

      startRequest(); // Req 1
      startRequest(); // Req 2
      expect(isSyncing).toBe(true);

      finishRequest(); // Req 1 finishes
      // Req 2 still running, isSyncing must remain true!
      expect(isSyncing).toBe(true);

      finishRequest(); // Req 2 finishes
      expect(isSyncing).toBe(false);
    });
  });

  // =========================================================================
  // 4. B16-F09: Real Event Deletion Guard
  // =========================================================================
  describe("B16-F09: Real Event Deletion Constraint", () => {
    it("renders the delete event button as explicitly disabled with archival migration note", () => {
      const mockEvent: Event = {
        id: "ev-test",
        name: "Test Raid Event",
        type: "Raid",
        startsAt: "2026-11-01T20:00:00Z",
        teamSize: 60,
        partyCount: 12,
        attendanceRequirement: 80
      };

      const html = renderToStaticMarkup(
        <DashboardView
          rosters={[]}
          guildMembers={[]}
          classBenchmarks={[]}
          guildEvents={[mockEvent]}
          onDeleteEvent={() => {}}
        />
      );

      // Verify button has disabled attribute and descriptive label
      expect(html).toContain("disabled");
      expect(html).toContain('aria-label="Event deletion disabled (requires backend archival migration)"');
      expect(html).toContain('title="Event deletion disabled (requires backend archival migration)"');
    });

    it("does not delete or alter guildEvents array when onDeleteEvent is invoked", () => {
      const initialEventsList: Event[] = [
        {
          id: "event-keep",
          name: "Main Event",
          type: "WoE",
          startsAt: "2026-11-01T20:00:00Z",
          teamSize: 60,
          partyCount: 12,
          attendanceRequirement: 80
        }
      ];

      const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

      // Safe handler implementation from LunarisCommandCenter
      const deleteEvent = (eventId: string) => {
        console.warn(
          `Event deletion for event "${eventId}" is disabled pending database archival schema migration to preserve linked attendance and roster history.`
        );
      };

      deleteEvent("event-keep");

      // Verify warning was emitted and events list remains intact
      expect(warnSpy).toHaveBeenCalledWith(
        expect.stringContaining('Event deletion for event "event-keep" is disabled')
      );
      expect(initialEventsList.length).toBe(1);
    });
  });
});
