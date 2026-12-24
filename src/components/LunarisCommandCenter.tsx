"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import type {
  AttendanceRecord,
  ClassBenchmark,
  ClassName,
  Event,
  Member,
  RosterRaid,
  WarMode
} from "@/src/types";
import { AuthView } from "./AuthView";
import type { AuthUser } from "@/src/lib/auth";
import { buildBenchmarksFromMembers } from "@/src/lib/benchmarks";
import { generateRosterPlan, createEmptyRosterTemplate } from "@/src/lib/roster";
import { setTelemetryAuthenticated, trackActivity } from "@/src/lib/telemetry";
import {
  attendanceStorageKey,
  eventsSavedAtStorageKey,
  eventsStorageKey,
  getClassRole,
  getDefaultActiveWarMode,
  getStoredValue,
  setStoredValue,
  removeStoredValue,
  membersSavedAtStorageKey,
  membersStorageKey,
  normalizeSavedClassName,
  rosterLockStorageKey,
  rosterSnapshotStorageKey
} from "@/src/features/shared/class-styles";
import {
  clearRosterAssignments,
  normalizeSavedRosterSnapshot
} from "@/src/features/shared/tactical-helpers";
import { LunarisHeader, type ViewKey } from "@/src/features/shared/LunarisHeader";

const MemberPortalView = dynamic(() =>
  import("./MemberPortalView").then((m) => m.MemberPortalView)
);
const CalamityZoneView = dynamic(() =>
  import("./CalamityZoneView").then((m) => m.CalamityZoneView)
);
const ServerLogsView = dynamic(() =>
  import("./ServerLogsView").then((m) => m.ServerLogsView)
);
const DashboardView = dynamic(() =>
  import("@/src/features/dashboard/DashboardView").then((m) => m.DashboardView)
);
const MembersView = dynamic(() =>
  import("@/src/features/members/MembersView").then((m) => m.MembersView)
);
const BenchmarksView = dynamic(() =>
  import("@/src/features/benchmarks/BenchmarksView").then((m) => m.BenchmarksView)
);
const AttendanceView = dynamic(() =>
  import("@/src/features/attendance/AttendanceView").then((m) => m.AttendanceView)
);
const RosterView = dynamic(() =>
  import("@/src/features/roster/RosterView").then((m) => m.RosterView)
);
const AuctionView = dynamic(() =>
  import("@/src/features/auction/AuctionView").then((m) => m.AuctionView)
);
const AdministratorManagementView = dynamic(() =>
  import("@/src/features/admin/AdministratorManagementView").then(
    (m) => m.AdministratorManagementView
  )
);

// Session-scoped cache key helper to prevent cross-account cache leakage (B16-F04)
export function getSessionStorageKey(baseKey: string, user: AuthUser | null): string {
  if (!user) return `${baseKey}:anon`;
  return `${baseKey}:${user.id}`;
}

export interface LunarisCommandCenterProps {
  initialUser?: AuthUser | null;
  initialAuthChecked?: boolean;
  shouldRevalidateAuth?: boolean;
}

export function LunarisCommandCenter({
  initialUser = null,
  initialAuthChecked = false,
  shouldRevalidateAuth = false
}: LunarisCommandCenterProps = {}) {
  const [authUser, setAuthUser] = useState<AuthUser | null>(initialUser);
  const [isCheckingAuth, setIsCheckingAuth] = useState(!initialAuthChecked);
  const [viewingAsMemberIgn, setViewingAsMemberIgn] = useState<string | null>(null);

  const [activeView, setActiveView] = useState<ViewKey>("dashboard");
  const hasRestoredViewRef = useRef(false);

  useEffect(() => {
    const validViews: ViewKey[] = [
      "dashboard",
      "members",
      "benchmarks",
      "attendance",
      "roster",
      "auction",
      "cz",
      "logs",
      "roles"
    ];
    const saved = getStoredValue("lunaris.activeView.v1");
    if (saved && validViews.includes(saved as ViewKey)) {
      setActiveView(saved as ViewKey);
    }
    hasRestoredViewRef.current = true;
  }, []);

  useEffect(() => {
    if (!hasRestoredViewRef.current) return;
    setStoredValue("lunaris.activeView.v1", activeView);
  }, [activeView]);

  useEffect(() => {
    setTelemetryAuthenticated(Boolean(authUser));
  }, [authUser]);

  useEffect(() => {
    if (!authUser) return;
    trackActivity("NAVIGATE_TAB", activeView);
  }, [activeView, authUser]);

  // Operational state: initialized empty in authenticated views to avoid displaying mock seeds as live data (B16-F02)
  const [guildEvents, setGuildEvents] = useState<Event[]>([]);
  const [guildMembers, setGuildMembers] = useState<Member[]>([]);
  const [rosters, setRosters] = useState<RosterRaid[]>(() => createEmptyRosterTemplate());
  const [rosterLocked, setRosterLocked] = useState(false);
  const [membersLastSavedAt, setMembersLastSavedAt] = useState<string | null>(null);

  // Explicit data load status tracking (B16-F02)
  const [membersLoadState, setMembersLoadState] = useState<"idle" | "loading" | "live" | "stale_cache" | "error">("idle");
  const [eventsLoadState, setEventsLoadState] = useState<"idle" | "loading" | "live" | "stale_cache" | "error">("idle");
  const [rosterLoadState, setRosterLoadState] = useState<"idle" | "loading" | "live" | "stale_cache" | "error">("idle");

  const [customBenchmarks, setCustomBenchmarks] = useState<ClassBenchmark[]>([]);

  useEffect(() => {
    if (!authUser) return;
    let isCancelled = false;
    async function loadBenchmarks() {
      try {
        const res = await fetch("/api/benchmarks", { cache: "no-store" });
        if (res.ok) {
          const json = await res.json();
          if (!isCancelled && json.success && Array.isArray(json.benchmarks)) {
            setCustomBenchmarks(json.benchmarks);
          }
        }
      } catch (err) {
        console.warn("[LunarisCommandCenter] Failed to load benchmarks:", err);
      }
    }
    loadBenchmarks();
    return () => {
      isCancelled = true;
    };
  }, [authUser]);

  const classBenchmarks = useMemo(
    () => buildBenchmarksFromMembers(guildMembers, customBenchmarks),
    [guildMembers, customBenchmarks]
  );

  const handleUpdateBenchmark = useCallback(async (updated: ClassBenchmark) => {
    try {
      const res = await fetch("/api/benchmarks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(updated)
      });
      const json = await res.json();
      if (!res.ok || !json.success) {
        return { success: false, error: json.error || "Failed to save benchmark standards" };
      }
      setCustomBenchmarks((prev) => {
        const idx = prev.findIndex((b) => b.className === updated.className);
        if (idx >= 0) {
          const next = [...prev];
          next[idx] = json.benchmark || updated;
          return next;
        }
        return [...prev, json.benchmark || updated];
      });
      return { success: true };
    } catch (err: any) {
      return { success: false, error: err?.message || "Failed to save benchmark standards" };
    }
  }, []);
  const [isSyncingRoster, setIsSyncingRoster] = useState(false);
  const [partyNamesMeta, setPartyNamesMeta] = useState<Record<string, Record<string, string>>>({});
  const [warMode, setWarMode] = useState<WarMode>(() => getDefaultActiveWarMode());
  const [raidLeadersByGroup, setRaidLeadersByGroup] = useState<Record<string, string>>({});
  const [partyLeadersByPartyId, setPartyLeadersByPartyId] = useState<Record<string, string>>({});
  const [attendanceRecords, setAttendanceRecords] = useState<AttendanceRecord[]>([]);

  const [loadedRosterMeta, setLoadedRosterMeta] = useState<{
    eventId: string;
    rosterId: string | null;
    revision: number | null;
  } | null>(null);

  // Monotonic sequence counters & abort controllers for race-free synchronization (B16-F03)
  const syncRequestIdRef = useRef(0);
  const attendanceSyncRequestIdRef = useRef(0);
  const inFlightSyncRequestsRef = useRef(0);
  const activeAbortControllerRef = useRef<AbortController | null>(null);
  const prevAuthUserIdRef = useRef<string | null>(null);

  // Explicit attendance load tracking (B20-F04)
  const [attendanceLoadState, setAttendanceLoadState] = useState<"idle" | "loading" | "loaded" | "error">("idle");
  const [attendanceLoadedEventId, setAttendanceLoadedEventId] = useState<string | null>(null);

  const fetchDashboardAttendance = useCallback(async (eventId: string) => {
    if (!eventId || !authUser) return;
    const currentAttReqId = ++attendanceSyncRequestIdRef.current;
    setAttendanceLoadState("loading");
    try {
      const res = await fetch(`/api/attendance?eventId=${encodeURIComponent(eventId)}`, {
        cache: "no-store",
        signal: activeAbortControllerRef.current?.signal
      });
      if (currentAttReqId !== attendanceSyncRequestIdRef.current) return;
      if (!res.ok) {
        setAttendanceLoadState("error");
        return;
      }
      const data = await res.json();
      if (currentAttReqId !== attendanceSyncRequestIdRef.current) return;
      if (data.success) {
        if (Array.isArray(data.events)) {
          setGuildEvents(data.events);
          setEventsLoadState("live");
        }
        setAttendanceRecords(Array.isArray(data.records) ? data.records : []);
        setAttendanceLoadedEventId(eventId);
        setAttendanceLoadState("loaded");
      } else {
        setAttendanceLoadState("error");
      }
    } catch (err: any) {
      if (err?.name === "AbortError") return;
      if (currentAttReqId !== attendanceSyncRequestIdRef.current) return;
      setAttendanceLoadState("error");
    }
  }, [authUser]);

  const nextEventId = guildEvents[0]?.id;
  useEffect(() => {
    if (
      activeView === "dashboard" &&
      nextEventId &&
      !isSyncingRoster &&
      attendanceLoadState === "idle" &&
      attendanceLoadedEventId === null
    ) {
      void fetchDashboardAttendance(nextEventId);
    }
  }, [activeView, nextEventId, isSyncingRoster, attendanceLoadedEventId, attendanceLoadState, fetchDashboardAttendance]);

  const handleAttendanceRecordsChange: React.Dispatch<React.SetStateAction<AttendanceRecord[]>> = useCallback((action) => {
    setAttendanceRecords((prev) => {
      const next = typeof action === "function" ? action(prev) : action;
      if (next.length > 0 && next[0]?.eventId) {
        setAttendanceLoadedEventId(next[0].eventId);
        setAttendanceLoadState("loaded");
      }
      return next;
    });
  }, []);

  const handleGuildMembersChange: React.Dispatch<React.SetStateAction<Member[]>> = useCallback((action) => {
    setGuildMembers((prev) => {
      const next = typeof action === "function" ? action(prev) : action;
      if (authUser) {
        setStoredValue(getSessionStorageKey(membersStorageKey, authUser), JSON.stringify(next));
      }
      return next;
    });
  }, [authUser]);

  // Consolidated, abortable, sequence-guarded synchronization (B16-F02, B16-F03)
  const syncRosterFromSupabase = useCallback(async (targetEventId?: string) => {
    const currentRequestId = ++syncRequestIdRef.current;
    inFlightSyncRequestsRef.current++;
    setIsSyncingRoster(true);

    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort();
    }
    const abortController = new AbortController();
    activeAbortControllerRef.current = abortController;
    const signal = abortController.signal;

    try {
      const isNormalMember = authUser?.role === "member";
      setMembersLoadState((prev) => (prev === "idle" ? "loading" : prev));
      setRosterLoadState((prev) => (prev === "idle" ? "loading" : prev));
      if (!isNormalMember) {
        setEventsLoadState((prev) => (prev === "idle" ? "loading" : prev));
      }

      const rosterUrl = targetEventId
        ? `/api/roster/current?eventId=${encodeURIComponent(targetEventId)}`
        : "/api/roster/current";
      const attUrl = targetEventId
        ? `/api/attendance?eventId=${encodeURIComponent(targetEventId)}`
        : "/api/attendance";

      const currentAttReqId = !isNormalMember ? ++attendanceSyncRequestIdRef.current : attendanceSyncRequestIdRef.current;
      if (!isNormalMember) {
        setAttendanceLoadState("loading");
      }

      // Stream each endpoint's state update independently as soon as it resolves
      const membersTask = (async () => {
        const memRes = await fetch("/api/members", { cache: "no-store", signal });
        if (currentRequestId !== syncRequestIdRef.current) return;
        if (memRes.status === 401) {
          setAuthUser(null);
          setViewingAsMemberIgn(null);
          setMembersLoadState("error");
          setRosterLoadState("error");
          return;
        }
        if (memRes.ok) {
          const memData = await memRes.json();
          if (currentRequestId === syncRequestIdRef.current && Array.isArray(memData.data)) {
            setGuildMembers(memData.data);
            const syncedAt = memData.syncedAt ?? new Date().toISOString();
            setMembersLastSavedAt(syncedAt);
            setMembersLoadState("live");
            if (authUser) {
              setStoredValue(getSessionStorageKey(membersStorageKey, authUser), JSON.stringify(memData.data));
              setStoredValue(getSessionStorageKey(membersSavedAtStorageKey, authUser), syncedAt);
            }
          }
        } else if (currentRequestId === syncRequestIdRef.current) {
          setMembersLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
        }
      })();

      const rosterTask = (async () => {
        const res = await fetch(rosterUrl, { cache: "no-store", signal });
        if (currentRequestId !== syncRequestIdRef.current) return;
        if (res.status === 401) {
          setAuthUser(null);
          setViewingAsMemberIgn(null);
          setMembersLoadState("error");
          setRosterLoadState("error");
          return;
        }
        if (res.ok) {
          const payload = await res.json();
          if (currentRequestId === syncRequestIdRef.current && payload.success) {
            const loadedEventId = payload.event?.id || targetEventId || "";
            const loadedRosterId = payload.roster?.id || null;
            const loadedRevision =
              payload.roster && typeof payload.roster.revision === "number"
                ? payload.roster.revision
                : null;

            setLoadedRosterMeta({
              eventId: loadedEventId,
              rosterId: loadedRosterId,
              revision: loadedRevision
            });

            const incomingRaids =
              Array.isArray(payload.raids) && payload.raids.length > 0
                ? payload.raids
                : Array.isArray(payload.carryForward?.raids) && payload.carryForward.raids.length > 0
                  ? payload.carryForward.raids
                  : null;
            if (incomingRaids) {
              setRosters(incomingRaids);
            } else {
              setRosters(createEmptyRosterTemplate());
            }
            const sourceRosterMeta = payload.roster || payload.carryForward || null;
            setPartyNamesMeta(sourceRosterMeta?.partyNames || {});
            if (sourceRosterMeta?.warMode === "GL" || sourceRosterMeta?.warMode === "WOE") {
              setWarMode(sourceRosterMeta.warMode);
            } else {
              const evName = (payload.event?.name || "").toLowerCase();
              const evType = (payload.event?.type || "").toLowerCase();
              const isWoe = evName.includes("woe") || evName.includes("siege") || evName.includes("emperium") || evType.includes("siege") || evType.includes("emperium");
              setWarMode(isWoe ? "WOE" : "GL");
            }
            setRaidLeadersByGroup(sourceRosterMeta?.raidLeaders && typeof sourceRosterMeta.raidLeaders === "object" ? sourceRosterMeta.raidLeaders : {});
            setPartyLeadersByPartyId(sourceRosterMeta?.partyLeaders && typeof sourceRosterMeta.partyLeaders === "object" ? sourceRosterMeta.partyLeaders : {});
            setRosterLoadState("live");

            if (payload.event && payload.event.id) {
              setGuildEvents((prev) => {
                if (prev.some((e) => e.id === payload.event.id)) return prev;
                return [
                  {
                    id: payload.event.id,
                    name: payload.event.name,
                    type: payload.event.type,
                    startsAt: payload.event.startsAt,
                    teamSize: 60,
                    partyCount: 12,
                    attendanceRequirement: 80
                  },
                  ...prev
                ];
              });
            }
          } else if (currentRequestId === syncRequestIdRef.current) {
            setLoadedRosterMeta(null);
            setRosterLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
          }
        } else if (currentRequestId === syncRequestIdRef.current) {
          setLoadedRosterMeta(null);
          setRosterLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
        }
      })();

      const attendanceTask = !isNormalMember
        ? (async () => {
            const attRes = await fetch(attUrl, { cache: "no-store", signal });
            if (currentAttReqId !== attendanceSyncRequestIdRef.current || currentRequestId !== syncRequestIdRef.current) {
              return;
            }
            if (attRes.ok) {
              const attData = await attRes.json();
              if (currentAttReqId === attendanceSyncRequestIdRef.current && currentRequestId === syncRequestIdRef.current) {
                if (Array.isArray(attData.events)) {
                  setGuildEvents(attData.events);
                  setEventsLoadState("live");
                  if (authUser) {
                    setStoredValue(getSessionStorageKey(eventsStorageKey, authUser), JSON.stringify(attData.events));
                    setStoredValue(getSessionStorageKey(eventsSavedAtStorageKey, authUser), new Date().toISOString());
                  }
                }
                const loadedId = attData.activeEventId || targetEventId || (attData.events && attData.events[0]?.id) || null;
                setAttendanceRecords(Array.isArray(attData.records) ? attData.records : []);
                setAttendanceLoadedEventId(loadedId);
                setAttendanceLoadState("loaded");
                if (authUser && Array.isArray(attData.records)) {
                  setStoredValue(getSessionStorageKey(attendanceStorageKey, authUser), JSON.stringify(attData.records));
                }
              }
            } else if (currentAttReqId === attendanceSyncRequestIdRef.current && currentRequestId === syncRequestIdRef.current) {
              setEventsLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
              setAttendanceLoadState("error");
            }
          })()
        : Promise.resolve();

      await Promise.all([membersTask, rosterTask, attendanceTask]);
    } catch (err: any) {
      if (err?.name === "AbortError") {
        return;
      }
      console.error("Failed to sync roster from Supabase:", err);
      if (currentRequestId === syncRequestIdRef.current) {
        setLoadedRosterMeta(null);
        setMembersLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
        setEventsLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
        setRosterLoadState((prev) => (prev === "live" || prev === "stale_cache" ? "stale_cache" : "error"));
        setAttendanceLoadState("error");
      }
    } finally {
      inFlightSyncRequestsRef.current = Math.max(0, inFlightSyncRequestsRef.current - 1);
      if (inFlightSyncRequestsRef.current === 0) {
        setIsSyncingRoster(false);
      }
    }
  }, [authUser]);

  // Session lifecycle and account change isolation (B16-F04)
  useEffect(() => {
    if (authUser?.id !== prevAuthUserIdRef.current) {
      if (prevAuthUserIdRef.current !== null) {
        // Abort in-flight requests from prior session
        if (activeAbortControllerRef.current) {
          activeAbortControllerRef.current.abort();
          activeAbortControllerRef.current = null;
        }
        // User changed or logged out: reset navigation and clear in-memory sensitive state
        setActiveView("dashboard");
        setViewingAsMemberIgn(null);
        setGuildMembers([]);
        setGuildEvents([]);
        setRosters(createEmptyRosterTemplate());
        setAttendanceRecords([]);
        setLoadedRosterMeta(null);
        setMembersLastSavedAt(null);
        setMembersLoadState("idle");
        setEventsLoadState("idle");
        setRosterLoadState("idle");
        setAttendanceLoadState("idle");
        setAttendanceLoadedEventId(null);
      }
      prevAuthUserIdRef.current = authUser?.id ?? null;

      if (authUser) {
        // Hydrate from user-scoped session cache if available, preserving legitimate draft states
        const cachedMembersRaw = getStoredValue(getSessionStorageKey(membersStorageKey, authUser));
        if (cachedMembersRaw) {
          try {
            const parsed = JSON.parse(cachedMembersRaw) as Member[];
            if (Array.isArray(parsed) && parsed.length > 0) {
              const authIgnClean = (authUser.ign || "").trim();
              const authDidClean = (authUser.discordId || "").trim();
              const reconciled = parsed.map((m) => {
                if (!m) return m;
                const isSelfRow = Boolean(
                  (authDidClean && m.discordId && m.discordId.trim() === authDidClean) ||
                    (authUser.id && m.id === authUser.id)
                );
                if (isSelfRow && authIgnClean && m.ign && m.ign.trim() !== authIgnClean) {
                  const nextPrev = Array.isArray(m.previousIgns) ? [...m.previousIgns] : [];
                  if (!nextPrev.some((p) => p.toLowerCase().trim() === m.ign.toLowerCase().trim())) {
                    nextPrev.push(m.ign);
                  }
                  return {
                    ...m,
                    ign: authIgnClean,
                    previousIgns: nextPrev
                  };
                }
                return m;
              });
              setGuildMembers(reconciled);
              setMembersLoadState("stale_cache");
            }
          } catch {}
        }
        const cachedEventsRaw = getStoredValue(getSessionStorageKey(eventsStorageKey, authUser));
        if (cachedEventsRaw) {
          try {
            const parsed = JSON.parse(cachedEventsRaw) as Event[];
            if (Array.isArray(parsed) && parsed.length > 0) {
              setGuildEvents(parsed);
              setEventsLoadState("stale_cache");
            }
          } catch {}
        }
        const cachedAttendanceRaw = getStoredValue(getSessionStorageKey(attendanceStorageKey, authUser));
        if (cachedAttendanceRaw) {
          try {
            const parsed = JSON.parse(cachedAttendanceRaw) as AttendanceRecord[];
            if (Array.isArray(parsed)) {
              setAttendanceRecords(parsed);
            }
          } catch {}
        }

        // Trigger authoritative live sync for authenticated session
        void syncRosterFromSupabase();
      }
    }
  }, [authUser, syncRosterFromSupabase]);

  // Hydrate session-scoped roster lock and snapshot (B16-F04)
  useEffect(() => {
    if (typeof window === "undefined" || !authUser) return;
    const locked = getStoredValue(getSessionStorageKey(rosterLockStorageKey, authUser)) === "true";
    if (!locked) return;
    const raw = getStoredValue(getSessionStorageKey(rosterSnapshotStorageKey, authUser));
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw) as RosterRaid[];
      const normalized = Array.isArray(parsed) ? normalizeSavedRosterSnapshot(parsed) : null;
      if (normalized) {
        const hasAssigned = normalized.some((r) => r.parties.some((p) => p.slots.some((s) => s.member)));
        if (hasAssigned) {
          setRosters(normalized);
          setRosterLocked(true);
        }
      }
    } catch {
      // Ignore malformed saved roster snapshot
    }
  }, [authUser]);

  // Persist session-scoped roster lock and snapshot (B16-F04)
  useEffect(() => {
    if (typeof window === "undefined" || !authUser) return;
    setStoredValue(getSessionStorageKey(rosterLockStorageKey, authUser), rosterLocked ? "true" : "false");
    const hasAssigned = rosters.some((r) => r.parties.some((p) => p.slots.some((s) => s.member)));
    if (rosterLocked && hasAssigned) {
      setStoredValue(getSessionStorageKey(rosterSnapshotStorageKey, authUser), JSON.stringify(rosters));
      return;
    }
    removeStoredValue(getSessionStorageKey(rosterSnapshotStorageKey, authUser));
  }, [rosterLocked, rosters, authUser]);

  const deleteMember = async (memberId: string, ign?: string): Promise<{ success: boolean; error?: string }> => {
    try {
      const res = await fetch("/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId, ign })
      });
      if (res.status === 401) {
        return { success: false, error: "Officer session expired or unauthenticated. Please sign in again." };
      }
      const data = await res.json();
      if (!res.ok || !data.success) {
        return { success: false, error: data.error || "Failed to delete member." };
      }
      setGuildMembers((current) => current.filter((member) => member.id !== memberId));
      setRosters((current) =>
        current.map((raid) => ({
          ...raid,
          parties: raid.parties.map((party) => ({
            ...party,
            slots: party.slots.map((slot) =>
              slot.member?.id === memberId
                ? { ...slot, member: undefined, score: undefined }
                : slot
            )
          }))
        }))
      );
      return { success: true };
    } catch (e: any) {
      return { success: false, error: e.message || "Network error deleting member." };
    }
  };

  const vacateRosterMember = (memberId: string) => {
    setRosters((current) =>
      current.map((raid) => ({
        ...raid,
        parties: raid.parties.map((party) => ({
          ...party,
          slots: party.slots.map((slot) =>
            slot.member?.id === memberId
              ? { ...slot, member: undefined, score: undefined }
              : slot
          )
        }))
      }))
    );
  };

  // B16-F09: Real Event Deletion Guard
  // Event deletion requires backend archival support to preserve linked attendance and roster history.
  // Local-only state mutation is explicitly disabled to prevent deceptive UI illusions.
  const deleteEvent = (eventId: string) => {
    console.warn(
      `Event deletion for event "${eventId}" is disabled pending database archival schema migration to preserve linked attendance and roster history.`
    );
  };

  useEffect(() => {
    if (initialAuthChecked && !shouldRevalidateAuth) {
      return;
    }
    let mounted = true;
    async function checkAuthSession() {
      try {
        const res = await fetch("/api/auth/me", { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          if (mounted && data.user) {
            setAuthUser(data.user);
            if (data.user.role !== "admin") setViewingAsMemberIgn(null);
          } else if (mounted) {
            setAuthUser(null);
            setViewingAsMemberIgn(null);
          }
        } else if (mounted && (res.status === 401 || res.status === 403)) {
          setAuthUser(null);
          setViewingAsMemberIgn(null);
        }
      } catch {
        if (mounted && !initialAuthChecked) setAuthUser(null);
      } finally {
        if (mounted) setIsCheckingAuth(false);
      }
    }
    void checkAuthSession();
    return () => {
      mounted = false;
    };
  }, [initialAuthChecked, shouldRevalidateAuth]);

  const handleSignOut = async () => {
    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort();
      activeAbortControllerRef.current = null;
    }
    // Clean up session storage for current user before sign-out
    if (authUser) {
      removeStoredValue(getSessionStorageKey(eventsStorageKey, authUser));
      removeStoredValue(getSessionStorageKey(eventsSavedAtStorageKey, authUser));
      removeStoredValue(getSessionStorageKey(membersStorageKey, authUser));
      removeStoredValue(getSessionStorageKey(membersSavedAtStorageKey, authUser));
      removeStoredValue(getSessionStorageKey(rosterLockStorageKey, authUser));
      removeStoredValue(getSessionStorageKey(rosterSnapshotStorageKey, authUser));
      removeStoredValue(getSessionStorageKey(attendanceStorageKey, authUser));
    }
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch {}
    setAuthUser(null);
    setViewingAsMemberIgn(null);
    setActiveView("dashboard");
    setGuildMembers([]);
    setGuildEvents([]);
    setRosters(createEmptyRosterTemplate());
    setAttendanceRecords([]);
    setLoadedRosterMeta(null);
    setMembersLastSavedAt(null);
    setMembersLoadState("idle");
    setEventsLoadState("idle");
    setRosterLoadState("idle");
    setAttendanceLoadState("idle");
    setAttendanceLoadedEventId(null);
  };

  if (isCheckingAuth) {
    return (
      <div className="min-h-screen bg-[#050811] flex flex-col items-center justify-center text-slate-300 font-mono text-xs">
        <div className="flex items-center gap-3">
          <div className="w-4 h-4 border-2 border-blue-400 border-t-transparent rounded-full animate-spin" />
          <span>Checking your session...</span>
        </div>
      </div>
    );
  }

  if (!authUser) {
    return <AuthView onSuccess={(user) => setAuthUser(user)} />;
  }

  if (authUser.role === "member") {
    return (
      <MemberPortalView
        user={authUser}
        guildMembers={guildMembers}
        benchmarks={classBenchmarks}
        rosters={rosters}
        partyNamesMeta={partyNamesMeta}
        raidLeadersByGroup={raidLeadersByGroup}
        warMode={warMode}
        isLoadingMemberData={membersLoadState === "idle" || membersLoadState === "loading"}
        isLoadingRoster={rosterLoadState === "idle" || rosterLoadState === "loading"}
        onSignOut={handleSignOut}
        onUpdateMember={(updated) => {
          setGuildMembers((prev) => {
            const next = prev.map((m) => (m.id === updated.id ? updated : m));
            setStoredValue(getSessionStorageKey(membersStorageKey, authUser), JSON.stringify(next));
            return next;
          });
        }}
        onUpdateUser={(updated) => {
          setAuthUser((prev) => (prev ? { ...prev, ...updated } : null));
        }}
      />
    );
  }

  if (viewingAsMemberIgn) {
    const targetMember = guildMembers.find(
      (m) => (m?.ign || "").toLowerCase().trim() === viewingAsMemberIgn.toLowerCase().trim()
    );
    const previewUser: AuthUser = {
      id: targetMember?.id || "admin-preview",
      username: viewingAsMemberIgn,
      ign: viewingAsMemberIgn,
      discordId: targetMember?.discordId || "",
      discordName: targetMember?.discord || "Officer Preview",
      role: authUser?.role || "admin",
      canManageAdmins: authUser?.canManageAdmins
    };
    return (
      <MemberPortalView
        key={`preview-${viewingAsMemberIgn.toLowerCase().trim()}`}
        user={previewUser}
        guildMembers={guildMembers}
        benchmarks={classBenchmarks}
        rosters={rosters}
        partyNamesMeta={partyNamesMeta}
        raidLeadersByGroup={raidLeadersByGroup}
        warMode={warMode}
        onSignOut={handleSignOut}
        onBackToAdmin={() => {
          setViewingAsMemberIgn(null);
          setActiveView("dashboard");
        }}
        isPreview={true}
        onUpdateMember={(updated) => {
          setGuildMembers((prev) => {
            const next = prev.map((m) => (m.id === updated.id ? updated : m));
            setStoredValue(getSessionStorageKey(membersStorageKey, authUser), JSON.stringify(next));
            return next;
          });
        }}
      />
    );
  }

  return (
    <main className="min-h-screen w-full min-w-0 overflow-x-clip">
      <LunarisHeader
        activeView={activeView}
        onViewChange={setActiveView}
        authUser={authUser}
        onSignOut={handleSignOut}
        onViewAsMember={(ign) => setViewingAsMemberIgn(ign)}
        guildMembers={guildMembers}
      />
      <div
        className={`mx-auto w-full min-w-0 px-3 py-4 sm:px-4 sm:py-5 md:px-6 ${
          activeView === "roster" ? "max-w-none" : "max-w-[1800px]"
        }`}
      >
        {activeView === "dashboard" ? (
          <DashboardView
            rosters={rosters}
            guildMembers={guildMembers}
            classBenchmarks={classBenchmarks}
            guildEvents={guildEvents}
            onDeleteEvent={deleteEvent}
            warMode={warMode}
            onWarModeChange={setWarMode}
            partyNamesMeta={partyNamesMeta}
            attendanceRecords={attendanceRecords}
            attendanceLoadState={attendanceLoadState}
            attendanceLoadedEventId={attendanceLoadedEventId}
            membersLoadState={membersLoadState}
            eventsLoadState={eventsLoadState}
          />
        ) : null}
        {activeView === "members" ? (
          <MembersView
            guildMembers={guildMembers}
            classBenchmarks={classBenchmarks}
            setGuildMembers={handleGuildMembersChange}
            onDeleteMember={deleteMember}
            onVacateRosterMember={vacateRosterMember}
            authUser={authUser}
            membersLastSavedAt={membersLastSavedAt}
            rosters={rosters}
            warMode={warMode}
            raidLeadersByGroup={raidLeadersByGroup}
          />
        ) : null}
        {activeView === "benchmarks" ? (
          <BenchmarksView
            guildMembers={guildMembers}
            classBenchmarks={classBenchmarks}
            authUser={authUser}
            onUpdateBenchmark={handleUpdateBenchmark}
          />
        ) : null}
        {activeView === "attendance" ? (
          <AttendanceView
            guildEvents={guildEvents}
            guildMembers={guildMembers}
            attendanceRecords={attendanceRecords}
            setAttendanceRecords={handleAttendanceRecordsChange}
          />
        ) : null}
        {activeView === "roster" ? (
          <RosterView
            authUser={authUser}
            guildMembers={guildMembers}
            setGuildMembers={handleGuildMembersChange}
            classBenchmarks={classBenchmarks}
            guildEvents={guildEvents}
            rosters={rosters}
            setRosters={setRosters}
            rosterLocked={rosterLocked}
            setRosterLocked={setRosterLocked}
            onSyncFromSupabase={syncRosterFromSupabase}
            isSyncingRoster={isSyncingRoster}
            loadedRosterMeta={loadedRosterMeta}
            onRosterRevisionChange={setLoadedRosterMeta}
            partyNamesMeta={partyNamesMeta}
            setPartyNamesMeta={setPartyNamesMeta}
            warMode={warMode}
            setWarMode={setWarMode}
            raidLeadersByGroup={raidLeadersByGroup}
            setRaidLeadersByGroup={setRaidLeadersByGroup}
            partyLeadersByPartyId={partyLeadersByPartyId}
            setPartyLeadersByPartyId={setPartyLeadersByPartyId}
            setGuildEvents={setGuildEvents}
            attendanceRecords={attendanceRecords}
            setAttendanceRecords={setAttendanceRecords}
          />
        ) : null}
        {activeView === "auction" ? <AuctionView guildMembers={guildMembers} /> : null}
        {activeView === "cz" ? <CalamityZoneView embedded currentUser={authUser} /> : null}
        {activeView === "roles" && (authUser?.role === "superadmin" || authUser?.canManageAdmins) ? (
          <AdministratorManagementView authUser={authUser} />
        ) : null}
        {activeView === "logs" ? <ServerLogsView authUser={authUser} /> : null}
      </div>
    </main>
  );
}
