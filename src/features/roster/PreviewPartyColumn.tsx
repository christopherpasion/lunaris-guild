"use client";

import React from "react";
import { Crown } from "lucide-react";
import type { Member, RosterSlot } from "@/src/types";
import {
  cx,
  ClassIcon,
  classNameTextStyles,
  classStyles,
  resolveMemberBuild
} from "@/src/features/shared/class-styles";

export function getPreviewCellClass(member?: Member) {
  if (!member) return "bg-slate-950/80 text-slate-600";
  switch (member.mainClass) {
    case "Lord Knight":
      return "bg-rose-950/35 hover:bg-rose-950/55";
    case "Paladin":
      return "bg-red-950/35 hover:bg-red-950/55";
    case "High Wizard":
      return "bg-sky-950/35 hover:bg-sky-950/55";
    case "Professor":
      return "bg-indigo-950/35 hover:bg-indigo-950/55";
    case "Druid":
      return "bg-cyan-950/35 hover:bg-cyan-950/55";
    case "Sniper":
      return "bg-amber-950/35 hover:bg-amber-950/55";
    case "Bard":
      return "bg-yellow-950/40 hover:bg-yellow-950/60";
    case "Dancer":
      return "bg-amber-950/50 hover:bg-amber-950/70";
    case "High Priest":
      return "bg-emerald-950/35 hover:bg-emerald-950/55";
    case "Champion":
      return "bg-lime-950/35 hover:bg-lime-950/55";
    case "Assassin X":
      return "bg-purple-950/35 hover:bg-purple-950/55";
    case "Stalker":
      return "bg-slate-900/70 hover:bg-slate-900/90";
    case "Whitesmith":
      return "bg-orange-950/40 hover:bg-orange-950/60";
    case "Creator":
      return "bg-orange-900/40 hover:bg-orange-900/60";
    case "Rebel":
      return "bg-[#2d1205]/60 hover:bg-[#3e1a06]/80";
    default:
      return "bg-slate-900/60";
  }
}

export interface PreviewPartyColumnProps {
  party?: { slots: RosterSlot[] };
  partyLeaderId?: string;
  raidLeaderId?: string;
  borderClass: string;
  rowBorderClass: string;
}

export function PreviewPartyColumn({
  party,
  partyLeaderId,
  raidLeaderId,
  borderClass,
  rowBorderClass
}: PreviewPartyColumnProps) {
  return (
    <div className={borderClass}>
      {Array.from({ length: 5 }).map((_, rowIndex) => {
        const slot = party?.slots[rowIndex];
        const member = slot?.member;
        const isLeader = Boolean(
          member && (
            (raidLeaderId && (member.id === raidLeaderId || member.ign.toLowerCase().trim() === raidLeaderId.toLowerCase().trim())) ||
            (partyLeaderId && (member.id === partyLeaderId || member.ign.toLowerCase().trim() === partyLeaderId.toLowerCase().trim()))
          )
        );
        const resolvedBuild = resolveMemberBuild(member);

        return (
          <div
            key={`${party ? party.slots[rowIndex]?.id ?? `empty-${rowIndex}` : `empty-${rowIndex}`}`}
            className={cx(
              "flex h-8 items-center justify-between border-b px-2 text-[11px]",
              "overflow-hidden whitespace-nowrap transition-colors",
              rowBorderClass,
              isLeader
                ? "bg-amber-500/15 border-amber-400/40 shadow-[inset_0_0_10px_rgba(245,158,11,0.15)]"
                : member
                  ? getPreviewCellClass(member)
                  : "bg-slate-950/80 text-slate-600"
            )}
          >
            {member ? (
              <div className="flex items-center gap-1.5 min-w-0 w-full justify-between">
                <div className="flex items-center gap-1.5 min-w-0 truncate">
                  {isLeader ? (
                    <span title="Raid / Party Leader" className="inline-flex shrink-0">
                      <Crown className="h-3.5 w-3.5 text-amber-400 fill-amber-400/30 drop-shadow-[0_0_4px_rgba(251,191,36,0.6)]" />
                    </span>
                  ) : null}
                  <ClassIcon className={member.mainClass} size="w-4 h-4" />
                  <span className={cx("truncate font-semibold", classNameTextStyles[member.mainClass])}>
                    {member.ign}
                  </span>
                </div>
                <span
                  title={resolvedBuild}
                  className={cx(
                    "shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold uppercase ring-1 max-w-[85px] sm:max-w-[110px] truncate text-center",
                    classStyles[member.mainClass]
                  )}
                >
                  {resolvedBuild}
                </span>
              </div>
            ) : (
              <span className="text-slate-600 text-[10px] italic">— Empty —</span>
            )}
          </div>
        );
      })}
    </div>
  );
}
