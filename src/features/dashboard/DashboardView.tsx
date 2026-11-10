"use client";

import React, { useMemo, useState } from "react";
import { CalendarDays, ChevronDown, ChevronUp, Trash2 } from "lucide-react";
import type {
  AttendanceRecord,
  ClassBenchmark,
  Event,
  Member,
  RosterRaid,
  WarMode
} from "@/src/types";
import { attendance as initialAttendance } from "@/src/data/mock-data";
import { getReadinessSummary } from "@/src/lib/scoring";
import { trackActivity } from "@/src/lib/telemetry";
import {
  CLASS_DISTRIBUTION_ORDER,
  classBarStyles,
  classNameTextStyles,
  cx,
  formatClassLabel,
  formatEventDate,
  IconButton,
  MemberName,
  StatPill
} from "@/src/features/shared/class-styles";
import { getTacticalPartyRole } from "@/src/features/shared/tactical-helpers";

export interface DashboardViewProps {
  rosters: RosterRaid[];
  guildMembers: Member[];
  classBenchmarks: ClassBenchmark[];
  guildEvents: Event[];
  onDeleteEvent: (eventId: string) => void;
  warMode?: WarMode;
  onWarModeChange?: (mode: WarMode) => void;
  partyNamesMeta?: Record<string, Record<string, string>>;
  attendanceRecords?: AttendanceRecord[];
  attendanceLoadState?: "idle" | "loading" | "loaded" | "error";
  attendanceLoadedEventId?: string | null;
  membersLoadState?: "idle" | "loading" | "live" | "stale_cache" | "error";
  eventsLoadState?: "idle" | "loading" | "live" | "stale_cache" | "error";
}

export function isSubTeamRoster(roster: { id?: string; name?: string }): boolean {
  if (!roster) return false;
  const id = (roster.id || "").toLowerCase().trim();
  const name = (roster.name || "").toLowerCase().trim();
  if (id.includes("elite") || name.includes("elite")) return false;
  return (
    id === "sub" ||
    id === "sub-team" ||
    id === "sub_team" ||
    id.startsWith("sub-") ||
    name === "sub team" ||
    name.startsWith("sub raid") ||
    name === "sub"
  );
}

export function isEliteTeamRoster(roster: { id?: string; name?: string }): boolean {
  if (!roster) return false;
  const id = (roster.id || "").toLowerCase().trim();
  const name = (roster.name || "").toLowerCase().trim();
  if (id.includes("sub") || name.includes("sub")) return false;
  return (
    id === "elite" ||
    id === "elite-team" ||
    id === "elite_team" ||
    name === "elite team" ||
    name === "elite"
  );
}

export function DashboardView({
  rosters,
  guildMembers,
  classBenchmarks,
  guildEvents,
  onDeleteEvent,
  warMode = "GL",
  onWarModeChange,
  partyNamesMeta = {},
  attendanceRecords,
  attendanceLoadState,
  attendanceLoadedEventId,
  membersLoadState,
  eventsLoadState
}: DashboardViewProps) {
  const [isEventsMinimized, setIsEventsMinimized] = useState(false);
  const [showAllEvents, setShowAllEvents] = useState(false);
  const [dashboardTeam, setDashboardTeam] = useState<"Elite" | "Sub">("Elite");
  const [isRosterPreviewMinimized, setIsRosterPreviewMinimized] = useState(false);

  const nextEvent = guildEvents[0];
  const readiness = getReadinessSummary(guildMembers, classBenchmarks);

  // Compute confirmed attendance strictly from live attendance records for nextEvent (B20-F04, DEFECT 3)
  const confirmed = useMemo(() => {
    if (!nextEvent?.id) return "—";

    // 1. Explicit fetch load state tracking (DEFECT 3)
    if (attendanceLoadState !== undefined) {
      if (attendanceLoadState === "idle" || attendanceLoadState === "loading" || attendanceLoadState === "error") {
        return "—";
      }
      // Must match exact nextEvent identity; prevent mismatched roster event attendance
      if (attendanceLoadedEventId !== nextEvent.id) {
        return "—";
      }
      // Successfully loaded empty event shows authoritative 0
      if (!attendanceRecords || attendanceRecords.length === 0) {
        return 0;
      }
      const eventRecords = attendanceRecords.filter((record) => record.eventId === nextEvent.id);
      return eventRecords.filter((record) => record.status === "Confirmed").length;
    }

    // 2. Fallback when explicit load state is not provided
    if (!attendanceRecords) return "—";
    const eventRecords = attendanceRecords.filter((record) => record.eventId === nextEvent.id);
    if (eventRecords.length === 0) return "—";
    return eventRecords.filter((record) => record.status === "Confirmed").length;
  }, [attendanceRecords, nextEvent?.id, attendanceLoadState, attendanceLoadedEventId]);

  const isEliteTab = dashboardTeam === "Elite";
  // Strict Sub-Team resolution: resolve Sub Team strictly through documented identity (B20-F04)
  const targetRoster = isEliteTab
    ? rosters.find(isEliteTeamRoster)
    : rosters.find(isSubTeamRoster);
  const targetParties = targetRoster?.parties.slice(0, isEliteTab ? 12 : 18) ?? [];
  const dashboardSlots = targetParties.flatMap((party) => party.slots);

  const classCounts = guildMembers
    .filter((member) => member.status === "Active")
    .reduce<Record<string, number>>((acc, member) => {
      acc[member.mainClass] = (acc[member.mainClass] ?? 0) + 1;
      return acc;
    }, {});
  const classDistributionRows = CLASS_DISTRIBUTION_ORDER.map((className) => ({
    className,
    count: classCounts[className] ?? 0
  }));

  return (
    <section className="space-y-5">
      <div className="grid gap-2 sm:gap-3 grid-cols-2 sm:grid-cols-3 xl:grid-cols-5">
        <StatPill
          label="Active"
          value={
            readiness.activeCount > 150 ? (
              <span className="text-rose-400 font-bold" title="Exceeds 150 guild cap!">
                {readiness.activeCount}{" "}
                <span className="text-xs text-rose-300 font-normal">(! &gt;150)</span>
              </span>
            ) : (
              readiness.activeCount
            )
          }
        />
        <StatPill label="Elite Ready" value={readiness.eliteReady} />
        <StatPill label="Avg Attendance" value={`${readiness.averageAttendance}%`} />
        <StatPill label="Avg Benchmark" value={`${readiness.averagePerformance}%`} />
        <div className="col-span-2 sm:col-span-1 xl:col-span-1">
          <StatPill label="Confirmed" value={confirmed} />
        </div>
      </div>

      <div className="grid grid-cols-1 min-w-0 gap-5 xl:grid-cols-[1.15fr_0.85fr]">
        <div className="min-w-0 overflow-hidden border border-slate-800 bg-slate-950/60">
          <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-800 px-3 py-2.5 sm:px-4 sm:py-3">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                <h2 className="font-semibold text-slate-100 text-sm sm:text-base whitespace-nowrap">Upcoming Event</h2>
                <span className="rounded bg-blue-500/10 px-1.5 py-0.5 text-[10px] font-bold text-blue-300 border border-blue-400/20 whitespace-nowrap">
                  {guildEvents.length} Scheduled
                </span>
                {eventsLoadState === "stale_cache" && (
                  <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-bold text-amber-300 border border-amber-400/20 whitespace-nowrap" title="Displaying cached events snapshot">
                    Cached
                  </span>
                )}
                {eventsLoadState === "error" && (
                  <span className="rounded bg-rose-500/10 px-1.5 py-0.5 text-[10px] font-bold text-rose-300 border border-rose-400/20 whitespace-nowrap" title="Failed to synchronize events from server">
                    Sync Error
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-xs sm:text-sm text-slate-400 truncate">{nextEvent?.name ?? "No guild event configured"}</p>
            </div>
            <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setIsEventsMinimized((prev) => !prev)}
                aria-expanded={!isEventsMinimized}
                aria-label={isEventsMinimized ? "Expand events list" : "Minimize events list"}
                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900/80 px-2 py-1 text-xs text-slate-300 hover:text-white hover:border-slate-600 transition whitespace-nowrap"
                title={isEventsMinimized ? "Expand events list" : "Minimize events list"}
              >
                {isEventsMinimized ? (
                  <>
                    <ChevronDown className="h-3.5 w-3.5" />
                    <span>Expand</span>
                  </>
                ) : (
                  <>
                    <ChevronUp className="h-3.5 w-3.5" />
                    <span>Minimize</span>
                  </>
                )}
              </button>
              <CalendarDays className="h-4 w-4 sm:h-5 sm:w-5 text-ether-300 shrink-0" />
            </div>
          </div>
          {isEventsMinimized ? (
            <div className="flex items-center justify-between border-b border-slate-800 bg-slate-950/40 px-3 sm:px-4 py-2.5 text-xs text-slate-400">
              <span>{guildEvents.length} scheduled events hidden.</span>
              <button
                type="button"
                onClick={() => setIsEventsMinimized(false)}
                className="text-blue-400 hover:text-blue-300 underline font-medium"
              >
                Show events
              </button>
            </div>
          ) : (
            <div className="border-b border-slate-800 p-2.5 sm:p-4">
              <div className="max-h-64 overflow-y-auto pr-1 space-y-2">
                {[...guildEvents]
                  .sort((a, b) => new Date(a.startsAt).getTime() - new Date(b.startsAt).getTime())
                  .slice(0, showAllEvents ? undefined : 4)
                  .map((eventItem) => (
                    <div
                      key={eventItem.id}
                      className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-2 sm:gap-3 border border-slate-800 bg-slate-900/45 px-2.5 py-2 sm:px-3 text-xs sm:text-sm min-w-0"
                    >
                      <span className="truncate text-slate-200">{eventItem.name}</span>
                      <span className="text-slate-500 whitespace-nowrap text-[11px] sm:text-xs">{formatEventDate(eventItem.startsAt)}</span>
                      <IconButton
                        label="Event deletion disabled (requires backend archival migration)"
                        disabled={true}
                        onClick={() => onDeleteEvent(eventItem.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                      </IconButton>
                    </div>
                  ))}
              </div>
              {guildEvents.length > 4 ? (
                <div className="pt-2 text-center border-t border-slate-800/60 mt-2">
                  <button
                    type="button"
                    onClick={() => setShowAllEvents((prev) => !prev)}
                    className="text-xs font-semibold text-blue-400 hover:text-blue-300 transition"
                  >
                    {showAllEvents
                      ? "Show Less (Next 4)"
                      : `Show More (${guildEvents.length - 4} remaining)`}
                  </button>
                </div>
              ) : null}
            </div>
          )}
          <div className="border-t border-slate-800 p-4">
            {/* Dashboard Roster Overview Header with Team Tabs & War Mode Switcher */}
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
              <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                <h3 className="text-sm font-semibold text-slate-200">
                  {dashboardTeam === "Elite" ? "Elite Roster" : "Sub Roster"} Overview
                </h3>
                {/* Team selector tabs */}
                <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
                  <button
                    type="button"
                    onClick={() => setDashboardTeam("Elite")}
                    className={cx(
                      "rounded-md px-2.5 py-1 text-xs font-semibold transition",
                      dashboardTeam === "Elite"
                        ? "bg-blue-600 text-white shadow-sm"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    Elite (60)
                  </button>
                  <button
                    type="button"
                    onClick={() => setDashboardTeam("Sub")}
                    className={cx(
                      "rounded-md px-2.5 py-1 text-xs font-semibold transition",
                      dashboardTeam === "Sub"
                        ? "bg-blue-600 text-white shadow-sm"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    Sub (90)
                  </button>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {/* War Mode Switcher: GL vs Siege */}
                <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
                  <button
                    type="button"
                    onClick={() => {
                      onWarModeChange?.("GL");
                      trackActivity("SWITCH_WAR_MODE", "GL");
                    }}
                    className={cx(
                      "rounded-md px-2 py-0.5 text-xs font-semibold transition flex items-center gap-1",
                      warMode === "GL"
                        ? "bg-emerald-500/25 text-emerald-300 border border-emerald-500/40"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    GL
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      onWarModeChange?.("WOE");
                      trackActivity("SWITCH_WAR_MODE", "WOE");
                    }}
                    className={cx(
                      "rounded-md px-2 py-0.5 text-xs font-semibold transition flex items-center gap-1",
                      warMode === "WOE"
                        ? "bg-cyan-500/25 text-cyan-200 border border-cyan-400/50"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    Siege
                  </button>
                </div>

                <span className="text-xs text-slate-500 font-mono">
                  {dashboardSlots.filter((slot) => slot.member).length}/{dashboardSlots.length}
                </span>

                {/* Minimize toggle */}
                <button
                  type="button"
                  onClick={() => setIsRosterPreviewMinimized((prev) => !prev)}
                  aria-expanded={!isRosterPreviewMinimized}
                  aria-label={isRosterPreviewMinimized ? "Expand roster overview" : "Minimize roster overview"}
                  className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900/80 px-2 py-1 text-xs text-slate-300 hover:text-white hover:border-slate-600 transition"
                  title={isRosterPreviewMinimized ? "Expand roster overview" : "Minimize roster overview"}
                >
                  {isRosterPreviewMinimized ? (
                    <ChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronUp className="h-3.5 w-3.5" />
                  )}
                </button>
              </div>
            </div>

            {!isRosterPreviewMinimized ? (
              targetParties.length === 0 ? (
                <div className="p-8 text-center border border-slate-800 bg-slate-900/20 text-slate-400 text-sm">
                  {isEliteTab ? "Elite Team roster not configured" : "Sub-Team roster not configured"}
                </div>
              ) : (
                <div className="grid gap-2 grid-cols-1 md:grid-cols-2 max-h-[500px] overflow-y-auto pr-1">
                  {targetParties.map((party) => {
                    const tacticalRole = getTacticalPartyRole(warMode, isEliteTab, party.number);
                    const rawCustomName = partyNamesMeta?.[targetRoster?.name ?? ""]?.[String(party.number)];
                  const isGlLaneName = Boolean(
                    rawCustomName &&
                      /^(sub\s+)?(top|mid|bot|flex|squad|party\s+\d+|woe\s+elite)/i.test(rawCustomName)
                  );
                  const customName = warMode === "WOE" && isGlLaneName ? undefined : rawCustomName;
                  const displayName =
                    customName && customName !== tacticalRole ? customName : (customName || tacticalRole);

                  return (
                    <div key={party.id} className="border border-slate-800 bg-slate-900/45 p-3">
                      <div className="mb-2 flex items-center justify-between text-xs">
                        <span className="font-semibold text-slate-200">{displayName}</span>
                        <span className="text-slate-400 font-mono">STR {party.strength}</span>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {party.slots.map((slot) =>
                          slot.member ? (
                            <span
                              key={slot.id}
                              className={cx(
                                "rounded bg-slate-800 px-2 py-1 text-xs transition",
                                slot.member.hasUltimate
                                  ? "border-l-[3px] border-l-amber-400 bg-amber-950/25 text-amber-200 shadow-sm"
                                  : ""
                              )}
                              title={
                                slot.member.hasUltimate
                                  ? `${slot.member.ign} — Ultimate Unlocked`
                                  : undefined
                              }
                            >
                              <MemberName member={slot.member} />
                            </span>
                          ) : null
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
              )
            ) : null}
          </div>
        </div>

        <div className="min-w-0 space-y-5">
          <div className="min-w-0 overflow-hidden border border-slate-800 bg-slate-950/60">
            <div className="border-b border-slate-800 px-3 py-2.5 sm:px-4 sm:py-3">
              <h2 className="font-semibold text-slate-100 text-sm sm:text-base">Class Distribution</h2>
              <p className="text-xs sm:text-sm text-slate-400">Active roster composition</p>
            </div>
            <div className="space-y-3 p-3 sm:p-4">
              {classDistributionRows.map(({ className, count }) => (
                <div key={className} className="min-w-0">
                  <div className="mb-1 flex items-center justify-between gap-2 text-xs sm:text-sm">
                    <span className={cx("truncate", classNameTextStyles[className])}>
                      {formatClassLabel(className)}
                    </span>
                    <span className="text-slate-400 font-mono shrink-0">{count}</span>
                  </div>
                  <div className="h-2 bg-slate-900">
                    <div
                      className={cx("h-2", classBarStyles[className])}
                      style={{ width: `${Math.min(100, (count / 10) * 100)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
