"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toPng } from "html-to-image";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  CalendarDays,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Crown,
  Eye,
  EyeOff,
  Filter,
  Flame,
  GripVertical,
  Lock,
  Maximize2,
  Minimize2,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  RefreshCw,
  Save,
  Search,
  Shield,
  Sparkles,
  Star,
  Trash2,
  Unlock,
  Users,
  X
} from "lucide-react";
import type {
  AttendanceRecord,
  AttendanceStatus,
  ClassBenchmark,
  ClassName,
  Event,
  Member,
  RosterParty,
  RosterRaid,
  RosterSlot,
  WarMode
} from "@/src/types";
import type { AuthUser } from "@/src/lib/auth";
import { generateRosterPlan, getUnassignedMembers } from "@/src/lib/roster";
import { formatNumber, rankMembersByClass, scoreAllMembers } from "@/src/lib/scoring";
import { trackActivity } from "@/src/lib/telemetry";
import {
  attendanceStorageKey,
  BrandCrest,
  ClassBadge,
  ClassIcon,
  classNameTextHex,
  classNameTextStyles,
  classStyles,
  cx,
  formatClassLabel,
  formatEventDate,
  formatEventDropdownLabel,
  formatRosterRoleLabel,
  getDefaultActiveWarMode,
  getNextMatchDate,
  getStoredValue,
  IconButton,
  MemberName,
  PrimaryButton,
  resolveMemberBuild,
  StatPill,
  toDateTimeLocalString
} from "@/src/features/shared/class-styles";
import {
  TacticalRaidGroup,
  getTacticalRaidGroups,
  getTacticalPartyRole,
  getRosterPartyLabel,
  clearRosterAssignments,
  computePartyMeta,
  renumberRosterParties,
  chunkPreviewParties
} from "@/src/features/shared/tactical-helpers";
import { PreviewPartyColumn } from "./PreviewPartyColumn";
import { RosterSlotCell } from "./RosterSlotCell";
import { MemberDetailModal } from "@/src/features/shared/MemberDetailModal";

export interface RosterViewProps {
  authUser?: AuthUser | null;
  guildMembers: Member[];
  classBenchmarks: ClassBenchmark[];
  guildEvents: Event[];
  rosters: RosterRaid[];
  setRosters: React.Dispatch<React.SetStateAction<RosterRaid[]>>;
  rosterLocked: boolean;
  setRosterLocked: React.Dispatch<React.SetStateAction<boolean>>;
  onSyncFromSupabase?: (targetEventId?: string) => Promise<void>;
  isSyncingRoster?: boolean;
  partyNamesMeta?: Record<string, Record<string, string>>;
  setPartyNamesMeta?: React.Dispatch<React.SetStateAction<Record<string, Record<string, string>>>>;
  warMode?: WarMode;
  setWarMode?: React.Dispatch<React.SetStateAction<WarMode>>;
  raidLeadersByGroup?: Record<string, string>;
  setRaidLeadersByGroup?: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  partyLeadersByPartyId?: Record<string, string>;
  setPartyLeadersByPartyId?: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  setGuildEvents?: React.Dispatch<React.SetStateAction<Event[]>>;
  attendanceRecords?: AttendanceRecord[];
  setAttendanceRecords?: React.Dispatch<React.SetStateAction<AttendanceRecord[]>>;
  loadedRosterMeta?: { eventId: string; rosterId: string | null; revision: number | null } | null;
  onRosterRevisionChange?: React.Dispatch<React.SetStateAction<{ eventId: string; rosterId: string | null; revision: number | null } | null>>;
  setGuildMembers?: React.Dispatch<React.SetStateAction<Member[]>>;
  onUpdateMember?: (updated: Member, options?: { skipApiPersist?: boolean }) => Promise<{ success: boolean; error?: string }> | void;
}
export function RosterView({
  authUser,
  guildMembers,
  classBenchmarks,
  guildEvents,
  rosters,
  setRosters,
  rosterLocked,
  setRosterLocked,
  onSyncFromSupabase,
  isSyncingRoster,
  partyNamesMeta,
  setPartyNamesMeta,
  warMode,
  setWarMode,
  raidLeadersByGroup,
  setRaidLeadersByGroup,
  partyLeadersByPartyId,
  setPartyLeadersByPartyId,
  setGuildEvents,
  attendanceRecords,
  setAttendanceRecords,
  loadedRosterMeta,
  onRosterRevisionChange,
  setGuildMembers,
  onUpdateMember: onUpdateMemberProp
}: RosterViewProps) {
  const [internalWarMode, setInternalWarMode] = useState<WarMode>(() => getDefaultActiveWarMode());
  const currentWarMode = warMode ?? internalWarMode;
  const updateWarMode = setWarMode ?? setInternalWarMode;

  const [isRosterDirty, setIsRosterDirty] = useState(false);
  const [pendingDraft, setPendingDraft] = useState<{
    savedAt: string;
    raids: RosterRaid[];
    partyNamesMeta?: Record<string, Record<string, string>>;
    raidLeaders?: Record<string, string>;
    partyLeaders?: Record<string, string>;
  } | null>(null);

  const selectedEventIdRef = useRef<string>("");
  const rosterMetaRef = useRef<{ eventId: string; rosterId: string | null; revision: number | null } | null>(
    loadedRosterMeta ?? null
  );
  useEffect(() => {
    if (loadedRosterMeta !== undefined) {
      rosterMetaRef.current = loadedRosterMeta;
    }
  }, [loadedRosterMeta]);

  const commitRosterMeta = useCallback(
    (nextMeta: { eventId: string; rosterId: string | null; revision: number | null }) => {
      rosterMetaRef.current = nextMeta;
      onRosterRevisionChange?.(nextMeta);
    },
    [onRosterRevisionChange]
  );

  const resolveExpectedRevision = useCallback(
    async (eventId: string, overrideRevision?: number): Promise<number | undefined> => {
      if (typeof overrideRevision === "number" && Number.isInteger(overrideRevision)) {
        return overrideRevision;
      }
      const meta = rosterMetaRef.current;
      if (meta && meta.eventId === eventId) {
        if (typeof meta.revision === "number") return meta.revision;
        if (meta.rosterId === null) return 0;
      }
      if (eventId) {
        try {
          const curRes = await fetch(`/api/roster/current?eventId=${encodeURIComponent(eventId)}`, {
            cache: "no-store"
          });
          if (curRes.ok) {
            const curData = await curRes.json();
            if (curData?.success) {
              const rev =
                curData.roster && typeof curData.roster.revision === "number"
                  ? curData.roster.revision
                  : null;
              const rId = curData.roster?.id ?? null;
              commitRosterMeta({ eventId, rosterId: rId, revision: rev });
              return rev !== null ? rev : 0;
            }
          }
        } catch {
          // Fall through so /api/roster/save enforces fail-closed OCC if unreachable
        }
      }
      return undefined;
    },
    [commitRosterMeta]
  );

  const [internalPartyNamesMeta, setInternalPartyNamesMeta] = useState<Record<string, Record<string, string>>>({});
  const currentPartyNamesMeta = partyNamesMeta ?? internalPartyNamesMeta;
  const updatePartyNamesMeta = setPartyNamesMeta ?? setInternalPartyNamesMeta;
  const [editingPartyKey, setEditingPartyKey] = useState<string | null>(null);
  const [editingPartyInput, setEditingPartyInput] = useState<string>("");

  const savePartyRename = (raidName: string, partyNumber: number, newName: string) => {
    const trimmed = newName.trim();
    setIsRosterDirty(true);
    updatePartyNamesMeta((prev) => {
      const updated = { ...prev };
      if (!updated[raidName]) updated[raidName] = {};
      if (trimmed) {
        updated[raidName] = { ...updated[raidName], [String(partyNumber)]: trimmed };
      } else {
        const nextRaid = { ...updated[raidName] };
        delete nextRaid[String(partyNumber)];
        updated[raidName] = nextRaid;
      }
      return updated;
    });
    setEditingPartyKey(null);
  };

  const [customGroupNames, setCustomGroupNames] = useState<Record<string, string>>(() => {
    if (typeof window === "undefined") return {};
    try {
      const saved = localStorage.getItem("lunaris:custom-group-names");
      return saved ? JSON.parse(saved) : {};
    } catch {
      return {};
    }
  });
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null);
  const [editingGroupInput, setEditingGroupInput] = useState<string>("");

  const saveGroupName = (groupId: string, newName: string) => {
    const trimmed = newName.trim();
    setCustomGroupNames((prev) => {
      const next = { ...prev };
      if (trimmed) {
        next[groupId] = trimmed;
      } else {
        delete next[groupId];
      }
      try {
        localStorage.setItem("lunaris:custom-group-names", JSON.stringify(next));
      } catch {}
      return next;
    });
    setEditingGroupId(null);
  };

  // --- Real-time Multi-Officer Presence & Activity Toast Collaboration ---
  const currentOfficerName = authUser?.ign || authUser?.username || "Officer";
  const [activeOfficers, setActiveOfficers] = useState<Array<{ ign: string; avatar?: string }>>([]);
  const [activityToasts, setActivityToasts] = useState<
    Array<{ id: number | string; actor: string; action: string; details: string; timeAgo: string }>
  >([]);
  const lastActivityTimeRef = useRef<string>(new Date().toISOString());
  const lastActivityIdRef = useRef<string | null>(null);
  const [isExporting, setIsExporting] = useState(false);
  const isExportingRef = useRef(false);
  const isPollingRef = useRef(false);

  // Presence Heartbeat Loop (every 12 seconds; paused while tab is hidden)
  useEffect(() => {
    let isMounted = true;
    const updateActiveOfficersIfChanged = (incoming: Array<{ ign: string; avatar?: string }>) => {
      setActiveOfficers((prev) => {
        const prevSig = prev.map((o) => `${o.ign}:${o.avatar || ""}`).join("|");
        const nextSig = incoming.map((o) => `${o.ign}:${o.avatar || ""}`).join("|");
        return prevSig === nextSig ? prev : incoming;
      });
    };

    const sendHeartbeat = async () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      try {
        const postRes = await fetch("/api/roster/presence", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ign: currentOfficerName })
        });
        if (!postRes.ok) return;
        const postData = await postRes.json().catch(() => null);
        if (isMounted && postData?.success && Array.isArray(postData.activeOfficers)) {
          updateActiveOfficersIfChanged(postData.activeOfficers);
          return;
        }
        const res = await fetch("/api/roster/presence");
        if (!res.ok) return;
        const data = await res.json();
        if (isMounted && data.success && Array.isArray(data.activeOfficers)) {
          updateActiveOfficersIfChanged(data.activeOfficers);
        }
      } catch (err) {
        console.warn("Presence heartbeat error:", err);
      }
    };

    const handleVisibilityChange = () => {
      if (typeof document !== "undefined" && document.visibilityState === "visible") {
        void sendHeartbeat();
      }
    };

    sendHeartbeat();
    const intervalId = setInterval(sendHeartbeat, 20000);
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", handleVisibilityChange);
    }
    return () => {
      isMounted = false;
      clearInterval(intervalId);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", handleVisibilityChange);
      }
    };
  }, [currentOfficerName]);

  // Activity Polling Loop for Live Action Toasts (every 3.5 seconds; paused while tab is hidden)
  useEffect(() => {
    let isMounted = true;
    const pollActivity = async () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      if (isPollingRef.current) return;
      isPollingRef.current = true;
      try {
        let maxBatches = 5;
        while (isMounted && maxBatches > 0) {
          maxBatches--;
          const params = new URLSearchParams();
          params.set("since", lastActivityTimeRef.current);
          if (lastActivityIdRef.current) {
            params.set("sinceId", lastActivityIdRef.current);
          }
          const res = await fetch(`/api/roster/activity?${params.toString()}`);
          if (!res.ok) {
            break;
          }
          const data = await res.json();
          if (!isMounted || !data.success || !Array.isArray(data.activities) || data.activities.length === 0) {
            break;
          }

          const newActivities = [...data.activities];
          // B19-F06: Deterministic composite tie-break sort (created_at ASC, id ASC)
          newActivities.sort(
            (a: any, b: any) =>
              new Date(a.created_at).getTime() - new Date(b.created_at).getTime() ||
              String(a.id).localeCompare(String(b.id))
          );

          const latest = newActivities[newActivities.length - 1];
          lastActivityTimeRef.current = latest.created_at;
          lastActivityIdRef.current = String(latest.id);

          // Only display toasts from other officers
          const externalActivities = newActivities.filter(
            (act: any) => act.actor.toLowerCase() !== currentOfficerName.toLowerCase()
          );

          if (externalActivities.length > 0) {
            setActivityToasts((prev) => {
              const existingIds = new Set(prev.map((t) => String(t.id)));
              const uniqueNew = externalActivities
                .filter((act: any) => !existingIds.has(String(act.id)))
                .map((act: any) => ({
                  id: act.id,
                  actor: act.actor,
                  action: act.action,
                  details: act.details,
                  timeAgo: "Just now"
                }));
              return [...uniqueNew, ...prev].slice(0, 5);
            });
          }

          // If less than full batch of 50, backlog is drained
          if (data.activities.length < 50) {
            break;
          }
        }
      } catch (err) {
        console.warn("Activity polling error:", err);
      } finally {
        isPollingRef.current = false;
      }
    };

    const handleActivityVisibility = () => {
      if (typeof document !== "undefined" && document.visibilityState === "visible") {
        void pollActivity();
      }
    };

    const intervalId = setInterval(pollActivity, 10000);
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", handleActivityVisibility);
    }
    return () => {
      isMounted = false;
      clearInterval(intervalId);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", handleActivityVisibility);
      }
    };
  }, [currentOfficerName]);

  // Toast Auto-Dismiss (4.5s)
  useEffect(() => {
    if (activityToasts.length === 0) return;
    const timer = setTimeout(() => {
      setActivityToasts((prev) => prev.slice(0, -1));
    }, 4500);
    return () => clearTimeout(timer);
  }, [activityToasts]);

  // Real-time Action Logger (Optimistic Instant Local Feedback + Remote Broadcast)
  const logRosterAction = useCallback(
    async (
      action: "REMOVE" | "ASSIGN" | "SWAP" | "SAVE" | "MOVE",
      memberName?: string,
      partyName?: string,
      details?: string,
      committedRevision?: number
    ) => {
      const text = details || `${currentOfficerName} performed ${action}`;

      // 1. Immediately display toast on current officer's screen (optimistic UI)
      setActivityToasts((prev) => [
        {
          id: `local-${Date.now()}-${Math.random()}`,
          actor: currentOfficerName,
          action,
          details: text,
          timeAgo: "Just now"
        },
        ...prev
      ].slice(0, 5));

      // 2. Broadcast to other officers via database only on server-confirmed SAVE (B19-F10)
      if (action === "SAVE") {
        try {
          await fetch("/api/roster/activity", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              actor: currentOfficerName,
              action,
              memberName,
              partyName,
              details: text,
              eventId: selectedEventIdRef.current || undefined,
              ...(typeof committedRevision === "number" ? { revision: committedRevision } : {})
            })
          });
        } catch (err) {
          console.warn("Failed to log roster activity:", err);
        }
      }
    },
    [currentOfficerName]
  );

  const [internalRaidLeaders, setInternalRaidLeaders] = useState<Record<string, string>>(() => {
    if (typeof window === "undefined") return {};
    try {
      const active = localStorage.getItem("lunaris:raid-leaders:active");
      return active ? JSON.parse(active) : {};
    } catch {
      return {};
    }
  });
  const currentRaidLeaders = raidLeadersByGroup ?? internalRaidLeaders;
  const updateRaidLeaders = setRaidLeadersByGroup ?? setInternalRaidLeaders;

  const [internalPartyLeaders, setInternalPartyLeaders] = useState<Record<string, string>>({});
  const currentPartyLeaders = partyLeadersByPartyId ?? internalPartyLeaders;
  const updatePartyLeaders = setPartyLeadersByPartyId ?? setInternalPartyLeaders;

  const [dragged, setDragged] = useState<{ raidId: string; partyId: string; slotId: string } | null>(null);
  const [dragTarget, setDragTarget] = useState<{ raidId: string; partyId: string; slotId: string } | null>(null);
  const [draggedBenchMember, setDraggedBenchMember] = useState<Member | null>(null);
  const [draggedParty, setDraggedParty] = useState<{ raidId: string; partyId: string } | null>(null);
  const [partyDragTarget, setPartyDragTarget] = useState<{ raidId: string; partyId: string } | null>(null);
  const [focusedSlot, setFocusedSlot] = useState<{ raidId: string; partyId: string; slotId: string } | null>(null);
  const [rosterSearch, setRosterSearch] = useState("");
  const [benchSearch, setBenchSearch] = useState("");
  const [isSidebarOpen, setIsSidebarOpen] = useState<boolean>(false);
  const [isSavingRoster, setIsSavingRoster] = useState(false);
  const [rosterSaveSuccess, setRosterSaveSuccess] = useState(false);
  const [rosterFeedback, setRosterFeedback] = useState<{
    type: "success" | "error";
    message: string;
    conflictServerRevision?: number;
    targetRaid?: "Elite Team" | "Sub Team";
  } | null>(null);
  const [showScheduleModal, setShowScheduleModal] = useState(false);
  const [scheduleModalError, setScheduleModalError] = useState<string | null>(null);
  const [detailMember, setDetailMember] = useState<Member | null>(null);
  const [rightSidebarTab, setRightSidebarTab] = useState<"bench" | "flagged" | "ult">("bench");
  const [isCompactSlots, setIsCompactSlots] = useState<boolean>(true);
  const [showSlotBuilds, setShowSlotBuilds] = useState<boolean>(false);
  const [isSyncingFromSheet, setIsSyncingFromSheet] = useState<boolean>(false);
  const [teamViewFilter, setTeamViewFilter] = useState<"all" | "elite" | "sub">("all");
  const [rosterZoom, setRosterZoom] = useState<number>(100);
  const [isFitZoom, setIsFitZoom] = useState<boolean>(true);
  const [fitZoom, setFitZoom] = useState<number>(100);
  const boardViewportRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const savedTeam = localStorage.getItem("lunaris.roster.teamFilter.v2");
      if (savedTeam === "all" || savedTeam === "elite" || savedTeam === "sub") {
        setTeamViewFilter(savedTeam);
      }
      const savedFit = localStorage.getItem("lunaris.roster.fitZoom.v2");
      if (savedFit === "false") {
        setIsFitZoom(false);
      }
      const savedZoom = Number(localStorage.getItem("lunaris.roster.zoom.v2"));
      if (!Number.isNaN(savedZoom) && savedZoom >= 50 && savedZoom <= 125) {
        setRosterZoom(Math.round(savedZoom));
      }
      const savedShowBuilds = localStorage.getItem("lunaris.roster.showBuilds.v1");
      if (savedShowBuilds === "true") {
        setShowSlotBuilds(true);
      }
    } catch {}
  }, []);

  const naturalBoardWidth = useMemo(() => {
    if (teamViewFilter === "all") {
      return currentWarMode === "WOE" ? 1784 : 1976;
    }
    if (teamViewFilter === "elite") {
      return currentWarMode === "WOE" ? 1308 : 984;
    }
    return 1308;
  }, [teamViewFilter, currentWarMode]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const el = boardViewportRef.current;
    if (!el) return;

    const recomputeFit = () => {
      const vw = el.clientWidth || window.innerWidth;
      if (vw < 1024) {
        setFitZoom(100);
        return;
      }
      const nextFit = Math.max(50, Math.min(100, Math.floor(((vw - 8) / naturalBoardWidth) * 100)));
      setFitZoom(nextFit);
    };

    recomputeFit();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(recomputeFit);
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", recomputeFit);
    return () => window.removeEventListener("resize", recomputeFit);
  }, [naturalBoardWidth, isSidebarOpen]);

  const effectiveZoom = isFitZoom ? fitZoom : rosterZoom;

  const handleChangeTeamFilter = useCallback((nextFilter: "all" | "elite" | "sub") => {
    setTeamViewFilter(nextFilter);
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem("lunaris.roster.teamFilter.v2", nextFilter);
      } catch {}
    }
  }, []);

  const handleEnableFitZoom = useCallback(() => {
    setIsFitZoom(true);
    if (typeof window !== "undefined") {
      try {
        localStorage.setItem("lunaris.roster.fitZoom.v2", "true");
      } catch {}
    }
  }, []);

  const handleToggleSlotBuilds = useCallback(() => {
    setShowSlotBuilds((prev) => {
      const next = !prev;
      if (typeof window !== "undefined") {
        try {
          localStorage.setItem("lunaris.roster.showBuilds.v1", String(next));
        } catch {}
      }
      return next;
    });
  }, []);

  const handleSyncFromGoogleSheet = useCallback(async () => {
    if (isSyncingFromSheet) return;
    setIsSyncingFromSheet(true);
    try {
      const triggerRes = await fetch("/api/admin/roster/export-sheets", {
        method: "POST",
        headers: { "Content-Type": "application/json" }
      });
      const triggerData = await triggerRes.json().catch(() => ({}));
      if (!triggerRes.ok || !triggerData?.success) {
        throw new Error(triggerData?.error || "Failed to request Google Sheets sync.");
      }
      const requestedAt = typeof triggerData.requestedAt === "string" ? triggerData.requestedAt : "";
      let finished = false;
      for (let attempt = 0; attempt < 15; attempt++) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const pollRes = await fetch("/api/admin/roster/export-sheets", { cache: "no-store" });
        if (!pollRes.ok) continue;
        const pollData = await pollRes.json().catch(() => null);
        const st = pollData?.syncState;
        if (st && st.status === "completed" && (!requestedAt || !st.completedAt || st.completedAt >= requestedAt)) {
          finished = true;
          break;
        }
        if (st && st.status === "error") {
          throw new Error(st?.result?.error || "Google Sheets sync reported an error.");
        }
      }
      setIsRosterDirty(false);
      await onSyncFromSupabase?.(selectedEventIdRef.current || undefined);
      setRosterFeedback({
        type: "success",
        message: finished
          ? "Mirrored latest lineup from Google Sheets."
          : "Sync queued — reloaded latest roster snapshot."
      });
      setTimeout(() => setRosterFeedback((f) => (f?.type === "success" ? null : f)), 4000);
    } catch (err: any) {
      setRosterFeedback({
        type: "error",
        message: err?.message || "Failed to sync lineup from Google Sheets."
      });
    } finally {
      setIsSyncingFromSheet(false);
    }
  }, [isSyncingFromSheet, onSyncFromSupabase]);

  const handleChangeRosterZoom = useCallback(
    (nextZoomOrDelta: number, isAbsolute = false) => {
      setIsFitZoom(false);
      setRosterZoom((prev) => {
        const base = isFitZoom ? fitZoom : prev;
        const raw = isAbsolute ? nextZoomOrDelta : base + nextZoomOrDelta;
        const clamped = Math.max(50, Math.min(125, Math.round(raw)));
        if (typeof window !== "undefined") {
          try {
            localStorage.setItem("lunaris.roster.fitZoom.v2", "false");
            localStorage.setItem("lunaris.roster.zoom.v2", String(clamped));
          } catch {}
        }
        return clamped;
      });
    },
    [isFitZoom, fitZoom]
  );

  const handleToggleGlobalLock = () => {
    if (rosterLocked) {
      setRosterLocked(false);
      setRosters((current) =>
        current.map((raid) => ({
          ...raid,
          parties: raid.parties.map((party) => ({
            ...party,
            slots: party.slots.map((slot) => ({ ...slot, locked: false }))
          }))
        }))
      );
    } else {
      setRosterLocked(true);
      setRosters((current) =>
        current.map((raid) => ({
          ...raid,
          parties: raid.parties.map((party) => ({
            ...party,
            slots: party.slots.map((slot) => ({ ...slot, locked: true }))
          }))
        }))
      );
    }
  };

  const [showAllEvents, setShowAllEvents] = useState(false);
  const [nextGlDate, setNextGlDate] = useState(() => {
    return toDateTimeLocalString(getNextMatchDate(currentWarMode));
  });
  const [nextGlName, setNextGlName] = useState(() => {
    const nextDate = getNextMatchDate(currentWarMode);
    const formattedDay = formatEventDate(nextDate.toISOString());
    return currentWarMode === "WOE" ? `Siege (${formattedDay})` : `Guild League Match 1 (${formattedDay})`;
  });

  const availableRosterEvents = useMemo(() => {
    const filtered = guildEvents.filter((event) => {
      const isWoe =
        event.type === "WoE" ||
        event.type === "Emperium Overrun" ||
        (event.name || "").toLowerCase().includes("siege") ||
        (event.name || "").toLowerCase().includes("woe");
      return currentWarMode === "WOE" ? isWoe : !isWoe;
    });

    const sorted = [...filtered].sort(
      (a, b) =>
        new Date(a.startsAt).getTime() - new Date(b.startsAt).getTime() ||
        (a.name || "").localeCompare(b.name || "")
    );
    if (showAllEvents || sorted.length <= 5) {
      return sorted.length > 0 ? sorted : guildEvents;
    }

    const now = Date.now();
    // Active schedule window: last 14 days through next 21 days
    const pastLimit = now - 14 * 24 * 3600 * 1000;
    const futureLimit = now + 21 * 24 * 3600 * 1000;

    const windowed = sorted.filter((e) => {
      const t = new Date(e.startsAt).getTime();
      return !isNaN(t) && t >= pastLimit && t <= futureLimit;
    });

    if (windowed.length >= 2) {
      return windowed;
    }

    // Fallback: keep last 2 past matches and first 3 upcoming matches
    const past = sorted.filter((e) => new Date(e.startsAt).getTime() < now - 4 * 3600 * 1000);
    const upcoming = sorted.filter((e) => new Date(e.startsAt).getTime() >= now - 4 * 3600 * 1000);
    const sliced = [...past.slice(-2), ...upcoming.slice(0, 3)];
    return sliced.length > 0 ? sliced : sorted.slice(-5);
  }, [guildEvents, currentWarMode, showAllEvents]);

  const getActiveOrUpcomingEventId = (events: Event[]): string => {
    if (events.length === 0) return "";
    const now = Date.now();
    // 1. Live/active match: starts between now - 4h and now + 2h
    const live = events.find((e) => {
      const t = new Date(e.startsAt).getTime();
      return !isNaN(t) && t >= now - 4 * 3600 * 1000 && t <= now + 2 * 3600 * 1000;
    });
    if (live) return live.id;

    // 2. Nearest upcoming match in the future
    const upcoming = events.find((e) => {
      const t = new Date(e.startsAt).getTime();
      return !isNaN(t) && t > now + 2 * 3600 * 1000;
    });
    if (upcoming) return upcoming.id;

    // 3. Fallback: most recent match
    return events[events.length - 1]?.id ?? events[0]?.id ?? "";
  };

  const [selectedEventId, setSelectedEventId] = useState<string>(() => {
    return getActiveOrUpcomingEventId(availableRosterEvents) || availableRosterEvents[0]?.id || guildEvents[0]?.id || "";
  });
  selectedEventIdRef.current = selectedEventId;

  const lastRequestedSyncEventRef = useRef<string | null>(null);
  const getDraftStorageKey = useCallback(
    (evId: string) =>
      evId ? `lunaris:roster-draft:${authUser?.id || authUser?.ign || "officer"}:${evId}` : "",
    [authUser?.id, authUser?.ign]
  );

  // Check for an unsaved local draft whenever selectedEventId changes (and not currently dirty)
  useEffect(() => {
    if (typeof window === "undefined" || !selectedEventId || isRosterDirty) return;
    const key = getDraftStorageKey(selectedEventId);
    if (!key) return;
    try {
      const raw = localStorage.getItem(key);
      if (!raw) {
        setPendingDraft(null);
        return;
      }
      const parsed = JSON.parse(raw);
      if (parsed && Array.isArray(parsed.raids) && parsed.raids.length > 0) {
        setPendingDraft(parsed);
      } else {
        setPendingDraft(null);
      }
    } catch {
      setPendingDraft(null);
    }
  }, [selectedEventId, getDraftStorageKey, isRosterDirty]);

  // Auto-persist unsaved draft to localStorage whenever officer edits lineup
  useEffect(() => {
    if (typeof window === "undefined" || !isRosterDirty || !selectedEventId) return;
    const key = getDraftStorageKey(selectedEventId);
    if (!key) return;
    try {
      localStorage.setItem(
        key,
        JSON.stringify({
          savedAt: new Date().toISOString(),
          raids: rosters,
          partyNamesMeta: currentPartyNamesMeta,
          raidLeaders: currentRaidLeaders,
          partyLeaders: currentPartyLeaders
        })
      );
    } catch {
      // Ignore storage quota errors
    }
  }, [
    isRosterDirty,
    selectedEventId,
    rosters,
    currentPartyNamesMeta,
    currentRaidLeaders,
    currentPartyLeaders,
    getDraftStorageKey
  ]);

  // Warn before accidental browser refresh/close when unsaved lineup edits exist
  useEffect(() => {
    if (typeof window === "undefined" || !isRosterDirty) return;
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [isRosterDirty]);

  // Ensure selectedEventId and loadedRosterMeta stay aligned if initial load fetched a different event
  useEffect(() => {
    if (
      !onSyncFromSupabase ||
      !selectedEventId ||
      isRosterDirty ||
      isSyncingRoster ||
      !loadedRosterMeta ||
      loadedRosterMeta.eventId === selectedEventId ||
      lastRequestedSyncEventRef.current === selectedEventId
    ) {
      return;
    }
    lastRequestedSyncEventRef.current = selectedEventId;
    void onSyncFromSupabase(selectedEventId);
  }, [selectedEventId, loadedRosterMeta, isRosterDirty, isSyncingRoster, onSyncFromSupabase]);

  const handleRestoreDraft = () => {
    if (!pendingDraft) return;
    setRosters(pendingDraft.raids);
    if (pendingDraft.partyNamesMeta) {
      updatePartyNamesMeta(pendingDraft.partyNamesMeta);
    }
    if (pendingDraft.raidLeaders) {
      updateRaidLeaders(pendingDraft.raidLeaders);
    }
    if (pendingDraft.partyLeaders) {
      updatePartyLeaders(pendingDraft.partyLeaders);
    }
    setPendingDraft(null);
    setIsRosterDirty(true);
    setRosterFeedback({
      type: "success",
      message: "Restored unsaved local lineup draft. Click Save Lineup when ready."
    });
  };

  const handleDiscardDraft = () => {
    if (typeof window !== "undefined" && selectedEventId) {
      const key = getDraftStorageKey(selectedEventId);
      if (key) {
        try {
          localStorage.removeItem(key);
        } catch {}
      }
    }
    setPendingDraft(null);
  };
  const [showRosterPreview, setShowRosterPreview] = useState(false);

  useEffect(() => {
    const anyModalOpen = Boolean(showScheduleModal || showRosterPreview);
    if (!anyModalOpen || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [showScheduleModal, showRosterPreview]);
  const [isToolbarCollapsed, setIsToolbarCollapsed] = useState(() => (typeof window !== "undefined" ? window.innerWidth < 768 : false));
  const activeMembers = guildMembers.filter((member) => member.status === "Active");
  const unassigned = getUnassignedMembers(rosters, guildMembers);
  const previewEliteRef = useRef<HTMLDivElement | null>(null);
  const previewSub1Ref = useRef<HTMLDivElement | null>(null);
  const previewAllRef = useRef<HTMLDivElement | null>(null);
  const raidLeaderSaveTimerRef = useRef<NodeJS.Timeout | null>(null);
  const lastRosterUpdatedAtRef = useRef<string | null>(null);
  const recommendationByMemberId = useMemo(() => {
    const mainIds = new Set<string>();
    (Object.keys(classStyles) as ClassName[]).forEach((className) => {
      rankMembersByClass(guildMembers, classBenchmarks, className)
        .slice(0, 8)
        .forEach((entry) => mainIds.add(entry.member.id));
    });
    const map = new Map<string, "Main" | "Sub">();
    guildMembers.forEach((member) => {
      map.set(member.id, mainIds.has(member.id) ? "Main" : "Sub");
    });
    return map;
  }, [guildMembers, classBenchmarks]);

  useEffect(() => {
    if (availableRosterEvents.length === 0) return;
    const now = Date.now();
    const currentSelected = availableRosterEvents.find((e) => e.id === selectedEventId);
    const bestId = getActiveOrUpcomingEventId(availableRosterEvents);

    // If no selection or selected event not in active mode's events:
    if (!currentSelected) {
      if (bestId) setSelectedEventId(bestId);
      return;
    }

    // If current selection is an expired past event (> 24h past) while an active or upcoming event exists:
    const selectedTime = new Date(currentSelected.startsAt).getTime();
    if (selectedTime < now - 24 * 3600 * 1000) {
      const activeOrUpcoming = availableRosterEvents.find(
        (e) => new Date(e.startsAt).getTime() >= now - 4 * 3600 * 1000
      );
      if (activeOrUpcoming && activeOrUpcoming.id !== selectedEventId) {
        setSelectedEventId(activeOrUpcoming.id);
      }
    }
  }, [selectedEventId, availableRosterEvents, currentWarMode]);

  const selectedRosterEvent = guildEvents.find((event) => event.id === selectedEventId);
  const previewEventTitle = selectedRosterEvent
    ? `${formatEventDate(selectedRosterEvent.startsAt)} - ${selectedRosterEvent.name.toUpperCase()}`
    : `${formatEventDate(new Date().toISOString())} - ${currentWarMode === "WOE" ? "SIEGE" : "GUILD LEAGUE"}`;

  const handleWarModeChange = (mode: WarMode) => {
    updateWarMode(mode);
    const matchingEvents = guildEvents.filter((event) => {
      const isWoe =
        event.type === "WoE" ||
        event.type === "Emperium Overrun" ||
        (event.name || "").toLowerCase().includes("siege") ||
        (event.name || "").toLowerCase().includes("woe");
      return mode === "WOE" ? isWoe : !isWoe;
    });
    if (matchingEvents.length > 0) {
      const nextId = getActiveOrUpcomingEventId(matchingEvents) || matchingEvents[0].id;
      if (nextId !== selectedEventId) {
        setIsRosterDirty(false);
        setRosterFeedback(null);
        setSelectedEventId(nextId);
        lastRequestedSyncEventRef.current = nextId;
        void onSyncFromSupabase?.(nextId);
      }
    }
  };

  const handleOpenScheduleModal = () => {
    const nextDate = getNextMatchDate(currentWarMode);
    setNextGlDate(toDateTimeLocalString(nextDate));
    const formattedDay = formatEventDate(nextDate.toISOString());
    setNextGlName(
      currentWarMode === "WOE"
        ? `Siege (${formattedDay})`
        : `Guild League Match 1 (${formattedDay})`
    );
    setScheduleModalError(null);
    setShowScheduleModal(true);
  };

  const handleEventSelection = (eventId: string) => {
    const isChanged = eventId !== selectedEventId;
    if (isChanged) {
      setIsRosterDirty(false);
      setRosterFeedback(null);
    }
    setSelectedEventId(eventId);
    if (isChanged && eventId) {
      lastRequestedSyncEventRef.current = eventId;
      void onSyncFromSupabase?.(eventId);
    }
    const ev = guildEvents.find((e) => e.id === eventId);
    if (!ev) return;
    const nameLower = (ev.name || "").toLowerCase();
    const typeLower = (ev.type || "").toLowerCase();
    const date = new Date(ev.startsAt || Date.now());
    const dayOfWeek = date.getUTCDay();

    if (
      nameLower.includes("woe") ||
      nameLower.includes("siege") ||
      nameLower.includes("emperium") ||
      typeLower.includes("emperium") ||
      dayOfWeek === 0
    ) {
      updateWarMode("WOE");
    } else if (
      nameLower.includes("guild league") ||
      nameLower.includes("gl") ||
      dayOfWeek === 2 ||
      dayOfWeek === 4
    ) {
      updateWarMode("GL");
    }
  };

  useEffect(() => {
    if (!selectedEventId || typeof window === "undefined") return;
    try {
      const saved = localStorage.getItem(`lunaris:raid-leaders:${selectedEventId}`);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed === "object" && Object.keys(parsed).length > 0) {
          updateRaidLeaders(parsed);
        }
      }
    } catch {}
  }, [selectedEventId]);

  const handleSelectRaidLeader = (groupId: string, memberId: string) => {
    const next = { ...(raidLeadersByGroup ?? {}), ...currentRaidLeaders, [groupId]: memberId };
    setIsRosterDirty(true);
    updateRaidLeaders(next);
    if (typeof setRaidLeadersByGroup === "function") {
      setRaidLeadersByGroup(next);
    }
    if (typeof window !== "undefined") {
      try {
        if (selectedEventId) {
          localStorage.setItem(`lunaris:raid-leaders:${selectedEventId}`, JSON.stringify(next));
        }
        localStorage.setItem("lunaris:raid-leaders:active", JSON.stringify(next));
      } catch {}
    }
    if (raidLeaderSaveTimerRef.current) {
      clearTimeout(raidLeaderSaveTimerRef.current);
    }
    raidLeaderSaveTimerRef.current = setTimeout(async () => {
      if (!selectedEventId) return;
      try {
        const expectedRevision = await resolveExpectedRevision(selectedEventId);
        const res = await fetch("/api/roster/save", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            eventId: selectedEventId,
            eventName: selectedRosterEvent?.name,
            startsAt: selectedRosterEvent?.startsAt,
            raids: rosters,
            partyNamesMeta: currentPartyNamesMeta,
            warMode: currentWarMode,
            raidLeaders: next,
            partyLeaders: currentPartyLeaders,
            expectedRevision,
            expectedUpdatedAt: lastRosterUpdatedAtRef.current || undefined
          })
        });
        const data = await res.json();
        if (data?.success) {
          if (data.updatedAt) {
            lastRosterUpdatedAtRef.current = data.updatedAt;
          }
          commitRosterMeta({
            eventId: data.eventId || selectedEventId,
            rosterId: data.rosterId ?? rosterMetaRef.current?.rosterId ?? null,
            revision:
              typeof data.revision === "number"
                ? data.revision
                : (rosterMetaRef.current?.revision ?? 1)
          });
        }
      } catch (err) {
        console.error("Auto-saving raid leader failed:", err);
      }
    }, 1000);
  };

  const attendanceByMemberId = useMemo(() => {
    const map = new Map<string, { status: "Confirmed" | "Absent" | "Undecided"; rawStatus?: string; note?: string }>();
    const recs =
      attendanceRecords && attendanceRecords.length > 0
        ? attendanceRecords
        : (() => {
            if (typeof window === "undefined") return [];
            const raw = getStoredValue(attendanceStorageKey);
            if (!raw) return [];
            try {
              return JSON.parse(raw) as AttendanceRecord[];
            } catch {
              return [];
            }
          })();

    recs
      .filter((r) => r.eventId === selectedEventId)
      .forEach((r) => {
        const s = r.duringStatus ?? r.status ?? r.beforeStatus;
        let cat: "Confirmed" | "Absent" | "Undecided" = "Confirmed";
        if (s === "Excused" || s === "No Show" || s === "AFK" || r.beforeStatus === "Excused") {
          cat = "Absent";
        } else if (s === "Undecided" || r.beforeStatus === "Undecided" || r.duringStatus === "Undecided") {
          cat = "Undecided";
        } else if (s === "Confirmed" || s === "Late" || r.beforeStatus === "Confirmed") {
          cat = "Confirmed";
        }
        map.set(r.memberId, { status: cat, rawStatus: s ?? undefined, note: r.note });
      });

    return map;
  }, [attendanceRecords, selectedEventId]);

  const getMemberAttendance = (memberId: string) => {
    return attendanceByMemberId.get(memberId) ?? { status: "Confirmed" as const };
  };

  const handleUpdateMemberFromModal = async (
    updated: Member,
    options?: { skipApiPersist?: boolean }
  ) => {
    if (onUpdateMemberProp) {
      const res = await onUpdateMemberProp(updated, options);
      if (res && !res.success) return res;
    } else if (!options?.skipApiPersist) {
      try {
        const res = await fetch("/api/admin/member/update", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            memberId: updated.id,
            ign: updated.ign,
            mainClass: updated.mainClass,
            buildType: updated.buildType
          })
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
          return { success: false, error: data.error || `HTTP ${res.status} error` };
        }
      } catch (err: any) {
        return { success: false, error: err?.message || "Network error" };
      }
    }

    setDetailMember(updated);
    if (setGuildMembers) {
      setGuildMembers((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
    }
    setRosters((current) =>
      current.map((raid) => ({
        ...raid,
        parties: raid.parties.map((party) => ({
          ...party,
          slots: party.slots.map((slot) =>
            slot.member && slot.member.id === updated.id
              ? { ...slot, member: { ...slot.member, ...updated } }
              : slot
          )
        }))
      }))
    );
    return { success: true };
  };

  const handleUpdateAttendanceFromModal = async (status: AttendanceStatus | "Undecided") => {
    if (!detailMember || !selectedEventId) return;
    const recs =
      attendanceRecords && attendanceRecords.length > 0
        ? [...attendanceRecords]
        : (() => {
            if (typeof window === "undefined") return [];
            const raw = getStoredValue(attendanceStorageKey);
            if (!raw) return [];
            try {
              return JSON.parse(raw) as AttendanceRecord[];
            } catch {
              return [];
            }
          })();

    const idx = recs.findIndex((r) => r.eventId === selectedEventId && r.memberId === detailMember.id);
    const existingRecordedAt = idx >= 0 ? recs[idx].recordedAt : null;
    const targetMemberId = detailMember.id;
    const targetEventId = selectedEventId;
    const newRec: AttendanceRecord = {
      memberId: detailMember.id,
      memberIgn: detailMember.ign,
      eventId: selectedEventId,
      recordedAt: existingRecordedAt,
      status: status === "Undecided" ? "Confirmed" : status,
      beforeStatus: status === "Excused" ? "Excused" : status === "Undecided" ? ("Undecided" as any) : "Confirmed",
      duringStatus: status === "Undecided" ? ("Undecided" as any) : status,
      penalty: 0,
      penaltyCount: status === "AFK" || status === "No Show" ? 1 : 0
    };
    if (idx >= 0) {
      recs[idx] = newRec;
    } else {
      recs.push(newRec);
    }

    if (typeof window !== "undefined") {
      window.localStorage.setItem(attendanceStorageKey, JSON.stringify(recs));
    }
    setAttendanceRecords?.(recs);

    fetch("/api/attendance", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        eventId: targetEventId,
        memberId: targetMemberId,
        duringStatus: status
      })
    })
      .then((res) => res.json().catch(() => null))
      .then((data) => {
        const serverUpdatedAt = data?.record?.updated_at || data?.record?.updatedAt;
        if (typeof serverUpdatedAt === "string" && serverUpdatedAt) {
          setAttendanceRecords?.((current) => {
            const updated = current.map((r) =>
              r.eventId === targetEventId && r.memberId === targetMemberId
                ? { ...r, recordedAt: serverUpdatedAt }
                : r
            );
            if (typeof window !== "undefined") {
              try {
                window.localStorage.setItem(attendanceStorageKey, JSON.stringify(updated));
              } catch {}
            }
            return updated;
          });
        }
      })
      .catch((e) => console.error("Auto-saving attendance from modal failed:", e));
  };

  const absentMemberIdsForSelectedEvent = useMemo(() => {
    const set = new Set<string>();
    attendanceByMemberId.forEach((val, id) => {
      if (val.status === "Absent") set.add(id);
    });
    return set;
  }, [attendanceByMemberId]);

  const confirmedEligibleMembers = useMemo(
    () =>
      guildMembers.filter(
        (member) => member.status === "Active" && !absentMemberIdsForSelectedEvent.has(member.id)
      ),
    [guildMembers, absentMemberIdsForSelectedEvent]
  );
  const eligibleUnassignedCount = useMemo(() => {
    const unassignedIds = new Set(unassigned.map((member) => member.id));
    return confirmedEligibleMembers.filter((member) => unassignedIds.has(member.id)).length;
  }, [unassigned, confirmedEligibleMembers]);
  const matchedAssignedSlot = useMemo(() => {
    const query = rosterSearch.trim().toLowerCase();
    if (!query) return null;

    for (const raid of rosters) {
      for (const party of raid.parties) {
        for (const slot of party.slots) {
          if (!slot.member) continue;
          if (slot.member.ign.toLowerCase() === query) {
            return { raidId: raid.id, partyId: party.id, slotId: slot.id };
          }
        }
      }
    }

    for (const raid of rosters) {
      for (const party of raid.parties) {
        for (const slot of party.slots) {
          if (!slot.member) continue;
          const ignMatch = slot.member.ign.toLowerCase().includes(query) ||
            Boolean(slot.member.previousIgns?.some((p) => p.toLowerCase().includes(query)));
          if (ignMatch) {
            return { raidId: raid.id, partyId: party.id, slotId: slot.id };
          }
        }
      }
    }
    return null;
  }, [rosters, rosterSearch]);

  useEffect(() => {
    if (!matchedAssignedSlot) return;
    const cardId = `slot-card-${matchedAssignedSlot.raidId}-${matchedAssignedSlot.partyId}-${matchedAssignedSlot.slotId}`;
    const element = document.getElementById(cardId);
    if (!element) return;
    element.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
  }, [matchedAssignedSlot]);

  const replaceSlotMember = (
    target: { raidId: string; partyId: string; slotId: string },
    member?: Member
  ) => {
    // B19-F03: Enforce global roster lock and slot locks across all paths
    if (rosterLocked) return;

    // Check if target slot is locked (even if empty!)
    const targetRaid = rosters.find((r) => r.id === target.raidId);
    const targetParty = targetRaid?.parties.find((p) => p.id === target.partyId);
    const targetSlot = targetParty?.slots.find((s) => s.id === target.slotId);
    if (targetSlot?.locked) return;

    // Prevent moving or duplicating member from a locked source slot
    if (member) {
      let isSourceLocked = false;
      for (const r of rosters) {
        for (const p of r.parties) {
          for (const s of p.slots) {
            if (s.member?.id === member.id && s.locked) {
              isSourceLocked = true;
              break;
            }
          }
          if (isSourceLocked) break;
        }
        if (isSourceLocked) break;
      }
      if (isSourceLocked) return;
    }

    // Audit Action Logging
    const pLabel = targetRaid && targetParty ? getRosterPartyLabel(targetRaid, targetParty, currentPartyNamesMeta, currentWarMode) : "Squad";

    if (!member && targetSlot?.member) {
      logRosterAction("REMOVE", targetSlot.member.ign, pLabel, `${currentOfficerName} removed ${targetSlot.member.ign} from ${pLabel}`);
    } else if (member && targetSlot?.member?.id !== member.id) {
      logRosterAction("ASSIGN", member.ign, pLabel, `${currentOfficerName} assigned ${member.ign} to ${pLabel}`);
    }

    setIsRosterDirty(true);
    setRosters((current) =>
      current.map((raid) => ({
        ...raid,
        parties: raid.parties.map((party) => {
          const nextSlots = party.slots.map((slot) => {
            if (raid.id === target.raidId && party.id === target.partyId && slot.id === target.slotId) {
              if (slot.locked) return slot;
              return {
                ...slot,
                member,
                locked: member ? slot.locked : false,
                score: member ? Math.round((member.attendanceScore + member.performanceScore) / 2) : undefined
              };
            }
            if (member && slot.member?.id === member.id && !slot.locked) {
              return { ...slot, member: undefined, score: undefined, locked: false };
            }
            return slot;
          });
          return {
            ...party,
            slots: nextSlots,
            ...computePartyMeta(nextSlots)
          };
        })
      }))
    );
  };

  const swapSlots = (target: { raidId: string; partyId: string; slotId: string }) => {
    if (draggedParty || rosterLocked) return;
    if (!dragged) return;
    setRosters((current) => {
      let sourceSlot: RosterSlot | undefined;
      let targetSlot: RosterSlot | undefined;

      let sourceRaid: RosterRaid | undefined;
      let targetRaid: RosterRaid | undefined;
      let sourceParty: RosterParty | undefined;
      let targetParty: RosterParty | undefined;

      current.forEach((raid) =>
        raid.parties.forEach((party) =>
          party.slots.forEach((slot) => {
            if (raid.id === dragged.raidId && party.id === dragged.partyId && slot.id === dragged.slotId) {
              sourceSlot = slot;
              sourceRaid = raid;
              sourceParty = party;
            }
            if (raid.id === target.raidId && party.id === target.partyId && slot.id === target.slotId) {
              targetSlot = slot;
              targetRaid = raid;
              targetParty = party;
            }
          })
        )
      );

      if (!sourceSlot || !targetSlot || sourceSlot.locked || targetSlot.locked || rosterLocked) return current;

      const sourcePLabel = sourceRaid && sourceParty ? getRosterPartyLabel(sourceRaid, sourceParty, currentPartyNamesMeta, currentWarMode) : "Squad";
      const targetPLabel = targetRaid && targetParty ? getRosterPartyLabel(targetRaid, targetParty, currentPartyNamesMeta, currentWarMode) : "Squad";

      if (sourceSlot.member && targetSlot.member) {
        logRosterAction("SWAP", sourceSlot.member.ign, targetPLabel, `${currentOfficerName} swapped ${sourceSlot.member.ign} (${sourcePLabel}) and ${targetSlot.member.ign} (${targetPLabel})`);
      } else if (sourceSlot.member && !targetSlot.member) {
        logRosterAction("SWAP", sourceSlot.member.ign, targetPLabel, `${currentOfficerName} moved ${sourceSlot.member.ign} from ${sourcePLabel} to ${targetPLabel}`);
      }
      setIsRosterDirty(true);

      return current.map((raid) => ({
        ...raid,
        parties: raid.parties.map((party) => ({
          ...party,
          slots: party.slots.map((slot) => {
            if (raid.id === dragged.raidId && party.id === dragged.partyId && slot.id === dragged.slotId) {
              return { ...slot, member: targetSlot?.member, score: targetSlot?.score };
            }
            if (raid.id === target.raidId && party.id === target.partyId && slot.id === target.slotId) {
              return { ...slot, member: sourceSlot?.member, score: sourceSlot?.score };
            }
            return slot;
          }),
          ...computePartyMeta(
            party.slots.map((slot) => {
              if (raid.id === dragged.raidId && party.id === dragged.partyId && slot.id === dragged.slotId) {
                return { ...slot, member: targetSlot?.member, score: targetSlot?.score };
              }
              if (raid.id === target.raidId && party.id === target.partyId && slot.id === target.slotId) {
                return { ...slot, member: sourceSlot?.member, score: sourceSlot?.score };
              }
              return slot;
            })
          )
        }))
      }));
    });
    setDragged(null);
    setDragTarget(null);
  };

  const reorderParty = (target: { raidId: string; partyId: string }) => {
    if (!draggedParty) return;
    if (rosterLocked) {
      setDraggedParty(null);
      setPartyDragTarget(null);
      return;
    }
    if (draggedParty.raidId !== target.raidId || draggedParty.partyId === target.partyId) {
      setDraggedParty(null);
      setPartyDragTarget(null);
      return;
    }

    const currentRaid = rosters.find((r) => r.id === target.raidId);
    if (!currentRaid) return;
    const fromIndex = currentRaid.parties.findIndex((party) => party.id === draggedParty.partyId);
    const toIndex = currentRaid.parties.findIndex((party) => party.id === target.partyId);
    if (fromIndex === -1 || toIndex === -1) return;

    const nextParties = [...currentRaid.parties];
    const [movedParty] = nextParties.splice(fromIndex, 1);
    nextParties.splice(toIndex, 0, movedParty);

    // B19-F04: Map old party identifiers to new positional party identifiers
    const oldToNewPartyId: Record<string, string> = {};
    const oldToNewPartyNumber: Record<number, number> = {};
    nextParties.forEach((p, idx) => {
      const newId = `${target.raidId}-party-${idx + 1}`;
      oldToNewPartyId[p.id] = newId;
      oldToNewPartyNumber[p.number] = idx + 1;
    });

    // 1. Remap partyLeadersByPartyId so leadership follows the party entity
    updatePartyLeaders((prev) => {
      const updated: Record<string, string> = {};
      for (const [oldPartyId, leaderMemberId] of Object.entries(prev)) {
        const remappedId = oldToNewPartyId[oldPartyId] || oldPartyId;
        updated[remappedId] = leaderMemberId;
      }
      return updated;
    });

    // 2. Remap partyNamesMeta so custom tactical squad names follow the party entity
    updatePartyNamesMeta((prev) => {
      const raidMeta = prev[currentRaid.name];
      if (!raidMeta) return prev;
      const updatedRaidMeta: Record<string, string> = {};
      for (const [oldNumStr, customName] of Object.entries(raidMeta)) {
        const oldNum = parseInt(oldNumStr, 10);
        const newNum = oldToNewPartyNumber[oldNum] ?? oldNum;
        updatedRaidMeta[String(newNum)] = customName;
      }
      return {
        ...prev,
        [currentRaid.name]: updatedRaidMeta
      };
    });

    // 3. Remap focusedSlot if focused inside the affected raid
    if (focusedSlot && focusedSlot.raidId === target.raidId) {
      const remappedPartyId = oldToNewPartyId[focusedSlot.partyId];
      if (remappedPartyId) {
        const partyIdx = nextParties.findIndex((p) => oldToNewPartyId[p.id] === remappedPartyId || p.id === remappedPartyId);
        if (partyIdx !== -1) {
          const slotNum = focusedSlot.slotId.split("-s")[1];
          setFocusedSlot({
            raidId: target.raidId,
            partyId: remappedPartyId,
            slotId: `${target.raidId}-p${partyIdx + 1}-s${slotNum}`
          });
        } else {
          setFocusedSlot(null);
        }
      }
    }

    setIsRosterDirty(true);
    setRosters((current) =>
      current.map((raid) => {
        if (raid.id !== target.raidId) return raid;
        return {
          ...raid,
          parties: renumberRosterParties(raid.id, nextParties)
        };
      })
    );
    setDraggedParty(null);
    setPartyDragTarget(null);
  };

  const regenerate = () => {
    setIsRosterDirty(true);
    setRosters((current) => {
      const lockedMemberIds = current
        .flatMap((raid) => raid.parties)
        .flatMap((party) => party.slots)
        .filter((slot) => slot.locked && slot.member)
        .map((slot) => slot.member!.id);

      const generated = generateRosterPlan(
        confirmedEligibleMembers,
        classBenchmarks,
        lockedMemberIds
      ).raids;

      return generated.map((raid) => {
        const currentRaid = current.find((entry) => entry.id === raid.id);
        if (!currentRaid) return raid;
        return {
          ...raid,
          parties: raid.parties.map((party) => {
            const currentParty = currentRaid.parties.find((entry) => entry.id === party.id);
            if (!currentParty) return party;
            const nextSlots = party.slots.map((slot) => {
              const lockedSlot = currentParty.slots.find(
                (entry) => entry.id === slot.id && entry.locked
              );
              if (!lockedSlot) return slot;
              return {
                ...slot,
                member: lockedSlot.member,
                score: lockedSlot.score,
                locked: true
              };
            });
            return {
              ...party,
              slots: nextSlots,
              ...computePartyMeta(nextSlots)
            };
          })
        };
      });
    });
  };
  const resetParties = () => {
    if (rosterLocked) return;
    setIsRosterDirty(true);
    setRosters((current) =>
      current.map((raid) => ({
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
      }))
    );
  };

  // B19-F09: PNG Export Mutex & DOM Cleanup
  const downloadElementAsPng = async (element: HTMLElement, filename: string, title?: string) => {
    if (isExportingRef.current) return;
    isExportingRef.current = true;
    setIsExporting(true);

    const originalStyle = element.getAttribute("style");
    const titleElement = title ? document.createElement("div") : null;
    if (titleElement && title) {
      titleElement.textContent = title;
      titleElement.className = "border border-blue-400/25 bg-slate-900 px-3 py-2 text-sm font-semibold text-blue-200";
      titleElement.style.marginBottom = "20px";
      element.prepend(titleElement);
    }
    const exportWidth = Math.ceil(element.scrollWidth || element.offsetWidth);
    const exportHeight = Math.ceil(element.scrollHeight || element.offsetHeight) + 24;
    element.style.width = `${exportWidth}px`;
    element.style.maxHeight = "none";
    element.style.height = `${exportHeight}px`;
    element.style.overflow = "visible";
    element.style.paddingBottom = "24px";
    try {
      await new Promise((resolve) => requestAnimationFrame(resolve));
      const isCreamExport =
        typeof document !== "undefined" && document.documentElement?.dataset?.theme === "cream";
      const dataUrl = await toPng(element, {
        cacheBust: true,
        pixelRatio: 2,
        width: exportWidth,
        height: exportHeight,
        backgroundColor: isCreamExport ? "#f5efe2" : "#05060f",
        style: {
          maxHeight: "none",
          height: `${exportHeight}px`,
          overflow: "visible",
          paddingBottom: "24px"
        }
      });
      const link = document.createElement("a");
      link.href = dataUrl;
      link.download = filename;
      link.click();
    } catch (err: any) {
      console.error("Export error:", err);
      setActivityToasts((prev) => [
        {
          id: `export-err-${Date.now()}`,
          actor: "System",
          action: "REMOVE",
          details: `Export failed: ${err?.message || "DOM render error"}`,
          timeAgo: "Just now"
        },
        ...prev
      ]);
    } finally {
      titleElement?.remove();
      if (originalStyle === null) {
        element.removeAttribute("style");
      } else {
        element.setAttribute("style", originalStyle);
      }
      isExportingRef.current = false;
      setIsExporting(false);
    }
  };

  const exportElite = async () => {
    if (!previewEliteRef.current) return;
    await downloadElementAsPng(previewEliteRef.current, "elite-roster.png", previewEventTitle);
  };

  const exportSub = async () => {
    if (!previewSub1Ref.current) return;
    await downloadElementAsPng(previewSub1Ref.current, "sub-party.png", previewEventTitle);
  };

  const exportAll = async () => {
    if (!previewAllRef.current) return;
    await downloadElementAsPng(previewAllRef.current, "final-roster-all.png");
  };

  const focusedMember = focusedSlot
    ? rosters
        .find((raid) => raid.id === focusedSlot.raidId)
        ?.parties.find((party) => party.id === focusedSlot.partyId)
        ?.slots.find((slot) => slot.id === focusedSlot.slotId)?.member
    : undefined;

  const filteredUnassigned = useMemo(() => {
    let list = [...unassigned];
    if (benchSearch.trim()) {
      const q = benchSearch.toLowerCase();
      list = list.filter(
        (m) =>
          m.ign.toLowerCase().includes(q) ||
          m.mainClass.toLowerCase().includes(q) ||
          m.role.toLowerCase().includes(q) ||
          Boolean(m.previousIgns?.some((p) => p.toLowerCase().includes(q)))
      );
    }
    return list.sort((a, b) => {
      if (focusedMember) {
        const aClassMatch = a.mainClass === focusedMember.mainClass ? 1 : 0;
        const bClassMatch = b.mainClass === focusedMember.mainClass ? 1 : 0;
        if (bClassMatch !== aClassMatch) return bClassMatch - aClassMatch;

        const aRoleMatch = a.role === focusedMember.role ? 1 : 0;
        const bRoleMatch = b.role === focusedMember.role ? 1 : 0;
        if (bRoleMatch !== aRoleMatch) return bRoleMatch - aRoleMatch;
      }
      const attRank = (id: string) => {
        const s = getMemberAttendance(id).status;
        return s === "Confirmed" ? 2 : s === "Undecided" ? 1 : 0;
      };
      const diff = attRank(b.id) - attRank(a.id);
      if (diff !== 0) return diff;
      return b.attendanceScore + b.performanceScore - (a.attendanceScore + a.performanceScore);
    });
  }, [unassigned, benchSearch, attendanceByMemberId, focusedMember]);

  const flaggedMembers = useMemo(() => {
    return activeMembers
      .map((member) => {
        const att = getMemberAttendance(member.id);
        if (att.status === "Confirmed") return null;

        let assignedSlotInfo: { raidName: string; groupName: string; role: string; raidId: string; partyId: string; slotId: string } | null = null;
        for (const raid of rosters) {
          const isElite = raid.name === "Elite Team";
          const tacticalGroups = getTacticalRaidGroups(currentWarMode, isElite, raid.parties.length);
          for (const party of raid.parties) {
            for (const slot of party.slots) {
              if (slot.member?.id === member.id) {
                const group = tacticalGroups.find((g) => g.partyNumbers.includes(party.number));
                const customName = currentPartyNamesMeta?.[raid.name]?.[String(party.number)];
                const partyLabel = customName || getTacticalPartyRole(currentWarMode, isElite, party.number);
                assignedSlotInfo = {
                  raidName: raid.name,
                  groupName: group?.name ?? raid.name,
                  role: `${partyLabel} • ${formatRosterRoleLabel(slot.role)}`,
                  raidId: raid.id,
                  partyId: party.id,
                  slotId: slot.id
                };
                break;
              }
            }
            if (assignedSlotInfo) break;
          }
          if (assignedSlotInfo) break;
        }

        return {
          member,
          status: att.status,
          rawStatus: att.rawStatus,
          note: att.note,
          assignedSlotInfo
        };
      })
      .filter((item): item is NonNullable<typeof item> => Boolean(item))
      .sort((a, b) => {
        if (a.assignedSlotInfo && !b.assignedSlotInfo) return -1;
        if (!a.assignedSlotInfo && b.assignedSlotInfo) return 1;
        return a.member.ign.localeCompare(b.member.ign);
      });
  }, [activeMembers, attendanceByMemberId, rosters, currentWarMode, currentPartyNamesMeta]);

  const eliteAssignedMembers = useMemo(() => {
    return rosters
      .filter((r) => r.id === "elite" || r.name.toLowerCase().includes("elite"))
      .flatMap((r) => r.parties)
      .flatMap((p) => p.slots)
      .map((s) => s.member)
      .filter((m): m is Member => Boolean(m));
  }, [rosters]);

  const subAssignedMembers = useMemo(() => {
    return rosters
      .filter((r) => r.id !== "elite" && !r.name.toLowerCase().includes("elite"))
      .flatMap((r) => r.parties)
      .flatMap((p) => p.slots)
      .map((s) => s.member)
      .filter((m): m is Member => Boolean(m));
  }, [rosters]);

  const ultStats = useMemo(() => {
    const eliteWithUlt = eliteAssignedMembers.filter((m) => m.hasUltimate).length;
    const eliteTotal = eliteAssignedMembers.length;
    const eliteWithoutUlt = eliteTotal - eliteWithUlt;
    const elitePct = eliteTotal > 0 ? Math.round((eliteWithUlt / eliteTotal) * 100) : 0;

    const subWithUlt = subAssignedMembers.filter((m) => m.hasUltimate).length;
    const subTotal = subAssignedMembers.length;
    const subWithoutUlt = subTotal - subWithUlt;
    const subPct = subTotal > 0 ? Math.round((subWithUlt / subTotal) * 100) : 0;

    const totalWithUlt = activeMembers.filter((m) => m.hasUltimate).length;
    const totalMembers = activeMembers.length;
    const totalWithoutUlt = totalMembers - totalWithUlt;
    const totalPct = totalMembers > 0 ? Math.round((totalWithUlt / totalMembers) * 100) : 0;

    const classBreakdowns = (Object.keys(classStyles) as ClassName[])
      .sort((a, b) => a.localeCompare(b))
      .map((className) => {
        const eliteCls = eliteAssignedMembers.filter((m) => m.mainClass === className);
        const subCls = subAssignedMembers.filter((m) => m.mainClass === className);
        const guildCls = activeMembers.filter((m) => m.mainClass === className);

        return {
          className,
          eliteWithUlt: eliteCls.filter((m) => m.hasUltimate).length,
          eliteTotal: eliteCls.length,
          subWithUlt: subCls.filter((m) => m.hasUltimate).length,
          subTotal: subCls.length,
          guildWithUlt: guildCls.filter((m) => m.hasUltimate).length,
          guildTotal: guildCls.length
        };
      })
      .filter((row) => row.guildTotal > 0);

    return {
      eliteWithUlt,
      eliteTotal,
      eliteWithoutUlt,
      elitePct,
      subWithUlt,
      subTotal,
      subWithoutUlt,
      subPct,
      totalWithUlt,
      totalMembers,
      totalWithoutUlt,
      totalPct,
      classBreakdowns
    };
  }, [eliteAssignedMembers, subAssignedMembers, activeMembers]);

  const handleSaveRoster = async (targetRaidArg?: unknown, expectedRevisionOverride?: number) => {
    const targetRaid = targetRaidArg === "Elite Team" || targetRaidArg === "Sub Team" ? targetRaidArg : undefined;
    try {
      setIsSavingRoster(true);
      const expectedRevision = await resolveExpectedRevision(selectedEventId, expectedRevisionOverride);
      const res = await fetch("/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          eventId: selectedEventId,
          eventName: selectedRosterEvent?.name,
          startsAt: selectedRosterEvent?.startsAt,
          raids: rosters,
          partyNamesMeta: currentPartyNamesMeta,
          warMode: currentWarMode,
          raidLeaders: currentRaidLeaders,
          partyLeaders: currentPartyLeaders,
          targetRaid,
          actor: currentOfficerName,
          expectedRevision,
          expectedUpdatedAt: lastRosterUpdatedAtRef.current || undefined
        })
      });
      const data = await res.json();
      if (data.success) {
        if (data.updatedAt) {
          lastRosterUpdatedAtRef.current = data.updatedAt;
        }
        const committedRevision =
          typeof data.revision === "number"
            ? data.revision
            : (rosterMetaRef.current?.revision ?? 1);
        commitRosterMeta({
          eventId: data.eventId || selectedEventId,
          rosterId: data.rosterId ?? rosterMetaRef.current?.rosterId ?? null,
          revision: committedRevision
        });
        setIsRosterDirty(false);
        setPendingDraft(null);
        if (typeof window !== "undefined" && selectedEventId) {
          const draftKey = getDraftStorageKey(selectedEventId);
          if (draftKey) {
            try {
              localStorage.removeItem(draftKey);
            } catch {}
          }
        }
        setRosterSaveSuccess(true);
        setRosterFeedback({
          type: "success",
          message: `${targetRaid ? targetRaid + " Lineup" : "Full Lineup"} saved successfully.`
        });
        setTimeout(() => setRosterSaveSuccess(false), 3000);
        setTimeout(() => setRosterFeedback((f) => (f?.type === "success" ? null : f)), 4000);
        logRosterAction(
          "SAVE",
          undefined,
          targetRaid || "Lineup",
          `${currentOfficerName} saved ${targetRaid ? targetRaid + " Lineup" : "Full Lineup"}`,
          committedRevision
        );
      } else {
        setRosterFeedback({
          type: "error",
          message: data.error || "Failed to save lineup",
          conflictServerRevision:
            data.conflict && typeof data.serverRevision === "number"
              ? data.serverRevision
              : undefined,
          targetRaid
        });
      }
    } catch (err: any) {
      setRosterFeedback({
        type: "error",
        message: "Error saving lineup: " + (err?.message || "Network error")
      });
    } finally {
      setIsSavingRoster(false);
    }
  };

  const handleCreateNextGl = async () => {
    try {
      setIsSavingRoster(true);
      const formattedDay = formatEventDate(new Date(nextGlDate).toISOString());
      const defaultName = currentWarMode === "WOE" ? `Siege (${formattedDay})` : `Guild League Match 1 (${formattedDay})`;
      const targetName = nextGlName.trim() || defaultName;
      const targetIso = new Date(nextGlDate).toISOString();

      // Check if an event already exists on that date for this war mode
      const existingMatch = guildEvents.find((e) => {
        const isSameDay = e.startsAt.slice(0, 10) === targetIso.slice(0, 10);
        const isWoe = e.type === "WoE" || e.type === "Emperium Overrun" || (e.name || "").toLowerCase().includes("siege");
        return isSameDay && (currentWarMode === "WOE" ? isWoe : !isWoe);
      });

      if (existingMatch) {
        setIsRosterDirty(false);
        setSelectedEventId(existingMatch.id);
        lastRequestedSyncEventRef.current = existingMatch.id;
        void onSyncFromSupabase?.(existingMatch.id);
        setShowScheduleModal(false);
        setRosterSaveSuccess(true);
        setTimeout(() => setRosterSaveSuccess(false), 3000);
        return;
      }

      const res = await fetch("/api/roster/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          isNewEvent: true,
          eventName: targetName,
          eventType: currentWarMode === "WOE" ? "Emperium Overrun" : "Guild League",
          startsAt: targetIso,
          raids: rosters,
          partyNamesMeta: currentPartyNamesMeta,
          warMode: currentWarMode,
          raidLeaders: currentRaidLeaders,
          partyLeaders: currentPartyLeaders
        })
      });
      const data = await res.json();
      if (data.success && data.eventId) {
        const newEv: Event = {
          id: data.eventId,
          name: targetName,
          type: currentWarMode === "WOE" ? "WoE" : "Guild League",
          startsAt: targetIso,
          teamSize: 60,
          partyCount: 12,
          attendanceRequirement: 80
        };
        if (setGuildEvents) {
          setGuildEvents((prev) => [newEv, ...prev]);
        }
        commitRosterMeta({
          eventId: data.eventId,
          rosterId: data.rosterId ?? null,
          revision: typeof data.revision === "number" ? data.revision : 1
        });
        lastRequestedSyncEventRef.current = data.eventId;
        setIsRosterDirty(false);
        setPendingDraft(null);
        setSelectedEventId(data.eventId);
        setScheduleModalError(null);
        setShowScheduleModal(false);
        setRosterSaveSuccess(true);
        setRosterFeedback({
          type: "success",
          message: `Scheduled ${targetName} and set as active match.`
        });
        setTimeout(() => setRosterSaveSuccess(false), 3000);
        setTimeout(() => setRosterFeedback((f) => (f?.type === "success" ? null : f)), 4000);
      } else {
        setScheduleModalError(data.error || "Failed to schedule match");
      }
    } catch (err: any) {
      setScheduleModalError("Error scheduling match: " + (err?.message || "Network error"));
    } finally {
      setIsSavingRoster(false);
    }
  };

  const eliteLeadName =
    activeMembers.find(
      (member) =>
        member.id === (currentRaidLeaders["gl-elite-top"] || currentRaidLeaders["woe-bravo-1"] || currentRaidLeaders["elite"] || "")
    )?.ign ?? "";
  const subPreviewParties = rosters
    .filter((raid) => raid.id !== "elite")
    .flatMap((raid) => raid.parties)
    .map((party, index) => ({ ...party, number: index + 1 }));
  const subLeadName =
    activeMembers.find(
      (member) =>
        member.id === (currentRaidLeaders["gl-sub-top"] || currentRaidLeaders["woe-sub-1f"] || currentRaidLeaders["sub"] || "")
    )?.ign ?? "";

  const assignedSlotsCount = rosters.flatMap((r) => r.parties).flatMap((p) => p.slots).filter((s) => s.member).length;

  return (
    <section className="space-y-4 relative">
      {/* Real-time Multi-Officer Activity Toasts (Upper Right) */}
      <div className="fixed top-16 right-5 z-50 flex flex-col gap-2 max-w-sm pointer-events-none">
        {activityToasts.map((toast) => (
          <div
            key={toast.id}
            className="pointer-events-auto flex items-center gap-2.5 rounded-lg border border-slate-700/80 bg-slate-900/95 px-3.5 py-2.5 shadow-2xl backdrop-blur-md animate-in slide-in-from-right-5 fade-in duration-300 text-xs text-slate-100"
          >
            <span
              className={cx(
                "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold",
                toast.action === "REMOVE"
                  ? "bg-rose-500/20 text-rose-400 border border-rose-500/30"
                  : toast.action === "SAVE"
                  ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                  : "bg-blue-500/20 text-blue-400 border border-blue-500/30"
              )}
            >
              {toast.action === "REMOVE" ? "−" : toast.action === "SAVE" ? "✓" : "+"}
            </span>
            <div className="flex-1 min-w-0">
              <p className="font-semibold text-slate-200 truncate">{toast.details}</p>
            </div>
            <button
              type="button"
              onClick={() => setActivityToasts((prev) => prev.filter((t) => t.id !== toast.id))}
              className="text-slate-500 hover:text-slate-300 ml-1"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>

      {pendingDraft && !isRosterDirty && (
        <div
          data-testid="roster-draft-recovery-banner"
          className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs font-medium border border-amber-500/50 bg-amber-950/90 text-amber-200 shadow-lg"
        >
          <div className="flex items-center gap-2 min-w-0">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
            <span>
              Unsaved local lineup draft found ({new Date(pendingDraft.savedAt).toLocaleTimeString()}). Restore your unsaved slot edits?
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleRestoreDraft}
              className="rounded border border-amber-400/50 bg-amber-500/20 px-2.5 py-1 text-[11px] font-semibold text-amber-100 hover:bg-amber-500/30 transition"
            >
              Restore Draft
            </button>
            <button
              type="button"
              onClick={handleDiscardDraft}
              className="rounded border border-slate-700 bg-slate-900/80 px-2.5 py-1 text-[11px] text-slate-300 hover:text-white transition"
            >
              Discard
            </button>
          </div>
        </div>
      )}

      {rosterFeedback && (
        <div
          data-testid="roster-feedback-banner"
          className={cx(
            "flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs font-medium border shadow-lg transition-all",
            rosterFeedback.type === "success"
              ? "border-emerald-500/50 bg-emerald-950/90 text-emerald-200"
              : "border-rose-500/50 bg-rose-950/90 text-rose-200"
          )}
        >
          <div className="flex items-center gap-2 min-w-0">
            {rosterFeedback.type === "success" ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
            ) : (
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
            )}
            <span className="truncate">{rosterFeedback.message}</span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {rosterFeedback.conflictServerRevision !== undefined && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setIsRosterDirty(false);
                    setRosterFeedback(null);
                    if (selectedEventId) {
                      lastRequestedSyncEventRef.current = selectedEventId;
                      void onSyncFromSupabase?.(selectedEventId);
                    }
                  }}
                  className="rounded border border-slate-600 bg-slate-900/90 px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:border-slate-400 hover:text-white transition"
                >
                  Reload Latest
                </button>
                <button
                  type="button"
                  disabled={isSavingRoster}
                  onClick={() =>
                    void handleSaveRoster(
                      rosterFeedback.targetRaid,
                      rosterFeedback.conflictServerRevision
                    )
                  }
                  className="rounded border border-amber-400/60 bg-amber-500/20 px-2.5 py-1 text-[11px] font-semibold text-amber-100 hover:bg-amber-500/30 transition disabled:opacity-50"
                >
                  Overwrite Server (Rev {rosterFeedback.conflictServerRevision})
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => setRosterFeedback(null)}
              className="p-1 text-slate-400 hover:text-white transition"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      <div className="sticky top-14 sm:top-16 z-20 border border-slate-800 bg-slate-950">
        {isToolbarCollapsed ? (
          <div className="flex flex-wrap items-center justify-between gap-2.5 px-3 sm:px-4 py-2">
            <div className="flex items-center gap-2 min-w-0">
              <h2 className="font-semibold text-slate-100 text-xs sm:text-sm tracking-wide shrink-0">War Lineup</h2>
              <span className="inline-flex items-center gap-1 border border-emerald-500/35 bg-emerald-500/10 px-1.5 sm:px-2 py-0.5 text-[10px] sm:text-[11px] font-semibold text-emerald-200">
                <span>{assignedSlotsCount} / 150</span>
              </span>
              <span className="hidden sm:inline-flex items-center gap-1 border border-amber-400/35 bg-amber-400/10 px-2 py-0.5 text-[11px] font-semibold text-amber-200">
                <span>{unassigned.length} bench</span>
              </span>
              {isSyncingRoster ? (
                <span className="inline-flex items-center gap-1 text-[10px] text-emerald-400">
                  <RefreshCw className="h-2.5 w-2.5 animate-spin" />
                  <span className="hidden md:inline">Syncing...</span>
                </span>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 max-w-full min-w-0 w-full sm:w-auto">
              <label htmlFor="roster-compact-search" className="relative hidden md:block">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                <input
                  id="roster-compact-search"
                  name="rosterCompactSearch"
                  type="text"
                  autoComplete="off"
                  aria-label="Search roster by IGN"
                  value={rosterSearch}
                  onChange={(event) => setRosterSearch(event.target.value)}
                  placeholder="Search IGN"
                  className="h-8 w-32 lg:w-44 border border-slate-700 bg-slate-950 pl-8 pr-6 text-xs text-slate-100 placeholder:text-slate-500"
                />
                {rosterSearch ? (
                  <button
                    type="button"
                    onClick={() => setRosterSearch("")}
                    aria-label="Clear roster search"
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-200"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                ) : null}
              </label>

              <div className="inline-flex rounded border border-slate-700 bg-slate-900 p-0.5 text-xs font-semibold shrink-0">
                <button
                  type="button"
                  onClick={() => handleWarModeChange("GL")}
                  className={cx(
                    "px-2 py-1 rounded transition text-[11px] active:scale-95",
                    currentWarMode === "GL"
                      ? "bg-emerald-500/25 text-emerald-300 font-bold border border-emerald-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  )}
                >
                  GL
                </button>
                <button
                  type="button"
                  onClick={() => handleWarModeChange("WOE")}
                  className={cx(
                    "px-2 py-1 rounded transition text-[11px] active:scale-95",
                    currentWarMode === "WOE"
                      ? "bg-indigo-500/25 text-indigo-300 font-bold border border-indigo-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  )}
                >
                  WOE
                </button>
              </div>

              <div
                data-testid="roster-team-filter-compact"
                className="inline-flex rounded border border-slate-700 bg-slate-900 p-0.5 text-xs font-semibold shrink-0"
              >
                {(["all", "elite", "sub"] as const).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => handleChangeTeamFilter(key)}
                    className={cx(
                      "px-2 py-1 rounded transition text-[11px] capitalize active:scale-95",
                      teamViewFilter === key
                        ? key === "elite"
                          ? "bg-amber-500/25 text-amber-200 font-bold border border-amber-500/40"
                          : key === "sub"
                            ? "bg-cyan-500/25 text-cyan-200 font-bold border border-cyan-500/40"
                            : "bg-blue-500/25 text-blue-200 font-bold border border-blue-500/40"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    {key}
                  </button>
                ))}
              </div>

              <div
                data-testid="roster-zoom-controls-compact"
                className="hidden sm:inline-flex h-8 items-center rounded border border-slate-700 bg-slate-950 text-xs text-slate-200 shrink-0"
              >
                <button
                  type="button"
                  aria-label="Zoom out roster"
                  title="Zoom out"
                  disabled={effectiveZoom <= 50}
                  onClick={() => handleChangeRosterZoom(-10)}
                  className="h-full px-2 font-bold text-slate-300 hover:bg-slate-800 hover:text-white disabled:opacity-35 transition"
                >
                  −
                </button>
                <button
                  type="button"
                  aria-label="Reset roster zoom"
                  title="Click to reset zoom to 100%"
                  onClick={() => handleChangeRosterZoom(100, true)}
                  className="h-full border-x border-slate-800 px-2 font-mono text-[11px] tabular-nums text-slate-200 hover:bg-slate-900 hover:text-amber-300 transition"
                >
                  {effectiveZoom}%
                </button>
                <button
                  type="button"
                  aria-label="Zoom in roster"
                  title="Zoom in"
                  disabled={effectiveZoom >= 125}
                  onClick={() => handleChangeRosterZoom(10)}
                  className="h-full px-2 font-bold text-slate-300 hover:bg-slate-800 hover:text-white disabled:opacity-35 transition"
                >
                  +
                </button>
                <button
                  type="button"
                  aria-label="Fit roster to screen"
                  title="Auto-fit lineup width to screen"
                  onClick={handleEnableFitZoom}
                  className={cx(
                    "h-full border-l border-slate-800 px-2 text-[11px] font-semibold transition",
                    isFitZoom
                      ? "bg-blue-500/20 text-blue-200"
                      : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                  )}
                >
                  Fit
                </button>
              </div>

              <button
                type="button"
                data-testid="roster-builds-toggle-compact"
                aria-pressed={showSlotBuilds}
                onClick={handleToggleSlotBuilds}
                title={showSlotBuilds ? "Hide inline build tags to show full IGNs" : "Show short build tags on slots"}
                className={cx(
                  "inline-flex h-8 items-center rounded border px-2 text-[11px] font-semibold transition active:scale-95 shrink-0",
                  showSlotBuilds
                    ? "border-blue-500/50 bg-blue-500/20 text-blue-200"
                    : "border-slate-700 bg-slate-950 text-slate-400 hover:border-slate-500 hover:text-slate-200"
                )}
              >
                Builds
              </button>

              <button
                type="button"
                data-testid="roster-sync-sheet-compact"
                disabled={isSyncingFromSheet}
                onClick={() => void handleSyncFromGoogleSheet()}
                title="Pull latest lineup immediately from Google Sheets LINEUP tab"
                className="inline-flex h-8 items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 text-[11px] font-semibold text-slate-300 transition hover:border-emerald-500/50 hover:text-emerald-200 active:scale-95 disabled:opacity-50 shrink-0"
              >
                <RefreshCw className={cx("h-3 w-3", isSyncingFromSheet && "animate-spin text-emerald-400")} />
                <span>{isSyncingFromSheet ? "Syncing..." : "Sync Sheet"}</span>
              </button>

              <button
                onClick={handleToggleGlobalLock}
                className="inline-flex h-8 items-center gap-1.5 border border-slate-700 bg-slate-950 px-2 sm:px-2.5 text-xs text-slate-200 transition hover:border-slate-500 active:scale-95 shrink-0"
                type="button"
                title={rosterLocked ? "Unlock All" : "Lock All"}
              >
                {rosterLocked ? <Unlock className="h-3.5 w-3.5" /> : <Lock className="h-3.5 w-3.5" />}
                <span className="hidden sm:inline">{rosterLocked ? "Unlock All" : "Lock"}</span>
              </button>

              <button
                onClick={handleSaveRoster}
                disabled={isSavingRoster}
                className="inline-flex h-8 items-center gap-1.5 border border-emerald-500/50 bg-emerald-500/15 px-2 sm:px-2.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 active:scale-95 disabled:opacity-50 shrink-0"
                type="button"
                title="Save lineup"
              >
                {isSavingRoster ? (
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                ) : rosterSaveSuccess ? (
                  <Check className="h-3.5 w-3.5 text-emerald-400" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                <span>{isSavingRoster ? "Saving..." : rosterSaveSuccess ? "Saved!" : "Save"}</span>
              </button>

              <button
                onClick={() => setShowRosterPreview(true)}
                className="inline-flex h-8 items-center gap-1.5 border border-slate-700 bg-slate-950 px-2 sm:px-2.5 text-xs text-slate-200 transition hover:border-slate-500 active:scale-95 shrink-0"
                type="button"
                title="Preview & Export Lineup"
              >
                <Search className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Preview</span>
              </button>

              <button
                onClick={() => setIsSidebarOpen(!isSidebarOpen)}
                className={`inline-flex h-8 items-center gap-1.5 border px-2 sm:px-2.5 text-xs transition active:scale-95 shrink-0 ${
                  isSidebarOpen
                    ? "border-blue-500/40 bg-blue-500/15 text-blue-200"
                    : "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-500"
                }`}
                title={isSidebarOpen ? "Hide Roster Sidebar (Reserves, Absences, Ult)" : "Show Roster Sidebar (Reserves, Absences, Ult)"}
                type="button"
              >
                {isSidebarOpen ? <PanelRightClose className="h-3.5 w-3.5" /> : <PanelRightOpen className="h-3.5 w-3.5" />}
                <span>Sidebar</span>
              </button>

              <button
                onClick={() => setIsToolbarCollapsed(false)}
                className="inline-flex h-8 items-center gap-1.5 border border-emerald-500/40 bg-emerald-500/10 px-2.5 text-xs font-medium text-emerald-200 transition hover:bg-emerald-500/20 hover:text-white active:scale-95 shrink-0"
                title="Show header controls (Event, Search, Actions)"
                type="button"
              >
                <ChevronDown className="h-3.5 w-3.5" />
                <span>Show Controls</span>
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-3 p-3 sm:p-4">
            <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="font-semibold text-slate-100 text-sm sm:text-base">Guild War Lineup</h2>
                  <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900/90 p-0.5 text-xs font-medium">
                    <button
                      type="button"
                      onClick={() => handleWarModeChange("GL")}
                      className={cx(
                        "inline-flex items-center rounded-md px-2.5 sm:px-3 py-1 transition text-xs active:scale-95",
                        currentWarMode === "GL"
                          ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shadow-sm font-semibold"
                          : "text-slate-400 hover:text-slate-200"
                      )}
                    >
                      <span className="hidden sm:inline">Guild League (Tue/Thu)</span>
                      <span className="sm:hidden font-bold">GL</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => handleWarModeChange("WOE")}
                      className={cx(
                        "inline-flex items-center rounded-md px-2.5 sm:px-3 py-1 transition text-xs active:scale-95",
                        currentWarMode === "WOE"
                          ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/40 shadow-sm font-semibold"
                          : "text-slate-400 hover:text-slate-200"
                      )}
                    >
                      <span className="hidden sm:inline">Siege / WOE (Sun)</span>
                      <span className="sm:hidden font-bold">WOE</span>
                    </button>
                  </div>

                  <div
                    data-testid="roster-team-filter"
                    className="inline-flex rounded-lg border border-slate-700 bg-slate-900/90 p-0.5 text-xs font-medium"
                  >
                    {(["all", "elite", "sub"] as const).map((key) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => handleChangeTeamFilter(key)}
                        className={cx(
                          "inline-flex items-center rounded-md px-2.5 py-1 transition text-xs capitalize active:scale-95",
                          teamViewFilter === key
                            ? key === "elite"
                              ? "bg-amber-500/20 text-amber-200 border border-amber-500/40 shadow-sm font-semibold"
                              : key === "sub"
                                ? "bg-cyan-500/20 text-cyan-200 border border-cyan-500/40 shadow-sm font-semibold"
                                : "bg-blue-500/20 text-blue-200 border border-blue-500/40 shadow-sm font-semibold"
                            : "text-slate-400 hover:text-slate-200"
                        )}
                      >
                        {key}
                      </button>
                    ))}
                  </div>

                  <div
                    data-testid="roster-zoom-controls"
                    className="hidden sm:inline-flex h-7 items-center rounded-lg border border-slate-700 bg-slate-900/90 text-xs text-slate-200"
                  >
                    <button
                      type="button"
                      aria-label="Zoom out roster"
                      title="Zoom out"
                      disabled={effectiveZoom <= 50}
                      onClick={() => handleChangeRosterZoom(-10)}
                      className="h-full px-2.5 font-bold text-slate-300 hover:bg-slate-800 hover:text-white rounded-l-lg disabled:opacity-35 transition"
                    >
                      −
                    </button>
                    <button
                      type="button"
                      aria-label="Reset roster zoom"
                      title="Click to reset zoom to 100%"
                      onClick={() => handleChangeRosterZoom(100, true)}
                      className="h-full border-x border-slate-700/80 px-2 font-mono text-[11px] tabular-nums text-slate-200 hover:bg-slate-800 hover:text-amber-300 transition"
                    >
                      {effectiveZoom}%
                    </button>
                    <button
                      type="button"
                      aria-label="Zoom in roster"
                      title="Zoom in"
                      disabled={effectiveZoom >= 125}
                      onClick={() => handleChangeRosterZoom(10)}
                      className="h-full px-2.5 font-bold text-slate-300 hover:bg-slate-800 hover:text-white disabled:opacity-35 transition"
                    >
                      +
                    </button>
                    <button
                      type="button"
                      aria-label="Fit roster to screen"
                      title="Auto-fit lineup width to screen"
                      onClick={handleEnableFitZoom}
                      className={cx(
                        "h-full border-l border-slate-700/80 px-2.5 text-[11px] font-semibold rounded-r-lg transition",
                        isFitZoom
                          ? "bg-blue-500/20 text-blue-200"
                          : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                      )}
                    >
                      Fit
                    </button>
                  </div>

                  <button
                    type="button"
                    data-testid="roster-builds-toggle"
                    aria-pressed={showSlotBuilds}
                    onClick={handleToggleSlotBuilds}
                    title={showSlotBuilds ? "Hide inline build tags to show full IGNs" : "Show short build tags on slots"}
                    className={cx(
                      "inline-flex h-7 items-center rounded-lg border px-2.5 text-xs font-semibold transition active:scale-95 shrink-0",
                      showSlotBuilds
                        ? "border-blue-500/50 bg-blue-500/20 text-blue-200 shadow-sm"
                        : "border-slate-700 bg-slate-900/90 text-slate-400 hover:border-slate-500 hover:text-slate-200"
                    )}
                  >
                    Builds
                  </button>

                  <button
                    type="button"
                    data-testid="roster-sync-sheet"
                    disabled={isSyncingFromSheet}
                    onClick={() => void handleSyncFromGoogleSheet()}
                    title="Pull latest lineup immediately from Google Sheets LINEUP tab"
                    className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900/90 px-2.5 text-xs font-semibold text-slate-300 transition hover:border-emerald-500/50 hover:text-emerald-200 active:scale-95 disabled:opacity-50 shrink-0"
                  >
                    <RefreshCw className={cx("h-3 w-3", isSyncingFromSheet && "animate-spin text-emerald-400")} />
                    <span>{isSyncingFromSheet ? "Syncing..." : "Sync Sheet"}</span>
                  </button>
                  {/* Clean Upper-Left Multi-Officer Presence Indicator */}
                  {activeOfficers.length > 0 && (
                    <div className="inline-flex items-center gap-1.5 rounded-full border border-blue-500/30 bg-blue-950/60 px-2.5 py-1 text-[11px] shadow-sm">
                      <span className="relative flex h-2 w-2">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
                        <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
                      </span>
                      <span className="text-slate-400 font-medium">Active:</span>
                      <div className="flex items-center gap-1 font-semibold text-slate-200">
                        {activeOfficers.map((o) => (
                          <span
                            key={o.ign}
                            className="inline-flex items-center rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] border border-slate-700/60 text-blue-200"
                          >
                            {o.ign}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {isSyncingRoster ? (
                    <span className="inline-flex items-center gap-1 text-[10px] text-emerald-400">
                      <RefreshCw className="h-2.5 w-2.5 animate-spin" />
                      Loading roster...
                    </span>
                  ) : null}
                </div>
              </div>
              <div className="flex items-center gap-2 w-full sm:w-auto sm:justify-self-end">
                <span className="inline-flex h-fit items-center justify-between sm:justify-start gap-1 border border-emerald-500/35 bg-emerald-500/10 px-2 py-1 text-[11px] font-semibold text-emerald-200">
                  <span>Assigned Slots</span>
                  <span className="rounded bg-emerald-300/15 px-1.5 py-0.5 text-emerald-100">
                    {assignedSlotsCount} / 150
                  </span>
                </span>
                <span className="inline-flex h-fit items-center justify-between sm:justify-start gap-1 border border-amber-400/35 bg-amber-400/10 px-2 py-1 text-[11px] font-semibold text-amber-200">
                  <span>Reserves</span>
                  <span className="rounded bg-amber-300/15 px-1.5 py-0.5 text-amber-100">{unassigned.length}</span>
                </span>
                <button
                  type="button"
                  onClick={() => setIsToolbarCollapsed(true)}
                  className="inline-flex h-7 w-7 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-300 transition hover:border-slate-500 hover:text-white active:scale-95 shrink-0"
                  title="Collapse header controls"
                >
                  <ChevronUp className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="grid gap-3 xl:grid-cols-[minmax(260px,380px)_minmax(200px,1fr)_auto] items-start">
              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <span className="block h-4 text-[11px] uppercase tracking-[0.08em] text-slate-500">Guild Event</span>
                  <div className="flex items-center gap-2">
                    {guildEvents.length > availableRosterEvents.length ? (
                      <button
                        type="button"
                        onClick={() => setShowAllEvents((prev) => !prev)}
                        className="text-[10px] text-slate-400 hover:text-slate-200 underline decoration-dotted transition"
                        title={showAllEvents ? "Showing all historical events" : "Showing upcoming and recent match schedule"}
                      >
                        {showAllEvents ? "Show Active Window" : "Show All"}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={handleOpenScheduleModal}
                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-blue-400 hover:text-blue-300"
                    >
                      <CalendarDays className="h-3 w-3" />
                      <span>{currentWarMode === "WOE" ? "+ Next Siege" : "+ Next GL"}</span>
                    </button>
                  </div>
                </div>
                <select
                  id="roster-event-selector"
                  name="rosterEventSelector"
                  aria-label="Select guild war event"
                  value={selectedEventId}
                  onChange={(event) => handleEventSelection(event.target.value)}
                  className="h-10 w-full border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"
                >
                  {availableRosterEvents.map((event) => (
                    <option key={event.id} value={event.id}>
                      {formatEventDropdownLabel(event)}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1">
                <span className="block h-4 text-[11px] uppercase tracking-[0.08em] text-slate-500">Search</span>
                <label htmlFor="roster-toolbar-search" className="relative block">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
                  <input
                    id="roster-toolbar-search"
                    name="rosterToolbarSearch"
                    type="text"
                    autoComplete="off"
                    aria-label="Search roster lineup by IGN"
                    value={rosterSearch}
                    onChange={(event) => setRosterSearch(event.target.value)}
                    placeholder="Search IGN"
                    className="h-10 w-full border border-slate-700 bg-slate-950 pl-9 pr-8 text-sm text-slate-100 placeholder:text-slate-500"
                  />
                  {rosterSearch ? (
                    <button
                      type="button"
                      onClick={() => setRosterSearch("")}
                      aria-label="Clear roster search"
                      title="Clear"
                      className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 transition hover:text-slate-200"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  ) : null}
                </label>
              </div>
              <div className="space-y-1">
                <div className="flex items-center justify-between h-4">
                  <span className="block text-[11px] uppercase tracking-[0.08em] text-slate-500">Actions</span>
                </div>
                
                {/* Mobile Action Grid (< sm) */}
                <div className="space-y-2 sm:hidden">
                  <button
                    onClick={handleSaveRoster}
                    disabled={isSavingRoster}
                    className="flex h-10 w-full items-center justify-center gap-2 rounded border border-emerald-500/50 bg-emerald-500/15 px-3 text-sm font-semibold text-emerald-200 transition hover:bg-emerald-500/25 active:scale-95 disabled:opacity-50"
                    type="button"
                  >
                    {isSavingRoster ? (
                      <RefreshCw className="h-4 w-4 animate-spin" />
                    ) : rosterSaveSuccess ? (
                      <Check className="h-4 w-4 text-emerald-400" />
                    ) : (
                      <Save className="h-4 w-4" />
                    )}
                    <span>{isSavingRoster ? "Saving..." : rosterSaveSuccess ? "Saved!" : "Save Lineup"}</span>
                  </button>

                  <div className="grid grid-cols-3 gap-2">
                    <button
                      onClick={handleToggleGlobalLock}
                      className="inline-flex h-9 items-center justify-center gap-1.5 rounded border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200 transition hover:border-slate-500 active:scale-95"
                      type="button"
                    >
                      {rosterLocked ? <Unlock className="h-3.5 w-3.5" /> : <Lock className="h-3.5 w-3.5" />}
                      <span>{rosterLocked ? "Unlock" : "Lock"}</span>
                    </button>
                    <button
                      onClick={() => setShowRosterPreview(true)}
                      className="inline-flex h-9 items-center justify-center gap-1.5 rounded border border-slate-700 bg-slate-950 px-2 text-xs text-slate-200 transition hover:border-slate-500 active:scale-95"
                      type="button"
                    >
                      <Search className="h-3.5 w-3.5" />
                      <span>Preview</span>
                    </button>
                    <button
                      onClick={() => setIsSidebarOpen(!isSidebarOpen)}
                      className={`inline-flex h-9 items-center justify-center gap-1.5 rounded border px-2 text-xs transition active:scale-95 ${
                        isSidebarOpen
                          ? "border-blue-500/40 bg-blue-500/15 text-blue-200"
                          : "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-500"
                      }`}
                      title={isSidebarOpen ? "Hide Roster Sidebar (Reserves, Absences, Ult)" : "Show Roster Sidebar (Reserves, Absences, Ult)"}
                      type="button"
                    >
                      {isSidebarOpen ? <PanelRightClose className="h-3.5 w-3.5" /> : <PanelRightOpen className="h-3.5 w-3.5" />}
                      <span>{isSidebarOpen ? "Hide Sidebar" : "Sidebar"}</span>
                    </button>
                  </div>
                </div>

                {/* Desktop / Tablet Single-Row Bar (sm+) */}
                <div className="hidden sm:flex h-10 items-center gap-1.5 sm:gap-2 xl:justify-end pb-0.5 pr-2 max-w-full">
                  <button
                    onClick={handleToggleGlobalLock}
                    className="inline-flex h-10 items-center gap-1.5 sm:gap-2 border border-slate-700 bg-slate-950 px-2.5 sm:px-3 text-xs sm:text-sm text-slate-200 transition hover:border-slate-500 active:scale-95 shrink-0"
                    type="button"
                  >
                    {rosterLocked ? <Unlock className="h-4 w-4" /> : <Lock className="h-4 w-4" />}
                    <span>{rosterLocked ? "Unlock" : "Lock"}</span>
                  </button>
                  <button
                    onClick={handleSaveRoster}
                    disabled={isSavingRoster}
                    className="inline-flex h-10 items-center gap-1.5 sm:gap-2 border border-emerald-500/50 bg-emerald-500/15 px-2.5 sm:px-3 text-xs sm:text-sm font-semibold text-emerald-200 transition hover:bg-emerald-500/25 active:scale-95 disabled:opacity-50 shrink-0"
                    type="button"
                  >
                    {isSavingRoster ? (
                      <RefreshCw className="h-4 w-4 animate-spin" />
                    ) : rosterSaveSuccess ? (
                      <Check className="h-4 w-4 text-emerald-400" />
                    ) : (
                      <Save className="h-4 w-4" />
                    )}
                    <span>{isSavingRoster ? "Saving..." : rosterSaveSuccess ? "Saved!" : "Save Lineup"}</span>
                  </button>
                  <button
                    onClick={() => setShowRosterPreview(true)}
                    className="inline-flex h-10 items-center gap-1.5 sm:gap-2 border border-slate-700 bg-slate-950 px-2.5 sm:px-3 text-xs sm:text-sm text-slate-200 transition hover:border-slate-500 active:scale-95 shrink-0"
                    type="button"
                  >
                    <Search className="h-4 w-4" />
                    <span>Preview</span>
                  </button>
                  <button
                    onClick={() => setIsSidebarOpen(!isSidebarOpen)}
                    className={`inline-flex h-10 items-center gap-1.5 border px-2.5 sm:px-3 text-xs sm:text-sm transition active:scale-95 shrink-0 ${
                      isSidebarOpen
                        ? "border-blue-500/40 bg-blue-500/15 text-blue-200"
                        : "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-500"
                    }`}
                    title={isSidebarOpen ? "Hide Roster Sidebar (Reserves, Absences, Ult)" : "Show Roster Sidebar (Reserves, Absences, Ult)"}
                    type="button"
                  >
                    {isSidebarOpen ? <PanelRightClose className="h-4 w-4" /> : <PanelRightOpen className="h-4 w-4" />}
                    <span className="hidden md:inline">{isSidebarOpen ? "Hide Sidebar" : "Show Sidebar"}</span>
                    <span className="md:hidden">Sidebar</span>
                  </button>
                  <button
                    onClick={() => setIsCompactSlots((prev) => !prev)}
                    className="inline-flex h-10 items-center gap-1.5 border border-slate-700 bg-slate-900 px-2.5 sm:px-3 text-xs sm:text-sm font-medium text-slate-300 transition hover:bg-slate-800 hover:text-white active:scale-95 shrink-0"
                    title={isCompactSlots ? "Expand slot cards to detailed edit view" : "Compress slot cards to compact single-box view"}
                    type="button"
                  >
                    {isCompactSlots ? <Maximize2 className="h-4 w-4 text-slate-400" /> : <Minimize2 className="h-4 w-4 text-slate-400" />}
                    <span>{isCompactSlots ? "Detailed Cards" : "Compact Cards"}</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
      {rosterSearch.trim() && !matchedAssignedSlot ? (
        <div className="text-sm text-rose-300">
          {rosterSearch.trim()} is not yet assigned
        </div>
      ) : null}

      <div className={`grid items-start gap-4 ${isSidebarOpen ? "lg:grid-cols-[minmax(0,1fr)_300px] xl:grid-cols-[minmax(0,1fr)_320px] 2xl:grid-cols-[minmax(0,1fr)_340px]" : "grid-cols-1"}`}>
        <div ref={boardViewportRef} className="min-w-0 overflow-x-auto pb-2">
          {(() => {
            const visibleRosters = rosters.filter((raid) => {
              if (teamViewFilter === "all") return true;
              if (matchedAssignedSlot?.raidId === raid.id) return true;
              const isEliteRaid = raid.name === "Elite Team";
              return teamViewFilter === "elite" ? isEliteRaid : !isEliteRaid;
            });
            const isSideBySideAll = visibleRosters.length >= 2;

            return (
              <div
                data-testid="roster-zoom-board"
                style={effectiveZoom !== 100 ? { zoom: effectiveZoom / 100 } : undefined}
                className={cx(
                  "w-full lg:w-max",
                  isSideBySideAll
                    ? "grid grid-cols-1 lg:grid-cols-[max-content_max-content] items-start gap-3"
                    : "space-y-4"
                )}
              >
                {visibleRosters.map((raid) => {
                  const isElite = raid.name === "Elite Team";
                  const tacticalGroups = getTacticalRaidGroups(currentWarMode, isElite, raid.parties.length);

                  return (
                    <div
                      key={raid.id}
                      className={cx(
                        isCompactSlots
                          ? "space-y-2 rounded-xl border p-2 sm:p-2.5 shadow-sm transition-colors min-w-0"
                          : "space-y-2.5 sm:space-y-4 rounded-xl border p-2 sm:p-4 shadow-sm transition-colors min-w-0",
                        isElite
                          ? "border-amber-500/40 bg-gradient-to-b from-amber-950/20 via-slate-950/60 to-slate-950/80 shadow-[0_0_25px_rgba(245,158,11,0.06)]"
                          : "border-cyan-500/40 bg-gradient-to-b from-cyan-950/20 via-slate-950/60 to-slate-950/80 shadow-[0_0_25px_rgba(6,182,212,0.06)]"
                      )}
                    >
                <div
                  className={cx(
                    "border-b pb-3 flex flex-wrap items-center justify-between gap-3",
                    isElite ? "border-amber-500/20" : "border-cyan-500/20"
                  )}
                >
                  <div className="flex items-center gap-2.5">
                    <span
                      className={cx(
                        "inline-flex items-center gap-1.5 rounded-lg px-3 py-1 font-extrabold uppercase tracking-wider text-xs border shadow-sm",
                        isElite
                          ? "bg-gradient-to-r from-amber-500/25 via-yellow-500/15 to-transparent text-amber-200 border-amber-400/40 shadow-[0_0_15px_rgba(245,158,11,0.2)]"
                          : "bg-gradient-to-r from-cyan-500/25 via-blue-500/15 to-transparent text-cyan-200 border-cyan-400/40 shadow-[0_0_15px_rgba(6,182,212,0.2)]"
                      )}
                    >
                      {isElite ? (
                        <>
                          <Star className="h-3.5 w-3.5 fill-amber-300/30 text-amber-300" />
                          <span>ELITE TEAM</span>
                        </>
                      ) : (
                        <>
                          <Shield className="h-3.5 w-3.5 text-cyan-300" />
                          <span>SUB TEAM</span>
                        </>
                      )}
                    </span>
                    <span className="text-xs font-medium text-slate-400">
                      ({raid.parties.length} squads • {raid.parties.length * 5} slots)
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleSaveRoster(isElite ? "Elite Team" : "Sub Team")}
                      disabled={isSavingRoster}
                      className={cx(
                        "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-semibold border transition active:scale-95 disabled:opacity-50",
                        isElite
                          ? "border-amber-500/50 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30 shadow-[0_0_10px_rgba(245,158,11,0.2)]"
                          : "border-cyan-500/50 bg-cyan-500/20 text-cyan-200 hover:bg-cyan-500/30 shadow-[0_0_10px_rgba(6,182,212,0.2)]"
                      )}
                    >
                      <Save className="h-3.5 w-3.5" />
                      <span>Save {isElite ? "Elite" : "Sub"}</span>
                    </button>
                    <div
                      className={cx(
                        "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-semibold border",
                        isElite
                          ? "border-amber-500/30 bg-amber-950/30 text-amber-300"
                          : "border-cyan-500/30 bg-cyan-950/30 text-cyan-300"
                      )}
                    >
                      {raid.parties.flatMap((p) => p.slots).filter((s) => s.member).length} / {raid.parties.length * 5} Total Assigned
                    </div>
                  </div>
                </div>

                {tacticalGroups.map((group) => {
                  const groupParties = group.partyNumbers
                    .map((num) => raid.parties.find((p) => p.number === num))
                    .filter((p): p is RosterParty => Boolean(p));
                  if (groupParties.length === 0) return null;

                  const groupAssignedMembers = groupParties
                    .flatMap((party) => party.slots)
                    .map((slot) => slot.member)
                    .filter((member): member is Member => Boolean(member))
                    .filter((member, index, array) => array.findIndex((entry) => entry.id === member.id) === index)
                    .sort((a, b) => a.ign.localeCompare(b.ign));

                  const groupAssignedCount = groupParties.flatMap((p) => p.slots).filter((s) => s.member).length;
                  const groupTotalSlots = groupParties.length * 5;
                  const effectiveGroupName = customGroupNames[group.id] || group.name;
                  const isEditingThisGroup = editingGroupId === group.id;

                  return (
                    <div key={group.id} className="rounded-lg border border-slate-800/90 bg-slate-900/40 overflow-hidden shadow-sm">
                      <div className={cx("border-b border-slate-800 bg-slate-950 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2", isCompactSlots ? "px-2.5 sm:px-3.5 py-1.5 sm:py-2" : "px-3 sm:px-4 py-2.5")}>
                        <div className="flex items-center justify-between sm:justify-start gap-2.5 w-full sm:w-auto">
                          <div className="flex items-center gap-2">
                            {isEditingThisGroup ? (
                              <div className="flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
                                <input
                                  id={`roster-group-rename-${group.id}`}
                                  name={`rosterGroupRename_${group.id}`}
                                  aria-label={`Rename raid group ${group.name}`}
                                  type="text"
                                  autoComplete="off"
                                  autoFocus
                                  value={editingGroupInput}
                                  onChange={(e) => setEditingGroupInput(e.target.value)}
                                  onKeyDown={(e) => {
                                    if (e.key === "Enter") {
                                      saveGroupName(group.id, editingGroupInput);
                                    } else if (e.key === "Escape") {
                                      setEditingGroupId(null);
                                    }
                                  }}
                                  placeholder={group.name}
                                  className="h-7 w-36 sm:w-48 rounded border border-amber-400/60 bg-slate-950 px-2 text-xs font-semibold text-slate-100 focus:border-amber-400 focus:outline-none focus:ring-1 focus:ring-amber-400 uppercase"
                                />
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    saveGroupName(group.id, editingGroupInput);
                                  }}
                                  title="Save raid group name"
                                  className="rounded bg-emerald-600/30 p-1 text-emerald-300 hover:bg-emerald-600/50 border border-emerald-500/30 transition active:scale-95"
                                >
                                  <Check className="h-3.5 w-3.5" />
                                </button>
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setEditingGroupId(null);
                                  }}
                                  title="Cancel"
                                  className="rounded bg-slate-800 p-1 text-slate-400 hover:text-slate-200 border border-slate-700 transition active:scale-95"
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setEditingGroupId(group.id);
                                  setEditingGroupInput(effectiveGroupName);
                                }}
                                title="Click to rename raid group"
                                className={cx(
                                  "inline-flex items-center justify-center rounded px-2.5 py-1 text-xs font-bold uppercase tracking-wider transition-all",
                                  "cursor-pointer hover:brightness-125 hover:ring-1 hover:ring-amber-400/50 active:scale-95",
                                  group.badgeClass
                                )}
                              >
                                {effectiveGroupName}
                              </button>
                            )}
                          </div>
                          <span className="sm:hidden rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-xs text-slate-300 font-medium">
                            {groupAssignedCount} / {groupTotalSlots}
                          </span>
                        </div>

                        <div className="flex items-center justify-between sm:justify-end gap-2.5 w-full sm:w-auto">
                          <label htmlFor={`roster-raid-leader-${group.id}`} className="flex items-center gap-1.5 text-xs text-slate-300 w-full sm:w-auto">
                            <Crown className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                            <span className="whitespace-nowrap font-medium text-[11px] sm:text-xs">Raid Lead</span>
                            <select
                              id={`roster-raid-leader-${group.id}`}
                              name={`rosterRaidLeader_${group.id}`}
                              value={currentRaidLeaders[group.id] ?? ""}
                              onChange={(event) => handleSelectRaidLeader(group.id, event.target.value)}
                              className="flex-1 sm:w-[160px] border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100 rounded focus:border-amber-400"
                            >
                              <option value="">Select lead</option>
                              {groupAssignedMembers.map((member) => (
                                <option key={member.id} value={member.id}>
                                  {member.ign}
                                </option>
                              ))}
                            </select>
                          </label>

                          <span className="hidden sm:inline-block rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-xs text-slate-300 font-medium whitespace-nowrap">
                            {groupAssignedCount} / {groupTotalSlots}
                          </span>
                        </div>
                      </div>

                      <div
                        className={cx(
                          isCompactSlots ? "grid gap-1.5 p-1.5 sm:p-2" : "grid gap-2 sm:gap-3 p-1.5 sm:p-3",
                          isSideBySideAll
                            ? isElite && currentWarMode === "WOE"
                              ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-[repeat(3,184px)]"
                              : groupParties.length === 3
                                ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-[repeat(3,184px)]"
                                : groupParties.length === 4
                                  ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-[repeat(4,184px)]"
                                  : "grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-[repeat(6,184px)]"
                            : groupParties.length === 3
                              ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-[repeat(3,230px)]"
                              : groupParties.length === 4
                                ? "grid-cols-1 sm:grid-cols-2 lg:grid-cols-[repeat(4,230px)]"
                                : "grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-[repeat(6,205px)]"
                        )}
                      >
                        {groupParties.map((party) => {
                          const liveMeta = computePartyMeta(party.slots);
                          const tacticalRole = getTacticalPartyRole(currentWarMode, isElite, party.number);
                          const rawCustomName = currentPartyNamesMeta?.[raid.name]?.[String(party.number)];
                          const isGlLaneName = Boolean(rawCustomName && /^(sub\s+)?(top|mid|bot|flex|squad|party\s+\d+|woe\s+elite)/i.test(rawCustomName));
                          const effectiveCustomName = currentWarMode === "WOE" && isGlLaneName ? undefined : rawCustomName;
                          const partyDisplayName = effectiveCustomName || tacticalRole;
                          const partyKey = `${raid.name}-${party.number}`;
                          const isRenamingThisParty = editingPartyKey === partyKey;
                          const partyLeaderMemberId = currentPartyLeaders[party.id];
                          const activePartyLeader = party.slots.find(
                            (s) => s.member && (partyLeaderMemberId ? s.member.id === partyLeaderMemberId : false)
                          )?.member ?? (!partyLeaderMemberId ? party.slots[0]?.member : undefined);

                          return (
                            <div
                              key={party.id}
                              onDragOver={(event) => {
                                if (draggedParty?.raidId === raid.id) {
                                  event.preventDefault();
                                }
                              }}
                              onDragEnter={() => {
                                if (draggedParty?.raidId === raid.id && draggedParty.partyId !== party.id) {
                                  setPartyDragTarget({ raidId: raid.id, partyId: party.id });
                                }
                              }}
                              onDrop={() => reorderParty({ raidId: raid.id, partyId: party.id })}
                              className={cx(
                                "border bg-slate-950/75 transition rounded-lg overflow-hidden flex flex-col min-w-0 sm:min-w-[170px]",
                                "border-slate-800",
                                partyDragTarget?.raidId === raid.id && partyDragTarget.partyId === party.id
                                  ? "border-blue-300/70 bg-blue-500/10 shadow-[0_0_28px_rgba(0,168,255,0.28)]"
                                  : "border-slate-800"
                              )}
                            >
                              <div
                                draggable={!isRenamingThisParty}
                                onDragStart={(event) => {
                                  if (isRenamingThisParty) {
                                    event.preventDefault();
                                    return;
                                  }
                                  event.stopPropagation();
                                  setDraggedParty({ raidId: raid.id, partyId: party.id });
                                  setPartyDragTarget(null);
                                  setDragged(null);
                                  setDragTarget(null);
                                  event.dataTransfer.effectAllowed = "move";
                                }}
                                onDragEnd={() => {
                                  setDraggedParty(null);
                                  setPartyDragTarget(null);
                                }}
                                className={cx(
                                  "flex items-center justify-between border-b cursor-grab active:cursor-grabbing",
                                  isCompactSlots ? "h-8 sm:h-9 px-2.5" : "h-[44px] px-3",
                                  isElite
                                    ? "border-emerald-300/30 bg-emerald-500/25"
                                    : "border-slate-800 bg-slate-900/60"
                                )}
                              >
                                {isRenamingThisParty ? (
                                  <div
                                    className="flex min-w-0 flex-1 items-center gap-1.5"
                                    onClick={(e) => e.stopPropagation()}
                                  >
                                    <input
                                      id={`roster-party-rename-${party.id}`}
                                      name={`rosterPartyRename_${party.id}`}
                                      aria-label={`Rename party ${partyDisplayName}`}
                                      type="text"
                                      autoComplete="off"
                                      autoFocus
                                      value={editingPartyInput}
                                      onChange={(e) => setEditingPartyInput(e.target.value)}
                                      onKeyDown={(e) => {
                                        if (e.key === "Enter") {
                                          savePartyRename(raid.name, party.number, editingPartyInput);
                                        } else if (e.key === "Escape") {
                                          setEditingPartyKey(null);
                                        }
                                      }}
                                      placeholder={tacticalRole}
                                      className="h-7 w-28 sm:w-36 rounded border border-amber-400/60 bg-slate-950 px-2 text-xs font-semibold text-slate-100 focus:border-amber-400 focus:outline-none focus:ring-1 focus:ring-amber-400"
                                    />
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        savePartyRename(raid.name, party.number, editingPartyInput);
                                      }}
                                      title="Save squad name"
                                      className="rounded bg-emerald-600/30 p-1 text-emerald-300 hover:bg-emerald-600/50 border border-emerald-500/30 transition active:scale-95"
                                    >
                                      <Check className="h-3.5 w-3.5" />
                                    </button>
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setEditingPartyKey(null);
                                      }}
                                      title="Cancel"
                                      className="rounded bg-slate-800 p-1 text-slate-400 hover:text-slate-200 border border-slate-700 transition active:scale-95"
                                    >
                                      <X className="h-3.5 w-3.5" />
                                    </button>
                                  </div>
                                ) : (
                                  <div className="group/partyname flex min-w-0 items-center gap-2">
                                    <GripVertical className="h-4 w-4 text-slate-500 shrink-0" />
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setEditingPartyKey(partyKey);
                                        setEditingPartyInput(effectiveCustomName || tacticalRole);
                                      }}
                                      title="Click to rename squad"
                                      className="block truncate font-semibold text-slate-100 text-sm hover:text-amber-300 cursor-pointer transition text-left"
                                    >
                                      {partyDisplayName}
                                    </button>
                                  </div>
                                )}
                                {!isRenamingThisParty && (
                                  party.slots.every((slot) => !slot.member) ? (
                                    <span
                                      title="Entire party is empty: needs 5 players"
                                      className="inline-flex shrink-0 whitespace-nowrap cursor-help items-center gap-1 rounded bg-slate-800/40 px-1.5 py-0.5 text-xs text-slate-400 border border-slate-700/50"
                                    >
                                      <X className="h-3.5 w-3.5 shrink-0" />
                                      Empty
                                    </span>
                                  ) : party.slots.some((slot) => !slot.member) ? (
                                    (() => {
                                      const missingCount = party.slots.filter((slot) => !slot.member).length;
                                      return (
                                        <span
                                          title={`${missingCount} open slot${missingCount > 1 ? "s" : ""}: needs ${missingCount} player${missingCount > 1 ? "s" : ""} to complete squad`}
                                          className="inline-flex shrink-0 whitespace-nowrap cursor-help items-center gap-1 rounded bg-amber-400/10 px-1.5 py-0.5 text-xs font-medium text-amber-300 border border-amber-400/20"
                                        >
                                          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                                          {missingCount} Open
                                        </span>
                                      );
                                    })()
                                  ) : (
                                    <span
                                      title="All five slots are filled."
                                      className="inline-flex shrink-0 whitespace-nowrap cursor-help items-center gap-1 rounded bg-emerald-400/10 px-1.5 py-0.5 text-xs font-medium text-emerald-300 border border-emerald-400/20"
                                    >
                                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                                      Full
                                    </span>
                                  )
                                )}
                              </div>

                              <div className={cx("grid grid-cols-1", isCompactSlots ? "gap-1 p-1.5" : "gap-1.5 sm:gap-2 p-1.5 sm:p-3")}>
                                {party.slots.map((slot) => {
                                  const availableMembers = [
                                    ...unassigned.filter((member) => !absentMemberIdsForSelectedEvent.has(member.id)),
                                    ...(slot.member ? [slot.member] : [])
                                  ].filter((member, index, array) => array.findIndex((entry) => entry.id === member.id) === index);

                                  return (
                                    <RosterSlotCell
                                      key={slot.id}
                                      slot={slot}
                                      cardId={`slot-card-${raid.id}-${party.id}-${slot.id}`}
                                      raidId={raid.id}
                                      partyId={party.id}
                                      allMembers={availableMembers}
                                      recommendationByMemberId={recommendationByMemberId}
                                      recommendation={slot.member ? recommendationByMemberId.get(slot.member.id) : undefined}
                                      isDragging={
                                        dragged?.raidId === raid.id &&
                                        dragged?.partyId === party.id &&
                                        dragged?.slotId === slot.id
                                      }
                                      isDropTarget={
                                        dragTarget?.raidId === raid.id &&
                                        dragTarget?.partyId === party.id &&
                                        dragTarget?.slotId === slot.id &&
                                        (Boolean(draggedBenchMember) || !(
                                          dragged?.raidId === raid.id &&
                                          dragged?.partyId === party.id &&
                                          dragged?.slotId === slot.id
                                        ))
                                      }
                                      highlighted={
                                        matchedAssignedSlot?.raidId === raid.id &&
                                        matchedAssignedSlot?.partyId === party.id &&
                                        matchedAssignedSlot?.slotId === slot.id
                                      }
                                      focused={focusedSlot?.slotId === slot.id}
                                      onFocus={() => setFocusedSlot({ raidId: raid.id, partyId: party.id, slotId: slot.id })}
                                      onDragStart={() => {
                                        setDragged({ raidId: raid.id, partyId: party.id, slotId: slot.id });
                                        setDraggedParty(null);
                                        setPartyDragTarget(null);
                                      }}
                                      onDragEnd={() => {
                                        setDragged(null);
                                        setDragTarget(null);
                                      }}
                                      onDragEnter={() => {
                                        if (!draggedParty) {
                                          setDragTarget({ raidId: raid.id, partyId: party.id, slotId: slot.id });
                                        }
                                      }}
                                      onDrop={() => {
                                        if (draggedBenchMember) {
                                          if (!slot.locked && !rosterLocked) {
                                            replaceSlotMember(
                                              { raidId: raid.id, partyId: party.id, slotId: slot.id },
                                              draggedBenchMember
                                            );
                                          }
                                          setDraggedBenchMember(null);
                                          setDragTarget(null);
                                        } else if (dragged) {
                                          if (!rosterLocked) {
                                            swapSlots({ raidId: raid.id, partyId: party.id, slotId: slot.id });
                                          }
                                        }
                                      }}
                                      onToggleLock={() =>
                                        setRosters((current) =>
                                          current.map((currentRaid) =>
                                            currentRaid.id !== raid.id
                                              ? currentRaid
                                              : {
                                                  ...currentRaid,
                                                  parties: currentRaid.parties.map((currentParty) =>
                                                    currentParty.id !== party.id
                                                      ? currentParty
                                                      : {
                                                          ...currentParty,
                                                          slots: currentParty.slots.map((currentSlot) =>
                                                            currentSlot.id === slot.id
                                                               ? { ...currentSlot, locked: !currentSlot.locked }
                                                               : currentSlot
                                                          )
                                                        }
                                                  )
                                                }
                                          )
                                        )
                                      }
                                      onAssign={(memberId) => {
                                        if (slot.locked || rosterLocked) return;
                                        replaceSlotMember(
                                          { raidId: raid.id, partyId: party.id, slotId: slot.id },
                                          activeMembers.find((member) => member.id === memberId)
                                        );
                                      }}
                                      onClear={() => {
                                        if (slot.locked || rosterLocked) return;
                                        replaceSlotMember({ raidId: raid.id, partyId: party.id, slotId: slot.id });
                                      }}
                                      rosterLocked={rosterLocked}
                                      compact={isCompactSlots}
                                      showBuild={showSlotBuilds}
                                      attendanceStatus={slot.member ? getMemberAttendance(slot.member.id).status : undefined}
                                      attendanceNote={slot.member ? getMemberAttendance(slot.member.id).note : undefined}
                                      isLeader={Boolean(
                                        slot.member && (
                                          (currentRaidLeaders[group.id] && (slot.member.id === currentRaidLeaders[group.id] || slot.member.ign.toLowerCase().trim() === currentRaidLeaders[group.id].toLowerCase().trim())) ||
                                          (currentPartyLeaders[party.id] && (slot.member.id === currentPartyLeaders[party.id] || slot.member.ign.toLowerCase().trim() === currentPartyLeaders[party.id].toLowerCase().trim()))
                                        )
                                      )}
                                      onOpenMemberDetail={(m) => setDetailMember(m)}
                                    />
                                  );
                                })}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            );
          })}
              </div>
            );
          })()}
        </div>

        {isSidebarOpen ? (
          <>
            <div
              style={{ margin: 0 }}
              className="fixed inset-0 z-40 m-0 bg-black/80 lg:hidden"
              onClick={() => setIsSidebarOpen(false)}
              aria-hidden="true"
            />
            <aside
              style={{ margin: 0 }}
              className={cx(
                "bg-slate-950 flex flex-col transition-transform duration-300",
                "lg:relative lg:bottom-auto lg:inset-x-auto lg:z-10 lg:border lg:border-slate-800 lg:sticky lg:top-28 lg:self-start lg:max-h-[calc(100vh-8rem)] lg:rounded-none lg:pb-0 lg:shadow-none",
                "fixed inset-x-0 bottom-0 z-50 max-h-[82vh] rounded-t-2xl border-t-2 border-x border-blue-500/40 shadow-[0_-12px_40px_rgba(0,0,0,0.85)] pb-5"
              )}
            >
              <div className="mx-auto my-2 h-1.5 w-12 rounded-full bg-slate-700 lg:hidden shrink-0" />
              <div className="border-b border-slate-800 p-2.5 space-y-2 shrink-0">
                <div className="flex items-center gap-1.5">
                  <div className="grid grid-cols-3 gap-1 flex-1">
                    <button
                      type="button"
                      onClick={() => setRightSidebarTab("bench")}
                      className={cx(
                        "py-1.5 px-1 text-[11px] font-semibold uppercase tracking-wider transition border text-center truncate",
                        rightSidebarTab === "bench"
                          ? "border-blue-500/60 bg-blue-500/20 text-blue-200"
                          : "border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200"
                      )}
                    >
                      Reserves ({filteredUnassigned.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setRightSidebarTab("flagged")}
                      className={cx(
                        "py-1.5 px-1 text-[11px] font-semibold uppercase tracking-wider transition border text-center truncate",
                        rightSidebarTab === "flagged"
                          ? "border-amber-500/60 bg-amber-500/20 text-amber-200"
                          : flaggedMembers.length > 0
                            ? "border-amber-500/40 bg-amber-500/10 text-amber-300 font-bold"
                            : "border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200"
                      )}
                    >
                      Absences ({flaggedMembers.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setRightSidebarTab("ult")}
                      className={cx(
                        "py-1.5 px-1 text-[11px] font-semibold uppercase tracking-wider transition border text-center truncate",
                        rightSidebarTab === "ult"
                          ? "border-amber-500/60 bg-amber-500/20 text-amber-200"
                          : "border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200"
                      )}
                    >
                      Ult ({ultStats.totalWithUlt}/{ultStats.totalMembers})
                    </button>
                  </div>
                  <button
                    type="button"
                    onClick={() => setIsSidebarOpen(false)}
                    className="flex h-8 w-8 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-400 hover:text-white transition active:scale-95 shrink-0"
                    title="Close sidebar"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
                {rightSidebarTab === "bench" ? (
                  <>
                    <p className="text-[11px] text-slate-400">
                      {focusedMember
                        ? `Targeting substitute for ${focusedMember.ign} (${formatClassLabel(focusedMember.mainClass)})`
                        : "Tap any roster slot to target matching substitutes"}
                    </p>
                    <div className="relative">
                      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                      <input
                        id="roster-bench-search"
                        name="rosterBenchSearch"
                        type="text"
                        autoComplete="off"
                        aria-label="Filter reserve members by IGN or class"
                        value={benchSearch}
                        onChange={(e) => setBenchSearch(e.target.value)}
                        placeholder="Filter reserves by IGN or class..."
                        className="h-8 w-full border border-slate-700 bg-slate-900 pl-8 pr-6 text-xs text-slate-100 placeholder:text-slate-500"
                      />
                      {benchSearch ? (
                        <button
                          type="button"
                          onClick={() => setBenchSearch("")}
                          className="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-200"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      ) : null}
                    </div>
                  </>
                ) : rightSidebarTab === "flagged" ? (
                  <p className="text-[11px] text-slate-400">
                    Members marked as Excused, Absent, or Undecided for this match.
                  </p>
                ) : (
                  <p className="text-[11px] text-slate-400">
                    Guild-wide Ultimate Skill unlock status across Elite & Sub squads.
                  </p>
                )}
              </div>

            {rightSidebarTab === "ult" ? (
              <div className="space-y-4 p-3 overflow-y-auto flex-1 text-xs">
                {/* Overview Metrics Cards */}
                <div className="space-y-2">
                  <div className="border border-slate-800 bg-slate-900/60 p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-200 text-xs uppercase tracking-wider">Elite Team (60 Cap)</span>
                      <span className="text-[10px] font-bold text-amber-300">{ultStats.elitePct}% Ult Ready</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-[11px]">
                      <div className="border border-slate-800 bg-slate-950/60 p-1.5">
                        <div className="text-slate-400 text-[10px]">With Ultimate</div>
                        <div className="font-bold text-emerald-300 text-sm">
                          {ultStats.eliteWithUlt} <span className="text-[10px] text-slate-400 font-normal">/ {ultStats.eliteTotal}</span>
                        </div>
                      </div>
                      <div className="border border-slate-800 bg-slate-950/60 p-1.5">
                        <div className="text-slate-400 text-[10px]">Without Ultimate</div>
                        <div className="font-bold text-slate-300 text-sm">{ultStats.eliteWithoutUlt}</div>
                      </div>
                    </div>
                  </div>

                  <div className="border border-slate-800 bg-slate-900/60 p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-200 text-xs uppercase tracking-wider">Sub Team (90 Cap)</span>
                      <span className="text-[10px] font-bold text-amber-300">{ultStats.subPct}% Ult Ready</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-[11px]">
                      <div className="border border-slate-800 bg-slate-950/60 p-1.5">
                        <div className="text-slate-400 text-[10px]">With Ultimate</div>
                        <div className="font-bold text-emerald-300 text-sm">
                          {ultStats.subWithUlt} <span className="text-[10px] text-slate-400 font-normal">/ {ultStats.subTotal}</span>
                        </div>
                      </div>
                      <div className="border border-slate-800 bg-slate-950/60 p-1.5">
                        <div className="text-slate-400 text-[10px]">Without Ultimate</div>
                        <div className="font-bold text-slate-300 text-sm">{ultStats.subWithoutUlt}</div>
                      </div>
                    </div>
                  </div>

                  <div className="border border-amber-500/30 bg-amber-950/20 p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-amber-200 text-xs uppercase tracking-wider">Guild Total (150 Active)</span>
                      <span className="text-[10px] font-bold text-amber-300">{ultStats.totalPct}% Ult Ready</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 text-[11px]">
                      <div className="border border-amber-500/20 bg-slate-950/60 p-1.5">
                        <div className="text-slate-400 text-[10px]">Total With Ultimate</div>
                        <div className="font-bold text-amber-300 text-sm">
                          {ultStats.totalWithUlt} <span className="text-[10px] text-slate-400 font-normal">/ {ultStats.totalMembers}</span>
                        </div>
                      </div>
                      <div className="border border-amber-500/20 bg-slate-950/60 p-1.5">
                        <div className="text-slate-400 text-[10px]">Total Without Ultimate</div>
                        <div className="font-bold text-slate-300 text-sm">{ultStats.totalWithoutUlt}</div>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Class Breakdown Table */}
                <div className="space-y-1.5">
                  <div className="text-[10px] uppercase font-semibold text-slate-400 tracking-wider">
                    Class Ult Breakdown
                  </div>
                  <div className="overflow-x-auto border border-slate-800 bg-slate-950/60">
                    <table className="w-full text-left text-[11px]">
                      <thead className="border-b border-slate-800 bg-slate-900/80 text-[10px] uppercase text-slate-400 font-semibold">
                        <tr>
                          <th className="p-1.5">Class</th>
                          <th className="p-1.5 text-center">Elite</th>
                          <th className="p-1.5 text-center">Sub</th>
                          <th className="p-1.5 text-center">Guild</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {ultStats.classBreakdowns.map((row) => (
                          <tr key={row.className} className="hover:bg-slate-900/40">
                            <td className="p-1.5 font-medium">
                              <span className={classNameTextStyles[row.className]}>
                                {formatClassLabel(row.className)}
                              </span>
                            </td>
                            <td className="p-1.5 text-center text-slate-300">
                              <span className={row.eliteWithUlt > 0 ? "font-bold text-emerald-300" : "text-slate-500"}>
                                {row.eliteWithUlt}
                              </span>
                              <span className="text-[10px] text-slate-500">/{row.eliteTotal}</span>
                            </td>
                            <td className="p-1.5 text-center text-slate-300">
                              <span className={row.subWithUlt > 0 ? "font-bold text-emerald-300" : "text-slate-500"}>
                                {row.subWithUlt}
                              </span>
                              <span className="text-[10px] text-slate-500">/{row.subTotal}</span>
                            </td>
                            <td className="p-1.5 text-center">
                              <span className={row.guildWithUlt > 0 ? "font-bold text-amber-300" : "text-slate-500"}>
                                {row.guildWithUlt}
                              </span>
                              <span className="text-[10px] text-slate-500">/{row.guildTotal}</span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            ) : rightSidebarTab === "flagged" ? (
              <div className="space-y-3 p-3 overflow-y-auto flex-1 text-xs">
                <div className="flex items-center justify-between pb-1 border-b border-slate-800">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-300">
                    Reported Absences & Undecided ({flaggedMembers.length})
                  </span>
                  <span className="text-[10px] text-slate-400">
                    {flaggedMembers.filter((f) => f.assignedSlotInfo).length} in lineup
                  </span>
                </div>

                {flaggedMembers.length === 0 ? (
                  <div className="p-6 text-center text-slate-400 border border-dashed border-slate-800 space-y-1 rounded">
                    <div className="text-emerald-400 font-semibold text-xs">No absence flags found</div>
                    <p className="text-[11px] text-slate-500">
                      No absence flags are recorded for this event. Confirm attendance with members.
                    </p>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {flaggedMembers.map((item) => (
                      <div
                        key={item.member.id}
                        className={cx(
                          "p-2.5 rounded border space-y-2 transition",
                          item.status === "Absent"
                            ? "border-rose-500/35 bg-rose-950/20"
                            : "border-amber-500/35 bg-amber-950/20"
                        )}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span
                                className="font-bold text-slate-100 hover:text-blue-300 cursor-pointer"
                                onClick={() => setDetailMember(item.member)}
                              >
                                {item.member.ign}
                              </span>
                              <ClassBadge className={item.member.mainClass} />
                              <span
                                className={cx(
                                  "rounded px-1.5 py-0.2 text-[9px] font-bold uppercase",
                                  item.status === "Absent"
                                    ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                                    : "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                                )}
                              >
                                {item.rawStatus || (item.status === "Absent" ? "Excused" : "Undecided")}
                              </span>
                            </div>
                            {item.note ? (
                              <p className="text-[11px] text-slate-400 mt-1 italic">
                                &ldquo;{item.note}&rdquo;
                              </p>
                            ) : null}
                          </div>
                        </div>

                        {/* Assignment context & 1-click substitute */}
                        <div className="flex items-center justify-between gap-2 pt-1.5 border-t border-slate-800/60 text-[11px]">
                          {item.assignedSlotInfo ? (
                            <>
                              <div className="flex items-center gap-1.5 min-w-0">
                                <span className={cx(
                                  "rounded px-1.5 py-0.2 text-[9px] font-extrabold border shrink-0",
                                  item.assignedSlotInfo.raidName === "Elite Team"
                                    ? "border-amber-400/50 bg-amber-500/20 text-amber-300 shadow-[0_0_8px_rgba(245,158,11,0.2)]"
                                    : "border-cyan-400/50 bg-cyan-500/20 text-cyan-300 shadow-[0_0_8px_rgba(6,182,212,0.2)]"
                                )}>
                                  {item.assignedSlotInfo.raidName === "Elite Team" ? "ELITE" : "SUB"}
                                </span>
                                <span className="text-slate-300 font-medium truncate text-[11px]">
                                  {item.assignedSlotInfo.role}
                                </span>
                              </div>
                              <button
                                type="button"
                                onClick={() => {
                                  if (!item.assignedSlotInfo) return;
                                  setFocusedSlot({
                                    raidId: item.assignedSlotInfo.raidId,
                                    partyId: item.assignedSlotInfo.partyId,
                                    slotId: item.assignedSlotInfo.slotId
                                  });
                                  setRightSidebarTab("bench");
                                  const cardId = `slot-card-${item.assignedSlotInfo.raidId}-${item.assignedSlotInfo.partyId}-${item.assignedSlotInfo.slotId}`;
                                  const el = document.getElementById(cardId);
                                  el?.scrollIntoView({ behavior: "smooth", block: "center" });
                                }}
                                className="shrink-0 rounded border border-blue-500/50 bg-blue-500/20 px-2 py-0.5 text-[10px] font-semibold text-blue-200 hover:bg-blue-500/30 active:scale-95 transition"
                              >
                                Replace Slot
                              </button>
                            </>
                          ) : (
                            <span className="text-slate-500 text-[10px]">In Reserves</span>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="space-y-3 p-3 overflow-y-auto flex-1 text-xs">
                <div className="flex items-center justify-between pb-1 border-b border-slate-800">
                  <span className="text-[10px] uppercase font-semibold text-slate-400 tracking-wider">
                    Available Reserves ({filteredUnassigned.length})
                  </span>
                  {focusedMember ? (
                    <span className="text-[10px] text-blue-300 font-medium">
                      Targeting {formatClassLabel(focusedMember.mainClass)}
                    </span>
                  ) : null}
                </div>

                {filteredUnassigned.length === 0 ? (
                  <div className="p-4 text-center text-slate-500 border border-dashed border-slate-800 rounded">
                    {benchSearch ? `No reserves match "${benchSearch}".` : "No reserves currently available."}
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    {filteredUnassigned.map((member) => {
                      const att = getMemberAttendance(member.id);
                      const isSameClass = Boolean(focusedMember && member.mainClass === focusedMember.mainClass);
                      const isSameRole = Boolean(focusedMember && !isSameClass && member.role === focusedMember.role);

                      return (
                        <button
                          key={member.id}
                          draggable={true}
                          onDragStart={(e) => {
                            setDraggedBenchMember(member);
                            setDragged(null);
                            e.dataTransfer.setData("text/plain", member.id);
                            e.dataTransfer.effectAllowed = "copyMove";
                          }}
                          onDragEnd={() => {
                            setDraggedBenchMember(null);
                            setDragTarget(null);
                          }}
                          onClick={() => { if (focusedSlot && !rosterLocked) replaceSlotMember(focusedSlot, member); }}
                          className={cx(
                            "flex w-full cursor-grab active:cursor-grabbing items-center justify-between gap-2 border px-2.5 py-1.5 text-left transition",
                            isSameClass
                              ? "border-emerald-500/50 bg-emerald-950/25 hover:border-emerald-400 hover:bg-emerald-900/35 ring-1 ring-emerald-400/30"
                              : isSameRole
                                ? "border-blue-500/40 bg-blue-950/20 hover:border-blue-400 hover:bg-blue-900/30"
                                : "border-slate-800 bg-slate-900/60 hover:border-slate-600 hover:bg-slate-900",
                            member.hasUltimate && "border-l-[3.5px] border-l-amber-400"
                          )}
                          title={member.hasUltimate ? `${member.ign} — Ultimate Skill Unlocked` : undefined}
                          type="button"
                        >
                          <div className="flex items-center gap-1.5 min-w-0">
                            <ClassIcon className={member.mainClass} size="w-5 h-5" />
                            <span
                              className={cx("truncate font-semibold text-xs hover:underline cursor-pointer", classNameTextStyles[member.mainClass])}
                              onClick={(e) => {
                                e.stopPropagation();
                                setDetailMember(member);
                              }}
                              title="Click to view detailed stats"
                            >
                              {member.ign}
                            </span>
                            {member.previousIgns && member.previousIgns.length > 0 ? (
                              <span
                                className="shrink-0 text-[9px] font-normal text-amber-300/80 bg-amber-500/10 px-1 py-0.2 rounded border border-amber-500/20"
                                title={`Formerly known as: ${member.previousIgns.join(", ")}`}
                              >
                                prev: {member.previousIgns.join(", ")}
                              </span>
                            ) : null}
                            <span
                              title={resolveMemberBuild(member)}
                              className={cx(
                                "shrink-0 inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 max-w-[90px] truncate",
                                classStyles[member.mainClass]
                              )}
                            >
                              <span className="truncate">{resolveMemberBuild(member)}</span>
                            </span>
                            {isSameClass ? (
                              <span className="shrink-0 rounded bg-emerald-500/20 border border-emerald-400/50 px-1 py-0.5 text-[9px] font-bold text-emerald-300">
                                ★ Same Class
                              </span>
                            ) : isSameRole ? (
                              <span className="shrink-0 rounded bg-blue-500/20 border border-blue-400/50 px-1 py-0.5 text-[9px] font-bold text-blue-300">
                                Same Role
                              </span>
                            ) : null}
                            {att.status === "Absent" ? (
                              <span
                                title={att.note ? `Absent: ${att.note}` : "Absent"}
                                className="shrink-0 rounded border border-rose-500/50 bg-rose-500/20 px-1 py-0.2 text-[9px] font-bold text-rose-300 select-none leading-none"
                              >
                                A
                              </span>
                            ) : att.status === "Undecided" ? (
                              <span
                                title="Attendance undecided"
                                className="shrink-0 rounded border border-amber-500/40 bg-amber-500/15 px-1 py-0.2 text-[9px] font-semibold text-amber-300 select-none leading-none"
                              >
                                ?
                              </span>
                            ) : null}
                          </div>
                          <span className={cx("font-semibold text-[11px]", isSameClass ? "text-emerald-300" : isSameRole ? "text-blue-300" : "text-slate-400")}>
                            {member.attendanceScore}%
                          </span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </aside>
        </>
      ) : null}
      </div>

      {detailMember ? (
        <MemberDetailModal
          member={detailMember}
          onClose={() => setDetailMember(null)}
          classBenchmarks={classBenchmarks}
          selectedEvent={selectedRosterEvent}
          attendanceRecord={
            attendanceRecords?.find((r) => r.eventId === selectedEventId && r.memberId === detailMember.id)
          }
          onUpdateAttendanceStatus={handleUpdateAttendanceFromModal}
          isSlotFocused={Boolean(focusedSlot)}
          onAssignToFocusedSlot={
            focusedSlot
              ? () => {
                  if (!rosterLocked) replaceSlotMember(focusedSlot, detailMember);
                }
              : undefined
          }
          rosters={rosters}
          warMode={currentWarMode}
          raidLeadersByGroup={raidLeadersByGroup}
          guildMembers={guildMembers}
          authUser={authUser}
          onUpdateMember={handleUpdateMemberFromModal}
        />
      ) : null}

      {showScheduleModal ? (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-4">
          <div className="w-full max-w-md border border-slate-700 bg-slate-950 p-5 shadow-2xl space-y-4">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div className="flex items-center gap-2">
                <CalendarDays className="h-5 w-5 text-blue-400" />
                <h3 className="font-semibold text-slate-100">
                  {currentWarMode === "WOE" ? "Schedule Next Siege / WOE" : "Schedule Next Guild League"}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setShowScheduleModal(false);
                  setScheduleModalError(null);
                }}
                className="text-slate-400 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="text-xs text-slate-400">
              {currentWarMode === "WOE"
                ? "Set the date for the next Sunday Siege. Copy the current lineup into a new event, then review and save it."
                : "Set the date for the next Guild League match (Tue/Thu). Copy the current lineup into a new event, then review and save it."}
            </p>

            <div className="space-y-3">
              <label htmlFor="roster-schedule-datetime" className="block space-y-1">
                <span className="text-xs uppercase tracking-wider text-slate-400">Match Date & Time</span>
                <input
                  id="roster-schedule-datetime"
                  name="rosterScheduleDatetime"
                  type="datetime-local"
                  value={nextGlDate}
                  onChange={(e) => setNextGlDate(e.target.value)}
                  className="w-full border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
                />
              </label>

              <label htmlFor="roster-schedule-title" className="block space-y-1">
                <span className="text-xs uppercase tracking-wider text-slate-400">Match Title (Optional)</span>
                <input
                  id="roster-schedule-title"
                  name="rosterScheduleTitle"
                  type="text"
                  autoComplete="off"
                  placeholder={currentWarMode === "WOE" ? "e.g. Siege" : "e.g. Guild League Match 1"}
                  value={nextGlName}
                  onChange={(e) => setNextGlName(e.target.value)}
                  className="w-full border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500"
                />
              </label>
            </div>

            {scheduleModalError && (
              <div
                data-testid="schedule-modal-error"
                className="flex items-center justify-between gap-2 border border-rose-500/40 bg-rose-950/30 p-2.5 text-xs text-rose-300 rounded"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
                  <span className="truncate">{scheduleModalError}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setScheduleModalError(null)}
                  className="text-slate-400 hover:text-white ml-2"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
              <button
                type="button"
                onClick={() => {
                  setShowScheduleModal(false);
                  setScheduleModalError(null);
                }}
                className="border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleCreateNextGl}
                disabled={isSavingRoster}
                className="inline-flex items-center gap-1.5 border border-blue-500/60 bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
              >
                {isSavingRoster ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
                <span>
                  {isSavingRoster
                    ? "Scheduling..."
                    : currentWarMode === "WOE"
                      ? "Schedule Siege & Set Active"
                      : "Schedule GL & Set Active"}
                </span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {showRosterPreview ? (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4">
          <div className="max-h-[92vh] w-full max-w-5xl sm:max-w-6xl overflow-hidden border border-slate-700 bg-slate-950 shadow-2xl flex flex-col">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-3 shrink-0">
              <div className="flex flex-wrap items-center gap-3">
                <h3 className="text-sm font-semibold text-slate-100">Roster preview</h3>
                <div className="inline-flex rounded-lg border border-slate-800 bg-slate-900/90 p-0.5">
                  <button
                    type="button"
                    onClick={() => updateWarMode("GL")}
                    className={cx(
                      "rounded-md px-3 py-1 text-xs font-semibold transition flex items-center gap-1.5",
                      currentWarMode === "GL"
                        ? "bg-emerald-500/25 text-emerald-300 border border-emerald-500/40 shadow-sm"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    <span>Guild League (Lanes)</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => updateWarMode("WOE")}
                    className={cx(
                      "rounded-md px-3 py-1 text-xs font-semibold transition flex items-center gap-1.5",
                      currentWarMode === "WOE"
                        ? "bg-indigo-500/25 text-indigo-200 border border-indigo-400/50 shadow-sm"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    <span>War of Emperium (Siege)</span>
                  </button>
                </div>
              </div>
              <button
                onClick={() => setShowRosterPreview(false)}
                className="inline-flex h-8 w-8 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-400 hover:text-white active:scale-95"
                type="button"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div ref={previewAllRef} className="max-h-[72vh] space-y-5 overflow-y-auto overflow-x-auto bg-[#030816] p-3 sm:p-4">
              <div className="border border-blue-400/25 bg-slate-900 px-3 py-2 text-sm font-semibold text-blue-200">
                {previewEventTitle}
              </div>
              {rosters[0] ? (
                <div
                  ref={previewEliteRef}
                  className={cx(
                    "overflow-hidden rounded-2xl border border-blue-300/30 bg-slate-950/95 shadow-[0_0_40px_rgba(37,99,235,0.23)]",
                    currentWarMode === "WOE" ? "min-w-[960px]" : "min-w-[720px]"
                  )}
                >
                  <div className="border-b border-relic-500/45 bg-gradient-to-r from-blue-950/60 via-blue-800/35 to-relic-700/20 px-4 py-3 text-base font-semibold tracking-wide text-slate-100">
                    ELITE SQUADS
                  </div>
                  <div>
                    {currentWarMode === "WOE" ? (
                      <div className="grid grid-cols-4 border-b border-blue-300/25">
                        <div className="col-span-2 border-r border-blue-300/25 bg-indigo-500/25 px-3 py-1.5 text-center text-xs font-black uppercase tracking-[0.12em] text-indigo-200 flex items-center justify-center gap-1.5">
                          <span>WOE RAID ELITE 1</span>
                          {currentRaidLeaders["woe-raid-elite-1"] ? (
                            <span className="text-amber-300 font-semibold flex items-center gap-1">
                              • <Crown className="h-3 w-3 inline text-amber-300" />
                              <span>{activeMembers.find((m) => m.id === currentRaidLeaders["woe-raid-elite-1"] || m.ign.toLowerCase().trim() === currentRaidLeaders["woe-raid-elite-1"].toLowerCase().trim())?.ign ?? ""}</span>
                            </span>
                          ) : null}
                        </div>
                        <div className="col-span-2 bg-rose-500/25 px-3 py-1.5 text-center text-xs font-black uppercase tracking-[0.12em] text-rose-200 flex items-center justify-center gap-1.5">
                          <span>WOE RAID ELITE 2</span>
                          {currentRaidLeaders["woe-raid-elite-2"] ? (
                            <span className="text-amber-300 font-semibold flex items-center gap-1">
                              • <Crown className="h-3 w-3 inline text-amber-300" />
                              <span>{activeMembers.find((m) => m.id === currentRaidLeaders["woe-raid-elite-2"] || m.ign.toLowerCase().trim() === currentRaidLeaders["woe-raid-elite-2"].toLowerCase().trim())?.ign ?? ""}</span>
                            </span>
                          ) : null}
                        </div>
                      </div>
                    ) : null}
                    {(currentWarMode === "WOE"
                      ? [
                          {
                            id: "woe-row-1",
                            name: "ROW 1",
                            partyNumbers: [1, 4, 7, 10]
                          },
                          {
                            id: "woe-row-2",
                            name: "ROW 2",
                            partyNumbers: [2, 5, 8, 11]
                          },
                          {
                            id: "woe-row-3",
                            name: "ROW 3",
                            partyNumbers: [3, 6, 9, 12]
                          }
                        ]
                      : getTacticalRaidGroups(currentWarMode, true, rosters[0].parties.length)
                    ).map((group, groupIdx) => {
                      const groupParties = group.partyNumbers
                        .map((num) => rosters[0].parties.find((p) => p.number === num))
                        .filter((p): p is RosterParty => Boolean(p));
                      if (groupParties.length === 0) return null;

                      return (
                        <div key={`elite-group-${group.id}`}>
                          {currentWarMode !== "WOE" ? (
                            <div className="border-b border-blue-300/25 bg-emerald-500/25 px-3 py-1.5 text-center text-xs font-bold uppercase tracking-[0.1em] text-emerald-100 flex items-center justify-center gap-1.5">
                              <span>{customGroupNames[group.id] || group.name}</span>
                              {currentRaidLeaders[group.id] ? (
                                <span className="text-amber-300 font-semibold flex items-center gap-1">
                                  • <Crown className="h-3 w-3 inline text-amber-300" />
                                  <span>{activeMembers.find((m) => m.id === currentRaidLeaders[group.id] || m.ign.toLowerCase().trim() === currentRaidLeaders[group.id].toLowerCase().trim())?.ign ?? ""}</span>
                                </span>
                              ) : null}
                            </div>
                          ) : null}
                          <div
                            className={cx(
                              "grid border-b border-blue-300/25",
                              groupParties.length === 6 ? "grid-cols-6" : groupParties.length === 3 ? "grid-cols-3" : "grid-cols-4"
                            )}
                          >
                            {groupParties.map((party) => {
                              const rawCustomName = currentPartyNamesMeta?.[rosters[0].name]?.[String(party.number)];
                              const isGlLaneName = Boolean(rawCustomName && /^(sub\s+)?(top|mid|bot|flex|squad|party\s+\d+|woe\s+elite)/i.test(rawCustomName));
                              const customName = currentWarMode === "WOE" && isGlLaneName ? undefined : rawCustomName;
                              const tacticalRole = getTacticalPartyRole(currentWarMode, true, party.number);
                              const displayName = customName && customName !== tacticalRole ? customName : tacticalRole;
                              return (
                                <div
                                  key={`elite-h-${party.id}`}
                                  className="border-r border-blue-300/25 bg-blue-600/30 px-2 py-2 text-center text-xs font-bold uppercase tracking-wider text-blue-100 last:border-r-0 truncate"
                                >
                                  {displayName}
                                </div>
                              );
                            })}
                          </div>
                          <div
                            className={cx(
                              "grid",
                              groupParties.length === 6 ? "grid-cols-6" : groupParties.length === 3 ? "grid-cols-3" : "grid-cols-4"
                            )}
                          >
                            {groupParties.map((party) => (
                              <PreviewPartyColumn
                                key={party.id}
                                party={party}
                                partyLeaderId={currentPartyLeaders[party.id]}
                                raidLeaderId={
                                  currentWarMode === "WOE"
                                    ? (party.number <= 6 ? currentRaidLeaders["woe-raid-elite-1"] : currentRaidLeaders["woe-raid-elite-2"])
                                    : currentRaidLeaders[group.id]
                                }
                                borderClass="border-r border-blue-300/25 last:border-r-0"
                                rowBorderClass="border-blue-300/15"
                              />
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null}
              {subPreviewParties.length > 0 ? (
                <div
                  ref={previewSub1Ref}
                  className="overflow-hidden rounded-2xl border border-blue-400/30 bg-slate-950/95 shadow-[0_0_40px_rgba(37,99,235,0.2)] min-w-[960px]"
                >
                  <div className="border-b border-relic-500/40 bg-gradient-to-r from-blue-800/45 via-blue-700/25 to-relic-700/20 px-4 py-3 text-base font-semibold tracking-wide text-slate-100">
                    SUB TEAM SQUADS
                  </div>
                  <div>
                    {getTacticalRaidGroups(currentWarMode, false, subPreviewParties.length).map((group) => {
                      const groupParties = group.partyNumbers
                        .map((num) => subPreviewParties.find((p) => p.number === num))
                        .filter((p): p is RosterParty => Boolean(p));
                      if (groupParties.length === 0) return null;

                      return (
                        <div key={`sub-group-${group.id}`}>
                          <div className="border-b border-blue-400/20 bg-blue-500/20 px-3 py-1.5 text-center text-xs font-bold uppercase tracking-[0.1em] text-blue-100 flex items-center justify-center gap-1.5">
                            <span>{customGroupNames[group.id] || group.name}</span>
                            {currentRaidLeaders[group.id] ? (
                              <span className="text-amber-300 font-semibold flex items-center gap-1">
                                • <Crown className="h-3 w-3 inline text-amber-300" />
                                <span>{activeMembers.find((m) => m.id === currentRaidLeaders[group.id] || m.ign.toLowerCase().trim() === currentRaidLeaders[group.id].toLowerCase().trim())?.ign ?? ""}</span>
                              </span>
                            ) : null}
                          </div>
                          <div
                            className={cx(
                              "grid border-b border-blue-400/20 last:border-b-0",
                              groupParties.length % 3 === 0
                                ? "grid-cols-3"
                                : groupParties.length === 4
                                  ? "grid-cols-4"
                                  : "grid-cols-6"
                            )}
                          >
                            {groupParties.map((party, pIdx) => {
                              const rawCustomName = currentPartyNamesMeta?.[rosters[1]?.name ?? "Sub Team"]?.[String(party.number)];
                              const isGlLaneName = Boolean(rawCustomName && /^(sub\s+)?(top|mid|bot|flex|squad|party\s+\d+|woe\s+elite)/i.test(rawCustomName));
                              const customName = currentWarMode === "WOE" && isGlLaneName ? undefined : rawCustomName;
                              const tacticalRole = getTacticalPartyRole(currentWarMode, false, party.number);
                              const displayName = customName && customName !== tacticalRole ? customName : (customName || tacticalRole);
                              const isLastInRow = pIdx % 3 === 2;
                              return (
                                <div
                                  key={`sub-party-col-${party.id}`}
                                  className={cx(
                                    "border-b border-blue-400/20",
                                    !isLastInRow && "border-r border-blue-400/20"
                                  )}
                                >
                                  <div className="border-b border-blue-400/20 bg-blue-600/30 px-2 py-2 text-center text-xs font-bold uppercase tracking-wider text-blue-100 truncate">
                                    {displayName}
                                  </div>
                                  <PreviewPartyColumn
                                    party={party}
                                    partyLeaderId={currentPartyLeaders[party.id]}
                                    raidLeaderId={currentRaidLeaders[group.id]}
                                    borderClass=""
                                    rowBorderClass="border-blue-400/15"
                                  />
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </div>
            <div className="flex flex-col sm:flex-row flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-4 py-3 shrink-0">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={exportElite}
                  disabled={isExporting}
                  className="inline-flex items-center justify-center gap-2 border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 transition hover:border-slate-500 active:scale-95 disabled:opacity-50 disabled:cursor-not-allowed"
                  type="button"
                >
                  <span>Export {currentWarMode === "WOE" ? "WOE Elite" : "GL Elite"} PNG</span>
                </button>
                {subPreviewParties.length > 0 ? (
                  <button
                    onClick={exportSub}
                    disabled={isExporting}
                    className="inline-flex items-center justify-center gap-2 border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 transition hover:border-slate-500 active:scale-95 disabled:opacity-50 disabled:cursor-not-allowed"
                    type="button"
                  >
                    <span>Export Sub Team PNG</span>
                  </button>
                ) : null}
              </div>
              <button
                onClick={exportAll}
                disabled={isExporting}
                className="inline-flex items-center justify-center gap-2 border border-relic-300/70 bg-gradient-to-r from-blue-950 via-blue-700 to-blue-500 px-4 py-2 text-sm font-semibold text-white active:scale-95 shadow-[0_0_20px_rgba(37,99,235,0.25)] hover:brightness-110 disabled:opacity-50 disabled:cursor-not-allowed"
                type="button"
              >
                <span>Export Complete {currentWarMode === "WOE" ? "WOE Siege" : "GL Lineup"} PNG</span>
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
