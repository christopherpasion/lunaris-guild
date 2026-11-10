"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";
import { cx, getStoredValue, setStoredValue } from "@/src/features/shared/class-styles";

export type PortalTheme = "dark" | "cream";
export const THEME_STORAGE_KEY = "lunaris.theme.v1";
const THEME_CHANGE_EVENT = "lunaris-theme-change";

export function getActivePortalTheme(): PortalTheme {
  if (typeof document !== "undefined" && document.documentElement?.dataset?.theme === "cream") {
    return "cream";
  }
  const stored = getStoredValue(THEME_STORAGE_KEY);
  return stored === "cream" ? "cream" : "dark";
}

export function applyPortalTheme(theme: PortalTheme): void {
  setStoredValue(THEME_STORAGE_KEY, theme);
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.dataset.theme = theme;
    if (theme === "cream") {
      document.documentElement.classList.remove("dark");
    } else {
      document.documentElement.classList.add("dark");
    }
  }
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    try {
      window.dispatchEvent(new CustomEvent(THEME_CHANGE_EVENT, { detail: theme }));
    } catch {
      // Ignore in test environments without CustomEvent
    }
  }
}

export function ThemeToggle({ className }: { className?: string }) {
  const [theme, setTheme] = useState<PortalTheme>("dark");

  useEffect(() => {
    const initial = getActivePortalTheme();
    setTheme(initial);
    if (typeof document !== "undefined" && document.documentElement) {
      document.documentElement.dataset.theme = initial;
      if (initial === "cream") {
        document.documentElement.classList.remove("dark");
      } else {
        document.documentElement.classList.add("dark");
      }
    }

    const handleSync = (e: Event) => {
      const next = (e as CustomEvent<PortalTheme>)?.detail || getActivePortalTheme();
      setTheme(next === "cream" ? "cream" : "dark");
    };

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener(THEME_CHANGE_EVENT, handleSync);
      return () => {
        if (typeof window.removeEventListener === "function") {
          window.removeEventListener(THEME_CHANGE_EVENT, handleSync);
        }
      };
    }
  }, []);

  const handleToggle = useCallback(() => {
    const next: PortalTheme = theme === "cream" ? "dark" : "cream";
    setTheme(next);
    applyPortalTheme(next);
  }, [theme]);

  const isCream = theme === "cream";

  return (
    <button
      type="button"
      onClick={handleToggle}
      title={isCream ? "Switch to Dark Mode" : "Switch to Cream Mode"}
      aria-label={isCream ? "Switch to Dark Mode" : "Switch to Cream Mode"}
      className={cx(
        "theme-toggle-btn inline-flex items-center justify-center rounded border p-1.5 transition cursor-pointer shrink-0",
        isCream
          ? "border-amber-600/45 bg-amber-500/15 text-amber-900 hover:bg-amber-500/25"
          : "border-slate-700 bg-slate-900/90 text-slate-300 hover:border-amber-400/50 hover:text-amber-200",
        className
      )}
    >
      {isCream ? (
        <Moon className="h-3.5 w-3.5 shrink-0 text-amber-800" />
      ) : (
        <Sun className="h-3.5 w-3.5 shrink-0 text-amber-300" />
      )}
    </button>
  );
}
