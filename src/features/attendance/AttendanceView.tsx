"use client";

import React, { useEffect, useMemo, useState } from "react";
import { Check, ChevronDown, RefreshCw, Save, Search, X } from "lucide-react";
import type { AttendanceRecord, AttendanceStatus, Event, Member } from "@/src/types";
import { attendance as initialAttendance } from "@/src/data/mock-data";
import {
  ClassBadge,
  MemberName,
  StatPill,
  cx,
  formatEventDropdownLabel,
  getStoredValue,
  getClassRole
} from "@/src/features/shared/class-styles";

export const attendanceStatuses: AttendanceStatus[] = [
  "AFK",
  "Confirmed",
  "Excused",
  "Late",
  "No Show",
  "Unavailable",
  "Undecided",
  "RSVP"
];

export const attendanceBeforeStatuses: Array<"Confirmed" | "Excused" | "Unavailable" | "Undecided"> = [
  "Confirmed",
  "Excused",
  "Unavailable",
  "Undecided"
];

export const attendanceReliabilityScore: Record<AttendanceStatus, number> = {
  Confirmed: 100,
  Excused: 90,
  Unavailable: 80,
  Late: 70,
  AFK: 40,
  "No Show": 0,
  Undecided: 50,
  RSVP: 50
};

export const attendancePenaltyScore: Record<AttendanceStatus, number> = {
  Confirmed: 0,
  Excused: 0,
  Unavailable: 0,
  Late: 5,
  AFK: 15,
  "No Show": 20,
  Undecided: 0,
  RSVP: 0
};

export const attendanceStorageKey = "lunaris.attendance.records.v2";
export const attendanceSavedAtStorageKey = "lunaris.attendance.saved_at.v2";

export function AttendanceStatusSelect({
  id = "attendance-status-select",
  name = "attendanceStatus",
  ariaLabel = "Attendance status",
  value,
  onChange,
  options,
  className
}: {
  id?: string;
  name?: string;
  ariaLabel?: string;
  value?: string | null;
  onChange: (val: string) => void;
  options: readonly string[] | string[];
  className?: string;
}) {
  const currentVal = value || "Confirmed";
  const statusColor =
    currentVal === "Confirmed"
      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300 focus:border-emerald-400 focus:ring-emerald-400/20"
      : currentVal === "Excused"
      ? "border-blue-500/40 bg-blue-500/10 text-blue-300 focus:border-blue-400 focus:ring-blue-400/20"
      : currentVal === "Late"
      ? "border-amber-500/40 bg-amber-500/10 text-amber-300 focus:border-amber-400 focus:ring-amber-400/20"
      : "border-rose-500/40 bg-rose-500/10 text-rose-300 focus:border-rose-400 focus:ring-rose-400/20";

  return (
    <div className={cx("relative inline-flex items-center", className)}>
      <select
        id={id}
        name={name}
        aria-label={ariaLabel}
        value={currentVal}
        onChange={(e) => onChange(e.target.value)}
        className={cx(
          "appearance-none rounded-lg border text-[11px] sm:text-xs font-semibold py-1 sm:py-1.5 pl-2.5 sm:pl-3 pr-6 sm:pr-8 transition cursor-pointer focus:outline-none focus:ring-1",
          statusColor
        )}
      >
        {options.map((opt) => (
          <option key={opt} value={opt} className="bg-slate-900 text-slate-100 font-medium">
            {opt}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-2 sm:right-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-400" />
    </div>
  );
}

export function AttendanceView({
  guildEvents,
  guildMembers,
  attendanceRecords,
  setAttendanceRecords
}: {
  guildEvents: Event[];
  guildMembers: Member[];
  attendanceRecords?: AttendanceRecord[];
  setAttendanceRecords?: React.Dispatch<React.SetStateAction<AttendanceRecord[]>>;
}) {
  const [liveEvents, setLiveEvents] = useState<Event[]>(guildEvents);
  const [records, setRecords] = useState<AttendanceRecord[]>(() =>
    attendanceRecords && attendanceRecords.length > 0 ? attendanceRecords : initialAttendance
  );
  const [savingNoteMemberId, setSavingNoteMemberId] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [dirtyMemberIds, setDirtyMemberIds] = useState<Set<string>>(() => new Set());
  const [lastSavedAt, setLastSavedAt] = useState<string | null>(null);
  const [dbSyncedAt, setDbSyncedAt] = useState<string | null>(null);
  const [isSyncingAttendance, setIsSyncingAttendance] = useState(false);
  const [attendancePhase, setAttendancePhase] = useState<"Before" | "During">("Before");
  const [selectedEventId, setSelectedEventId] = useState<string>(
    guildEvents[0]?.id ?? initialAttendance[0]?.eventId ?? ""
  );
  const [selectedDetailMemberId, setSelectedDetailMemberId] = useState<string | null>(null);
  const [attendanceSearch, setAttendanceSearch] = useState("");
  const activeMembers = useMemo(
    () => guildMembers.filter((member) => member.status === "Active"),
    [guildMembers]
  );

  const syncAttendanceFromDb = async (targetEventId?: string) => {
    try {
      setIsSyncingAttendance(true);
      const url = targetEventId ? `/api/attendance?eventId=${targetEventId}` : `/api/attendance`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.success) return;

      if (Array.isArray(data.events) && data.events.length > 0) {
        setLiveEvents(data.events);
        if (!selectedEventId || !targetEventId) {
          setSelectedEventId(data.activeEventId || data.events[0].id);
        }
      }
      if (Array.isArray(data.records) && data.records.length > 0) {
        setRecords((prev) => {
          const map = new Map<string, AttendanceRecord>();
          prev.forEach((r) => map.set(`${r.eventId}:${r.memberId}`, r));
          data.records.forEach((r: AttendanceRecord) => map.set(`${r.eventId}:${r.memberId}`, r));
          return Array.from(map.values());
        });
      }
      setDbSyncedAt(new Date().toISOString());
    } catch (err) {
      console.error("Failed to sync attendance from Supabase:", err);
    } finally {
      setIsSyncingAttendance(false);
    }
  };

  useEffect(() => {
    void syncAttendanceFromDb();
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const raw = getStoredValue(attendanceStorageKey);
    const savedAt = getStoredValue(attendanceSavedAtStorageKey);
    if (savedAt) {
      setLastSavedAt(savedAt);
    }
    if (!raw) return;

    try {
      const parsed = JSON.parse(raw) as AttendanceRecord[];
      const valid = parsed.filter(
        (record) =>
          typeof record.memberId === "string" &&
          typeof record.eventId === "string" &&
          typeof record.recordedAt === "string" &&
          attendanceStatuses.includes(record.duringStatus ?? record.status ?? "Confirmed") &&
          (record.beforeStatus === "Confirmed" || record.beforeStatus === "Excused" || record.beforeStatus === "Unavailable" || record.beforeStatus === undefined)
      );
      if (valid.length > 0 && !dbSyncedAt) {
        setRecords(
          valid.map((record) => {
            const fallbackStatus = (record.duringStatus ?? record.status ?? "Confirmed") as AttendanceStatus;
            const beforeStatus: "Confirmed" | "Excused" | "Unavailable" | "Undecided" =
              record.beforeStatus ?? (fallbackStatus === "Excused" ? "Excused" : fallbackStatus === "Unavailable" ? "Unavailable" : fallbackStatus === "Undecided" ? "Undecided" : "Confirmed");
            return {
              ...record,
              beforeStatus,
              duringStatus: fallbackStatus,
              penalty: typeof record.penalty === "number" ? record.penalty : attendancePenaltyScore[fallbackStatus],
              penaltyCount:
                typeof record.penaltyCount === "number"
                  ? record.penaltyCount
                  : (fallbackStatus === "AFK" || fallbackStatus === "No Show" ? 1 : 0)
            };
          })
        );
      }
    } catch {
      // Ignore malformed saved attendance payloads
    }
  }, []);

  const eventsToRender = useMemo(() => {
    const list = [...liveEvents];
    guildEvents.forEach((ev) => {
      if (!list.some((item) => item.id === ev.id)) {
        list.push(ev);
      }
    });
    return list;
  }, [liveEvents, guildEvents]);

  useEffect(() => {
    if (!selectedEventId && eventsToRender[0]?.id) {
      setSelectedEventId(eventsToRender[0].id);
      return;
    }
    if (selectedEventId && !eventsToRender.some((event) => event.id === selectedEventId)) {
      setSelectedEventId(eventsToRender[0]?.id ?? "");
    }
  }, [selectedEventId, eventsToRender]);

  // Guaranteed universal 150-member list
  const selectedEventRecords = useMemo(() => {
    return activeMembers.map((member) => {
      const existing = records.find(
        (r) =>
          r.eventId === selectedEventId &&
          (r.memberId === member.id || (r.memberIgn && r.memberIgn.toLowerCase() === member.ign.toLowerCase()))
      );

      if (existing) {
        return {
          ...existing,
          memberId: member.id,
          memberIgn: member.ign
        };
      }

      return {
        memberId: member.id,
        memberIgn: member.ign,
        eventId: selectedEventId,
        recordedAt: null,
        status: "Confirmed" as AttendanceStatus,
        beforeStatus: "Confirmed" as const,
        duringStatus: "Confirmed" as AttendanceStatus,
        note: "",
        penalty: 0,
        penaltyCount: 0
      };
    }).sort((a, b) => (a.memberIgn ?? "").localeCompare(b.memberIgn ?? ""));
  }, [records, selectedEventId, activeMembers]);

  const displayedRecords = useMemo(() => {
    if (!attendanceSearch.trim()) return selectedEventRecords;
    const q = attendanceSearch.toLowerCase().trim();
    return selectedEventRecords.filter((record) => {
      const member = guildMembers.find(
        (entry) => entry.id === record.memberId || entry.ign.toLowerCase() === record.memberIgn?.toLowerCase()
      );
      if (!member) return false;
      const ignMatch = (record.memberIgn || member.ign || "").toLowerCase().includes(q) || Boolean(member.previousIgns?.some((p) => p.toLowerCase().includes(q)));
      const discordNameMatch = (member.discord || "").toLowerCase().includes(q);
      const discordIdMatch = (member.discordId || "").includes(q);
      const classMatch = (member.mainClass || "").toLowerCase().includes(q);
      const buildMatch = (member.buildType || "").toLowerCase().includes(q);
      const roleMatch = (member.role || "").toLowerCase().includes(q);
      return ignMatch || discordNameMatch || discordIdMatch || classMatch || buildMatch || roleMatch;
    });
  }, [selectedEventRecords, attendanceSearch, guildMembers]);

  const confirmedBefore = selectedEventRecords.filter((record) => record.beforeStatus === "Confirmed").length;
  const excusedBefore = selectedEventRecords.filter((record) => record.beforeStatus === "Excused").length;
  const confirmedDuring = selectedEventRecords.filter((record) => record.duringStatus === "Confirmed").length;
  const excusedDuring = selectedEventRecords.filter((record) => record.duringStatus === "Excused").length;
  const late = selectedEventRecords.filter((record) => record.duringStatus === "Late").length;
  const afk = selectedEventRecords.filter((record) => record.duringStatus === "AFK").length;
  const noShow = selectedEventRecords.filter((record) => record.duringStatus === "No Show").length;

  // Authoritative Member Aggregate (B20-F03):
  // Preserve database's authoritative member aggregate; never clobber with incomplete current-event averages
  const reliabilityByMemberId = useMemo(() => {
    const values = new Map<string, number>();
    activeMembers.forEach((member) => {
      if (
        typeof member.attendanceScore === "number" &&
        Number.isFinite(member.attendanceScore)
      ) {
        // Preserve exact score even if 0 (B15-F09, B20-F03)
        values.set(member.id, Math.round(member.attendanceScore));
      } else {
        values.set(member.id, 100);
      }
    });
    return values;
  }, [activeMembers]);

  const updateBeforeStatus = (
    member: Member,
    beforeStatus: "Confirmed" | "Excused" | "Unavailable" | "Undecided"
  ) => {
    setDirtyMemberIds((prev) => new Set(prev).add(member.id));
    setRecords((current) => {
      const exists = current.some(
        (r) => r.eventId === selectedEventId && (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase())
      );
      if (exists) {
        return current.map((r) =>
          r.eventId === selectedEventId && (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase())
            ? { ...r, beforeStatus, status: beforeStatus, memberIgn: member.ign }
            : r
        );
      }
      return [
        ...current,
        {
          memberId: member.id,
          memberIgn: member.ign,
          eventId: selectedEventId,
          recordedAt: null,
          status: beforeStatus,
          beforeStatus,
          duringStatus: beforeStatus,
          penalty: 0,
          penaltyCount: 0
        }
      ];
    });


  };

  const updateDuringStatus = (member: Member, duringStatus: AttendanceStatus) => {
    const isPenalty = duringStatus === "AFK" || duringStatus === "No Show";
    // Authoritative Event-Scoped Strike (B20-F03):
    // penaltyCount is strictly an event-scoped derived indicator (1 if AFK/No Show, 0 otherwise);
    // immune to incremental counter drift and duplicate increments
    const penaltyCount = isPenalty ? 1 : 0;
    setDirtyMemberIds((prev) => new Set(prev).add(member.id));

    setRecords((current) => {
      const exists = current.some(
        (r) => r.eventId === selectedEventId && (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase())
      );
      if (exists) {
        return current.map((r) => {
          if (!(r.eventId === selectedEventId && (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase()))) {
            return r;
          }
          return {
            ...r,
            duringStatus,
            status: duringStatus,
            penalty: attendancePenaltyScore[duringStatus],
            penaltyCount,
            memberIgn: member.ign
          };
        });
      }
      return [
        ...current,
        {
          memberId: member.id,
          memberIgn: member.ign,
          eventId: selectedEventId,
          recordedAt: null,
          status: duringStatus,
          beforeStatus:
            duringStatus === "Excused"
              ? "Excused"
              : duringStatus === "Unavailable"
              ? "Unavailable"
              : duringStatus === "Undecided"
              ? "Undecided"
              : "Confirmed",
          duringStatus,
          penalty: attendancePenaltyScore[duringStatus],
          penaltyCount
        }
      ];
    });


  };

  const updateNote = (member: Member, note: string) => {
    setDirtyMemberIds((prev) => new Set(prev).add(member.id));
    setRecords((current) => {
      const exists = current.some(
        (r) => r.eventId === selectedEventId && (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase())
      );
      if (exists) {
        return current.map((r) =>
          r.eventId === selectedEventId && (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase())
            ? { ...r, note, memberIgn: member.ign }
            : r
        );
      }
      return [
        ...current,
        {
          memberId: member.id,
          memberIgn: member.ign,
          eventId: selectedEventId,
          recordedAt: null,
          status: "Confirmed",
          beforeStatus: "Confirmed",
          duringStatus: "Confirmed",
          penalty: 0,
          penaltyCount: 0,
          note
        }
      ];
    });
  };

  const autoSaveNote = async (member: Member, note: string) => {
    try {
      setSavingNoteMemberId(member.id);
      const res = await fetch("/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: selectedEventId,
          memberId: member.id,
          memberIgn: member.ign,
          note
        })
      });
      const data = await res.json().catch(() => null);
      const serverUpdatedAt = data?.record?.updated_at || data?.record?.updatedAt;
      if (res.ok && data?.success && typeof serverUpdatedAt === "string") {
        setRecords((current) =>
          current.map((r) =>
            r.eventId === selectedEventId &&
            (r.memberId === member.id || r.memberIgn?.toLowerCase() === member.ign.toLowerCase())
              ? { ...r, recordedAt: serverUpdatedAt }
              : r
          )
        );
      }
      setTimeout(() => {
        setSavingNoteMemberId((curr) => (curr === member.id ? null : curr));
      }, 1200);
    } catch (e) {
      console.error("Failed to auto-save attendance note:", e);
      setSavingNoteMemberId(null);
    }
  };

  const saveAttendance = async () => {
    if (typeof window === "undefined") return;
    setSaveError(null);

    try {
      setIsSyncingAttendance(true);
      // OCC & Dirty Tracking: Send edited records with expectedUpdatedAt to prevent overwriting concurrent officer edits
      const targetList =
        dirtyMemberIds.size > 0
          ? selectedEventRecords.filter((r) => dirtyMemberIds.has(r.memberId))
          : selectedEventRecords;

      const batchRecords = targetList.map((rec) => ({
        memberId: rec.memberId,
        memberIgn: rec.memberIgn,
        duringStatus: rec.duringStatus,
        beforeStatus: rec.beforeStatus,
        penalty: rec.penalty,
        note: rec.note,
        expectedUpdatedAt: rec.recordedAt || null
      }));

      const res = await fetch("/api/attendance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: selectedEventId,
          records: batchRecords
        })
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to batch save attendance");
      }

      setDirtyMemberIds(new Set());
      const tokenMap = new Map<string, string>();
      if (Array.isArray(data.updatedRecords)) {
        for (const item of data.updatedRecords) {
          if (item && item.memberId && item.updatedAt) {
            tokenMap.set(item.memberId, item.updatedAt);
          }
        }
      }
      const updatedRecords = records.map((r) => {
        const individualToken = tokenMap.get(r.memberId);
        if (individualToken) {
          return { ...r, recordedAt: individualToken };
        }
        if (targetList.some((t) => t.memberId === r.memberId) && data.updatedAt) {
          return { ...r, recordedAt: data.updatedAt };
        }
        return r;
      });
      setRecords(updatedRecords);
      window.localStorage.setItem(attendanceStorageKey, JSON.stringify(updatedRecords));
      setAttendanceRecords?.(updatedRecords);
      const savedAt = data.updatedAt || new Date().toISOString();
      window.localStorage.setItem(attendanceSavedAtStorageKey, savedAt);
      setLastSavedAt(savedAt);
      setDbSyncedAt(savedAt);
    } catch (e: any) {
      console.error("Error batch saving attendance to Supabase:", e);
      setSaveError(e.message || "Failed to batch save attendance");
    } finally {
      setIsSyncingAttendance(false);
    }
  };

  const resetAttendance = () => {
    setRecords((current) =>
      current.map((record) => ({
        ...record,
        status: "Confirmed",
        penalty: 0,
        penaltyCount: 0,
        note: undefined,
        beforeStatus: "Confirmed",
        duringStatus: "Confirmed"
      }))
    );
    setLastSavedAt(null);
  };

  return (
    <section className="space-y-4">
      <div className={cx("grid gap-2 sm:gap-3", attendancePhase === "Before" ? "grid-cols-3 sm:grid-cols-3" : "grid-cols-3 sm:grid-cols-6")}>
        <StatPill label="Confirmed" value={attendancePhase === "Before" ? confirmedBefore : confirmedDuring} />
        <StatPill label="Excused" value={attendancePhase === "Before" ? excusedBefore : excusedDuring} />
        {attendancePhase === "During" ? (
          <>
            <StatPill label="Late" value={late} />
            <StatPill label="AFK" value={afk} />
            <StatPill label="No Show" value={noShow} />
          </>
        ) : null}
        <StatPill
          label="Readiness"
          value={`${Math.round(((attendancePhase === "Before" ? confirmedBefore : confirmedDuring) / Math.max(1, activeMembers.length)) * 100)}%`}
        />
      </div>
      <div className="grid gap-3 border border-slate-800 bg-slate-950/60 px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
        <div className="relative w-full max-w-md">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            id="attendance-search-input"
            name="attendanceSearch"
            type="text"
            autoComplete="off"
            aria-label="Search attendance by IGN, Discord ID, or Class"
            value={attendanceSearch}
            onChange={(e) => setAttendanceSearch(e.target.value)}
            placeholder="Search IGN, Discord ID, Class"
            className="h-10 w-full border border-slate-700 bg-slate-950 pl-9 pr-8 text-sm text-slate-100 placeholder-slate-500 rounded focus:border-amber-400 focus:outline-none"
          />
          {attendanceSearch ? (
            <button
              type="button"
              onClick={() => setAttendanceSearch("")}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
              aria-label="Clear attendance search"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          ) : null}
        </div>
        <div className="grid gap-2 grid-cols-1 sm:grid-cols-[140px_minmax(240px,1fr)_auto_auto] sm:items-center">
          {/* Phase Filter Dropdown */}
          <div className="relative">
            <select
              id="attendance-phase-selector"
              name="attendancePhase"
              value={attendancePhase}
              onChange={(event) => setAttendancePhase(event.target.value as "Before" | "During")}
              aria-label="Attendance Phase"
              className="h-10 sm:h-11 w-full appearance-none rounded-lg border border-slate-700/80 bg-slate-900/90 pl-3.5 pr-9 text-xs sm:text-sm font-medium text-slate-100 shadow-sm transition hover:border-blue-500/50 hover:bg-slate-900 focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-400 cursor-pointer"
            >
              <option value="Before" className="bg-slate-950 text-slate-100 py-1.5">Before</option>
              <option value="During" className="bg-slate-950 text-slate-100 py-1.5">During</option>
            </select>
            <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          </div>

          {/* Event Selector Dropdown */}
          <div className="relative min-w-0">
            <select
              id="attendance-event-selector"
              name="attendanceEventId"
              value={selectedEventId}
              onChange={(event) => {
                setSelectedEventId(event.target.value);
                syncAttendanceFromDb(event.target.value);
              }}
              aria-label="Select Event"
              className="h-10 sm:h-11 w-full appearance-none truncate rounded-lg border border-slate-700/80 bg-slate-900/90 pl-3.5 pr-9 text-xs sm:text-sm font-medium text-slate-100 shadow-sm transition hover:border-blue-500/50 hover:bg-slate-900 focus:border-blue-400 focus:outline-none focus:ring-1 focus:ring-blue-400 cursor-pointer"
            >
              {[...eventsToRender]
                .sort((a, b) => new Date(b.startsAt).getTime() - new Date(a.startsAt).getTime())
                .map((event) => (
                  <option key={event.id} value={event.id} className="bg-slate-950 text-slate-100 py-1.5">
                    {formatEventDropdownLabel(event)}
                  </option>
                ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={saveAttendance}
              disabled={isSyncingAttendance}
              className="inline-flex h-10 sm:h-11 flex-1 sm:flex-initial items-center justify-center gap-2 rounded-lg border border-relic-300/70 bg-gradient-to-r from-blue-950 via-blue-700 to-blue-500 px-4 text-sm font-semibold text-white shadow-[0_0_28px_rgba(37,99,235,0.24)] transition hover:border-ether-300 hover:shadow-[0_0_34px_rgba(0,168,255,0.3)] active:scale-95 disabled:opacity-50"
              type="button"
            >
              <Save className="h-4 w-4" />
              Save
            </button>
            <button
              onClick={resetAttendance}
              className="inline-flex h-10 sm:h-11 flex-1 sm:flex-initial items-center justify-center gap-2 rounded-lg border border-slate-600 bg-slate-900 px-3 text-sm font-semibold text-slate-200 transition hover:border-rose-400 hover:text-rose-200 active:scale-95"
              type="button"
            >
              <RefreshCw className="h-4 w-4" />
              Reset
            </button>
          </div>
        </div>
      </div>

      {saveError ? (
        <div className="rounded border border-rose-500/50 bg-rose-950/40 px-4 py-2 text-xs text-rose-300">
          <strong>Save Error:</strong> {saveError}
        </div>
      ) : null}

      {/* Mobile List View */}
      <div className="block md:hidden border border-slate-800 bg-slate-950/60 divide-y divide-slate-800/80">
        <div className="bg-slate-900/90 px-3 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400 flex items-center justify-between gap-2">
          <span>Member (Tap name for details)</span>
          <span className="shrink-0">Status</span>
        </div>
        {displayedRecords.map((record) => {
          const member = guildMembers.find(
            (entry) => entry.id === record.memberId || entry.ign.toLowerCase() === record.memberIgn?.toLowerCase()
          );
          if (!member) return null;
          const rel = reliabilityByMemberId.get(member.id) ?? Math.round(member.attendanceScore ?? 100);
          return (
            <div key={member.id} className="flex items-center justify-between gap-2 px-2.5 py-2 bg-slate-950/60 hover:bg-slate-900/40 min-w-0">
              <button
                type="button"
                onClick={() => setSelectedDetailMemberId(member.id)}
                className="flex flex-col text-left min-w-0 flex-1 overflow-hidden group"
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  <MemberName member={member} className="truncate group-hover:underline text-xs sm:text-sm font-semibold" />
                  <span className="text-[10px] text-blue-400 group-hover:text-blue-300 shrink-0">ℹ️</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 mt-1">
                  <ClassBadge className={member.mainClass} size="text-[10px] px-1.5 py-0.5" iconSize="w-3 h-3" />
                  <span className="text-[10px] text-slate-400 font-medium whitespace-nowrap">
                    Rate: <span className={cx("font-bold", rel >= 90 ? "text-emerald-300" : rel >= 75 ? "text-blue-300" : "text-amber-300")}>{rel}%</span>
                  </span>
                  {record.penaltyCount > 0 ? (
                    <span className="text-[10px] font-bold text-rose-400 whitespace-nowrap">⚠️ {record.penaltyCount}</span>
                  ) : null}
                </div>
              </button>
              <div className="shrink-0">
                <AttendanceStatusSelect
                  id={`attendance-status-mobile-${member.id}`}
                  name={`attendanceStatusMobile_${member.id}`}
                  ariaLabel={`Attendance status for ${member.ign}`}
                  value={attendancePhase === "Before" ? record.beforeStatus : record.duringStatus}
                  onChange={(val) => {
                    if (attendancePhase === "Before") {
                      updateBeforeStatus(member, val as any);
                      return;
                    }
                    updateDuringStatus(member, val as AttendanceStatus);
                  }}
                  options={attendancePhase === "Before" ? attendanceBeforeStatuses : attendanceStatuses}
                />
              </div>
            </div>
          );
        })}
      </div>

      {/* Desktop Table View */}
      <div className="hidden md:block overflow-x-auto border border-slate-800 bg-slate-950/60">
        <table className="w-full min-w-[880px] text-left text-sm">
          <thead className="bg-slate-900 text-xs uppercase tracking-[0.08em] text-slate-500">
            <tr>
              <th className="sticky left-0 top-0 z-20 bg-slate-900 px-3 py-3 shadow-[2px_0_8px_rgba(0,0,0,0.6)] border-r border-slate-800">Member</th>
              <th className="px-3 py-3">Class</th>
              <th className="px-3 py-3">Status</th>
              <th className="px-3 py-3">Reliability (All-Time)</th>
              <th className="px-3 py-3">Strike (Event)</th>
              <th className="px-3 py-3">Reason / Officer Note</th>
            </tr>
          </thead>
          <tbody>
            {displayedRecords.map((record) => {
              const member = guildMembers.find(
                (entry) => entry.id === record.memberId || entry.ign.toLowerCase() === record.memberIgn?.toLowerCase()
              );
              if (!member) return null;
              return (
                <tr key={member.id} className="border-t border-slate-800">
                  <td className="sticky left-0 z-10 bg-slate-950 px-3 py-3 shadow-[2px_0_8px_rgba(0,0,0,0.6)] border-r border-slate-800"><MemberName member={member} /></td>
                  <td className="px-3 py-3"><ClassBadge className={member.mainClass} /></td>
                  <td className="px-3 py-3">
                    <AttendanceStatusSelect
                      id={`attendance-status-desktop-${member.id}`}
                      name={`attendanceStatusDesktop_${member.id}`}
                      ariaLabel={`Attendance status for ${member.ign}`}
                      value={attendancePhase === "Before" ? record.beforeStatus : record.duringStatus}
                      onChange={(val) => {
                        if (attendancePhase === "Before") {
                          updateBeforeStatus(member, val as any);
                          return;
                        }
                        updateDuringStatus(member, val as AttendanceStatus);
                      }}
                      options={attendancePhase === "Before" ? attendanceBeforeStatuses : attendanceStatuses}
                    />
                  </td>
                  <td className="px-3 py-3 text-slate-300">
                    {reliabilityByMemberId.get(member.id) ?? Math.round(member.attendanceScore ?? 100)}%
                  </td>
                  <td className={cx("px-3 py-3", record.penaltyCount > 0 ? "font-semibold text-rose-300" : "text-slate-300")}>
                    {record.penaltyCount > 0 ? `⚠️ ${record.penaltyCount}` : 0}
                  </td>
                  <td className="px-3 py-3">
                    <div className="relative flex items-center">
                      <input
                        id={`attendance-note-${member.id}`}
                        name={`attendanceNote_${member.id}`}
                        aria-label={`Attendance officer note for ${member.ign}`}
                        type="text"
                        autoComplete="off"
                        value={record.note || ""}
                        onChange={(event) => updateNote(member, event.target.value)}
                        onBlur={(event) => void autoSaveNote(member, event.target.value)}
                        placeholder="Add note..."
                        className="w-full min-w-[220px] rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-600 focus:border-blue-400 focus:outline-none"
                      />
                      {savingNoteMemberId === member.id ? (
                        <span className="absolute right-2 text-[10px] font-semibold text-emerald-400 flex items-center gap-0.5">
                          <Check className="h-3 w-3" /> Saved
                        </span>
                      ) : null}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Detail Bottom Sheet for Mobile */}
      {(() => {
        if (!selectedDetailMemberId) return null;
        const detailIndex = selectedEventRecords.findIndex((r) => r.memberId === selectedDetailMemberId);
        if (detailIndex === -1) return null;
        const detailRecord = selectedEventRecords[detailIndex];
        const detailMember = guildMembers.find(
          (m) => m.id === detailRecord.memberId || m.ign.toLowerCase() === detailRecord.memberIgn?.toLowerCase()
        );
        if (!detailMember) return null;
        const rel = reliabilityByMemberId.get(detailMember.id) ?? Math.round(detailMember.attendanceScore ?? 100);

        return (
          <>
            <div
              style={{ margin: 0 }}
              className="fixed inset-0 z-40 m-0 bg-black/80 md:hidden"
              onClick={() => setSelectedDetailMemberId(null)}
              aria-hidden="true"
            />
            <aside style={{ margin: 0 }} className="fixed inset-x-0 bottom-0 z-50 m-0 max-h-[85vh] rounded-t-2xl border-t-2 border-x border-blue-500/40 bg-slate-950 p-4 shadow-2xl overflow-y-auto flex flex-col md:hidden pb-6">
              <div className="mx-auto my-1.5 h-1.5 w-12 rounded-full bg-slate-700 shrink-0" />
              <div className="flex items-center justify-between border-b border-slate-800 pb-3 pt-1">
                <div className="flex items-center gap-2 min-w-0">
                  <MemberName member={detailMember} className="text-base font-bold truncate" />
                  <ClassBadge className={detailMember.mainClass} />
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedDetailMemberId(null)}
                  className="flex h-8 w-8 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-400 hover:text-white transition active:scale-95"
                  title="Close sheet"
                  aria-label="Close sheet"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="space-y-4 pt-3 flex-1 text-xs">
                <div className="grid grid-cols-3 gap-2">
                  <div className="border border-slate-800 bg-slate-900/60 p-2.5 rounded">
                    <div className="text-[10px] uppercase text-slate-400 font-medium">Historical Reliability</div>
                    <div className={cx(
                      "text-base font-bold mt-0.5",
                      rel >= 90 ? "text-emerald-400" : rel >= 75 ? "text-blue-400" : "text-amber-400"
                    )}>
                      {rel}%
                    </div>
                  </div>
                  <div className="border border-slate-800 bg-slate-900/60 p-2.5 rounded">
                    <div className="text-[10px] uppercase text-slate-400 font-medium">Event Strike</div>
                    <div className={cx("text-base font-bold mt-0.5", detailRecord.penaltyCount > 0 ? "text-rose-400" : "text-slate-200")}>
                      {detailRecord.penaltyCount > 0 ? `⚠️ ${detailRecord.penaltyCount} strike` : "0 strikes"}
                      {detailRecord.penalty > 0 ? <span className="text-xs text-rose-300 font-normal ml-1">({detailRecord.penalty} pts)</span> : null}
                    </div>
                  </div>
                  <div className="border border-slate-800 bg-slate-900/60 p-2.5 rounded">
                    <div className="text-[10px] uppercase text-slate-400 font-medium">Role / Build</div>
                    <div className="text-xs font-semibold text-slate-200 mt-0.5 truncate">
                      {detailMember.buildType || getClassRole(detailMember.mainClass)}
                    </div>
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="text-[11px] uppercase font-semibold text-slate-400 tracking-wider">
                    Update Attendance Status ({attendancePhase} Event)
                  </div>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                    {(attendancePhase === "Before" ? attendanceBeforeStatuses : attendanceStatuses).map((status) => {
                      const active = (attendancePhase === "Before" ? detailRecord.beforeStatus : detailRecord.duringStatus) === status;
                      return (
                        <button
                          key={status}
                          type="button"
                          onClick={() => {
                            if (attendancePhase === "Before") {
                              updateBeforeStatus(detailMember, status as any);
                            } else {
                              updateDuringStatus(detailMember, status as AttendanceStatus);
                            }
                          }}
                          className={cx(
                            "h-11 rounded-lg text-xs font-semibold border transition active:scale-95 flex items-center justify-center gap-1.5",
                            active
                              ? (status === "Confirmed" ? "border-emerald-500 bg-emerald-500/20 text-emerald-200 shadow-sm" :
                                 status === "Excused" ? "border-blue-500 bg-blue-500/20 text-blue-200 shadow-sm" :
                                 status === "Late" ? "border-amber-500 bg-amber-500/20 text-amber-200 shadow-sm" :
                                 "border-rose-500 bg-rose-500/20 text-rose-200 shadow-sm")
                              : "border-slate-800 bg-slate-900 text-slate-400 hover:text-white hover:bg-slate-800"
                          )}
                        >
                          {active ? <Check className="h-3.5 w-3.5" /> : null}
                          <span>{status}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <label htmlFor="attendance-detail-note" className="text-[11px] uppercase font-semibold text-slate-400 tracking-wider block">
                      Attendance Notes & War Remarks
                    </label>
                    {savingNoteMemberId === detailMember.id ? (
                      <span className="text-[10px] font-semibold text-emerald-400 flex items-center gap-0.5">
                        <Check className="h-3 w-3" /> Saved
                      </span>
                    ) : null}
                  </div>
                  <textarea
                    id="attendance-detail-note"
                    name="attendanceDetailNote"
                    rows={3}
                    value={detailRecord.note || ""}
                    onChange={(e) => updateNote(detailMember, e.target.value)}
                    onBlur={(e) => void autoSaveNote(detailMember, e.target.value)}
                    placeholder="Absence notice, gear requirements, reason for late/AFK..."
                    className="w-full rounded border border-slate-700 bg-slate-900 p-2.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-blue-400 focus:outline-none"
                  />
                </div>

                <div className="flex items-center justify-between gap-3 pt-3 border-t border-slate-800">
                  <button
                    type="button"
                    onClick={() => {
                      if (detailIndex > 0) {
                        setSelectedDetailMemberId(selectedEventRecords[detailIndex - 1].memberId);
                      }
                    }}
                    disabled={detailIndex <= 0}
                    className="inline-flex h-9 items-center gap-1 rounded border border-slate-700 bg-slate-900 px-3 text-xs text-slate-300 disabled:opacity-30 active:scale-95"
                  >
                    <span>‹ Previous</span>
                  </button>
                  <span className="text-xs text-slate-400 font-medium">
                    {detailIndex + 1} of {selectedEventRecords.length}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      if (detailIndex < selectedEventRecords.length - 1) {
                        setSelectedDetailMemberId(selectedEventRecords[detailIndex + 1].memberId);
                      }
                    }}
                    disabled={detailIndex >= selectedEventRecords.length - 1}
                    className="inline-flex h-9 items-center gap-1 rounded border border-slate-700 bg-slate-900 px-3 text-xs text-slate-300 disabled:opacity-30 active:scale-95"
                  >
                    <span>Next ›</span>
                  </button>
                </div>
              </div>
            </aside>
          </>
        );
      })()}
    </section>
  );
}
