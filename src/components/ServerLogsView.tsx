"use client";

import React, { useState, useEffect, useMemo, useCallback, useRef } from "react";
import {
  ShieldAlert,
  Search,
  RefreshCw,
  Download,
  Clock,
  User,
  Shield,
  ChevronDown,
  ChevronUp,
  ChevronLeft,
  ChevronRight,
  Activity,
  CheckCircle2,
  XCircle,
  FileText,
  Flame,
  Eye,
  EyeOff
} from "lucide-react";
import { isGodAdminAccount } from "@/src/lib/godadmin";
import type { AuthUser } from "@/src/lib/auth";

export interface AuditLogEntry {
  id: string;
  category: string;
  action: string;
  actor_ign: string;
  actor_role: string;
  target_name?: string | null;
  client_ip?: string | null;
  user_agent?: string | null;
  details?: Record<string, any>;
  before_state?: Record<string, any> | null;
  after_state?: Record<string, any> | null;
  created_at: string;
}

export interface TopLoginEntry {
  ign: string;
  count: number;
  lastLogin: string;
  role: string;
}

export interface SecurityAlertEntry {
  targetIgn: string;
  clientIp: string;
  reason: string;
  count: number;
  lastAttempt: string;
}

export interface AnalyticsData {
  topLogins: TopLoginEntry[];
  securityAlerts: SecurityAlertEntry[];
  totalLoginsToday: number;
  totalFailedAttemptsToday: number;
  totalRosterChangesToday: number;
  totalAuctionActionsToday: number;
  isComplete?: boolean;
  notice?: string;
}

export const CATEGORY_TABS = [
  { key: "ALL", label: "All Logs" },
  { key: "SECURITY", label: "Security & Failed Logins", icon: ShieldAlert, badgeColor: "text-rose-400 border-rose-500/40 bg-rose-950/40" },
  { key: "AUTH", label: "User Logins", icon: CheckCircle2, badgeColor: "text-emerald-400 border-emerald-500/40 bg-emerald-950/40" },
  { key: "ROSTER", label: "Roster Changes", icon: Activity, badgeColor: "text-sky-400 border-sky-500/40 bg-sky-950/40" },
  { key: "ATTENDANCE", label: "Attendance", icon: Clock, badgeColor: "text-indigo-400 border-indigo-500/40 bg-indigo-950/40" },
  { key: "AUCTION", label: "Loot & Auctions", icon: Flame, badgeColor: "text-amber-400 border-amber-500/40 bg-amber-950/40" },
  { key: "MEMBER", label: "Member Profiles", icon: User, badgeColor: "text-purple-400 border-purple-500/40 bg-purple-950/40" }
];

export function formatTimeAgo(isoString: string): string {
  if (!isoString) return "—";
  try {
    const d = new Date(isoString);
    const time = d.getTime();
    if (Number.isNaN(time)) return "Unknown";
    const now = Date.now();
    const diff = (now - time) / 1000;
    // B21-F04: Handle minor future clock skew gracefully without negative seconds
    if (diff < 0) return "Just now";
    if (diff < 60) return "Just now";
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    return `${Math.floor(diff / 86400)}d ago`;
  } catch {
    return "Unknown";
  }
}

export function formatActionLabel(action: string): string {
  switch (action) {
    case "NAVIGATE_TAB": return "Navigated to Tab";
    case "VIEW_MEMBER_DETAILS": return "Inspected Member Profile";
    case "FILTER_ROSTER": return "Filtered Roster";
    case "SORT_ROSTER": return "Sorted Roster Column";
    case "SWITCH_WAR_MODE": return "Switched War Mode";
    case "OPEN_JOB_QUEUE": return "Opened Job Change Queue";
    case "SELECT_ATTENDANCE_EVENT": return "Selected Attendance Event";
    case "PORTAL_SUBTAB_VIEW": return "Viewed Portal Screen";
    case "PORTAL_STAT_TAB_VIEW": return "Inspected Stat Tab";
    case "PORTAL_STAT_EDIT_START": return "Started Editing Stats";
    case "PORTAL_STAT_SAVED": return "Saved Member Stats";
    case "PORTAL_PROOF_MODAL_OPEN": return "Opened Proof Upload";
    case "PORTAL_PROOF_SCANNED": return "Scanned Screenshot for Stats";
    case "PORTAL_PROOF_UPLOADED": return "Uploaded Proof Screenshot";
    case "PORTAL_RSVP_TOGGLED": return "Updated War RSVP";
    case "PORTAL_LOA_MODAL_OPEN": return "Opened LOA / Absence Request";
    case "PORTAL_LOA_SUBMITTED": return "Submitted Absence / LOA";
    case "PORTAL_AUCTION_REQUEST_MODAL_OPEN": return "Opened Auction Request";
    case "PORTAL_AUCTION_REQUEST": return "Requested Loot in Auction";
    case "PORTAL_AUCTION_CANCEL": return "Cancelled Auction Request";
    case "PORTAL_JOB_CHANGE_REQUEST": return "Requested Job Change";
    case "PORTAL_PASSWORD_CHANGED": return "Changed Account Password";
    case "LOGIN_SUCCESS": return "Successful Login";
    case "LOGIN_FAILED": return "Failed Login Attempt";
    case "LOGIN_BLOCKED": return "Blocked Login Attempt";
    case "LOGOUT": return "Logged Out";
    case "MEMBER_CREATED": return "Created Member Account";
    case "MEMBER_DELETED": return "Deleted Member Account";
    case "MEMBER_UPDATED": return "Updated Member Account";
    case "ROSTER_SAVED": return "Saved Roster Configuration";
    case "ATTENDANCE_BATCH_SAVED": return "Saved Batch Attendance";
    case "AUCTION_AWARDED": return "Awarded Auction Item";
    default: return action.replace(/_/g, " ");
  }
}

export function maskIpAddress(ip?: string | null): string {
  if (!ip || ip === "Unknown") return "—";
  const trimmed = ip.trim();

  // B21-F03: Handle IPv4-mapped IPv6 explicitly (e.g. ::ffff:192.0.2.1)
  if (trimmed.toLowerCase().startsWith("::ffff:")) {
    const v4 = trimmed.slice(7);
    const parts = v4.split(".");
    if (parts.length === 4) {
      return `::ffff:${parts[0]}.${parts[1]}.•••.•••`;
    }
    return "::ffff:••••:••••";
  }

  // Standard IPv4: a.b.c.d -> a.b.•••.•••
  if (trimmed.includes(".")) {
    const parts = trimmed.split(".");
    if (parts.length === 4) {
      return `${parts[0]}.${parts[1]}.•••.•••`;
    }
  }

  // Standard IPv6: 2001:db8:... -> 2001:db8:••••:••••
  if (trimmed.includes(":")) {
    const parts = trimmed.split(":");
    return parts.slice(0, 2).join(":") + ":••••:••••";
  }

  return "••••••••";
}

export function formatFullTimestamp(isoString: string): string {
  if (!isoString) return "—";
  try {
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return "Invalid Date";
    return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
  } catch {
    return "Invalid Date";
  }
}

export function sanitizeCsvCell(value: any, isIp: boolean = false): string {
  if (value === null || value === undefined) {
    return '""';
  }
  let str: string;
  if (typeof value === "object") {
    str = JSON.stringify(value);
  } else {
    str = String(value);
  }

  if (isIp) {
    str = maskIpAddress(str);
  }

  // B21-F01: Neutralize spreadsheet formula injection (=, +, -, @, \t, \r)
  // Strips leading whitespace/control characters before checking trigger prefixes
  const trimmed = str.replace(/^[\s\u0000-\u001f\u007f-\u009f]+/, "");
  if (
    trimmed.startsWith("=") ||
    trimmed.startsWith("+") ||
    trimmed.startsWith("-") ||
    trimmed.startsWith("@") ||
    str.startsWith("\t") ||
    str.startsWith("\r")
  ) {
    str = "'" + str;
  }

  // RFC 4180: Escape quotes by doubling them
  return `"${str.replace(/"/g, '""')}"`;
}

export interface ServerLogsViewProps {
  authUser?: AuthUser | null;
}

export function ServerLogsView({ authUser }: ServerLogsViewProps = {}) {
  const isGodAdmin = isGodAdminAccount(authUser);
  const [logs, setLogs] = useState<AuditLogEntry[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  // Pagination & Filtering
  const [page, setPage] = useState<number>(1);
  const pageSize = 50;
  const [selectedCategory, setSelectedCategory] = useState<string>("ALL");
  const [timeRange, setTimeRange] = useState<string>("7d");
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [expandedLogId, setExpandedLogId] = useState<string | null>(null);
  const [revealedIpLogIds, setRevealedIpLogIds] = useState<Set<string>>(new Set());

  // Search Debounce (300ms, B21-F02)
  const [searchInput, setSearchInput] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setPage(1); // Reset to first page on search query change
    }, 300);
    return () => clearTimeout(timer);
  }, [searchInput]);

  // Request race condition and abort management (B21-F02)
  const abortControllerRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef<number>(0);

  const toggleIpReveal = (logId: string) => {
    setRevealedIpLogIds((prev) => {
      const next = new Set(prev);
      if (next.has(logId)) {
        next.delete(logId);
      } else {
        next.add(logId);
      }
      return next;
    });
  };

  const handleCategorySelect = (catKey: string) => {
    setSelectedCategory(catKey);
    setPage(1);
  };

  const handleTimeRangeSelect = (rangeKey: string) => {
    setTimeRange(rangeKey);
    setPage(1);
  };

  // Fetch logs with server pagination, search, and AbortController cancellation
  const fetchLogs = useCallback(async (targetPage = page) => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const currentRequestId = ++requestIdRef.current;

    setIsLoading(true);
    setError(null);

    try {
      const offset = (targetPage - 1) * pageSize;
      const params = new URLSearchParams({
        category: selectedCategory,
        timeRange,
        limit: String(pageSize),
        offset: String(offset)
      });
      if (debouncedSearch) {
        params.set("search", debouncedSearch);
      }

      const res = await fetch(`/api/admin/logs?${params.toString()}`, {
        signal: controller.signal
      });

      if (currentRequestId !== requestIdRef.current) {
        return; // Stale response discarded
      }

      if (!res.ok) {
        if (res.status === 403) {
          setError("Access restricted to Guild Officers and Administrators.");
          return;
        }
        throw new Error(`Server returned HTTP ${res.status}`);
      }

      const data = await res.json();
      if (currentRequestId !== requestIdRef.current) {
        return; // Stale response discarded
      }

      if (!data.success) {
        throw new Error(data.error || "Failed to load audit logs");
      }

      setLogs(data.logs || []);
      setTotal(data.total || 0);
      setAnalytics(data.analytics || null);
    } catch (err: any) {
      if (err.name === "AbortError") return;
      if (currentRequestId === requestIdRef.current) {
        console.error("Failed to load audit logs:", err);
        setError(err?.message || "Failed to load audit logs");
      }
    } finally {
      if (currentRequestId === requestIdRef.current) {
        setIsLoading(false);
      }
    }
  }, [selectedCategory, timeRange, debouncedSearch, page, pageSize]);

  // Trigger fetch on filter or page change
  useEffect(() => {
    fetchLogs(page);
  }, [fetchLogs, page]);

  // Auto-refresh interval (15s)
  useEffect(() => {
    if (!autoRefresh) return;
    const interval = setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      fetchLogs(page);
    }, 15000);
    return () => clearInterval(interval);
  }, [autoRefresh, fetchLogs, page]);

  // Total pages
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  // B21-F01: RFC 4180-compliant, formula-safe Blob-based CSV Export
  const handleExportCsv = () => {
    if (!logs || logs.length === 0) return;

    const headers = [
      "Timestamp (UTC)",
      "Category",
      "Action",
      "Actor IGN",
      "Actor Role",
      "Target",
      "Client IP",
      "Details",
      "State Changes"
    ];

    const csvRows = [
      headers.map((h) => sanitizeCsvCell(h)).join(","),
      ...logs.map((log) => [
        sanitizeCsvCell(formatFullTimestamp(log.created_at)),
        sanitizeCsvCell(log.category),
        sanitizeCsvCell(log.action),
        sanitizeCsvCell(log.actor_ign || "System"),
        sanitizeCsvCell(log.actor_role || "member"),
        sanitizeCsvCell(log.target_name || ""),
        sanitizeCsvCell(isGodAdmin ? (log.client_ip || "") : "", true), // IP masked for GodAdmin, empty for non-GodAdmin
        sanitizeCsvCell(log.details || {}),
        sanitizeCsvCell({ before: log.before_state, after: log.after_state })
      ].join(","))
    ];

    const csvContent = csvRows.join("\r\n");
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `lunaris_audit_logs_page_${page}_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const getCategoryColor = (category: string) => {
    switch (category) {
      case "SECURITY":
        return "text-rose-400 border-rose-500/40 bg-rose-950/40";
      case "AUTH":
        return "text-emerald-400 border-emerald-500/40 bg-emerald-950/40";
      case "ROSTER":
        return "text-sky-400 border-sky-500/40 bg-sky-950/40";
      case "ATTENDANCE":
        return "text-indigo-400 border-indigo-500/40 bg-indigo-950/40";
      case "AUCTION":
        return "text-amber-400 border-amber-500/40 bg-amber-950/40";
      case "MEMBER":
        return "text-purple-400 border-purple-500/40 bg-purple-950/40";
      default:
        return "text-slate-300 border-slate-700 bg-slate-800/40";
    }
  };

  return (
    <div className="space-y-6 pb-12">
      {/* Hidden ARIA Live Announcer for screen readers */}
      <div aria-live="polite" aria-atomic="true" className="sr-only">
        {isLoading ? "Loading audit logs..." : `Loaded ${logs.length} audit logs. Page ${page} of ${totalPages}.`}
      </div>

      {/* Header & Controls */}
      <div className="flex flex-col gap-4 border border-blue-900/40 bg-[#060e24] p-5 shadow-lg lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-indigo-500/30 bg-indigo-950/60 text-indigo-400">
              <FileText className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-lg font-bold uppercase tracking-wider text-white">
                Server Logs & Security Audit
              </h2>
              <p className="text-xs text-blue-200/60">
                Recent server activity, audit logs, and member security events
              </p>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {/* Live Auto-Refresh Toggle */}
          <button
            type="button"
            onClick={() => setAutoRefresh(!autoRefresh)}
            aria-pressed={autoRefresh}
            aria-label={autoRefresh ? "Pause 15-second auto-refresh" : "Enable 15-second auto-refresh"}
            className={`inline-flex items-center gap-2 rounded border px-3 py-1.5 text-xs font-medium transition ${
              autoRefresh
                ? "border-emerald-500/50 bg-emerald-950/40 text-emerald-300"
                : "border-slate-800 bg-slate-900/60 text-slate-400 hover:text-white"
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                autoRefresh ? "bg-emerald-400 animate-pulse" : "bg-slate-600"
              }`}
            />
            {autoRefresh ? "Live 15s" : "Paused"}
          </button>

          {/* Refresh Now */}
          <button
            type="button"
            onClick={() => fetchLogs(page)}
            disabled={isLoading}
            aria-label="Refresh audit logs now"
            className="inline-flex items-center gap-2 rounded border border-blue-500/40 bg-blue-950/50 px-3 py-1.5 text-xs font-semibold text-blue-200 transition hover:bg-blue-900/50 hover:text-white disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />
            Refresh
          </button>

          {/* Export CSV (B21-F01/B21-F02: Explicit page scope) */}
          <button
            type="button"
            onClick={handleExportCsv}
            disabled={logs.length === 0}
            aria-label={`Export current page (${logs.length} audit logs) to RFC 4180 CSV`}
            className="inline-flex items-center gap-2 rounded border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-xs font-semibold text-slate-200 transition hover:bg-slate-700 hover:text-white disabled:opacity-40"
          >
            <Download className="h-3.5 w-3.5" />
            Export Page ({logs.length})
          </button>
        </div>
      </div>

      {error ? (
        <div role="alert" className="rounded border border-rose-500/40 bg-rose-950/40 p-4 text-xs text-rose-300">
          <div className="font-bold mb-1 flex items-center gap-2">
            <XCircle className="h-4 w-4" /> Server Error
          </div>
          <p>{error}</p>
        </div>
      ) : null}

      {/* Analytics Dashboard Grid */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        {/* Card 1: Top Logins Leaderboard */}
        <div className="flex flex-col rounded-lg border border-blue-900/40 bg-[#040a1c]/90 p-4 shadow-md">
          <div className="mb-3 flex items-center justify-between border-b border-blue-900/30 pb-3">
            <div className="flex items-center gap-2">
              <span className="text-base" aria-hidden="true">🏆</span>
              <h3 className="text-xs font-bold uppercase tracking-wider text-blue-100">
                Most Active Members (Top Logins)
              </h3>
            </div>
            <span className="rounded bg-blue-950/60 px-2 py-0.5 text-[10px] font-medium text-blue-300 border border-blue-800/40">
              Last 30 Days
            </span>
          </div>

          <div className="flex-1 space-y-2 overflow-y-auto max-h-72 pr-1">
            {analytics?.topLogins && analytics.topLogins.length > 0 ? (
              analytics.topLogins.map((entry, idx) => (
                <div
                  key={entry.ign}
                  className="flex items-center justify-between rounded border border-slate-800/60 bg-slate-900/40 px-3 py-2 text-xs transition hover:border-blue-500/40 hover:bg-slate-800/40"
                >
                  <div className="flex items-center gap-2.5">
                    <span
                      className={`flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold ${
                        idx === 0
                          ? "bg-amber-400 text-slate-950 shadow-[0_0_8px_rgba(251,191,36,0.5)]"
                          : idx === 1
                          ? "bg-slate-300 text-slate-950"
                          : idx === 2
                          ? "bg-amber-700 text-white"
                          : "bg-slate-800 text-slate-400"
                      }`}
                    >
                      {idx + 1}
                    </span>
                    <div>
                      <div className="flex items-center gap-1.5 font-semibold text-slate-100">
                        <span>{entry.ign}</span>
                        {entry.role === "admin" && (
                          <span className="rounded bg-rose-950/70 px-1.5 py-0.2 text-[9px] font-bold uppercase tracking-wide text-rose-300 border border-rose-500/30">
                            Admin
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-400">
                        Active {formatTimeAgo(entry.lastLogin)}
                      </div>
                    </div>
                  </div>
                  <div className="rounded bg-blue-950/60 px-2.5 py-1 text-right border border-blue-500/20">
                    <div className="font-bold text-blue-300">{entry.count}</div>
                    <div className="text-[9px] uppercase tracking-wider text-slate-400">logins</div>
                  </div>
                </div>
              ))
            ) : (
              <div className="py-8 text-center text-xs text-slate-500">
                No login telemetry recorded yet.
              </div>
            )}
          </div>
        </div>

        {/* Card 2: Security & Intrusion Alerts */}
        <div className="flex flex-col rounded-lg border border-rose-900/40 bg-[#120508]/80 p-4 shadow-md">
          <div className="mb-3 flex items-center justify-between border-b border-rose-900/30 pb-3">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-rose-400" />
              <h3 className="text-xs font-bold uppercase tracking-wider text-rose-200">
                Failed & Blocked Logins
              </h3>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="rounded bg-rose-950 px-2 py-0.5 text-[10px] font-bold text-rose-300 border border-rose-700/50">
                {analytics?.totalFailedAttemptsToday || 0} Today
              </span>
            </div>
          </div>

          <div className="flex-1 space-y-2 overflow-y-auto max-h-72 pr-1">
            {analytics?.securityAlerts && analytics.securityAlerts.length > 0 ? (
              analytics.securityAlerts.map((alert, idx) => (
                <div
                  key={`${alert.targetIgn}-${alert.clientIp}-${idx}`}
                  className="rounded border border-rose-900/50 bg-rose-950/20 p-2.5 text-xs space-y-1 transition hover:border-rose-600/50"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-rose-200">{alert.targetIgn}</span>
                      {alert.count >= 3 && (
                        <span className="rounded bg-amber-950/80 px-1.5 py-0.2 text-[9px] font-bold uppercase tracking-wide text-amber-300 border border-amber-600/40 animate-pulse">
                          ⚠️ {alert.count} Attempts
                        </span>
                      )}
                    </div>
                    <span className="text-[10px] text-slate-400">
                      {formatTimeAgo(alert.lastAttempt)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[11px] text-slate-300">
                    <span className="text-rose-300/80 truncate max-w-[210px]">{alert.reason}</span>
                    {/* B21-F03: Mask IP in Security Alerts card (GodAdmin only) */}
                    {isGodAdmin && alert.clientIp ? (
                      <span className="font-mono text-[10px] text-slate-400 bg-slate-900/60 px-1.5 py-0.5 rounded border border-slate-800">
                        {maskIpAddress(alert.clientIp)}
                      </span>
                    ) : null}
                  </div>
                </div>
              ))
            ) : (
              <div className="py-8 text-center text-xs text-slate-500 flex flex-col items-center gap-2">
                <CheckCircle2 className="h-6 w-6 text-emerald-500/50" />
                <span>No failed login attempts recorded in this window.</span>
              </div>
            )}
          </div>
        </div>

        {/* Card 3: Today's System Pulse (Exact UTC Boundaries) */}
        <div className="flex flex-col rounded-lg border border-blue-900/40 bg-[#040a1c]/90 p-4 shadow-md">
          <div className="mb-3 flex items-center justify-between border-b border-blue-900/30 pb-3">
            <div className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-sky-400" />
              <h3 className="text-xs font-bold uppercase tracking-wider text-blue-100">
                Today&apos;s System Pulse
              </h3>
            </div>
            <span className="text-[10px] text-slate-400 font-mono">UTC</span>
          </div>

          <div className="grid grid-cols-2 gap-3 flex-1">
            <div className="rounded border border-emerald-900/40 bg-emerald-950/20 p-3 flex flex-col justify-between">
              <span className="text-[11px] font-medium text-emerald-300">Successful Logins</span>
              <span className="text-2xl font-bold text-emerald-400">
                {analytics?.totalLoginsToday || 0}
              </span>
            </div>

            <div className="rounded border border-rose-900/40 bg-rose-950/20 p-3 flex flex-col justify-between">
              <span className="text-[11px] font-medium text-rose-300">Failed / Blocked</span>
              <span className="text-2xl font-bold text-rose-400">
                {analytics?.totalFailedAttemptsToday || 0}
              </span>
            </div>

            <div className="rounded border border-sky-900/40 bg-sky-950/20 p-3 flex flex-col justify-between">
              <span className="text-[11px] font-medium text-sky-300">Roster Actions</span>
              <span className="text-2xl font-bold text-sky-400">
                {analytics?.totalRosterChangesToday || 0}
              </span>
            </div>

            <div className="rounded border border-amber-900/40 bg-amber-950/20 p-3 flex flex-col justify-between">
              <span className="text-[11px] font-medium text-amber-300">Auction Actions</span>
              <span className="text-2xl font-bold text-amber-400">
                {analytics?.totalAuctionActionsToday || 0}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Filter & Search Toolbar */}
      <div className="space-y-3 rounded-lg border border-slate-800 bg-[#050b1d]/80 p-4">
        {/* Category Pills */}
        <div role="tablist" aria-label="Audit log category tabs" className="flex flex-wrap items-center gap-1.5">
          {CATEGORY_TABS.map((cat) => {
            const Icon = cat.icon;
            const isSelected = selectedCategory === cat.key;
            return (
              <button
                type="button"
                role="tab"
                key={cat.key}
                aria-selected={isSelected}
                onClick={() => handleCategorySelect(cat.key)}
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                  isSelected
                    ? "border-blue-400 bg-blue-600/30 text-white shadow-[0_0_12px_rgba(59,130,246,0.3)]"
                    : "border-slate-800 bg-slate-900/40 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                {Icon && <Icon className="h-3.5 w-3.5" />}
                {cat.label}
              </button>
            );
          })}
        </div>

        {/* Search Bar & Time Window Selector */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between pt-2 border-t border-slate-800/80">
          <div className="relative flex-1 max-w-md">
            <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              id="server-logs-search"
              name="serverLogsSearch"
              type="text"
              autoComplete="off"
              aria-label="Search audit logs by actor, target, action, or IP"
              placeholder="Search by Actor, Target player, Action, or IP (debounced 300ms)..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950/80 py-1.5 pl-9 pr-3 text-xs text-white placeholder-slate-500 focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
          </div>

          <div className="flex items-center gap-2 text-xs text-slate-400">
            <label htmlFor="server-logs-timerange">Time Range:</label>
            <select
              id="server-logs-timerange"
              name="serverLogsTimeRange"
              aria-label="Filter logs by time range"
              value={timeRange}
              onChange={(e) => handleTimeRangeSelect(e.target.value)}
              className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-blue-500 focus:outline-none"
            >
              <option value="today">Today (UTC)</option>
              <option value="7d">Last 7 Days</option>
              <option value="30d">Last 30 Days</option>
              <option value="all">All Time</option>
            </select>
          </div>
        </div>
      </div>

      {/* Mobile Activity Feed (Visible on mobile, hidden on sm+) */}
      <div className="block sm:hidden space-y-2">
        {isLoading && logs.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400 border border-slate-800 bg-[#030714] p-4 rounded-lg">
            <RefreshCw className="mx-auto mb-2 h-5 w-5 animate-spin text-blue-400" />
            Loading audit trail...
          </div>
        ) : logs.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400 border border-slate-800 bg-[#030714] p-4 rounded-lg">
            No log records match your current filters.
          </div>
        ) : (
          logs.map((log) => {
            const isExpanded = expandedLogId === log.id;
            const catClass = getCategoryColor(log.category);
            return (
              <div
                key={log.id}
                className="rounded-lg border border-slate-800 bg-[#030714] p-3 text-xs transition hover:border-slate-700 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className={`rounded border px-1.5 py-0.2 text-[9px] font-bold uppercase tracking-wide shrink-0 ${catClass}`}>
                      {log.category}
                    </span>
                    <span className="font-mono font-bold text-slate-100 truncate text-[11px]">
                      {formatActionLabel(log.action)}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-400 shrink-0 font-mono">
                    {formatTimeAgo(log.created_at)}
                  </span>
                </div>

                <div className="flex items-center justify-between text-[11px] text-slate-300 pt-1 border-t border-slate-800/60">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="text-slate-400 text-[10px]">Actor:</span>
                    <span className="font-semibold text-slate-200 truncate">{log.actor_ign || "System"}</span>
                    {log.actor_role === "admin" && (
                      <span className="rounded bg-rose-950/70 px-1 py-0.2 text-[8px] font-bold text-rose-300 border border-rose-600/30">
                        Admin
                      </span>
                    )}
                  </div>
                  {log.target_name && (
                    <div className="flex items-center gap-1 min-w-0 truncate text-[10px]">
                      <span className="text-slate-500">Target:</span>
                      <span className="text-blue-300 truncate">{log.target_name}</span>
                    </div>
                  )}
                </div>

                {log.details && Object.keys(log.details).length > 0 && (
                  <div className="text-[10px] text-slate-400 bg-slate-900/40 rounded px-2 py-1 truncate">
                    {log.details.reason ||
                      (log.details.itemName
                        ? `Item: ${log.details.itemName}`
                        : JSON.stringify(log.details))}
                  </div>
                )}

                <div className="flex items-center justify-between pt-1">
                  <span className="text-[10px] font-mono text-slate-500">
                    {formatFullTimestamp(log.created_at)}
                  </span>
                  <button
                    type="button"
                    onClick={() => setExpandedLogId(isExpanded ? null : log.id)}
                    aria-expanded={isExpanded}
                    aria-label={isExpanded ? `Hide details for log ${log.id}` : `Inspect details for log ${log.id}`}
                    className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[10px] font-medium text-slate-300 hover:text-white"
                  >
                    <span>{isExpanded ? "Hide" : "Inspect"}</span>
                    {isExpanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                  </button>
                </div>

                {isExpanded && (
                  <div className="pt-2 border-t border-slate-800 space-y-2 text-[11px]">
                    <div className="font-mono text-[10px] text-slate-400 break-all bg-[#02050f] p-2 rounded border border-slate-800 space-y-1">
                      <div><span className="text-slate-500">Full Time: </span>{formatFullTimestamp(log.created_at)}</div>
                      {isGodAdmin && (
                        <div>
                          <span className="text-slate-500">Client IP: </span>
                          <span>{revealedIpLogIds.has(log.id) ? (log.client_ip || "Unknown") : maskIpAddress(log.client_ip)}</span>
                          {log.client_ip ? (
                            <button
                              type="button"
                              onClick={(e) => { e.stopPropagation(); toggleIpReveal(log.id); }}
                              aria-label={revealedIpLogIds.has(log.id) ? "Hide full IP address" : "Reveal full IP address"}
                              className="ml-2 text-cyan-400 underline text-[9px]"
                            >
                              {revealedIpLogIds.has(log.id) ? "Hide" : "Reveal"}
                            </button>
                          ) : null}
                        </div>
                      )}
                      {log.user_agent && <div className="truncate"><span className="text-slate-500">UA: </span>{log.user_agent}</div>}
                    </div>

                    {log.details && (
                      <div>
                        <div className="text-[10px] font-bold text-blue-300 mb-1">Event Payload / Details:</div>
                        <pre className="max-h-40 overflow-auto rounded bg-black/60 p-2 font-mono text-[10px] text-cyan-200/90 border border-slate-800">
                          {JSON.stringify(log.details, null, 2)}
                        </pre>
                      </div>
                    )}

                    {/* B21-F05: Render State Changes in Mobile Inspector */}
                    {(log.before_state || log.after_state) && (
                      <div>
                        <div className="text-[10px] font-bold text-emerald-300 mb-1">State Changes:</div>
                        <pre className="max-h-40 overflow-auto rounded bg-black/60 p-2 font-mono text-[10px] text-emerald-200/90 border border-slate-800">
                          {JSON.stringify({ before: log.before_state, after: log.after_state }, null, 2)}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Desktop Main Audit Logs Table (Hidden on mobile, visible on sm+) */}
      <div className="hidden sm:block overflow-hidden rounded-lg border border-slate-800 bg-[#030714] shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 bg-slate-950/90 text-[11px] font-bold uppercase tracking-wider text-slate-400">
              <tr>
                <th scope="col" className="py-3 pl-4 pr-3">Timestamp (UTC)</th>
                <th scope="col" className="px-3 py-3">Category</th>
                <th scope="col" className="px-3 py-3">Action</th>
                <th scope="col" className="px-3 py-3">Actor</th>
                <th scope="col" className="px-3 py-3">Target</th>
                <th scope="col" className="px-3 py-3">Details</th>
                <th scope="col" className="py-3 pl-3 pr-4 text-right">Inspect</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-slate-200">
              {isLoading && logs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-xs text-slate-400">
                    <RefreshCw className="mx-auto mb-2 h-5 w-5 animate-spin text-blue-400" />
                    Loading audit trail...
                  </td>
                </tr>
              ) : logs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-xs text-slate-400">
                    No log records match your current filters.
                  </td>
                </tr>
              ) : (
                logs.map((log) => {
                  const isExpanded = expandedLogId === log.id;
                  const catClass = getCategoryColor(log.category);
                  return (
                    <React.Fragment key={log.id}>
                      <tr className="transition hover:bg-slate-900/40">
                        {/* Timestamp */}
                        <td className="whitespace-nowrap py-3 pl-4 pr-3">
                          <div className="font-mono text-slate-200">
                            {formatFullTimestamp(log.created_at)}
                          </div>
                          <div className="text-[10px] text-slate-500">
                            {formatTimeAgo(log.created_at)}
                          </div>
                        </td>

                        {/* Category */}
                        <td className="whitespace-nowrap px-3 py-3">
                          <span
                            className={`rounded border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${catClass}`}
                          >
                            {log.category}
                          </span>
                        </td>

                        {/* Action */}
                        <td className="whitespace-nowrap px-3 py-3">
                          <div className="font-medium text-slate-100">
                            {formatActionLabel(log.action)}
                          </div>
                          <div className="font-mono text-[10px] text-slate-500">
                            {log.action}
                          </div>
                        </td>

                        {/* Actor */}
                        <td className="whitespace-nowrap px-3 py-3">
                          <div className="flex items-center gap-1.5 font-semibold text-slate-200">
                            <span>{log.actor_ign || "System"}</span>
                            {log.actor_role === "admin" && (
                              <span className="rounded bg-rose-950/70 px-1.5 py-0.2 text-[9px] font-bold text-rose-300 border border-rose-600/30">
                                Admin
                              </span>
                            )}
                          </div>
                        </td>

                        {/* Target */}
                        <td className="whitespace-nowrap px-3 py-3 text-slate-300">
                          {log.target_name ? (
                            <span className="font-medium text-blue-200">{log.target_name}</span>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>

                        {/* Details Preview */}
                        <td className="px-3 py-3 text-slate-300 max-w-xs truncate">
                          {log.details && Object.keys(log.details).length > 0 ? (
                            <span className="text-[11px] text-slate-300">
                              {log.details.reason ||
                                (log.details.itemName
                                  ? `Item: ${log.details.itemName}`
                                  : JSON.stringify(log.details))}
                            </span>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>

                        {/* Expand/Inspect */}
                        <td className="whitespace-nowrap py-3 pl-3 pr-4 text-right">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedLogId(isExpanded ? null : log.id)
                            }
                            aria-expanded={isExpanded}
                            aria-label={isExpanded ? `Hide audit record ${log.id}` : `Inspect audit record ${log.id}`}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/60 px-2 py-1 text-[11px] text-slate-300 transition hover:bg-slate-700 hover:text-white"
                          >
                            {isExpanded ? (
                              <>
                                <span>Hide</span>
                                <ChevronUp className="h-3 w-3" />
                              </>
                            ) : (
                              <>
                                <span>Inspect</span>
                                <ChevronDown className="h-3 w-3" />
                              </>
                            )}
                          </button>
                        </td>
                      </tr>

                      {/* Expandable JSON Inspector */}
                      {isExpanded && (
                        <tr className="bg-slate-950/95 border-b border-blue-900/30">
                          <td colSpan={7} className="p-4">
                            <div className="space-y-3 rounded border border-slate-800 bg-[#02050f] p-4 text-xs">
                              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
                                <div className="flex items-center gap-3">
                                  <span className="font-bold text-slate-200">
                                    Log Record Detail #{log.id}
                                  </span>
                                  {isGodAdmin && (
                                    <div className="flex items-center gap-1.5 font-mono text-[11px] bg-slate-900 border border-slate-800 px-2.5 py-0.5 rounded text-slate-400">
                                      <Shield className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
                                      <span className="text-slate-500 text-[10px] uppercase font-semibold">Client IP:</span>
                                      <span className="text-slate-200">
                                        {revealedIpLogIds.has(log.id)
                                          ? (log.client_ip || "Unknown")
                                          : maskIpAddress(log.client_ip)}
                                      </span>
                                      {log.client_ip ? (
                                        <button
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            toggleIpReveal(log.id);
                                          }}
                                          aria-label={revealedIpLogIds.has(log.id) ? "Hide full IP address" : "Reveal full IP address"}
                                          className="ml-1 text-slate-400 hover:text-cyan-300 transition"
                                        >
                                          {revealedIpLogIds.has(log.id) ? (
                                            <EyeOff className="w-3.5 h-3.5 text-amber-400" />
                                          ) : (
                                            <Eye className="w-3.5 h-3.5" />
                                          )}
                                        </button>
                                      ) : null}
                                    </div>
                                  )}
                                </div>
                                <span className="font-mono text-[11px] text-slate-500">
                                  User-Agent: {log.user_agent || "Not provided"}
                                </span>
                              </div>

                              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                <div>
                                  <div className="text-[11px] font-bold text-blue-300 mb-1">
                                    Event Payload / Details:
                                  </div>
                                  <pre className="overflow-x-auto rounded border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300 max-h-48">
                                    {JSON.stringify(log.details || {}, null, 2)}
                                  </pre>
                                </div>

                                <div>
                                  <div className="text-[11px] font-bold text-emerald-300 mb-1">
                                    State Changes:
                                  </div>
                                  <pre className="overflow-x-auto rounded border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300 max-h-48">
                                    {JSON.stringify(
                                      {
                                        before: log.before_state,
                                        after: log.after_state
                                      },
                                      null,
                                      2
                                    )}
                                  </pre>
                                </div>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* B21-F02: Server-side Pagination & Footer Controls */}
        <div className="flex flex-col sm:flex-row items-center justify-between gap-3 border-t border-slate-800 bg-slate-950/90 px-4 py-3 text-xs text-slate-400">
          <div>
            Showing{" "}
            <span className="font-semibold text-slate-200">
              {total > 0 ? (page - 1) * pageSize + 1 : 0}
            </span>{" "}
            to{" "}
            <span className="font-semibold text-slate-200">
              {Math.min(page * pageSize, total)}
            </span>{" "}
            of <span className="font-semibold text-slate-200">{total}</span> total events
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setPage(1)}
              disabled={page <= 1 || isLoading}
              aria-label="First page"
              className="rounded border border-slate-800 bg-slate-900/60 px-2 py-1 text-slate-300 hover:border-slate-700 hover:text-white disabled:opacity-30 disabled:pointer-events-none"
            >
              First
            </button>
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || isLoading}
              aria-label="Previous page"
              className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-900/60 px-2.5 py-1 text-slate-300 hover:border-slate-700 hover:text-white disabled:opacity-30 disabled:pointer-events-none"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Prev
            </button>
            <span className="px-2 text-slate-300 font-medium">
              Page {page} of {totalPages}
            </span>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || isLoading}
              aria-label="Next page"
              className="inline-flex items-center gap-1 rounded border border-slate-800 bg-slate-900/60 px-2.5 py-1 text-slate-300 hover:border-slate-700 hover:text-white disabled:opacity-30 disabled:pointer-events-none"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setPage(totalPages)}
              disabled={page >= totalPages || isLoading}
              aria-label="Last page"
              className="rounded border border-slate-800 bg-slate-900/60 px-2 py-1 text-slate-300 hover:border-slate-700 hover:text-white disabled:opacity-30 disabled:pointer-events-none"
            >
              Last
            </button>
          </div>

          <div className="hidden md:block">Lunaris Telemetry Engine</div>
        </div>
      </div>
    </div>
  );
}
