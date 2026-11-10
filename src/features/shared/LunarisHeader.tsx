"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  BarChart3,
  CalendarDays,
  ChevronDown,
  Coins,
  Gauge,
  LogOut,
  ScrollText,
  Shield,
  Swords,
  Users
} from "lucide-react";
import type { Member } from "@/src/types";
import type { AuthUser } from "@/src/lib/auth";
import { BrandCrest, cx } from "@/src/features/shared/class-styles";
import { ThemeToggle } from "@/src/features/shared/ThemeToggle";

export type ViewKey =
  | "dashboard"
  | "members"
  | "benchmarks"
  | "attendance"
  | "roster"
  | "auction"
  | "cz"
  | "logs"
  | "roles";

export interface ViewMeta {
  key: ViewKey;
  label: string;
  icon: typeof BarChart3;
}

export const views: ViewMeta[] = [
  { key: "dashboard", label: "Dashboard", icon: BarChart3 },
  { key: "members", label: "Members", icon: Users },
  { key: "benchmarks", label: "Benchmarks", icon: Gauge },
  { key: "attendance", label: "Attendance", icon: CalendarDays },
  { key: "roster", label: "Roster", icon: Swords },
  { key: "auction", label: "Auction", icon: Coins },
  { key: "cz", label: "Calamity Zone", icon: Swords },
  { key: "logs", label: "Logs", icon: ScrollText },
  { key: "roles", label: "Admins", icon: Shield }
];

export interface LunarisHeaderProps {
  activeView: ViewKey;
  onViewChange: (view: ViewKey) => void;
  authUser?: AuthUser | null;
  onSignOut?: () => void;
  onViewAsMember?: (ign: string) => void;
  guildMembers?: Member[];
}

function SimpleMemberFilter({
  members,
  onSelect,
  id,
  isMobile
}: {
  members: Member[];
  onSelect: (ign: string) => void;
  id?: string;
  isMobile?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const activeMembers = React.useMemo(() => {
    return members
      .filter((m) => m.status === "Active")
      .sort((a, b) => a.ign.localeCompare(b.ign));
  }, [members]);

  const filtered = React.useMemo(() => {
    const q = query.toLowerCase().trim();
    if (!q) return activeMembers;
    return activeMembers.filter((m) => m.ign.toLowerCase().includes(q));
  }, [activeMembers, query]);

  return (
    <div ref={containerRef} className={cx("relative", isMobile ? "w-full" : "inline-block")}>
      <input
        id={id}
        name={id}
        type="text"
        autoComplete="off"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setIsOpen(true);
        }}
        onFocus={() => setIsOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && filtered.length > 0) {
            e.preventDefault();
            onSelect(filtered[0].ign);
            setQuery("");
            setIsOpen(false);
          } else if (e.key === "Escape") {
            setIsOpen(false);
          }
        }}
        placeholder="Select Member..."
        aria-label={isMobile ? "View portal as member (mobile)" : "View portal as member"}
        className={cx(
          "bg-[#0b1329] border border-blue-500/30 text-xs text-blue-200 px-2 py-1 rounded hover:border-blue-400 focus:outline-none focus:border-blue-400",
          isMobile ? "w-full py-1.5" : "w-32 2xl:w-44"
        )}
      />
      <div
        className={cx(
          "absolute mt-1 max-h-56 overflow-y-auto bg-[#0b1329] border border-blue-500/40 rounded shadow-2xl z-50 py-1",
          isMobile ? "left-0 right-0 w-full" : "right-0 w-52",
          !isOpen && "hidden"
        )}
      >
        {filtered.length === 0 ? (
          <div className="px-2.5 py-1.5 text-[11px] text-slate-500">No member found</div>
        ) : (
          filtered.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => {
                onSelect(m.ign);
                setQuery("");
                setIsOpen(false);
              }}
              className="w-full text-left px-2.5 py-1 text-xs text-slate-300 hover:bg-blue-600/20 hover:text-white transition-colors flex items-center justify-between"
            >
              <span>{m.ign} ({m.mainClass})</span>
            </button>
          ))
        )}
      </div>
    </div>
  );
}

export function LunarisHeader({
  activeView,
  onViewChange,
  authUser,
  onSignOut,
  onViewAsMember,
  guildMembers = []
}: LunarisHeaderProps) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [menuStyle, setMenuStyle] = useState<React.CSSProperties>({});

  useEffect(() => {
    setMounted(true);
  }, []);

  const updateMenuPosition = useCallback(() => {
    if (!triggerRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    const rightOffset = Math.max(12, Math.min(vw - 220, vw - rect.right));
    const spaceBelow = vh - rect.bottom - 12;
    const spaceAbove = rect.top - 12;
    const openDownwards = spaceBelow >= 240 || spaceBelow >= spaceAbove;

    if (openDownwards) {
      setMenuStyle({
        position: "fixed",
        top: Math.round(rect.bottom + 4),
        right: Math.round(rightOffset),
        maxHeight: Math.max(160, Math.floor(spaceBelow)),
        zIndex: 60,
      });
    } else {
      setMenuStyle({
        position: "fixed",
        bottom: Math.round(vh - rect.top + 4),
        right: Math.round(rightOffset),
        maxHeight: Math.max(160, Math.floor(spaceAbove)),
        zIndex: 60,
      });
    }
  }, []);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    updateMenuPosition();

    const handleUpdate = () => updateMenuPosition();
    window.addEventListener("resize", handleUpdate);
    window.addEventListener("scroll", handleUpdate, true);

    return () => {
      window.removeEventListener("resize", handleUpdate);
      window.removeEventListener("scroll", handleUpdate, true);
    };
  }, [mobileMenuOpen, updateMenuPosition]);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMobileMenuOpen(false);
        triggerRef.current?.focus();
        return;
      }

      if (!menuRef.current) return;
      const buttons = Array.from(
        menuRef.current.querySelectorAll<HTMLButtonElement>("button[role='menuitem']")
      );
      if (buttons.length === 0) return;

      const currentIndex = buttons.findIndex((b) => b === document.activeElement);

      if (e.key === "ArrowDown") {
        e.preventDefault();
        const nextIndex = currentIndex < buttons.length - 1 ? currentIndex + 1 : 0;
        buttons[nextIndex]?.focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        const prevIndex = currentIndex > 0 ? currentIndex - 1 : buttons.length - 1;
        buttons[prevIndex]?.focus();
      } else if (e.key === "Home") {
        e.preventDefault();
        buttons[0]?.focus();
      } else if (e.key === "End") {
        e.preventDefault();
        buttons[buttons.length - 1]?.focus();
      } else if (e.key === "Tab") {
        setMobileMenuOpen(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [mobileMenuOpen]);

  const visibleViews = views.filter((view) => {
    if (view.key === "roles") return Boolean(authUser?.role === "superadmin" || authUser?.canManageAdmins);
    if (view.key === "logs") return authUser?.role === "admin" || authUser?.role === "superadmin";
    return true;
  });
  const activeViewMeta = views.find((view) => view.key === activeView) ?? views[0];

  return (
    <header className="sticky top-0 z-40 border-b border-relic-500/40 bg-[#030816] shadow-[0_12px_44px_rgba(0,20,70,0.68)]">
      <div className="flex min-h-14 sm:min-h-16 items-center justify-between gap-1.5 sm:gap-3 xl:gap-2 2xl:gap-4 px-2.5 sm:px-4 xl:px-3 2xl:px-6">
        <button
          type="button"
          onClick={() => {
            onViewChange("dashboard");
            setMobileMenuOpen(false);
          }}
          title="Go to Dashboard"
          className="flex shrink-0 items-center gap-1.5 sm:gap-2.5 2xl:gap-3 text-left cursor-pointer hover:opacity-90 transition focus:outline-none"
        >
          <BrandCrest />
          <div className="min-w-0">
            <h1 className="brand-title text-xs sm:text-base xl:text-sm 2xl:text-lg font-semibold whitespace-nowrap">
              <span className="hidden sm:inline">LUNARIS Guild Portal</span>
              <span className="sm:hidden">LUNARIS</span>
            </h1>
            <p className="truncate text-[11px] sm:text-xs text-blue-100/62 hidden sm:block xl:hidden 2xl:block">
              Members, raids and attendance
            </p>
          </div>
        </button>
        <nav className="hidden items-center gap-0.5 2xl:gap-1 xl:flex min-w-0 shrink">
          {visibleViews.map((view) => {
            return (
              <button
                key={view.key}
                onClick={() => onViewChange(view.key)}
                className={cx(
                  "inline-flex items-center gap-1.5 2xl:gap-2 border px-2 py-1.5 text-xs 2xl:px-3 2xl:py-2 2xl:text-sm font-heading font-medium tracking-wide whitespace-nowrap transition",
                  activeView === view.key
                    ? "border-relic-500/55 bg-blue-500/20 text-blue-100 shadow-[0_0_22px_rgba(37,99,235,0.3)]"
                    : "border-transparent text-slate-400 hover:border-blue-400/35 hover:text-blue-100"
                )}
                type="button"
              >
                {view.label}
              </button>
            );
          })}
        </nav>

        {/* Right Side: Admin Tools, Member Switcher, Theme Toggle, User Pill, Sign Out */}
        <div className="flex items-center gap-1.5 sm:gap-2 2xl:gap-3 min-w-0 shrink-0">
          {authUser && (authUser.role === "admin" || authUser.role === "superadmin" || authUser.canManageAdmins) && onViewAsMember ? (
            <div className="hidden xl:flex items-center gap-1.5 border-r border-blue-500/20 pr-2 2xl:pr-3">
              <label htmlFor="admin-view-as-select" className="hidden 2xl:inline text-[10px] uppercase font-mono tracking-wider text-slate-400 whitespace-nowrap">View as:</label>
              <SimpleMemberFilter
                id="admin-view-as-select"
                members={guildMembers}
                onSelect={onViewAsMember}
              />
            </div>
          ) : null}

          <ThemeToggle />

          {authUser ? (
            <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
              <div className="hidden sm:flex flex-col items-end text-right">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-semibold text-white tracking-wide">{authUser.ign}</span>
                  <span
                    className={cx(
                      "text-[9px] font-mono uppercase px-1.5 py-0.5 rounded border font-semibold",
                      authUser.role === "superadmin"
                        ? "bg-purple-500/15 border-purple-400/40 text-purple-300"
                        : authUser.role === "admin"
                        ? "bg-amber-500/15 border-amber-500/40 text-amber-300"
                        : "bg-blue-500/15 border-blue-500/40 text-blue-300"
                    )}
                  >
                    {authUser.role === "superadmin" ? "SuperAdmin" : authUser.role}
                  </span>
                </div>
                <span className="text-[10px] text-slate-400 font-mono">@{authUser.discordName}</span>
              </div>
              {onSignOut ? (
                <button
                  type="button"
                  onClick={onSignOut}
                  className="inline-flex items-center gap-1.5 p-1.5 sm:px-2.5 sm:py-1 text-[11px] sm:text-xs border border-rose-500/30 bg-rose-950/20 text-rose-300 hover:bg-rose-900/40 hover:text-white transition rounded whitespace-nowrap"
                  title="Sign Out"
                  aria-label="Sign Out"
                >
                  <LogOut className="h-3.5 w-3.5 shrink-0" />
                  <span className="hidden sm:inline">Sign Out</span>
                </button>
              ) : null}
            </div>
          ) : null}

          <div className="relative xl:hidden min-w-0">
            <button
              ref={triggerRef}
              id="lunaris-nav-trigger"
              type="button"
              onClick={() => setMobileMenuOpen((current) => !current)}
              className="inline-flex h-8 sm:h-10 items-center gap-1.5 sm:gap-2 border border-blue-400/35 bg-[#030816] px-2.5 sm:px-3 text-xs sm:text-sm text-slate-100 active:bg-blue-900/30 rounded max-w-full"
              aria-haspopup="menu"
              aria-expanded={mobileMenuOpen}
              aria-controls="lunaris-nav-dropdown"
              aria-label="Select view"
            >
              <span className="truncate whitespace-nowrap">{activeViewMeta.label}</span>
              <ChevronDown className="h-3.5 w-3.5 sm:h-4 sm:w-4 text-slate-400 shrink-0" />
            </button>
            {mounted && mobileMenuOpen
              ? createPortal(
                  <>
                    <div
                      className="fixed inset-0 z-50 bg-transparent"
                      onClick={() => setMobileMenuOpen(false)}
                      aria-hidden="true"
                    />
                    <div
                      ref={menuRef}
                      id="lunaris-nav-dropdown"
                      role="menu"
                      aria-orientation="vertical"
                      aria-labelledby="lunaris-nav-trigger"
                      style={menuStyle}
                      className="w-52 max-w-[calc(100vw-1.5rem)] overflow-y-auto border border-blue-400/35 bg-[#030816] p-1 shadow-2xl rounded focus:outline-none"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {visibleViews.map((view) => {
                        const isActive = activeView === view.key;
                        return (
                          <button
                            key={view.key}
                            type="button"
                            role="menuitem"
                            aria-current={isActive ? "page" : undefined}
                            onClick={() => {
                              onViewChange(view.key);
                              setMobileMenuOpen(false);
                              triggerRef.current?.focus();
                            }}
                            className={cx(
                              "flex w-full items-center gap-2.5 px-3 py-2.5 min-h-[44px] text-left text-sm transition rounded",
                              isActive
                                ? "bg-blue-500/20 text-ether-300 font-semibold"
                                : "text-slate-300 hover:bg-blue-500/10 hover:text-slate-100 focus:bg-blue-500/10 focus:text-slate-100 focus:outline-none"
                            )}
                          >
                            {view.label}
                          </button>
                        );
                      })}
                      {authUser && (authUser.role === "admin" || authUser.role === "superadmin" || authUser.canManageAdmins) && onViewAsMember ? (
                        <div className="border-t border-slate-800/80 mt-1 pt-2 px-2 pb-1.5">
                          <label htmlFor="mobile-view-as-select" className="text-[10px] uppercase font-mono tracking-wider text-slate-400 block mb-1">
                            View as Member:
                          </label>
                          <SimpleMemberFilter
                            id="mobile-view-as-select"
                            members={guildMembers}
                            onSelect={(ign) => {
                              onViewAsMember(ign);
                              setMobileMenuOpen(false);
                            }}
                            isMobile
                          />
                        </div>
                      ) : null}
                    </div>
                  </>,
                  document.body
                )
              : null}
          </div>
        </div>
      </div>
    </header>
  );
}
