"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { LogOut, RefreshCw, CheckCircle, X, ChevronRight } from "lucide-react";
import type { AuthUser } from "@/src/lib/auth";
import { ThemeToggle } from "@/src/features/shared/ThemeToggle";
import type { ClassName } from "@/src/types";
import {
  CALAMITY_BOSS_TABLE,
  CANONICAL_CALAMITY_BOSSES,
  CalamityBossName,
  CalamityCoRunner,
  CalamityLeaderboardTimeframe,
  CalamityQueueEntry,
  CalamityRunnerLeaderboardEntry,
  formatTierRequirementLines,
  getCalamityBossSortIndex
} from "@/src/lib/calamity-zone";
import {
  ClassIcon,
  classStyles,
  classNameTextStyles
} from "@/src/features/shared/class-styles";
import { PortalModal } from "@/src/components/PortalModal";

function getClassText(cls: string): string {
  return classNameTextStyles[cls as ClassName] || "text-white";
}

function getClassBadge(cls: string): string {
  return classStyles[cls as ClassName] || "bg-slate-800 text-slate-200";
}

interface CallerStats {
  ign?: string;
  aggressive: number;
  defensive: number;
  gearRating: number;
  mainClass: string;
  updatedAt: string | null;
}

interface GroupedMemberQueue {
  memberKey: string;
  discordId: string;
  ign: string;
  mainClass: string;
  aggressiveStat: number;
  defensiveStat: number;
  earliestCreatedAt: string;
  entries: CalamityQueueEntry[];
  bosses: CalamityBossName[];
  allQueueIds: string[];
  hasInRun: boolean;
}

export interface CalamityZoneViewProps {
  currentUser?: AuthUser | null;
  embedded?: boolean;
  standalone?: boolean;
  onSignOut?: () => void;
}

function cx(...classes: Array<string | false | null | undefined>) {
  return classes.filter(Boolean).join(" ");
}

function getMemberKey(discordId: string, ign: string): string {
  return discordId ? `did:${discordId}` : `ign:${ign.trim().toLowerCase()}`;
}

function getBossNightmareMin(boss: string): { aggressive: number; defensive: number } {
  const lower = String(boss || "").trim().toLowerCase();
  if (lower === "amon ra" || lower === "pharaoh") {
    return { aggressive: 560, defensive: 480 };
  }
  return { aggressive: 640, defensive: 560 };
}

function getBossListNightmareMin(bosses: readonly string[]): {
  aggressive: number;
  defensive: number;
} {
  if (!bosses || bosses.length === 0) {
    return { aggressive: 640, defensive: 560 };
  }
  let maxAgg = 560;
  let maxDef = 480;
  for (const b of bosses) {
    const req = getBossNightmareMin(b);
    if (req.aggressive > maxAgg) maxAgg = req.aggressive;
    if (req.defensive > maxDef) maxDef = req.defensive;
  }
  return { aggressive: maxAgg, defensive: maxDef };
}

function getStatBadgeStyle(statValue: number, minRequired: number): string {
  return statValue >= minRequired
    ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
    : "border-rose-500/50 bg-rose-500/15 text-rose-300";
}

export function CalamityZoneView({
  currentUser,
  embedded = false,
  onSignOut
}: CalamityZoneViewProps) {
  const [entries, setEntries] = useState<CalamityQueueEntry[]>([]);
  const [myEntries, setMyEntries] = useState<CalamityQueueEntry[]>([]);
  const [myStats, setMyStats] = useState<CallerStats>({
    aggressive: 0,
    defensive: 0,
    gearRating: 0,
    mainClass: "Adventurer",
    updatedAt: null
  });
  const [canCompleteRuns, setCanCompleteRuns] = useState<boolean>(false);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);

  const [aggressiveInput, setAggressiveInput] = useState<string>("");
  const [defensiveInput, setDefensiveInput] = useState<string>("");
  const [selectedBosses, setSelectedBosses] = useState<CalamityBossName[]>([
    ...CANONICAL_CALAMITY_BOSSES
  ]);
  const [hasInitializedForm, setHasInitializedForm] = useState<boolean>(false);

  const [activeQueueTab, setActiveQueueTab] = useState<"ALL" | CalamityBossName>("ALL");
  const [activeModalMemberKey, setActiveModalMemberKey] = useState<string | null>(null);
  const [isQueueModalOpen, setIsQueueModalOpen] = useState<boolean>(false);
  const [isMinimumsModalOpen, setIsMinimumsModalOpen] = useState<boolean>(false);
  const [isTopRunnersModalOpen, setIsTopRunnersModalOpen] = useState<boolean>(false);
  const [topRunnersTab, setTopRunnersTab] = useState<"leaderboard" | "recent">(
    "leaderboard"
  );
  const [guildMembers, setGuildMembers] = useState<CalamityCoRunner[]>([]);
  const [leaderboardTimeframe, setLeaderboardTimeframe] =
    useState<CalamityLeaderboardTimeframe>("week");
  const [runnerLeaderboard, setRunnerLeaderboard] = useState<
    CalamityRunnerLeaderboardEntry[]
  >([]);
  const [runnerLeaderboardThisWeek, setRunnerLeaderboardThisWeek] = useState<
    CalamityRunnerLeaderboardEntry[]
  >([]);
  const [runnerLeaderboardAllTime, setRunnerLeaderboardAllTime] = useState<
    CalamityRunnerLeaderboardEntry[]
  >([]);
  const [recentCompletions, setRecentCompletions] = useState<CalamityQueueEntry[]>([]);
  const [retainedCoRunners, setRetainedCoRunners] = useState<CalamityCoRunner[]>([]);
  const [hasLoadedRetainedCoRunners, setHasLoadedRetainedCoRunners] =
    useState<boolean>(false);
  const [pendingCompleteRequest, setPendingCompleteRequest] = useState<{
    queueIds: string[];
    busyKey: string;
    closeMemberModal?: boolean;
  } | null>(null);
  const [coRunnerSearch, setCoRunnerSearch] = useState<string>("");
  const [isSubmittingQueue, setIsSubmittingQueue] = useState<boolean>(false);
  const [isUpdatingStatsOnly, setIsUpdatingStatsOnly] = useState<boolean>(false);
  const [actionBusyKey, setActionBusyKey] = useState<string | null>(null);
  const [selectedQueueIds, setSelectedQueueIds] = useState<string[]>([]);
  const [feedback, setFeedback] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  const hasSavedStats = myStats.aggressive > 0 && myStats.defensive > 0;

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem("cz_retained_co_runners_v1");
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          const valid: CalamityCoRunner[] = [];
          for (const item of parsed.slice(0, 4)) {
            if (item && typeof item.ign === "string" && item.ign.trim()) {
              valid.push({
                ign: item.ign.trim(),
                discordId:
                  typeof item.discordId === "string" ? item.discordId.trim() : "",
                mainClass:
                  typeof item.mainClass === "string" && item.mainClass.trim()
                    ? item.mainClass.trim()
                    : "Adventurer"
              });
            }
          }
          setRetainedCoRunners(valid);
        }
      }
    } catch {
      // ignore localStorage read errors
    } finally {
      setHasLoadedRetainedCoRunners(true);
    }
  }, []);

  useEffect(() => {
    if (!hasLoadedRetainedCoRunners) return;
    try {
      window.localStorage.setItem(
        "cz_retained_co_runners_v1",
        JSON.stringify(retainedCoRunners.slice(0, 4))
      );
    } catch {
      // ignore localStorage write errors
    }
  }, [retainedCoRunners, hasLoadedRetainedCoRunners]);

  const isAnyModalOpenRef = useRef(false);
  isAnyModalOpenRef.current = Boolean(
    isQueueModalOpen ||
      isMinimumsModalOpen ||
      isTopRunnersModalOpen ||
      activeModalMemberKey ||
      pendingCompleteRequest
  );

  const fetchQueue = useCallback(
    async (silent = false) => {
      if (!silent) {
        setIsRefreshing(true);
      }
      try {
        const res = await fetch("/api/cz/queue", {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store"
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          throw new Error(data.error || "Failed to load Calamity Zone queue");
        }

        const fetchedEntries: CalamityQueueEntry[] = Array.isArray(data.entries)
          ? data.entries
          : [];
        const fetchedMyEntries: CalamityQueueEntry[] = Array.isArray(data.myEntries)
          ? data.myEntries
          : data.myEntry
            ? [data.myEntry]
            : [];

        setEntries((prev) =>
          JSON.stringify(prev) === JSON.stringify(fetchedEntries) ? prev : fetchedEntries
        );
        setMyEntries((prev) =>
          JSON.stringify(prev) === JSON.stringify(fetchedMyEntries) ? prev : fetchedMyEntries
        );
        setCanCompleteRuns(Boolean(data.canCompleteRuns));
        if (Array.isArray(data.guildMembers)) {
          const nextGuildMembers = data.guildMembers;
          setGuildMembers((prev) =>
            JSON.stringify(prev) === JSON.stringify(nextGuildMembers) ? prev : nextGuildMembers
          );
        }
        if (Array.isArray(data.runnerLeaderboard)) {
          const nextLeaderboard = data.runnerLeaderboard;
          setRunnerLeaderboard((prev) =>
            JSON.stringify(prev) === JSON.stringify(nextLeaderboard) ? prev : nextLeaderboard
          );
        }
        if (Array.isArray(data.runnerLeaderboardThisWeek)) {
          const nextThisWeek = data.runnerLeaderboardThisWeek;
          setRunnerLeaderboardThisWeek((prev) =>
            JSON.stringify(prev) === JSON.stringify(nextThisWeek) ? prev : nextThisWeek
          );
        } else if (Array.isArray(data.runnerLeaderboard)) {
          const nextThisWeek = data.runnerLeaderboard;
          setRunnerLeaderboardThisWeek((prev) =>
            JSON.stringify(prev) === JSON.stringify(nextThisWeek) ? prev : nextThisWeek
          );
        }
        if (Array.isArray(data.runnerLeaderboardAllTime)) {
          const nextAllTime = data.runnerLeaderboardAllTime;
          setRunnerLeaderboardAllTime((prev) =>
            JSON.stringify(prev) === JSON.stringify(nextAllTime) ? prev : nextAllTime
          );
        }
        if (Array.isArray(data.recentCompletions)) {
          const nextRecent = data.recentCompletions;
          setRecentCompletions((prev) =>
            JSON.stringify(prev) === JSON.stringify(nextRecent) ? prev : nextRecent
          );
        }

        const stats: CallerStats = data.myStats ||
          data.callerStats || {
            aggressive: 0,
            defensive: 0,
            gearRating: 0,
            mainClass: "Adventurer",
            updatedAt: null
          };
        setMyStats((prev) =>
          JSON.stringify(prev) === JSON.stringify(stats) ? prev : stats
        );

        if (!hasInitializedForm) {
          if (stats.aggressive > 0) setAggressiveInput(String(stats.aggressive));
          if (stats.defensive > 0) setDefensiveInput(String(stats.defensive));
          setHasInitializedForm(true);
        }
      } catch (err: any) {
        if (!silent) {
          setFeedback({
            type: "error",
            text: err?.message || "Failed to load Calamity Zone queue"
          });
        }
      } finally {
        setIsLoading(false);
        setIsRefreshing(false);
      }
    },
    [hasInitializedForm]
  );

  useEffect(() => {
    void fetchQueue(false);
    const interval = setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") {
        return;
      }
      if (isAnyModalOpenRef.current) {
        return;
      }
      void fetchQueue(true);
    }, 25000);
    const handleVisibilityChange = () => {
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "visible" &&
        !isAnyModalOpenRef.current
      ) {
        void fetchQueue(true);
      }
    };
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", handleVisibilityChange);
    }
    return () => {
      clearInterval(interval);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", handleVisibilityChange);
      }
    };
  }, [fetchQueue]);

  const myQueuedBossSet = useMemo(() => {
    const s = new Set<CalamityBossName>();
    for (const e of myEntries) {
      for (const b of CANONICAL_CALAMITY_BOSSES) {
        if (b.toLowerCase() === String(e.bossScope || "").toLowerCase()) {
          s.add(b);
        }
      }
    }
    return s;
  }, [myEntries]);

  const isQueuedForAllBosses = myQueuedBossSet.size === CANONICAL_CALAMITY_BOSSES.length;

  const isAllBossesSelected =
    selectedBosses.length === CANONICAL_CALAMITY_BOSSES.length;

  const toggleAllBosses = () => {
    setSelectedBosses([...CANONICAL_CALAMITY_BOSSES]);
  };

  const toggleSingleBoss = (boss: CalamityBossName) => {
    setSelectedBosses((prev) => {
      if (prev.includes(boss)) {
        if (prev.length === 1) return prev;
        return prev.filter((b) => b !== boss);
      }
      return CANONICAL_CALAMITY_BOSSES.filter((b) => b === boss || prev.includes(b));
    });
  };

  const countByBoss = useMemo(() => {
    const map: Record<CalamityBossName, number> = {
      "Amon Ra": 0,
      Pharaoh: 0,
      "Bloody Knight": 0,
      "Dark Lord": 0,
      Anubis: 0
    };
    for (const entry of entries) {
      const b = entry.bossScope as CalamityBossName;
      if (b in map) {
        map[b] += 1;
      }
    }
    return map;
  }, [entries]);

  const groupedMembers = useMemo<GroupedMemberQueue[]>(() => {
    const groups = new Map<string, GroupedMemberQueue>();
    for (const entry of entries) {
      const key = getMemberKey(entry.discordId, entry.ign);
      const existing = groups.get(key);
      const bossName = CANONICAL_CALAMITY_BOSSES.find(
        (b) => b.toLowerCase() === entry.bossScope.toLowerCase()
      );
      if (!existing) {
        groups.set(key, {
          memberKey: key,
          discordId: entry.discordId,
          ign: entry.ign,
          mainClass: entry.mainClass,
          aggressiveStat: entry.aggressiveStat,
          defensiveStat: entry.defensiveStat,
          earliestCreatedAt: entry.createdAt,
          entries: [entry],
          bosses: bossName ? [bossName] : [],
          allQueueIds: [entry.id],
          hasInRun: entry.status === "In Run"
        });
      } else {
        existing.entries.push(entry);
        if (bossName && !existing.bosses.includes(bossName)) {
          existing.bosses = CANONICAL_CALAMITY_BOSSES.filter(
            (b) => b === bossName || existing.bosses.includes(b)
          );
        }
        if (!existing.allQueueIds.includes(entry.id)) {
          existing.allQueueIds.push(entry.id);
        }
        if (entry.status === "In Run") {
          existing.hasInRun = true;
        }
        if (entry.createdAt < existing.earliestCreatedAt) {
          existing.earliestCreatedAt = entry.createdAt;
        }
      }
    }
    for (const group of groups.values()) {
      group.entries.sort((a, b) => {
        const orderA = getCalamityBossSortIndex(a.bossScope);
        const orderB = getCalamityBossSortIndex(b.bossScope);
        if (orderA !== orderB) return orderA - orderB;
        return a.createdAt.localeCompare(b.createdAt);
      });
      group.allQueueIds = group.entries.map((e) => e.id);
      group.bosses = CANONICAL_CALAMITY_BOSSES.filter((b) =>
        group.entries.some((e) => e.bossScope.toLowerCase() === b.toLowerCase())
      );
    }
    return Array.from(groups.values()).sort((a, b) =>
      a.earliestCreatedAt.localeCompare(b.earliestCreatedAt)
    );
  }, [entries]);

  const activeModalGroup = useMemo(
    () => groupedMembers.find((g) => g.memberKey === activeModalMemberKey) || null,
    [groupedMembers, activeModalMemberKey]
  );

  const singleBossEntries = useMemo(() => {
    if (activeQueueTab === "ALL") return [];
    return entries
      .filter((e) => e.bossScope.toLowerCase() === activeQueueTab.toLowerCase())
      .sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  }, [entries, activeQueueTab]);

  const validateStatsInputs = (): { aggressive: number; defensive: number } | null => {
    const rawAgg = aggressiveInput.trim();
    const rawDef = defensiveInput.trim();

    const agg = rawAgg === "" && hasSavedStats ? myStats.aggressive : Number(rawAgg);
    const def = rawDef === "" && hasSavedStats ? myStats.defensive : Number(rawDef);

    if (
      !Number.isFinite(agg) ||
      !Number.isFinite(def) ||
      agg <= 0 ||
      def <= 0 ||
      agg > 100000 ||
      def > 100000
    ) {
      setFeedback({
        type: "error",
        text: hasSavedStats
          ? "Please enter valid Aggressive (A) and Defensive (D) whole numbers (or leave blank to keep your saved stats)."
          : "You must enter both Aggressive (A) and Defensive (D) stats greater than 0 before queueing."
      });
      return null;
    }
    return { aggressive: Math.round(agg), defensive: Math.round(def) };
  };

  const handleJoinOrUpdateQueue = async (e: React.FormEvent) => {
    e.preventDefault();
    setFeedback(null);
    const parsed = validateStatsInputs();
    if (!parsed) return;

    if (selectedBosses.length === 0) {
      setFeedback({
        type: "error",
        text: "Please select at least one boss (or All Bosses) to queue."
      });
      return;
    }

    setIsSubmittingQueue(true);
    try {
      const res = await fetch("/api/cz/queue", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          action: "join_queue",
          aggressive: parsed.aggressive,
          defensive: parsed.defensive,
          bosses: selectedBosses
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to join Calamity Zone queue");
      }

      setFeedback({
        type: "success",
        text: data.message || "Queue updated."
      });
      setIsQueueModalOpen(false);
      await fetchQueue(true);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err?.message || "Failed to join queue"
      });
    } finally {
      setIsSubmittingQueue(false);
    }
  };

  const handleSaveStatsOnly = async () => {
    setFeedback(null);
    const parsed = validateStatsInputs();
    if (!parsed) return;

    setIsUpdatingStatsOnly(true);
    try {
      const res = await fetch("/api/cz/queue", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          action: "update_stats",
          aggressive: parsed.aggressive,
          defensive: parsed.defensive
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to update A / D stats");
      }

      setFeedback({
        type: "success",
        text: "Saved your Aggressive (A) and Defensive (D) stats."
      });
      setIsQueueModalOpen(false);
      await fetchQueue(true);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err?.message || "Failed to update A / D stats"
      });
    } finally {
      setIsUpdatingStatsOnly(false);
    }
  };

  const handleCancelIds = async (queueIds: string[], busyKey: string) => {
    if (queueIds.length === 0) return;
    setFeedback(null);
    setActionBusyKey(busyKey);
    try {
      const res = await fetch("/api/cz/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify(
          queueIds.length === 1 ? { queueId: queueIds[0] } : { queueIds }
        )
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to cancel queue entry");
      }

      setFeedback({
        type: "success",
        text: data.message || "Cancelled queue entry."
      });
      setSelectedQueueIds((prev) => prev.filter((id) => !queueIds.includes(id)));
      await fetchQueue(true);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err?.message || "Failed to cancel queue entry"
      });
    } finally {
      setActionBusyKey(null);
    }
  };

  const openCompleteRunModal = (
    queueIds: string[],
    busyKey: string,
    closeMemberModal = false
  ) => {
    if (queueIds.length === 0) return;
    setCoRunnerSearch("");
    setPendingCompleteRequest({
      queueIds,
      busyKey,
      closeMemberModal
    });
  };

  const handleRunnerCompleteIds = async (
    queueIds: string[],
    action: "start_run" | "complete",
    busyKey: string,
    coRunnersToSend: CalamityCoRunner[] = [],
    closeMemberModal = false
  ) => {
    if (queueIds.length === 0) return;
    setFeedback(null);
    setActionBusyKey(busyKey);
    try {
      const res = await fetch("/api/cz/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          queueIds,
          action,
          coRunners: coRunnersToSend
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to update run status");
      }

      setFeedback({
        type: "success",
        text: data.message || "Run completed."
      });
      setSelectedQueueIds((prev) => prev.filter((id) => !queueIds.includes(id)));
      setPendingCompleteRequest(null);
      if (closeMemberModal) {
        setActiveModalMemberKey(null);
      }
      await fetchQueue(true);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err?.message || "Failed to update run status"
      });
    } finally {
      setActionBusyKey(null);
    }
  };

  const toggleSelectQueueIds = (ids: string[]) => {
    setSelectedQueueIds((prev) => {
      const allPresent = ids.every((id) => prev.includes(id));
      if (allPresent) {
        return prev.filter((id) => !ids.includes(id));
      }
      const next = [...prev];
      for (const id of ids) {
        if (!next.includes(id)) next.push(id);
      }
      return next.slice(0, 25);
    });
  };

  const isOwnedByCaller = (discordId: string, ign: string) =>
    Boolean(
      (currentUser?.discordId && discordId === currentUser.discordId) ||
        ((currentUser?.ign || myStats.ign) &&
          ign.trim().toLowerCase() ===
            String(currentUser?.ign || myStats.ign || "")
              .trim()
              .toLowerCase())
    );

  const callerMainClass = myStats.mainClass || "Adventurer";
  const callerIgn = currentUser?.ign || myStats.ign || "Member";

  return (
    <div className={embedded ? "" : "min-h-screen bg-[#050811] text-slate-100"}>
      {!embedded ? (
        <header className="border-b border-slate-800 bg-[#080d1a] px-2.5 py-2 sm:px-6 sm:py-4">
          <div className="mx-auto flex flex-wrap max-w-6xl items-center justify-between gap-2">
            <div className="flex items-center gap-2 sm:gap-3 min-w-0">
              <Link
                href="/"
                title="Go to Dashboard / Portal"
                className="flex items-center justify-center h-8 w-8 sm:h-10 sm:w-10 shrink-0 select-none hover:opacity-90 transition"
              >
                <img
                  src="/lunaris-logo-transparent.png"
                  alt="LUNARIS Crest"
                  className="h-8 w-8 sm:h-10 sm:w-10 object-contain drop-shadow-[0_0_10px_rgba(234,179,8,0.35)]"
                />
              </Link>
              <div className="min-w-0">
                <div className="flex items-center gap-1 sm:gap-2 font-mono text-[9px] sm:text-[11px] font-semibold uppercase tracking-normal sm:tracking-wider text-slate-400 whitespace-nowrap">
                  <Link href="/" title="Go to Dashboard / Portal" className="hover:text-white transition">
                    LUNARIS
                  </Link>
                  <span>/</span>
                  <span className="text-amber-300 font-bold">CALAMITY ZONE</span>
                </div>
                <h1 className="mt-1 leading-normal text-sm sm:text-base font-bold text-white flex items-center gap-1.5 sm:gap-2 flex-wrap">
                  <span className={cx("truncate", getClassText(callerMainClass))}>
                    {callerIgn}
                  </span>
                  {callerMainClass && callerMainClass !== "Adventurer" ? (
                    <span
                      className={cx(
                        "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] sm:text-xs font-semibold ring-1 whitespace-nowrap",
                        getClassBadge(callerMainClass)
                      )}
                    >
                      <ClassIcon
                        className={callerMainClass as ClassName}
                        size="w-3 h-3 sm:w-3.5 sm:h-3.5"
                      />
                      <span>{callerMainClass}</span>
                    </span>
                  ) : null}
                </h1>
              </div>
            </div>

            <div className="flex items-center gap-1 sm:gap-3 shrink-0">
              <ThemeToggle />
              <div className="hidden text-right text-xs md:block">
                <div className="font-semibold text-slate-300">
                  {currentUser?.discordName || (currentUser?.username ? `@${currentUser.username}` : "")}
                </div>
                <div className="text-[10px] text-slate-500">Verified Guild Member</div>
              </div>
              <Link
                href="/"
                className="inline-flex items-center gap-1 border border-slate-700 bg-slate-900 px-2 sm:px-3 py-1 sm:py-1.5 text-[10px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded transition whitespace-nowrap"
              >
                Portal
              </Link>
              <button
                type="button"
                onClick={() => fetchQueue(false)}
                disabled={isRefreshing}
                title="Refresh queue"
                className="inline-flex items-center gap-1.5 border border-slate-700 bg-slate-900 p-1.5 sm:px-3 sm:py-1.5 text-[11px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded transition cursor-pointer disabled:opacity-50 whitespace-nowrap"
              >
                <RefreshCw className={cx("h-3.5 w-3.5", isRefreshing && "animate-spin")} />
                <span className="hidden sm:inline">Refresh</span>
              </button>
              {onSignOut ? (
                <button
                  type="button"
                  onClick={onSignOut}
                  title="Sign out"
                  className="inline-flex items-center gap-1.5 border border-slate-700 bg-slate-900 p-1.5 sm:px-3 sm:py-1.5 text-[11px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded transition cursor-pointer whitespace-nowrap"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Sign Out</span>
                </button>
              ) : null}
            </div>
          </div>
        </header>
      ) : null}

      <div className={embedded ? "space-y-4 sm:space-y-6" : "mx-auto max-w-6xl px-2.5 py-4 sm:px-4 sm:py-8 space-y-4 sm:space-y-6"}>
        {feedback ? (
          <div
            className={cx(
              "p-3 text-xs rounded border flex items-center justify-between",
              feedback.type === "success"
                ? "border-emerald-500/40 bg-emerald-950/20 text-emerald-300"
                : "border-rose-500/40 bg-rose-950/20 text-rose-300"
            )}
          >
            <span>{feedback.text}</span>
            <button
              type="button"
              onClick={() => setFeedback(null)}
              className="text-slate-400 hover:text-white ml-3"
              aria-label="Dismiss notification"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : null}

        {/* Compact Top Command Strip — Live Status Pills & 1-Click Actions */}
        {(() => {
          const callerBossList =
            myQueuedBossSet.size > 0
              ? Array.from(myQueuedBossSet)
              : CANONICAL_CALAMITY_BOSSES;
          const callerMin = getBossListNightmareMin(callerBossList);

          return (
            <div className="border border-slate-800 bg-[#090e1c] px-3 py-2.5 sm:px-4 sm:py-3 rounded-lg flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 text-xs">
                <span
                  title={
                    myStats.aggressive > 0
                      ? `Nightmare Min: A ${callerMin.aggressive}`
                      : undefined
                  }
                  className={cx(
                    "inline-flex items-center gap-1 rounded border px-2 py-1 font-mono text-[11px] sm:text-xs whitespace-nowrap",
                    myStats.aggressive > 0
                      ? getStatBadgeStyle(myStats.aggressive, callerMin.aggressive)
                      : "border-slate-800 bg-slate-950 text-slate-300"
                  )}
                >
                  <span className="font-sans opacity-80">Aggressive:</span>
                  <span className="font-bold">
                    {myStats.aggressive > 0 ? `A ${myStats.aggressive}` : "Not Set"}
                  </span>
                </span>

                <span
                  title={
                    myStats.defensive > 0
                      ? `Nightmare Min: D ${callerMin.defensive}`
                      : undefined
                  }
                  className={cx(
                    "inline-flex items-center gap-1 rounded border px-2 py-1 font-mono text-[11px] sm:text-xs whitespace-nowrap",
                    myStats.defensive > 0
                      ? getStatBadgeStyle(myStats.defensive, callerMin.defensive)
                      : "border-slate-800 bg-slate-950 text-slate-300"
                  )}
                >
                  <span className="font-sans opacity-80">Defensive:</span>
                  <span className="font-bold">
                    {myStats.defensive > 0 ? `D ${myStats.defensive}` : "Not Set"}
                  </span>
                </span>

                <span className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-950 px-2 py-1 text-[11px] sm:text-xs whitespace-nowrap">
                  <span className="text-slate-400">Status:</span>
                  <span
                    className={cx(
                      "font-bold",
                      myQueuedBossSet.size > 0 ? "text-emerald-300" : "text-slate-300"
                    )}
                  >
                    {myQueuedBossSet.size === 0
                      ? "Not Queued"
                      : myQueuedBossSet.size === 5
                        ? "All 5 Bosses"
                        : `${myQueuedBossSet.size} Boss(es)`}
                  </span>
                </span>

                <span className="hidden xl:inline-flex items-center gap-1.5 rounded border border-amber-500/25 bg-amber-950/15 px-2.5 py-1 text-[11px] text-slate-300 whitespace-nowrap">
                  <span className="font-semibold text-amber-300">Nightmare Min:</span>
                  <span className="font-mono text-amber-200">Amon/Pharaoh A 560 | D 480</span>
                  <span className="text-slate-600">•</span>
                  <span className="font-mono text-amber-200">BK/DL/Anubis A 640 | D 560</span>
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={() => {
                    setSelectedBosses(
                      myQueuedBossSet.size > 0
                        ? CANONICAL_CALAMITY_BOSSES.filter((b) => myQueuedBossSet.has(b))
                        : [...CANONICAL_CALAMITY_BOSSES]
                    );
                    setIsQueueModalOpen(true);
                  }}
                  className="border border-amber-400/80 bg-gradient-to-r from-amber-500 to-amber-600 px-3.5 py-1.5 text-xs font-bold uppercase tracking-wider text-slate-950 shadow-[0_0_12px_rgba(245,158,11,0.2)] hover:from-amber-400 hover:to-amber-500 active:scale-95 transition cursor-pointer rounded whitespace-nowrap"
                >
                  {myEntries.length > 0 ? "Update Queue" : "Queue"}
                </button>

                {myEntries.length > 0 ? (
                  <button
                    type="button"
                    onClick={() =>
                      handleCancelIds(
                        myEntries.map((e) => e.id),
                        "cancel-all-mine"
                      )
                    }
                    disabled={actionBusyKey === "cancel-all-mine"}
                    className="border border-rose-500/40 bg-rose-950/20 px-3 py-1.5 text-xs font-semibold text-rose-300 hover:bg-rose-950/40 transition cursor-pointer disabled:opacity-50 rounded whitespace-nowrap"
                  >
                    {actionBusyKey === "cancel-all-mine" ? "Cancelling..." : "Cancel"}
                  </button>
                ) : null}

                <button
                  type="button"
                  onClick={() => setIsTopRunnersModalOpen(true)}
                  className="border border-amber-500/40 bg-amber-950/20 px-3 py-1.5 text-xs font-semibold text-amber-300 hover:border-amber-400 hover:bg-amber-950/35 transition cursor-pointer rounded whitespace-nowrap"
                >
                  Top Runners
                  {runnerLeaderboardThisWeek.length > 0
                    ? ` (${runnerLeaderboardThisWeek.length})`
                    : runnerLeaderboardAllTime.length > 0
                      ? ` (${runnerLeaderboardAllTime.length})`
                      : runnerLeaderboard.length > 0
                        ? ` (${runnerLeaderboard.length})`
                        : ""}
                </button>

                <button
                  type="button"
                  onClick={() => setIsMinimumsModalOpen(true)}
                  className="border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-300 hover:border-slate-600 hover:text-white transition cursor-pointer rounded whitespace-nowrap"
                >
                  Stat Minimums
                </button>
              </div>
            </div>
          );
        })()}

        {/* Live Per-Boss Queue Card */}
        <div className="border border-slate-800 bg-[#090e1c] p-4 sm:p-5 rounded-lg">
          <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h3 className="text-sm font-semibold text-white">
                Live Nightmare Queue
              </h3>
              <p className="text-xs text-slate-400 mt-0.5">
                Click or tap any member row to open their full boss queue & actions modal.
              </p>
            </div>

            {canCompleteRuns && selectedQueueIds.length > 0 ? (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() =>
                    openCompleteRunModal(selectedQueueIds, "batch-complete", false)
                  }
                  disabled={actionBusyKey === "batch-complete"}
                  className="border border-emerald-500/50 bg-emerald-950/30 px-3 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-900/40 rounded transition cursor-pointer disabled:opacity-50"
                >
                  Done Selected ({selectedQueueIds.length})
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedQueueIds([])}
                  className="border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-400 hover:text-white rounded transition cursor-pointer"
                >
                  Clear
                </button>
              </div>
            ) : null}
          </div>

          {/* Per-Boss Filter Tabs */}
          <div className="mt-3 sm:mt-4 flex flex-wrap gap-1.5 md:gap-0 md:border-b border-slate-800 text-[11px] sm:text-xs font-semibold">
            <button
              type="button"
              onClick={() => setActiveQueueTab("ALL")}
              className={cx(
                "flex-auto md:flex-initial flex items-center justify-center gap-1 px-2.5 py-1.5 md:px-4 md:py-2.5 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer",
                activeQueueTab === "ALL"
                  ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                  : "border-slate-800 bg-slate-950/80 md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
              )}
            >
              <span className="md:hidden">All ({groupedMembers.length})</span>
              <span className="hidden md:inline">All Bosses ({groupedMembers.length})</span>
            </button>
            {CANONICAL_CALAMITY_BOSSES.map((boss) => (
              <button
                key={boss}
                type="button"
                onClick={() => setActiveQueueTab(boss)}
                className={cx(
                  "flex-auto md:flex-initial flex items-center justify-center gap-1 px-2.5 py-1.5 md:px-4 md:py-2.5 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer",
                  activeQueueTab === boss
                    ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                    : "border-slate-800 bg-slate-950/80 md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
                )}
              >
                <span>{boss}</span>
                <span>({countByBoss[boss]})</span>
              </button>
            ))}
          </div>

          {isLoading ? (
            <div className="py-10 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
              <RefreshCw className="w-4 h-4 animate-spin text-amber-400" />
              <span>Loading Calamity Zone queue...</span>
            </div>
          ) : activeQueueTab === "ALL" ? (
            groupedMembers.length === 0 ? (
              <div className="py-10 text-center text-xs text-slate-500">
                No members are currently queued for Nightmare Calamity Zone.
              </div>
            ) : (
              <>
                {/* Mobile Compact List (< md) — Zero Horizontal Cutoff, Tap Anywhere to Open Modal */}
                <div className="mt-3 space-y-2 md:hidden">
                  {groupedMembers.map((group, idx) => {
                    const isMine = isOwnedByCaller(group.discordId, group.ign);
                    const groupMin = getBossListNightmareMin(
                      group.entries.map((e) => e.bossScope)
                    );
                    const bossCountLabel =
                      group.entries.length === 5
                        ? "All 5 Bosses"
                        : `${group.entries.length} Boss${group.entries.length > 1 ? "es" : ""}`;
                    return (
                      <div
                        key={group.memberKey}
                        role="button"
                        tabIndex={0}
                        onClick={() => setActiveModalMemberKey(group.memberKey)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setActiveModalMemberKey(group.memberKey);
                          }
                        }}
                        className={cx(
                          "rounded border p-2.5 space-y-1.5 transition cursor-pointer active:scale-[0.99] overflow-hidden",
                          isMine
                            ? "border-amber-500/40 bg-amber-950/15 hover:bg-amber-950/25"
                            : "border-slate-800 bg-slate-950/70 hover:border-slate-700 hover:bg-slate-900/60"
                        )}
                      >
                        <div className="flex items-center justify-between gap-2 min-w-0">
                          <div className="flex items-center gap-2 min-w-0 flex-1">
                            <span className="font-mono text-xs font-bold text-slate-400 shrink-0">
                              #{idx + 1}
                            </span>
                            <span
                              className={cx(
                                "text-sm font-bold truncate",
                                getClassText(group.mainClass)
                              )}
                            >
                              {group.ign}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5 shrink-0">
                            <span
                              className={cx(
                                "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 whitespace-nowrap",
                                getClassBadge(group.mainClass)
                              )}
                            >
                              <ClassIcon
                                className={group.mainClass as ClassName}
                                size="w-3 h-3"
                              />
                              <span>{group.mainClass}</span>
                            </span>
                            <ChevronRight className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-1.5 min-w-0">
                          <div className="flex items-center gap-1.5 font-mono text-[10px]">
                            <span
                              title={`Nightmare Min: A ${groupMin.aggressive}`}
                              className={cx(
                                "border px-1.5 py-0.5 font-semibold rounded whitespace-nowrap",
                                getStatBadgeStyle(group.aggressiveStat, groupMin.aggressive)
                              )}
                            >
                              A {group.aggressiveStat}
                            </span>
                            <span
                              title={`Nightmare Min: D ${groupMin.defensive}`}
                              className={cx(
                                "border px-1.5 py-0.5 font-semibold rounded whitespace-nowrap",
                                getStatBadgeStyle(group.defensiveStat, groupMin.defensive)
                              )}
                            >
                              D {group.defensiveStat}
                            </span>
                          </div>
                          <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200 whitespace-nowrap shrink-0">
                            {bossCountLabel}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Desktop Table (>= md) — Clicking Any Row Also Opens Member Modal */}
                <div className="mt-4 hidden md:block overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                      <tr>
                        {canCompleteRuns ? <th className="px-3 py-2.5 w-10">Pick</th> : null}
                        <th className="px-3 py-2.5">#</th>
                        <th className="px-3 py-2.5">Member</th>
                        <th className="px-3 py-2.5">Class</th>
                        <th className="px-3 py-2.5">Aggressive (A)</th>
                        <th className="px-3 py-2.5">Defensive (D)</th>
                        <th className="px-3 py-2.5">Queued Bosses</th>
                        <th className="px-3 py-2.5 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 text-slate-300">
                      {groupedMembers.map((group, idx) => {
                        const isMine = isOwnedByCaller(group.discordId, group.ign);
                        const isSelected = group.allQueueIds.every((id) =>
                          selectedQueueIds.includes(id)
                        );
                        const busyKey = `group-${group.memberKey}`;
                        const groupMin = getBossListNightmareMin(
                          group.entries.map((e) => e.bossScope)
                        );

                        return (
                          <tr
                            key={group.memberKey}
                            onClick={() => setActiveModalMemberKey(group.memberKey)}
                            className={cx(
                              "hover:bg-slate-900/50 transition cursor-pointer",
                              isMine && "bg-amber-950/10"
                            )}
                          >
                            {canCompleteRuns ? (
                              <td
                                className="px-3 py-3"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <input
                                  id={`cz-select-group-${idx}`}
                                  name={`czSelectGroup_${idx}`}
                                  type="checkbox"
                                  aria-label={`Select ${group.ign}`}
                                  checked={isSelected}
                                  onChange={() => toggleSelectQueueIds(group.allQueueIds)}
                                  className="h-4 w-4 accent-amber-500 rounded cursor-pointer"
                                />
                              </td>
                            ) : null}
                            <td className="px-3 py-3 font-mono font-semibold text-slate-400">
                              #{idx + 1}
                            </td>
                            <td className="px-3 py-3 font-semibold">
                              <span
                                className={cx(
                                  "underline-offset-2 hover:underline",
                                  getClassText(group.mainClass)
                                )}
                              >
                                {group.ign}
                              </span>
                            </td>
                            <td className="px-3 py-3">
                              <span
                                className={cx(
                                  "inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-xs font-semibold ring-1",
                                  getClassBadge(group.mainClass)
                                )}
                              >
                                <ClassIcon
                                  className={group.mainClass as ClassName}
                                  size="w-3.5 h-3.5"
                                />
                                <span>{group.mainClass}</span>
                              </span>
                            </td>
                            <td className="px-3 py-3 font-mono">
                              <span
                                title={`Nightmare Min: A ${groupMin.aggressive}`}
                                className={cx(
                                  "border px-2 py-0.5 font-semibold rounded",
                                  getStatBadgeStyle(group.aggressiveStat, groupMin.aggressive)
                                )}
                              >
                                A {group.aggressiveStat}
                              </span>
                            </td>
                            <td className="px-3 py-3 font-mono">
                              <span
                                title={`Nightmare Min: D ${groupMin.defensive}`}
                                className={cx(
                                  "border px-2 py-0.5 font-semibold rounded",
                                  getStatBadgeStyle(group.defensiveStat, groupMin.defensive)
                                )}
                              >
                                D {group.defensiveStat}
                              </span>
                            </td>
                            <td className="px-3 py-3">
                              <div className="flex flex-wrap gap-1.5">
                                {group.entries.map((entry) => {
                                  const bossMin = getBossNightmareMin(entry.bossScope);
                                  const meetsBossMin =
                                    group.defensiveStat >= bossMin.defensive &&
                                    group.aggressiveStat >= bossMin.aggressive;

                                  return (
                                    <span
                                      key={entry.id}
                                      title={`Nightmare Min for ${entry.bossScope}: A ${bossMin.aggressive} | D ${bossMin.defensive}`}
                                      className={cx(
                                        "inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium",
                                        meetsBossMin
                                          ? "border-emerald-500/40 bg-emerald-950/20 text-emerald-200"
                                          : "border-rose-500/40 bg-rose-950/20 text-rose-200"
                                      )}
                                    >
                                      <span>{entry.bossScope}</span>
                                      {canCompleteRuns ? (
                                        <button
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            openCompleteRunModal(
                                              [entry.id],
                                              `done-${entry.id}`,
                                              false
                                            );
                                          }}
                                          disabled={actionBusyKey === `done-${entry.id}`}
                                          title={`Mark ${entry.bossScope} Done for ${group.ign}`}
                                          className="text-emerald-400 hover:text-emerald-300 ml-0.5 cursor-pointer"
                                        >
                                          <CheckCircle className="w-3 h-3" />
                                        </button>
                                      ) : null}
                                      {isMine ? (
                                        <button
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            void handleCancelIds([entry.id], `cancel-${entry.id}`);
                                          }}
                                          disabled={actionBusyKey === `cancel-${entry.id}`}
                                          title={`Cancel ${entry.bossScope}`}
                                          className="text-rose-400 hover:text-rose-300 ml-0.5 cursor-pointer"
                                        >
                                          <X className="w-3 h-3" />
                                        </button>
                                      ) : null}
                                    </span>
                                  );
                                })}
                              </div>
                            </td>
                            <td
                              className="px-3 py-3 text-right"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <div className="flex items-center justify-end gap-2">
                                {canCompleteRuns ? (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      openCompleteRunModal(
                                        group.allQueueIds,
                                        busyKey,
                                        false
                                      )
                                    }
                                    disabled={actionBusyKey === busyKey}
                                    className="min-h-[36px] sm:min-h-0 border border-emerald-500/50 bg-emerald-950/30 px-3 py-1.5 sm:px-2.5 sm:py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-900/40 hover:border-emerald-400 disabled:opacity-50 rounded transition-colors cursor-pointer"
                                  >
                                    {actionBusyKey === busyKey ? "Saving..." : "Done"}
                                  </button>
                                ) : null}
                                {isMine || canCompleteRuns ? (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      handleCancelIds(group.allQueueIds, `cancel-${busyKey}`)
                                    }
                                    disabled={actionBusyKey === `cancel-${busyKey}`}
                                    className="min-h-[36px] sm:min-h-0 border border-rose-500/40 bg-rose-950/20 px-3 py-1.5 sm:px-2.5 sm:py-1 text-[11px] text-rose-300 hover:bg-rose-950/40 disabled:opacity-50 rounded transition-colors cursor-pointer"
                                  >
                                    {actionBusyKey === `cancel-${busyKey}`
                                      ? "Cancelling..."
                                      : "Cancel"}
                                  </button>
                                ) : null}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </>
            )
          ) : singleBossEntries.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-500">
              No members are currently queued for {activeQueueTab}.
            </div>
          ) : (
            <>
              {/* Mobile Compact List for Single Boss (< md) */}
              <div className="mt-3 space-y-2 md:hidden">
                {singleBossEntries.map((entry, idx) => {
                  const isMine = isOwnedByCaller(entry.discordId, entry.ign);
                  const memberKey = getMemberKey(entry.discordId, entry.ign);
                  const bossMin = getBossNightmareMin(entry.bossScope);
                  const meetsBossMin =
                    entry.defensiveStat >= bossMin.defensive &&
                    entry.aggressiveStat >= bossMin.aggressive;

                  return (
                    <div
                      key={entry.id}
                      role="button"
                      tabIndex={0}
                      onClick={() => setActiveModalMemberKey(memberKey)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setActiveModalMemberKey(memberKey);
                        }
                      }}
                      className={cx(
                        "rounded border p-2.5 space-y-1.5 transition cursor-pointer active:scale-[0.99] overflow-hidden",
                        isMine
                          ? "border-amber-500/40 bg-amber-950/15 hover:bg-amber-950/25"
                          : "border-slate-800 bg-slate-950/70 hover:border-slate-700 hover:bg-slate-900/60"
                      )}
                    >
                      <div className="flex items-center justify-between gap-2 min-w-0">
                        <div className="flex items-center gap-2 min-w-0 flex-1">
                          <span className="font-mono text-xs font-bold text-slate-400 shrink-0">
                            #{idx + 1}
                          </span>
                          <span
                            className={cx(
                              "text-sm font-bold truncate",
                              getClassText(entry.mainClass)
                            )}
                          >
                            {entry.ign}
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <span
                            className={cx(
                              "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 whitespace-nowrap",
                              getClassBadge(entry.mainClass)
                            )}
                          >
                            <ClassIcon
                              className={entry.mainClass as ClassName}
                              size="w-3 h-3"
                            />
                            <span>{entry.mainClass}</span>
                          </span>
                          <ChevronRight className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-1.5 min-w-0">
                        <div className="flex items-center gap-1.5 font-mono text-[10px]">
                          <span
                            title={`Nightmare Min for ${entry.bossScope}: A ${bossMin.aggressive}`}
                            className={cx(
                              "border px-1.5 py-0.5 font-semibold rounded whitespace-nowrap",
                              getStatBadgeStyle(entry.aggressiveStat, bossMin.aggressive)
                            )}
                          >
                            A {entry.aggressiveStat}
                          </span>
                          <span
                            title={`Nightmare Min for ${entry.bossScope}: D ${bossMin.defensive}`}
                            className={cx(
                              "border px-1.5 py-0.5 font-semibold rounded whitespace-nowrap",
                              getStatBadgeStyle(entry.defensiveStat, bossMin.defensive)
                            )}
                          >
                            D {entry.defensiveStat}
                          </span>
                        </div>
                        <span
                          className={cx(
                            "rounded border px-1.5 py-0.5 text-[10px] font-semibold whitespace-nowrap shrink-0",
                            meetsBossMin
                              ? "border-emerald-500/40 bg-emerald-950/20 text-emerald-200"
                              : "border-rose-500/40 bg-rose-950/20 text-rose-200"
                          )}
                        >
                          {entry.bossScope}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Desktop Table for Single Boss (>= md) */}
              <div className="mt-4 hidden md:block overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                    <tr>
                      {canCompleteRuns ? <th className="px-3 py-2.5 w-10">Pick</th> : null}
                      <th className="px-3 py-2.5">#</th>
                      <th className="px-3 py-2.5">Member</th>
                      <th className="px-3 py-2.5">Class</th>
                      <th className="px-3 py-2.5">Aggressive (A)</th>
                      <th className="px-3 py-2.5">Defensive (D)</th>
                      <th className="px-3 py-2.5">Boss</th>
                      <th className="px-3 py-2.5 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 text-slate-300">
                    {singleBossEntries.map((entry, idx) => {
                      const isMine = isOwnedByCaller(entry.discordId, entry.ign);
                      const isSelected = selectedQueueIds.includes(entry.id);
                      const busyKey = `row-${entry.id}`;
                      const memberKey = getMemberKey(entry.discordId, entry.ign);
                      const bossMin = getBossNightmareMin(entry.bossScope);

                      return (
                        <tr
                          key={entry.id}
                          onClick={() => setActiveModalMemberKey(memberKey)}
                          className={cx(
                            "hover:bg-slate-900/50 transition cursor-pointer",
                            isMine && "bg-amber-950/10"
                          )}
                        >
                          {canCompleteRuns ? (
                            <td
                              className="px-3 py-3"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <input
                                id={`cz-select-${entry.id}`}
                                name={`czSelect_${entry.id}`}
                                type="checkbox"
                                aria-label={`Select ${entry.ign} for ${entry.bossScope}`}
                                checked={isSelected}
                                onChange={() => toggleSelectQueueIds([entry.id])}
                                className="h-4 w-4 accent-amber-500 rounded cursor-pointer"
                              />
                            </td>
                          ) : null}
                          <td className="px-3 py-3 font-mono font-semibold text-slate-400">
                            #{idx + 1}
                          </td>
                          <td className="px-3 py-3 font-semibold">
                            <span
                              className={cx(
                                "underline-offset-2 hover:underline",
                                getClassText(entry.mainClass)
                              )}
                            >
                              {entry.ign}
                            </span>
                          </td>
                          <td className="px-3 py-3">
                            <span
                              className={cx(
                                "inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-xs font-semibold ring-1",
                                getClassBadge(entry.mainClass)
                              )}
                            >
                              <ClassIcon
                                className={entry.mainClass as ClassName}
                                size="w-3.5 h-3.5"
                              />
                              <span>{entry.mainClass}</span>
                            </span>
                          </td>
                          <td className="px-3 py-3 font-mono">
                            <span
                              title={`Nightmare Min for ${entry.bossScope}: A ${bossMin.aggressive}`}
                              className={cx(
                                "border px-2 py-0.5 font-semibold rounded",
                                getStatBadgeStyle(entry.aggressiveStat, bossMin.aggressive)
                              )}
                            >
                              A {entry.aggressiveStat}
                            </span>
                          </td>
                          <td className="px-3 py-3 font-mono">
                            <span
                              title={`Nightmare Min for ${entry.bossScope}: D ${bossMin.defensive}`}
                              className={cx(
                                "border px-2 py-0.5 font-semibold rounded",
                                getStatBadgeStyle(entry.defensiveStat, bossMin.defensive)
                              )}
                            >
                              D {entry.defensiveStat}
                            </span>
                          </td>
                          <td className="px-3 py-3 text-slate-200 font-medium">
                            {entry.bossScope}
                          </td>
                          <td
                            className="px-3 py-3 text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="flex items-center justify-end gap-2">
                              {canCompleteRuns ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    openCompleteRunModal([entry.id], busyKey, false)
                                  }
                                  disabled={actionBusyKey === busyKey}
                                  className="min-h-[36px] sm:min-h-0 border border-emerald-500/50 bg-emerald-950/30 px-3 py-1.5 sm:px-2.5 sm:py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-900/40 hover:border-emerald-400 disabled:opacity-50 rounded transition-colors cursor-pointer"
                                >
                                  {actionBusyKey === busyKey ? "Saving..." : "Done"}
                                </button>
                              ) : null}
                              {isMine || canCompleteRuns ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    handleCancelIds([entry.id], `cancel-${busyKey}`)
                                  }
                                  disabled={actionBusyKey === `cancel-${busyKey}`}
                                  className="min-h-[36px] sm:min-h-0 border border-rose-500/40 bg-rose-950/20 px-3 py-1.5 sm:px-2.5 sm:py-1 text-[11px] text-rose-300 hover:bg-rose-950/40 disabled:opacity-50 rounded transition-colors cursor-pointer"
                                >
                                  {actionBusyKey === `cancel-${busyKey}`
                                    ? "Cancelling..."
                                    : "Cancel"}
                                </button>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>

      {/* Modal 1: Join / Update Calamity Zone Queue */}
      <PortalModal
        isOpen={isQueueModalOpen}
        onClose={() => setIsQueueModalOpen(false)}
        title="Join Calamity Zone Queue (Nightmare)"
        subtitle={
          hasSavedStats
            ? "Select your bosses below. Leave Aggressive (A) / Defensive (D) blank if already updated."
            : "Enter your Aggressive (A) and Defensive (D) stats (required for your first queue) and select the bosses you need."
        }
        maxWidth="lg"
      >
        {(() => {
          const previewMin = getBossListNightmareMin(selectedBosses);
          const previewAgg =
            aggressiveInput.trim() === "" && hasSavedStats
              ? myStats.aggressive
              : Number(aggressiveInput);
          const previewDef =
            defensiveInput.trim() === "" && hasSavedStats
              ? myStats.defensive
              : Number(defensiveInput);
          const hasValidPreviewAgg = Number.isFinite(previewAgg) && previewAgg > 0;
          const hasValidPreviewDef = Number.isFinite(previewDef) && previewDef > 0;

          return (
            <form onSubmit={handleJoinOrUpdateQueue} className="space-y-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <div className="flex items-center justify-between gap-1">
                    <label
                      htmlFor="cz-aggressive-input"
                      className="block text-xs font-semibold uppercase tracking-wider text-slate-300"
                    >
                      Aggressive (A){" "}
                      {hasSavedStats ? (
                        <span className="text-[10px] font-normal normal-case text-slate-400">
                          (Optional)
                        </span>
                      ) : (
                        <span className="text-rose-400">*</span>
                      )}
                    </label>
                    {hasValidPreviewAgg ? (
                      <span
                        className={cx(
                          "rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold",
                          getStatBadgeStyle(previewAgg, previewMin.aggressive)
                        )}
                      >
                        A {previewAgg} / Min {previewMin.aggressive}
                      </span>
                    ) : null}
                  </div>
                  <input
                    id="cz-aggressive-input"
                    name="aggressive"
                    type="number"
                    min={1}
                    max={100000}
                    required={!hasSavedStats}
                    value={aggressiveInput}
                    onChange={(e) => setAggressiveInput(e.target.value)}
                    placeholder={
                      hasSavedStats
                        ? `Leave blank if already updated (A ${myStats.aggressive})`
                        : "Required — e.g. 560"
                    }
                    className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                  />
                </div>

                <div>
                  <div className="flex items-center justify-between gap-1">
                    <label
                      htmlFor="cz-defensive-input"
                      className="block text-xs font-semibold uppercase tracking-wider text-slate-300"
                    >
                      Defensive (D){" "}
                      {hasSavedStats ? (
                        <span className="text-[10px] font-normal normal-case text-slate-400">
                          (Optional)
                        </span>
                      ) : (
                        <span className="text-rose-400">*</span>
                      )}
                    </label>
                    {hasValidPreviewDef ? (
                      <span
                        className={cx(
                          "rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold",
                          getStatBadgeStyle(previewDef, previewMin.defensive)
                        )}
                      >
                        D {previewDef} / Min {previewMin.defensive}
                      </span>
                    ) : null}
                  </div>
                  <input
                    id="cz-defensive-input"
                    name="defensive"
                    type="number"
                    min={1}
                    max={100000}
                    required={!hasSavedStats}
                    value={defensiveInput}
                    onChange={(e) => setDefensiveInput(e.target.value)}
                    placeholder={
                      hasSavedStats
                        ? `Leave blank if already updated (D ${myStats.defensive})`
                        : "Required — e.g. 480"
                    }
                    className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                  />
                </div>
              </div>

              <div>
                <span className="block text-xs font-semibold uppercase tracking-wider text-slate-300 mb-2">
                  Select Bosses to Queue (Click Multiple or All Bosses)
                </span>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={toggleAllBosses}
                    className={cx(
                      "px-3 py-1.5 text-xs font-semibold rounded border transition cursor-pointer",
                      isAllBossesSelected
                        ? "border-amber-400 bg-amber-500/20 text-amber-300"
                        : "border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-600 hover:text-white"
                    )}
                  >
                    All Bosses
                  </button>
                  {CANONICAL_CALAMITY_BOSSES.map((boss) => {
                    const isPicked = selectedBosses.includes(boss);
                    const isAlreadyQueued = myQueuedBossSet.has(boss);
                    return (
                      <button
                        key={boss}
                        type="button"
                        onClick={() => toggleSingleBoss(boss)}
                        className={cx(
                          "inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded border transition cursor-pointer",
                          isPicked
                            ? "border-amber-400 bg-amber-500/15 text-amber-200"
                            : "border-slate-700 bg-slate-950 text-slate-400 hover:border-slate-600 hover:text-slate-200"
                        )}
                      >
                        <span>{boss}</span>
                        {isAlreadyQueued ? (
                          <span className="rounded bg-emerald-500/20 border border-emerald-500/40 px-1.5 py-0.2 text-[10px] text-emerald-300">
                            Queued
                          </span>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="border border-slate-800 bg-slate-950/70 p-3 rounded text-xs space-y-1 text-slate-300">
                <div className="font-semibold text-amber-300">Nightmare Stat Minimums</div>
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="font-semibold text-white">Amon Ra / Pharaoh:</span>
                  <span className="font-mono text-amber-200">A 560 | D 480</span>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="font-semibold text-white">Bloody Knight / Dark Lord / Anubis:</span>
                  <span className="font-mono text-amber-200">A 640 | D 560</span>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-slate-800 pt-3">
                <button
                  type="button"
                  onClick={handleSaveStatsOnly}
                  disabled={isSubmittingQueue || isUpdatingStatsOnly}
                  className="border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:border-slate-600 hover:text-white transition cursor-pointer disabled:opacity-50 rounded"
                >
                  {isUpdatingStatsOnly ? "Updating..." : "Save A / D Stats Only"}
                </button>

                <button
                  type="button"
                  onClick={() => setIsQueueModalOpen(false)}
                  className="border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-400 hover:text-white transition cursor-pointer rounded"
                >
                  Close
                </button>

                <button
                  type="submit"
                  disabled={isSubmittingQueue || isUpdatingStatsOnly}
                  className="border border-amber-400/80 bg-gradient-to-r from-amber-500 to-amber-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 shadow-[0_0_15px_rgba(245,158,11,0.25)] hover:from-amber-400 hover:to-amber-500 active:scale-95 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed rounded"
                >
                  {isSubmittingQueue
                    ? "Saving..."
                    : myEntries.length > 0
                      ? "Update Queue"
                      : "Join Queue"}
                </button>
              </div>
            </form>
          );
        })()}
      </PortalModal>

      {/* Modal 2: Calamity Zone Boss Minimum Stats Reference */}
      <PortalModal
        isOpen={isMinimumsModalOpen}
        onClose={() => setIsMinimumsModalOpen(false)}
        title="Calamity Zone Boss Minimum Stats"
        subtitle="Minimum Aggressive (A) and Defensive (D) stats per boss and difficulty."
        maxWidth="2xl"
      >
        <div className="space-y-4">
          <div className="border border-amber-500/30 bg-amber-950/15 p-3 rounded text-xs space-y-1 text-slate-300">
            <div className="font-semibold text-amber-300">Nightmare Priority Thresholds</div>
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold text-white">Amon Ra / Pharaoh:</span>
              <span className="font-mono text-amber-200 whitespace-nowrap">A 560 | D 480</span>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-semibold text-white">Bloody Knight / Dark Lord / Anubis:</span>
              <span className="font-mono text-amber-200 whitespace-nowrap">A 640 | D 560</span>
            </div>
          </div>

          {/* Mobile Compact List (< md) */}
          <div className="space-y-2 md:hidden">
            {CALAMITY_BOSS_TABLE.map((row) => {
              const commonLines = formatTierRequirementLines(row.common);
              const hardLines = formatTierRequirementLines(row.hard);
              const nightmareLines = formatTierRequirementLines(row.nightmare);
              const hellLines = formatTierRequirementLines(row.hell);
              const endlessLines = formatTierRequirementLines(row.endless);

              return (
                <div
                  key={row.boss}
                  className="rounded border border-slate-800 bg-slate-950/80 p-3 text-xs space-y-2"
                >
                  <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-1.5">
                    <span className="font-bold text-white text-sm">{row.boss}</span>
                    <span className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] font-bold text-amber-300">
                      Nightmare: {nightmareLines.join(" | ")}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px] text-slate-400">
                    <div>
                      <span className="text-slate-500 font-sans">Common: </span>
                      <span className="text-slate-300">{commonLines.join(" / ")}</span>
                    </div>
                    <div>
                      <span className="text-slate-500 font-sans">Hard: </span>
                      <span className="text-slate-300">{hardLines.join(" / ")}</span>
                    </div>
                    <div>
                      <span className="text-slate-500 font-sans">Hell: </span>
                      <span className="text-slate-300">{hellLines.join(" / ")}</span>
                    </div>
                    <div>
                      <span className="text-slate-500 font-sans">Endless: </span>
                      <span className="text-slate-300">{endlessLines.join(" / ")}</span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Desktop Table (>= md) */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-2.5">Boss</th>
                  <th className="px-4 py-2.5">Common</th>
                  <th className="px-4 py-2.5">Hard</th>
                  <th className="px-4 py-2.5 bg-amber-950/20 text-amber-300">
                    Nightmare (Priority)
                  </th>
                  <th className="px-4 py-2.5">Hell</th>
                  <th className="px-4 py-2.5">Endless</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-slate-300">
                {CALAMITY_BOSS_TABLE.map((row) => {
                  const commonLines = formatTierRequirementLines(row.common);
                  const hardLines = formatTierRequirementLines(row.hard);
                  const nightmareLines = formatTierRequirementLines(row.nightmare);
                  const hellLines = formatTierRequirementLines(row.hell);
                  const endlessLines = formatTierRequirementLines(row.endless);

                  return (
                    <tr key={row.boss} className="hover:bg-slate-900/30">
                      <td className="px-4 py-3 font-semibold text-white">
                        {row.boss}
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-400">
                        {commonLines.map((line, i) => (
                          <div key={i}>{line}</div>
                        ))}
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-300">
                        {hardLines.map((line, i) => (
                          <div key={i}>{line}</div>
                        ))}
                      </td>
                      <td className="px-4 py-3 font-mono bg-amber-950/10 font-semibold text-amber-200">
                        {nightmareLines.map((line, i) => (
                          <div key={i}>{line}</div>
                        ))}
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-400">
                        {hellLines.map((line, i) => (
                          <div key={i}>{line}</div>
                        ))}
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-400">
                        {endlessLines.map((line, i) => (
                          <div key={i}>{line}</div>
                        ))}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="flex justify-end border-t border-slate-800 pt-3">
            <button
              type="button"
              onClick={() => setIsMinimumsModalOpen(false)}
              className="border border-slate-700 bg-slate-900 px-4 py-1.5 text-xs font-semibold text-slate-300 hover:text-white rounded transition cursor-pointer"
            >
              Close
            </button>
          </div>
        </div>
      </PortalModal>

      {/* Member Detail & Per-Boss Action Modal */}
      <PortalModal
        isOpen={Boolean(activeModalGroup)}
        onClose={() => setActiveModalMemberKey(null)}
        title={activeModalGroup ? `${activeModalGroup.ign} — Calamity Zone Queue` : "Member Queue"}
        subtitle={
          activeModalGroup
            ? `${activeModalGroup.mainClass} • Aggressive A ${activeModalGroup.aggressiveStat} | Defensive D ${activeModalGroup.defensiveStat}`
            : undefined
        }
        maxWidth="lg"
      >
        {activeModalGroup ? (
          (() => {
            const modalGroupMin = getBossListNightmareMin(
              activeModalGroup.entries.map((e) => e.bossScope)
            );
            const isAggReady =
              activeModalGroup.aggressiveStat >= modalGroupMin.aggressive;
            const isDefReady =
              activeModalGroup.defensiveStat >= modalGroupMin.defensive;

            return (
              <div className="space-y-4">
                {/* Member Summary Badges */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-xs">
                  <div className="rounded border border-slate-800 bg-slate-950 p-2.5">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      Class
                    </div>
                    <div className="mt-1 flex items-center gap-1.5 font-semibold text-white">
                      <ClassIcon
                        className={activeModalGroup.mainClass as ClassName}
                        size="w-3.5 h-3.5"
                      />
                      <span className="whitespace-nowrap">{activeModalGroup.mainClass}</span>
                    </div>
                  </div>

                  <div
                    className={cx(
                      "rounded border p-2.5",
                      isAggReady
                        ? "border-emerald-500/40 bg-emerald-950/15"
                        : "border-rose-500/40 bg-rose-950/15"
                    )}
                  >
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      Aggressive (A)
                    </div>
                    <div
                      className={cx(
                        "mt-1 font-mono text-sm font-bold",
                        isAggReady ? "text-emerald-300" : "text-rose-300"
                      )}
                    >
                      A {activeModalGroup.aggressiveStat}
                    </div>
                  </div>

                  <div
                    className={cx(
                      "rounded border p-2.5",
                      isDefReady
                        ? "border-emerald-500/40 bg-emerald-950/15"
                        : "border-rose-500/40 bg-rose-950/15"
                    )}
                  >
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      Defensive (D)
                    </div>
                    <div
                      className={cx(
                        "mt-1 font-mono text-sm font-bold",
                        isDefReady ? "text-emerald-300" : "text-rose-300"
                      )}
                    >
                      D {activeModalGroup.defensiveStat}
                    </div>
                  </div>
                </div>

                {/* Queued Bosses List */}
                <div>
                  <div className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">
                    Queued Bosses ({activeModalGroup.entries.length})
                  </div>
                  <div className="space-y-2">
                    {activeModalGroup.entries.map((entry) => {
                      const isMine = isOwnedByCaller(
                        activeModalGroup.discordId,
                        activeModalGroup.ign
                      );
                      const doneKey = `modal-done-${entry.id}`;
                      const cancelKey = `modal-cancel-${entry.id}`;
                      const bossMin = getBossNightmareMin(entry.bossScope);
                      const meetsBoss =
                        activeModalGroup.defensiveStat >= bossMin.defensive &&
                        activeModalGroup.aggressiveStat >= bossMin.aggressive;

                      return (
                        <div
                          key={entry.id}
                          className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between rounded border border-slate-800 bg-slate-950/90 px-3 py-2.5 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between sm:justify-start gap-2 min-w-0">
                            <span className="font-bold text-sm text-white whitespace-nowrap">
                              {entry.bossScope}
                            </span>
                            <span
                              className={cx(
                                "shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold whitespace-nowrap",
                                meetsBoss
                                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                  : "border-rose-500/40 bg-rose-500/15 text-rose-300"
                              )}
                            >
                              Min A {bossMin.aggressive} | D {bossMin.defensive}
                            </span>
                          </div>

                          <div className="flex items-center justify-end gap-2 shrink-0">
                            {canCompleteRuns ? (
                              <button
                                type="button"
                                onClick={() =>
                                  openCompleteRunModal([entry.id], doneKey, false)
                                }
                                disabled={actionBusyKey === doneKey}
                                className="border border-emerald-500/50 bg-emerald-950/30 px-2.5 py-1 text-[11px] font-semibold text-emerald-300 hover:bg-emerald-900/40 rounded transition cursor-pointer disabled:opacity-50"
                              >
                                {actionBusyKey === doneKey ? "Saving..." : "Done"}
                              </button>
                            ) : null}
                            {isMine || canCompleteRuns ? (
                              <button
                                type="button"
                                onClick={() =>
                                  handleCancelIds([entry.id], cancelKey)
                                }
                                disabled={actionBusyKey === cancelKey}
                                className="border border-rose-500/40 bg-rose-950/20 px-2.5 py-1 text-[11px] font-semibold text-rose-300 hover:bg-rose-950/40 rounded transition cursor-pointer disabled:opacity-50"
                              >
                                {actionBusyKey === cancelKey
                                  ? "Cancelling..."
                                  : "Cancel"}
                              </button>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* Modal Footer Actions (All Bosses for this Member) */}
                <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-800 pt-3">
                  {canCompleteRuns ? (
                    <button
                      type="button"
                      onClick={() =>
                        openCompleteRunModal(
                          activeModalGroup.allQueueIds,
                          `modal-done-all-${activeModalGroup.memberKey}`,
                          true
                        )
                      }
                      disabled={
                        actionBusyKey === `modal-done-all-${activeModalGroup.memberKey}`
                      }
                      className="border border-emerald-500/60 bg-emerald-950/40 px-3.5 py-1.5 text-xs font-semibold text-emerald-300 hover:bg-emerald-900/50 rounded transition cursor-pointer disabled:opacity-50"
                    >
                      Done All ({activeModalGroup.allQueueIds.length})
                    </button>
                  ) : null}
                  {isOwnedByCaller(activeModalGroup.discordId, activeModalGroup.ign) ||
                  canCompleteRuns ? (
                    <button
                      type="button"
                      onClick={async () => {
                        await handleCancelIds(
                          activeModalGroup.allQueueIds,
                          `modal-cancel-all-${activeModalGroup.memberKey}`
                        );
                        setActiveModalMemberKey(null);
                      }}
                      disabled={
                        actionBusyKey ===
                        `modal-cancel-all-${activeModalGroup.memberKey}`
                      }
                      className="border border-rose-500/40 bg-rose-950/20 px-3.5 py-1.5 text-xs font-semibold text-rose-300 hover:bg-rose-950/40 rounded transition cursor-pointer disabled:opacity-50"
                    >
                      Cancel All
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setActiveModalMemberKey(null)}
                    className="border border-slate-700 bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-slate-300 hover:text-white rounded transition cursor-pointer"
                  >
                    Close
                  </button>
                </div>
              </div>
            );
          })()
        ) : null}
      </PortalModal>

      {/* Modal 4: Complete Run — Who Ran With You? (Runners Only, Auto-Retained Party) */}
      <PortalModal
        isOpen={Boolean(canCompleteRuns && pendingCompleteRequest)}
        onClose={() => {
          if (!actionBusyKey) {
            setPendingCompleteRequest(null);
          }
        }}
        title="Complete Run — Who Ran With You?"
        subtitle="Select the guildmates who helped on this run. Your group is remembered automatically for your next run."
        maxWidth="md"
      >
        {pendingCompleteRequest ? (
          (() => {
            const targetEntries = entries.filter((e) =>
              pendingCompleteRequest.queueIds.includes(e.id)
            );
            const carriedIgnLowerSet = new Set(
              targetEntries.map((e) => e.ign.trim().toLowerCase())
            );
            const carriedDidSet = new Set(
              targetEntries.map((e) => e.discordId.trim()).filter(Boolean)
            );
            const callerIgnLower = callerIgn.trim().toLowerCase();
            const callerDid = String(currentUser?.discordId || "").trim();

            const targetSummaryByMember = new Map<string, string[]>();
            for (const te of targetEntries) {
              const list = targetSummaryByMember.get(te.ign) || [];
              if (!list.includes(te.bossScope)) {
                list.push(te.bossScope);
              }
              targetSummaryByMember.set(te.ign, list);
            }

            // Effective co-runners for this specific run (filtering out anyone who happens to be the carried member on this run)
            const activeRunCoRunners = retainedCoRunners.filter(
              (c) =>
                !carriedIgnLowerSet.has(c.ign.toLowerCase()) &&
                !(c.discordId && carriedDidSet.has(c.discordId)) &&
                c.ign.toLowerCase() !== callerIgnLower &&
                !(callerDid && c.discordId === callerDid)
            );

            const selectedCoKeySet = new Set(
              retainedCoRunners.map((c) =>
                c.discordId ? `did:${c.discordId}` : `ign:${c.ign.toLowerCase()}`
              )
            );

            const searchQuery = coRunnerSearch.trim().toLowerCase();
            const eligibleRoster = guildMembers.filter((m) => {
              const key = m.discordId
                ? `did:${m.discordId}`
                : `ign:${m.ign.toLowerCase()}`;
              if (selectedCoKeySet.has(key)) return false;
              if (m.ign.toLowerCase() === callerIgnLower) return false;
              if (callerDid && m.discordId === callerDid) return false;
              if (carriedIgnLowerSet.has(m.ign.toLowerCase())) return false;
              if (m.discordId && carriedDidSet.has(m.discordId)) return false;
              if (!searchQuery) return true;
              return (
                m.ign.toLowerCase().includes(searchQuery) ||
                m.mainClass.toLowerCase().includes(searchQuery)
              );
            });

            const addCoRunner = (member: CalamityCoRunner) => {
              setRetainedCoRunners((prev) => {
                if (prev.length >= 4) return prev;
                const exists = prev.some(
                  (p) =>
                    (p.discordId && p.discordId === member.discordId) ||
                    p.ign.toLowerCase() === member.ign.toLowerCase()
                );
                if (exists) return prev;
                return [...prev, member];
              });
              setCoRunnerSearch("");
            };

            const removeCoRunner = (member: CalamityCoRunner) => {
              setRetainedCoRunners((prev) =>
                prev.filter(
                  (p) =>
                    !(
                      (p.discordId && p.discordId === member.discordId) ||
                      p.ign.toLowerCase() === member.ign.toLowerCase()
                    )
                )
              );
            };

            const isBusy = actionBusyKey === pendingCompleteRequest.busyKey;

            return (
              <div className="space-y-4 text-xs">
                {/* Completing For Summary */}
                <div className="rounded border border-slate-800 bg-slate-950/90 p-3 space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Marking Run Done For
                  </div>
                  <div className="space-y-1">
                    {Array.from(targetSummaryByMember.entries()).map(
                      ([mIgn, mBosses]) => (
                        <div
                          key={mIgn}
                          className="flex flex-wrap items-center justify-between gap-2"
                        >
                          <span className="font-bold text-white">{mIgn}</span>
                          <span className="font-mono text-[11px] text-amber-300">
                            {mBosses.length === 5
                              ? "All 5 Bosses"
                              : mBosses.join(", ")}
                          </span>
                        </div>
                      )
                    )}
                  </div>
                </div>

                {/* Lead Runner Badge */}
                <div className="flex items-center justify-between rounded border border-emerald-500/30 bg-emerald-950/15 px-3 py-2">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-emerald-300">
                    Lead Runner (You)
                  </span>
                  <span
                    className={cx(
                      "inline-flex items-center gap-1.5 font-bold",
                      getClassText(callerMainClass)
                    )}
                  >
                    <ClassIcon
                      className={callerMainClass as ClassName}
                      size="w-3.5 h-3.5"
                    />
                    <span>{callerIgn}</span>
                  </span>
                </div>

                {/* Retained Co-Runners / Helpers */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <label
                      htmlFor="cz-corunner-search"
                      className="text-[11px] font-semibold uppercase tracking-wider text-slate-300"
                    >
                      Who Ran With You? (Optional — {activeRunCoRunners.length}/4)
                    </label>
                    {retainedCoRunners.length > 0 ? (
                      <button
                        type="button"
                        onClick={() => setRetainedCoRunners([])}
                        className="text-[11px] font-semibold text-rose-400 hover:text-rose-300 cursor-pointer"
                      >
                        Clear Group
                      </button>
                    ) : null}
                  </div>

                  {activeRunCoRunners.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {activeRunCoRunners.map((helper) => (
                        <span
                          key={helper.discordId || helper.ign}
                          className="inline-flex items-center gap-1.5 rounded border border-amber-500/40 bg-amber-950/20 px-2.5 py-1 text-xs font-semibold text-amber-200"
                        >
                          <ClassIcon
                            className={helper.mainClass as ClassName}
                            size="w-3.5 h-3.5"
                          />
                          <span className={getClassText(helper.mainClass)}>
                            {helper.ign}
                          </span>
                          <button
                            type="button"
                            onClick={() => removeCoRunner(helper)}
                            title={`Remove ${helper.ign}`}
                            className="ml-0.5 text-slate-400 hover:text-rose-300 cursor-pointer"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </span>
                      ))}
                    </div>
                  ) : (
                    <div className="rounded border border-dashed border-slate-800 bg-slate-950/50 px-3 py-2 text-[11px] text-slate-400">
                      Running solo — or search and tap guild members below to add who ran with you.
                    </div>
                  )}

                  {activeRunCoRunners.length < 4 ? (
                    <div className="space-y-1.5">
                      <input
                        id="cz-corunner-search"
                        name="coRunnerSearch"
                        type="text"
                        value={coRunnerSearch}
                        onChange={(e) => setCoRunnerSearch(e.target.value)}
                        placeholder="Search guild member by IGN or Class to add..."
                        className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-amber-400 focus:outline-none"
                      />
                      <div className="max-h-36 overflow-y-auto rounded border border-slate-800 bg-slate-950 divide-y divide-slate-800/60">
                        {eligibleRoster.length === 0 ? (
                          <div className="px-3 py-2.5 text-[11px] text-slate-500">
                            No matching guild members found.
                          </div>
                        ) : (
                          eligibleRoster.slice(0, 25).map((member) => (
                            <button
                              key={member.discordId || member.ign}
                              type="button"
                              onClick={() => addCoRunner(member)}
                              className="w-full flex items-center justify-between gap-2 px-3 py-2 text-left hover:bg-slate-900/80 transition cursor-pointer"
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                <ClassIcon
                                  className={member.mainClass as ClassName}
                                  size="w-3.5 h-3.5"
                                />
                                <span
                                  className={cx(
                                    "font-semibold truncate",
                                    getClassText(member.mainClass)
                                  )}
                                >
                                  {member.ign}
                                </span>
                              </div>
                              <span className="text-[10px] font-semibold text-amber-400 shrink-0">
                                + Add
                              </span>
                            </button>
                          ))
                        )}
                      </div>
                    </div>
                  ) : null}
                </div>

                {/* Modal Footer */}
                <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-800 pt-3">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => setPendingCompleteRequest(null)}
                    className="border border-slate-700 bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-slate-300 hover:text-white rounded transition cursor-pointer disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() =>
                      void handleRunnerCompleteIds(
                        pendingCompleteRequest.queueIds,
                        "complete",
                        pendingCompleteRequest.busyKey,
                        activeRunCoRunners,
                        Boolean(pendingCompleteRequest.closeMemberModal)
                      )
                    }
                    className="border border-emerald-400/80 bg-gradient-to-r from-emerald-500 to-emerald-600 px-4 py-1.5 text-xs font-bold uppercase tracking-wider text-slate-950 shadow-[0_0_12px_rgba(16,185,129,0.25)] hover:from-emerald-400 hover:to-emerald-500 rounded transition cursor-pointer disabled:opacity-50"
                  >
                    {isBusy ? "Completing..." : "Confirm Done"}
                  </button>
                </div>
              </div>
            );
          })()
        ) : null}
      </PortalModal>

      {/* Modal 5: Top Runners & Helpers Leaderboard */}
      <PortalModal
        isOpen={isTopRunnersModalOpen}
        onClose={() => setIsTopRunnersModalOpen(false)}
        title={
          topRunnersTab === "recent"
            ? "Recent Completed Runs"
            : leaderboardTimeframe === "week"
              ? "Top Runners (This Week)"
              : "Top Runners (All-Time / Historical)"
        }
        subtitle="Recognizing the guild members who contribute the most to carrying Nightmare Calamity Zone runs."
        maxWidth="2xl"
      >
        <div className="space-y-4 text-xs">
          <div className="flex items-center gap-2 border-b border-slate-800 pb-2.5">
            <button
              type="button"
              onClick={() => setTopRunnersTab("leaderboard")}
              className={cx(
                "px-3 py-1.5 rounded font-semibold transition cursor-pointer",
                topRunnersTab === "leaderboard"
                  ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              Top Runners (
              {leaderboardTimeframe === "week"
                ? runnerLeaderboardThisWeek.length
                : runnerLeaderboardAllTime.length || runnerLeaderboard.length}
              )
            </button>
            <button
              type="button"
              onClick={() => setTopRunnersTab("recent")}
              className={cx(
                "px-3 py-1.5 rounded font-semibold transition cursor-pointer",
                topRunnersTab === "recent"
                  ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              Recent Runs ({recentCompletions.length})
            </button>
          </div>

          {topRunnersTab === "leaderboard" ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2 rounded bg-slate-900/60 p-1.5 border border-slate-800">
                <span className="text-[11px] font-medium text-slate-400 pl-1">
                  Timeframe:
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setLeaderboardTimeframe("week")}
                    className={cx(
                      "px-2.5 py-1 rounded text-[11px] font-semibold transition cursor-pointer",
                      leaderboardTimeframe === "week"
                        ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    This Week ({runnerLeaderboardThisWeek.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setLeaderboardTimeframe("all_time")}
                    className={cx(
                      "px-2.5 py-1 rounded text-[11px] font-semibold transition cursor-pointer",
                      leaderboardTimeframe === "all_time"
                        ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                        : "text-slate-400 hover:text-slate-200"
                    )}
                  >
                    All-Time / Historical (
                    {runnerLeaderboardAllTime.length || runnerLeaderboard.length}
                    )
                  </button>
                </div>
              </div>

              {(() => {
                const activeLeaderboard =
                  leaderboardTimeframe === "week"
                    ? runnerLeaderboardThisWeek
                    : runnerLeaderboardAllTime.length > 0
                      ? runnerLeaderboardAllTime
                      : runnerLeaderboard;

                if (activeLeaderboard.length === 0) {
                  return (
                    <div className="py-8 text-center text-slate-500 space-y-2">
                      <div>
                        {leaderboardTimeframe === "week"
                          ? "No completed Nightmare runs recorded yet this week."
                          : "No completed Nightmare runs recorded in guild history."}
                      </div>
                      {leaderboardTimeframe === "week" &&
                      (runnerLeaderboardAllTime.length > 0 || runnerLeaderboard.length > 0) ? (
                        <div>
                          <button
                            type="button"
                            onClick={() => setLeaderboardTimeframe("all_time")}
                            className="inline-flex items-center gap-1 text-xs text-amber-400 hover:text-amber-300 underline font-medium cursor-pointer"
                          >
                            View All-Time Top Runners (
                            {runnerLeaderboardAllTime.length || runnerLeaderboard.length}
                            )
                          </button>
                        </div>
                      ) : null}
                    </div>
                  );
                }

                return (
                  <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                    {activeLeaderboard.map((runner, idx) => (
                      <div
                        key={runner.discordId || runner.ign}
                        className={cx(
                          "flex items-center justify-between gap-2 rounded border px-3 py-2.5",
                          idx === 0
                            ? "border-amber-500/50 bg-amber-950/20"
                            : idx === 1
                              ? "border-slate-600/60 bg-slate-900/60"
                              : idx === 2
                                ? "border-amber-700/40 bg-amber-950/10"
                                : "border-slate-800 bg-slate-950/80"
                        )}
                      >
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span
                            className={cx(
                              "font-mono text-xs font-bold shrink-0 w-6",
                              idx === 0
                                ? "text-amber-300"
                                : idx === 1
                                  ? "text-slate-200"
                                  : idx === 2
                                    ? "text-amber-500"
                                    : "text-slate-400"
                            )}
                          >
                            #{idx + 1}
                          </span>
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span
                                className={cx(
                                  "font-bold text-sm truncate",
                                  getClassText(runner.mainClass)
                                )}
                              >
                                {runner.ign}
                              </span>
                              <span
                                className={cx(
                                  "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1",
                                  getClassBadge(runner.mainClass)
                                )}
                              >
                                <ClassIcon
                                  className={runner.mainClass as ClassName}
                                  size="w-3 h-3"
                                />
                                <span>{runner.mainClass}</span>
                              </span>
                            </div>
                            <div className="mt-0.5 text-[11px] text-slate-400">
                              Lead Clears:{" "}
                              <span className="font-mono text-slate-200">
                                {runner.leadClears}
                              </span>{" "}
                              • Assisted:{" "}
                              <span className="font-mono text-slate-200">
                                {runner.assistClears}
                              </span>{" "}
                              • Guildmates Helped:{" "}
                              <span className="font-mono text-emerald-300">
                                {runner.uniqueMembersHelped}
                              </span>
                            </div>
                          </div>
                        </div>

                        <div className="text-right shrink-0">
                          <div className="font-mono text-sm font-bold text-amber-300">
                            {runner.totalBossesHelped}
                          </div>
                          <div className="text-[10px] uppercase tracking-wider text-slate-400">
                            Bosses Helped
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                );
              })()}
            </div>
          ) : recentCompletions.length === 0 ? (
            <div className="py-8 text-center text-slate-500">
              No recent completed runs recorded.
            </div>
          ) : (
            <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
              {recentCompletions.map((run) => {
                const coList = Array.isArray(run.coRunners) ? run.coRunners : [];
                return (
                  <div
                    key={run.id}
                    className="rounded border border-slate-800 bg-slate-950/80 px-3 py-2.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1.5"
                  >
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="font-bold text-white">{run.ign}</span>
                        <span className="text-slate-500">•</span>
                        <span className="rounded border border-amber-500/30 bg-amber-950/20 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                          {run.bossScope}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Runners:{" "}
                        <span className="font-semibold text-emerald-300">
                          {run.runnerIgn || "Runner"}
                        </span>
                        {coList.length > 0 ? (
                          <span className="text-slate-300">
                            {" "}
                            + {coList.map((c) => c.ign).join(", ")}
                          </span>
                        ) : null}
                      </div>
                    </div>
                    {run.completedAt ? (
                      <div className="font-mono text-[10px] text-slate-500 shrink-0">
                        {new Date(run.completedAt).toLocaleString(undefined, {
                          month: "short",
                          day: "numeric",
                          year: "numeric",
                          hour: "numeric",
                          minute: "2-digit"
                        })}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}

          <div className="flex justify-end border-t border-slate-800 pt-3">
            <button
              type="button"
              onClick={() => setIsTopRunnersModalOpen(false)}
              className="border border-slate-700 bg-slate-900 px-4 py-1.5 text-xs font-semibold text-slate-300 hover:text-white rounded transition cursor-pointer"
            >
              Close
            </button>
          </div>
        </div>
      </PortalModal>
    </div>
  );
}
