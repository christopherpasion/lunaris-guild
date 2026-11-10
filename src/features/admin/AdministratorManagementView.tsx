"use client";

import React, { useEffect, useState, useMemo } from "react";
import {
  Shield,
  ShieldCheck,
  ShieldAlert,
  UserPlus,
  UserX,
  Search,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  GitMerge,
  X
} from "lucide-react";
import type { AuthUser, PortalRole, PortalRoleSource } from "@/src/lib/auth";

const GODADMIN_ACCOUNT_ID = "09a2b017-d15b-46e9-8a8f-e247c4b98a9a";
const GODADMIN_USERNAME = "meowi";

function checkIsGodAdmin(user?: AuthUser | null): boolean {
  if (!user) return false;
  const username = (user.username || "").trim().toLowerCase();
  const id = (user.id || "").trim();
  if (id === GODADMIN_ACCOUNT_ID) return !username || username === GODADMIN_USERNAME;
  if (id === "admin-preview") return !username || username === GODADMIN_USERNAME;
  if (username === GODADMIN_USERNAME && !id) return true;
  return false;
}

interface IdentityMismatchInfo {
  memberId: string;
  memberIgn: string;
  memberDiscordId: string;
}

interface ManagedAccount {
  id: string;
  username: string;
  ign: string;
  discordName: string;
  discordId: string;
  role: PortalRole;
  roleOverride?: "admin" | "member" | null;
  roleOverrideBy?: string | null;
  roleOverrideAt?: string | null;
  roleSource?: PortalRoleSource;
  isOwner: boolean;
  hasSignedIn?: boolean;
  rosterLinked?: boolean;
  identityMismatch?: IdentityMismatchInfo | null;
  memberClass?: string | null;
  memberStatus?: string | null;
  createdAt?: string;
  lastLoginAt?: string | null;
}

interface UnregisteredRosterMember {
  memberId: string;
  ign: string;
  discordId: string;
  discordName: string;
  memberClass?: string | null;
  memberRank?: string | null;
  memberStatus?: string | null;
}

interface DirectorySummary {
  superAdmins: number;
  admins: number;
  members: number;
  totalAccounts: number;
  preAppointedPending: number;
  activeRosterTotal: number;
  activeRosterRegistered: number;
  notSignedInCount: number;
  mismatchCount: number;
}

type DirectoryFilter = "ALL" | "superadmin" | "admin" | "member" | "NOT_SIGNED_IN" | "MISMATCH";

type PendingAction =
  | {
      kind: "account_role";
      account: ManagedAccount;
      newRole: PortalRole | "discord_sync";
    }
  | {
      kind: "preappoint_member";
      member: UnregisteredRosterMember;
      newRole: "superadmin" | "admin";
    }
  | {
      kind: "merge_identity";
      account: ManagedAccount;
    };

interface AdministratorManagementViewProps {
  authUser: AuthUser;
}

function formatLastLogin(iso?: string | null, hasSignedIn?: boolean): string {
  if (!iso || hasSignedIn === false) {
    return "Awaiting Sign-In";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric"
  });
}

function getRoleSourceBadge(acc: ManagedAccount): { label: string; className: string } | null {
  switch (acc.roleSource) {
    case "owner":
      return null;
    case "superadmin":
      return {
        label: "Web Appointed",
        className: "border-purple-400/30 bg-purple-950/30 text-purple-300"
      };
    case "manual_admin":
      return {
        label: "Web Override",
        className: "border-amber-400/30 bg-amber-950/30 text-amber-300"
      };
    case "manual_revoked":
      return {
        label: "Web Revoked",
        className: "border-rose-400/30 bg-rose-950/30 text-rose-300"
      };
    case "discord_officer":
      return {
        label: "Discord Officer",
        className: "border-sky-400/30 bg-sky-950/30 text-sky-300"
      };
    default:
      return null;
  }
}

export function AdministratorManagementView({ authUser }: AdministratorManagementViewProps) {
  const isCallerGodAdmin = checkIsGodAdmin(authUser);
  const [accounts, setAccounts] = useState<ManagedAccount[]>([]);
  const [unregisteredMembers, setUnregisteredMembers] = useState<UnregisteredRosterMember[]>([]);
  const [summary, setSummary] = useState<DirectorySummary | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState<DirectoryFilter>("ALL");

  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (!pendingAction || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !isSubmitting) {
        setPendingAction(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [pendingAction, isSubmitting]);

  const visibleAccounts = useMemo(
    () => accounts.filter((acc) => !acc.isOwner && !checkIsGodAdmin(acc)),
    [accounts]
  );

  const fetchAccounts = async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/admin/roles", { cache: "no-store" });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to load accounts");
      }
      setAccounts(data.accounts || []);
      setUnregisteredMembers(data.unregisteredMembers || []);
      setSummary(data.summary || null);
    } catch (err: any) {
      setError(err?.message || "Failed to load administrator accounts");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchAccounts();
  }, []);

  const handleConfirmAction = async () => {
    if (!pendingAction) return;
    setIsSubmitting(true);
    setError(null);
    setSuccessMessage(null);

    try {
      if (pendingAction.kind === "merge_identity") {
        const res = await fetch("/api/admin/roles", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            targetAccountId: pendingAction.account.id
          })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          throw new Error(data.error || "Failed to merge account identity");
        }
        setSuccessMessage(
          data.message ||
            `Merged ${pendingAction.account.ign || pendingAction.account.username} with active roster Discord ID.`
        );
      } else if (pendingAction.kind === "preappoint_member") {
        const res = await fetch("/api/admin/roles", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            targetMemberId: pendingAction.member.memberId,
            newRole: pendingAction.newRole
          })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          throw new Error(data.error || "Failed to pre-appoint member");
        }
        setSuccessMessage(
          data.message ||
            `Pre-appointed ${pendingAction.member.ign} as ${
              pendingAction.newRole === "superadmin" ? "SuperAdmin" : "Admin"
            }.`
        );
      } else {
        const res = await fetch("/api/admin/roles", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            targetAccountId: pendingAction.account.id,
            newRole: pendingAction.newRole
          })
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          throw new Error(data.error || "Failed to update role");
        }

        const label =
          pendingAction.newRole === "discord_sync"
            ? "Discord Role Sync"
            : pendingAction.newRole === "superadmin"
            ? "SuperAdmin"
            : pendingAction.newRole === "admin"
            ? "Admin"
            : "Member";
        setSuccessMessage(
          `Updated ${pendingAction.account.ign || pendingAction.account.username} to ${label}.`
        );
      }

      setPendingAction(null);
      await fetchAccounts();
    } catch (err: any) {
      setError(err?.message || "Failed to apply administrator change");
    } finally {
      setIsSubmitting(false);
    }
  };

  const filteredAccounts = useMemo(() => {
    if (roleFilter === "NOT_SIGNED_IN") return [];
    const q = searchQuery.toLowerCase().trim();
    return visibleAccounts.filter((acc) => {
      if (roleFilter === "MISMATCH") {
        if (!acc.identityMismatch) return false;
      } else if (roleFilter !== "ALL" && acc.role !== roleFilter) {
        return false;
      }
      if (!q) return true;
      return (
        acc.username.toLowerCase().includes(q) ||
        acc.ign.toLowerCase().includes(q) ||
        acc.discordName.toLowerCase().includes(q) ||
        acc.discordId.toLowerCase().includes(q)
      );
    });
  }, [visibleAccounts, searchQuery, roleFilter]);

  const filteredUnregistered = useMemo(() => {
    if (roleFilter !== "NOT_SIGNED_IN") return [];
    const q = searchQuery.toLowerCase().trim();
    if (!q) return unregisteredMembers;
    return unregisteredMembers.filter(
      (m) =>
        m.ign.toLowerCase().includes(q) ||
        m.discordName.toLowerCase().includes(q) ||
        m.discordId.toLowerCase().includes(q) ||
        (m.memberClass || "").toLowerCase().includes(q)
    );
  }, [unregisteredMembers, searchQuery, roleFilter]);

  const stats = useMemo(() => {
    const superAdmins = visibleAccounts.filter((a) => a.role === "superadmin").length;
    const admins = visibleAccounts.filter((a) => a.role === "admin").length;
    const members = visibleAccounts.filter((a) => a.role === "member").length;
    const total = visibleAccounts.length;
    const activeRosterTotal = summary?.activeRosterTotal ?? 0;
    const activeRosterRegistered = summary?.activeRosterRegistered ?? 0;
    const notSignedInCount = summary?.notSignedInCount ?? unregisteredMembers.length;
    const mismatchCount =
      summary?.mismatchCount ?? visibleAccounts.filter((a) => Boolean(a.identityMismatch)).length;
    const adoptionPct =
      activeRosterTotal > 0 ? Math.round((activeRosterRegistered / activeRosterTotal) * 100) : 0;
    return {
      superAdmins,
      admins,
      members,
      total,
      activeRosterTotal,
      activeRosterRegistered,
      notSignedInCount,
      mismatchCount,
      adoptionPct
    };
  }, [visibleAccounts, unregisteredMembers, summary]);

  const renderAccountActions = (acc: ManagedAccount, compact = false) => {
    if (acc.isOwner || (!isCallerGodAdmin && acc.role === "superadmin")) {
      return <span className="text-[10px] text-slate-500 italic font-mono">—</span>;
    }
    const btnPad = compact ? "px-2 py-1 text-[11px]" : "px-2.5 py-1.5 text-[11px] min-h-[36px]";
    return (
      <div className={`flex flex-wrap items-center gap-1.5 ${compact ? "justify-end" : "pt-1 justify-end"}`}>
        {acc.identityMismatch && (
          <button
            type="button"
            onClick={() => setPendingAction({ kind: "merge_identity", account: acc })}
            className={`inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-950/30 ${btnPad} font-semibold text-emerald-300 hover:bg-emerald-900/50 hover:text-white transition`}
            title="Merge and rebind this account to the active roster Discord ID"
          >
            <GitMerge className="h-3 w-3" />
            Merge with Roster
          </button>
        )}
        {isCallerGodAdmin && acc.role !== "superadmin" && (
          <button
            type="button"
            onClick={() =>
              setPendingAction({ kind: "account_role", account: acc, newRole: "superadmin" })
            }
            className={`rounded border border-purple-500/40 bg-purple-950/30 ${btnPad} font-semibold text-purple-300 hover:bg-purple-900/50 hover:text-white transition`}
            title="Appoint as Web SuperAdmin (does not change Discord roles)"
          >
            Appoint SuperAdmin
          </button>
        )}
        {acc.role !== "admin" && (
          <button
            type="button"
            onClick={() =>
              setPendingAction({ kind: "account_role", account: acc, newRole: "admin" })
            }
            className={`rounded border border-amber-500/40 bg-amber-950/30 ${btnPad} font-semibold text-amber-300 hover:bg-amber-900/50 hover:text-white transition`}
            title="Set as Web Admin (does not change or require Discord Officer role)"
          >
            Set Admin
          </button>
        )}
        {acc.role !== "member" && (
          <button
            type="button"
            onClick={() =>
              setPendingAction({ kind: "account_role", account: acc, newRole: "member" })
            }
            className={`rounded border border-rose-500/30 bg-rose-950/20 ${btnPad} font-semibold text-rose-300 hover:bg-rose-900/40 hover:text-white transition`}
            title="Revoke administrative access on the web portal"
          >
            Revoke
          </button>
        )}
        {acc.roleOverride && (
          <button
            type="button"
            onClick={() =>
              setPendingAction({ kind: "account_role", account: acc, newRole: "discord_sync" })
            }
            className={`rounded border border-slate-700 bg-slate-900/70 ${btnPad} font-medium text-slate-300 hover:bg-slate-800 hover:text-white transition`}
            title="Clear manual web override and return to automatic Discord Officer role sync"
          >
            Sync Discord
          </button>
        )}
      </div>
    );
  };

  const renderUnregisteredActions = (m: UnregisteredRosterMember, compact = false) => {
    const btnPad = compact ? "px-2 py-1 text-[11px]" : "px-2.5 py-1.5 text-[11px] min-h-[36px]";
    return (
      <div className={`flex flex-wrap items-center gap-1.5 ${compact ? "justify-end" : "pt-1 justify-end"}`}>
        {isCallerGodAdmin && (
          <button
            type="button"
            onClick={() =>
              setPendingAction({ kind: "preappoint_member", member: m, newRole: "superadmin" })
            }
            className={`inline-flex items-center gap-1 rounded border border-purple-500/40 bg-purple-950/30 ${btnPad} font-semibold text-purple-300 hover:bg-purple-900/50 hover:text-white transition`}
            title="Pre-appoint as Web SuperAdmin before first login"
          >
            <UserPlus className="h-3 w-3" />
            Appoint SuperAdmin
          </button>
        )}
        <button
          type="button"
          onClick={() =>
            setPendingAction({ kind: "preappoint_member", member: m, newRole: "admin" })
          }
          className={`inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-950/30 ${btnPad} font-semibold text-amber-300 hover:bg-amber-900/50 hover:text-white transition`}
          title="Pre-appoint as Web Admin before first login (no Discord role required)"
        >
          <UserPlus className="h-3 w-3" />
          Set Admin
        </button>
      </div>
    );
  };

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="rounded border border-relic-500/40 bg-[#060a14] p-5 shadow-lg">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-purple-400" />
              <h2 className="text-lg font-bold text-white font-heading tracking-wide">
                Administrator Management
              </h2>
            </div>
            <p className="mt-1 text-xs text-slate-400">
              Manage web portal privileges, pre-appoint active guild members, and monitor portal onboarding. Web appointments never alter Discord roles.
            </p>
          </div>
          <button
            type="button"
            onClick={fetchAccounts}
            disabled={isLoading}
            className="inline-flex items-center gap-1.5 self-start rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-300 hover:text-white transition active:scale-95 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>

        {/* Overview Badges */}
        <div className="mt-4 grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
          <button
            type="button"
            onClick={() => setRoleFilter("superadmin")}
            className="rounded border border-purple-500/30 bg-purple-950/20 p-2.5 text-left hover:border-purple-400/60 transition"
          >
            <span className="text-[10px] uppercase font-bold text-purple-300">SuperAdmins</span>
            <div className="mt-0.5 text-lg font-mono font-bold text-white">{stats.superAdmins}</div>
            <div className="text-[10px] text-slate-400">Portal SuperAdmins</div>
          </button>
          <button
            type="button"
            onClick={() => setRoleFilter("admin")}
            className="rounded border border-amber-500/30 bg-amber-950/20 p-2.5 text-left hover:border-amber-400/60 transition"
          >
            <span className="text-[10px] uppercase font-bold text-amber-300">Admins</span>
            <div className="mt-0.5 text-lg font-mono font-bold text-white">{stats.admins}</div>
            <div className="text-[10px] text-slate-400">Web Overrides & Officers</div>
          </button>
          <button
            type="button"
            onClick={() => setRoleFilter("member")}
            className="rounded border border-blue-500/30 bg-blue-950/20 p-2.5 text-left hover:border-blue-400/60 transition"
          >
            <span className="text-[10px] uppercase font-bold text-blue-300">Signed-In Members</span>
            <div className="mt-0.5 text-lg font-mono font-bold text-white">{stats.members}</div>
            <div className="text-[10px] text-slate-400">
              {stats.activeRosterTotal > 0
                ? `${stats.activeRosterRegistered}/${stats.activeRosterTotal} Roster (${stats.adoptionPct}%)`
                : `${stats.total} Total Portal Accounts`}
            </div>
          </button>
          <button
            type="button"
            onClick={() => setRoleFilter("NOT_SIGNED_IN")}
            className="rounded border border-slate-800 bg-slate-900/40 p-2.5 text-left hover:border-slate-600 transition"
          >
            <span className="text-[10px] uppercase font-bold text-slate-400">Not Signed In Yet</span>
            <div className="mt-0.5 text-lg font-mono font-bold text-white">{stats.notSignedInCount}</div>
            <div className="text-[10px] text-slate-400">
              {stats.mismatchCount > 0
                ? `${stats.mismatchCount} Discord ID mismatch`
                : "Click to view or pre-appoint"}
            </div>
          </button>
        </div>
      </div>

      {/* Notifications */}
      {successMessage && (
        <div className="flex items-center gap-2 rounded border border-emerald-500/40 bg-emerald-950/30 p-3 text-xs text-emerald-300">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          <span>{successMessage}</span>
        </div>
      )}
      {error && (
        <div className="flex items-center gap-2 rounded border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-300">
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {/* Search and Filters */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
        <div className="relative flex-1 max-w-md">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
          <input
            id="admin-directory-search"
            name="adminDirectorySearch"
            type="text"
            autoComplete="off"
            aria-label="Search accounts by username, IGN, or Discord"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search by username, IGN, or Discord..."
            className="w-full rounded border border-slate-800 bg-[#090e1c] pl-9 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-purple-500 focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              { key: "ALL", label: `Signed-In (${stats.total})` },
              { key: "superadmin", label: `SuperAdmin (${stats.superAdmins})` },
              { key: "admin", label: `Admin (${stats.admins})` },
              { key: "member", label: `Member (${stats.members})` },
              { key: "NOT_SIGNED_IN", label: `Not Signed In (${stats.notSignedInCount})` }
            ] as const
          ).map((tab) => (
            <button
              key={tab.key}
              type="button"
              onClick={() => setRoleFilter(tab.key)}
              className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                roleFilter === tab.key
                  ? "bg-purple-600 text-white"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200"
              }`}
            >
              {tab.label}
            </button>
          ))}
          {stats.mismatchCount > 0 && (
            <button
              type="button"
              onClick={() => setRoleFilter("MISMATCH")}
              className={`rounded px-2.5 py-1 text-xs font-semibold transition ${
                roleFilter === "MISMATCH"
                  ? "bg-amber-600 text-white"
                  : "border border-amber-500/40 bg-amber-950/30 text-amber-300 hover:text-white"
              }`}
            >
              ID Mismatch ({stats.mismatchCount})
            </button>
          )}
        </div>
      </div>

      {/* Directory Table */}
      <div className="rounded border border-slate-800 bg-[#060a14] overflow-hidden shadow">
        {roleFilter === "NOT_SIGNED_IN" ? (
          <>
            {/* Mobile Unregistered Roster Cards */}
            <div className="md:hidden divide-y divide-slate-800/60">
              {isLoading && unregisteredMembers.length === 0 ? (
                <div className="p-6 text-center text-slate-500 font-mono text-xs">
                  Loading active roster...
                </div>
              ) : filteredUnregistered.length === 0 ? (
                <div className="p-6 text-center text-slate-500 font-mono text-xs">
                  All matching active roster members have already signed in.
                </div>
              ) : (
                filteredUnregistered.map((m) => (
                  <div key={`mobile-unreg-${m.memberId}`} className="p-3.5 space-y-2.5">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="font-semibold text-white text-sm truncate">{m.ign}</div>
                        <div className="text-[10px] text-slate-400 font-mono truncate">
                          {m.discordId ? `Discord ID: ${m.discordId}` : "No Discord ID"}
                        </div>
                      </div>
                      <span className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-medium text-slate-300 uppercase font-mono">
                        Not Signed In
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-xs text-slate-400 pt-1 border-t border-slate-800/40">
                      <span className="text-[11px] font-mono text-slate-400">
                        Discord: {m.discordName ? `@${m.discordName}` : "Mapped"}
                      </span>
                      <span className="text-[11px] text-slate-400">
                        Class: <span className="font-medium text-slate-200">{m.memberClass || "—"}</span>
                      </span>
                    </div>
                    {renderUnregisteredActions(m, false)}
                  </div>
                ))
              )}
            </div>

            {/* Desktop Unregistered Roster Table */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 bg-slate-900/80 font-mono text-[11px] uppercase text-slate-400">
                  <tr>
                    <th className="p-3">Active Roster Member</th>
                    <th className="p-3">Discord Identity</th>
                    <th className="p-3">Roster Class</th>
                    <th className="p-3">Portal Status</th>
                    <th className="p-3 text-right">Pre-Appoint Role</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {isLoading && unregisteredMembers.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="p-6 text-center text-slate-500 font-mono">
                        Loading active roster...
                      </td>
                    </tr>
                  ) : filteredUnregistered.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="p-6 text-center text-slate-500 font-mono">
                        All matching active roster members have already signed in.
                      </td>
                    </tr>
                  ) : (
                    filteredUnregistered.map((m) => (
                      <tr key={m.memberId} className="hover:bg-slate-900/40 transition">
                        <td className="p-3">
                          <div className="font-semibold text-white">{m.ign}</div>
                          <div className="text-[10px] text-emerald-400 font-mono">Active Roster</div>
                        </td>
                        <td className="p-3 text-slate-300">
                          {m.discordName ? <div>@{m.discordName}</div> : null}
                          <div className="text-[10px] text-slate-500 font-mono">
                            {m.discordId || "Unmapped"}
                          </div>
                        </td>
                        <td className="p-3 text-slate-300">
                          {m.memberClass ? (
                            <span className="font-medium text-slate-200">{m.memberClass}</span>
                          ) : (
                            <span className="text-slate-500 italic">—</span>
                          )}
                        </td>
                        <td className="p-3">
                          <span className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-medium text-slate-300 uppercase font-mono">
                            Not Signed In Yet
                          </span>
                        </td>
                        <td className="p-3 text-right">{renderUnregisteredActions(m, true)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <>
            {/* Mobile Accounts Cards */}
            <div className="md:hidden divide-y divide-slate-800/60">
              {isLoading && accounts.length === 0 ? (
                <div className="p-6 text-center text-slate-500 font-mono text-xs">
                  Loading accounts...
                </div>
              ) : filteredAccounts.length === 0 ? (
                <div className="p-6 text-center text-slate-500 font-mono text-xs">
                  No matching accounts found.
                </div>
              ) : (
                filteredAccounts.map((acc) => {
                  const sourceBadge = getRoleSourceBadge(acc);
                  return (
                    <div key={`mobile-${acc.id}`} className="p-3.5 space-y-2.5">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="font-semibold text-white text-sm truncate">
                            {acc.ign || acc.username}
                          </div>
                          <div className="text-[10px] text-slate-400 font-mono truncate">
                            @{acc.username}
                          </div>
                        </div>
                        <div className="shrink-0 flex flex-col items-end gap-1">
                          {acc.role === "superadmin" ? (
                            <span className="inline-flex items-center gap-1 rounded border border-purple-400/40 bg-purple-500/15 px-2 py-0.5 text-[10px] font-bold text-purple-300 uppercase font-mono">
                              <Shield className="h-3 w-3 text-purple-400" />
                              SuperAdmin
                            </span>
                          ) : acc.role === "admin" ? (
                            <span className="inline-flex items-center gap-1 rounded border border-amber-400/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-300 uppercase font-mono">
                              <Shield className="h-3 w-3 text-amber-400" />
                              Admin
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded border border-blue-400/30 bg-blue-500/10 px-2 py-0.5 text-[10px] font-medium text-blue-300 uppercase font-mono">
                              Member
                            </span>
                          )}
                          {sourceBadge && (
                            <span
                              className={`rounded border px-1.5 py-0.5 text-[9px] font-mono uppercase ${sourceBadge.className}`}
                            >
                              {sourceBadge.label}
                            </span>
                          )}
                        </div>
                      </div>

                      {acc.identityMismatch && (
                        <div className="rounded border border-amber-500/40 bg-amber-950/30 p-2 text-[11px] text-amber-200">
                          Discord ID mismatch with active roster ({acc.identityMismatch.memberDiscordId}). Click <strong>Merge with Roster</strong> to bind.
                        </div>
                      )}

                      <div className="flex items-center justify-between text-xs text-slate-400 pt-1 border-t border-slate-800/40">
                        <span className="text-[11px] font-mono text-slate-400">
                          Discord:{" "}
                          {acc.discordName ? (
                            `@${acc.discordName}`
                          ) : (
                            <span className="text-slate-500 italic">Unbound</span>
                          )}
                        </span>
                        <span className="text-[11px] text-slate-400">
                          Last Login:{" "}
                          <span className="font-mono text-slate-200">
                            {formatLastLogin(acc.lastLoginAt, acc.hasSignedIn)}
                          </span>
                        </span>
                      </div>

                      {renderAccountActions(acc, false)}
                    </div>
                  );
                })
              )}
            </div>

            {/* Desktop Table */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 bg-slate-900/80 font-mono text-[11px] uppercase text-slate-400">
                  <tr>
                    <th className="p-3">User & IGN</th>
                    <th className="p-3">Discord & Roster</th>
                    <th className="p-3">Roster Class</th>
                    <th className="p-3">Current Role</th>
                    <th className="p-3">Last Login</th>
                    <th className="p-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {isLoading && accounts.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="p-6 text-center text-slate-500 font-mono">
                        Loading accounts...
                      </td>
                    </tr>
                  ) : filteredAccounts.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="p-6 text-center text-slate-500 font-mono">
                        No matching accounts found.
                      </td>
                    </tr>
                  ) : (
                    filteredAccounts.map((acc) => {
                      const sourceBadge = getRoleSourceBadge(acc);
                      return (
                        <tr key={acc.id} className="hover:bg-slate-900/40 transition">
                          <td className="p-3">
                            <div className="font-semibold text-white">{acc.ign || acc.username}</div>
                            <div className="text-[10px] text-slate-400 font-mono">@{acc.username}</div>
                          </td>
                          <td className="p-3 text-slate-300">
                            <div>
                              {acc.discordName ? (
                                <span>@{acc.discordName}</span>
                              ) : (
                                <span className="text-slate-500 italic">Unbound</span>
                              )}
                            </div>
                            {acc.identityMismatch ? (
                              <span className="mt-0.5 inline-block rounded border border-amber-500/40 bg-amber-950/30 px-1.5 py-0.5 text-[9px] font-mono text-amber-300">
                                Discord ID Mismatch → {acc.identityMismatch.memberDiscordId}
                              </span>
                            ) : acc.memberStatus === "Active" ? (
                              <span className="text-[10px] text-emerald-400/80 font-mono">Active Roster</span>
                            ) : acc.memberStatus ? (
                              <span className="text-[10px] text-amber-400/80 font-mono">
                                {acc.memberStatus}
                              </span>
                            ) : null}
                          </td>
                          <td className="p-3 text-slate-300">
                            {acc.memberClass ? (
                              <span className="font-medium text-slate-200">{acc.memberClass}</span>
                            ) : (
                              <span className="text-slate-500 italic">—</span>
                            )}
                          </td>
                          <td className="p-3">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {acc.role === "superadmin" ? (
                                <span className="inline-flex items-center gap-1 rounded border border-purple-400/40 bg-purple-500/15 px-2 py-0.5 text-[10px] font-bold text-purple-300 uppercase font-mono">
                                  <Shield className="h-3 w-3 text-purple-400" />
                                  SuperAdmin
                                </span>
                              ) : acc.role === "admin" ? (
                                <span className="inline-flex items-center gap-1 rounded border border-amber-400/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-300 uppercase font-mono">
                                  <Shield className="h-3 w-3 text-amber-400" />
                                  Admin
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 rounded border border-blue-400/30 bg-blue-500/10 px-2 py-0.5 text-[10px] font-medium text-blue-300 uppercase font-mono">
                                  Member
                                </span>
                              )}
                              {sourceBadge && (
                                <span
                                  className={`rounded border px-1.5 py-0.5 text-[9px] font-mono uppercase ${sourceBadge.className}`}
                                >
                                  {sourceBadge.label}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="p-3 font-mono text-[11px] text-slate-400">
                            {formatLastLogin(acc.lastLoginAt, acc.hasSignedIn)}
                          </td>
                          <td className="p-3 text-right">{renderAccountActions(acc, true)}</td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>

      {/* Confirmation Modal */}
      {pendingAction && (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4">
          <div className="w-full max-w-md rounded-lg border border-purple-500/40 bg-[#090e1c] p-4 sm:p-5 shadow-2xl space-y-4 max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-5 w-5 text-amber-400" />
                <h3 className="font-bold text-white text-sm">
                  {pendingAction.kind === "merge_identity"
                    ? "Confirm Account Identity Merge"
                    : pendingAction.kind === "preappoint_member"
                    ? "Confirm Pre-Appointment"
                    : "Confirm Role Change"}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setPendingAction(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {pendingAction.kind === "merge_identity" ? (
              <div className="space-y-3 text-xs text-slate-300">
                <p>
                  Rebind <strong className="text-white">{pendingAction.account.ign}</strong> (
                  <code>@{pendingAction.account.username}</code>) to the active guild roster Discord ID{" "}
                  <code className="text-emerald-300">
                    {pendingAction.account.identityMismatch?.memberDiscordId}
                  </code>
                  ?
                </p>
                <div className="rounded border border-slate-800 bg-slate-900/60 p-3 text-[11px] text-slate-300 space-y-1">
                  <div>
                    • Preserves the same portal account (<code>@{pendingAction.account.username}</code>).
                  </div>
                  <div>
                    • Invalidates old sessions and clears any stale password so only the mapped Discord user can sign in.
                  </div>
                </div>
              </div>
            ) : pendingAction.kind === "preappoint_member" ? (
              <div className="space-y-3 text-xs text-slate-300">
                <p>
                  Pre-appoint active guild member{" "}
                  <strong className="text-white">{pendingAction.member.ign}</strong> as{" "}
                  <strong className="text-purple-300 uppercase">{pendingAction.newRole}</strong>?
                </p>
                <div className="rounded border border-amber-500/30 bg-amber-950/20 p-2.5 text-[11px] text-amber-200">
                  <ShieldCheck className="h-4 w-4 text-amber-400 inline mr-1.5" />
                  Website-only appointment — this will NOT add or require any Discord Officer role. Their privilege activates automatically as soon as they sign in.
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-xs text-slate-300">
                <p>
                  Are you sure you want to update{" "}
                  <strong className="text-white">
                    {pendingAction.account.ign || pendingAction.account.username}
                  </strong>
                  ?
                </p>

                <div className="rounded border border-slate-800 bg-slate-900/60 p-3 flex items-center justify-between">
                  <div>
                    <span className="text-[10px] text-slate-500 uppercase font-mono block">
                      Current Role
                    </span>
                    <span className="font-bold text-amber-300 uppercase">
                      {pendingAction.account.role}
                    </span>
                  </div>
                  <div className="text-slate-500">→</div>
                  <div>
                    <span className="text-[10px] text-slate-500 uppercase font-mono block">
                      New Setting
                    </span>
                    <span className="font-bold text-purple-300 uppercase">
                      {pendingAction.newRole === "discord_sync"
                        ? "Discord Sync"
                        : pendingAction.newRole}
                    </span>
                  </div>
                </div>

                {(pendingAction.newRole === "superadmin" || pendingAction.newRole === "admin") && (
                  <div className="rounded border border-purple-500/30 bg-purple-950/20 p-2.5 text-[11px] text-purple-200">
                    <ShieldAlert className="h-4 w-4 text-purple-400 inline mr-1.5" />
                    Website-only privilege — this does NOT modify or require any Discord server role.
                  </div>
                )}

                {pendingAction.newRole === "member" && (
                  <div className="rounded border border-rose-500/30 bg-rose-950/20 p-2.5 text-[11px] text-rose-200">
                    <UserX className="h-4 w-4 text-rose-400 inline mr-1.5" />
                    This immediately revokes all web administrative permissions (even if they hold a Discord Officer role) and invalidates active sessions.
                  </div>
                )}
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => setPendingAction(null)}
                className="rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-300 hover:text-white"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isSubmitting}
                onClick={handleConfirmAction}
                className="rounded border border-purple-500 bg-purple-600 px-4 py-1.5 text-xs font-semibold text-white shadow hover:bg-purple-500 active:scale-95 disabled:opacity-50"
              >
                {isSubmitting ? "Applying..." : "Confirm"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
