"use client";

import React, { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Check,
  ChevronDown,
  Eye,
  EyeOff,
  Filter,
  Loader2,
  Pencil,
  RefreshCw,
  Search,
  Shield,
  Trash2,
  Upload,
  Users,
  X
} from "lucide-react";
import { GuildImportModal } from "./GuildImportModal";
import { PilotRegistryModal } from "./PilotRegistryModal";
import type { AuthUser } from "@/src/lib/auth";
import type {
  ClassBenchmark,
  ClassName,
  Member,
  RosterRaid,
  WarMode
} from "@/src/types";
import {
  formatNumber,
  rankMembersByClass,
  scoreAllMembers
} from "@/src/lib/scoring";
import { trackActivity } from "@/src/lib/telemetry";
import {
  ClassBadge,
  ClassIcon,
  classNameTextStyles,
  classStyles,
  cx,
  formatClassLabel,
  getClassBuildOptions,
  getClassBuildType,
  getClassRole,
  gradeStyles,
  memberStatusOptions,
  MemberName,
  PrimaryButton
} from "@/src/features/shared/class-styles";
import { MemberDetailModal } from "@/src/features/shared/MemberDetailModal";

export type MemberSortField = "default" | "ign" | "class" | "benchmark";

export function SortIndicator({
  field,
  currentField,
  direction
}: {
  field: "ign" | "class" | "benchmark";
  currentField: MemberSortField;
  direction: "asc" | "desc";
}) {
  const isActive = currentField === field;
  if (!isActive) {
    return (
      <ArrowUpDown className="h-3.5 w-3.5 text-slate-500/50 group-hover:text-slate-300 transition-colors shrink-0" />
    );
  }
  return direction === "asc" ? (
    <ArrowUp className="h-3.5 w-3.5 text-blue-400 stroke-[2.5] transition-colors shrink-0" />
  ) : (
    <ArrowDown className="h-3.5 w-3.5 text-blue-400 stroke-[2.5] transition-colors shrink-0" />
  );
}

export interface MemberDeleteModalProps {
  isOpen: boolean;
  member: Member | null;
  onClose: () => void;
  onConfirm: () => Promise<void>;
  isProcessing: boolean;
  error: string | null;
}

export function MemberDeleteModal({
  isOpen,
  member,
  onClose,
  onConfirm,
  isProcessing,
  error
}: MemberDeleteModalProps) {
  if (!isOpen || !member) return null;

  const isSessionError = error && (error.includes("expired") || error.includes("unauthenticated") || error.includes("401"));

  return (
    <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4 overflow-y-auto">
      <div className="w-full max-w-md border border-rose-500/40 bg-slate-950 shadow-2xl shadow-rose-950/40 rounded-lg overflow-hidden animate-in fade-in zoom-in-95 duration-150">
        <div className="flex items-center justify-between border-b border-rose-500/20 bg-rose-950/20 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Trash2 className="h-5 w-5 text-rose-400" />
            <h3 className="font-heading text-sm font-bold uppercase tracking-wider text-rose-200">
              Confirm Member Deletion
            </h3>
          </div>
          <button
            onClick={onClose}
            disabled={isProcessing}
            className="text-slate-400 hover:text-white transition disabled:opacity-50"
            aria-label="Close dialog"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          {error && (
            <div className="border border-rose-500/50 bg-rose-950/30 p-3 text-xs text-rose-300 rounded space-y-2">
              <div className="flex items-start gap-2">
                <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
              {isSessionError && (
                <div className="pt-2 border-t border-rose-500/20 flex items-center justify-end">
                  <a
                    href="/"
                    className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-300 hover:text-amber-200 underline"
                  >
                    Sign in again ➔
                  </a>
                </div>
              )}
            </div>
          )}

          <div className="rounded border border-slate-800 bg-slate-900/60 p-3.5 space-y-2.5">
            <div className="flex items-center justify-between">
              <div className="font-heading font-bold text-base text-white">{member.ign}</div>
              <ClassBadge className={member.mainClass} />
            </div>
            <div className="flex items-center justify-between text-xs text-slate-400">
              <span>Status: <strong className="text-slate-200">{member.status}</strong></span>
              <span>Rank: <strong className="text-slate-200">{member.rank}</strong></span>
            </div>
          </div>

          <div className="rounded border border-rose-900/40 bg-rose-950/20 p-3 text-xs text-rose-300 space-y-1">
            <div className="font-semibold text-rose-200">Warning: Permanent Action</div>
            <p className="text-[11px] text-rose-300/90 leading-relaxed">
              Remove this member from the guild roster?
            </p>
          </div>

          <div className="flex items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={isProcessing}
              className="px-4 py-2 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-700 rounded transition disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onConfirm}
              disabled={isProcessing}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-bold text-white bg-rose-600 hover:bg-rose-500 rounded transition shadow-lg shadow-rose-950/50 disabled:opacity-50"
            >
              {isProcessing ? (
                <>
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                  <span>Deleting...</span>
                </>
              ) : (
                <>
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>Delete Member</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export interface MemberStatusModalProps {
  isOpen: boolean;
  target: { member: Member; targetStatus: Member["status"] } | null;
  onClose: () => void;
  onConfirm: () => Promise<void>;
  isProcessing: boolean;
  error: string | null;
}

export function MemberStatusModal({
  isOpen,
  target,
  onClose,
  onConfirm,
  isProcessing,
  error
}: MemberStatusModalProps) {
  if (!isOpen || !target) return null;

  const { member, targetStatus } = target;
  const isSessionError = error && (error.includes("expired") || error.includes("unauthenticated") || error.includes("401"));

  const currentStyles =
    member.status === "Active"
      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
      : member.status === "Inactive"
      ? "border-amber-500/40 bg-amber-500/10 text-amber-300"
      : "border-slate-600 bg-slate-800 text-slate-300";

  const nextStyles =
    targetStatus === "Active"
      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
      : targetStatus === "Inactive"
      ? "border-amber-500/40 bg-amber-500/10 text-amber-300"
      : "border-slate-600 bg-slate-800 text-slate-300";

  return (
    <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4 overflow-y-auto">
      <div className="w-full max-w-md border border-cyan-500/40 bg-slate-950 shadow-2xl shadow-cyan-950/40 rounded-lg overflow-hidden animate-in fade-in zoom-in-95 duration-150">
        <div className="flex items-center justify-between border-b border-cyan-500/20 bg-cyan-950/20 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <ArrowUpDown className="h-5 w-5 text-cyan-400" />
            <h3 className="font-heading text-sm font-bold uppercase tracking-wider text-cyan-200">
              Confirm Status Change
            </h3>
          </div>
          <button
            onClick={onClose}
            disabled={isProcessing}
            className="text-slate-400 hover:text-white transition disabled:opacity-50"
            aria-label="Close dialog"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          {error && (
            <div className="border border-rose-500/50 bg-rose-950/30 p-3 text-xs text-rose-300 rounded space-y-2">
              <div className="flex items-start gap-2">
                <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
              {isSessionError && (
                <div className="pt-2 border-t border-rose-500/20 flex items-center justify-end">
                  <a
                    href="/"
                    className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-300 hover:text-amber-200 underline"
                  >
                    Sign in again ➔
                  </a>
                </div>
              )}
            </div>
          )}

          <div className="rounded border border-slate-800 bg-slate-900/60 p-3.5 space-y-3">
            <div className="flex items-center justify-between">
              <div className="font-heading font-bold text-base text-white">{member.ign}</div>
              <ClassBadge className={member.mainClass} />
            </div>
            <div className="flex items-center justify-center gap-3 py-2 border-t border-b border-slate-800/80">
              <span className={cx("rounded border px-2.5 py-1 text-xs font-semibold", currentStyles)}>
                {member.status}
              </span>
              <span className="text-slate-500 text-sm font-bold">➔</span>
              <span className={cx("rounded border px-2.5 py-1 text-xs font-bold ring-1 ring-cyan-500/40", nextStyles)}>
                {targetStatus}
              </span>
            </div>
            <div className="text-xs text-slate-400 flex justify-between">
              <span>Rank: <strong className="text-slate-200">{member.rank}</strong></span>
              <span>Role: <strong className="text-slate-200">{member.buildType || member.role}</strong></span>
            </div>
          </div>

          <div className="rounded border border-cyan-900/40 bg-cyan-950/20 p-3 text-xs text-cyan-300 space-y-1">
            <div className="font-semibold text-cyan-200">Roster & Operational Impact</div>
            <p className="text-[11px] text-cyan-300/90 leading-relaxed">
              {targetStatus === "Active"
                ? "Activating this member makes them eligible for automated raid roster placement, attendance tracking, and benchmark scoring."
                : "Setting this member to Inactive or Retired excludes them from roster recommendations and marks their guild attendance on hold."}
            </p>
          </div>

          <div className="flex items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={isProcessing}
              className="px-4 py-2 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-700 rounded transition disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onConfirm}
              disabled={isProcessing}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-bold text-white bg-cyan-600 hover:bg-cyan-500 rounded transition shadow-lg shadow-cyan-950/50 disabled:opacity-50"
            >
              {isProcessing ? (
                <>
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                  <span>Updating...</span>
                </>
              ) : (
                <>
                  <Check className="h-3.5 w-3.5" />
                  <span>Update Status</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export interface AddMemberPayload {
  ign: string;
  mainClass: ClassName;
  discord?: string;
  discordId?: string;
  rank?: Member["rank"];
  status?: Member["status"];
  mainTeamAssignment?: Member["mainTeamAssignment"];
}

export interface AddMemberModalProps {
  isOpen: boolean;
  onClose: () => void;
  onAddMember: (payload: AddMemberPayload) => Promise<{ success: boolean; error?: string } | void>;
}

export function AddMemberModal({
  isOpen,
  onClose,
  onAddMember
}: AddMemberModalProps) {
  const [ign, setIgn] = useState("");
  const [mainClass, setMainClass] = useState<ClassName>("Lord Knight");
  const [discord, setDiscord] = useState("");
  const [discordId, setDiscordId] = useState("");
  const [rank, setRank] = useState<Member["rank"]>("Member");
  const [status, setStatus] = useState<Member["status"]>("Active");
  const [mainTeamAssignment, setMainTeamAssignment] = useState<Member["mainTeamAssignment"]>("Bench");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ign.trim()) {
      setError("In-Game Name (IGN) is required.");
      return;
    }

    setIsSubmitting(true);
    setError(null);

    try {
      const result = await onAddMember({
        ign: ign.trim(),
        mainClass,
        discord: discord.trim() || undefined,
        discordId: discordId.trim() || undefined,
        rank,
        status,
        mainTeamAssignment
      });
      if (result && !result.success) {
        setError(result.error || "Failed to create member");
        return;
      }
      onClose();
      setIgn("");
      setDiscord("");
      setDiscordId("");
      setStatus("Active");
      setMainTeamAssignment("Bench");
    } catch (err: any) {
      setError(err?.message || "Failed to create member");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4 overflow-y-auto">
      <div className="w-full max-w-lg border border-slate-700 bg-slate-950 shadow-2xl rounded-lg max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] flex flex-col overflow-hidden animate-in fade-in zoom-in-95 duration-150">
        <div className="flex items-center justify-between border-b border-slate-800 px-4 sm:px-5 py-3 sm:py-4 shrink-0">
          <div className="flex items-center gap-2.5">
            <Users className="h-5 w-5 text-cyan-400" />
            <h3 className="text-sm font-bold uppercase tracking-wider text-white">Add Guild Member</h3>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white transition">
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-4 sm:p-5 space-y-4 overflow-y-auto flex-1">
          {error && (
            <div className="border border-rose-500/50 bg-rose-950/20 p-2.5 text-xs text-rose-300">
              {error}
            </div>
          )}

          <div>
            <label htmlFor="create-member-ign" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
              Official In-Game Name (IGN) *
            </label>
            <input
              id="create-member-ign"
              name="createMemberIgn"
              type="text"
              autoComplete="off"
              required
              value={ign}
              onChange={(e) => setIgn(e.target.value)}
              placeholder="e.g. Kalbocetamol"
              className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-cyan-500 focus:outline-none"
              autoFocus
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="create-member-main-class" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                Main Class
              </label>
              <select
                id="create-member-main-class"
                name="createMemberMainClass"
                value={mainClass}
                onChange={(e) => setMainClass(e.target.value as ClassName)}
                className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white focus:border-cyan-500 focus:outline-none"
              >
                {(Object.keys(classStyles) as ClassName[]).map((c) => (
                  <option key={c} value={c} className="bg-slate-900 text-white">
                    {c}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="create-member-status" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                Initial Status
              </label>
              <select
                id="create-member-status"
                name="createMemberStatus"
                value={status}
                onChange={(e) => setStatus(e.target.value as Member["status"])}
                className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white focus:border-cyan-500 focus:outline-none"
              >
                <option value="Active" className="bg-slate-900 text-white">Active</option>
                <option value="Inactive" className="bg-slate-900 text-white">Inactive</option>
                <option value="Retired" className="bg-slate-900 text-white">Retired</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="create-member-discord" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                Discord Tag / Username
              </label>
              <input
                id="create-member-discord"
                name="createMemberDiscord"
                type="text"
                autoComplete="off"
                value={discord}
                onChange={(e) => setDiscord(e.target.value)}
                placeholder="e.g. kalbo"
                className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="create-member-discord-id" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                Discord User ID (Optional)
              </label>
              <input
                id="create-member-discord-id"
                name="createMemberDiscordId"
                type="text"
                autoComplete="off"
                value={discordId}
                onChange={(e) => setDiscordId(e.target.value)}
                placeholder="18-digit numeric ID"
                className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-cyan-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="create-member-rank" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                Rank
              </label>
              <select
                id="create-member-rank"
                name="createMemberRank"
                value={rank}
                onChange={(e) => setRank(e.target.value as Member["rank"])}
                className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white focus:border-cyan-500 focus:outline-none"
              >
                <option value="Member" className="bg-slate-900 text-white">Member</option>
                <option value="Leadership" className="bg-slate-900 text-white">Leadership</option>
              </select>
            </div>

            <div>
              <label htmlFor="create-member-war-team" className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
                War Team Assignment
              </label>
              <select
                id="create-member-war-team"
                name="createMemberWarTeam"
                value={mainTeamAssignment}
                onChange={(e) => setMainTeamAssignment(e.target.value as any)}
                className="w-full border border-slate-800 bg-[#060a14] px-3 py-2 text-xs text-white focus:border-cyan-500 focus:outline-none"
              >
                <option value="Elite" className="bg-slate-900 text-white">Elite</option>
                <option value="Sub Raid 1" className="bg-slate-900 text-white">Sub Raid 1</option>
                <option value="Sub Raid 2" className="bg-slate-900 text-white">Sub Raid 2</option>
                <option value="Bench" className="bg-slate-900 text-white">Bench</option>
              </select>
            </div>
          </div>

          <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-semibold uppercase tracking-wider text-slate-400 hover:text-white transition"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSubmitting || !ign.trim()}
              className="flex items-center gap-2 border border-cyan-500/60 bg-cyan-500/20 px-4 py-2 text-xs font-bold uppercase tracking-wider text-cyan-200 hover:bg-cyan-500/30 transition disabled:opacity-50"
            >
              {isSubmitting ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
              <span>Create Member</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export interface JobChangeQueueModalProps {
  isOpen: boolean;
  onClose: () => void;
  requests: any[];
  onApprove: (id: string, ign: string, newClass: string) => Promise<{ success: boolean; error?: string }>;
  onDecline: (id: string) => Promise<{ success: boolean; error?: string }>;
  isLoading: boolean;
  totalPending?: number | null;
  hasMorePending?: boolean;
  onLoadMore?: () => Promise<void>;
  isLoadingMore?: boolean;
}

export function JobChangeQueueModal({
  isOpen,
  onClose,
  requests,
  onApprove,
  onDecline,
  isLoading,
  totalPending,
  hasMorePending,
  onLoadMore,
  isLoadingMore
}: JobChangeQueueModalProps) {
  const [confirmAction, setConfirmAction] = useState<{
    type: "approve" | "decline";
    id: string;
    ign: string;
    currentClass?: string;
    newClass?: string;
    reason?: string;
  } | null>(null);
  const [isSubmittingAction, setIsSubmittingAction] = useState(false);
  const [actionNotice, setActionNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (confirmAction) {
          setConfirmAction(null);
          setActionNotice(null);
        } else {
          onClose();
        }
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose, confirmAction]);

  if (!isOpen) return null;

  const executeConfirm = async () => {
    if (!confirmAction) return;
    try {
      setIsSubmittingAction(true);
      setActionNotice(null);
      let res: { success: boolean; error?: string };
      if (confirmAction.type === "approve") {
        res = await onApprove(confirmAction.id, confirmAction.ign, confirmAction.newClass || "");
      } else {
        res = await onDecline(confirmAction.id);
      }
      if (res.success) {
        setActionNotice({
          type: "success",
          text: confirmAction.type === "approve"
            ? `Successfully approved ${confirmAction.ign}'s transition to ${confirmAction.newClass}! Live synced across database & Discord.`
            : `Successfully declined ${confirmAction.ign}'s class change request.`
        });
        setTimeout(() => {
          setConfirmAction(null);
          setActionNotice(null);
        }, 1200);
      } else {
        setActionNotice({ type: "error", text: res.error || "Action failed." });
      }
    } catch (err: any) {
      setActionNotice({ type: "error", text: err.message || "An unexpected error occurred." });
    } finally {
      setIsSubmittingAction(false);
    }
  };

  return (
    <div
      style={{ margin: 0 }}
      onClick={onClose}
      className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4 overflow-y-auto cursor-pointer"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="relative w-full max-w-4xl max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] flex flex-col border border-slate-700 bg-slate-950 shadow-2xl rounded-lg overflow-hidden cursor-default"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 shrink-0">
          <div className="flex items-center gap-2.5">
            <Shield className="h-5 w-5 text-indigo-400" />
            <div>
              <h3 className="text-sm font-bold uppercase tracking-wider text-white">
                Class Change Approval Queue
              </h3>
              <p className="text-[11px] text-slate-400">
                Approvals synchronize live across database, Discord roles, and audit channels.
                {typeof totalPending === "number" ? (
                  <span className="ml-2 font-mono text-indigo-300 font-semibold">
                    ({requests.filter((r) => r.status === "pending").length} of {totalPending} pending requests loaded)
                  </span>
                ) : null}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-400 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Content Table */}
        <div className="flex-1 overflow-y-auto p-4">
          {requests.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">
              No class change requests found.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border border-slate-800">
                <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Submitted</th>
                    <th className="px-3 py-2">Member</th>
                    <th className="px-3 py-2">Class Transition</th>
                    <th className="px-3 py-2">Reason</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2 text-right">Officer Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono text-slate-300">
                  {requests.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-900/40">
                      <td className="px-3 py-2 text-slate-500 text-[10px]">
                        {new Date(r.created_at).toLocaleDateString()}
                      </td>
                      <td className="px-3 py-2 font-sans font-semibold text-white">
                        {r.ign}
                      </td>
                      <td className="px-3 py-2">
                        <span className="text-slate-400">{r.current_class}</span>
                        <span className="mx-1.5 text-indigo-400">➔</span>
                        <span className="font-bold text-white">{r.requested_class}</span>
                      </td>
                      <td className="px-3 py-2 font-sans italic text-slate-300 max-w-xs truncate" title={r.reason}>
                        {r.reason}
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={cx(
                            "rounded px-2 py-0.5 text-[10px] font-semibold uppercase",
                            r.status === "approved"
                              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                              : r.status === "rejected"
                              ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                              : r.status === "auto_approved_ult"
                              ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                              : "bg-indigo-500/20 text-indigo-300 border border-indigo-500/40 animate-pulse"
                          )}
                        >
                          {r.status === "auto_approved_ult" ? "Ult Swap" : r.status}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-right">
                        {r.status === "pending" ? (
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              onClick={() => {
                                setActionNotice(null);
                                setConfirmAction({
                                  type: "approve",
                                  id: r.id,
                                  ign: r.ign,
                                  currentClass: r.current_class,
                                  newClass: r.requested_class,
                                  reason: r.reason
                                });
                              }}
                              className="rounded border border-emerald-500/60 bg-emerald-600/20 hover:bg-emerald-600/40 text-emerald-200 px-2.5 py-1 text-xs font-semibold transition"
                            >
                              Approve
                            </button>
                            <button
                              onClick={() => {
                                setActionNotice(null);
                                setConfirmAction({
                                  type: "decline",
                                  id: r.id,
                                  ign: r.ign,
                                  currentClass: r.current_class,
                                  newClass: r.requested_class,
                                  reason: r.reason
                                });
                              }}
                              className="rounded border border-slate-700 bg-slate-800 hover:bg-rose-900/30 text-slate-300 hover:text-rose-200 px-2 py-1 text-xs transition"
                            >
                              Decline
                            </button>
                          </div>
                        ) : (
                          <span className="text-[10px] text-slate-500">
                            {r.reviewed_by ? `By ${r.reviewed_by}` : "Completed"}
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {hasMorePending && onLoadMore ? (
                <div className="mt-4 flex items-center justify-center border-t border-slate-800/80 pt-3">
                  <button
                    type="button"
                    onClick={onLoadMore}
                    disabled={isLoadingMore}
                    className="flex items-center gap-2 rounded border border-indigo-500/40 bg-indigo-500/10 px-4 py-1.5 text-xs font-semibold text-indigo-300 hover:bg-indigo-500/20 disabled:opacity-50 transition"
                  >
                    {isLoadingMore ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        <span>Loading more requests...</span>
                      </>
                    ) : (
                      <>
                        <span>Load More Pending Requests</span>
                        {typeof totalPending === "number" ? (
                          <span className="rounded bg-indigo-500/30 px-1.5 py-0.5 text-[10px] text-indigo-200">
                            {Math.max(0, totalPending - requests.filter((r) => r.status === "pending").length)} remaining
                          </span>
                        ) : null}
                      </>
                    )}
                  </button>
                </div>
              ) : null}
            </div>
          )}
        </div>

        {/* In-App Confirmation & Status Modal */}
        {confirmAction ? (
          <div style={{ margin: 0 }} className="absolute inset-0 z-30 m-0 flex items-center justify-center bg-black/85 p-4">
            <div className="w-full max-w-md border border-slate-700 bg-slate-900 p-5 shadow-2xl rounded-lg">
              <div className="flex items-center gap-3 mb-3">
                <div
                  className={cx(
                    "flex h-10 w-10 items-center justify-center rounded-full border shrink-0",
                    confirmAction.type === "approve"
                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-400"
                      : "border-rose-500/40 bg-rose-500/15 text-rose-400"
                  )}
                >
                  {confirmAction.type === "approve" ? (
                    <Shield className="h-5 w-5" />
                  ) : (
                    <AlertTriangle className="h-5 w-5" />
                  )}
                </div>
                <div>
                  <h4 className="text-sm font-bold text-white uppercase tracking-wider">
                    {confirmAction.type === "approve"
                      ? "Confirm Class Change Approval"
                      : "Confirm Request Decline"}
                  </h4>
                  <p className="text-xs text-slate-400">
                    {confirmAction.type === "approve"
                      ? "Approve member class transition"
                      : "Decline member class change"}
                  </p>
                </div>
              </div>

              <div className="rounded border border-slate-800 bg-slate-950/80 p-3 mb-4 space-y-1.5 text-xs">
                <div className="flex justify-between">
                  <span className="text-slate-400">Member:</span>
                  <span className="font-bold text-white">{confirmAction.ign}</span>
                </div>
                {confirmAction.type === "approve" && (
                  <div className="flex justify-between items-center">
                    <span className="text-slate-400">Transition:</span>
                    <span className="font-mono text-indigo-300">
                      {confirmAction.currentClass}{" "}
                      <span className="text-slate-400">➔</span>{" "}
                      <span className="font-bold text-white">
                        {confirmAction.newClass}
                      </span>
                    </span>
                  </div>
                )}
                {confirmAction.reason && (
                  <div className="pt-1 border-t border-slate-800/80">
                    <span className="text-slate-500 block text-[11px] mb-0.5">
                      Submitted Reason:
                    </span>
                    <span className="italic text-slate-300 font-sans block">
                      {confirmAction.reason}
                    </span>
                  </div>
                )}
              </div>

              {actionNotice && (
                <div
                  className={cx(
                    "p-2.5 rounded mb-4 text-xs font-medium border flex items-center gap-2",
                    actionNotice.type === "success"
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                      : "border-rose-500/40 bg-rose-500/10 text-rose-300"
                  )}
                >
                  <span className="shrink-0">{actionNotice.type === "success" ? "✓" : "⚠️"}</span>
                  <div className="flex-1 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1.5">
                    <span>{actionNotice.text}</span>
                    {actionNotice.text.toLowerCase().includes("session") && (
                      <button
                        type="button"
                        onClick={() => {
                          if (typeof window !== "undefined") window.location.reload();
                        }}
                        className="underline font-bold text-amber-300 hover:text-white shrink-0 text-left"
                      >
                        Sign In Again ➔
                      </button>
                    )}
                  </div>
                </div>
              )}

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setConfirmAction(null);
                    setActionNotice(null);
                  }}
                  disabled={isSubmittingAction}
                  className="px-3 py-1.5 rounded border border-slate-700 bg-slate-800 text-xs font-semibold text-slate-300 hover:text-white transition disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={executeConfirm}
                  disabled={isSubmittingAction}
                  className={cx(
                    "px-4 py-1.5 rounded text-xs font-semibold text-white transition flex items-center gap-1.5 disabled:opacity-50",
                    confirmAction.type === "approve"
                      ? "border border-emerald-500/60 bg-emerald-600 hover:bg-emerald-500"
                      : "border border-rose-500/60 bg-rose-600 hover:bg-rose-500"
                  )}
                >
                  {isSubmittingAction && (
                    <RefreshCw className="h-3 w-3 animate-spin" />
                  )}
                  {confirmAction.type === "approve"
                    ? "Confirm Approval"
                    : "Confirm Decline"}
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export interface MembersViewProps {
  guildMembers: Member[];
  classBenchmarks: ClassBenchmark[];
  setGuildMembers: React.Dispatch<React.SetStateAction<Member[]>>;
  onDeleteMember: (memberId: string, ign?: string) => Promise<{ success: boolean; error?: string }>;
  onVacateRosterMember?: (memberId: string) => void;
  authUser?: AuthUser | null;
  membersLastSavedAt: string | null;
  rosters?: RosterRaid[];
  warMode?: WarMode;
  raidLeadersByGroup?: Record<string, string>;
}

export function MembersView({
  guildMembers,
  classBenchmarks,
  setGuildMembers,
  onDeleteMember,
  onVacateRosterMember,
  authUser,
  membersLastSavedAt,
  rosters,
  warMode,
  raidLeadersByGroup
}: MembersViewProps) {
  const [query, setQuery] = useState("");
  const [classFilter, setClassFilter] = useState<ClassName | "All">("All");

  useEffect(() => {
    if (classFilter !== "All") {
      trackActivity("FILTER_ROSTER", classFilter);
    }
  }, [classFilter]);

  const [hideInactive, setHideInactive] = useState(true);
  const [isAddMemberModalOpen, setIsAddMemberModalOpen] = useState(false);
  const [isImportModalOpen, setIsImportModalOpen] = useState(false);
  const [isPilotModalOpen, setIsPilotModalOpen] = useState(false);
  const [editingMemberId, setEditingMemberId] = useState<string | null>(null);
  const [memberEditDrafts, setMemberEditDrafts] = useState<Record<string, Partial<Member>>>({});
  const [isSavingMemberId, setIsSavingMemberId] = useState<string | null>(null);
  const classChangeSeqRef = React.useRef<Record<string, number>>({});
  const [pendingNewMemberId, setPendingNewMemberId] = useState<string | null>(null);
  const [statsModalMemberId, setStatsModalMemberId] = useState<string | null>(null);
  const [statsDraft, setStatsDraft] = useState<Record<string, string>>({});
  const [sortField, setSortField] = useState<MemberSortField>("default");
  const [sortDirection, setSortDirection] = useState<"asc" | "desc">("asc");
  const [selectedDetailMember, setSelectedDetailMember] = useState<Member | null>(null);
  const [quickClassMemberId, setQuickClassMemberId] = useState<string | null>(null);
  const [quickClassAnchorRect, setQuickClassAnchorRect] = useState<{
    top: number;
    bottom: number;
    left: number;
    openUpward: boolean;
  } | null>(null);

  const closeQuickClassMenu = () => {
    setQuickClassMemberId(null);
    setQuickClassAnchorRect(null);
  };

  const toggleQuickClassMenu = (memberId: string, triggerEl: HTMLElement) => {
    if (quickClassMemberId === memberId) {
      closeQuickClassMenu();
      return;
    }
    const rect = triggerEl.getBoundingClientRect();
    const viewportW = typeof window !== "undefined" ? window.innerWidth : 1024;
    const viewportH = typeof window !== "undefined" ? window.innerHeight : 768;
    const menuWidth = 208; // w-52
    const estimatedMenuHeight = 272; // max-h-64 + header/padding
    const spaceBelow = viewportH - rect.bottom;
    const spaceAbove = rect.top;
    const openUpward = spaceBelow < estimatedMenuHeight && spaceAbove > spaceBelow;
    const clampedLeft = Math.max(8, Math.min(rect.left, Math.max(8, viewportW - menuWidth - 8)));

    setQuickClassAnchorRect({
      top: rect.top,
      bottom: rect.bottom,
      left: clampedLeft,
      openUpward,
    });
    setQuickClassMemberId(memberId);
  };

  const quickClassMember = useMemo(
    () => (quickClassMemberId ? guildMembers.find((m) => m.id === quickClassMemberId) ?? null : null),
    [quickClassMemberId, guildMembers]
  );
  const [feedbackToast, setFeedbackToast] = useState<{
    id: string;
    message: string;
    type: "success" | "error";
    undoAction?: () => Promise<void>;
  } | null>(null);

  // Auto-dismiss feedback toast
  useEffect(() => {
    if (!feedbackToast) return;
    const timer = setTimeout(() => setFeedbackToast(null), 6000);
    return () => clearTimeout(timer);
  }, [feedbackToast]);

  const [isSyncingSheets, setIsSyncingSheets] = useState(false);

  const handleSyncSheets = async () => {
    try {
      setIsSyncingSheets(true);
      const res = await fetch("/api/admin/roster/export-sheets", {
        method: "POST",
        headers: { "Content-Type": "application/json" }
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to trigger Google Sheets sync");
      }
      setFeedbackToast({
        id: Date.now().toString(),
        message: "Google Sheets mirror sync triggered. The background daemon will update the spreadsheet.",
        type: "success"
      });
    } catch (err: any) {
      setFeedbackToast({
        id: Date.now().toString(),
        message: err.message || "Failed to sync to Google Sheets",
        type: "error"
      });
    } finally {
      setIsSyncingSheets(false);
    }
  };

  // Click outside, Escape, resize, or outer scroll to close quick class menu
  useEffect(() => {
    if (!quickClassMemberId) return;
    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target?.closest?.(".quick-class-dropdown-container")) {
        closeQuickClassMenu();
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        closeQuickClassMenu();
      }
    };
    const handleResize = () => {
      closeQuickClassMenu();
    };
    const handleScroll = (e: Event) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest?.(".quick-class-dropdown-portal")) {
        return;
      }
      closeQuickClassMenu();
    };
    window.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", handleResize);
    window.addEventListener("scroll", handleScroll, true);
    return () => {
      window.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("scroll", handleScroll, true);
    };
  }, [quickClassMemberId]);

  const updateMember = (memberId: string, updater: (member: Member) => Member) => {
    setGuildMembers((current) => current.map((member) => (member.id === memberId ? updater(member) : member)));
  };

  const getMemberDraftValue = <K extends keyof Member>(member: Member, field: K): Member[K] => {
    const draft = memberEditDrafts[member.id];
    if (draft && draft[field] !== undefined) {
      return draft[field] as Member[K];
    }
    return member[field];
  };

  const updateMemberDraft = (memberId: string, patch: Partial<Member>) => {
    setMemberEditDrafts((prev) => ({
      ...prev,
      [memberId]: {
        ...(prev[memberId] || {}),
        ...patch
      }
    }));
  };

  const startEditingMember = (member: Member) => {
    setMemberEditDrafts((prev) => ({
      ...prev,
      [member.id]: {
        ign: member.ign,
        discordId: member.discordId,
        discord: member.discord,
        mainClass: member.mainClass,
        buildType: member.buildType,
        role: member.role,
        status: member.status,
        rank: member.rank,
        mainTeamAssignment: member.mainTeamAssignment,
        notes: member.notes
      }
    }));
    setEditingMemberId(member.id);
  };

  const cancelEditingMember = (memberId: string) => {
    setMemberEditDrafts((prev) => {
      const next = { ...prev };
      delete next[memberId];
      return next;
    });
    setEditingMemberId(null);
  };

  const persistMemberChanges = async (
    targetMember: Member,
    overrides?: Partial<Member>
  ): Promise<{ success: boolean; error?: string; member?: Member }> => {
    const payload: Record<string, any> = {
      memberId: targetMember.id,
      ign: overrides?.ign ?? targetMember.ign,
      status: overrides?.status ?? targetMember.status,
      rank: overrides?.rank ?? targetMember.rank,
      mainClass: overrides?.mainClass ?? targetMember.mainClass,
      buildType: overrides?.buildType ?? targetMember.buildType,
      mainTeamAssignment: overrides?.mainTeamAssignment ?? targetMember.mainTeamAssignment,
      notes: overrides?.notes ?? targetMember.notes,
      discord: overrides?.discord ?? targetMember.discord,
      discordId: overrides?.discordId ?? targetMember.discordId
    };

    if (overrides?.stats !== undefined) {
      payload.stats = overrides.stats;
    }

    try {
      const res = await fetch("/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.success) {
        return { success: false, error: data.error || `HTTP ${res.status} error` };
      }
      return { success: true, member: data.member };
    } catch (err: any) {
      return { success: false, error: err?.message || "Network error" };
    }
  };

  const handleQuickClassSelect = async (member: Member, newClass: ClassName) => {
    closeQuickClassMenu();
    if (newClass === member.mainClass) return;

    const prevClass = member.mainClass;
    const prevBuild = member.buildType;
    const prevRole = member.role;

    const nextBuild = getClassBuildType(newClass);
    const nextRole = getClassRole(newClass);

    const seq = (classChangeSeqRef.current[member.id] || 0) + 1;
    classChangeSeqRef.current[member.id] = seq;

    // Optimistic local state update for class fields only
    updateMember(member.id, (c) => ({
      ...c,
      mainClass: newClass,
      buildType: nextBuild,
      role: nextRole
    }));

    if (selectedDetailMember?.id === member.id) {
      setSelectedDetailMember((prev) =>
        prev
          ? {
              ...prev,
              mainClass: newClass,
              buildType: nextBuild,
              role: nextRole
            }
          : null
      );
    }

    const res = await persistMemberChanges(member, {
      mainClass: newClass,
      buildType: nextBuild,
      role: nextRole
    });

    if (res.success) {
      setFeedbackToast({
        id: `toast-${Date.now()}`,
        message: `Updated ${member.ign} to ${newClass}. To revert, select the previous class from the dropdown.`,
        type: "success"
      });
    } else {
      // Revert ONLY if this request was not superseded by a newer quick class change
      if (classChangeSeqRef.current[member.id] === seq) {
        updateMember(member.id, (c) => ({
          ...c,
          mainClass: prevClass,
          buildType: prevBuild,
          role: prevRole
        }));
        if (selectedDetailMember?.id === member.id) {
          setSelectedDetailMember((prev) =>
            prev
              ? {
                  ...prev,
                  mainClass: prevClass,
                  buildType: prevBuild,
                  role: prevRole
                }
              : null
          );
        }
      }
      setFeedbackToast({
        id: `toast-err-${Date.now()}`,
        message: `Failed to update ${member.ign}: ${res.error}`,
        type: "error"
      });
    }
  };

  const handleUpdateMemberFromDetailModal = async (
    updated: Member,
    options?: { skipApiPersist?: boolean }
  ) => {
    if (options?.skipApiPersist) {
      updateMember(updated.id, () => updated);
      setSelectedDetailMember(updated);
      return { success: true, member: updated };
    }

    const prevMember = guildMembers.find((m) => m.id === updated.id);
    const res = await persistMemberChanges(updated, {
      mainClass: updated.mainClass,
      buildType: updated.buildType,
      role: updated.role,
      discordId: updated.discordId,
      discord: updated.discord
    });
    if (res.success) {
      const canonical = res.member ? { ...updated, ...res.member } : updated;
      updateMember(updated.id, () => canonical);
      setSelectedDetailMember(canonical);
      const discordChanged = prevMember && prevMember.discordId !== canonical.discordId;
      setFeedbackToast({
        id: `toast-${Date.now()}`,
        message: discordChanged
          ? `Updated ${updated.ign} (${updated.mainClass} • Discord link updated)`
          : `Updated ${updated.ign} to ${updated.mainClass} (${updated.buildType})`,
        type: "success"
      });
    } else {
      if (prevMember) {
        updateMember(updated.id, () => prevMember);
        setSelectedDetailMember(prevMember);
      }
      setFeedbackToast({
        id: `toast-err-${Date.now()}`,
        message: `Failed to update ${updated.ign}: ${res.error}`,
        type: "error"
      });
    }
    return res;
  };

  // Modal Safeguard States
  const [memberToDelete, setMemberToDelete] = useState<Member | null>(null);
  const [statusChangeTarget, setStatusChangeTarget] = useState<{
    member: Member;
    targetStatus: Member["status"];
  } | null>(null);
  const [isProcessingAction, setIsProcessingAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const activeCount = useMemo(() => guildMembers.filter((m) => m.status === "Active").length, [guildMembers]);
  const inactiveCount = useMemo(() => guildMembers.filter((m) => m.status === "Inactive" || m.status === "Retired").length, [guildMembers]);

  const handleCreateMemberFromModal = async (
    payload: AddMemberPayload
  ): Promise<{ success: boolean; error?: string }> => {
    try {
      const res = await fetch("/api/admin/member/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.success || !data.member) {
        return {
          success: false,
          error: data.error || `Failed to create member (HTTP ${res.status})`
        };
      }
      setGuildMembers((current) => [data.member, ...current]);
      setFeedbackToast({
        id: `toast-${Date.now()}`,
        message: `Successfully created member ${data.member.ign}`,
        type: "success"
      });
      return { success: true };
    } catch (err: any) {
      return {
        success: false,
        error: err?.message || "Network error creating member."
      };
    }
  };

  const handleConfirmDelete = async () => {
    if (!memberToDelete) return;
    setIsProcessingAction(true);
    setActionError(null);
    const result = await onDeleteMember(memberToDelete.id, memberToDelete.ign);
    setIsProcessingAction(false);
    if (result.success) {
      setMemberToDelete(null);
    } else {
      setActionError(result.error || "Failed to delete member.");
    }
  };

  const handleConfirmStatusChange = async () => {
    if (!statusChangeTarget) return;
    const { member, targetStatus } = statusChangeTarget;
    setIsProcessingAction(true);
    setActionError(null);
    try {
      const res = await fetch("/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: member.id,
          ign: member.ign,
          status: targetStatus
        })
      });
      if (res.status === 401) {
        setActionError("Officer session expired or unauthenticated. Please sign in again.");
        setIsProcessingAction(false);
        return;
      }
      const data = await res.json();
      if (!res.ok || !data.success) {
        setActionError(data.error || "Failed to update member status.");
        setIsProcessingAction(false);
        return;
      }

      if (targetStatus === "Inactive" || targetStatus === "Retired") {
        if (onVacateRosterMember) {
          onVacateRosterMember(member.id);
        }
      }

      updateMember(member.id, (current) => ({ ...current, status: targetStatus }));
      setStatusChangeTarget(null);
    } catch (err: any) {
      setActionError(err.message || "Network error updating status.");
    } finally {
      setIsProcessingAction(false);
    }
  };

  // Class Change Queue State
  const [isJobQueueOpen, setIsJobQueueOpen] = useState(false);

  useEffect(() => {
    const anyModalOpen = Boolean(
      isAddMemberModalOpen ||
        isJobQueueOpen ||
        statsModalMemberId ||
        memberToDelete ||
        statusChangeTarget
    );
    if (!anyModalOpen || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [
    isAddMemberModalOpen,
    isJobQueueOpen,
    statsModalMemberId,
    memberToDelete,
    statusChangeTarget
  ]);
  const [jobRequests, setJobRequests] = useState<any[]>([]);
  const [loadingJobRequests, setLoadingJobRequests] = useState(false);
  const [loadingMoreJobRequests, setLoadingMoreJobRequests] = useState(false);
  const [jobPage, setJobPage] = useState(1);
  const [totalPendingRequests, setTotalPendingRequests] = useState<number | null>(null);
  const [hasMorePendingRequests, setHasMorePendingRequests] = useState(false);

  const fetchJobRequests = async (page = 1) => {
    if (page === 1) {
      setLoadingJobRequests(true);
    } else {
      setLoadingMoreJobRequests(true);
    }
    try {
      const res = await fetch(`/api/admin/job-change?page=${page}&pageSize=50`);
      const data = await res.json();
      if (data.success) {
        const incoming = data.requests || [];
        setTotalPendingRequests(typeof data.totalPending === "number" ? data.totalPending : null);
        setHasMorePendingRequests(Boolean(data.hasMorePending));
        setJobPage(data.page || page);
        if (page === 1) {
          setJobRequests(incoming);
        } else {
          setJobRequests((prev) => {
            const existingIds = new Set(prev.map((r: any) => r.id));
            const newRows = incoming.filter((r: any) => !existingIds.has(r.id));
            return [...prev, ...newRows];
          });
        }
      }
    } catch (e) {
      console.warn("Could not fetch job change requests:", e);
    } finally {
      setLoadingJobRequests(false);
      setLoadingMoreJobRequests(false);
    }
  };

  const handleLoadMoreJobRequests = async () => {
    if (loadingMoreJobRequests || !hasMorePendingRequests) return;
    await fetchJobRequests(jobPage + 1);
  };

  useEffect(() => {
    fetchJobRequests();
  }, []);

  const pendingRequestsCount = useMemo(() => {
    if (typeof totalPendingRequests === "number") {
      return totalPendingRequests;
    }
    return jobRequests.filter((r) => r.status === "pending").length;
  }, [totalPendingRequests, jobRequests]);

  const handleApproveJobChange = async (id: string, ign: string, newClass: string): Promise<{ success: boolean; error?: string }> => {
    try {
      const res = await fetch("/api/admin/job-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: id, action: "approve" })
      });
      if (res.status === 401) {
        return { success: false, error: "Officer session expired or unauthenticated. Please re-sign in to execute administrative approvals." };
      }
      const data = await res.json();
      if (data.success) {
        setGuildMembers((current) =>
          current.map((m) =>
            m.ign.toLowerCase().trim() === ign.toLowerCase().trim()
              ? { ...m, mainClass: newClass as ClassName }
              : m
          )
        );
        await fetchJobRequests();
        return { success: true };
      } else {
        return { success: false, error: data.error || "Failed to approve job change" };
      }
    } catch (e: any) {
      return { success: false, error: e.message || "Approval failed" };
    }
  };

  const handleDeclineJobChange = async (id: string): Promise<{ success: boolean; error?: string }> => {
    try {
      const res = await fetch("/api/admin/job-change", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: id, action: "decline" })
      });
      if (res.status === 401) {
        return { success: false, error: "Officer session expired or unauthenticated. Please re-sign in to execute administrative approvals." };
      }
      const data = await res.json();
      if (data.success) {
        await fetchJobRequests();
        return { success: true };
      } else {
        return { success: false, error: data.error || "Failed to decline job change" };
      }
    } catch (e: any) {
      return { success: false, error: e.message || "Decline failed" };
    }
  };

  const handleSort = (field: MemberSortField) => {
    trackActivity("SORT_ROSTER", field);
    if (field === "default") {
      setSortField("default");
      setSortDirection("asc");
      return;
    }
    if (sortField === field) {
      if (field === "benchmark") {
        if (sortDirection === "desc") {
          setSortDirection("asc");
        } else {
          setSortField("default");
          setSortDirection("asc");
        }
      } else {
        if (sortDirection === "asc") {
          setSortDirection("desc");
        } else {
          setSortField("default");
          setSortDirection("asc");
        }
      }
    } else {
      setSortField(field);
      setSortDirection(field === "benchmark" ? "desc" : "asc");
    }
  };

  const scored = useMemo(
    () => scoreAllMembers(guildMembers, classBenchmarks),
    [guildMembers, classBenchmarks]
  );
  const scoreByMember = useMemo(() => new Map(scored.map((entry) => [entry.member.id, entry])), [scored]);
  const recommendationByMemberId = useMemo(() => {
    const mainIds = new Set<string>();
    (Object.keys(classStyles) as ClassName[]).forEach((className) => {
      rankMembersByClass(guildMembers, classBenchmarks, className)
        .slice(0, 8)
        .forEach((entry) => mainIds.add(entry.member.id));
    });
    const map = new Map<string, "Main" | "Sub">();
    guildMembers.forEach((member) => {
      map.set(member.id, mainIds.has(member.id) ? "Main" : "Sub");
    });
    return map;
  }, [guildMembers, classBenchmarks]);

  const classes = Array.from(new Set(guildMembers.map((member) => member.mainClass))).sort((a, b) =>
    a.localeCompare(b)
  );

  const filtered = useMemo(() => {
    const list = guildMembers.filter((member) => {
      if (hideInactive && (member.status === "Inactive" || member.status === "Retired")) {
        return false;
      }
      const haystack = `${member.ign} ${member.discord} ${member.discordId} ${member.mainClass} ${(member.previousIgns || []).join(" ")}`.toLowerCase();
      return haystack.includes(query.toLowerCase()) && (classFilter === "All" || member.mainClass === classFilter);
    });

    if (sortField === "default") {
      if (pendingNewMemberId) {
        return [...list].sort((a, b) => {
          if (a.id === pendingNewMemberId) return -1;
          if (b.id === pendingNewMemberId) return 1;
          return 0;
        });
      }
      return list;
    }

    return list.sort((a, b) => {
      if (pendingNewMemberId) {
        if (a.id === pendingNewMemberId) return -1;
        if (b.id === pendingNewMemberId) return 1;
      }
      const dir = sortDirection === "asc" ? 1 : -1;

      if (sortField === "benchmark") {
        const scoreA = scoreByMember.get(a.id)?.score ?? 0;
        const scoreB = scoreByMember.get(b.id)?.score ?? 0;
        if (scoreA !== scoreB) {
          return (scoreA - scoreB) * dir;
        }
        const relA = a.attendanceScore ?? 0;
        const relB = b.attendanceScore ?? 0;
        if (relA !== relB) {
          return (relA - relB) * dir;
        }
        return a.ign.localeCompare(b.ign);
      }

      if (sortField === "class") {
        const classComp = a.mainClass.localeCompare(b.mainClass);
        if (classComp !== 0) {
          return classComp * dir;
        }
        const scoreA = scoreByMember.get(a.id)?.score ?? 0;
        const scoreB = scoreByMember.get(b.id)?.score ?? 0;
        if (scoreA !== scoreB) {
          return scoreB - scoreA;
        }
        return a.ign.localeCompare(b.ign);
      }

      return a.ign.localeCompare(b.ign) * dir;
    });
  }, [guildMembers, query, classFilter, hideInactive, pendingNewMemberId, sortField, sortDirection, scoreByMember]);

  const statsModalMember = statsModalMemberId
    ? guildMembers.find((member) => member.id === statsModalMemberId)
    : undefined;
  const statsBenchmark = statsModalMember
    ? classBenchmarks.find((entry) => entry.className === statsModalMember.mainClass)
    : undefined;

  const openStatsModal = (member: Member) => {
    const benchmark = classBenchmarks.find((entry) => entry.className === member.mainClass);
    const nextDraft: Record<string, string> = {};
    benchmark?.requirements.forEach((requirement) => {
      const value = member.stats[requirement.key];
      nextDraft[requirement.key] = typeof value === "number" ? String(value) : "";
    });
    setStatsDraft(nextDraft);
    setStatsModalMemberId(member.id);
  };

  const [isSavingStatsModal, setIsSavingStatsModal] = useState(false);
  const [statsModalError, setStatsModalError] = useState<string | null>(null);

  const closeStatsModal = () => {
    setStatsModalMemberId(null);
    setStatsDraft({});
    setStatsModalError(null);
    setIsSavingStatsModal(false);
  };

  const saveStatsModal = async () => {
    if (!statsModalMember || !statsBenchmark) {
      closeStatsModal();
      return;
    }
    const nextStats = { ...statsModalMember.stats };
    statsBenchmark.requirements.forEach((requirement) => {
      const raw = (statsDraft[requirement.key] ?? "").trim();
      if (!raw) {
        delete nextStats[requirement.key];
        return;
      }
      const parsed = Number(raw.replace(/,/g, ""));
      if (!Number.isNaN(parsed)) {
        nextStats[requirement.key] = parsed;
      }
    });

    setIsSavingStatsModal(true);
    setStatsModalError(null);

    const res = await persistMemberChanges(statsModalMember, { stats: nextStats });
    setIsSavingStatsModal(false);

    if (res.success) {
      updateMember(statsModalMember.id, (current) => ({
        ...current,
        stats: nextStats
      }));
      if (selectedDetailMember?.id === statsModalMember.id) {
        setSelectedDetailMember((prev) => (prev ? { ...prev, stats: nextStats } : null));
      }
      setFeedbackToast({
        id: `toast-${Date.now()}`,
        message: `Saved stats for ${statsModalMember.ign}`,
        type: "success"
      });
      closeStatsModal();
    } else {
      setStatsModalError(res.error || "Failed to persist member stats.");
    }
  };

  return (
    <section className="space-y-4 min-w-0">
      {/* 1. Page Header (Non-sticky, scrolls naturally) */}
      <div className="border border-slate-800 bg-slate-950/60 p-4">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
          <div className="min-w-0">
            <h2 className="font-semibold text-slate-100 text-lg">Guild members</h2>
            <p className="text-xs sm:text-sm text-slate-400">Search, filter, compare standards, and spot roster risk.</p>
          </div>
          <span className="self-start sm:self-auto inline-flex items-center gap-1 border border-blue-400/30 bg-blue-400/10 px-2 py-1 text-[11px] text-blue-200 shrink-0">
            Last saved:
            <span className="font-semibold text-blue-100">
              {membersLastSavedAt ? new Date(membersLastSavedAt).toLocaleString() : "Not yet saved"}
            </span>
          </span>
        </div>
      </div>

      {/* 2. Responsive 2-Row Filter & Action Toolbar (Static on Mobile, Sticky on Desktop) */}
      <div className="static md:sticky md:top-16 z-20 border border-slate-800 bg-slate-950 p-2.5 sm:p-3 shadow-sm rounded-lg space-y-2.5">
        {/* Row 1: Spacious Search + Class Filter + Primary Add Member CTA */}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center w-full min-w-0">
          {/* Search Input */}
          <label htmlFor="members-directory-search" className="relative w-full sm:flex-1 min-w-0">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
            <input
              id="members-directory-search"
              name="membersDirectorySearch"
              type="text"
              autoComplete="off"
              aria-label="Search guild members by IGN, Discord ID, or Class"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search IGN, Discord ID, Class"
              className="h-9 sm:h-10 w-full border border-slate-700 bg-slate-950 pl-9 pr-3 text-xs sm:text-sm text-slate-100 placeholder:text-slate-500 rounded focus:border-blue-500 focus:outline-none"
            />
          </label>

          {/* Class Filter Dropdown */}
          <label htmlFor="members-class-filter" className="relative w-full sm:w-44 shrink-0">
            <Filter className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
            <select
              id="members-class-filter"
              name="membersClassFilter"
              aria-label="Filter guild members by class"
              value={classFilter}
              onChange={(event) => setClassFilter(event.target.value as ClassName | "All")}
              className="h-9 sm:h-10 w-full appearance-none border border-slate-700 bg-slate-950 pl-9 pr-8 text-xs sm:text-sm text-slate-100 rounded focus:border-blue-500 focus:outline-none"
            >
              <option value="All">All Classes</option>
              {classes.map((className) => (
                <option key={className} value={className}>
                  {formatClassLabel(className)}
                </option>
              ))}
            </select>
            <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          </label>

          {/* Primary Action: Add Member */}
          <PrimaryButton
            onClick={() => setIsAddMemberModalOpen(true)}
            className="h-9 sm:h-10 w-full sm:w-auto px-3.5 py-0 justify-center text-xs rounded shrink-0"
          >
            <Users className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">Add Member</span>
          </PrimaryButton>
        </div>

        {/* Row 2: Wrapping Officer Tools (Left) + Authoritative Status Pill (Right) */}
        <div className="flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between w-full min-w-0 border-t border-slate-800/80 pt-2.5">
          <div className="grid grid-cols-2 sm:flex sm:flex-wrap sm:items-center gap-2 w-full lg:w-auto min-w-0">
            <button
              type="button"
              onClick={() => setIsImportModalOpen(true)}
              className="h-8 sm:h-9 w-full sm:w-auto px-3 border border-emerald-500/50 bg-emerald-950/40 hover:bg-emerald-900/50 text-emerald-200 text-xs font-semibold flex items-center justify-center gap-1.5 transition rounded"
            >
              <Upload className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
              <span className="truncate">Import CSV / Excel</span>
            </button>
            <button
              type="button"
              onClick={handleSyncSheets}
              disabled={isSyncingSheets}
              className="h-8 sm:h-9 w-full sm:w-auto px-3 border border-cyan-500/50 bg-cyan-950/40 hover:bg-cyan-900/50 text-cyan-200 text-xs font-semibold flex items-center justify-center gap-1.5 transition rounded disabled:opacity-50"
              title="Push authoritative PostgreSQL roster to Google Sheets mirror"
            >
              <RefreshCw className={cx("h-3.5 w-3.5 text-cyan-400 shrink-0", isSyncingSheets && "animate-spin")} />
              <span className="truncate">{isSyncingSheets ? "Syncing..." : "Sync Mirror"}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                fetchJobRequests();
                setIsJobQueueOpen(true);
              }}
              className="h-8 sm:h-9 w-full sm:w-auto px-3 border border-indigo-500/50 bg-indigo-950/40 hover:bg-indigo-900/50 text-indigo-200 text-xs font-semibold flex items-center justify-center gap-1.5 transition rounded"
            >
              <Shield className="h-3.5 w-3.5 text-indigo-400 shrink-0" />
              <span className="truncate">Requests</span>
              {pendingRequestsCount > 0 && (
                <span className="bg-indigo-500 text-white font-bold rounded-full px-1.5 py-0.2 text-[10px]">
                  {pendingRequestsCount}
                </span>
              )}
            </button>
            {(authUser?.role === "admin" || authUser?.role === "superadmin") && (
              <button
                type="button"
                onClick={() => setIsPilotModalOpen(true)}
                className="h-8 sm:h-9 w-full sm:w-auto px-3 border border-amber-500/50 bg-amber-950/40 hover:bg-amber-900/50 text-amber-200 text-xs font-semibold flex items-center justify-center gap-1.5 transition rounded"
                title="View and manage [P] pilot Discord links"
              >
                <span className="truncate">[P] Pilots</span>
              </button>
            )}
          </div>

          <div className="self-start lg:self-auto inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11px] font-medium border border-blue-500/30 bg-blue-500/10 text-blue-200 shrink-0">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse shrink-0" />
            <span>SQL Authority: Active</span>
            <span className="text-slate-500">•</span>
            <span className="text-slate-400">Sheet Mirror: Automated</span>
          </div>
        </div>
      </div>

      {/* Quick-Sort Bar & Status Filter */}
      <div className="space-y-2.5">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 px-1 py-1">
          {/* Status Filter Toggle */}
          <div className="flex items-center gap-1.5 sm:gap-2 flex-wrap">
            <span className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold shrink-0">Filter:</span>
            <button
              type="button"
              onClick={() => setHideInactive(!hideInactive)}
              className={cx(
                "inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-semibold border transition active:scale-95",
                hideInactive
                  ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200 shadow-sm"
                  : "border-slate-800 bg-slate-900 text-slate-300 hover:text-white"
              )}
            >
              {hideInactive ? <EyeOff className="h-3.5 w-3.5 text-emerald-400 shrink-0" /> : <Eye className="h-3.5 w-3.5 text-slate-400 shrink-0" />}
              <span>{hideInactive ? `Active Only (${activeCount})` : `All (${guildMembers.length})`}</span>
              {inactiveCount > 0 && hideInactive && (
                <span className="rounded bg-slate-800 px-1.5 py-0.2 text-[10px] text-slate-400">
                  {inactiveCount} hidden
                </span>
              )}
            </button>
          </div>

          <div className="flex items-center gap-1 sm:gap-1.5 flex-wrap">
            <span className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold shrink-0">Sort:</span>
            <button
              type="button"
              onClick={() => handleSort("default")}
              className={cx(
                "inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-semibold border transition active:scale-95",
                sortField === "default"
                  ? "border-blue-500/60 bg-blue-500/20 text-blue-200 shadow-sm"
                  : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
              )}
            >
              <span>Default</span>
            </button>
            <button
              type="button"
              onClick={() => handleSort("ign")}
              className={cx(
                "inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-semibold border transition active:scale-95",
                sortField === "ign"
                  ? "border-blue-500/60 bg-blue-500/20 text-blue-200 shadow-sm"
                  : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
              )}
            >
              <span>IGN</span>
              {sortField === "ign" ? (
                sortDirection === "asc" ? (
                  <ArrowUp className="h-3 w-3 text-blue-300 stroke-[2.5]" />
                ) : (
                  <ArrowDown className="h-3 w-3 text-blue-300 stroke-[2.5]" />
                )
              ) : (
                <ArrowUpDown className="h-3 w-3 text-slate-500/60" />
              )}
            </button>
            <button
              type="button"
              onClick={() => handleSort("class")}
              className={cx(
                "inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-semibold border transition active:scale-95",
                sortField === "class"
                  ? "border-blue-500/60 bg-blue-500/20 text-blue-200 shadow-sm"
                  : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
              )}
            >
              <span>Class</span>
              {sortField === "class" ? (
                sortDirection === "asc" ? (
                  <ArrowUp className="h-3 w-3 text-blue-300 stroke-[2.5]" />
                ) : (
                  <ArrowDown className="h-3 w-3 text-blue-300 stroke-[2.5]" />
                )
              ) : (
                <ArrowUpDown className="h-3 w-3 text-slate-500/60" />
              )}
            </button>
            <button
              type="button"
              onClick={() => handleSort("benchmark")}
              className={cx(
                "inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-semibold border transition active:scale-95",
                sortField === "benchmark"
                  ? "border-blue-500/60 bg-blue-500/20 text-blue-200 shadow-sm"
                  : "border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
              )}
            >
              <span>Benchmark</span>
              {sortField === "benchmark" ? (
                sortDirection === "asc" ? (
                  <ArrowUp className="h-3 w-3 text-blue-300 stroke-[2.5]" />
                ) : (
                  <ArrowDown className="h-3 w-3 text-blue-300 stroke-[2.5]" />
                )
              ) : (
                <ArrowUpDown className="h-3 w-3 text-slate-500/60" />
              )}
            </button>
          </div>
        </div>

        <div className="md:hidden space-y-2.5 min-w-0">
          {filtered.map((member) => {
            const entry = scoreByMember.get(member.id);
            const isEditing = editingMemberId === member.id;
            return (
              <div
                key={member.id}
                className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 shadow-md space-y-2.5 transition hover:border-slate-700 min-w-0 overflow-hidden"
              >
                {isEditing ? (
                  <div className="space-y-2">
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor={`member-card-ign-${member.id}`} className="text-[10px] text-slate-400 uppercase font-semibold">IGN</label>
                        <input
                          id={`member-card-ign-${member.id}`}
                          name={`memberCardIgn_${member.id}`}
                          type="text"
                          autoComplete="off"
                          value={getMemberDraftValue(member, "ign")}
                          onChange={(event) => updateMemberDraft(member.id, { ign: event.target.value })}
                          className="w-full border border-slate-700 bg-slate-900 px-2 py-1 text-sm text-slate-100 rounded focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label htmlFor={`member-card-discord-${member.id}`} className="text-[10px] text-slate-400 uppercase font-semibold">Discord user ID</label>
                        <input
                          id={`member-card-discord-${member.id}`}
                          name={`memberCardDiscord_${member.id}`}
                          type="text"
                          autoComplete="off"
                          value={getMemberDraftValue(member, "discordId") ?? ""}
                          onChange={(event) => updateMemberDraft(member.id, { discordId: event.target.value })}
                          placeholder="Discord user ID"
                          className="w-full border border-slate-700 bg-slate-900 px-2 py-1 text-sm text-slate-100 rounded focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                      <div className="col-span-2">
                        <label htmlFor={`member-card-discord-name-${member.id}`} className="text-[10px] text-slate-400 uppercase font-semibold">Discord Handle (Optional)</label>
                        <input
                          id={`member-card-discord-name-${member.id}`}
                          name={`memberCardDiscordName_${member.id}`}
                          type="text"
                          autoComplete="off"
                          value={getMemberDraftValue(member, "discord") ?? ""}
                          onChange={(event) => updateMemberDraft(member.id, { discord: event.target.value })}
                          placeholder="e.g. player_handle"
                          className="w-full border border-slate-700 bg-slate-900 px-2 py-1 text-sm text-slate-100 rounded focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor={`member-card-class-${member.id}`} className="text-[10px] text-slate-400 uppercase font-semibold">Class</label>
                        <select
                          id={`member-card-class-${member.id}`}
                          name={`memberCardClass_${member.id}`}
                          value={getMemberDraftValue(member, "mainClass")}
                          onChange={(event) => {
                            const nextClass = event.target.value as ClassName;
                            updateMemberDraft(member.id, {
                              mainClass: nextClass,
                              buildType: getClassBuildType(nextClass),
                              role: getClassRole(nextClass)
                            });
                          }}
                          className="w-full border border-slate-700 bg-slate-900 px-2 py-1 text-sm text-slate-100 rounded focus:border-blue-500 focus:outline-none"
                        >
                          {(Object.keys(classStyles) as ClassName[]).sort((a, b) => a.localeCompare(b)).map((cn) => (
                            <option key={cn} value={cn}>{formatClassLabel(cn)}</option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label htmlFor={`member-card-build-${member.id}`} className="text-[10px] text-slate-400 uppercase font-semibold">Build</label>
                        <select
                          id={`member-card-build-${member.id}`}
                          name={`memberCardBuild_${member.id}`}
                          value={getMemberDraftValue(member, "buildType")}
                          onChange={(event) => updateMemberDraft(member.id, { buildType: event.target.value })}
                          className="w-full border border-slate-700 bg-slate-900 px-2 py-1 text-sm text-slate-100 rounded focus:border-blue-500 focus:outline-none"
                        >
                          {getClassBuildOptions(getMemberDraftValue(member, "mainClass"), getMemberDraftValue(member, "buildType")).map((bt) => (
                            <option key={bt} value={bt}>{bt}</option>
                          ))}
                        </select>
                      </div>
                    </div>
                    <div className="flex items-center justify-between pt-1 border-t border-slate-800 flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => openStatsModal(member)}
                        className="inline-flex items-center gap-1 text-xs text-blue-400 hover:underline"
                      >
                        <Pencil className="h-3 w-3" /> Edit Raw Numbers
                      </button>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => cancelEditingMember(member.id)}
                          className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-300 hover:text-white"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          disabled={isSavingMemberId === member.id}
                          onClick={async () => {
                            const draft = memberEditDrafts[member.id];
                            if (!draft) {
                              setEditingMemberId(null);
                              return;
                            }
                            setIsSavingMemberId(member.id);
                            const res = await persistMemberChanges(member, draft);
                            setIsSavingMemberId(null);
                            if (res.success) {
                              updateMember(member.id, (c) => ({
                                ...c,
                                ...draft,
                                ...(res.member ? {
                                  ign: res.member.ign,
                                  discordId: res.member.discordId,
                                  discord: res.member.discord,
                                  mainClass: res.member.mainClass,
                                  buildType: res.member.buildType,
                                  role: res.member.role,
                                  previousIgns: res.member.previousIgns ?? c.previousIgns
                                } : {})
                              }));
                              cancelEditingMember(member.id);
                              if (pendingNewMemberId === member.id) setPendingNewMemberId(null);
                              setFeedbackToast({
                                id: `toast-${Date.now()}`,
                                message: `Saved changes for ${draft.ign || member.ign}`,
                                type: "success"
                              });
                            } else {
                              setFeedbackToast({
                                id: `toast-err-${Date.now()}`,
                                message: `Failed to save ${member.ign}: ${res.error}`,
                                type: "error"
                              });
                            }
                          }}
                          className="rounded border border-blue-500 bg-blue-600 px-3 py-1 text-xs font-semibold text-white active:scale-95 disabled:opacity-50"
                        >
                          {isSavingMemberId === member.id ? "Saving..." : "Done"}
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="flex items-start justify-between gap-2 min-w-0">
                      <div className="min-w-0 flex-1">
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedDetailMember(member);
                            trackActivity("VIEW_MEMBER_DETAILS", member.ign, { class: member.mainClass, role: member.role });
                          }}
                          className="flex items-center gap-1.5 max-w-full min-w-0 text-left group"
                          title="Tap to view detailed stats"
                        >
                          <MemberName member={member} showPrevious={false} className="font-bold text-sm sm:text-base truncate group-hover:underline group-hover:text-blue-300" />
                          <span className="text-[10px] text-blue-400 shrink-0">ℹ️</span>
                        </button>
                        {member.previousIgns && member.previousIgns.length > 0 ? (
                          <div
                            className="mt-0.5 pl-5 text-[10px] font-mono text-amber-300/80 truncate"
                            title={`Formerly: ${member.previousIgns.join(", ")}`}
                          >
                            (prev: {member.previousIgns.join(", ")})
                          </div>
                        ) : null}
                      </div>
                      <div className="shrink-0 quick-class-dropdown-container">
                        <button
                          type="button"
                          onClick={(e) => toggleQuickClassMenu(member.id, e.currentTarget)}
                          className="group/badge inline-flex items-center gap-1 transition active:scale-95 text-left rounded focus:outline-none focus:ring-1 focus:ring-blue-400"
                          title="Tap to directly change class"
                        >
                          <ClassBadge className={member.mainClass} size="text-[11px] px-1.5 py-0.5" iconSize="w-3 h-3" />
                          <span className="text-[10px] text-slate-500 group-hover/badge:text-blue-300 transition-colors">▾</span>
                        </button>
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-1.5 pt-1 border-t border-slate-800/40">
                      <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                        <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] font-semibold text-slate-300">
                          {member.rank}
                        </span>
                        <span className="rounded border border-slate-800 bg-slate-900/60 px-1.5 py-0.5 text-[10px] font-medium text-slate-400 truncate max-w-[120px]">
                          {member.mainTeamAssignment || "Bench"}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setActionError(null);
                          const nextStatus: Member["status"] = member.status === "Active" ? "Inactive" : "Active";
                          setStatusChangeTarget({ member, targetStatus: nextStatus });
                        }}
                        className={cx(
                          "rounded px-2 py-0.5 text-[10px] font-semibold border transition active:scale-95 cursor-pointer hover:opacity-85 shrink-0",
                          member.status === "Active"
                            ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                            : "border-amber-500/40 bg-amber-500/10 text-amber-300"
                        )}
                        title={`Click to switch to ${member.status === "Active" ? "Inactive" : "Active"}`}
                      >
                        {member.status} ⇄
                      </button>
                    </div>

                    <div className="grid grid-cols-3 gap-1.5 text-center">
                      <div className="rounded border border-slate-800/80 bg-slate-900/50 px-1 py-1.5 min-w-0 overflow-hidden">
                        <div className="text-[8.5px] sm:text-[9px] uppercase tracking-tight sm:tracking-wider text-slate-400 font-semibold truncate">Benchmark</div>
                        <div className="flex flex-wrap items-baseline justify-center gap-x-1 gap-y-0.5 mt-0.5 leading-tight">
                          <span className={cx("font-bold text-[11px] break-words", entry ? gradeStyles[entry.grade] : "text-slate-300")}>
                            {entry?.grade ?? "N/A"}
                          </span>
                          <span className="text-[10px] text-slate-400">{entry?.score ?? 0}%</span>
                        </div>
                      </div>
                      <div className="rounded border border-slate-800/80 bg-slate-900/50 px-1 py-1.5 min-w-0 overflow-hidden">
                        <div className="text-[8.5px] sm:text-[9px] uppercase tracking-tight sm:tracking-wider text-slate-400 font-semibold truncate">Reliability</div>
                        <div className="text-xs font-bold text-emerald-400 mt-0.5">{member.attendanceScore}%</div>
                      </div>
                      <div className="rounded border border-slate-800/80 bg-slate-900/50 px-1 py-1.5 min-w-0 overflow-hidden">
                        <div className="text-[8.5px] sm:text-[9px] uppercase tracking-tight sm:tracking-wider text-slate-400 font-semibold truncate">Role / Build</div>
                        <div className="text-[11px] font-semibold text-slate-200 mt-0.5 truncate">{member.buildType || member.role}</div>
                      </div>
                    </div>

                    <div className="flex items-center justify-between text-xs pt-1.5 border-t border-slate-800/60 gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="text-[10px] text-slate-500 shrink-0">Discord:</span>
                        {member.discordId ? (
                          <span className="font-mono text-[11px] text-slate-300 truncate">
                            {member.discord ? `@${member.discord}` : member.discordId}
                          </span>
                        ) : (
                          <button
                            type="button"
                            onClick={() => startEditingMember(member)}
                            className="text-[10px] font-semibold text-amber-400 bg-amber-500/10 border border-amber-500/30 px-1.5 py-0.5 rounded hover:bg-amber-500/20"
                          >
                            ⚠️ Link ID
                          </button>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <button
                          type="button"
                          onClick={() => setSelectedDetailMember(member)}
                          className="rounded border border-blue-500/40 bg-blue-500/10 px-2 py-1 text-[11px] font-semibold text-blue-200 hover:bg-blue-500/20 active:scale-95"
                        >
                          Stats
                        </button>
                        <button
                          type="button"
                          onClick={() => startEditingMember(member)}
                          className="p-1 rounded border border-slate-700 bg-slate-900 text-slate-300 hover:text-white"
                          title="Edit member"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setActionError(null);
                            setMemberToDelete(member);
                          }}
                          className="p-1 rounded border border-rose-500/40 bg-rose-500/10 text-rose-300 hover:text-rose-100 cursor-pointer"
                          title="Delete member"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Desktop Table View */}
      <div className="hidden md:block border border-slate-800 bg-slate-950/60 overflow-hidden rounded-lg">
        <div className="w-full max-h-[62vh] overflow-x-auto overflow-y-auto">
          <table className="w-full min-w-[760px] border-separate border-spacing-0 text-left text-sm">
            <thead className="bg-slate-900 text-xs uppercase tracking-[0.08em] text-slate-400">
              <tr>
                <th
                  className="sticky left-0 top-0 z-50 bg-slate-900 px-3 py-3 border-b border-r border-slate-800 shadow-[4px_0_12px_rgba(0,0,0,0.5)]"
                  aria-sort={sortField === "ign" ? (sortDirection === "asc" ? "ascending" : "descending") : "none"}
                >
                  <button
                    type="button"
                    onClick={() => handleSort("ign")}
                    className="group inline-flex items-center gap-2 font-bold uppercase tracking-wider text-slate-300 hover:text-white transition-colors cursor-pointer select-none"
                    aria-label={`Sort by IGN, currently ${sortField === "ign" ? sortDirection : "unsorted"}`}
                  >
                    <span>IGN</span>
                    <SortIndicator field="ign" currentField={sortField} direction={sortDirection} />
                  </button>
                </th>
                <th
                  className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800"
                  aria-sort={sortField === "class" ? (sortDirection === "asc" ? "ascending" : "descending") : "none"}
                >
                  <button
                    type="button"
                    onClick={() => handleSort("class")}
                    className="group inline-flex items-center gap-2 font-bold uppercase tracking-wider text-slate-300 hover:text-white transition-colors cursor-pointer select-none"
                    aria-label={`Sort by Class, currently ${sortField === "class" ? sortDirection : "unsorted"}`}
                  >
                    <span>Class</span>
                    <SortIndicator field="class" currentField={sortField} direction={sortDirection} />
                  </button>
                </th>
                <th className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800 font-bold uppercase tracking-wider text-slate-400">
                  Build
                </th>
                <th className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800 font-bold uppercase tracking-wider text-slate-400">
                  Attendance
                </th>
                <th
                  className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800"
                  aria-sort={sortField === "benchmark" ? (sortDirection === "asc" ? "ascending" : "descending") : "none"}
                >
                  <button
                    type="button"
                    onClick={() => handleSort("benchmark")}
                    className="group inline-flex items-center gap-2 font-bold uppercase tracking-wider text-slate-300 hover:text-white transition-colors cursor-pointer select-none"
                    aria-label={`Sort by Benchmark, currently ${sortField === "benchmark" ? sortDirection : "unsorted"}`}
                  >
                    <span>Benchmark</span>
                    <SortIndicator field="benchmark" currentField={sortField} direction={sortDirection} />
                  </button>
                </th>
                <th className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800 font-bold uppercase tracking-wider text-slate-400">
                  Recommendation
                </th>
                <th className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800 font-bold uppercase tracking-wider text-slate-400">
                  Status
                </th>
                <th className="sticky top-0 z-30 bg-slate-900 px-3 py-3 border-b border-slate-800 text-right font-bold uppercase tracking-wider text-slate-400">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((member) => {
                const entry = scoreByMember.get(member.id);
                const isEditing = editingMemberId === member.id;
                return (
                  <tr key={member.id} className="group hover:bg-slate-900/55 transition-colors">
                    <td className="sticky left-0 z-20 bg-slate-950 group-hover:bg-slate-900 px-3 py-3 shadow-[4px_0_12px_rgba(0,0,0,0.5)] border-r border-b border-slate-800/80 transition-colors">
                      {isEditing ? (
                        <div className="space-y-1.5 min-w-[175px]">
                          <input
                            id={`member-row-ign-${member.id}`}
                            name={`memberRowIgn_${member.id}`}
                            aria-label={`Edit IGN for ${member.ign}`}
                            type="text"
                            autoComplete="off"
                            value={getMemberDraftValue(member, "ign")}
                            onChange={(event) => updateMemberDraft(member.id, { ign: event.target.value })}
                            className={cx(
                              "w-full border border-slate-700 bg-slate-950 px-2 py-1 text-sm",
                              classNameTextStyles[getMemberDraftValue(member, "mainClass")]
                            )}
                          />
                          <input
                            id={`member-row-discord-id-${member.id}`}
                            name={`memberRowDiscordId_${member.id}`}
                            aria-label={`Edit Discord user ID for ${member.ign}`}
                            type="text"
                            autoComplete="off"
                            placeholder="Discord user ID"
                            value={getMemberDraftValue(member, "discordId") ?? ""}
                            onChange={(event) => updateMemberDraft(member.id, { discordId: event.target.value })}
                            className="w-full border border-slate-700 bg-slate-950 px-2 py-1 text-xs font-mono text-slate-200 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
                          />
                          <input
                            id={`member-row-discord-name-${member.id}`}
                            name={`memberRowDiscordName_${member.id}`}
                            aria-label={`Edit Discord handle for ${member.ign}`}
                            type="text"
                            autoComplete="off"
                            placeholder="Discord handle (optional)"
                            value={getMemberDraftValue(member, "discord") ?? ""}
                            onChange={(event) => updateMemberDraft(member.id, { discord: event.target.value })}
                            className="w-full border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-300 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
                          />
                        </div>
                      ) : (
                        <div className="flex flex-col items-start leading-tight">
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedDetailMember(member);
                              trackActivity("VIEW_MEMBER_DETAILS", member.ign, { class: member.mainClass, role: member.role });
                            }}
                            className="group/name inline-flex items-center gap-1.5 text-left font-semibold hover:underline hover:text-blue-300 transition-colors"
                            title="Click to view detailed stats"
                          >
                            <MemberName member={member} />
                            <span className="text-[10px] text-blue-400 opacity-60 group-hover/name:opacity-100">ℹ️</span>
                          </button>
                          {member.previousIgns && member.previousIgns.length > 0 && (
                            <span className="text-[10px] font-mono text-slate-400/80 tracking-tight" title={`Former names: ${member.previousIgns.join(", ")}`}>
                              ex: {member.previousIgns[member.previousIgns.length - 1]}
                            </span>
                          )}
                          {member.discordId ? (
                            <span className="mt-0.5 text-[10px] font-mono text-slate-500 truncate max-w-[175px]" title={`Discord user ID: ${member.discordId}`}>
                              {member.discord ? `@${member.discord}` : member.discordId}
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => startEditingMember(member)}
                              className="mt-0.5 text-[10px] font-semibold text-amber-400 hover:underline"
                            >
                              ⚠️ Link Discord ID
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-3 border-b border-slate-800/80">
                      {isEditing ? (
                        <select
                          id={`member-row-class-${member.id}`}
                          name={`memberRowClass_${member.id}`}
                          aria-label={`Edit class for ${member.ign}`}
                          value={getMemberDraftValue(member, "mainClass")}
                          onChange={(event) => {
                            const nextClass = event.target.value as ClassName;
                            updateMemberDraft(member.id, {
                              mainClass: nextClass,
                              buildType: getClassBuildType(nextClass),
                              role: getClassRole(nextClass)
                            });
                          }}
                          className="w-full min-w-[180px] border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100"
                        >
                          {(Object.keys(classStyles) as ClassName[])
                            .sort((a, b) => a.localeCompare(b))
                            .map((className) => (
                              <option key={className} value={className}>
                                {formatClassLabel(className)}
                              </option>
                            ))}
                        </select>
                      ) : (
                        <div className="relative inline-block quick-class-dropdown-container">
                          <button
                            type="button"
                            onClick={(e) => toggleQuickClassMenu(member.id, e.currentTarget)}
                            className="group/badge inline-flex items-center gap-1.5 transition active:scale-95 text-left rounded focus:outline-none focus:ring-1 focus:ring-blue-400"
                            title="Click to directly change class"
                          >
                            <ClassBadge className={member.mainClass} />
                            <span className="text-[10px] text-slate-500 group-hover/badge:text-blue-300 transition-colors">▾</span>
                          </button>
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-3 border-b border-slate-800/80 text-slate-300">
                      {isEditing ? (
                        <select
                          id={`member-row-build-${member.id}`}
                          name={`memberRowBuild_${member.id}`}
                          aria-label={`Edit build for ${member.ign}`}
                          value={getMemberDraftValue(member, "buildType")}
                          onChange={(event) =>
                            updateMemberDraft(member.id, { buildType: event.target.value })
                          }
                          className="w-full min-w-[160px] border border-slate-700 bg-slate-950 px-2 py-1 text-sm text-slate-100"
                        >
                          {getClassBuildOptions(getMemberDraftValue(member, "mainClass"), getMemberDraftValue(member, "buildType")).map((buildType) => (
                            <option key={buildType} value={buildType}>
                              {buildType}
                            </option>
                          ))}
                        </select>
                      ) : (
                        member.buildType
                      )}
                    </td>
                    <td className="px-3 py-3 border-b border-slate-800/80 text-slate-300">{member.attendanceScore}%</td>
                    <td className="px-3 py-3 border-b border-slate-800/80">
                      <div className="flex items-center gap-2">
                        <span className={cx("font-semibold", entry ? gradeStyles[entry.grade] : "text-slate-300")}>
                          {entry?.grade}
                        </span>
                        <span className="text-slate-500">{entry?.score}%</span>
                        {isEditing ? (
                          <button
                            type="button"
                            onClick={() => openStatsModal(member)}
                            aria-label="Edit stats"
                            title="Edit stats"
                            className="ml-1 inline-flex h-7 w-7 items-center justify-center border border-slate-700 bg-slate-950 text-slate-200 transition hover:border-blue-300 hover:text-blue-200"
                          >
                            <Pencil className="h-3.5 w-3.5" />
                          </button>
                        ) : null}
                      </div>
                    </td>
                    <td className="px-3 py-3 border-b border-slate-800/80">
                      {member.status === "Inactive" || member.status === "Retired" ? (
                        <span className="rounded px-2 py-1 text-xs text-slate-500 bg-slate-900/60 border border-slate-800">—</span>
                      ) : (
                        <span
                          className={cx(
                            "rounded px-2 py-1 text-xs font-semibold",
                            recommendationByMemberId.get(member.id) === "Main"
                              ? "bg-blue-400/15 text-blue-200"
                              : "bg-slate-700 text-slate-300"
                          )}
                        >
                          {recommendationByMemberId.get(member.id) ?? "Sub"}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-3 border-b border-slate-800/80">
                      {isEditing ? (
                        <select
                          id={`member-row-status-${member.id}`}
                          name={`memberRowStatus_${member.id}`}
                          aria-label={`Edit status for ${member.ign}`}
                          value={member.status}
                          onChange={(event) => {
                            const newStatus = event.target.value as Member["status"];
                            if (newStatus !== member.status) {
                              setActionError(null);
                              setStatusChangeTarget({ member, targetStatus: newStatus });
                            }
                          }}
                          className={cx(
                            "w-full min-w-[120px] border px-2 py-1 text-sm bg-[#0b1329] focus:outline-none focus:ring-1 focus:ring-cyan-500",
                            member.status === "Active"
                              ? "border-emerald-500/50 text-emerald-300"
                              : member.status === "Inactive"
                              ? "border-slate-700 text-slate-400"
                              : "border-rose-700/50 text-rose-300"
                          )}
                        >
                          {memberStatusOptions.map((status) => (
                            <option key={status} value={status} className="bg-[#0b1329] text-slate-200">
                              {status}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setActionError(null);
                            const nextStatus: Member["status"] = member.status === "Active" ? "Inactive" : "Active";
                            setStatusChangeTarget({ member, targetStatus: nextStatus });
                          }}
                          className={cx(
                            "inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-semibold border transition active:scale-95 cursor-pointer hover:opacity-85",
                            member.status === "Active"
                              ? "bg-emerald-400/15 text-emerald-200 border-emerald-500/30"
                              : member.status === "Inactive"
                              ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                              : "bg-slate-700 text-slate-300 border-slate-600"
                          )}
                          title={`Click to switch to ${member.status === "Active" ? "Inactive" : "Active"}`}
                        >
                          <span>{member.status}</span>
                          <span className="text-[10px] opacity-60">⇄</span>
                        </button>
                      )}
                    </td>
                    <td className="px-3 py-3 border-b border-slate-800/80 text-right">
                      <div className="flex justify-end gap-2">
                        {isEditing ? (
                          <div className="flex items-center gap-1">
                            <button
                              onClick={() => cancelEditingMember(member.id)}
                              aria-label="Cancel editing"
                              title="Cancel editing"
                              className="inline-flex items-center gap-1 border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-400 transition hover:border-slate-500 hover:text-slate-200"
                              type="button"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                            <button
                              onClick={async () => {
                                const draft = memberEditDrafts[member.id];
                                if (!draft) {
                                  setEditingMemberId(null);
                                  return;
                                }
                                setIsSavingMemberId(member.id);
                                const res = await persistMemberChanges(member, draft);
                                setIsSavingMemberId(null);
                                if (res.success) {
                                  updateMember(member.id, (c) => ({
                                    ...c,
                                    ...draft,
                                    ...(res.member ? {
                                      ign: res.member.ign,
                                      discordId: res.member.discordId,
                                      discord: res.member.discord,
                                      mainClass: res.member.mainClass,
                                      buildType: res.member.buildType,
                                      role: res.member.role,
                                      previousIgns: res.member.previousIgns ?? c.previousIgns
                                    } : {})
                                  }));
                                  cancelEditingMember(member.id);
                                  if (pendingNewMemberId === member.id) {
                                    setPendingNewMemberId(null);
                                  }
                                  setFeedbackToast({
                                    id: `toast-${Date.now()}`,
                                    message: `Saved changes for ${draft.ign || member.ign}`,
                                    type: "success"
                                  });
                                } else {
                                  setFeedbackToast({
                                    id: `toast-err-${Date.now()}`,
                                    message: `Failed to save ${member.ign}: ${res.error}`,
                                    type: "error"
                                  });
                                }
                              }}
                              disabled={isSavingMemberId === member.id}
                              aria-label="Done editing member"
                              title="Done editing member"
                              className="inline-flex items-center gap-2 border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 transition hover:border-ether-300 hover:text-ether-200 disabled:opacity-50"
                              type="button"
                            >
                              <Check className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        ) : (
                          <button
                            onClick={() => startEditingMember(member)}
                            aria-label="Edit member"
                            title="Edit member"
                            className="inline-flex items-center gap-2 border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 transition hover:border-ether-300 hover:text-ether-200"
                            type="button"
                          >
                            <Pencil className="h-3.5 w-3.5" />
                          </button>
                        )}
                        <button
                          onClick={() => {
                            if (isEditing) cancelEditingMember(member.id);
                            setActionError(null);
                            setMemberToDelete(member);
                          }}
                          aria-label="Delete member"
                          title="Delete member"
                          className="inline-flex items-center gap-2 border border-rose-500/50 bg-rose-500/10 px-2 py-1 text-xs text-rose-200 transition hover:border-rose-300 hover:text-rose-100 cursor-pointer"
                          type="button"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
      {statsModalMember && statsBenchmark ? (
        <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/70 p-2 sm:p-4">
          <div className="flex max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] w-full max-w-2xl flex-col rounded-lg border border-slate-700 bg-slate-950 overflow-hidden shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 shrink-0">
              <div>
                <h3 className="text-sm font-semibold text-slate-100">
                  Input Stats - {statsModalMember.ign}
                </h3>
                <p className="text-xs text-slate-400">
                  {formatClassLabel(statsModalMember.mainClass)} standards
                </p>
              </div>
              <button
                type="button"
                onClick={closeStatsModal}
                disabled={isSavingStatsModal}
                className="inline-flex h-8 w-8 items-center justify-center rounded border border-slate-700 bg-slate-900 text-slate-300 transition hover:text-slate-100 disabled:opacity-50"
                aria-label="Close stats modal"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {statsModalError && (
              <div className="border-b border-rose-500/50 bg-rose-950/40 px-4 py-2 text-xs text-rose-300 shrink-0">
                {statsModalError}
              </div>
            )}
            <div className="flex-1 overflow-y-auto p-4">
              <div className="grid gap-3 sm:grid-cols-2">
                {statsBenchmark.requirements.map((requirement) => (
                  <label key={requirement.key} htmlFor={`member-stat-modal-${requirement.key}`} className="space-y-1">
                    <span className="text-xs text-slate-300">{requirement.label}</span>
                    <input
                      id={`member-stat-modal-${requirement.key}`}
                      name={`memberStatModal_${requirement.key}`}
                      type="text"
                      autoComplete="off"
                      disabled={isSavingStatsModal}
                      value={statsDraft[requirement.key] ?? ""}
                      onChange={(event) =>
                        setStatsDraft((current) => ({ ...current, [requirement.key]: event.target.value }))
                      }
                      placeholder={`Min ${formatNumber(requirement.min)} • Rec ${formatNumber(requirement.recommended)}`}
                      className="w-full border border-slate-700 bg-slate-900 px-2 py-2 text-sm text-slate-100 placeholder:text-slate-500 disabled:opacity-50"
                    />
                    <span className="text-[11px] text-slate-500">
                      Weight {requirement.weight}% • {requirement.priority}
                    </span>
                  </label>
                ))}
              </div>
            </div>
            <div className="flex justify-end gap-2 border-t border-slate-800 px-4 py-3 shrink-0">
              <button
                type="button"
                onClick={closeStatsModal}
                disabled={isSavingStatsModal}
                className="inline-flex items-center rounded border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 transition hover:border-slate-500 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={saveStatsModal}
                disabled={isSavingStatsModal}
                className="inline-flex items-center rounded border border-relic-300/70 bg-gradient-to-r from-blue-950 via-blue-700 to-blue-500 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50"
              >
                {isSavingStatsModal ? "Saving..." : "Save Stats"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {selectedDetailMember ? (
        <MemberDetailModal
          member={selectedDetailMember}
          onClose={() => setSelectedDetailMember(null)}
          classBenchmarks={classBenchmarks}
          rosters={rosters}
          warMode={warMode}
          raidLeadersByGroup={raidLeadersByGroup}
          guildMembers={guildMembers}
          onUpdateMember={handleUpdateMemberFromDetailModal}
          authUser={authUser}
        />
      ) : null}

      {feedbackToast && (
        <div className="fixed bottom-6 right-6 z-50 flex items-center gap-3 rounded-lg border border-slate-700 bg-slate-950/95 px-4 py-2.5 shadow-2xl backdrop-blur-md animate-in fade-in slide-in-from-bottom-2 duration-200">
          <span className={feedbackToast.type === "success" ? "text-emerald-400 font-bold" : "text-rose-400 font-bold"}>
            {feedbackToast.type === "success" ? "✓" : "⚠️"}
          </span>
          <span className="text-xs font-medium text-slate-200">{feedbackToast.message}</span>
          {feedbackToast.undoAction && (
            <button
              type="button"
              onClick={async () => {
                const action = feedbackToast.undoAction;
                setFeedbackToast(null);
                if (action) await action();
              }}
              className="rounded bg-slate-800 px-2 py-0.5 text-xs font-bold text-amber-300 hover:text-white transition active:scale-95"
            >
              Undo
            </button>
          )}
          <button
            type="button"
            onClick={() => setFeedbackToast(null)}
            className="text-slate-500 hover:text-slate-300 ml-1 text-xs"
          >
            ✕
          </button>
        </div>
      )}

      <JobChangeQueueModal
        isOpen={isJobQueueOpen}
        onClose={() => setIsJobQueueOpen(false)}
        requests={jobRequests}
        onApprove={handleApproveJobChange}
        onDecline={handleDeclineJobChange}
        isLoading={loadingJobRequests}
        totalPending={totalPendingRequests}
        hasMorePending={hasMorePendingRequests}
        onLoadMore={handleLoadMoreJobRequests}
        isLoadingMore={loadingMoreJobRequests}
      />

      <GuildImportModal
        isOpen={isImportModalOpen}
        onClose={() => setIsImportModalOpen(false)}
        authUser={authUser}
        onImportSuccess={async () => {
          try {
            const res = await fetch("/api/members", { cache: "no-store" });
            if (res.ok) {
              const data = await res.json();
              if (Array.isArray(data.data)) {
                setGuildMembers(data.data);
              }
            }
          } catch {}
        }}
      />

      <PilotRegistryModal
        isOpen={isPilotModalOpen}
        onClose={() => setIsPilotModalOpen(false)}
        members={guildMembers}
      />

      <AddMemberModal
        isOpen={isAddMemberModalOpen}
        onClose={() => setIsAddMemberModalOpen(false)}
        onAddMember={handleCreateMemberFromModal}
      />

      <MemberDeleteModal
        isOpen={Boolean(memberToDelete)}
        member={memberToDelete}
        onClose={() => {
          setMemberToDelete(null);
          setActionError(null);
        }}
        onConfirm={handleConfirmDelete}
        isProcessing={isProcessingAction}
        error={actionError}
      />

      <MemberStatusModal
        isOpen={Boolean(statusChangeTarget)}
        target={statusChangeTarget}
        onClose={() => {
          setStatusChangeTarget(null);
          setActionError(null);
        }}
        onConfirm={handleConfirmStatusChange}
        isProcessing={isProcessingAction}
        error={actionError}
      />

      {typeof document !== "undefined" && quickClassMember && quickClassAnchorRect
        ? createPortal(
            <div
              role="menu"
              aria-label={`Change class for ${quickClassMember.ign}`}
              style={{
                position: "fixed",
                left: quickClassAnchorRect.left,
                ...(quickClassAnchorRect.openUpward
                  ? {
                      bottom: Math.max(
                        8,
                        (typeof window !== "undefined" ? window.innerHeight : 768) -
                          quickClassAnchorRect.top +
                          6
                      ),
                    }
                  : {
                      top: quickClassAnchorRect.bottom + 6,
                    }),
              }}
              className="quick-class-dropdown-container quick-class-dropdown-portal z-[130] w-52 max-h-64 overflow-y-auto rounded-lg border border-slate-700 bg-slate-950 p-1.5 shadow-2xl"
            >
              <div className="px-2 py-1 text-[10px] uppercase font-bold text-slate-400 border-b border-slate-800 mb-1 flex items-center justify-between">
                <span>Change Class</span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    closeQuickClassMenu();
                  }}
                  className="text-slate-400 hover:text-white"
                  aria-label="Close change class menu"
                >
                  ✕
                </button>
              </div>
              {(Object.keys(classStyles) as ClassName[])
                .sort((a, b) => a.localeCompare(b))
                .map((cls) => {
                  const isSelected = cls === quickClassMember.mainClass;
                  return (
                    <button
                      key={cls}
                      type="button"
                      role="menuitem"
                      onClick={() => handleQuickClassSelect(quickClassMember, cls)}
                      className={cx(
                        "w-full flex items-center justify-between gap-2 px-2 py-1.5 rounded text-xs text-left transition hover:bg-slate-800/80 cursor-pointer",
                        isSelected ? "bg-blue-600/20 text-blue-200 font-semibold" : "text-slate-300"
                      )}
                    >
                      <div className="flex items-center gap-2 truncate">
                        <ClassIcon className={cls} size="w-3.5 h-3.5" />
                        <span className="truncate">{formatClassLabel(cls)}</span>
                      </div>
                      {isSelected && <Check className="h-3.5 w-3.5 text-blue-400 shrink-0" />}
                    </button>
                  );
                })}
            </div>,
            document.body
          )
        : null}
    </section>
  );
}
