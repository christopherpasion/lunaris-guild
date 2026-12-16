"use client";

import React from "react";
import type { ClassName, Member, RoleName, WarMode } from "@/src/types";

export const legacyNamespace = "lunaris";

export const attendanceStorageKey = "lunaris.attendance.records.v2";
export const attendanceSavedAtStorageKey = "lunaris.attendance.saved_at.v2";
export const membersStorageKey = "lunaris.members.v3";
export const membersSavedAtStorageKey = "lunaris.members.saved_at.v3";
export const eventsStorageKey = "lunaris.events.v1";
export const eventsSavedAtStorageKey = "lunaris.events.saved_at.v1";
export const rosterLockStorageKey = "lunaris.roster.locked.v4";
export const rosterSnapshotStorageKey = "lunaris.roster.snapshot.v4";

export {
  CANONICAL_CLASS_NAMES,
  legacyClassNames,
  normalizeSavedClassName,
  getClassBuildType,
  getClassBuildOptions,
  getClassRole,
  sanitizeBuildForClass,
  resolveMemberBuild,
  formatShortBuildLabel
} from "@/src/lib/class-names";

export function getNextMatchDate(mode: WarMode, refDate: Date = new Date()): Date {
  const mDate = getManilaDate(refDate);
  const day = mDate.getDay(); // 0 = Sun, 1 = Mon, 2 = Tue, 3 = Wed, 4 = Thu, 5 = Fri, 6 = Sat
  const currentMinutes = mDate.getHours() * 60 + mDate.getMinutes();
  const matchCutoffMinutes = 23 * 60; // 23:00

  const targetDate = new Date(mDate);
  if (mode === "WOE") {
    let daysToAdd = (7 - day) % 7;
    if (day === 0 && currentMinutes >= matchCutoffMinutes) {
      daysToAdd = 7;
    }
    targetDate.setDate(targetDate.getDate() + daysToAdd);
    targetDate.setHours(20, 55, 0, 0);
    return targetDate;
  } else {
    let daysToAdd = 0;
    if (day === 0) daysToAdd = 2;
    else if (day === 1) daysToAdd = 1;
    else if (day === 2) {
      daysToAdd = currentMinutes >= matchCutoffMinutes ? 2 : 0;
    } else if (day === 3) daysToAdd = 1;
    else if (day === 4) {
      daysToAdd = currentMinutes >= matchCutoffMinutes ? 5 : 0;
    } else if (day === 5) daysToAdd = 4;
    else if (day === 6) daysToAdd = 3;

    targetDate.setDate(targetDate.getDate() + daysToAdd);
    targetDate.setHours(20, 55, 0, 0);
    return targetDate;
  }
}

export function formatRosterRoleLabel(role?: RoleName | string): string {
  if (!role) return "ALL-ROUNDER";
  if (role === "All-Rounder") return "ALL-ROUNDER";
  return role.toUpperCase();
}

export function getStoredValue(key: string): string | null {
  if (typeof window === "undefined") return null;
  try {
    const currentValue = window.localStorage.getItem(key);
    if (currentValue !== null) return currentValue;

    const legacyKey = key.replace("lunaris", legacyNamespace);
    const legacyValue = window.localStorage.getItem(legacyKey);
    if (legacyValue !== null) {
      try {
        window.localStorage.setItem(key, legacyValue);
      } catch {
        // Ignore persistence errors for legacy migration
      }
    }
    return legacyValue;
  } catch {
    return null;
  }
}

export function setStoredValue(key: string, value: string): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Gracefully handle quota exceeded or storage disabled in private browsing
  }
}

export function removeStoredValue(key: string): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(key);
  } catch {
    // Gracefully handle storage disabled in private browsing
  }
}

export function formatEventDropdownLabel(event: { startsAt: string; name?: string; type: string }): string {
  const date = new Date(event.startsAt);
  const isValidDate = !isNaN(date.getTime());
  const day = isValidDate ? String(date.getDate()).padStart(2, "0") : "";
  const month = isValidDate ? date.toLocaleDateString("en-US", { month: "short" }).toUpperCase() : "";
  const shortYear = isValidDate ? `'${String(date.getFullYear()).slice(-2)}` : "";
  const dateStr = isValidDate ? `${day} ${month} ${shortYear}` : event.startsAt;
  const dayName = isValidDate ? date.toLocaleDateString("en-US", { weekday: "short" }) : "";
  const cleanName = (event.name || "")
    .replace(/\s*\(\d{4}-\d{2}-\d{2}\)/g, "")
    .replace(/^\d{4}-\d{2}-\d{2}\s+[A-Za-z]+\s*-\s*/, "")
    .trim();
  const now = Date.now();
  const eventTime = date.getTime();
  const isLive = isValidDate && eventTime >= now - 4 * 3600 * 1000 && eventTime <= now + 2 * 3600 * 1000;
  const isNext = isValidDate && eventTime > now + 2 * 3600 * 1000 && eventTime <= now + 7 * 24 * 3600 * 1000;
  const badge = isLive ? " [LIVE]" : isNext ? " [NEXT]" : "";
  return `${dateStr}${dayName ? ` (${dayName})` : ""} · ${cleanName || event.type}${badge}`;
}

export function formatEventDate(startsAt: string): string {
  const date = new Date(startsAt);
  if (isNaN(date.getTime())) return startsAt;
  const day = String(date.getDate()).padStart(2, "0");
  const month = date.toLocaleDateString("en-US", { month: "short" }).toUpperCase();
  const year = date.getFullYear();
  return `${day} ${month} ${year}`;
}

export function toDateTimeLocalString(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const y = date.getFullYear();
  const m = pad(date.getMonth() + 1);
  const d = pad(date.getDate());
  const h = pad(date.getHours());
  const min = pad(date.getMinutes());
  return `${y}-${m}-${d}T${h}:${min}`;
}

export function buildEventTitle(type: string, startsAt: string, opponent?: string): string {
  if (type === "Guild League") {
    const versus = (opponent ?? "").trim();
    return `LUNARIS VS ${versus || "TBD"}`;
  }
  return type;
}

export function getManilaDate(date: Date = new Date()): Date {
  const utc = date.getTime() + date.getTimezoneOffset() * 60000;
  return new Date(utc + 8 * 3600000);
}

export function getDefaultActiveWarMode(refDate: Date = new Date()): WarMode {
  const mDate = getManilaDate(refDate);
  const day = mDate.getDay();
  const hours = mDate.getHours();

  if (day === 0) return "WOE";
  if (day === 1 && hours < 4) return "WOE";
  return "GL";
}

export const gradeStyles: Record<string, string> = {
  S: "text-relic-300",
  A: "text-emerald-300",
  B: "text-ether-300",
  C: "text-amber-300",
  "Needs Improvement": "text-rose-300"
};

export const memberStatusOptions: Member["status"][] = ["Active", "Inactive", "Retired"];

export const CLASS_DISTRIBUTION_ORDER: ClassName[] = [
  "Lord Knight",
  "Paladin",
  "High Wizard",
  "Professor",
  "Druid",
  "High Priest",
  "Champion",
  "Whitesmith",
  "Creator",
  "Sniper",
  "Bard",
  "Dancer",
  "Assassin X",
  "Stalker",
  "Rebel"
];

export const classStyles: Record<ClassName, string> = {
  "Lord Knight": "bg-rose-950/40 text-rose-200 ring-rose-500/40",
  Paladin: "bg-red-950/40 text-red-200 ring-amber-400/50",
  "High Wizard": "bg-sky-950/40 text-sky-200 ring-sky-400/40",
  Professor: "bg-indigo-950/40 text-indigo-200 ring-indigo-400/40",
  Druid: "bg-cyan-950/40 text-cyan-200 ring-cyan-400/40",
  Sniper: "bg-amber-950/40 text-amber-200 ring-amber-500/40",
  Bard: "bg-yellow-950/40 text-yellow-200 ring-yellow-400/40",
  Dancer: "bg-amber-950/50 text-amber-200 ring-amber-400/40",
  "High Priest": "bg-emerald-950/40 text-emerald-200 ring-emerald-400/40",
  Champion: "bg-lime-950/40 text-lime-200 ring-lime-400/40",
  "Assassin X": "bg-purple-950/40 text-purple-200 ring-purple-400/40",
  Stalker: "bg-slate-900/70 text-slate-200 ring-slate-400/40",
  Whitesmith: "bg-orange-950/40 text-orange-200 ring-orange-500/40",
  Creator: "bg-orange-900/40 text-orange-200 ring-orange-400/50",
  Rebel: "bg-[#2d1205]/60 text-amber-200 ring-[#78350f]/60"
};

export const classNameTextStyles: Record<ClassName, string> = {
  "Lord Knight": "text-rose-400",
  Paladin: "text-red-300",
  "High Wizard": "text-sky-300",
  Professor: "text-indigo-300",
  Druid: "text-cyan-300",
  Sniper: "text-amber-400",
  Bard: "text-yellow-300",
  Dancer: "text-amber-300",
  "High Priest": "text-emerald-300",
  Champion: "text-lime-300",
  "Assassin X": "text-purple-300",
  Stalker: "text-slate-300",
  Whitesmith: "text-orange-400",
  Creator: "text-orange-300",
  Rebel: "text-[#d97706]"
};

export const classNameTextHex: Record<ClassName, string> = {
  "Lord Knight": "#fb7185",
  Paladin: "#fca5a5",
  "High Wizard": "#38bdf8",
  Professor: "#818cf8",
  Druid: "#06b6d4",
  Sniper: "#f59e0b",
  Bard: "#eab308",
  Dancer: "#f59e0b",
  "High Priest": "#34d399",
  Champion: "#a3e635",
  "Assassin X": "#a855f7",
  Stalker: "#94a3b8",
  Whitesmith: "#ea580c",
  Creator: "#f97316",
  Rebel: "#b45309"
};

export const CLASS_ICON_URLS: Record<ClassName, string> = {
  "Lord Knight": "https://cdn.discordapp.com/emojis/1556167006279962695.png",
  Paladin: "https://cdn.discordapp.com/emojis/1556167007815204935.png",
  "High Wizard": "https://cdn.discordapp.com/emojis/1556167010222739477.png",
  Professor: "https://cdn.discordapp.com/emojis/1558548705374634045.png",
  Druid: "https://cdn.discordapp.com/emojis/1556167012097589340.png",
  "High Priest": "https://cdn.discordapp.com/emojis/1556167014488346634.png",
  Champion: "https://cdn.discordapp.com/emojis/1556167016803733525.png",
  Whitesmith: "https://cdn.discordapp.com/emojis/1556167020431675403.png",
  Creator: "https://cdn.discordapp.com/emojis/1556167022558187522.png",
  Sniper: "https://cdn.discordapp.com/emojis/1556167024848412672.png",
  Bard: "https://cdn.discordapp.com/emojis/1556167026752618496.png",
  Dancer: "https://cdn.discordapp.com/emojis/1556167029814202388.png",
  "Assassin X": "https://cdn.discordapp.com/emojis/1556167031756165152.png",
  Stalker: "https://cdn.discordapp.com/emojis/1558548709657022575.png",
  Rebel: "https://cdn.discordapp.com/emojis/1556167033706774641.png"
};

export const classBarStyles: Record<ClassName, string> = {
  "Lord Knight": "bg-rose-500",
  Paladin: "bg-red-400",
  "High Wizard": "bg-sky-400",
  Professor: "bg-indigo-400",
  Druid: "bg-cyan-400",
  Sniper: "bg-amber-500",
  Bard: "bg-yellow-400",
  Dancer: "bg-amber-400",
  "High Priest": "bg-emerald-400",
  Champion: "bg-lime-400",
  "Assassin X": "bg-purple-400",
  Stalker: "bg-slate-400",
  Whitesmith: "bg-orange-600",
  Creator: "bg-orange-500",
  Rebel: "bg-[#78350f]"
};

export const classIconPrefix: Record<ClassName, string> = {
  "Lord Knight": "K",
  Paladin: "P",
  "High Wizard": "W",
  Professor: "F",
  Druid: "D",
  Sniper: "H",
  Bard: "B",
  Dancer: "D",
  "High Priest": "P",
  Champion: "C",
  "Assassin X": "A",
  Stalker: "S",
  Whitesmith: "B",
  Creator: "C",
  Rebel: "R"
};

export function cx(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(" ");
}

export function formatClassLabel(className: ClassName): string {
  return `${classIconPrefix[className] ?? "•"} ${className}`;
}

export function BrandCrest() {
  return (
    <div className="h-8 w-8 sm:h-10 sm:w-10 flex items-center justify-center shrink-0" aria-hidden="true">
      <img
        src="/lunaris-logo-transparent.png"
        alt="LUNARIS guild logo"
        className="h-8 w-8 sm:h-10 sm:w-10 object-contain drop-shadow-[0_0_10px_rgba(234,179,8,0.35)] select-none"
      />
    </div>
  );
}

export function ClassIcon({
  className: cls,
  size = "w-4 h-4",
  alt
}: {
  className: ClassName;
  size?: string;
  alt?: string;
}) {
  const url = CLASS_ICON_URLS[cls];
  if (!url) return null;
  return (
    <img
      src={url}
      alt={alt || cls}
      width={16}
      height={16}
      className={cx(size, "rounded-full shrink-0 object-contain inline-block align-middle select-none")}
      loading="lazy"
      onError={(e) => {
        (e.target as HTMLElement).style.display = "none";
      }}
    />
  );
}

export function ClassBadge({
  className,
  size = "text-xs",
  iconSize = "w-3.5 h-3.5"
}: {
  className: ClassName;
  size?: string;
  iconSize?: string;
}) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 rounded px-2 py-1 font-medium ring-1 whitespace-nowrap", size, classStyles[className])}>
      <ClassIcon className={className} size={iconSize} />
      <span>{className}</span>
    </span>
  );
}

export function MemberName({
  member,
  className,
  showIcon = true,
  iconSize = "w-4 h-4",
  showPrevious = false
}: {
  member: Pick<Member, "ign" | "mainClass"> & { hasUltimate?: boolean; previousIgns?: string[] };
  className?: string;
  showIcon?: boolean;
  iconSize?: string;
  showPrevious?: boolean;
}) {
  const hasPrev = Boolean(showPrevious && member.previousIgns && member.previousIgns.length > 0);
  return (
    <span className={cx("inline-flex items-center gap-1.5 font-semibold truncate min-w-0 align-middle", classNameTextStyles[member.mainClass], className)}>
      {showIcon && member.mainClass ? <ClassIcon className={member.mainClass} size={iconSize} /> : null}
      <span className={hasPrev ? "shrink-0" : "truncate"}>{member.ign}</span>
      {hasPrev ? (
        <span
          className="text-[10px] font-normal text-amber-300/80 bg-amber-500/10 px-1 py-0.5 rounded border border-amber-500/20 truncate max-w-[130px] sm:max-w-[200px]"
          title={`Formerly: ${member.previousIgns!.join(", ")}`}
        >
          (prev: {member.previousIgns!.join(", ")})
        </span>
      ) : null}
    </span>
  );
}

export function StatPill({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-0 border border-relic-500/35 bg-[#030816]/78 px-2.5 py-1.5 sm:px-3 sm:py-2 shadow-[inset_0_1px_0_rgba(232,189,103,0.12),0_0_24px_rgba(37,99,235,0.14)]">
      <div className="text-[10px] sm:text-[11px] uppercase tracking-wider text-relic-300/80 truncate">{label}</div>
      <div className="mt-0.5 truncate text-base sm:text-lg font-semibold text-slate-100">{value}</div>
    </div>
  );
}

export function IconButton({
  label,
  children,
  onClick,
  disabled
}: {
  label: string;
  children: React.ReactNode;
  onClick?: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className="inline-flex h-8 w-8 sm:h-7 sm:w-7 items-center justify-center border border-blue-400/30 bg-[#030816] text-slate-300 transition hover:border-ether-300 hover:text-ether-300 hover:shadow-[0_0_18px_rgba(0,168,255,0.18)] active:scale-95 disabled:cursor-not-allowed disabled:opacity-40"
      type="button"
    >
      {children}
    </button>
  );
}

export function PrimaryButton({
  children,
  onClick,
  className
}: {
  children: React.ReactNode;
  onClick?: () => void;
  className?: string;
}) {
  return (
    <button
      onClick={onClick}
      className={cx(
        "inline-flex items-center gap-2 border border-relic-300/70 bg-gradient-to-r from-blue-950 via-blue-700 to-blue-500 px-3 py-2 text-sm font-semibold text-white shadow-[0_0_28px_rgba(37,99,235,0.3)] transition hover:border-relic-300 hover:shadow-[0_0_34px_rgba(0,168,255,0.34)]",
        className
      )}
      type="button"
    >
      {children}
    </button>
  );
}
