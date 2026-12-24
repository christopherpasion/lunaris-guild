"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  Check,
  ChevronDown,
  LogOut,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Trophy,
  X
} from "lucide-react";
import type { AuthUser } from "@/src/lib/auth";
import {
  CANONICAL_AUCTION_CATALOG,
  CANONICAL_RELIC_BASES,
  getRelicTiersForBase
} from "@/src/data/auction-catalog";
import { cx } from "@/src/features/shared/class-styles";
import { ThemeToggle } from "@/src/features/shared/ThemeToggle";

type AuctionCategory = "Card" | "Gear" | "Relic" | "Chest" | "Material";

interface QueueBidder {
  ign: string;
  qty: number;
  memberId?: string | null;
  requestId?: string;
  isPriority?: boolean;
  priorityRank?: number;
}

interface QueueItem {
  itemName: string;
  category: AuctionCategory;
  totalUnits: number;
  totalBidders: number;
  bidders: QueueBidder[];
}

interface AwardEntry {
  requestId?: string;
  memberId?: string;
  ign: string;
  category: string;
  itemName: string;
  unitLabel: string;
  status: string;
  timestamp: string;
}

interface AuctionQueueResponse {
  success: boolean;
  error?: string;
  viewer?: {
    memberId: string | null;
    ign: string;
    previousIgns: string[];
  };
  totalItems: number;
  totalUnits: number;
  totalBids: number;
  totalAwarded: number;
  categoryBreakdown: {
    cards: number;
    gears: number;
    relics: number;
    chests: number;
    materials: number;
  };
  items: QueueItem[];
  recentAwards: AwardEntry[];
  priorities?: {
    Card: string[];
    Relic: string[];
    Gear: string[];
    Chest: string[];
    Material: string[];
  };
  syncedAt: string;
}

interface MyActiveBid {
  itemName: string;
  category: AuctionCategory;
  qty: number;
  rank: number;
  totalBidders: number;
  requestId?: string;
}

interface StandaloneAuctionViewProps {
  currentUser: AuthUser;
  memberDetails?: {
    id?: string | null;
    ign?: string | null;
    previous_igns?: string[] | null;
  } | null;
  onSignOut?: () => void | Promise<void>;
}

const MAX_PENDING_UNITS = 20;

const CATEGORY_BADGE_STYLES: Record<string, string> = {
  Card: "border-purple-500/40 bg-purple-950/40 text-purple-200",
  Gear: "border-blue-500/40 bg-blue-950/40 text-blue-200",
  Relic: "border-amber-500/40 bg-amber-950/40 text-amber-200",
  Chest: "border-emerald-500/40 bg-emerald-950/40 text-emerald-200",
  Material: "border-sky-500/40 bg-sky-950/40 text-sky-200"
};

function formatAwardTimestamp(raw?: string): string {
  if (!raw) return "—";
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit"
  });
}

export function StandaloneAuctionView({
  currentUser,
  memberDetails,
  onSignOut
}: StandaloneAuctionViewProps) {
  const [queueData, setQueueData] = useState<AuctionQueueResponse | null>(null);
  const [myWins, setMyWins] = useState<AwardEntry[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const [selectedCategory, setSelectedCategory] = useState<"All" | AuctionCategory>("All");
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedItems, setExpandedItems] = useState<Record<string, boolean>>({});
  const [awardsTab, setAwardsTab] = useState<"mine" | "guild">("mine");
  const [cancellingRequestId, setCancellingRequestId] = useState<string | null>(null);

  // Request Auction Item modal state
  const [isRequestModalOpen, setIsRequestModalOpen] = useState(false);
  const [requestCategory, setRequestCategory] = useState<AuctionCategory>("Card");
  const [requestItemName, setRequestItemName] = useState<string>(CANONICAL_AUCTION_CATALOG.Card[0] || "");
  const [relicBase, setRelicBase] = useState<string>(CANONICAL_RELIC_BASES[0] || "Luminous Aegis");
  const [relicTier, setRelicTier] = useState<string>("Divine");
  const [requestQty, setRequestQty] = useState<number>(1);
  const [isSubmittingRequest, setIsSubmittingRequest] = useState(false);
  const [requestModalError, setRequestModalError] = useState<string | null>(null);
  const [isItemDropdownOpen, setIsItemDropdownOpen] = useState(false);
  const [isRelicBaseDropdownOpen, setIsRelicBaseDropdownOpen] = useState(false);
  const [modalItemSearch, setModalItemSearch] = useState("");

  const effectiveMemberId = useMemo(() => {
    if (queueData?.viewer?.memberId) return queueData.viewer.memberId;
    if (typeof memberDetails?.id === "string" && memberDetails.id.trim()) {
      return memberDetails.id.trim();
    }
    return null;
  }, [queueData?.viewer?.memberId, memberDetails?.id]);

  const callerIgn = (
    queueData?.viewer?.ign ||
    memberDetails?.ign ||
    currentUser?.ign ||
    currentUser?.username ||
    ""
  ).trim();

  const callerIgnSet = useMemo(() => {
    const names = new Set<string>();
    if (queueData?.viewer?.ign && queueData.viewer.ign.trim()) {
      names.add(queueData.viewer.ign.trim().toLowerCase());
      for (const prev of queueData.viewer.previousIgns || []) {
        if (typeof prev === "string" && prev.trim()) {
          names.add(prev.trim().toLowerCase());
        }
      }
      return names;
    }

    if (callerIgn) names.add(callerIgn.toLowerCase());
    if (currentUser?.ign && currentUser.ign.trim()) {
      names.add(currentUser.ign.trim().toLowerCase());
    }
    if (Array.isArray(memberDetails?.previous_igns)) {
      for (const prev of memberDetails.previous_igns) {
        if (typeof prev === "string" && prev.trim()) {
          names.add(prev.trim().toLowerCase());
        }
      }
    }
    // Only fall back to account username when no authoritative character IGN exists
    if (names.size === 0 && currentUser?.username && currentUser.username.trim()) {
      names.add(currentUser.username.trim().toLowerCase());
    }
    return names;
  }, [
    callerIgn,
    currentUser?.ign,
    currentUser?.username,
    memberDetails?.previous_igns,
    queueData?.viewer?.ign,
    queueData?.viewer?.previousIgns
  ]);

  const isCallerRecord = useCallback(
    (record: { memberId?: string | null; ign?: string | null }): boolean => {
      const recMid =
        typeof record?.memberId === "string" && record.memberId.trim()
          ? record.memberId.trim()
          : null;
      if (effectiveMemberId && recMid) {
        return recMid === effectiveMemberId;
      }
      return callerIgnSet.has((record?.ign || "").trim().toLowerCase());
    },
    [effectiveMemberId, callerIgnSet]
  );

  const latestCallerIgnRef = useRef(callerIgn);
  latestCallerIgnRef.current = callerIgn;

  // Ymir bases only allow PHY/Magic; all other relics use the standard tier set.
  const relicTierOptions = useMemo(() => getRelicTiersForBase(relicBase), [relicBase]);

  const fetchAuctionData = useCallback(
    async (silent = false) => {
      if (silent) {
        setIsRefreshing(true);
      } else {
        setIsLoading(true);
      }
      setLoadError(null);
      try {
        const queryIgn = (
          latestCallerIgnRef.current ||
          memberDetails?.ign ||
          currentUser?.ign ||
          ""
        ).trim();
        const [queueRes, myRes] = await Promise.all([
          fetch("/api/auction/queue", { cache: "no-store" }),
          queryIgn
            ? fetch(`/api/auction/queue?memberIgn=${encodeURIComponent(queryIgn)}`, {
                cache: "no-store"
              })
            : Promise.resolve(null)
        ]);

        const parsedQueue: AuctionQueueResponse = await queueRes.json();
        if (!queueRes.ok || !parsedQueue.success) {
          throw new Error(parsedQueue.error || "Failed to load guild auction queue.");
        }
        setQueueData(parsedQueue);

        const resolvedViewerMid =
          parsedQueue.viewer?.memberId ||
          (typeof memberDetails?.id === "string" && memberDetails.id.trim()
            ? memberDetails.id.trim()
            : null);
        const resolvedViewerIgns = new Set<string>();
        if (parsedQueue.viewer?.ign) {
          resolvedViewerIgns.add(parsedQueue.viewer.ign.trim().toLowerCase());
          for (const p of parsedQueue.viewer.previousIgns || []) {
            if (p && p.trim()) resolvedViewerIgns.add(p.trim().toLowerCase());
          }
        } else if (queryIgn) {
          resolvedViewerIgns.add(queryIgn.toLowerCase());
        }

        if (myRes && myRes.ok) {
          const parsedMy: AuctionQueueResponse = await myRes.json();
          if (parsedMy.success && Array.isArray(parsedMy.recentAwards)) {
            setMyWins(parsedMy.recentAwards);
          }
        } else {
          setMyWins(
            (parsedQueue.recentAwards || []).filter((w) => {
              const wMid = typeof w.memberId === "string" && w.memberId.trim() ? w.memberId.trim() : null;
              if (resolvedViewerMid && wMid) return wMid === resolvedViewerMid;
              return resolvedViewerIgns.has((w.ign || "").trim().toLowerCase());
            })
          );
        }
      } catch (err: any) {
        setLoadError(err?.message || "Unable to reach the auction server.");
      } finally {
        setIsLoading(false);
        setIsRefreshing(false);
      }
    },
    [currentUser?.ign, memberDetails?.id, memberDetails?.ign]
  );

  useEffect(() => {
    void fetchAuctionData(false);
  }, [fetchAuctionData]);

  const myActiveBids = useMemo<MyActiveBid[]>(() => {
    if (!queueData?.items) return [];
    const results: MyActiveBid[] = [];
    for (const item of queueData.items) {
      item.bidders.forEach((bidder, idx) => {
        if (isCallerRecord(bidder)) {
          results.push({
            itemName: item.itemName,
            category: item.category,
            qty: bidder.qty,
            rank: idx + 1,
            totalBidders: item.totalBidders,
            requestId: bidder.requestId
          });
        }
      });
    }
    return results.sort((a, b) => a.rank - b.rank || a.itemName.localeCompare(b.itemName));
  }, [queueData, isCallerRecord]);

  const myTotalPendingUnits = useMemo(
    () => myActiveBids.reduce((sum, bid) => sum + (bid.qty || 0), 0),
    [myActiveBids]
  );

  const filteredItems = useMemo(() => {
    if (!queueData?.items) return [];
    const q = searchQuery.trim().toLowerCase();
    return queueData.items.filter((item) => {
      if (selectedCategory !== "All" && item.category !== selectedCategory) {
        return false;
      }
      if (!q) return true;
      if (item.itemName.toLowerCase().includes(q)) return true;
      return item.bidders.some((b) => (b.ign || "").toLowerCase().includes(q));
    });
  }, [queueData, selectedCategory, searchQuery]);

  const toggleExpandRow = useCallback(
    (itemIndex: number) => {
      const clickedItem = filteredItems[itemIndex];
      if (!clickedItem) return;
      const clickedKey = `${clickedItem.category}:::${clickedItem.itemName}`;
      const cols =
        typeof window === "undefined"
          ? 3
          : window.innerWidth >= 1280
            ? 3
            : window.innerWidth >= 768
              ? 2
              : 1;
      const rowStart = Math.floor(itemIndex / cols) * cols;
      const rowItems = filteredItems.slice(rowStart, rowStart + cols);
      setExpandedItems((prev) => {
        const nextExpanded = !prev[clickedKey];
        const nextState = { ...prev };
        for (const rowItem of rowItems) {
          nextState[`${rowItem.category}:::${rowItem.itemName}`] = nextExpanded;
        }
        return nextState;
      });
    },
    [filteredItems]
  );

  const openRequestModal = (presetCategory?: AuctionCategory, presetItem?: string) => {
    const cat = presetCategory || "Card";
    setRequestCategory(cat);
    if (cat === "Relic") {
      if (presetItem && presetItem.includes(":")) {
        const [rawBase, rawTier] = presetItem.split(":").map((s) => s.trim());
        const base = rawBase || CANONICAL_RELIC_BASES[0] || "Luminous Aegis";
        const tiers = getRelicTiersForBase(base);
        const tier = tiers.includes(rawTier) ? rawTier : tiers[0] || "Divine";
        setRelicBase(base);
        setRelicTier(tier);
      } else {
        setRelicBase(CANONICAL_RELIC_BASES[0] || "Luminous Aegis");
        setRelicTier("Divine");
      }
      setRequestItemName(presetItem || `${CANONICAL_RELIC_BASES[0] || "Luminous Aegis"}: Divine`);
    } else {
      setRequestItemName(presetItem || CANONICAL_AUCTION_CATALOG[cat][0] || "");
    }
    setRequestQty(1);
    setRequestModalError(null);
    setIsItemDropdownOpen(false);
    setIsRelicBaseDropdownOpen(false);
    setModalItemSearch("");
    setIsRequestModalOpen(true);
  };

  const handleCategoryChangeInModal = (nextCat: AuctionCategory) => {
    setRequestCategory(nextCat);
    setRequestModalError(null);
    setIsItemDropdownOpen(false);
    setIsRelicBaseDropdownOpen(false);
    setModalItemSearch("");
    if (nextCat === "Relic") {
      const base = CANONICAL_RELIC_BASES[0] || "Luminous Aegis";
      const tier = "Divine";
      setRelicBase(base);
      setRelicTier(tier);
      setRequestItemName(`${base}: ${tier}`);
    } else {
      setRequestItemName(CANONICAL_AUCTION_CATALOG[nextCat][0] || "");
    }
  };

  const handleSubmitRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    const resolvedItemName =
      requestCategory === "Relic"
        ? `${relicBase.trim()}: ${relicTier.trim()}`
        : requestItemName.trim();

    if (!resolvedItemName || resolvedItemName.length < 2) {
      setRequestModalError("Please select or enter a valid item name.");
      return;
    }

    setIsSubmittingRequest(true);
    setRequestModalError(null);
    try {
      const res = await fetch("/api/member/auction/request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          category: requestCategory,
          itemName: resolvedItemName,
          quantity: requestQty
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to submit auction request.");
      }

      setIsRequestModalOpen(false);
      setFeedback({
        type: "success",
        text: data.message || `Submitted ${requestQty}x ${resolvedItemName} (${requestCategory}).`
      });
      await fetchAuctionData(true);
    } catch (err: any) {
      setRequestModalError(err?.message || "Failed to submit auction request.");
    } finally {
      setIsSubmittingRequest(false);
    }
  };

  const handleCancelBid = async (bid: MyActiveBid) => {
    if (!bid.requestId) return;
    setCancellingRequestId(bid.requestId);
    setFeedback(null);
    try {
      const res = await fetch("/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: bid.requestId })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to cancel auction bid.");
      }
      setFeedback({
        type: "success",
        text: data.message || `Cancelled 1 unit of ${bid.itemName}.`
      });
      await fetchAuctionData(true);
    } catch (err: any) {
      setFeedback({
        type: "error",
        text: err?.message || "Unable to cancel auction bid."
      });
    } finally {
      setCancellingRequestId(null);
    }
  };

  const displayedAwards = awardsTab === "mine" ? myWins : queueData?.recentAwards || [];
  const remainingQuota = Math.max(0, MAX_PENDING_UNITS - myTotalPendingUnits);

  return (
    <div className="min-h-screen w-full bg-[#050811] text-slate-100">
      {/* Standalone Header — matches /cz */}
      <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#070b16]/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-2 px-3 py-2 sm:px-4 sm:py-2.5">
          <div className="flex items-center gap-2 sm:gap-2.5 min-w-0">
            <Link
              href="/"
              title="Back to LUNARIS Portal"
              className="flex items-center justify-center h-8 w-8 sm:h-9 sm:w-9 shrink-0 select-none hover:opacity-90 transition"
            >
              <img
                src="/lunaris-logo-transparent.png"
                alt="LUNARIS Crest"
                className="h-8 w-8 sm:h-9 sm:w-9 object-contain drop-shadow-[0_0_10px_rgba(234,179,8,0.35)]"
              />
            </Link>
            <div className="min-w-0">
              <div className="flex items-center gap-1 sm:gap-2 font-mono text-[9px] sm:text-[11px] font-semibold uppercase tracking-normal sm:tracking-wider text-slate-400 whitespace-nowrap">
                <Link href="/" title="Go to Portal" className="hover:text-white transition">
                  LUNARIS
                </Link>
                <span>/</span>
                <span className="text-amber-300 font-bold">GUILD AUCTION</span>
              </div>
              <h1 className="mt-0.5 leading-tight text-sm font-bold text-white truncate">
                {callerIgn || "Guild Member"}
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <ThemeToggle />
            <div className="hidden text-right text-xs md:block">
              <div className="font-semibold text-slate-300">
                {currentUser?.discordName || (currentUser?.username ? `@${currentUser.username}` : "")}
              </div>
              <div className="text-[10px] text-slate-500">Verified Guild Member</div>
            </div>
            <Link
              href="/"
              className="inline-flex items-center gap-1 border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded transition whitespace-nowrap"
            >
              Portal
            </Link>
            <button
              type="button"
              onClick={() => void fetchAuctionData(true)}
              disabled={isRefreshing}
              title="Refresh auction queue"
              className="inline-flex items-center gap-1.5 border border-slate-700 bg-slate-900 p-1.5 sm:px-2.5 sm:py-1 text-[11px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded transition cursor-pointer disabled:opacity-50 whitespace-nowrap"
            >
              <RefreshCw className={cx("h-3.5 w-3.5", isRefreshing && "animate-spin")} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
            {onSignOut ? (
              <button
                type="button"
                onClick={onSignOut}
                title="Sign out"
                className="inline-flex items-center gap-1.5 border border-slate-700 bg-slate-900 p-1.5 sm:px-2.5 sm:py-1 text-[11px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded transition cursor-pointer whitespace-nowrap"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Sign Out</span>
              </button>
            ) : null}
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-6xl px-3 py-3 sm:px-4 sm:py-4 space-y-3.5">
        {feedback ? (
          <div
            className={cx(
              "px-3 py-2 text-xs rounded border flex items-center justify-between gap-3",
              feedback.type === "success"
                ? "border-emerald-500/40 bg-emerald-950/30 text-emerald-200"
                : "border-rose-500/40 bg-rose-950/30 text-rose-200"
            )}
          >
            <span>{feedback.text}</span>
            <button
              type="button"
              onClick={() => setFeedback(null)}
              className="text-slate-400 hover:text-white shrink-0"
              aria-label="Dismiss notification"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : null}

        {/* Top Summary & Request Action Bar */}
        <div className="border border-slate-800 bg-[#090e1c] px-3 py-2.5 sm:px-4 sm:py-2.5 rounded-lg flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-950/30 px-2 py-0.5 font-mono text-amber-200">
              <span className="font-sans text-amber-300/80">My Quota:</span>
              <span className="font-bold">
                {myTotalPendingUnits} / {MAX_PENDING_UNITS}
              </span>
            </span>
            <span className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-slate-300">
              <span className="font-sans text-slate-400">Active Items:</span>
              <span className="font-bold text-white">{queueData?.totalItems ?? 0}</span>
            </span>
            <span className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-slate-300">
              <span className="font-sans text-slate-400">Total Units:</span>
              <span className="font-bold text-white">{queueData?.totalUnits ?? 0}</span>
            </span>
          </div>

          <button
            type="button"
            onClick={() => openRequestModal()}
            disabled={remainingQuota <= 0}
            className="inline-flex items-center justify-center gap-1.5 rounded border border-amber-500/60 bg-amber-500/15 hover:bg-amber-500/25 px-3 py-1.5 text-xs font-semibold text-amber-200 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Request Auction Item</span>
          </button>
        </div>

        {isLoading ? (
          <div className="border border-slate-800 bg-[#090e1c] rounded-lg py-10 flex items-center justify-center gap-2.5 text-xs text-slate-400">
            <RefreshCw className="h-4 w-4 animate-spin text-amber-400" />
            <span>Loading live guild auction queue...</span>
          </div>
        ) : loadError ? (
          <div className="border border-rose-500/40 bg-rose-950/20 rounded-lg p-5 text-center space-y-2.5">
            <p className="text-xs text-rose-300">{loadError}</p>
            <button
              type="button"
              onClick={() => void fetchAuctionData(false)}
              className="rounded border border-rose-500/50 bg-rose-900/40 px-3 py-1 text-xs font-semibold text-rose-100 hover:bg-rose-900/60 transition"
            >
              Retry
            </button>
          </div>
        ) : (
          <>
            {/* Section 1: My Active Bids */}
            <section className="border border-slate-800 bg-[#090e1c] p-3 sm:p-4 rounded-lg space-y-2.5">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 border-b border-slate-800/80 pb-2">
                <div>
                  <h2 className="text-xs sm:text-sm font-bold text-white">My Active Auction Requests</h2>
                  <p className="text-[11px] text-slate-400">
                    Your live queue positions across Cards, Gear, and Relics. Cancel anytime if your needs change.
                  </p>
                </div>
                <span className="text-[11px] font-mono text-slate-400 self-start sm:self-auto">
                  {myActiveBids.length} item(s) • {myTotalPendingUnits} pending unit(s)
                </span>
              </div>

              {myActiveBids.length === 0 ? (
                <div className="py-4 text-center text-xs text-slate-400 space-y-2">
                  <p>You have no active pending bids right now.</p>
                  <button
                    type="button"
                    onClick={() => openRequestModal()}
                    className="inline-flex items-center gap-1 rounded border border-amber-500/50 bg-amber-500/10 hover:bg-amber-500/20 px-3 py-1 text-xs font-semibold text-amber-200 transition"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Submit Your First Bid</span>
                  </button>
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-2">
                  {myActiveBids.map((bid) => (
                    <div
                      key={`${bid.category}-${bid.itemName}`}
                      className="rounded border border-slate-800 bg-[#060a14] px-2.5 py-2 flex flex-col justify-between gap-1.5"
                    >
                      <div className="flex items-start justify-between gap-1.5">
                        <span className="text-xs font-semibold text-white leading-tight truncate" title={bid.itemName}>
                          {bid.itemName}
                        </span>
                        <span
                          className={cx(
                            "shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-mono font-semibold whitespace-nowrap",
                            bid.rank === 1
                              ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
                              : "border-slate-700 bg-slate-800 text-slate-300"
                          )}
                        >
                          #{bid.rank} / {bid.totalBidders}
                        </span>
                      </div>

                      <div className="flex items-center justify-between gap-1.5 text-[11px]">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={cx(
                              "rounded border px-1.5 py-0.5 text-[10px] font-semibold",
                              CATEGORY_BADGE_STYLES[bid.category] || "border-slate-700 bg-slate-800 text-slate-300"
                            )}
                          >
                            {bid.category}
                          </span>
                          <span className="font-mono text-slate-400">
                            Qty: <strong className="text-slate-200">{bid.qty}</strong>
                          </span>
                        </div>

                        {bid.requestId ? (
                          <button
                            type="button"
                            onClick={() => void handleCancelBid(bid)}
                            disabled={cancellingRequestId === bid.requestId}
                            className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-950/30 hover:bg-rose-900/40 px-2 py-0.5 text-[10px] font-semibold text-rose-200 transition cursor-pointer disabled:opacity-50"
                          >
                            <Trash2 className="h-2.5 w-2.5" />
                            <span>
                              {cancellingRequestId === bid.requestId
                                ? "..."
                                : bid.qty > 1
                                  ? "Cancel 1u"
                                  : "Cancel"}
                            </span>
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Section 2: Live Guild Auction Queue */}
            <section className="border border-slate-800 bg-[#090e1c] p-3 sm:p-4 rounded-lg space-y-3">
              <div className="flex flex-col gap-2.5 md:flex-row md:items-center md:justify-between border-b border-slate-800/80 pb-2.5">
                <div>
                  <h2 className="text-xs sm:text-sm font-bold text-white">Live Guild Auction Queue</h2>
                  <p className="text-[11px] text-slate-400">
                    Browse demand across all Cards, Gear, and Relics ordered by priority and queue time.
                  </p>
                </div>

                <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                  {/* Category Filter Pills */}
                  <div className="flex items-center gap-1 flex-wrap">
                    {(["All", "Card", "Gear", "Relic", "Chest", "Material"] as const).map((cat) => {
                      const count =
                        cat === "All"
                          ? queueData?.totalUnits ?? 0
                          : cat === "Card"
                            ? queueData?.categoryBreakdown?.cards ?? 0
                            : cat === "Gear"
                              ? queueData?.categoryBreakdown?.gears ?? 0
                              : cat === "Relic"
                                ? queueData?.categoryBreakdown?.relics ?? 0
                                : cat === "Chest"
                                  ? queueData?.categoryBreakdown?.chests ?? 0
                                  : queueData?.categoryBreakdown?.materials ?? 0;
                      const label = cat === "All" ? "All" : `${cat}s`;
                      return (
                        <button
                          key={cat}
                          type="button"
                          onClick={() => setSelectedCategory(cat)}
                          className={cx(
                            "rounded border px-2 py-0.5 text-[11px] font-semibold transition cursor-pointer",
                            selectedCategory === cat
                              ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                              : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                          )}
                        >
                          {label} <span className="font-mono text-[10px] opacity-80">({count})</span>
                        </button>
                      );
                    })}
                  </div>

                  {/* Search Bar */}
                  <label htmlFor="standalone-auction-search" className="relative w-full sm:w-52">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                    <input
                      id="standalone-auction-search"
                      name="standaloneAuctionSearch"
                      type="text"
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder="Search item or player..."
                      aria-label="Search auction items or bidders"
                      className="h-7 w-full rounded border border-slate-700 bg-slate-950 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-amber-500 focus:outline-none"
                    />
                  </label>
                </div>
              </div>

              {filteredItems.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-500">
                  No pending auction items match your filter.
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
                  {filteredItems.map((item, itemIndex) => {
                    const itemKey = `${item.category}:::${item.itemName}`;
                    const hasActiveSearch = searchQuery.trim().length > 0;
                    const isExpanded = !!expandedItems[itemKey] || hasActiveSearch;
                    const visibleBidders = isExpanded ? item.bidders : item.bidders.slice(0, 5);
                    const myDeepIndex = !isExpanded
                      ? item.bidders.findIndex((b, i) => i >= 5 && isCallerRecord(b))
                      : -1;
                    const myDeepBidder = myDeepIndex >= 5 ? item.bidders[myDeepIndex] : null;

                    return (
                      <div
                        key={itemKey}
                        className="rounded border border-slate-800 bg-[#060a14] p-2.5 flex flex-col justify-between gap-2 min-w-0"
                      >
                        <div>
                          <div className="flex items-start justify-between gap-2 border-b border-slate-800/70 pb-1.5">
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span
                                  className={cx(
                                    "shrink-0 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold",
                                    CATEGORY_BADGE_STYLES[item.category] ||
                                      "border-slate-700 bg-slate-800 text-slate-300"
                                  )}
                                >
                                  {item.category}
                                </span>
                                <h3
                                  className="text-xs font-bold text-white truncate"
                                  title={item.itemName}
                                >
                                  {item.itemName}
                                </h3>
                              </div>
                              <p className="mt-0.5 text-[10px] font-mono text-slate-400">
                                {item.totalBidders} bidder(s) • {item.totalUnits} total unit(s)
                              </p>
                            </div>

                            <button
                              type="button"
                              onClick={() => openRequestModal(item.category, item.itemName)}
                              disabled={remainingQuota <= 0}
                              className="shrink-0 inline-flex items-center gap-0.5 rounded border border-amber-500/40 bg-amber-950/30 hover:bg-amber-900/40 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200 transition cursor-pointer disabled:opacity-40"
                            >
                              <Plus className="h-2.5 w-2.5" />
                              <span>Bid</span>
                            </button>
                          </div>

                          <ol className="mt-1.5 space-y-1">
                            {visibleBidders.map((bidder, idx) => {
                              const isMe = isCallerRecord(bidder);
                              return (
                                <li
                                  key={`${item.itemName}-${bidder.ign}-${idx}`}
                                  className={cx(
                                    "flex items-center justify-between gap-1.5 rounded px-2 py-1 text-[11px]",
                                    isMe
                                      ? "border border-emerald-500/40 bg-emerald-950/25 text-emerald-100"
                                      : idx === 0
                                        ? "border border-amber-500/25 bg-amber-950/15 text-slate-100"
                                        : "bg-slate-900/50 text-slate-300"
                                  )}
                                >
                                  <div className="flex items-center gap-1.5 min-w-0">
                                    <span
                                      className={cx(
                                        "font-mono text-[10px] font-bold w-5 shrink-0",
                                        idx === 0 ? "text-amber-300" : "text-slate-500"
                                      )}
                                    >
                                      #{idx + 1}
                                    </span>
                                    <span className="font-medium truncate">{bidder.ign}</span>
                                    {isMe ? (
                                      <span className="rounded bg-emerald-500/20 border border-emerald-500/40 px-1 py-0 text-[9px] font-semibold text-emerald-200 shrink-0">
                                        You
                                      </span>
                                    ) : null}
                                    {bidder.isPriority && bidder.priorityRank ? (
                                      <span className="rounded bg-amber-500/15 border border-amber-500/40 px-1 py-0 text-[9px] font-mono font-semibold text-amber-200 shrink-0">
                                        Prio #{bidder.priorityRank}
                                      </span>
                                    ) : null}
                                  </div>
                                  <span className="font-mono text-[10px] text-slate-400 shrink-0">
                                    {bidder.qty}u
                                  </span>
                                </li>
                              );
                            })}

                            {myDeepBidder ? (
                              <li className="flex items-center justify-between gap-1.5 rounded border border-emerald-500/40 bg-emerald-950/25 px-2 py-1 text-[11px] text-emerald-100">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <span className="font-mono text-[10px] font-bold w-5 shrink-0 text-emerald-300">
                                    #{myDeepIndex + 1}
                                  </span>
                                  <span className="font-medium truncate">{myDeepBidder.ign}</span>
                                  <span className="rounded bg-emerald-500/20 border border-emerald-500/40 px-1 py-0 text-[9px] font-semibold text-emerald-200 shrink-0">
                                    You
                                  </span>
                                </div>
                                <span className="font-mono text-[10px] text-emerald-200 shrink-0">
                                  {myDeepBidder.qty}u
                                </span>
                              </li>
                            ) : null}
                          </ol>
                        </div>

                        {item.bidders.length > 5 && !hasActiveSearch ? (
                          <button
                            type="button"
                            onClick={() => toggleExpandRow(itemIndex)}
                            className="flex w-full items-center justify-center gap-1 rounded border border-slate-800 bg-slate-900/40 py-1 text-[11px] font-semibold text-slate-400 hover:border-slate-700 hover:text-slate-200 transition cursor-pointer"
                          >
                            <span>
                              {isExpanded
                                ? "Show less"
                                : `Show all ${item.bidders.length} bidders (+${item.bidders.length - 5} more)`}
                            </span>
                            <ChevronDown
                              className={cx(
                                "h-3 w-3 transition-transform duration-150",
                                isExpanded && "rotate-180"
                              )}
                            />
                          </button>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {/* Section 3: Read-Only Category Priority Lists (Only rendered when server sends officer priority payload) */}
            {queueData?.priorities ? (
              <section className="border border-slate-800 bg-[#090e1c] p-3 sm:p-4 rounded-lg space-y-2.5">
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 border-b border-slate-800/80 pb-2">
                  <div>
                    <h2 className="text-xs sm:text-sm font-bold text-white">
                      Category Priority Lists (Read-Only)
                    </h2>
                    <p className="text-[11px] text-slate-400">
                      To reorder priority lists or award items, open the main Admin Dashboard via Portal.
                    </p>
                  </div>
                  <Link
                    href="/"
                    className="self-start sm:self-auto rounded border border-blue-500/40 bg-blue-950/30 hover:bg-blue-900/40 px-2.5 py-1 text-[11px] font-semibold text-blue-200 transition"
                  >
                    Open Admin Dashboard
                  </Link>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
                  {(["Card", "Relic", "Gear", "Chest", "Material"] as const).map((cat) => {
                    const list = queueData.priorities?.[cat] || [];
                    return (
                      <div
                        key={cat}
                        className="rounded border border-slate-800 bg-[#060a14] p-2.5 space-y-1.5"
                      >
                        <div className="flex items-center justify-between">
                          <span
                            className={cx(
                              "rounded border px-1.5 py-0.5 text-[10px] font-semibold",
                              CATEGORY_BADGE_STYLES[cat]
                            )}
                          >
                            {cat} Priority
                          </span>
                          <span className="text-[10px] font-mono text-slate-500">{list.length}</span>
                        </div>
                        {list.length === 0 ? (
                          <p className="text-[11px] text-slate-500 py-1.5">No priority members listed.</p>
                        ) : (
                          <ol className="space-y-1 text-[11px] max-h-48 overflow-y-auto pr-1">
                            {list.map((ign, idx) => (
                              <li
                                key={`${cat}-${ign}-${idx}`}
                                className="flex items-center gap-1.5 rounded bg-slate-900/60 px-2 py-0.5 text-slate-200"
                              >
                                <span className="font-mono text-[10px] text-amber-300 w-5 shrink-0">
                                  #{idx + 1}
                                </span>
                                <span className="truncate">{ign}</span>
                              </li>
                            ))}
                          </ol>
                        )}
                      </div>
                    );
                  })}
                </div>
              </section>
            ) : null}

            {/* Section 4: Recent Awards */}
            <section className="border border-slate-800 bg-[#090e1c] p-3 sm:p-4 rounded-lg space-y-2.5">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 border-b border-slate-800/80 pb-2">
                <div className="flex items-center gap-1.5">
                  <Trophy className="h-3.5 w-3.5 text-amber-400" />
                  <h2 className="text-xs sm:text-sm font-bold text-white">Loot Award History</h2>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setAwardsTab("mine")}
                    className={cx(
                      "rounded border px-2 py-0.5 text-[11px] font-semibold transition cursor-pointer",
                      awardsTab === "mine"
                        ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200"
                        : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                    )}
                  >
                    My Wins ({myWins.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setAwardsTab("guild")}
                    className={cx(
                      "rounded border px-2 py-0.5 text-[11px] font-semibold transition cursor-pointer",
                      awardsTab === "guild"
                        ? "border-amber-500/60 bg-amber-500/15 text-amber-200"
                        : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                    )}
                  >
                    Recent Guild Drops ({queueData?.recentAwards?.length ?? 0})
                  </button>
                </div>
              </div>

              {displayedAwards.length === 0 ? (
                <p className="py-4 text-center text-xs text-slate-500">
                  {awardsTab === "mine"
                    ? "No loot awards recorded for your character yet."
                    : "No recent guild loot awards found."}
                </p>
              ) : (
                <div className="overflow-x-auto max-h-56 overflow-y-auto">
                  <table className="w-full text-left text-[11px]">
                    <thead className="border-b border-slate-800 bg-[#060a14] text-[10px] uppercase text-slate-400 sticky top-0">
                      <tr>
                        <th className="px-2.5 py-1.5">Item</th>
                        <th className="px-2.5 py-1.5">Category</th>
                        <th className="px-2.5 py-1.5">Recipient</th>
                        <th className="px-2.5 py-1.5">Unit</th>
                        <th className="px-2.5 py-1.5 text-right">Awarded</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 text-slate-300">
                      {displayedAwards.slice(0, 25).map((award, idx) => (
                        <tr key={`${award.requestId || award.itemName}-${idx}`}>
                          <td className="px-2.5 py-1.5 font-medium text-white">{award.itemName}</td>
                          <td className="px-2.5 py-1.5 text-slate-400">{award.category}</td>
                          <td className="px-2.5 py-1.5 font-medium text-emerald-300">{award.ign}</td>
                          <td className="px-2.5 py-1.5 font-mono">{award.unitLabel || "1/1"}</td>
                          <td className="px-2.5 py-1.5 text-right font-mono text-slate-500">
                            {formatAwardTimestamp(award.timestamp)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </div>

      {/* Request Auction Item Modal */}
      {isRequestModalOpen ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="standalone-auction-request-title"
        >
          <div className="w-full max-w-md rounded-lg border border-slate-700 bg-[#090e1c] shadow-2xl overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <div>
                <h3 id="standalone-auction-request-title" className="text-sm font-bold text-white">
                  Request Auction Item
                </h3>
                <p className="text-[11px] text-slate-400">
                  Submitting as <span className="text-amber-300 font-semibold">{callerIgn}</span> •{" "}
                  {remainingQuota} unit(s) remaining in quota
                </p>
              </div>
              <button
                type="button"
                onClick={() => setIsRequestModalOpen(false)}
                className="text-slate-400 hover:text-white p-1"
                aria-label="Close modal"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={handleSubmitRequest} className="p-4 space-y-4">
              {requestModalError ? (
                <div className="rounded border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-xs text-rose-200">
                  {requestModalError}
                </div>
              ) : null}

              {/* Category Picker */}
              <div className="space-y-1.5">
                <span
                  id="standalone-auction-category-label"
                  className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400"
                >
                  Category
                </span>
                <div
                  role="group"
                  aria-labelledby="standalone-auction-category-label"
                  className="grid grid-cols-2 sm:grid-cols-5 gap-2"
                >
                  {(["Card", "Gear", "Relic", "Chest", "Material"] as const).map((cat) => (
                    <button
                      key={cat}
                      type="button"
                      onClick={() => handleCategoryChangeInModal(cat)}
                      className={cx(
                        "rounded border py-2 text-xs font-semibold transition cursor-pointer",
                        requestCategory === cat
                          ? "border-amber-500 bg-amber-500/20 text-amber-200"
                          : "border-slate-700 bg-slate-950 text-slate-400 hover:text-white"
                      )}
                    >
                      {cat}
                    </button>
                  ))}
                </div>
              </div>

              {/* Item Picker — Custom Lunaris-Themed Dropdowns & Pills */}
              {requestCategory === "Relic" ? (
                <div className="space-y-3">
                  {/* Relic Base Custom Dropdown */}
                  <div className="space-y-1.5">
                    <span
                      id="standalone-relic-base-label"
                      className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400"
                    >
                      Relic Name
                    </span>
                    <div className="relative">
                      <button
                        type="button"
                        id="standalone-relic-base"
                        aria-labelledby="standalone-relic-base-label"
                        aria-haspopup="listbox"
                        aria-expanded={isRelicBaseDropdownOpen}
                        onClick={() => setIsRelicBaseDropdownOpen((v) => !v)}
                        className="flex h-9 w-full items-center justify-between rounded border border-slate-700 bg-slate-950 px-3 text-xs text-slate-100 hover:border-amber-500/60 focus:border-amber-500 focus:outline-none transition cursor-pointer"
                      >
                        <span className="truncate font-medium">{relicBase}</span>
                        <ChevronDown
                          className={cx(
                            "h-3.5 w-3.5 text-slate-400 shrink-0 transition-transform duration-150",
                            isRelicBaseDropdownOpen && "rotate-180 text-amber-400"
                          )}
                        />
                      </button>

                      {isRelicBaseDropdownOpen ? (
                        <div
                          role="listbox"
                          aria-labelledby="standalone-relic-base-label"
                          className="mt-1 max-h-48 w-full overflow-y-auto rounded border border-slate-700 bg-[#060a14] py-1 shadow-2xl divide-y divide-slate-800/40"
                        >
                          {CANONICAL_RELIC_BASES.map((base) => {
                            const isSelected = relicBase === base;
                            return (
                              <button
                                key={base}
                                type="button"
                                role="option"
                                aria-selected={isSelected}
                                onClick={() => {
                                  const tiers = getRelicTiersForBase(base);
                                  const nextTier = tiers.includes(relicTier) ? relicTier : tiers[0] || "Divine";
                                  setRelicBase(base);
                                  setRelicTier(nextTier);
                                  setRequestItemName(`${base}: ${nextTier}`);
                                  setIsRelicBaseDropdownOpen(false);
                                }}
                                className={cx(
                                  "flex w-full items-center justify-between px-3 py-1.5 text-left text-xs transition cursor-pointer",
                                  isSelected
                                    ? "bg-amber-500/15 text-amber-200 font-semibold"
                                    : "text-slate-300 hover:bg-slate-800/70 hover:text-white"
                                )}
                              >
                                <span className="truncate">{base}</span>
                                {isSelected ? (
                                  <Check className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                                ) : null}
                              </button>
                            );
                          })}
                        </div>
                      ) : null}
                    </div>
                  </div>

                  {/* Relic Tier Pills */}
                  <div className="space-y-1.5">
                    <span
                      id="standalone-relic-tier-label"
                      className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400"
                    >
                      Relic Tier
                    </span>
                    <div
                      role="group"
                      aria-labelledby="standalone-relic-tier-label"
                      className="grid grid-cols-3 sm:grid-cols-5 gap-1.5"
                    >
                      {relicTierOptions.map((tier) => {
                        const isSelected = relicTier === tier;
                        return (
                          <button
                            key={tier}
                            type="button"
                            onClick={() => {
                              setRelicTier(tier);
                              setRequestItemName(`${relicBase}: ${tier}`);
                            }}
                            className={cx(
                              "rounded border px-2 py-1.5 text-[11px] font-semibold transition cursor-pointer truncate",
                              isSelected
                                ? "border-amber-500 bg-amber-500/20 text-amber-200"
                                : "border-slate-700 bg-slate-950 text-slate-400 hover:text-white"
                            )}
                          >
                            {tier}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="space-y-1.5">
                  <span
                    id="standalone-auction-item-label"
                    className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400"
                  >
                    Item Name
                  </span>
                  <div className="relative">
                    <button
                      type="button"
                      id="standalone-auction-item"
                      aria-labelledby="standalone-auction-item-label"
                      aria-haspopup="listbox"
                      aria-expanded={isItemDropdownOpen}
                      onClick={() => setIsItemDropdownOpen((v) => !v)}
                      className="flex h-9 w-full items-center justify-between rounded border border-slate-700 bg-slate-950 px-3 text-xs text-slate-100 hover:border-amber-500/60 focus:border-amber-500 focus:outline-none transition cursor-pointer"
                    >
                      <span className="truncate font-medium">
                        {requestItemName || `Select ${requestCategory}...`}
                      </span>
                      <ChevronDown
                        className={cx(
                          "h-3.5 w-3.5 text-slate-400 shrink-0 transition-transform duration-150",
                          isItemDropdownOpen && "rotate-180 text-amber-400"
                        )}
                      />
                    </button>

                    {isItemDropdownOpen ? (
                      <div className="mt-1 rounded border border-slate-700 bg-[#060a14] shadow-2xl overflow-hidden">
                        <div className="border-b border-slate-800 p-1.5">
                          <input
                            id="standalone-modal-item-filter"
                            name="standaloneModalItemFilter"
                            type="text"
                            value={modalItemSearch}
                            onChange={(e) => setModalItemSearch(e.target.value)}
                            placeholder={`Filter ${requestCategory.toLowerCase()}s...`}
                            aria-label={`Filter ${requestCategory} catalog items`}
                            className="h-7 w-full rounded border border-slate-800 bg-slate-950 px-2.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-amber-500 focus:outline-none"
                          />
                        </div>
                        <div
                          role="listbox"
                          aria-labelledby="standalone-auction-item-label"
                          className="max-h-48 overflow-y-auto py-1 divide-y divide-slate-800/40"
                        >
                          {CANONICAL_AUCTION_CATALOG[requestCategory]
                            .filter((item) =>
                              !modalItemSearch.trim()
                                ? true
                                : item.toLowerCase().includes(modalItemSearch.trim().toLowerCase())
                            )
                            .map((item) => {
                              const isSelected = requestItemName === item;
                              return (
                                <button
                                  key={item}
                                  type="button"
                                  role="option"
                                  aria-selected={isSelected}
                                  onClick={() => {
                                    setRequestItemName(item);
                                    setIsItemDropdownOpen(false);
                                    setModalItemSearch("");
                                  }}
                                  className={cx(
                                    "flex w-full items-center justify-between px-3 py-1.5 text-left text-xs transition cursor-pointer",
                                    isSelected
                                      ? "bg-amber-500/15 text-amber-200 font-semibold"
                                      : "text-slate-300 hover:bg-slate-800/70 hover:text-white"
                                  )}
                                >
                                  <span className="truncate">{item}</span>
                                  {isSelected ? (
                                    <Check className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                                  ) : null}
                                </button>
                              );
                            })}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>
              )}

              {/* Quantity Picker (1-5 per request, matching /api/member/auction/request) */}
              <div className="space-y-1.5">
                <span
                  id="standalone-auction-qty-label"
                  className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400"
                >
                  Quantity (1–5 per submission)
                </span>
                <div
                  role="group"
                  aria-labelledby="standalone-auction-qty-label"
                  className="grid grid-cols-5 gap-1.5"
                >
                  {[1, 2, 3, 4, 5].map((num) => (
                    <button
                      key={num}
                      type="button"
                      disabled={num > remainingQuota}
                      onClick={() => setRequestQty(num)}
                      className={cx(
                        "rounded border py-1.5 text-xs font-mono font-bold transition cursor-pointer disabled:opacity-35 disabled:cursor-not-allowed",
                        requestQty === num
                          ? "border-amber-500 bg-amber-500/20 text-amber-200"
                          : "border-slate-700 bg-slate-950 text-slate-400 hover:text-white"
                      )}
                    >
                      {num}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
                <button
                  type="button"
                  onClick={() => setIsRequestModalOpen(false)}
                  className="rounded border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:text-white transition"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmittingRequest || remainingQuota <= 0}
                  className="rounded border border-amber-500/60 bg-amber-500/20 hover:bg-amber-500/30 px-4 py-2 text-xs font-semibold text-amber-100 transition cursor-pointer disabled:opacity-50"
                >
                  {isSubmittingRequest ? "Submitting..." : "Submit Bid"}
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}
    </div>
  );
}
