"use client";

import React, { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Crown, Pencil, Shield, SlidersHorizontal, Sparkles, X } from "lucide-react";
import type { AuthUser } from "@/src/lib/auth";
import type {
  AttendanceRecord,
  AttendanceStatus,
  ClassBenchmark,
  ClassName,
  Event,
  Member,
  RosterRaid,
  WarMode
} from "@/src/types";
import { formatNumber, scoreAllMembers } from "@/src/lib/scoring";
import {
  ClassBadge,
  MemberName,
  formatClassLabel,
  cx,
  classNameTextStyles,
  classStyles,
  getClassBuildType,
  getClassBuildOptions,
  getClassRole,
  getDefaultActiveWarMode
} from "@/src/features/shared/class-styles";
import {
  getTacticalRaidGroups,
  getTacticalPartyRole
} from "@/src/features/shared/tactical-helpers";

export function MemberDetailModal({
  member,
  onClose,
  classBenchmarks,
  selectedEvent,
  attendanceRecord,
  onUpdateAttendanceStatus,
  onAssignToFocusedSlot,
  isSlotFocused,
  rosters,
  warMode,
  raidLeadersByGroup,
  guildMembers,
  onUpdateMember,
  authUser,
  canEditStats: canEditStatsProp
}: {
  member: Member | null;
  onClose: () => void;
  classBenchmarks: ClassBenchmark[];
  selectedEvent?: Event;
  attendanceRecord?: AttendanceRecord;
  onUpdateAttendanceStatus?: (status: AttendanceStatus | "Undecided") => void;
  onAssignToFocusedSlot?: () => void;
  isSlotFocused?: boolean;
  rosters?: RosterRaid[];
  warMode?: WarMode;
  raidLeadersByGroup?: Record<string, string>;
  guildMembers?: Member[];
  onUpdateMember?: (updated: Member, options?: { skipApiPersist?: boolean }) => Promise<{ success: boolean; error?: string }> | void;
  authUser?: AuthUser | null;
  canEditStats?: boolean;
}) {
  const canEditStats = Boolean(
    canEditStatsProp ?? (authUser && (authUser.role === "admin" || authUser.role === "superadmin"))
  );
  const [isEditingClass, setIsEditingClass] = useState(false);
  const [modalClass, setModalClass] = useState<ClassName>(member?.mainClass ?? "High Priest");
  const [modalBuild, setModalBuild] = useState<string>(member?.buildType ?? "");
  const [modalDiscordId, setModalDiscordId] = useState<string>(member?.discordId ?? "");
  const [modalDiscordName, setModalDiscordName] = useState<string>(member?.discord ?? "");
  const [isSavingClass, setIsSavingClass] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const lastMemberIdRef = React.useRef<string | null>(null);

  const [isEditingStats, setIsEditingStats] = useState(false);
  const [activeStatTab, setActiveStatTab] = useState<"core" | "offense" | "defense" | "enhancements">("core");
  const [isSavingStats, setIsSavingStats] = useState(false);
  const [statSaveError, setStatSaveError] = useState<string | null>(null);
  const [statSaveSuccess, setStatSaveSuccess] = useState<string | null>(null);
  const [isReviewingProof, setIsReviewingProof] = useState(false);
  const [proofDecisionFeedback, setProofDecisionFeedback] = useState<string | null>(null);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!member || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [member, onClose]);

  const handleReviewProof = async (action: "approve" | "reject") => {
    if (!member || !canEditStats) return;
    setIsReviewingProof(true);
    setProofDecisionFeedback(null);
    try {
      const res = await fetch("/api/member/stats/proof", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: member.id,
          action
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to record proof decision");
      }
      setProofDecisionFeedback(action === "approve" ? "Proof approved. Retention: 24h." : "Proof rejected. Retention: 24h.");
      if (onUpdateMember) {
        await onUpdateMember(
          {
            ...member,
            pendingProofUrl: null,
            pendingProofUrls: []
          },
          { skipApiPersist: true }
        );
      }
    } catch (err: any) {
      setProofDecisionFeedback(`Error: ${err?.message || "Failed to process decision"}`);
    } finally {
      setIsReviewingProof(false);
    }
  };
  const [editedStats, setEditedStats] = useState<Record<string, number>>({});
  const [editedBuildType, setEditedBuildType] = useState<string>("");
  const [editedHasUltimate, setEditedHasUltimate] = useState<boolean>(false);
  const [editedHasHydra, setEditedHasHydra] = useState<boolean>(false);
  const [editedHasSkelWorker, setEditedHasSkelWorker] = useState<boolean>(false);
  const [editedCensusResponse, setEditedCensusResponse] = useState<string>("");
  const [lastCapturedAt, setLastCapturedAt] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (member) {
      const isNewMember = lastMemberIdRef.current !== member.id;
      lastMemberIdRef.current = member.id;
      if (isNewMember) {
        setModalClass(member.mainClass);
        setModalBuild(member.buildType || getClassBuildType(member.mainClass));
        setModalDiscordId(member.discordId ?? "");
        setModalDiscordName(member.discord ?? "");
        setIsEditingClass(false);
        setIsEditingStats(false);
        setSaveError(null);
        setStatSaveError(null);
        setStatSaveSuccess(null);
      }
      setEditedStats(member.stats ? { ...member.stats } : {});
      setEditedBuildType(member.buildType || "");
      setEditedHasUltimate(member.hasUltimate ?? Boolean(member.stats?.has_ultimate));
      setEditedHasHydra(member.hasHydra ?? Boolean(member.stats?.has_hydra));
      setEditedHasSkelWorker(member.hasSkelWorker ?? Boolean(member.stats?.has_skel_worker));
      setEditedCensusResponse(member.censusResponse ?? (((member.stats as any)?.census_response as string) || ""));
      setLastCapturedAt((((member.stats as any)?.captured_at as string) || ((member as any)?.capturedAt as string) || undefined));
    }
  }, [member]);

  const hasRecordedStats = useMemo(() => {
    if (!member?.stats) return false;
    return Object.keys(member.stats).length > 0;
  }, [member?.stats]);

  const renderFieldVal = (val: number | undefined | null, isPercent = false) => {
    if (val === undefined || val === null || (typeof val === "number" && isNaN(val))) {
      return <span className="text-slate-500 font-normal italic text-[10px]">No data</span>;
    }
    return isPercent ? `${val}%` : formatNumber(val);
  };

  const handleStatNumberChange = (key: string, rawVal: string) => {
    if (rawVal === "") {
      setEditedStats((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      return;
    }
    const num = Number(rawVal);
    if (!isNaN(num)) {
      setEditedStats((prev) => ({ ...prev, [key]: num }));
    }
  };

  const renderStatInput = (key: string, label: string, placeholder: string, step = "any") => {
    const inputId = `member-detail-stat-${key}`;
    return (
      <div>
        <label htmlFor={inputId} className="text-[10px] uppercase font-semibold text-slate-400 mb-0.5 block truncate" title={label}>
          {label}
        </label>
        <input
          id={inputId}
          name={`memberDetailStat_${key}`}
          type="number"
          step={step}
          value={editedStats[key] !== undefined ? editedStats[key] : ""}
          onChange={(e) => handleStatNumberChange(key, e.target.value)}
          placeholder={placeholder}
          className="w-full border border-slate-700 bg-slate-900 rounded px-2 py-1 text-xs text-slate-100 font-medium focus:ring-1 focus:ring-amber-400 focus:outline-none"
        />
      </div>
    );
  };

  const handleSaveStats = async () => {
    if (!member || !canEditStats) return;
    setIsSavingStats(true);
    setStatSaveError(null);
    setStatSaveSuccess(null);

    try {
      const numericPayload: Record<string, number> = {};
      for (const [key, val] of Object.entries(editedStats)) {
        if (typeof val === "number" && !isNaN(val)) {
          numericPayload[key] = val;
        }
      }

      const res = await fetch("/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: member.id,
          stats: numericPayload,
          buildType: editedBuildType,
          hasUltimate: editedHasUltimate,
          hasHydra: editedHasHydra,
          hasSkelWorker: editedHasSkelWorker,
          censusResponse: editedCensusResponse,
          expectedCapturedAt: lastCapturedAt
        })
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to update member statistics");
      }

      setStatSaveSuccess("Statistics updated successfully.");
      if (data.capturedAt) {
        setLastCapturedAt(data.capturedAt);
      }

      const updatedMember: Member = {
        ...member,
        stats: {
          ...member.stats,
          ...data.stats
        },
        buildType: editedBuildType,
        hasUltimate: editedHasUltimate,
        hasHydra: editedHasHydra,
        hasSkelWorker: editedHasSkelWorker,
        censusResponse: editedCensusResponse
      };

      if (onUpdateMember) {
        await onUpdateMember(updatedMember, { skipApiPersist: true });
      }

      setTimeout(() => {
        setIsEditingStats(false);
        setStatSaveSuccess(null);
      }, 800);
    } catch (err: any) {
      setStatSaveError(err?.message || "Failed to save member statistics");
    } finally {
      setIsSavingStats(false);
    }
  };

  const handleSaveClassTuning = async () => {
    if (!member) return;
    setIsSavingClass(true);
    setSaveError(null);

    const nextRole = getClassRole(modalClass);
    const updated: Member = {
      ...member,
      mainClass: modalClass,
      buildType: modalBuild,
      role: nextRole,
      discordId: modalDiscordId.trim(),
      discord: modalDiscordName.trim()
    };

    try {
      if (onUpdateMember) {
        const res = await onUpdateMember(updated);
        if (res && !res.success) {
          setSaveError(res.error || "Failed to update class");
          return;
        }
      }
      setIsEditingClass(false);
    } catch (err: any) {
      setSaveError(err?.message || "Failed to update class");
    } finally {
      setIsSavingClass(false);
    }
  };

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  const currentMode = warMode ?? getDefaultActiveWarMode();

  const scored = useMemo(() => {
    if (!member) return null;
    const res = scoreAllMembers([member], classBenchmarks);
    return res[0] ?? null;
  }, [member, classBenchmarks]);

  const assignmentInfo = useMemo(() => {
    if (!member || !rosters) return null;
    const ignClean = member.ign.toLowerCase().trim();
    for (const raid of rosters) {
      const isElite = raid.name === "Elite Team";
      const tacticalGroups = getTacticalRaidGroups(currentMode, isElite, raid.parties.length);
      for (const party of raid.parties) {
        const slotIdx = party.slots.findIndex(
          (s) => s.member && ((member.id && s.member.id === member.id) || s.member.ign.toLowerCase().trim() === ignClean)
        );
        if (slotIdx !== -1) {
          const matchedGroup = tacticalGroups.find((g) => g.partyNumbers.includes(party.number));
          const tacticalRole = getTacticalPartyRole(currentMode, isElite, party.number);
          const leaderId = matchedGroup ? raidLeadersByGroup?.[matchedGroup.id] : undefined;
          return {
            raidName: raid.name,
            partyNumber: party.number,
            slotNumber: slotIdx + 1,
            tacticalGroupName: matchedGroup?.name ?? "",
            lane: matchedGroup?.subtitle ?? "",
            tacticalRole,
            leaderId
          };
        }
      }
    }
    return null;
  }, [member, rosters, currentMode, raidLeadersByGroup]);

  if (!member) return null;

  const rawStatus = attendanceRecord?.duringStatus ?? attendanceRecord?.status ?? attendanceRecord?.beforeStatus;
  const effectiveStatus = (attendanceRecord?.duringStatus ?? attendanceRecord?.status ?? attendanceRecord?.beforeStatus ?? "Undecided") as string;
  const isAbsent = effectiveStatus === "Excused" || effectiveStatus === "No Show" || effectiveStatus === "AFK" || effectiveStatus === "Unavailable";
  const isUndecided = effectiveStatus === "Undecided" || effectiveStatus === "Pending";
  const isConfirmed = effectiveStatus === "Confirmed" || effectiveStatus === "Late" || effectiveStatus === "Present" || effectiveStatus === "Bench" || effectiveStatus === "RSVP";
  const attendanceCategory = isAbsent ? "Absent" : isUndecided ? "Undecided" : "Confirmed";

  const modalNode = (
    <div
      style={{ margin: 0 }}
      className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4 overflow-y-auto"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] flex flex-col border border-slate-700 bg-slate-950 shadow-2xl overflow-hidden rounded-lg"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 shrink-0">
          <div className="flex items-center gap-2.5 min-w-0 flex-wrap">
            <h3 className={cx("text-base font-bold truncate", classNameTextStyles[member.mainClass])}>
              {member.ign}
            </h3>
            {member.previousIgns && member.previousIgns.length > 0 ? (
              <span className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-300 shrink-0">
                Formerly: {member.previousIgns.join(", ")}
              </span>
            ) : null}
            <ClassBadge className={member.mainClass} />
            <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-semibold text-slate-300">
              {member.rank}
            </span>
            {onUpdateMember && (
              <button
                type="button"
                onClick={() => {
                  setIsEditingClass(!isEditingClass);
                  if (isEditingStats) setIsEditingStats(false);
                }}
                className="inline-flex items-center gap-1 rounded border border-blue-500/40 bg-blue-500/15 px-2 py-0.5 text-[10px] font-semibold text-blue-200 hover:bg-blue-500/25 transition active:scale-95"
              >
                <Pencil className="h-2.5 w-2.5" />
                <span>{isEditingClass ? "Cancel" : "Change Class"}</span>
              </button>
            )}
            {canEditStats && (
              <button
                type="button"
                onClick={() => {
                  setIsEditingStats(!isEditingStats);
                  if (isEditingClass) setIsEditingClass(false);
                }}
                className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200 hover:bg-amber-500/25 transition active:scale-95"
              >
                <SlidersHorizontal className="h-2.5 w-2.5" />
                <span>{isEditingStats ? "Cancel Edit" : "Edit Stats"}</span>
              </button>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-400 hover:text-white transition active:scale-95"
            title="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Quick Class & Build Tuning Panel */}
        {isEditingClass && (
          <div className="border-b border-blue-500/30 bg-blue-950/40 px-4 py-3 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-bold text-blue-300 uppercase tracking-wider flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 text-blue-400" />
                Change Class & Build
              </span>
              {saveError && <span className="text-[11px] text-rose-300 font-medium">{saveError}</span>}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label htmlFor="member-detail-modal-class" className="text-[10px] uppercase font-semibold text-slate-400 mb-1 block">Game Class</label>
                <select
                  id="member-detail-modal-class"
                  name="memberDetailModalClass"
                  value={modalClass}
                  onChange={(e) => {
                    const next = e.target.value as ClassName;
                    setModalClass(next);
                    setModalBuild(getClassBuildType(next));
                  }}
                  className="w-full border border-slate-700 bg-slate-900 rounded px-2.5 py-1.5 text-xs text-slate-100 font-medium focus:ring-1 focus:ring-blue-400"
                >
                  {(Object.keys(classStyles) as ClassName[]).sort((a, b) => a.localeCompare(b)).map((cn) => (
                    <option key={cn} value={cn}>{formatClassLabel(cn)}</option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="member-detail-modal-build" className="text-[10px] uppercase font-semibold text-slate-400 mb-1 block">Build Type</label>
                <select
                  id="member-detail-modal-build"
                  name="memberDetailModalBuild"
                  value={modalBuild}
                  onChange={(e) => setModalBuild(e.target.value)}
                  className="w-full border border-slate-700 bg-slate-900 rounded px-2.5 py-1.5 text-xs text-slate-100 font-medium focus:ring-1 focus:ring-blue-400"
                >
                  {getClassBuildOptions(modalClass, modalBuild).map((b) => (
                    <option key={b} value={b}>{b}</option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="member-detail-modal-discord-id" className="text-[10px] uppercase font-semibold text-slate-400 mb-1 block">Discord user ID</label>
                <input
                  id="member-detail-modal-discord-id"
                  name="memberDetailModalDiscordId"
                  type="text"
                  autoComplete="off"
                  placeholder="Discord user ID (5-22 digits)"
                  value={modalDiscordId}
                  onChange={(e) => setModalDiscordId(e.target.value)}
                  className="w-full border border-slate-700 bg-slate-900 rounded px-2.5 py-1.5 text-xs font-mono text-slate-100 focus:ring-1 focus:ring-blue-400"
                />
              </div>
              <div>
                <label htmlFor="member-detail-modal-discord-name" className="text-[10px] uppercase font-semibold text-slate-400 mb-1 block">Discord Handle (Optional)</label>
                <input
                  id="member-detail-modal-discord-name"
                  name="memberDetailModalDiscordName"
                  type="text"
                  autoComplete="off"
                  placeholder="e.g. player_handle"
                  value={modalDiscordName}
                  onChange={(e) => setModalDiscordName(e.target.value)}
                  className="w-full border border-slate-700 bg-slate-900 rounded px-2.5 py-1.5 text-xs text-slate-100 focus:ring-1 focus:ring-blue-400"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setIsEditingClass(false)}
                className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-300 hover:text-white"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isSavingClass}
                onClick={handleSaveClassTuning}
                className="inline-flex items-center gap-1.5 rounded border border-blue-500 bg-blue-600 px-3 py-1 text-xs font-semibold text-white shadow hover:bg-blue-500 active:scale-95 disabled:opacity-50"
              >
                {isSavingClass ? "Saving..." : "Save Changes"}
              </button>
            </div>
          </div>
        )}

                {/* Quick Stats Editor Panel */}
        {isEditingStats && (
          <div className="border-b border-amber-500/30 bg-amber-950/20 px-4 py-3 space-y-3 shrink-0">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-bold text-amber-300 uppercase tracking-wider flex items-center gap-1.5">
                <SlidersHorizontal className="h-3.5 w-3.5 text-amber-400" />
                Edit Member Statistics ({member.ign})
              </span>
              {statSaveError && <span className="text-[11px] text-rose-300 font-medium">{statSaveError}</span>}
              {statSaveSuccess && <span className="text-[11px] text-emerald-300 font-medium">{statSaveSuccess}</span>}
            </div>

            {Boolean((member.stats as any)?.proof_expired) && !member.pendingProofUrl && (
              <div
                data-testid="historical-proof-expired-notice"
                className="p-2 rounded border border-slate-700/80 bg-slate-900/60 flex items-center justify-between gap-2 text-slate-400"
              >
                <div className="flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-slate-500" />
                  <span className="text-[11px] font-medium text-slate-300">
                    Historical Stat Proof
                  </span>
                </div>
                <span className="px-2 py-0.5 text-[10px] font-mono font-semibold text-slate-400 bg-slate-800 rounded border border-slate-700">
                  Expired (24h retention policy)
                </span>
              </div>
            )}

            {(member.pendingProofUrl || (member.pendingProofUrls && member.pendingProofUrls.length > 0)) && (
              <div className="p-2 rounded border border-slate-700/60 bg-slate-900/40 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-emerald-400" />
                  <span className="text-[11px] font-semibold text-slate-300">
                    {member.pendingProofUrls && member.pendingProofUrls.length > 1
                      ? `Member Screenshot Evidence Attached (${member.pendingProofUrls.length} images)`
                      : "Member Screenshot Evidence Attached"}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {member.pendingProofUrls && member.pendingProofUrls.length > 1 ? (
                    member.pendingProofUrls.map((proofPath, idx) => (
                      <a
                        key={idx}
                        href={`/api/member/stats/proof?path=${encodeURIComponent(proofPath)}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-950 bg-amber-400 hover:bg-amber-300 rounded transition"
                      >
                        Evidence #{idx + 1}
                      </a>
                    ))
                  ) : (
                    <a
                      href={`/api/member/stats/proof?path=${encodeURIComponent(member.pendingProofUrl || (member.pendingProofUrls && member.pendingProofUrls[0]) || "")}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-950 bg-amber-400 hover:bg-amber-300 rounded transition"
                    >
                      View Screenshot Evidence
                    </a>
                  )}
                </div>
              </div>
            )}

            {/* Navigation Tabs */}
            <div className="flex items-center gap-1 border-b border-slate-800 pb-2 overflow-x-auto no-scrollbar min-w-0 max-w-full">
              <button
                type="button"
                onClick={() => setActiveStatTab("core")}
                className={cx(
                  "px-2.5 py-1 text-xs font-semibold rounded transition",
                  activeStatTab === "core"
                    ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                )}
              >
                Core Combat
              </button>
              <button
                type="button"
                onClick={() => setActiveStatTab("offense")}
                className={cx(
                  "px-2.5 py-1 text-xs font-semibold rounded transition",
                  activeStatTab === "offense"
                    ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                )}
              >
                Multipliers
              </button>
              <button
                type="button"
                onClick={() => setActiveStatTab("defense")}
                className={cx(
                  "px-2.5 py-1 text-xs font-semibold rounded transition",
                  activeStatTab === "defense"
                    ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                )}
              >
                Reductions
              </button>
              <button
                type="button"
                onClick={() => setActiveStatTab("enhancements")}
                className={cx(
                  "px-2.5 py-1 text-xs font-semibold rounded transition",
                  activeStatTab === "enhancements"
                    ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                )}
              >
                Gear & Census
              </button>
            </div>

            {/* Tab 1: Core Combat Stats */}
            {activeStatTab === "core" && (
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 max-h-56 overflow-y-auto pr-1">
                {renderStatInput("hp", "Max HP", "e.g. 187838", "any")}
                {renderStatInput("gearRating", "Gear Rating", "e.g. 89465", "any")}
                {renderStatInput("patk", "Base P.ATK", "e.g. 7492", "any")}
                {renderStatInput("matk", "Base M.ATK", "e.g. 1666", "any")}
                {renderStatInput("defense", "P.DEF", "e.g. 874", "any")}
                {renderStatInput("magicDefense", "M.DEF", "e.g. 570", "any")}
              </div>
            )}

            {/* Tab 2: Damage Multipliers */}
            {activeStatTab === "offense" && (
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 max-h-56 overflow-y-auto pr-1">
                {renderStatInput("physicalDamageBonus", "Physical DMG Bonus %", "e.g. 81.92", "0.01")}
                {renderStatInput("magicDamageBonus", "Magic DMG Bonus %", "e.g. 20.50", "0.01")}
                {renderStatInput("aggressive", "Aggressive Rating", "e.g. 504", "1")}
                {renderStatInput("physicalAttackPercent", "P.ATK %", "e.g. 91.21", "0.01")}
                {renderStatInput("magicAttackPercent", "M.ATK %", "e.g. 27.60", "0.01")}
                {renderStatInput("demiHumanDamage", "Demi-Human DMG %", "e.g. 35.00", "0.01")}
                {renderStatInput("mediumDamage", "Medium DMG %", "e.g. 25.00", "0.01")}
              </div>
            )}

            {/* Tab 3: Damage Reductions */}
            {activeStatTab === "defense" && (
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 max-h-56 overflow-y-auto pr-1">
                {renderStatInput("defensive", "Defensive Rating", "e.g. 620", "1")}
                {renderStatInput("physicalDamageReduction", "P.DMG Red %", "e.g. 14.50", "0.01")}
                {renderStatInput("magicDamageReduction", "M.DMG Red %", "e.g. 12.00", "0.01")}
                {renderStatInput("mediumReduction", "Medium Red %", "e.g. 11.34", "0.01")}
                {renderStatInput("demiHumanReduction", "Demi-Human Red %", "e.g. 27.93", "0.01")}
                {renderStatInput("dmgRedDruid", "DMG Red Druid %", "e.g. 10.00", "0.01")}
                {renderStatInput("dmgRedMerch", "DMG Red Merch %", "e.g. 10.00", "0.01")}
                {renderStatInput("dmgRedMage", "DMG Red Mage %", "e.g. 10.00", "0.01")}
              </div>
            )}

            {/* Tab 4: Gear & Census */}
            {activeStatTab === "enhancements" && (
              <div className="space-y-3 max-h-56 overflow-y-auto pr-1">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {renderStatInput("enhancement_weapon_main", "Weapon Main", "86", "1")}
                  {renderStatInput("enhancement_weapon_offhand", "Offhand / Shield", "80", "1")}
                  {renderStatInput("enhancement_accessory_right", "Right Accessory", "86", "1")}
                  {renderStatInput("enhancement_accessory_left", "Left Accessory", "86", "1")}
                  {renderStatInput("enhancement_armor_body", "Armor", "83", "1")}
                  {renderStatInput("enhancement_garment", "Cape / Garment", "83", "1")}
                  {renderStatInput("enhancement_shoes", "Shoes", "83", "1")}
                  <div>
                    <label htmlFor="member-detail-edited-build" className="text-[10px] uppercase font-semibold text-slate-400 mb-1 block">Build Type</label>
                    <input
                      id="member-detail-edited-build"
                      name="memberDetailEditedBuild"
                      type="text"
                      value={editedBuildType}
                      onChange={(e) => setEditedBuildType(e.target.value)}
                      placeholder="e.g. Crit"
                      className="w-full border border-slate-700 bg-slate-900 rounded px-2.5 py-1.5 text-xs text-slate-100 font-medium focus:ring-1 focus:ring-amber-400"
                    />
                  </div>
                </div>

                {/* Cards & Ultimates Checklist */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <button
                    type="button"
                    onClick={() => setEditedHasHydra(!editedHasHydra)}
                    className={cx(
                      "flex items-center justify-center gap-1.5 p-1.5 rounded border text-[11px] font-semibold transition",
                      editedHasHydra
                        ? "border-amber-400 bg-amber-500/20 text-amber-200"
                        : "border-slate-800 bg-slate-900/60 text-slate-500 hover:text-slate-300"
                    )}
                  >
                    <span>{editedHasHydra ? "⚔️ Hydra: OWNED" : "Hydra: None"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditedHasSkelWorker(!editedHasSkelWorker)}
                    className={cx(
                      "flex items-center justify-center gap-1.5 p-1.5 rounded border text-[11px] font-semibold transition",
                      editedHasSkelWorker
                        ? "border-purple-400 bg-purple-500/20 text-purple-200"
                        : "border-slate-800 bg-slate-900/60 text-slate-500 hover:text-slate-300"
                    )}
                  >
                    <span>{editedHasSkelWorker ? "💀 Skel: OWNED" : "Skel: None"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditedHasUltimate(!editedHasUltimate)}
                    className={cx(
                      "flex items-center justify-center gap-1.5 p-1.5 rounded border text-[11px] font-semibold transition",
                      editedHasUltimate
                        ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                        : "border-slate-800 bg-slate-900/60 text-slate-500 hover:text-slate-300"
                    )}
                  >
                    <span>{editedHasUltimate ? "✨ Ult: READY" : "Ult: None"}</span>
                  </button>
                </div>

                <div>
                  <label htmlFor="member-detail-census-note" className="text-[10px] uppercase font-semibold text-slate-400 mb-1 block">Census Response / Note</label>
                  <input
                    id="member-detail-census-note"
                    name="memberDetailCensusNote"
                    type="text"
                    value={editedCensusResponse}
                    onChange={(e) => setEditedCensusResponse(e.target.value)}
                    placeholder="e.g. Ready for War"
                    className="w-full border border-slate-700 bg-slate-900 rounded px-2.5 py-1.5 text-xs text-slate-100 font-medium focus:ring-1 focus:ring-amber-400"
                  />
                </div>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setIsEditingStats(false)}
                className="rounded border border-slate-700 bg-slate-900 px-3 py-1 text-xs font-semibold text-slate-300 hover:bg-slate-800 transition"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleSaveStats}
                disabled={isSavingStats}
                className="rounded bg-amber-600 px-3 py-1 text-xs font-bold text-white shadow hover:bg-amber-500 transition disabled:opacity-50"
              >
                {isSavingStats ? "Saving..." : "Save Stats"}
              </button>
            </div>
          </div>
        )}

        {/* Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
          {/* Identity & Status Ribbon */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <div className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Build / Role</div>
              <div className="mt-1 font-semibold text-slate-200 truncate">{member.buildType || member.role}</div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Discord</div>
              <div className="mt-1 font-semibold text-slate-200 truncate">@{member.discord || member.ign}</div>
              {member.discordId ? (
                <div className="mt-0.5 text-[10px] font-mono text-slate-400 truncate" title="Discord user ID">
                  {member.discordId}
                </div>
              ) : null}
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Reliability</div>
              <div className="mt-1 font-semibold text-emerald-300">{member.attendanceScore}%</div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-900/60 p-2.5">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Benchmark</div>
              <div className="mt-1 font-semibold text-blue-300">
                {scored ? `${scored.score}% (Grade ${scored.grade})` : "N/A"}
              </div>
            </div>
          </div>

          {/* Tactical War Assignment (Mode & Schedule Context Aware) */}
          <div className="rounded border border-blue-500/30 bg-blue-950/25 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-blue-500/20 pb-2">
              <div className="flex items-center gap-2">
                <Shield className="h-4 w-4 text-blue-400" />
                <span className="text-[11px] font-bold uppercase tracking-wider text-blue-300">
                  {currentMode === "WOE" ? "War of Emperium Assignment" : "Guild League Assignment"}
                </span>
              </div>
              <span className="rounded bg-blue-500/20 border border-blue-400/30 px-2 py-0.5 text-[10px] font-mono text-blue-200 uppercase">
                {currentMode === "WOE" ? "Sunday Siege" : "Tue / Thu League"}
              </span>
            </div>
            {assignmentInfo ? (
              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  <div className="font-bold text-white flex items-center gap-2">
                    <span>{assignmentInfo.raidName}</span>
                    <span className="text-slate-400">•</span>
                    <span className="text-amber-300">{assignmentInfo.tacticalGroupName || `Party ${assignmentInfo.partyNumber}`}</span>
                  </div>
                  <div className="text-[11px] text-slate-300 mt-0.5">
                    {assignmentInfo.tacticalRole} · Slot {assignmentInfo.slotNumber}
                  </div>
                </div>
                {(() => {
                  const leaderMember = guildMembers?.find((m) => m.id === assignmentInfo.leaderId);
                  const leaderName = leaderMember ? leaderMember.ign : (!assignmentInfo.leaderId || assignmentInfo.leaderId.length > 20 ? undefined : assignmentInfo.leaderId);
                  return leaderName ? (
                    <div className="text-[11px] font-medium text-amber-300/90 flex items-center gap-1.5 bg-amber-500/10 border border-amber-400/30 rounded px-2 py-1" title="Squad Leader">
                      <Crown className="h-3 w-3 text-amber-400" />
                      <span className="font-semibold text-white">Leader: {leaderName}</span>
                    </div>
                  ) : null;
                })()}
              </div>
            ) : (
              <div className="mt-2 text-xs text-slate-400 italic">
                This member has no active party assignment.
              </div>
            )}
          </div>

          {/* Ultimate Skill Status */}
          <div
            className={cx(
              "flex items-center justify-between rounded border p-2.5",
              member.hasUltimate
                ? "border-amber-500/50 bg-amber-500/10 text-amber-200"
                : "border-slate-800 bg-slate-900/50 text-slate-400"
            )}
          >
            <span className="text-xs font-semibold uppercase tracking-wider">Ultimate Skill</span>
            <span className="font-bold text-xs uppercase tracking-wider">
              {member.hasUltimate ? "Unlocked" : "Locked"}
            </span>
          </div>

          {/* Current Event Attendance Controls */}
          {selectedEvent ? (
            <div className="rounded border border-slate-800 bg-slate-900/40 p-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[10px] uppercase font-semibold text-slate-400 tracking-wider">
                    Event Attendance
                  </div>
                  <div className="text-xs font-medium text-slate-200">
                    {selectedEvent.name}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="text-[11px] text-slate-400">Current Status:</span>
                  <span
                    className={cx(
                      "rounded px-2 py-0.5 text-xs font-bold uppercase",
                      attendanceCategory === "Absent"
                        ? "border border-rose-500/50 bg-rose-500/20 text-rose-300"
                        : attendanceCategory === "Confirmed"
                          ? "border border-emerald-500/50 bg-emerald-500/20 text-emerald-300"
                          : "border border-amber-500/50 bg-amber-500/20 text-amber-300"
                    )}
                  >
                    {effectiveStatus}
                  </span>
                  {attendanceRecord?.beforeStatus && attendanceRecord.beforeStatus !== effectiveStatus ? (
                    <span className="text-[10px] text-slate-400 font-mono">
                      (Advance: {attendanceRecord.beforeStatus})
                    </span>
                  ) : null}
                </div>
              </div>

              {onUpdateAttendanceStatus ? (
                <div className="space-y-1 pt-1">
                  <span className="text-[10px] text-slate-400 uppercase font-medium">Update Officer Status:</span>
                  <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5">
                    {(["Confirmed", "Excused", "Late", "No Show", "AFK", "Undecided"] as const).map((st) => {
                      const isCur =
                        st === "Undecided"
                          ? rawStatus === "Undecided"
                          : st === "Confirmed"
                            ? rawStatus === "Confirmed" || !rawStatus
                            : rawStatus === st;
                      return (
                        <button
                          key={st}
                          type="button"
                          onClick={() => onUpdateAttendanceStatus(st)}
                          className={cx(
                            "rounded py-1 px-1.5 text-[10px] font-semibold border transition active:scale-95",
                            isCur
                              ? st === "Confirmed"
                                ? "border-emerald-500 bg-emerald-500/20 text-emerald-200"
                                : st === "Excused" || st === "No Show" || st === "AFK"
                                  ? "border-rose-500 bg-rose-500/20 text-rose-200"
                                  : "border-amber-500 bg-amber-500/20 text-amber-200"
                              : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200 hover:bg-slate-800"
                          )}
                        >
                          {st}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* Character Stats */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <div className="text-[10px] uppercase font-semibold text-slate-400 tracking-wider">
                Character Stats
              </div>
              {hasRecordedStats && canEditStats && !isEditingStats && (
                <button
                  type="button"
                  onClick={() => {
                    setIsEditingStats(true);
                    if (isEditingClass) setIsEditingClass(false);
                  }}
                  className="text-[10px] text-amber-400 hover:text-amber-300 font-semibold transition"
                >
                  Edit Stats
                </button>
              )}
            </div>

            {!hasRecordedStats ? (
              <div className="rounded border border-dashed border-slate-800 bg-slate-900/30 p-4 text-center">
                <p className="text-xs font-semibold text-slate-300">No data recorded</p>
                <p className="text-[11px] text-slate-500 mt-0.5">This member does not have combat statistics on file yet.</p>
                {canEditStats && (
                  <button
                    type="button"
                    onClick={() => {
                      setIsEditingStats(true);
                      if (isEditingClass) setIsEditingClass(false);
                    }}
                    className="mt-2.5 inline-flex items-center gap-1.5 rounded border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 transition active:scale-95"
                  >
                    <SlidersHorizontal className="h-3 w-3" />
                    <span>Initialize Stats</span>
                  </button>
                )}
              </div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">Max HP</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.hp ?? member.stats?.maxHp)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">Physical / Magic ATK</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.patk ?? member.stats?.atk)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.matk)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">P.DEF / M.DEF</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.defense ?? member.stats?.pdef)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.magicDefense ?? member.stats?.mdef)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">P.DMG / M.DMG Bonus</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.physicalDamageBonus, true)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.magicDamageBonus, true)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">P.ATK% / M.ATK%</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.physicalAttackPercent, true)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.magicAttackPercent, true)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">P.DMG / M.DMG Red</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.physicalDamageReduction, true)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.magicDamageReduction, true)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">Demi-Human / Medium DMG</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.demiHumanDamage, true)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.mediumDamage, true)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">Demi-Human / Medium Red</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  {renderFieldVal(member.stats?.demiHumanReduction, true)} <span className="text-slate-500">/</span> {renderFieldVal(member.stats?.mediumReduction, true)}
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 p-2">
                <div className="text-[10px] text-slate-400">Aggressive / Defensive</div>
                <div className="text-xs font-bold text-slate-200 mt-0.5">
                  <span className="text-rose-400">{renderFieldVal(member.stats?.aggressive)}</span>
                  <span className="text-slate-500 mx-1">/</span>
                  <span className="text-sky-400">{renderFieldVal(member.stats?.defensive)}</span>
                </div>
              </div>
            </div>
            )}
          </div>

          {/* Benchmark Requirements Comparison */}
          {scored && scored.results.length > 0 ? (
            <div className="space-y-1.5">
              <div className="text-[10px] uppercase font-semibold text-slate-400 tracking-wider">
                Benchmark Standards ({formatClassLabel(member.mainClass)})
              </div>
              <div className="rounded border border-slate-800 bg-slate-900/50 divide-y divide-slate-800/80">
                {scored.results.map((req) => (
                  <div key={req.key} className="flex items-center justify-between p-2">
                    <div>
                      <div className="font-semibold text-slate-200">{req.label}</div>
                      <div className="text-[10px] text-slate-500">
                        Min: {formatNumber(req.min)} • Rec: {formatNumber(req.recommended)}
                      </div>
                    </div>
                    <div className="text-right">
                      <div className={cx("font-bold", req.passed ? "text-emerald-300" : "text-amber-300")}>
                        {formatNumber(req.actual)}
                      </div>
                      <span
                        className={cx(
                          "rounded px-1.5 py-0.2 text-[9px] font-semibold uppercase",
                          req.passed ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"
                        )}
                      >
                        {req.passed ? "Standard Met" : "Needs Upgrade"}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* Member Notes */}
          {member.notes || attendanceRecord?.note ? (
            <div className="rounded border border-slate-800 bg-slate-900/50 p-2.5 space-y-1">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Notes</div>
              <p className="text-slate-300 whitespace-pre-wrap">{attendanceRecord?.note || member.notes}</p>
            </div>
          ) : null}
        </div>

        {/* Footer Actions */}
        <div className="flex items-center justify-between border-t border-slate-800 px-4 py-3 bg-slate-950 shrink-0">
          <div>
            {isSlotFocused && onAssignToFocusedSlot ? (
              <button
                type="button"
                onClick={() => {
                  onAssignToFocusedSlot();
                  onClose();
                }}
                className="rounded border border-blue-500/50 bg-blue-600/25 px-3 py-1.5 text-xs font-semibold text-blue-200 hover:bg-blue-600/40 transition active:scale-95"
              >
                Assign to Selected Slot
              </button>
            ) : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-300 hover:text-white transition active:scale-95"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );

  if (mounted && typeof document !== "undefined" && document.body) {
    return createPortal(modalNode, document.body);
  }

  return modalNode;
}
