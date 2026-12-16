"use client";

import React from "react";
import { Crown, Lock, Unlock, X } from "lucide-react";
import type { ClassName, Member, RosterSlot } from "@/src/types";
import {
  ClassIcon,
  classNameTextHex,
  classStyles,
  cx,
  formatClassLabel,
  formatShortBuildLabel,
  IconButton,
  MemberName,
  resolveMemberBuild
} from "@/src/features/shared/class-styles";

export interface RosterSlotCellProps {
  slot: RosterSlot;
  cardId: string;
  raidId: string;
  partyId: string;
  allMembers: Member[];
  recommendationByMemberId: Map<string, "Main" | "Sub">;
  recommendation?: "Main" | "Sub";
  highlighted?: boolean;
  isDragging?: boolean;
  isDropTarget?: boolean;
  focused: boolean;
  onFocus: () => void;
  onDragStart: () => void;
  onDragEnd: () => void;
  onDragEnter: () => void;
  onDrop: () => void;
  onToggleLock: () => void;
  onAssign: (memberId: string) => void;
  onClear: () => void;
  rosterLocked: boolean;
  compact?: boolean;
  showBuild?: boolean;
  isLeader?: boolean;
  attendanceStatus?: "Confirmed" | "Absent" | "Undecided";
  attendanceNote?: string;
  onOpenMemberDetail?: (member: Member) => void;
}

export function RosterSlotCell({
  slot,
  cardId,
  raidId,
  partyId,
  allMembers,
  recommendationByMemberId,
  recommendation,
  highlighted,
  isDragging,
  isDropTarget,
  focused,
  onFocus,
  onDragStart,
  onDragEnd,
  onDragEnter,
  onDrop,
  onToggleLock,
  onAssign,
  onClear,
  rosterLocked,
  compact = false,
  showBuild = true,
  isLeader = false,
  attendanceStatus,
  attendanceNote,
  onOpenMemberDetail
}: RosterSlotCellProps) {
  const isSlotLocked = rosterLocked || Boolean(slot.locked);
  const groupedMembers = (Object.keys(classStyles) as ClassName[])
    .sort((a, b) => a.localeCompare(b))
    .map((className) => ({
      className,
      members: allMembers
        .filter((member) => member.mainClass === className)
        .sort((a, b) => a.ign.localeCompare(b.ign))
    }))
    .filter((group) => group.members.length > 0);

  const resolvedBuild = resolveMemberBuild(slot.member);
  const shortBuild = formatShortBuildLabel(resolvedBuild);

  if (compact) {
    return (
      <div
        id={cardId}
        title={slot.member?.hasUltimate ? `${slot.member.ign} — Ultimate Skill Unlocked` : undefined}
        className={cx(
          "group/slot flex items-center justify-between gap-1 sm:gap-1.5 px-2 py-0.5 sm:py-1 border transition rounded min-h-[30px] sm:min-h-[31px]",
          slot.member
            ? classStyles[slot.member.mainClass]
            : "border-dashed border-slate-700/80 bg-slate-950/40 hover:border-slate-500",
          isLeader && "ring-1 ring-amber-400/70 border-amber-400/60 shadow-[0_0_12px_rgba(251,191,36,0.18)]",
          slot.member?.hasUltimate &&
            !highlighted &&
            !isDragging &&
            !isDropTarget &&
            !focused &&
            "border-l-[3.5px] border-l-amber-400",
          attendanceStatus === "Absent" &&
            !highlighted &&
            !isDragging &&
            !isDropTarget &&
            !focused &&
            "border-rose-500/60 bg-rose-950/20",
          highlighted && "border-blue-200 bg-blue-500/10 ring-2 ring-blue-300/70 shadow-[0_0_0_1px_rgba(96,165,250,0.58),0_0_30px_rgba(0,168,255,0.42)]",
          isDragging && "scale-[0.985] border-blue-300/70 bg-blue-500/10 opacity-70",
          isDropTarget &&
            "!border-cyan-300 !bg-cyan-500/30 !ring-2 !ring-cyan-300 shadow-[0_0_0_2px_rgba(103,232,249,0.9),0_0_28px_rgba(6,182,212,0.8),inset_0_0_14px_rgba(6,182,212,0.4)] scale-[1.02] z-20 transition-all duration-150 animate-pulse",
          focused ? "border-ether-300 ring-1 ring-ether-300/60" : !slot.member?.hasUltimate && attendanceStatus !== "Absent" && !isLeader && !slot.member ? "border-slate-800" : "",
          isSlotLocked && "bg-relic-700/10"
        )}
        onClick={onFocus}
        onDragOver={(event) => {
          event.preventDefault();
          onDragEnter();
        }}
        onDragEnter={onDragEnter}
        onDrop={() => {
          if (isSlotLocked) return;
          onDrop();
        }}
      >
        {slot.member ? (
          <div
            draggable={!isSlotLocked}
            onDragStart={onDragStart}
            onDragEnd={onDragEnd}
            className={cx(
              "flex items-center justify-between gap-1 sm:gap-1.5 w-full min-w-0 cursor-grab active:cursor-grabbing",
              isDragging && "opacity-60"
            )}
          >
            <div className="flex items-center gap-1 sm:gap-1.5 min-w-0 flex-1 truncate">
              <ClassIcon className={slot.member.mainClass} size="w-4 h-4 sm:w-5 sm:h-5" />
              {isLeader ? (
                <span title="Raid / Party Leader" className="inline-flex shrink-0">
                  <Crown className="h-3 w-3 sm:h-3.5 sm:w-3.5 text-amber-400 fill-amber-400/30 drop-shadow-[0_0_4px_rgba(251,191,36,0.6)]" />
                </span>
              ) : null}
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  if (slot.member) onOpenMemberDetail?.(slot.member);
                }}
                className="font-bold text-xs truncate hover:underline cursor-pointer group text-left min-w-0"
                title={
                  slot.member?.ign
                    ? `${slot.member.ign} — ${slot.member.mainClass} • ${resolvedBuild}`
                    : undefined
                }
              >
                <MemberName member={slot.member} showIcon={false} className="group-hover:text-blue-300 transition-colors" />
              </button>
              {attendanceStatus === "Absent" ? (
                <span
                  title={attendanceNote ? `Absent: ${attendanceNote}` : "Absent"}
                  className="shrink-0 rounded border border-rose-500/50 bg-rose-500/20 px-1 py-0.2 text-[9px] font-bold text-rose-300 select-none leading-none"
                >
                  A
                </span>
              ) : attendanceStatus === "Undecided" ? (
                <span
                  title="Attendance undecided"
                  className="shrink-0 rounded border border-amber-500/40 bg-amber-500/15 px-1 py-0.2 text-[9px] font-semibold text-amber-300 select-none leading-none"
                >
                  ?
                </span>
              ) : null}
            </div>

            <div className="flex items-center shrink-0">
              {showBuild ? (
                <span
                  data-testid="roster-slot-build-tag"
                  title={resolvedBuild}
                  className={cx(
                    "shrink-0 inline-flex items-center rounded px-1 py-0.5 text-[9px] sm:text-[10px] font-semibold ring-1 max-w-[52px] truncate",
                    classStyles[slot.member.mainClass]
                  )}
                >
                  <span className="truncate">{shortBuild}</span>
                </span>
              ) : null}
              <div className="max-w-[76px] opacity-100 ml-1 sm:max-w-0 sm:opacity-0 sm:overflow-hidden sm:group-hover/slot:max-w-[54px] sm:group-hover/slot:opacity-100 sm:group-hover/slot:ml-1.5 flex items-center gap-0.5 transition-all duration-150 shrink-0 [&_button]:h-8 [&_button]:w-8 sm:[&_button]:h-6 sm:[&_button]:w-6">
                <IconButton label={isSlotLocked ? "Unlock slot" : "Lock slot"} onClick={onToggleLock}>
                  {isSlotLocked ? <Lock className="h-3 w-3" /> : <Unlock className="h-3 w-3" />}
                </IconButton>
                <IconButton label="Clear slot" onClick={onClear} disabled={isSlotLocked}>
                  <X className="h-3 w-3" />
                </IconButton>
              </div>
            </div>
          </div>
        ) : (
          <div className="flex items-center justify-between w-full text-xs text-slate-500">
            <span className="text-[11px] font-medium">+ Empty Slot</span>
            <span className="text-[10px] text-slate-600">Select reserve or drop</span>
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      id={cardId}
      title={slot.member?.hasUltimate ? `${slot.member.ign} — Ultimate Skill Unlocked` : undefined}
      className={cx(
        "overflow-hidden border bg-slate-900/55 transition",
        compact ? "min-h-[70px] p-1.5" : "min-h-[106px] p-2",
        compact && slot.member && classStyles[slot.member.mainClass],
        isLeader && "ring-1 ring-amber-400/50 border-amber-400/40 shadow-[0_0_12px_rgba(251,191,36,0.15)]",
        slot.member?.hasUltimate &&
          !highlighted &&
          !isDragging &&
          !isDropTarget &&
          !focused &&
          "border-l-[4px] border-l-amber-400 border-t-amber-500/30 border-r-amber-500/30 border-b-amber-500/30 shadow-[inset_3px_0_10px_rgba(251,191,36,0.12)]",
        attendanceStatus === "Absent" &&
          !highlighted &&
          !isDragging &&
          !isDropTarget &&
          !focused &&
          "border-rose-500/60 bg-rose-950/20 shadow-[inset_0_0_12px_rgba(244,63,94,0.18)]",
        highlighted &&
          "border-blue-200 bg-blue-500/10 ring-2 ring-blue-300/70 shadow-[0_0_0_1px_rgba(96,165,250,0.58),0_0_30px_rgba(0,168,255,0.42)]",
        isDragging && "scale-[0.985] border-blue-300/70 bg-blue-500/10 shadow-[0_0_24px_rgba(0,168,255,0.35)]",
        isDropTarget && "border-blue-200 bg-blue-400/12 ring-2 ring-blue-300/70 shadow-[0_0_0_1px_rgba(96,165,250,0.6),0_0_32px_rgba(0,168,255,0.45)]",
        focused
          ? "border-ether-300"
          : !slot.member?.hasUltimate && attendanceStatus !== "Absent" && !isLeader
            ? "border-slate-800"
            : "",
        isSlotLocked && "bg-relic-700/10"
      )}
      onClick={onFocus}
      onDragOver={(event) => {
        event.preventDefault();
        onDragEnter();
      }}
      onDragEnter={onDragEnter}
      onDrop={() => {
        if (isSlotLocked) return;
        onDrop();
      }}
    >
      {slot.member ? (
        <div
          draggable={!isSlotLocked}
          onDragStart={onDragStart}
          onDragEnd={onDragEnd}
          className={cx(
            "min-w-0 cursor-grab active:cursor-grabbing",
            isDragging && "rounded border border-blue-300/60 bg-slate-900 shadow-[0_0_20px_rgba(0,168,255,0.3)]"
          )}
        >
          <div className="flex items-center justify-between gap-1.5 mb-1.5">
            <div className="min-w-0">
              <div className="flex items-center gap-1 min-w-0">
                {isLeader ? (
                  <span title="Raid / Party Leader" className="inline-flex shrink-0">
                    <Crown className="h-3.5 w-3.5 text-amber-400 fill-amber-400/30 drop-shadow-[0_0_4px_rgba(251,191,36,0.6)]" />
                  </span>
                ) : null}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (slot.member) onOpenMemberDetail?.(slot.member);
                  }}
                  className="text-left font-semibold truncate hover:underline cursor-pointer group"
                  title={slot.member?.ign ? `View stats for ${slot.member.ign}` : undefined}
                >
                  <MemberName member={slot.member} iconSize="w-5 h-5" className="group-hover:text-blue-300 transition-colors" />
                </button>
                {attendanceStatus === "Absent" ? (
                  <span
                    title={attendanceNote ? `Absent: ${attendanceNote}` : "Absent"}
                    className="shrink-0 rounded border border-rose-500/50 bg-rose-500/20 px-1 py-0.5 text-[9px] font-bold text-rose-300 select-none leading-none"
                  >
                    A
                  </span>
                ) : attendanceStatus === "Undecided" ? (
                  <span
                    title="Attendance undecided / unconfirmed"
                    className="shrink-0 rounded border border-amber-500/40 bg-amber-500/15 px-1 py-0.5 text-[9px] font-semibold text-amber-300 select-none leading-none"
                  >
                    ?
                  </span>
                ) : null}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <IconButton label={isSlotLocked ? "Unlock slot" : "Lock slot"} onClick={onToggleLock}>
                {isSlotLocked ? <Lock className="h-3.5 w-3.5 text-amber-400" /> : <Unlock className="h-3.5 w-3.5 text-slate-400 hover:text-slate-200" />}
              </IconButton>
              <IconButton label="Clear slot" onClick={onClear} disabled={isSlotLocked}>
                <X className="h-3.5 w-3.5 text-slate-400 hover:text-rose-300" />
              </IconButton>
            </div>
          </div>
          <span
            title={resolvedBuild}
            className={cx(
              "inline-flex items-center rounded px-2 py-0.5 text-xs font-semibold ring-1 max-w-full truncate",
              classStyles[slot.member.mainClass]
            )}
          >
            <span className="truncate">{resolvedBuild}</span>
          </span>
        </div>
      ) : compact ? null : (
        <div className="mb-1.5 flex h-7 items-center justify-between border border-dashed border-slate-700/80 px-2 text-xs text-slate-500 rounded">
          <span className="text-[11px] font-medium text-slate-400">+ Empty Slot</span>
          <div className="flex shrink-0 items-center gap-1">
            <IconButton label={isSlotLocked ? "Unlock slot" : "Lock slot"} onClick={onToggleLock}>
              {isSlotLocked ? <Lock className="h-3.5 w-3.5 text-amber-400" /> : <Unlock className="h-3.5 w-3.5 text-slate-400 hover:text-slate-200" />}
            </IconButton>
          </div>
        </div>
      )}
      <select
        id={`roster-slot-select-${slot.id}`}
        name={`rosterSlot_${slot.id}`}
        aria-label="Assign member"
        value={slot.member?.id ?? ""}
        onChange={(event) => onAssign(event.target.value)}
        disabled={isSlotLocked}
        className={cx(
          "w-full min-w-0 border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-100 disabled:opacity-45",
          compact ? "mt-1" : "mt-2"
        )}
      >
        <option value="">Select member</option>
        {groupedMembers.map((group) => (
          <optgroup key={group.className} label={formatClassLabel(group.className)}>
            {group.members.map((member) => (
              <option key={member.id} value={member.id} style={{ color: classNameTextHex[member.mainClass] }}>
                {member.ign} - {recommendationByMemberId.get(member.id) ?? "Sub"}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
    </div>
  );
}
