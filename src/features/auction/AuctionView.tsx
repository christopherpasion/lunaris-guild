"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Flame,
  GripVertical,
  RefreshCw,
  RotateCcw,
  Search,
  SkipForward,
  Trophy,
  X
} from "lucide-react";
import type { Member } from "@/src/types";
import {
  ClassBadge,
  cx,
  MemberName,
  StatPill
} from "@/src/features/shared/class-styles";

export interface LiveAuctionBidder {
  ign: string;
  qty: number;
  requestId?: string;
  isPriority?: boolean;
  priorityRank?: number;
}

export interface LiveAuctionItem {
  itemName: string;
  category: "Card" | "Gear" | "Relic" | "Chest" | "Material";
  totalUnits: number;
  totalBidders: number;
  bidders: LiveAuctionBidder[];
}

export interface LiveAwardedItem {
  requestId: string;
  ign: string;
  category: string;
  itemName: string;
  unitLabel: string;
  status: string;
  timestamp: string;
}

export interface LiveAuctionPayload {
  success: boolean;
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
  items: LiveAuctionItem[];
  recentAwards: LiveAwardedItem[];
  priorities?: {
    Card: string[];
    Relic: string[];
    Gear: string[];
    Chest: string[];
    Material: string[];
  };
  syncedAt: string;
}

export interface PriorityCategoryColumnProps {
  category: "Card" | "Relic" | "Gear" | "Chest" | "Material";
  title: string;
  accentClass: string;
  headerBadge: string;
  priorities: string[];
  guildMembers: Member[];
  onUpdate: (newOrder: string[]) => void;
  onReorder?: (newOrder: string[], previousOrder: string[], movedIgn: string, newRank: number) => void;
  isSaving: boolean;
  searchQuery?: string;
}

export function PriorityCategoryColumn({
  category,
  title,
  accentClass,
  headerBadge,
  priorities,
  guildMembers,
  onUpdate,
  onReorder,
  isSaving,
  searchQuery
}: PriorityCategoryColumnProps) {
  const [newIgn, setNewIgn] = useState("");
  const [inputError, setInputError] = useState<string | null>(null);
  const [draggedIndex, setDraggedIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);

  const memberLookup = useMemo(() => {
    const map = new Map<string, Member>();
    for (const m of guildMembers) {
      if (m?.ign) map.set(m.ign.toLowerCase().trim(), m);
      const prevs = m?.previousIgns || (m as any)?.previous_igns;
      if (Array.isArray(prevs)) {
        for (const prev of prevs) {
          if (typeof prev === "string" && prev.trim()) {
            map.set(prev.toLowerCase().trim(), m);
          }
        }
      }
    }
    return map;
  }, [guildMembers]);

  const normalizedQuery = searchQuery?.toLowerCase().trim() || "";
  const matchingCount = useMemo(() => {
    if (!normalizedQuery) return priorities.length;
    return priorities.filter((ign) => {
      const m = memberLookup.get(ign.toLowerCase().trim());
      return (
        ign.toLowerCase().includes(normalizedQuery) ||
        (m?.mainClass && m.mainClass.toLowerCase().includes(normalizedQuery)) ||
        (m?.buildType && m.buildType.toLowerCase().includes(normalizedQuery)) ||
        (m?.role && m.role.toLowerCase().includes(normalizedQuery))
      );
    }).length;
  }, [priorities, normalizedQuery, memberLookup]);

  const handleDragStart = (e: React.DragEvent, index: number) => {
    if (isSaving) return;
    setDraggedIndex(index);
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", String(index));
  };

  const handleDragOver = (e: React.DragEvent, index: number) => {
    e.preventDefault();
    if (isSaving || draggedIndex === null) return;
    e.dataTransfer.dropEffect = "move";
    if (dragOverIndex !== index) {
      setDragOverIndex(index);
    }
  };

  const handleDrop = (e: React.DragEvent, targetIndex: number) => {
    e.preventDefault();
    if (isSaving || draggedIndex === null || draggedIndex === targetIndex) {
      setDraggedIndex(null);
      setDragOverIndex(null);
      return;
    }

    const previousOrder = [...priorities];
    const next = [...priorities];
    const [movedItem] = next.splice(draggedIndex, 1);
    next.splice(targetIndex, 0, movedItem);

    setDraggedIndex(null);
    setDragOverIndex(null);

    if (onReorder) {
      onReorder(next, previousOrder, movedItem, targetIndex + 1);
    } else {
      onUpdate(next);
    }
  };

  const handleDragEnd = () => {
    setDraggedIndex(null);
    setDragOverIndex(null);
  };

  const handleRemove = (ignToRemove: string) => {
    if (isSaving) return;
    const next = priorities.filter((x) => x.toLowerCase().trim() !== ignToRemove.toLowerCase().trim());
    onUpdate(next);
  };

  const handleAdd = (e: React.FormEvent) => {
    e.preventDefault();
    setInputError(null);
    const candidate = newIgn.trim();
    if (!candidate || isSaving) return;

    // Validate member identity against active guild membership (B20-F10)
    const matchedMember = memberLookup.get(candidate.toLowerCase());
    if (!matchedMember) {
      setInputError(`'${candidate}' is not an active guild member.`);
      return;
    }

    // Reject duplicates already present in priority list under active or previous IGN
    const canonicalIgn = matchedMember.ign;
    if (
      priorities.some(
        (x) =>
          x.toLowerCase().trim() === canonicalIgn.toLowerCase().trim() ||
          x.toLowerCase().trim() === candidate.toLowerCase()
      )
    ) {
      setInputError(`'${canonicalIgn}' is already in the ${category} priority list.`);
      return;
    }

    // Use canonical member IGN casing
    onUpdate([...priorities, canonicalIgn]);
    setNewIgn("");
    setInputError(null);
  };

  return (
    <div className={cx("flex flex-col border border-slate-800 bg-slate-950/70 shadow-sm", accentClass)}>
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-800 bg-slate-900/40 p-3.5">
        <div className="flex items-center gap-2">
          <span className="font-heading font-semibold text-xs tracking-wide text-slate-100 uppercase">
            {title}
          </span>
          <span className={cx("rounded border px-1.5 py-0.5 text-[10px] font-semibold", headerBadge)}>
            {category}
          </span>
        </div>
        <span className="font-mono text-xs text-slate-400">
          {normalizedQuery ? `${matchingCount} of ${priorities.length} match` : `${priorities.length} in priority`}
        </span>
      </div>

      {/* List */}
      <div className="flex-1 p-3 space-y-2 min-h-[220px]">
        {priorities.length === 0 ? (
          <div className="flex h-36 items-center justify-center text-center text-xs text-slate-400 italic">
            No members currently prioritized for {category}.
          </div>
        ) : (
          priorities.map((ign, idx) => {
            const member = memberLookup.get(ign.toLowerCase().trim());
            const isDragging = draggedIndex === idx;
            const isTarget = dragOverIndex === idx;

            const matchesSearch =
              !normalizedQuery ||
              ign.toLowerCase().includes(normalizedQuery) ||
              (member?.mainClass && member.mainClass.toLowerCase().includes(normalizedQuery)) ||
              (member?.buildType && member.buildType.toLowerCase().includes(normalizedQuery)) ||
              (member?.role && member.role.toLowerCase().includes(normalizedQuery));

            return (
              <div
                key={`${category}:::${ign.toLowerCase().trim()}:::${idx}`}
                draggable={!isSaving}
                onDragStart={(e) => handleDragStart(e, idx)}
                onDragOver={(e) => handleDragOver(e, idx)}
                onDragLeave={() => {
                  if (dragOverIndex === idx) setDragOverIndex(null);
                }}
                onDrop={(e) => handleDrop(e, idx)}
                onDragEnd={handleDragEnd}
                className={cx(
                  "group flex items-center justify-between gap-2 border px-2.5 py-2 transition-all select-none rounded-sm touch-manipulation",
                  normalizedQuery && !matchesSearch && "opacity-25 grayscale scale-[0.99]",
                  normalizedQuery && matchesSearch && "border-amber-400/90 bg-amber-500/15 ring-1 ring-amber-400/50 shadow-sm",
                  isDragging
                    ? "opacity-35 border-dashed border-amber-500/60 bg-amber-950/20"
                    : isTarget
                    ? "border-amber-400 bg-amber-500/15 ring-1 ring-amber-400/40 shadow-[0_0_12px_rgba(245,158,11,0.2)]"
                    : !normalizedQuery
                    ? "border-slate-800/80 bg-slate-900/40 hover:border-slate-700 hover:bg-slate-900/80"
                    : ""
                )}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <div
                    className="cursor-grab active:cursor-grabbing text-slate-500 group-hover:text-slate-300 p-0.5 rounded hover:bg-slate-800/60 transition-colors shrink-0"
                    title="Drag to reorder"
                    aria-label={`Drag to reorder ${ign}`}
                  >
                    <GripVertical className="h-3.5 w-3.5" />
                  </div>
                  <span className="font-mono text-xs font-semibold text-slate-400 w-5 shrink-0">
                    {String(idx + 1).padStart(2, "0")}
                  </span>
                  <div className="min-w-0 truncate">
                    <span className="text-xs font-semibold text-slate-100 truncate block">
                      {ign}
                    </span>
                    {member ? (
                      <span className="text-[10px] text-slate-400 truncate block">
                        {member.mainClass} · {member.buildType || member.role}
                      </span>
                    ) : null}
                  </div>
                </div>

                {/* Actions: Removed Up/Down buttons per user request */}
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => handleRemove(ign)}
                    disabled={isSaving}
                    title="Remove from Priority"
                    aria-label={`Remove ${ign} from priority`}
                    className="h-6 w-6 rounded border border-rose-900/40 bg-rose-950/30 text-[11px] font-mono text-rose-300 hover:bg-rose-900/60 hover:text-rose-100 disabled:opacity-20 transition"
                  >
                    ✕
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Add Member Form */}
      {inputError ? (
        <div className="border-t border-rose-900/40 bg-rose-950/40 px-3 py-1 text-[11px] text-rose-300">
          {inputError}
        </div>
      ) : null}
      <form onSubmit={handleAdd} className="border-t border-slate-800/80 bg-slate-900/30 p-2.5 flex items-center gap-2">
        <input
          id={`auction-priority-ign-${category.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}
          name={`auctionPriorityIgn_${category.toLowerCase().replace(/[^a-z0-9]+/g, "_")}`}
          type="text"
          autoComplete="off"
          aria-label={`Add member IGN to ${category} priority list`}
          list={`datalist-members-${category}`}
          value={newIgn}
          onChange={(e) => {
            setNewIgn(e.target.value);
            if (inputError) setInputError(null);
          }}
          placeholder="Add member IGN..."
          className="flex-1 border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 placeholder-slate-500 focus:border-slate-600 focus:outline-none"
        />
        <datalist id={`datalist-members-${category}`}>
          {guildMembers
            .filter((m) => m?.ign && !priorities.some((p) => p.toLowerCase() === m.ign.toLowerCase()))
            .map((m) => (
              <option key={m.id} value={m.ign}>
                {m.ign} ({m.mainClass})
              </option>
            ))}
        </datalist>
        <button
          type="submit"
          disabled={!newIgn.trim() || isSaving}
          className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white disabled:opacity-30 transition"
        >
          Add
        </button>
      </form>
    </div>
  );
}

export function AuctionView({ guildMembers }: { guildMembers: Member[] }) {
  const [data, setData] = useState<LiveAuctionPayload | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  
  // Tier 1 & Tier 2 Navigation States
  const [viewMode, setViewMode] = useState<"items" | "priority" | "awards">("items");
  const [itemCategoryFilter, setItemCategoryFilter] = useState<"All" | "Card" | "Gear" | "Relic" | "Chest" | "Material">("All");
  const [priorityColumnFilter, setPriorityColumnFilter] = useState<"all" | "Card" | "Relic" | "Gear" | "Chest" | "Material">("all");
  const [awardCategoryFilter, setAwardCategoryFilter] = useState<"All" | "Card" | "Gear" | "Relic" | "Chest" | "Material">("All");
  const lastFetchedAtRef = useRef<number>(Date.now());
  const [expandedItems, setExpandedItems] = useState<Record<string, boolean>>({});

  // Priority List State
  const [priorities, setPriorities] = useState<{ Card: string[]; Relic: string[]; Gear: string[]; Chest: string[]; Material: string[] }>({
    Card: [],
    Relic: [],
    Gear: [],
    Chest: [],
    Material: []
  });
  const [isSavingPriority, setIsSavingPriority] = useState(false);
  const [priorityError, setPriorityError] = useState<string | null>(null);

  // Award, Pass, and Cancel Loot Pipeline States
  const [awardTarget, setAwardTarget] = useState<{
    itemName: string;
    category: "Card" | "Gear" | "Relic" | "Chest" | "Material";
    bidder: LiveAuctionBidder;
    rank: number;
  } | null>(null);
  const [removeFromPriorityOnAward, setRemoveFromPriorityOnAward] = useState(true);
  const [isAwarding, setIsAwarding] = useState(false);

  const [passTarget, setPassTarget] = useState<{
    itemName: string;
    category: "Card" | "Gear" | "Relic" | "Chest" | "Material";
    bidder: LiveAuctionBidder;
    rank: number;
  } | null>(null);
  const [removeFromPriorityOnPass, setRemoveFromPriorityOnPass] = useState(true);
  const [isPassing, setIsPassing] = useState(false);
  const [passError, setPassError] = useState<string | null>(null);

  const [cancelTarget, setCancelTarget] = useState<{
    itemName: string;
    category: "Card" | "Gear" | "Relic" | "Chest" | "Material";
    bidder: LiveAuctionBidder;
    rank: number;
  } | null>(null);
  const [cancelAllUnits, setCancelAllUnits] = useState(true);
  const [isCancelling, setIsCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  useEffect(() => {
    const anyModalOpen = Boolean(awardTarget || passTarget || cancelTarget);
    if (!anyModalOpen || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (awardTarget && !isAwarding) setAwardTarget(null);
        if (passTarget && !isPassing) setPassTarget(null);
        if (cancelTarget && !isCancelling) setCancelTarget(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [awardTarget, isAwarding, passTarget, isPassing, cancelTarget, isCancelling]);
  const [awardError, setAwardError] = useState<string | null>(null);
  const [successToast, setSuccessToast] = useState<{
    action?: "award" | "pass" | "cancel";
    ign: string;
    itemName: string;
    remainingUnits?: number;
    count?: number;
    nextBidderIgn?: string;
  } | null>(null);

  // Undo safety net for drag-and-drop category priority reordering (Pattern B)
  const [priorityUndoToast, setPriorityUndoToast] = useState<{
    category: "Card" | "Relic" | "Gear" | "Chest" | "Material";
    previousOrder: string[];
    movedIgn: string;
    newRank: number;
    secondsLeft: number;
  } | null>(null);

  const undoTimerRef = useRef<NodeJS.Timeout | null>(null);
  const undoIntervalRef = useRef<NodeJS.Timeout | null>(null);

  const clearUndoTimer = () => {
    if (undoTimerRef.current) clearTimeout(undoTimerRef.current);
    if (undoIntervalRef.current) clearInterval(undoIntervalRef.current);
    undoTimerRef.current = null;
    undoIntervalRef.current = null;
  };

  useEffect(() => {
    return () => {
      clearUndoTimer();
    };
  }, []);

  const memberLookup = useMemo(() => {
    const map = new Map<string, Member>();
    for (const m of guildMembers) {
      if (m?.ign) {
        map.set(m.ign.toLowerCase().trim(), m);
      }
      const prevs = m?.previousIgns || (m as any)?.previous_igns;
      if (Array.isArray(prevs)) {
        for (const prev of prevs) {
          if (typeof prev === "string" && prev.trim()) {
            map.set(prev.toLowerCase().trim(), m);
          }
        }
      }
    }
    return map;
  }, [guildMembers]);

  const fetchAuctionQueue = async (refresh = false) => {
    try {
      if (refresh) setIsRefreshing(true);
      else setIsLoading(true);
      setError(null);
      const res = await fetch("/api/auction/queue", { cache: "no-store" });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}: Failed to fetch auction queue`);
      }
      const json: LiveAuctionPayload = await res.json();
      if (!json.success) {
        throw new Error((json as any).error || "Failed to load auction data");
      }
      setData(json);
      if (json.priorities) {
        setPriorities({
          Card: json.priorities.Card || [],
          Relic: json.priorities.Relic || [],
          Gear: json.priorities.Gear || [],
          Chest: json.priorities.Chest || [],
          Material: json.priorities.Material || []
        });
      }
    } catch (err: any) {
      console.error("Auction queue fetch error:", err);
      setError(err?.message || "Failed to connect to auction database");
    } finally {
      lastFetchedAtRef.current = Date.now();
      setIsLoading(false);
      setIsRefreshing(false);
    }
  };

  const handleUpdateCategoryPriority = async (category: "Card" | "Relic" | "Gear" | "Chest" | "Material", newOrder: string[]) => {
    setIsSavingPriority(true);
    setPriorityError(null);
    const updated = {
      ...priorities,
      [category]: newOrder
    };
    setPriorities(updated);

    try {
      const res = await fetch("/api/auction/priority", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "set",
          priorities: updated
        })
      });
      const resJson = await res.json();
      if (!res.ok || !resJson.success) {
        throw new Error(resJson.error || "Failed to save priority changes");
      }
      if (resJson.priorities) {
        setPriorities({
          Card: resJson.priorities.Card || [],
          Relic: resJson.priorities.Relic || [],
          Gear: resJson.priorities.Gear || [],
          Chest: resJson.priorities.Chest || [],
          Material: resJson.priorities.Material || []
        });
      }
      // Re-fetch queue to apply new priority order
      await fetchAuctionQueue(true);
    } catch (err: any) {
      console.error("Priority update error:", err);
      setPriorityError(err?.message || "Failed to update priority list");
      fetchAuctionQueue(true);
    } finally {
      setIsSavingPriority(false);
    }
  };

  const handleReorderWithUndo = async (
    category: "Card" | "Relic" | "Gear" | "Chest" | "Material",
    newOrder: string[],
    previousOrder: string[],
    movedIgn: string,
    newRank: number
  ) => {
    clearUndoTimer();
    // 1. Immediately persist to database
    await handleUpdateCategoryPriority(category, newOrder);

    // 2. Set undo state with 8-second countdown
    setPriorityUndoToast({
      category,
      previousOrder,
      movedIgn,
      newRank,
      secondsLeft: 8
    });

    undoIntervalRef.current = setInterval(() => {
      setPriorityUndoToast((prev) => {
        if (!prev || prev.secondsLeft <= 1) {
          clearUndoTimer();
          return null;
        }
        return { ...prev, secondsLeft: prev.secondsLeft - 1 };
      });
    }, 1000);

    undoTimerRef.current = setTimeout(() => {
      clearUndoTimer();
      setPriorityUndoToast(null);
    }, 8000);
  };

  const handleExecuteUndo = async () => {
    if (!priorityUndoToast) return;
    const { category, previousOrder, movedIgn } = priorityUndoToast;
    clearUndoTimer();
    setPriorityUndoToast(null);

    await handleUpdateCategoryPriority(category, previousOrder);
  };

  const handleConfirmAward = async () => {
    if (!awardTarget) return;
    setIsAwarding(true);
    setAwardError(null);

    try {
      const res = await fetch("/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: awardTarget.itemName,
          ign: awardTarget.bidder.ign,
          category: awardTarget.category,
          requestId: awardTarget.bidder.requestId,
          removeFromPriority: removeFromPriorityOnAward
        })
      });

      if (res.status === 409) {
        setAwardError("This auction request was already processed or cancelled by another user.");
        await fetchAuctionQueue(true);
        return;
      }

      const resData = await res.json();
      if (!res.ok || !resData.success) {
        throw new Error(resData.error || "Failed to award loot");
      }

      const awardedIgn = awardTarget.bidder.ign;
      const awardedItem = awardTarget.itemName;
      const nextIgn = resData.nextBidder?.ign || resData.data?.nextBidder?.ign;
      const remainingUnits = resData.awarded?.remainingCount ?? 0;

      setSuccessToast({
        action: "award",
        ign: awardedIgn,
        itemName: awardedItem,
        remainingUnits,
        nextBidderIgn: nextIgn
      });

      setAwardTarget(null);

      // Re-fetch auction queue to update live counts, priority list, and recent awards
      await fetchAuctionQueue(true);

      setTimeout(() => {
        setSuccessToast(null);
      }, 7000);
    } catch (err: any) {
      console.error("Award error:", err);
      setAwardError(err?.message || "Failed to award loot");
    } finally {
      setIsAwarding(false);
    }
  };

  const handleConfirmPass = async () => {
    if (!passTarget) return;
    setIsPassing(true);
    setPassError(null);

    try {
      const res = await fetch("/api/auction/pass", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: passTarget.itemName,
          ign: passTarget.bidder.ign,
          category: passTarget.category,
          requestId: passTarget.bidder.requestId,
          removeFromPriority: Boolean(passTarget.bidder.priorityRank && removeFromPriorityOnPass)
        })
      });

      if (res.status === 409) {
        setPassError("This auction request was already processed or cancelled by another user.");
        await fetchAuctionQueue(true);
        return;
      }

      const resData = await res.json();
      if (!res.ok || !resData.success) {
        throw new Error(resData.error || "Failed to pass/skip bidder");
      }

      setSuccessToast({
        action: "pass",
        ign: passTarget.bidder.ign,
        itemName: passTarget.itemName,
        count: resData.passed?.rotatedCount ?? passTarget.bidder.qty
      });

      setPassTarget(null);
      await fetchAuctionQueue(true);

      setTimeout(() => {
        setSuccessToast(null);
      }, 7000);
    } catch (err: any) {
      console.error("Pass error:", err);
      setPassError(err?.message || "Failed to pass/skip bidder");
    } finally {
      setIsPassing(false);
    }
  };

  const handleConfirmCancel = async () => {
    if (!cancelTarget) return;
    setIsCancelling(true);
    setCancelError(null);

    try {
      const res = await fetch("/api/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: cancelTarget.itemName,
          ign: cancelTarget.bidder.ign,
          category: cancelTarget.category,
          requestId: cancelTarget.bidder.requestId,
          cancelAll: cancelTarget.bidder.qty > 1 ? cancelAllUnits : true
        })
      });

      if (res.status === 409) {
        setCancelError("This auction request was already processed or cancelled by another user.");
        await fetchAuctionQueue(true);
        return;
      }

      const resData = await res.json();
      if (!res.ok || !resData.success) {
        throw new Error(resData.error || "Failed to cancel bid");
      }

      setSuccessToast({
        action: "cancel",
        ign: cancelTarget.bidder.ign,
        itemName: cancelTarget.itemName,
        count: resData.cancelled?.cancelledCount ?? 1
      });

      setCancelTarget(null);
      await fetchAuctionQueue(true);

      setTimeout(() => {
        setSuccessToast(null);
      }, 7000);
    } catch (err: any) {
      console.error("Cancel error:", err);
      setCancelError(err?.message || "Failed to cancel bid");
    } finally {
      setIsCancelling(false);
    }
  };

  useEffect(() => {
    fetchAuctionQueue();
  }, []);

  // Silent background revalidation on window focus / tab visibility (throttled to 15s)
  useEffect(() => {
    const handleRevalidate = () => {
      if (typeof document !== "undefined" && document.visibilityState === "visible") {
        const now = Date.now();
        if (now - lastFetchedAtRef.current > 15000) {
          lastFetchedAtRef.current = now;
          fetchAuctionQueue(true);
        }
      }
    };

    window.addEventListener("focus", handleRevalidate);
    document.addEventListener("visibilitychange", handleRevalidate);

    return () => {
      window.removeEventListener("focus", handleRevalidate);
      document.removeEventListener("visibilitychange", handleRevalidate);
    };
  }, []);

  const filteredItems = useMemo(() => {
    if (!data?.items) return [];
    let items = data.items;

    if (itemCategoryFilter !== "All") {
      items = items.filter((item) => item.category.toLowerCase() === itemCategoryFilter.toLowerCase());
    }

    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase().trim();
      items = items.filter(
        (item) =>
          item.itemName.toLowerCase().includes(q) ||
          item.bidders.some((b) => b.ign.toLowerCase().includes(q))
      );
    }

    return items;
  }, [data, itemCategoryFilter, searchQuery]);

  const toggleExpand = (category: string, itemName: string, itemIndex?: number) => {
    const key = `${category}:::${itemName}`;
    const idx =
      typeof itemIndex === "number"
        ? itemIndex
        : filteredItems.findIndex((i) => i.category === category && i.itemName === itemName);
    if (idx < 0) {
      setExpandedItems((prev) => ({ ...prev, [key]: !prev[key] }));
      return;
    }
    const cols =
      typeof window === "undefined"
        ? 3
        : window.innerWidth >= 1280
          ? 3
          : window.innerWidth >= 768
            ? 2
            : 1;
    const rowStart = Math.floor(idx / cols) * cols;
    const rowItems = filteredItems.slice(rowStart, rowStart + cols);
    setExpandedItems((prev) => {
      const nextExpanded = !prev[key];
      const nextState = { ...prev };
      for (const rowItem of rowItems) {
        nextState[`${rowItem.category}:::${rowItem.itemName}`] = nextExpanded;
      }
      return nextState;
    });
  };

  const filteredAwards = useMemo(() => {
    if (!data?.recentAwards) return [];
    let awards = data.recentAwards;

    if (awardCategoryFilter !== "All") {
      awards = awards.filter((a) => a.category.toLowerCase() === awardCategoryFilter.toLowerCase());
    }

    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase().trim();
      awards = awards.filter(
        (a) =>
          a.itemName.toLowerCase().includes(q) ||
          a.ign.toLowerCase().includes(q) ||
          a.category.toLowerCase().includes(q)
      );
    }

    return awards;
  }, [data, awardCategoryFilter, searchQuery]);

  const getCategoryStyles = (category: string) => {
    switch (category.toLowerCase()) {
      case "card":
        return {
          badge: "border-amber-500/40 bg-amber-500/10 text-amber-300",
          accent: "text-amber-300",
          border: "border-amber-500/30"
        };
      case "gear":
        return {
          badge: "border-sky-500/40 bg-sky-500/10 text-sky-300",
          accent: "text-sky-300",
          border: "border-sky-500/30"
        };
      case "relic":
        return {
          badge: "border-purple-500/40 bg-purple-500/10 text-purple-300",
          accent: "text-purple-300",
          border: "border-purple-500/30"
        };
      case "chest":
        return {
          badge: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
          accent: "text-emerald-300",
          border: "border-emerald-500/30"
        };
      default:
        return {
          badge: "border-slate-700 bg-slate-800 text-slate-300",
          accent: "text-slate-300",
          border: "border-slate-800"
        };
    }
  };

  const getPriorityStyle = (index: number) => {
    if (index === 0) {
      return {
        badge: "bg-amber-500/20 text-amber-200 border-amber-500/50 shadow-[0_0_8px_rgba(245,158,11,0.2)] font-mono font-bold",
        label: "#1"
      };
    }
    return {
      badge: "bg-slate-800/80 text-slate-400 border-slate-700/60 font-mono",
      label: `#${index + 1}`
    };
  };

  return (
    <section className="space-y-4 sm:space-y-5">
      {/* Metrics Stat Cards: 2x2 Grid on Mobile, 4 Columns on Desktop */}
      <div className="grid grid-cols-2 gap-2 sm:gap-3 lg:grid-cols-4">
        <StatPill label="Active Items" value={data ? data.totalItems : isLoading ? "..." : 0} />
        <StatPill label="Units In Demand" value={data ? data.totalUnits : isLoading ? "..." : 0} />
        <StatPill label="Total Database Bids" value={data ? data.totalBids : isLoading ? "..." : 0} />
        <StatPill
          label="Priority Queue"
          value={
            isLoading
              ? "..."
              : `${priorities.Card.length + priorities.Relic.length + priorities.Gear.length + priorities.Chest.length + priorities.Material.length} Members`
          }
        />
      </div>

      {/* Tier 1: Primary View Mode Switcher (Full-width segmented control, 44px mobile touch targets, text & badges only) */}
      <div className="grid grid-cols-3 gap-1 rounded-lg border border-slate-800 bg-slate-950/80 p-1">
        <button
          type="button"
          onClick={() => {
            setViewMode("items");
            setSearchQuery("");
          }}
          className={cx(
            "flex h-11 items-center justify-center gap-1.5 rounded-md px-2 sm:px-3 text-xs sm:text-sm font-semibold transition-all select-none cursor-pointer",
            viewMode === "items"
              ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm font-bold"
              : "text-slate-400 hover:bg-slate-900/60 hover:text-slate-200 border border-transparent"
          )}
        >
          <span>Live Items</span>
          <span
            className={cx(
              "rounded px-1.5 py-0.5 font-mono text-[10px] sm:text-[11px]",
              viewMode === "items"
                ? "bg-amber-400/20 text-amber-200"
                : "bg-slate-800/80 text-slate-400"
            )}
          >
            {data?.totalItems ?? 0}
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            setViewMode("priority");
            setSearchQuery("");
          }}
          className={cx(
            "flex h-11 items-center justify-center gap-1.5 rounded-md px-2 sm:px-3 text-xs sm:text-sm font-semibold transition-all select-none cursor-pointer",
            viewMode === "priority"
              ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm font-bold"
              : "text-slate-400 hover:bg-slate-900/60 hover:text-slate-200 border border-transparent"
          )}
        >
          <span>Priority Queue</span>
          <span
            className={cx(
              "rounded px-1.5 py-0.5 font-mono text-[10px] sm:text-[11px]",
              viewMode === "priority"
                ? "bg-amber-400/20 text-amber-200"
                : "bg-slate-800/80 text-slate-400"
            )}
          >
            {priorities.Card.length + priorities.Relic.length + priorities.Gear.length + priorities.Chest.length + priorities.Material.length}
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            setViewMode("awards");
            setSearchQuery("");
            setAwardCategoryFilter("All");
          }}
          className={cx(
            "flex h-11 items-center justify-center gap-1.5 rounded-md px-2 sm:px-3 text-xs sm:text-sm font-semibold transition-all select-none cursor-pointer",
            viewMode === "awards"
              ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm font-bold"
              : "text-slate-400 hover:bg-slate-900/60 hover:text-slate-200 border border-transparent"
          )}
        >
          <span>Loot Wins</span>
          <span
            className={cx(
              "rounded px-1.5 py-0.5 font-mono text-[10px] sm:text-[11px]",
              viewMode === "awards"
                ? "bg-amber-400/20 text-amber-200"
                : "bg-slate-800/80 text-slate-400"
            )}
          >
            {data?.totalAwarded ?? 0}
          </span>
        </button>
      </div>

      {/* Tier 2: Contextual Toolbar & Active Filters */}
      <div className="flex flex-col gap-3 sm:gap-4 border-b border-slate-800 pb-3.5 lg:flex-row lg:items-center lg:justify-between">
        {/* Dynamic Contextual Filters */}
        {viewMode === "items" && (
          <div className="flex items-center gap-1.5 sm:gap-2 overflow-x-auto pb-1.5 sm:pb-0 scrollbar-none flex-nowrap sm:flex-wrap min-w-0 max-w-full">
            <button
              type="button"
              onClick={() => setItemCategoryFilter("All")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                itemCategoryFilter === "All"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              All Items ({data?.totalItems ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setItemCategoryFilter("Card")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                itemCategoryFilter === "Card"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Cards ({data?.items ? data.items.filter((i) => i.category.toLowerCase() === "card").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setItemCategoryFilter("Gear")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                itemCategoryFilter === "Gear"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Gear ({data?.items ? data.items.filter((i) => i.category.toLowerCase() === "gear").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setItemCategoryFilter("Relic")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                itemCategoryFilter === "Relic"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Relics ({data?.items ? data.items.filter((i) => i.category.toLowerCase() === "relic").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setItemCategoryFilter("Chest")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                itemCategoryFilter === "Chest"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Chests ({data?.items ? data.items.filter((i) => i.category.toLowerCase() === "chest").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setItemCategoryFilter("Material")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                itemCategoryFilter === "Material"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Materials ({data?.items ? data.items.filter((i) => i.category.toLowerCase() === "material").length : 0})
            </button>
          </div>
        )}

        {viewMode === "priority" && (
          <div className="flex items-center gap-1.5 sm:gap-2 overflow-x-auto pb-1.5 sm:pb-0 scrollbar-none flex-nowrap sm:flex-wrap min-w-0 max-w-full">
            <button
              type="button"
              onClick={() => setPriorityColumnFilter("all")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                priorityColumnFilter === "all"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              All Columns
            </button>
            <button
              type="button"
              onClick={() => setPriorityColumnFilter("Card")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                priorityColumnFilter === "Card"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Cards ({priorities.Card.length})
            </button>
            <button
              type="button"
              onClick={() => setPriorityColumnFilter("Relic")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                priorityColumnFilter === "Relic"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Relics ({priorities.Relic.length})
            </button>
            <button
              type="button"
              onClick={() => setPriorityColumnFilter("Gear")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                priorityColumnFilter === "Gear"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Gear ({priorities.Gear.length})
            </button>
            <button
              type="button"
              onClick={() => setPriorityColumnFilter("Chest")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                priorityColumnFilter === "Chest"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Chests ({priorities.Chest.length})
            </button>
            <button
              type="button"
              onClick={() => setPriorityColumnFilter("Material")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                priorityColumnFilter === "Material"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Materials ({priorities.Material.length})
            </button>
          </div>
        )}

        {viewMode === "awards" && (
          <div className="flex items-center gap-1.5 sm:gap-2 overflow-x-auto pb-1.5 sm:pb-0 scrollbar-none flex-nowrap sm:flex-wrap min-w-0 max-w-full">
            <button
              type="button"
              onClick={() => setAwardCategoryFilter("All")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                awardCategoryFilter === "All"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              All Awards ({data?.recentAwards ? data.recentAwards.length : 0})
            </button>
            <button
              type="button"
              onClick={() => setAwardCategoryFilter("Card")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                awardCategoryFilter === "Card"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Cards ({data?.recentAwards ? data.recentAwards.filter((a) => a.category.toLowerCase() === "card").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setAwardCategoryFilter("Gear")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                awardCategoryFilter === "Gear"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Gear ({data?.recentAwards ? data.recentAwards.filter((a) => a.category.toLowerCase() === "gear").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setAwardCategoryFilter("Relic")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                awardCategoryFilter === "Relic"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Relics ({data?.recentAwards ? data.recentAwards.filter((a) => a.category.toLowerCase() === "relic").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setAwardCategoryFilter("Chest")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                awardCategoryFilter === "Chest"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Chests ({data?.recentAwards ? data.recentAwards.filter((a) => a.category.toLowerCase() === "chest").length : 0})
            </button>
            <button
              type="button"
              onClick={() => setAwardCategoryFilter("Material")}
              className={cx(
                "rounded px-2.5 sm:px-3 py-1.5 text-xs font-semibold transition-all shrink-0 whitespace-nowrap cursor-pointer",
                awardCategoryFilter === "Material"
                  ? "border border-amber-400/80 bg-amber-500/15 text-amber-200 shadow-sm"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              )}
            >
              Materials ({data?.recentAwards ? data.recentAwards.filter((a) => a.category.toLowerCase() === "material").length : 0})
            </button>
          </div>
        )}

        {/* Search Bar & Compact Refresh Action */}
        <div className="flex items-center gap-2 w-full lg:w-auto shrink-0">
          <div className="relative w-full lg:w-72">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              id="auction-search-input"
              name="auctionSearch"
              type="text"
              autoComplete="off"
              aria-label="Search auction items, priority lists, or history"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder={
                viewMode === "items"
                  ? "Search items or bidder IGN..."
                  : viewMode === "priority"
                  ? "Filter member, class, or build..."
                  : "Search winner, item, or date..."
              }
              className="w-full rounded border border-slate-800 bg-slate-950/80 py-2 pl-9 pr-8 text-xs text-slate-200 placeholder-slate-500 focus:border-amber-400/80 focus:outline-none focus:ring-1 focus:ring-amber-400/50"
            />
            {searchQuery ? (
              <button
                type="button"
                onClick={() => setSearchQuery("")}
                className="absolute right-2.5 top-2.5 text-slate-500 hover:text-slate-300 cursor-pointer"
                title="Clear search"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            ) : null}
          </div>

          <button
            type="button"
            onClick={() => fetchAuctionQueue(true)}
            disabled={isRefreshing}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded border border-slate-800 bg-slate-900/60 text-slate-400 transition hover:border-slate-700 hover:text-slate-200 disabled:opacity-40 cursor-pointer"
            title="Refresh auction queue"
            aria-label="Refresh auction queue"
          >
            <RefreshCw className={cx("h-3.5 w-3.5", isRefreshing && "animate-spin text-amber-400")} />
          </button>
        </div>
      </div>

      {/* Error Banner */}
      {error ? (
        <div className="flex items-center gap-3 border border-rose-500/40 bg-rose-950/30 p-4 text-rose-300">
          <AlertTriangle className="h-5 w-5 shrink-0 text-rose-400" />
          <div className="text-sm">
            <span className="font-semibold">Error loading auction data:</span> {error}
          </div>
          <button
            onClick={() => fetchAuctionQueue(true)}
            className="ml-auto rounded border border-rose-500/40 bg-rose-500/20 px-3 py-1 text-xs font-semibold hover:bg-rose-500/30"
          >
            Retry
          </button>
        </div>
      ) : null}

      {/* Loading Skeleton */}
      {isLoading && !data ? (
        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {[1, 2, 3, 4, 5, 6].map((i) => (
            <div key={i} className="animate-pulse border border-slate-800 bg-slate-950/40 p-4">
              <div className="flex items-center justify-between pb-3 border-b border-slate-800/80">
                <div className="h-4 w-28 bg-slate-800 rounded"></div>
                <div className="h-4 w-12 bg-slate-800 rounded"></div>
              </div>
              <div className="mt-4 space-y-2">
                <div className="h-8 bg-slate-900/60 rounded"></div>
                <div className="h-8 bg-slate-900/60 rounded"></div>
                <div className="h-8 bg-slate-900/60 rounded"></div>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {/* View Mode: Recent Awards / Loot Wins */}
      {viewMode === "awards" && (
        <div className="space-y-3">
          <div className="flex items-center justify-between px-0.5 text-xs text-slate-400">
            <span>Recorded guild loot awards ({filteredAwards.length})</span>
            {searchQuery && (
              <span className="font-mono text-[11px] text-amber-400/90">Filtered by &quot;{searchQuery}&quot;</span>
            )}
          </div>

          {filteredAwards.length === 0 ? (
            <div className="border border-slate-800 bg-slate-950/40 p-8 text-center text-sm text-slate-400">
              No awarded loot found matching your filter.
            </div>
          ) : (
            <div className="border border-slate-800 bg-slate-950/60 overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 bg-slate-900/80 uppercase text-slate-400">
                    <tr>
                      <th className="px-4 py-3">Winner</th>
                      <th className="px-4 py-3">Item Awarded</th>
                      <th className="px-4 py-3">Category</th>
                      <th className="px-4 py-3">Unit</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3 text-right">Date / Timestamp</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 text-slate-300">
                    {filteredAwards.map((award) => {
                      const member = memberLookup.get(award.ign.toLowerCase().trim());
                      const catStyle = getCategoryStyles(award.category);
                      return (
                        <tr key={`${award.requestId || "award"}:::${award.ign}:::${award.itemName}:::${award.timestamp}:::${award.unitLabel}`} className="hover:bg-slate-900/40 transition-colors">
                          <td className="px-4 py-3">
                            <div className="flex items-center gap-2">
                              {member ? (
                                <MemberName member={member} className="font-semibold text-sm" />
                              ) : (
                                <span className="font-semibold text-slate-200">{award.ign}</span>
                              )}
                              {member ? <ClassBadge className={member.mainClass} /> : null}
                            </div>
                          </td>
                          <td className="px-4 py-3 font-medium text-slate-100">
                            {award.itemName}
                          </td>
                          <td className="px-4 py-3">
                            <span className={cx("inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-medium", catStyle.badge)}>
                              <span>{award.category}</span>
                            </span>
                          </td>
                          <td className="px-4 py-3 font-mono text-slate-400">
                            {award.unitLabel}
                          </td>
                          <td className="px-4 py-3">
                            <span className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
                              <CheckCircle2 className="h-3 w-3" />
                              <span>{award.status}</span>
                            </span>
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-[11px] text-slate-400">
                            {award.timestamp}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Priority Lists Hub */}
      {viewMode === "priority" && (
        <div className="space-y-4">
          {priorityError ? (
            <div className="text-xs text-rose-400 border border-rose-500/40 bg-rose-950/40 px-3 py-2 rounded">
              {priorityError}
            </div>
          ) : null}

          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-4">
            {(priorityColumnFilter === "all" || priorityColumnFilter === "Card") && (
              <PriorityCategoryColumn
                category="Card"
                title="Cards Priority"
                accentClass="border-t-2 border-amber-500/70"
                headerBadge="border-amber-500/40 bg-amber-500/10 text-amber-300"
                priorities={priorities.Card}
                guildMembers={guildMembers}
                onUpdate={(newOrder) => handleUpdateCategoryPriority("Card", newOrder)}
                onReorder={(newOrder, prevOrder, movedIgn, newRank) =>
                  handleReorderWithUndo("Card", newOrder, prevOrder, movedIgn, newRank)
                }
                isSaving={isSavingPriority}
                searchQuery={searchQuery}
              />
            )}
            {(priorityColumnFilter === "all" || priorityColumnFilter === "Relic") && (
              <PriorityCategoryColumn
                category="Relic"
                title="Relics Priority"
                accentClass="border-t-2 border-purple-500/70"
                headerBadge="border-purple-500/40 bg-purple-500/10 text-purple-300"
                priorities={priorities.Relic}
                guildMembers={guildMembers}
                onUpdate={(newOrder) => handleUpdateCategoryPriority("Relic", newOrder)}
                onReorder={(newOrder, prevOrder, movedIgn, newRank) =>
                  handleReorderWithUndo("Relic", newOrder, prevOrder, movedIgn, newRank)
                }
                isSaving={isSavingPriority}
                searchQuery={searchQuery}
              />
            )}
            {(priorityColumnFilter === "all" || priorityColumnFilter === "Gear") && (
              <PriorityCategoryColumn
                category="Gear"
                title="Gear Priority"
                accentClass="border-t-2 border-sky-500/70"
                headerBadge="border-sky-500/40 bg-sky-500/10 text-sky-300"
                priorities={priorities.Gear}
                guildMembers={guildMembers}
                onUpdate={(newOrder) => handleUpdateCategoryPriority("Gear", newOrder)}
                onReorder={(newOrder, prevOrder, movedIgn, newRank) =>
                  handleReorderWithUndo("Gear", newOrder, prevOrder, movedIgn, newRank)
                }
                isSaving={isSavingPriority}
                searchQuery={searchQuery}
              />
            )}
            {(priorityColumnFilter === "all" || priorityColumnFilter === "Chest") && (
              <PriorityCategoryColumn
                category="Chest"
                title="Chests Priority"
                accentClass="border-t-2 border-emerald-500/70"
                headerBadge="border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                priorities={priorities.Chest}
                guildMembers={guildMembers}
                onUpdate={(newOrder) => handleUpdateCategoryPriority("Chest", newOrder)}
                onReorder={(newOrder, prevOrder, movedIgn, newRank) =>
                  handleReorderWithUndo("Chest", newOrder, prevOrder, movedIgn, newRank)
                }
                isSaving={isSavingPriority}
                searchQuery={searchQuery}
              />
            )}
            {(priorityColumnFilter === "all" || priorityColumnFilter === "Material") && (
              <PriorityCategoryColumn
                category="Material"
                title="Materials Priority"
                accentClass="border-t-2 border-sky-500/70"
                headerBadge="border-sky-500/40 bg-sky-500/10 text-sky-300"
                priorities={priorities.Material}
                guildMembers={guildMembers}
                onUpdate={(newOrder) => handleUpdateCategoryPriority("Material", newOrder)}
                onReorder={(newOrder, prevOrder, movedIgn, newRank) =>
                  handleReorderWithUndo("Material", newOrder, prevOrder, movedIgn, newRank)
                }
                isSaving={isSavingPriority}
                searchQuery={searchQuery}
              />
            )}
          </div>
        </div>
      )}

      {/* View Mode: Live Auction FIFO Queue Cards */}
      {viewMode === "items" && (
        <>
          {filteredItems.length === 0 && !isLoading ? (
            <div className="border border-slate-800 bg-slate-950/40 p-8 text-center text-sm text-slate-400">
              No auction items found matching &quot;{searchQuery}&quot;.
            </div>
          ) : (
            <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
              {filteredItems.map((item, itemIndex) => {
                const catStyle = getCategoryStyles(item.category);
                const itemKey = `${item.category}:::${item.itemName}`;
                const isExpanded = !!expandedItems[itemKey];
                const displayBidders = isExpanded ? item.bidders : item.bidders.slice(0, 5);
                const isHighDemand = item.totalUnits >= 10;

                return (
                  <div
                    key={itemKey}
                    className="flex flex-col border border-slate-800 bg-slate-950/70 transition-all hover:border-slate-700/80 hover:shadow-[0_4px_20px_rgba(0,0,0,0.5)] min-w-0"
                  >
                    {/* Item Card Header */}
                    <div className="border-b border-slate-800 bg-slate-900/40 p-3 sm:p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className={cx("inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", catStyle.badge)}>
                          <span>{item.category}</span>
                        </span>

                        <div className="flex flex-wrap items-center gap-1.5">
                          {isHighDemand ? (
                            <span className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-rose-300 whitespace-nowrap">
                              <Flame className="h-3 w-3 text-rose-400 shrink-0" />
                              High Demand
                            </span>
                          ) : null}
                          <span className="rounded border border-relic-500/30 bg-relic-500/10 px-2 py-0.5 text-xs font-semibold text-relic-200 whitespace-nowrap">
                            {item.totalUnits} {item.totalUnits === 1 ? "Unit" : "Units"}
                          </span>
                        </div>
                      </div>

                      <h3 className="mt-2 text-sm sm:text-base font-bold text-slate-100 line-clamp-1" title={item.itemName}>
                        {item.itemName}
                      </h3>
                      <div className="mt-1 flex items-center justify-between text-xs text-slate-400">
                        <span>{item.totalBidders} unique {item.totalBidders === 1 ? "bidder" : "bidders"} in line</span>
                        <span className="font-mono text-[11px] text-slate-500">Queue</span>
                      </div>
                    </div>

                    {/* Ordered Bidder List */}
                    <div className="flex-1 p-2.5 sm:p-4 space-y-1.5 sm:space-y-2">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1.5 sm:mb-2">
                        Priority Order
                      </div>

                      {displayBidders.map((bidder, idx) => {
                        const member = memberLookup.get(bidder.ign.toLowerCase().trim());
                        const prio = getPriorityStyle(idx);
                        const fullIgnLabel =
                          member && member.ign.toLowerCase().trim() !== bidder.ign.toLowerCase().trim()
                            ? `${member.ign} (${bidder.ign})`
                            : member
                              ? member.ign
                              : bidder.ign;
                        const awardLabel = `Award 1 unit of ${item.itemName} to ${bidder.ign} and rotate remaining to bottom`;
                        const passLabel = `Pass: Skip ${bidder.ign} and rotate all ${bidder.qty} pending unit(s) to bottom without awarding`;
                        const cancelLabel = `Cancel ${bidder.ign}'s pending bid for ${item.itemName}`;

                        return (
                          <div
                            key={`${item.category}:::${item.itemName}:::${bidder.requestId || bidder.ign}:::${idx}`}
                            className={cx(
                              "group/bidder flex items-center justify-between gap-1.5 sm:gap-2 border px-2 sm:px-3 py-1.5 sm:py-2 transition-colors min-w-0",
                              idx === 0
                                ? "border-amber-500/30 bg-amber-500/5 hover:bg-amber-500/10"
                                : "border-slate-800/80 bg-slate-900/40 hover:bg-slate-900/70"
                            )}
                          >
                            <div className="flex items-center gap-1.5 sm:gap-2 min-w-0 flex-1">
                              <span
                                className={cx(
                                  "inline-flex items-center justify-center rounded border px-1 sm:px-1.5 py-0.5 text-[9px] sm:text-[10px] font-semibold shrink-0",
                                  prio.badge
                                )}
                              >
                                {prio.label}
                              </span>

                              <div className="min-w-0 flex-1 truncate" title={fullIgnLabel}>
                                {member ? (
                                  <div className="flex items-center gap-1 min-w-0 truncate">
                                    <MemberName member={member} iconSize="w-3.5 h-3.5 sm:w-4 sm:h-4" className="truncate text-xs sm:text-sm" />
                                    {member.ign.toLowerCase().trim() !== bidder.ign.toLowerCase().trim() ? (
                                      <span className="text-[10px] sm:text-[11px] font-mono text-slate-400 shrink-0">
                                        ({bidder.ign})
                                      </span>
                                    ) : null}
                                  </div>
                                ) : (
                                  <span className="truncate text-xs sm:text-sm font-medium text-slate-200 block">
                                    {bidder.ign}
                                  </span>
                                )}
                              </div>
                            </div>

                            <div className="flex items-center shrink-0">
                              <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
                                {bidder.isPriority && bidder.priorityRank ? (
                                  <span
                                    className="inline-flex items-center rounded border border-amber-500/40 bg-amber-500/10 px-1 sm:px-1.5 py-0.5 text-[8.5px] sm:text-[9px] font-mono font-semibold text-amber-300 shrink-0 whitespace-nowrap shadow-[0_0_6px_rgba(245,158,11,0.15)]"
                                    title={`Category Priority Member: Rank #${bidder.priorityRank} on ${item.category} Priority Roster`}
                                  >
                                    <span className="sm:hidden">P#{bidder.priorityRank}</span>
                                    <span className="hidden sm:inline">Prio #{bidder.priorityRank}</span>
                                  </span>
                                ) : null}

                                {member ? (
                                  <span className="hidden sm:inline-flex shrink-0"><ClassBadge className={member.mainClass} /></span>
                                ) : null}

                                <span className="font-mono text-[11px] sm:text-xs font-semibold text-slate-400 whitespace-nowrap min-w-[2ch] text-right">
                                  {bidder.qty > 1 ? `${bidder.qty}u` : "1u"}
                                </span>
                              </div>

                              {/* Roster-style Hover-Reveal Officer Action Icons */}
                              <div
                                data-testid={`bidder-actions-${bidder.requestId || idx}`}
                                className="max-w-[104px] opacity-100 ml-1 [@media(hover:hover)]:max-w-0 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:overflow-hidden [@media(hover:hover)]:ml-0 [@media(hover:hover)]:group-hover/bidder:max-w-[96px] [@media(hover:hover)]:group-hover/bidder:opacity-100 [@media(hover:hover)]:group-hover/bidder:ml-1.5 [@media(hover:hover)]:group-focus-within/bidder:max-w-[96px] [@media(hover:hover)]:group-focus-within/bidder:opacity-100 [@media(hover:hover)]:group-focus-within/bidder:ml-1.5 flex items-center gap-0.5 transition-all duration-150 shrink-0"
                              >
                                {/* Award Unit Button (B20-F09: Reset state when opening modal) */}
                                <button
                                  type="button"
                                  aria-label={awardLabel}
                                  title={awardLabel}
                                  onClick={() => {
                                    setRemoveFromPriorityOnAward(true);
                                    setAwardError(null);
                                    setAwardTarget({
                                      itemName: item.itemName,
                                      category: item.category,
                                      bidder,
                                      rank: idx + 1
                                    });
                                  }}
                                  className={cx(
                                    "inline-flex h-8 w-8 sm:h-7 sm:w-7 items-center justify-center border transition active:scale-95 cursor-pointer",
                                    idx === 0
                                      ? "border-emerald-500/60 bg-emerald-500/20 text-emerald-300 hover:border-emerald-400 hover:bg-emerald-500/30 hover:shadow-[0_0_12px_rgba(16,185,129,0.28)]"
                                      : "border-blue-400/30 bg-[#030816] text-emerald-300/85 hover:border-emerald-400 hover:bg-emerald-500/20 hover:text-emerald-200 hover:shadow-[0_0_12px_rgba(16,185,129,0.22)]"
                                  )}
                                >
                                  <Trophy className="h-3.5 w-3.5" />
                                </button>

                                {/* Pass / Skip Button */}
                                <button
                                  type="button"
                                  aria-label={passLabel}
                                  title={passLabel}
                                  onClick={() => {
                                    setRemoveFromPriorityOnPass(true);
                                    setPassError(null);
                                    setPassTarget({
                                      itemName: item.itemName,
                                      category: item.category,
                                      bidder,
                                      rank: idx + 1
                                    });
                                  }}
                                  className="inline-flex h-8 w-8 sm:h-7 sm:w-7 items-center justify-center border border-blue-400/30 bg-[#030816] text-amber-300/85 transition hover:border-amber-400 hover:bg-amber-500/20 hover:text-amber-200 hover:shadow-[0_0_12px_rgba(245,158,11,0.22)] active:scale-95 cursor-pointer"
                                >
                                  <SkipForward className="h-3.5 w-3.5" />
                                </button>

                                {/* Cancel Bid Button */}
                                <button
                                  type="button"
                                  aria-label={cancelLabel}
                                  title={cancelLabel}
                                  onClick={() => {
                                    setCancelAllUnits(true);
                                    setCancelError(null);
                                    setCancelTarget({
                                      itemName: item.itemName,
                                      category: item.category,
                                      bidder,
                                      rank: idx + 1
                                    });
                                  }}
                                  className="inline-flex h-8 w-8 sm:h-7 sm:w-7 items-center justify-center border border-blue-400/30 bg-[#030816] text-rose-300/85 transition hover:border-rose-400 hover:bg-rose-500/20 hover:text-rose-200 hover:shadow-[0_0_12px_rgba(244,63,94,0.22)] active:scale-95 cursor-pointer"
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            </div>
                          </div>
                        );
                      })}

                      {/* Expand / Collapse Button */}
                      {item.bidders.length > 5 ? (
                        <button
                          onClick={() => toggleExpand(item.category, item.itemName, itemIndex)}
                          className="mt-2 flex w-full items-center justify-center gap-1 border border-slate-800 bg-slate-900/30 py-1.5 text-xs font-semibold text-slate-400 transition-colors hover:border-slate-700 hover:text-slate-200"
                        >
                          <span>
                            {isExpanded
                              ? "Show less"
                              : `Show all ${item.bidders.length} bidders (+${item.bidders.length - 5} more)`}
                          </span>
                          <ChevronDown
                            className={cx(
                              "h-3.5 w-3.5 transition-transform duration-200",
                              isExpanded && "rotate-180"
                            )}
                          />
                        </button>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {/* Award Loot Confirmation Modal */}
      {awardTarget ? (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-4">
          <div className="relative w-full max-w-lg border border-relic-500/40 bg-slate-950 p-6 shadow-[0_0_50px_rgba(0,0,0,0.9)] animate-in fade-in zoom-in-95 duration-150">
            {/* Header */}
            <div className="flex items-start justify-between border-b border-slate-800 pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded border border-emerald-500/40 bg-emerald-500/10 text-emerald-300">
                  <Trophy className="h-5 w-5" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-base font-bold text-slate-100">
                      Award 1 Unit
                    </h3>
                    <span className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
                      Round-Robin FIFO
                    </span>
                  </div>
                  <p className="text-xs text-slate-400">
                    Distribute 1 unit and rotate remaining demand to queue tail.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  if (!isAwarding) {
                    setAwardTarget(null);
                    setAwardError(null);
                  }
                }}
                disabled={isAwarding}
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200 disabled:opacity-40"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {/* Target Details Card */}
            <div className="my-4 space-y-2.5 rounded border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-400">Item to Award:</span>
                <span className="font-semibold text-slate-100">{awardTarget.itemName}</span>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-400">Category:</span>
                <span className={cx("inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold", getCategoryStyles(awardTarget.category).badge)}>
                  <span>{awardTarget.category}</span>
                </span>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-400">Recipient (Winner):</span>
                <div className="flex items-center gap-2">
                  <span className="font-bold text-emerald-300 text-sm">{awardTarget.bidder.ign}</span>
                  {(() => {
                    const m = memberLookup.get(awardTarget.bidder.ign.toLowerCase().trim());
                    return m ? <ClassBadge className={m.mainClass} /> : null;
                  })()}
                </div>
              </div>
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-400">Current Position:</span>
                <span className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] font-semibold text-amber-300">
                  {awardTarget.bidder.isPriority ? `Prio #${awardTarget.bidder.priorityRank} in ${awardTarget.category}` : `#${awardTarget.rank} in Line`}
                </span>
              </div>
              <div className="border-t border-slate-800/80 pt-2 flex items-center justify-between text-xs">
                <span className="text-slate-400">Units in Demand:</span>
                <span className="font-mono text-slate-200">
                  <strong className="text-emerald-300">1 unit</strong> awarded now ·{" "}
                  <span className="text-slate-400">
                    {Math.max(0, awardTarget.bidder.qty - 1)} unit(s) remaining
                  </span>
                </span>
              </div>
            </div>

            {/* Category Priority Member Handling */}
            {awardTarget.bidder.isPriority ? (
              <div className="mb-4 rounded border border-amber-500/30 bg-amber-950/20 p-3 text-xs text-amber-200">
                <div className="font-semibold text-amber-300 mb-1">
                  Category Priority Member (#{awardTarget.bidder.priorityRank} on {awardTarget.category} Priority List)
                </div>
                <p className="text-[11px] text-slate-300 mb-2.5">
                  This member currently has active priority in the <strong>{awardTarget.category}</strong> category list.
                </p>
                <label htmlFor="auction-remove-priority-on-award" className="flex items-start gap-2.5 cursor-pointer text-xs text-slate-200 select-none">
                  <input
                    id="auction-remove-priority-on-award"
                    name="removeFromPriorityOnAward"
                    type="checkbox"
                    checked={removeFromPriorityOnAward}
                    onChange={(e) => setRemoveFromPriorityOnAward(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-700 bg-slate-900 text-amber-500 focus:ring-amber-500/40"
                  />
                  <span>
                    Remove <strong>{awardTarget.bidder.ign}</strong> from the <strong>{awardTarget.category} Priority List</strong> after awarding this unit (rotates priority queue)
                  </span>
                </label>
              </div>
            ) : null}

            {/* Round-Robin Rotation Impact Notice */}
            <div className="mb-4 rounded border border-amber-500/30 bg-amber-950/20 p-3 text-xs text-amber-200">
              <div className="font-semibold text-amber-300 flex items-center gap-1.5 mb-1">
                <span>Round-Robin Queue Re-balancing</span>
              </div>
              {awardTarget.bidder.qty > 1 ? (
                <p className="text-[11px] text-slate-300">
                  <strong>{awardTarget.bidder.ign}</strong> will receive 1 unit. Their remaining{" "}
                  <strong>{awardTarget.bidder.qty - 1} unit(s)</strong> will be pushed to the{" "}
                  <strong className="text-amber-300">bottom of the active queue</strong>, immediately advancing the next bidder to #1 Priority. Any future bidders who join later will line up behind them.
                </p>
              ) : (
                <p className="text-[11px] text-slate-300">
                  <strong>{awardTarget.bidder.ign}</strong> has requested 1 unit. This completes their request and they will exit the queue.
                </p>
              )}
            </div>

            {/* Pipeline Notice */}
            <div className="mb-4 space-y-1.5 rounded border border-sky-500/20 bg-sky-950/20 p-3 text-xs text-sky-200">
              <div className="font-semibold text-sky-300">
                Automatic Multi-System Execution
              </div>
              <ul className="space-y-1 text-[11px] text-slate-300 list-disc list-inside">
                <li><strong className="text-slate-100">Loot Queue:</strong> Awards unit 1 and rotates remaining units to queue tail</li>
                <li><strong className="text-slate-100">Guild Records:</strong> Updates award status in guild auction records</li>
                <li><strong className="text-slate-100">Discord Bot:</strong> Hypes new #1 Priority bidder in #guild-auction</li>
              </ul>
            </div>

            {/* Error Message */}
            {awardError ? (
              <div className="mb-4 flex items-center gap-2 rounded border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-300">
                <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{awardError}</span>
              </div>
            ) : null}

            {/* Actions */}
            <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
              <button
                type="button"
                onClick={() => {
                  setAwardTarget(null);
                  setAwardError(null);
                }}
                disabled={isAwarding}
                className="rounded border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 hover:text-slate-100 disabled:opacity-40"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmAward}
                disabled={isAwarding}
                className="inline-flex items-center gap-2 rounded border border-emerald-500 bg-emerald-600 px-4 py-2 text-xs font-bold text-white shadow-[0_0_15px_rgba(16,185,129,0.3)] transition-all hover:bg-emerald-500 disabled:opacity-50"
              >
                {isAwarding ? (
                  <>
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    <span>Processing Award & Rotating...</span>
                  </>
                ) : (
                  <span>Confirm Award 1u & Rotate</span>
                )}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Pass / Skip Confirmation Modal */}
      {passTarget ? (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-4">
          <div className="relative w-full max-w-lg border border-amber-500/40 bg-slate-950 p-6 shadow-[0_0_50px_rgba(0,0,0,0.9)] animate-in fade-in zoom-in-95 duration-150">
            <div className="flex items-start justify-between border-b border-slate-800 pb-4">
              <div>
                <span className="inline-block rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-300">
                  Pass / Skip Bidder
                </span>
                <h3 className="mt-2 font-serif text-xl font-bold text-slate-100">
                  Skip {passTarget.bidder.ign} to Bottom?
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  if (!isPassing) {
                    setPassTarget(null);
                    setPassError(null);
                  }
                }}
                className="text-slate-400 hover:text-slate-200"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="my-4 space-y-3 text-xs text-slate-300">
              <div className="rounded border border-slate-800 bg-slate-900/60 p-3 space-y-1.5">
                <div className="flex justify-between">
                  <span className="text-slate-400">Item</span>
                  <span className="font-semibold text-white">{passTarget.itemName}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Bidder</span>
                  <span className="font-semibold text-amber-300">{passTarget.bidder.ign} (Rank #{passTarget.rank})</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Pending Units</span>
                  <span className="font-mono font-semibold text-white">{passTarget.bidder.qty} unit(s) (0 awarded)</span>
                </div>
              </div>

              <p className="text-[11px] text-slate-400 leading-relaxed">
                All <strong className="text-slate-200">{passTarget.bidder.qty} pending unit(s)</strong> will be rotated to the bottom of the queue without awarding any unit. Their quantity remains unchanged.
              </p>

              {passTarget.bidder.priorityRank ? (
                <label
                  htmlFor="pass-remove-from-priority"
                  className="flex items-start gap-2.5 rounded border border-amber-500/30 bg-amber-950/20 p-3 cursor-pointer"
                >
                  <input
                    id="pass-remove-from-priority"
                    name="passRemoveFromPriority"
                    type="checkbox"
                    checked={removeFromPriorityOnPass}
                    onChange={(e) => setRemoveFromPriorityOnPass(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-amber-500/60 bg-slate-900 accent-amber-500"
                  />
                  <span className="text-[11px] text-amber-200">
                    Remove <strong>{passTarget.bidder.ign}</strong> from <strong>{passTarget.category} Priority</strong> (Rank #{passTarget.bidder.priorityRank}) so they move below non-priority bidders.
                  </span>
                </label>
              ) : null}

              {passError ? (
                <div className="rounded border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
                  {passError}
                </div>
              ) : null}
            </div>

            <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
              <button
                type="button"
                onClick={() => {
                  setPassTarget(null);
                  setPassError(null);
                }}
                disabled={isPassing}
                className="rounded border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 hover:text-slate-100 disabled:opacity-40"
              >
                Close
              </button>
              <button
                type="button"
                onClick={handleConfirmPass}
                disabled={isPassing}
                className="inline-flex items-center gap-2 rounded border border-amber-500 bg-amber-600 px-4 py-2 text-xs font-bold text-slate-950 shadow-[0_0_15px_rgba(245,158,11,0.3)] transition-all hover:bg-amber-500 disabled:opacity-50"
              >
                {isPassing ? (
                  <>
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    <span>Rotating to Bottom...</span>
                  </>
                ) : (
                  <span>Confirm Pass & Skip to Bottom</span>
                )}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Officer Cancel Bid Confirmation Modal */}
      {cancelTarget ? (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-4">
          <div className="relative w-full max-w-lg border border-rose-500/40 bg-slate-950 p-6 shadow-[0_0_50px_rgba(0,0,0,0.9)] animate-in fade-in zoom-in-95 duration-150">
            <div className="flex items-start justify-between border-b border-slate-800 pb-4">
              <div>
                <span className="inline-block rounded border border-rose-500/40 bg-rose-500/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-rose-300">
                  Officer Cancel Bid
                </span>
                <h3 className="mt-2 font-serif text-xl font-bold text-slate-100">
                  Cancel {cancelTarget.bidder.ign}&apos;s Bid?
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  if (!isCancelling) {
                    setCancelTarget(null);
                    setCancelError(null);
                  }
                }}
                className="text-slate-400 hover:text-slate-200"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="my-4 space-y-3 text-xs text-slate-300">
              <div className="rounded border border-slate-800 bg-slate-900/60 p-3 space-y-1.5">
                <div className="flex justify-between">
                  <span className="text-slate-400">Item</span>
                  <span className="font-semibold text-white">{cancelTarget.itemName}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Bidder</span>
                  <span className="font-semibold text-rose-300">{cancelTarget.bidder.ign} (Rank #{cancelTarget.rank})</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Pending Units</span>
                  <span className="font-mono font-semibold text-white">{cancelTarget.bidder.qty} unit(s)</span>
                </div>
              </div>

              {cancelTarget.bidder.qty > 1 ? (
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setCancelAllUnits(true)}
                    className={cx(
                      "rounded border px-3 py-2 text-xs font-semibold transition cursor-pointer",
                      cancelAllUnits
                        ? "border-rose-500 bg-rose-500/20 text-rose-200"
                        : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                    )}
                  >
                    Cancel All {cancelTarget.bidder.qty} Units
                  </button>
                  <button
                    type="button"
                    onClick={() => setCancelAllUnits(false)}
                    className={cx(
                      "rounded border px-3 py-2 text-xs font-semibold transition cursor-pointer",
                      !cancelAllUnits
                        ? "border-rose-500 bg-rose-500/20 text-rose-200"
                        : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                    )}
                  >
                    Cancel 1 Unit Only
                  </button>
                </div>
              ) : null}

              {cancelError ? (
                <div className="rounded border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
                  {cancelError}
                </div>
              ) : null}
            </div>

            <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
              <button
                type="button"
                onClick={() => {
                  setCancelTarget(null);
                  setCancelError(null);
                }}
                disabled={isCancelling}
                className="rounded border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 hover:text-slate-100 disabled:opacity-40"
              >
                Keep Bid
              </button>
              <button
                type="button"
                onClick={handleConfirmCancel}
                disabled={isCancelling}
                className="inline-flex items-center gap-2 rounded border border-rose-500 bg-rose-600 px-4 py-2 text-xs font-bold text-white shadow-[0_0_15px_rgba(244,63,94,0.3)] transition-all hover:bg-rose-500 disabled:opacity-50"
              >
                {isCancelling ? (
                  <>
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    <span>Cancelling...</span>
                  </>
                ) : (
                  <span>
                    Confirm Cancel ({cancelTarget.bidder.qty > 1 && cancelAllUnits ? `All ${cancelTarget.bidder.qty}u` : "1u"})
                  </span>
                )}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Floating Success Notification */}
      {successToast ? (
        <div className="fixed bottom-6 right-6 z-50 max-w-md border border-emerald-500/60 bg-slate-950/95 p-4 shadow-[0_0_25px_rgba(16,185,129,0.25)] backdrop-blur-md animate-in slide-in-from-bottom-5 duration-200">
          <div className="flex items-start gap-3">
            <div className="rounded-full border border-emerald-500/40 bg-emerald-500/20 p-1.5 text-emerald-300">
              <CheckCircle2 className="h-5 w-5" />
            </div>
            <div className="flex-1">
              <h4 className="text-xs font-bold uppercase tracking-wider text-emerald-400">
                {successToast.action === "pass"
                  ? "Bidder Skipped & Rotated to Bottom!"
                  : successToast.action === "cancel"
                    ? "Auction Bid Cancelled!"
                    : "1 Unit Awarded & Synced!"}
              </h4>
              <p className="mt-1 text-xs text-slate-200">
                {successToast.action === "pass" ? (
                  <>
                    <strong className="text-amber-300">{successToast.ign}</strong> passed on{" "}
                    <strong className="text-white">{successToast.itemName}</strong> ({successToast.count || 1} unit(s) moved to bottom).
                  </>
                ) : successToast.action === "cancel" ? (
                  <>
                    Cancelled <strong className="text-white">{successToast.count || 1} unit(s)</strong> of{" "}
                    <strong className="text-white">{successToast.itemName}</strong> for{" "}
                    <strong className="text-rose-300">{successToast.ign}</strong>.
                  </>
                ) : (
                  <>
                    1 unit of <strong className="text-white">{successToast.itemName}</strong> awarded to{" "}
                    <strong className="text-emerald-300">{successToast.ign}</strong>.
                  </>
                )}
              </p>
              {successToast.remainingUnits && successToast.remainingUnits > 0 ? (
                <p className="mt-1 text-[11px] text-amber-300">
                  🔄 Round-Robin: <strong className="text-white">{successToast.ign}</strong> has {successToast.remainingUnits} unit(s) remaining and was rotated to the queue tail.
                </p>
              ) : null}
              {successToast.nextBidderIgn ? (
                <p className="mt-1 text-[11px] text-sky-300">
                  📢 Next in line: <strong className="text-white">{successToast.nextBidderIgn}</strong> is now #1 Priority (notified on Discord).
                </p>
              ) : null}
            </div>
            <button
              type="button"
              onClick={() => setSuccessToast(null)}
              className="text-slate-400 hover:text-slate-200"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      ) : null}
      {/* Priority Reorder 8-Second Undo Toast */}
      {priorityUndoToast ? (
        <div className="fixed bottom-6 left-6 sm:left-auto sm:right-6 z-50 max-w-md w-full sm:w-auto rounded-lg border border-amber-500/50 bg-slate-950/95 p-3.5 text-xs shadow-2xl backdrop-blur flex items-center justify-between gap-3 animate-in fade-in slide-in-from-bottom-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-amber-500/20 text-amber-300 font-mono text-xs font-bold border border-amber-500/40">
              #{priorityUndoToast.newRank}
            </span>
            <div className="min-w-0">
              <p className="font-semibold text-slate-100 truncate">
                Moved <span className="text-amber-300 font-bold">{priorityUndoToast.movedIgn}</span> to Rank #{priorityUndoToast.newRank}
              </p>
              <p className="text-[11px] text-slate-400">
                {priorityUndoToast.category} Priority updated · Auto-saved
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleExecuteUndo}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-amber-400/80 bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 font-bold uppercase tracking-wider text-[11px] transition active:scale-95 shadow-sm cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span>Undo ({priorityUndoToast.secondsLeft}s)</span>
            </button>
            <button
              type="button"
              onClick={() => {
                clearUndoTimer();
                setPriorityUndoToast(null);
              }}
              className="text-slate-400 hover:text-white p-1"
              title="Dismiss"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
