"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import {
  Lock,
  ShieldCheck,
  AlertCircle,
  RefreshCw,
  KeyRound,
  Hash,
  MessageSquare,
  Eye,
  EyeOff,
  Users,
  Sliders,
  Gavel,
  CalendarCheck
} from "lucide-react";
import type { AuthUser } from "@/src/lib/auth";
import { ThemeToggle } from "@/src/features/shared/ThemeToggle";

interface AuthViewProps {
  onSuccess: (user: AuthUser) => void;
  redirectPath?: string;
}

export function resolveAuthError(errParam: string | null): { message: string; mode?: "password" | "pin" } | null {
  if (!errParam) return null;
  if (errParam === "not_in_guild") {
    return { message: "Access Denied: You must be an active member of the Lunaris Discord server to access the portal." };
  } else if (errParam === "access_denied_inactive_roster_member") {
    return { message: "Access Denied: Your account is marked as Inactive on the guild roster. Inactive members cannot access the portal." };
  } else if (errParam === "access_denied_retired_roster_member") {
    return { message: "Access Denied: Your account is marked as Retired on the guild roster. Retired members cannot access the portal." };
  } else if (errParam === "access_denied_not_on_roster") {
    return { message: "Access Denied: Your Discord account is not registered on the Lunaris guild roster." };
  } else if (errParam === "invalid_roster_data") {
    return { message: "Access Denied: Your guild roster profile could not be verified. Please contact an Officer." };
  } else if (
    errParam === "discord_unavailable" ||
    errParam === "missing_discord_client_secret" ||
    errParam === "oauth_unconfigured"
  ) {
    return { message: "Discord sign-in is temporarily unavailable. Use a PIN or password.", mode: "pin" };
  } else if (
    errParam === "roster_unavailable" ||
    errParam === "database_unavailable"
  ) {
    return { message: "Membership verification is temporarily unavailable. Please wait a moment and try signing in again." };
  } else if (errParam === "invalid_redirect_uri") {
    return { message: "Invalid sign-in redirect destination. Please initiate login directly from the portal." };
  } else if (errParam === "already_consumed") {
    return {
      message: "This 1-click magic link was already used. Please enter your 6-digit PIN below or generate a fresh link in Discord #member-portal.",
      mode: "pin"
    };
  } else if (errParam === "expired_magic_link") {
    return {
      message: "Your 1-click magic link has expired (links are valid for 15 minutes). Please enter your 6-digit PIN below or generate a fresh link in Discord #member-portal.",
      mode: "pin"
    };
  } else if (errParam === "expired_or_invalid_magic_link") {
    return {
      message: "Your 1-click magic link is invalid or has expired. Please enter your 6-digit PIN below or generate a new link in Discord #member-portal.",
      mode: "pin"
    };
  } else if (errParam === "access_denied" || errParam === "cancelled") {
    return { message: "Discord authorization was cancelled or denied." };
  } else if (errParam === "token_exchange_failed") {
    return { message: "Discord sign-in could not be completed. Use a PIN or password.", mode: "pin" };
  } else if (errParam === "state_mismatch") {
    return { message: "Your Discord sign-in expired. Try again or use a PIN.", mode: "pin" };
  } else {
    return { message: "Authentication could not be completed. Please try again." };
  }
}

export function AuthView({ onSuccess, redirectPath }: AuthViewProps) {
  const [authMode, setAuthMode] = useState<"password" | "pin">("password");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [pinCode, setPinCode] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Check URL query parameters for OAuth or Token error feedback
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const errParam = params.get("error");

    if (errParam) {
      const resolved = resolveAuthError(errParam);
      if (resolved) {
        setError(resolved.message);
        if (resolved.mode) {
          setAuthMode(resolved.mode);
        }
      }
      // Clean URL params without page reload
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }, []);

  const handleSignInWithPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setShowPassword(false);
    if (!identifier.trim() || !password) {
      setError("Please enter your Username / IGN and Password.");
      return;
    }

    setIsLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ identifier: identifier.trim(), password })
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Sign in failed.");
      }

      onSuccess(data.user);
    } catch (err: any) {
      setError(err?.message || "Sign in failed. Verify your credentials.");
    } finally {
      setIsLoading(false);
    }
  };

  const handleSignInWithPin = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanPin = pinCode.trim();
    if (!cleanPin || cleanPin.length !== 6) {
      setError("Please enter the 6-digit PIN generated from Discord #member-portal.");
      return;
    }

    setIsLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/otp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: cleanPin })
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "PIN verification failed.");
      }

      onSuccess(data.user);
    } catch (err: any) {
      setError(err?.message || "PIN verification failed.");
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full bg-[#050811] text-slate-100 flex flex-col justify-between">
      {/* Top Bar */}
      <header className="w-full border-b border-slate-800/80 bg-[#070b16]/90">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3.5 sm:px-6">
          <div className="flex items-center gap-2.5">
            <img
              src="/lunaris-logo-transparent.png"
              alt="LUNARIS Crest"
              width={28}
              height={28}
              loading="eager"
              className="h-7 w-7 object-contain drop-shadow-[0_0_8px_rgba(234,179,8,0.35)] select-none"
            />
            <span className="font-mono text-xs font-bold tracking-wider uppercase text-white">
              LUNARIS
            </span>
            <span className="hidden sm:inline-block text-xs text-slate-500">
              · Guild Member Portal
            </span>
          </div>
          <nav className="flex items-center gap-4 text-xs text-slate-400">
            <Link href="/privacy" className="hover:text-slate-200 transition">
              Privacy Policy
            </Link>
            <Link href="/terms" className="hover:text-slate-200 transition">
              Terms of Service
            </Link>
          </nav>
        </div>
      </header>

      {/* Main Split Content: Homepage Overview + Sign-In Card */}
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6 lg:py-14 flex items-center">
        <div className="grid w-full grid-cols-1 gap-8 lg:grid-cols-12 lg:gap-12 items-start">
          {/* Left Column: Guild Homepage Overview */}
          <div className="lg:col-span-7 space-y-6">
            <div>
              <div className="inline-flex items-center gap-2 border border-slate-800 bg-[#0a0f1d] px-2.5 py-1 font-mono text-[11px] uppercase tracking-wider text-relic-300">
                <span>Lunaris Guild Member Portal</span>
              </div>
              <h2 className="mt-3 text-2xl sm:text-3xl font-bold tracking-tight text-white">
                Manage your character, check party lineups, and join guild events.
              </h2>
              <p className="mt-2.5 text-sm leading-relaxed text-slate-400">
                Access the Lunaris member portal to keep your character stats and equipment updated, view your party assignment for guild wars and events, and submit item requests in the guild auction.
              </p>
            </div>

            {/* 4 Plain-English Feature Cards */}
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              <div className="border border-slate-800/90 bg-[#0a0f1d] p-4 rounded-sm">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                  <Users className="h-4 w-4 text-relic-400 shrink-0" />
                  <span>Party Lineups</span>
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Check your party assignment and group roles for War of Emperium, Guild League, and scheduled guild events.
                </p>
              </div>

              <div className="border border-slate-800/90 bg-[#0a0f1d] p-4 rounded-sm">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                  <Sliders className="h-4 w-4 text-relic-400 shrink-0" />
                  <span>Character Stats & Builds</span>
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Keep your character stats, equipment levels, weapon cards, and class build updated in one place.
                </p>
              </div>

              <div className="border border-slate-800/90 bg-[#0a0f1d] p-4 rounded-sm">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                  <Gavel className="h-4 w-4 text-relic-400 shrink-0" />
                  <span>Guild Auction</span>
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  View available guild items, place your item requests, and check recent auction awards.
                </p>
              </div>

              <div className="border border-slate-800/90 bg-[#0a0f1d] p-4 rounded-sm">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                  <CalendarCheck className="h-4 w-4 text-relic-400 shrink-0" />
                  <span>Attendance & Member Tools</span>
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Track your event attendance, submit absence notices, and update your in-game name or job class through the Lunaris Discord bot.
                </p>
              </div>
            </div>

            {/* 3-Step Sign-In Guide */}
            <div className="border border-slate-800/90 bg-[#070b16] p-4 sm:p-5 rounded-sm">
              <h3 className="font-mono text-xs font-semibold uppercase tracking-wider text-slate-200">
                How to Access Your Account
              </h3>
              <ol className="mt-3 space-y-2 text-xs leading-relaxed text-slate-400">
                <li>
                  <span className="font-mono font-semibold text-slate-200">1. Register on Discord:</span>{" "}
                  Make sure you are an active member in the Lunaris Discord server and have registered your character in{" "}
                  <span className="font-mono text-slate-200">#stat-check</span>.
                </li>
                <li>
                  <span className="font-mono font-semibold text-slate-200">2. Sign In:</span>{" "}
                  Use <span className="font-semibold text-slate-200">Continue with Discord</span> on this page, or visit{" "}
                  <span className="font-mono text-slate-200">#member-portal</span> in Discord to get a 1-click login link, a 6-digit PIN, or set a web password.
                </li>
                <li>
                  <span className="font-mono font-semibold text-slate-200">3. Update & Check Lineups:</span>{" "}
                  Once signed in, review your character stats and check your active party assignment.
                </li>
              </ol>
            </div>
          </div>

          {/* Right Column: Sign-In Card */}
          <div className="lg:col-span-5 w-full max-w-md mx-auto lg:max-w-none">
            <div className="w-full border border-slate-800 bg-[#0a0f1d] p-5 sm:p-8 rounded-lg shadow-2xl">
              {/* Header */}
              <div className="relative border-b border-slate-800 pb-5 text-center">
                <div className="absolute right-0 top-0">
                  <ThemeToggle />
                </div>
                <div className="inline-flex items-center gap-2 font-mono text-[11px] font-semibold tracking-wider uppercase text-relic-300">
                  <img
                    src="/lunaris-logo-transparent.png"
                    alt="LUNARIS Crest"
                    width={20}
                    height={20}
                    loading="eager"
                    className="h-5 w-5 object-contain drop-shadow-[0_0_6px_rgba(234,179,8,0.35)] select-none"
                  />
                  <span>LUNARIS Guild Portal</span>
                </div>
                <h1 className="mt-2 text-xl font-bold tracking-tight text-white">
                  Sign in
                </h1>
                <p className="mt-1 text-xs text-slate-400">
                  Sign in with your guild account.
                </p>
              </div>

              {/* Error Alert */}
              {error ? (
                <div
                  role="alert"
                  aria-live="polite"
                  className="mt-5 flex items-start gap-2.5 border border-rose-500/40 bg-rose-950/20 p-3 text-xs text-rose-300"
                >
                  <AlertCircle className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
                  <span className="leading-snug">{error}</span>
                </div>
              ) : null}

              {/* Primary Action: One-Click Discord OAuth2 */}
              <div className="mt-6">
                <a
                  href={
                    redirectPath && redirectPath.startsWith("/")
                      ? `/api/auth/discord?next=${encodeURIComponent(redirectPath)}`
                      : "/api/auth/discord"
                  }
                  className="flex w-full items-center justify-center gap-2.5 bg-[#5865F2] hover:bg-[#4752C4] text-white py-3 px-4 text-xs font-semibold tracking-wider uppercase transition rounded-sm shadow-md active:scale-[0.99]"
                >
                  <svg className="h-4 w-4 fill-current shrink-0" viewBox="0 0 24 24">
                    <path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994.021-.041.001-.09-.041-.106a13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.929 1.793 8.18 1.793 12.061 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.894.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z" />
                  </svg>
                  <span>Continue with Discord</span>
                </a>
                <p className="mt-2 text-center text-[11px] text-slate-400">
                  Sign in with Discord.
                </p>
              </div>

              {/* Divider */}
              <div className="relative my-6 flex items-center justify-center">
                <div className="w-full border-t border-slate-800" />
                <span className="absolute bg-[#0a0f1d] px-3 font-mono text-[10px] uppercase tracking-wider text-slate-500">
                  Other ways to sign in
                </span>
              </div>

              {/* Auth Mode Tabs */}
              <div className="grid grid-cols-2 gap-1 border border-slate-800 bg-[#060a14] p-1 mb-4">
                <button
                  type="button"
                  onClick={() => {
                    setAuthMode("password");
                    setShowPassword(false);
                    setError(null);
                  }}
                  className={`flex items-center justify-center gap-1.5 py-1.5 text-[11px] font-semibold uppercase tracking-wider transition ${
                    authMode === "password"
                      ? "bg-slate-800 text-white shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <KeyRound className="h-3.5 w-3.5" />
                  <span>Password</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAuthMode("pin");
                    setShowPassword(false);
                    setError(null);
                  }}
                  className={`flex items-center justify-center gap-1.5 py-1.5 text-[11px] font-semibold uppercase tracking-wider transition ${
                    authMode === "pin"
                      ? "bg-slate-800 text-white shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Hash className="h-3.5 w-3.5" />
                  <span>6-Digit PIN</span>
                </button>
              </div>

              {/* Form: Password Login */}
              {authMode === "password" && (
                <form onSubmit={handleSignInWithPassword} className="space-y-4">
                  <div>
                    <label htmlFor="auth-identifier" className="block text-[11px] font-medium tracking-wide uppercase text-slate-400">
                      Username or IGN
                    </label>
                    <input
                      id="auth-identifier"
                      name="identifier"
                      type="text"
                      value={identifier}
                      onChange={(e) => setIdentifier(e.target.value)}
                      placeholder="e.g. meowi or Kid"
                      className="mt-1 w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-relic-500 focus:outline-none"
                      autoComplete="username"
                      required
                    />
                  </div>

                  <div>
                    <label htmlFor="auth-password" className="block text-[11px] font-medium tracking-wide uppercase text-slate-400">
                      Password
                    </label>
                    <div className="relative mt-1">
                      <input
                        id="auth-password"
                        name="password"
                        type={showPassword ? "text" : "password"}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="••••••••"
                        className="w-full border border-slate-800 bg-[#060a14] pl-3 pr-16 py-2 text-xs text-white placeholder-slate-600 focus:border-relic-500 focus:outline-none"
                        autoComplete="current-password"
                        spellCheck={false}
                        autoCorrect="off"
                        autoCapitalize="none"
                        required
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        aria-label={showPassword ? "Hide password" : "Show password"}
                        className="absolute inset-y-0 right-0 flex items-center gap-1 px-2.5 text-[11px] font-medium text-slate-400 hover:text-slate-200 transition"
                      >
                        {showPassword ? (
                          <>
                            <EyeOff className="h-3.5 w-3.5" />
                            <span>Hide</span>
                          </>
                        ) : (
                          <>
                            <Eye className="h-3.5 w-3.5" />
                            <span>Show</span>
                          </>
                        )}
                      </button>
                    </div>
                  </div>

                  <button
                    type="submit"
                    disabled={isLoading}
                    className="mt-2 flex w-full items-center justify-center gap-2 border border-slate-700 bg-slate-800/80 py-2.5 text-xs font-bold uppercase tracking-wider text-slate-200 transition-colors hover:bg-slate-700 hover:text-white disabled:opacity-50"
                  >
                    {isLoading ? (
                      <>
                        <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                        <span>Signing in...</span>
                      </>
                    ) : (
                      <>
                        <Lock className="h-3.5 w-3.5" />
                        <span>Sign In with Password</span>
                      </>
                    )}
                  </button>
                </form>
              )}

              {/* Form: 6-Digit PIN Login */}
              {authMode === "pin" && (
                <form onSubmit={handleSignInWithPin} className="space-y-4">
                  <div>
                    <label htmlFor="auth-pin-code" className="block text-[11px] font-medium tracking-wide uppercase text-slate-400">
                      6-Digit Portal PIN Code
                    </label>
                    <input
                      id="auth-pin-code"
                      name="pinCode"
                      type="text"
                      inputMode="numeric"
                      maxLength={6}
                      value={pinCode}
                      onChange={(e) => setPinCode(e.target.value.replace(/[^0-9]/g, ""))}
                      placeholder="000000"
                      className="mt-1 w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-center font-mono text-base tracking-[0.3em] text-relic-300 placeholder-slate-600 focus:border-relic-500 focus:outline-none"
                      autoComplete="one-time-code"
                      required
                    />
                  </div>

                  <button
                    type="submit"
                    disabled={isLoading || pinCode.trim().length !== 6}
                    className="mt-2 flex w-full items-center justify-center gap-2 border border-relic-500/60 bg-relic-500/20 py-2.5 text-xs font-bold uppercase tracking-wider text-relic-200 transition-colors hover:bg-relic-500/30 disabled:opacity-50"
                  >
                    {isLoading ? (
                      <>
                        <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                        <span>Verifying Code...</span>
                      </>
                    ) : (
                      <span>Sign in with PIN</span>
                    )}
                  </button>
                </form>
              )}

              {/* Discord Member Portal Callout */}
              <div className="mt-6 border border-slate-800/80 bg-[#070b16] p-3 text-xs text-slate-400">
                <div className="flex items-center gap-2 font-mono text-[10px] font-semibold uppercase text-slate-300">
                  <MessageSquare className="h-3.5 w-3.5 text-indigo-400" />
                  <span>Need a PIN or Password?</span>
                </div>
                <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400">
                  Go to <span className="font-mono text-slate-200">#member-portal</span> in the Lunaris Discord server and click{" "}
                  <span className="font-semibold text-slate-200">1-Click Login / PIN</span> to receive a 15-minute PIN and login link, or{" "}
                  <span className="font-semibold text-slate-200">Set Web Password</span> to configure a password.
                </p>
              </div>
            </div>
          </div>
        </div>
      </main>

      {/* Footer */}
      <footer className="w-full border-t border-slate-800/80 bg-[#070b16]/90">
        <div className="mx-auto flex flex-col sm:flex-row max-w-6xl items-center justify-between gap-2 px-4 py-4 sm:px-6 text-[11px] text-slate-500">
          <span>Lunaris Guild Member Portal</span>
          <div className="flex items-center gap-4">
            <Link href="/privacy" className="hover:text-slate-300 transition">
              Privacy Policy
            </Link>
            <Link href="/terms" className="hover:text-slate-300 transition">
              Terms of Service
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
