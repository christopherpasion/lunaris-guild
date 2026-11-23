"use client";

import React, { useState, useRef, useEffect, useMemo } from "react";
import { createPortal } from "react-dom";
import {
  Upload,
  FileText,
  AlertTriangle,
  CheckCircle2,
  X,
  RefreshCw,
  ArrowRight,
  ShieldAlert,
  Database,
  Search,
  Check,
  UserCheck,
  UserX,
  UserPlus,
  HelpCircle,
  Save,
  Sparkles,
} from "lucide-react";
import type { AuthUser } from "@/src/lib/auth";
import { isGodAdminAccount } from "@/src/lib/godadmin";
import { isTrailblazerOrHigherTitle } from "@/src/lib/title-utils";
import type {
  GuildImportPreview,
  PreviewRow,
  SuggestedCandidate,
  UnmatchedCsvRecord,
  MissingSqlRecord,
  ImportResolutions,
} from "@/src/lib/guild-import";

export interface GuildImportModalProps {
  isOpen: boolean;
  onClose: () => void;
  authUser?: AuthUser | null;
  onImportSuccess?: () => void;
}

const DRAFT_STORAGE_KEY = "lunaris_guild_import_draft_v1";

export function GuildImportModal({
  isOpen,
  onClose,
  authUser,
  onImportSuccess,
}: GuildImportModalProps) {
  const [file, setFile] = useState<File | null>(null);
  const [isLoadingPreview, setIsLoadingPreview] = useState(false);
  const [isConfirming, setIsConfirming] = useState(false);
  const [isImportCompleted, setIsImportCompleted] = useState(false);
  const [reviewOnly, setReviewOnly] = useState<boolean>(false);
  const [preview, setPreview] = useState<GuildImportPreview | null>(null);
  const [resolutions, setResolutions] = useState<ImportResolutions>({
    csvDecisions: {},
    missingDecisions: {},
  });
  const [errorNotice, setErrorNotice] = useState<string | null>(null);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<
    "unresolved" | "all" | "updated" | "new" | "missing" | "unchanged"
  >("unresolved");
  const [searchQuery, setSearchQuery] = useState("");

  const fileInputRef = useRef<HTMLInputElement>(null);
  const canConfirmAsAdmin =
    Boolean(authUser && ["admin", "superadmin", "godadmin"].includes((authUser.role || "").toLowerCase())) ||
    isGodAdminAccount(authUser);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!isOpen || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !isConfirming) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, isConfirming, onClose]);

  // Load draft resolutions from localStorage if present
  useEffect(() => {
    try {
      const saved = localStorage.getItem(DRAFT_STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed === "object") {
          setResolutions(parsed);
        }
      }
    } catch {}
  }, []);

  // Filtered rows for the inspection table (MUST be called before early return to respect Rules of Hooks)
  const filteredRows = useMemo(() => {
    if (!preview) return [];
    return preview.rows.filter((r) => {
      if (activeTab === "updated" && r.classification !== "updated") return false;
      if (activeTab === "new" && r.classification !== "new") return false;
      if (activeTab === "missing" && r.classification !== "missing") return false;
      if (activeTab === "unchanged" && r.classification !== "unchanged") return false;
      if (activeTab === "unresolved" && r.classification !== "unresolved") return false;

      if (!searchQuery.trim()) return true;
      const q = searchQuery.toLowerCase();
      return (
        r.player.toLowerCase().includes(q) ||
        r.rawClass.toLowerCase().includes(q) ||
        r.normalizedClass.toLowerCase().includes(q) ||
        (r.existingIgn && r.existingIgn.toLowerCase().includes(q))
      );
    });
  }, [preview, activeTab, searchQuery]);

  if (!isOpen) return null;

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const selected = e.target.files?.[0];
    if (!selected) return;

    const ext = selected.name.toLowerCase();
    if (!ext.endsWith(".csv") && !ext.endsWith(".xlsx")) {
      setErrorNotice("Invalid file format. Please upload an official .csv or .xlsx export.");
      return;
    }

    setFile(selected);
    setIsImportCompleted(false);
    setErrorNotice(null);
    setSuccessNotice(null);
    setPreview(null);
    await uploadAndPreview(selected, resolutions);
  };

  const uploadAndPreview = async (selectedFile: File, activeResolutions?: ImportResolutions) => {
    setIsLoadingPreview(true);
    setErrorNotice(null);
    try {
      const formData = new FormData();
      formData.append("file", selectedFile);
      if (activeResolutions) {
        formData.append("resolutions", JSON.stringify(activeResolutions));
      }

      const res = await fetch("/api/admin/members/import/preview", {
        method: "POST",
        body: formData,
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to parse and preview export.");
      }

      setPreview(data.preview);
      if (typeof data.reviewOnly === "boolean") {
        setReviewOnly(data.reviewOnly);
      }
    } catch (err: any) {
      setErrorNotice(err.message || "An unexpected error occurred while parsing the file.");
    } finally {
      setIsLoadingPreview(false);
    }
  };

  const saveDraft = () => {
    try {
      localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(resolutions));
      setSuccessNotice("Review decisions saved as local draft.");
      setTimeout(() => setSuccessNotice(null), 3500);
    } catch (err: any) {
      setErrorNotice("Failed to save draft to local storage.");
    }
  };

  const handleResolveRename = async (csvPlayer: string, candidate: SuggestedCandidate) => {
    setIsImportCompleted(false);
    const next: ImportResolutions = {
      csvDecisions: {
        ...resolutions.csvDecisions,
        [csvPlayer]: { action: "rename", csvPlayer, targetMemberId: candidate.memberId },
      },
      missingDecisions: {
        ...resolutions.missingDecisions,
        [candidate.memberId]: { action: "renamed_to_csv", memberId: candidate.memberId, matchedCsvPlayer: csvPlayer },
      },
    };
    setResolutions(next);
    if (file) {
      await uploadAndPreview(file, next);
    }
  };

  const handleResolveReactivate = async (csvPlayer: string, inactiveMemberId: string) => {
    setIsImportCompleted(false);
    const next: ImportResolutions = {
      ...resolutions,
      csvDecisions: {
        ...resolutions.csvDecisions,
        [csvPlayer]: { action: "reactivate", csvPlayer, targetMemberId: inactiveMemberId },
      },
    };
    setResolutions(next);
    if (file) {
      await uploadAndPreview(file, next);
    }
  };

  const handleResolveNewMember = async (csvPlayer: string) => {
    setIsImportCompleted(false);
    const next: ImportResolutions = {
      ...resolutions,
      csvDecisions: {
        ...resolutions.csvDecisions,
        [csvPlayer]: { action: "new_member", csvPlayer },
      },
    };
    setResolutions(next);
    if (file) {
      await uploadAndPreview(file, next);
    }
  };

  const handleResolveInactive = async (memberId: string) => {
    setIsImportCompleted(false);
    const next: ImportResolutions = {
      ...resolutions,
      missingDecisions: {
        ...resolutions.missingDecisions,
        [memberId]: { action: "proposed_inactive", memberId },
      },
    };
    setResolutions(next);
    if (file) {
      await uploadAndPreview(file, next);
    }
  };

  const handleResetResolution = async (csvPlayer?: string, memberId?: string) => {
    setIsImportCompleted(false);
    const nextCsv = { ...resolutions.csvDecisions };
    const nextMiss = { ...resolutions.missingDecisions };
    if (csvPlayer) {
      const existingCsvDec = nextCsv[csvPlayer];
      if (existingCsvDec?.targetMemberId) {
        delete nextMiss[existingCsvDec.targetMemberId];
      }
      delete nextCsv[csvPlayer];
    }
    if (memberId) {
      const existingMissDec = nextMiss[memberId];
      if (existingMissDec?.matchedCsvPlayer) {
        delete nextCsv[existingMissDec.matchedCsvPlayer];
      }
      delete nextMiss[memberId];
    }

    const next: ImportResolutions = { csvDecisions: nextCsv, missingDecisions: nextMiss };
    setResolutions(next);
    if (file) {
      await uploadAndPreview(file, next);
    }
  };

  const handleAutoFillHighConfidence = async () => {
    if (!preview) return;
    setIsImportCompleted(false);
    const nextCsv = { ...resolutions.csvDecisions };
    const nextMiss = { ...resolutions.missingDecisions };

    for (const rec of preview.unmatchedCsvRecords) {
      if (nextCsv[rec.player]) continue;
      const highCandidate = rec.suggestedCandidates.find((c) => c.confidence === "high");
      if (highCandidate && !nextMiss[highCandidate.memberId]) {
        nextCsv[rec.player] = { action: "rename", csvPlayer: rec.player, targetMemberId: highCandidate.memberId };
        nextMiss[highCandidate.memberId] = { action: "renamed_to_csv", memberId: highCandidate.memberId, matchedCsvPlayer: rec.player };
      }
    }

    const next: ImportResolutions = { csvDecisions: nextCsv, missingDecisions: nextMiss };
    setResolutions(next);
    if (file) {
      await uploadAndPreview(file, next);
    }
  };

  const handleConfirmImport = async () => {
    if (!file || !preview) return;
    if (reviewOnly) {
      setErrorNotice("Guild import confirmation is locked in Review-Only Mode (ENABLE_GUILD_IMPORT_APPLY=false).");
      return;
    }
    setIsConfirming(true);
    setErrorNotice(null);
    setSuccessNotice(null);

    try {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("resolutions", JSON.stringify(resolutions));

      const res = await fetch("/api/admin/members/import/confirm", {
        method: "POST",
        body: formData,
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Confirmation failed. Recheck data integrity.");
      }

      setSuccessNotice(data.message || "Authoritative guild snapshot successfully accepted.");
      setIsImportCompleted(true);
      localStorage.removeItem(DRAFT_STORAGE_KEY);
      if (onImportSuccess) {
        onImportSuccess();
      }
    } catch (err: any) {
      setErrorNotice(err.message || "Failed to commit and apply official export.");
    } finally {
      setIsConfirming(false);
    }
  };

  const modalNode = (
    <div style={{ margin: 0 }} className="fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-4 overflow-y-auto">
      <div className="relative w-full max-w-6xl max-h-[92vh] flex flex-col bg-slate-900 border border-slate-700 rounded-xl shadow-2xl overflow-hidden">
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-slate-950/60">
          <div className="flex items-center gap-3">
            <div className="p-2 bg-indigo-500/10 border border-indigo-500/20 rounded-lg text-indigo-400">
              <Database className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                Official In-Game Guild Import
                <span className="text-xs px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-mono">
                  Primary Authority
                </span>
                {reviewOnly && (
                  <span className="text-xs px-2.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/40 font-semibold flex items-center gap-1.5 shadow-sm">
                    <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
                    Review-Only Mode
                  </span>
                )}
              </h2>
              <p className="text-xs text-slate-400">
                Authoritative SQL snapshot import (.csv / .xlsx) with interactive identity resolution.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-2 text-slate-400 hover:text-slate-200 rounded-lg hover:bg-slate-800 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {/* Notifications */}
          {errorNotice && (
            <div className="flex items-start gap-3 p-4 bg-rose-500/10 border border-rose-500/30 rounded-lg text-rose-300 text-sm">
              <AlertTriangle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
              <div className="flex-1">{errorNotice}</div>
            </div>
          )}

          {successNotice && (
            <div className="flex items-start gap-3 p-4 bg-emerald-500/10 border border-emerald-500/30 rounded-lg text-emerald-300 text-sm">
              <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
              <div className="flex-1">{successNotice}</div>
            </div>
          )}

          {/* Review-Only Mode Active Informational Banner */}
          {reviewOnly && (
            <div className="flex items-center gap-3 p-3.5 bg-amber-500/10 border border-amber-500/30 rounded-lg text-amber-200 text-xs">
              <ShieldAlert className="w-5 h-5 text-amber-400 shrink-0" />
              <div className="flex-1">
                <span className="font-semibold text-amber-300">Review-Only Mode Active:</span> Official CSV/Excel parsing, candidate resolution, and diff inspection are enabled, but database mutations are locked on this deployment (<code>ENABLE_GUILD_IMPORT_APPLY=false</code>).
              </div>
            </div>
          )}

          {/* Upload Zone */}
          {!preview && (
            <div
              onClick={() => fileInputRef.current?.click()}
              className="border-2 border-dashed border-slate-700 hover:border-indigo-500/60 bg-slate-950/40 rounded-xl p-8 flex flex-col items-center justify-center cursor-pointer transition group"
            >
              <input
                id="guild-import-file-input"
                name="guildImportFile"
                aria-label="Upload official guild export CSV or XLSX file"
                ref={fileInputRef}
                type="file"
                accept=".csv, .xlsx"
                className="hidden"
                onChange={handleFileChange}
              />
              <div className="p-4 bg-slate-800/80 rounded-full group-hover:scale-105 group-hover:bg-indigo-500/20 text-slate-400 group-hover:text-indigo-400 transition mb-3">
                <Upload className="w-8 h-8" />
              </div>
              <p className="text-sm font-semibold text-slate-200">
                Click to browse or drop official in-game export here
              </p>
              <p className="text-xs text-slate-500 mt-1">
                Supports .csv and .xlsx files (Read-only comparison preview)
              </p>
              {isLoadingPreview && (
                <div className="flex items-center gap-2 mt-4 text-xs text-indigo-400">
                  <RefreshCw className="w-4 h-4 animate-spin" />
                  Parsing file and performing read-only SQL comparison...
                </div>
              )}
            </div>
          )}

          {/* Preview & Resolution Panel */}
          {preview && (
            <div className="space-y-6">
              {/* File Info & Draft Save Bar */}
              <div className="flex flex-wrap items-center justify-between gap-4 p-4 bg-slate-950/60 border border-slate-800 rounded-lg">
                <div className="flex items-center gap-3">
                  <FileText className="w-5 h-5 text-indigo-400" />
                  <div>
                    <span className="text-sm font-semibold text-slate-200">{preview.fileInfo.filename}</span>
                    <span className="text-xs text-slate-400 ml-2">
                      ({preview.fileInfo.totalRecords} records, format: {preview.fileInfo.format.toUpperCase()})
                    </span>
                    <div className="text-[11px] font-mono text-slate-500 mt-0.5">
                      SHA-256: {preview.fileInfo.checksum.substring(0, 16)}...
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    onClick={saveDraft}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs rounded-lg transition"
                  >
                    <Save className="w-3.5 h-3.5" />
                    Save Draft
                  </button>
                  <button
                    onClick={() => {
                      setFile(null);
                      setPreview(null);
                      setIsImportCompleted(false);
                      setErrorNotice(null);
                      setSuccessNotice(null);
                      setResolutions({ csvDecisions: {}, missingDecisions: {} });
                    }}
                    className="px-3 py-1.5 text-xs text-slate-400 hover:text-slate-200 hover:bg-slate-800 rounded-lg transition"
                  >
                    Upload Different File
                  </button>
                </div>
              </div>

              {/* Statistics Overview Cards */}
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
                <div className="p-3 bg-slate-800/40 border border-slate-700/60 rounded-lg">
                  <div className="text-[11px] text-slate-400">Total in Export</div>
                  <div className="text-xl font-bold text-slate-100 font-mono mt-0.5">
                    {preview.summary.totalInExport}
                  </div>
                </div>
                <div className="p-3 bg-slate-800/40 border border-slate-700/60 rounded-lg">
                  <div className="text-[11px] text-emerald-400">Directly Matched</div>
                  <div className="text-xl font-bold text-emerald-300 font-mono mt-0.5">
                    {preview.summary.matchedCount}
                  </div>
                </div>
                <div className="p-3 bg-slate-800/40 border border-slate-700/60 rounded-lg">
                  <div className="text-[11px] text-blue-400">Verified Renames</div>
                  <div className="text-xl font-bold text-blue-300 font-mono mt-0.5">
                    {preview.summary.resolvedRenamesCount}
                  </div>
                </div>
                <div className="p-3 bg-slate-800/40 border border-slate-700/60 rounded-lg">
                  <div className="text-[11px] text-indigo-400">New Members</div>
                  <div className="text-xl font-bold text-indigo-300 font-mono mt-0.5">
                    {preview.summary.newCount}
                  </div>
                </div>
                <div className="p-3 bg-slate-800/40 border border-slate-700/60 rounded-lg">
                  <div className="text-[11px] text-slate-400">Proposed Inactive</div>
                  <div className="text-xl font-bold text-slate-300 font-mono mt-0.5">
                    {preview.summary.missingCount}
                  </div>
                </div>
                <div className={`p-3 border rounded-lg ${
                  preview.summary.unresolvedCount > 0
                    ? "bg-amber-500/10 border-amber-500/40"
                    : "bg-slate-800/40 border-slate-700/60"
                }`}>
                  <div className={`text-[11px] ${preview.summary.unresolvedCount > 0 ? "text-amber-400 font-semibold" : "text-slate-400"}`}>
                    Unresolved
                  </div>
                  <div className={`text-xl font-bold font-mono mt-0.5 ${preview.summary.unresolvedCount > 0 ? "text-amber-300" : "text-slate-400"}`}>
                    {preview.summary.unresolvedCount}
                  </div>
                </div>
                <div className={`p-3 border rounded-lg ${
                  preview.summary.expectedFinalActiveCount <= 150
                    ? "bg-slate-800/40 border-emerald-500/30"
                    : "bg-rose-500/10 border-rose-500/40"
                }`}>
                  <div className="text-[11px] text-slate-300">Expected Active</div>
                  <div className="text-xl font-bold font-mono mt-0.5 flex items-baseline gap-1">
                    <span className={preview.summary.expectedFinalActiveCount <= 150 ? "text-emerald-400" : "text-rose-400"}>
                      {preview.summary.expectedFinalActiveCount}
                    </span>
                    <span className="text-xs text-slate-500">/ 150</span>
                  </div>
                </div>
              </div>

              {/* Verified KICMARS Alias Callout */}
              {preview.kicmarsResolved && (
                <div className="flex items-center gap-3 p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-lg text-xs text-emerald-300">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                  <div>
                    <strong>Operator-Verified Alias Preserved:</strong> Official CSV player{" "}
                    <code className="px-1 py-0.5 bg-emerald-500/20 rounded font-bold">
                      {preview.kicmarsResolved.csvName}
                    </code>{" "}
                    is matched to SQL member{" "}
                    <code className="px-1 py-0.5 bg-emerald-500/20 rounded font-bold">
                      {preview.kicmarsResolved.sqlName}
                    </code>{" "}
                    (UUID: {preview.kicmarsResolved.memberId}). Discord identity, statistics and Sheet Slot 5 preserved.
                  </div>
                </div>
              )}

              {/* Tab Navigation & Search */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
                <div className="flex items-center gap-1 overflow-x-auto">
                  <button
                    onClick={() => setActiveTab("unresolved")}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition flex items-center gap-1.5 ${
                      activeTab === "unresolved"
                        ? "bg-amber-500/20 text-amber-300 border border-amber-500/30"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <HelpCircle className="w-3.5 h-3.5" />
                    Review Unresolved ({preview.summary.unresolvedCount})
                  </button>
                  <button
                    onClick={() => setActiveTab("all")}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                      activeTab === "all" ? "bg-slate-800 text-slate-100" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    All Records ({preview.rows.length})
                  </button>
                  <button
                    onClick={() => setActiveTab("updated")}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                      activeTab === "updated" ? "bg-slate-800 text-slate-100" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Updates & Renames ({preview.summary.updatedCount})
                  </button>
                  <button
                    onClick={() => setActiveTab("new")}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                      activeTab === "new" ? "bg-slate-800 text-slate-100" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    New Members ({preview.summary.newCount})
                  </button>
                  <button
                    onClick={() => setActiveTab("missing")}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                      activeTab === "missing" ? "bg-slate-800 text-slate-100" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Proposed Inactive ({preview.summary.missingCount})
                  </button>
                  <button
                    onClick={() => setActiveTab("unchanged")}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                      activeTab === "unchanged" ? "bg-slate-800 text-slate-100" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Unchanged ({preview.summary.unchangedCount})
                  </button>
                </div>

                <div className="relative">
                  <Search className="w-4 h-4 absolute left-3 top-2.5 text-slate-500" />
                  <input
                    id="guild-import-preview-search"
                    name="guildImportPreviewSearch"
                    type="text"
                    autoComplete="off"
                    aria-label="Search imported players or classes"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search player or class..."
                    className="pl-9 pr-3 py-1.5 bg-slate-950 border border-slate-800 rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                  />
                </div>
              </div>

              {/* Identity Resolution Interface (When Unresolved Tab is Active) */}
              {activeTab === "unresolved" && (
                <div className="space-y-6">
                  {/* Quick Action Banner */}
                  {preview.summary.unresolvedCount > 0 && (
                    <div className="flex items-center justify-between p-4 bg-indigo-500/10 border border-indigo-500/20 rounded-xl">
                      <div>
                        <div className="text-xs font-semibold text-indigo-300 flex items-center gap-1.5">
                          <Sparkles className="w-4 h-4 text-indigo-400" />
                          Interactive Identity Resolution Engine
                        </div>
                        <div className="text-[11px] text-slate-400 mt-0.5">
                          Every unmatched in-game name must be explicitly classified as a verified rename, new member, or conflict.
                        </div>
                      </div>
                      <button
                        onClick={handleAutoFillHighConfidence}
                        className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold rounded-lg shadow transition"
                      >
                        Auto-Fill High Confidence Matches
                      </button>
                    </div>
                  )}

                  {/* Unmatched CSV Records Review Cards */}
                  <div className="space-y-3">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                      Unmatched CSV Records ({preview.unmatchedCsvRecords.length})
                    </h3>

                    {preview.unmatchedCsvRecords.length === 0 ? (
                      <div className="p-4 bg-slate-950/40 border border-slate-800 rounded-lg text-center text-xs text-slate-500">
                        All CSV records have been matched or resolved.
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {preview.unmatchedCsvRecords.map((rec) => {
                          const topCandidate = rec.suggestedCandidates[0];
                          const isResolved = rec.resolution?.action !== "unresolved";

                          return (
                            <div
                              key={rec.player}
                              className={`p-4 rounded-xl border transition ${
                                isResolved
                                  ? "bg-slate-950/40 border-slate-800 opacity-75"
                                  : "bg-slate-950/90 border-slate-700 shadow-md"
                              }`}
                            >
                              <div className="flex items-start justify-between gap-3">
                                <div>
                                  <div className="text-sm font-bold text-slate-100 flex items-center gap-2">
                                    {rec.player}
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 font-mono">
                                      Row #{rec.rowNumber}
                                    </span>
                                  </div>
                                  <div className="text-xs text-slate-400 mt-0.5">
                                    {rec.normalizedClass} • Gear Score:{" "}
                                    <span className="font-mono text-indigo-300 font-semibold">
                                      {rec.gearScore.toLocaleString()}
                                    </span>
                                    {rec.title && <span className="text-slate-500 ml-1">({rec.title})</span>}
                                  </div>
                                </div>

                                {rec.resolution?.action === "rename" && (
                                  <span className="px-2 py-0.5 bg-blue-500/20 text-blue-300 border border-blue-500/30 text-[10px] rounded-full font-semibold">
                                    Rename: {rec.resolution.targetIgn}
                                  </span>
                                )}
                                {rec.resolution?.action === "reactivate" && (
                                  <span className="px-2 py-0.5 bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 text-[10px] rounded-full font-semibold">
                                    Set Active: {rec.resolution.targetIgn || rec.player}
                                  </span>
                                )}
                                {rec.resolution?.action === "new_member" && (
                                  <span className="px-2 py-0.5 bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 text-[10px] rounded-full font-semibold">
                                    New Recruit
                                  </span>
                                )}
                              </div>

                              {/* Existing Inactive Member Prompt */}
                              {rec.inactiveMatch && !isResolved && (
                                <div className="mt-3 p-2.5 rounded-lg border bg-amber-500/10 border-amber-500/30">
                                  <div className="text-[11px] text-amber-300 font-semibold flex items-center justify-between">
                                    <span>Existing Inactive Member Found:</span>
                                    <span className="text-[10px] px-1.5 py-0.5 rounded border bg-amber-500/20 text-amber-200 border-amber-500/40 font-semibold">
                                      Status: Inactive
                                    </span>
                                  </div>
                                  <div className="text-xs font-semibold text-slate-200 mt-1">
                                    {rec.inactiveMatch.ign}{" "}
                                    <span className="text-slate-400 font-normal">
                                      ({rec.inactiveMatch.mainClass}, Gear: {rec.inactiveMatch.currentGearScore.toLocaleString()})
                                    </span>
                                  </div>
                                  <div className="text-[11px] text-amber-200/80 mt-1">
                                    Click <strong>Change to Active</strong> below if you want to reactivate this member.
                                  </div>
                                </div>
                              )}

                              {/* Candidate Suggestions */}
                              {topCandidate && !isResolved && (
                                <div className={`mt-3 p-2.5 rounded-lg border ${
                                  topCandidate.mainClass.toLowerCase() !== rec.normalizedClass.toLowerCase()
                                    ? "bg-amber-500/10 border-amber-500/30"
                                    : "bg-slate-900 border-slate-800"
                                }`}>
                                  <div className="text-[11px] text-slate-400 flex items-center justify-between">
                                    <span>Suggested SQL Match:</span>
                                    <span className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
                                      topCandidate.mainClass.toLowerCase() !== rec.normalizedClass.toLowerCase()
                                        ? "bg-amber-500/20 text-amber-300 border-amber-500/40"
                                        : "bg-indigo-500/10 text-indigo-400 border-indigo-500/20"
                                    }`}>
                                      {topCandidate.matchReason}
                                    </span>
                                  </div>
                                  <div className="text-xs font-semibold text-slate-200 mt-1">
                                    {topCandidate.ign}{" "}
                                    <span className="text-slate-400 font-normal">
                                      ({topCandidate.mainClass}, Gear: {topCandidate.currentGearScore.toLocaleString()})
                                    </span>
                                  </div>
                                  {topCandidate.discordName && (
                                    <div className="text-[11px] text-slate-500">
                                      Discord: {topCandidate.discordName} ({topCandidate.discordId})
                                    </div>
                                  )}
                                  {topCandidate.mainClass.toLowerCase() !== rec.normalizedClass.toLowerCase() && (
                                    <div className="text-[11px] text-amber-400/90 font-medium mt-1.5 flex items-center gap-1">
                                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                                      Significant Change: Rename AND Job Change ({topCandidate.mainClass} → {rec.normalizedClass})
                                    </div>
                                  )}
                                </div>
                              )}

                              {/* Decision Action Buttons & Manual Change IGN Selector */}
                              <div className="space-y-2 mt-3 pt-2 border-t border-slate-800/80">
                                <div className="flex flex-wrap items-center gap-2">
                                  {rec.inactiveMatch && (
                                    <button
                                      type="button"
                                      onClick={() => handleResolveReactivate(rec.player, rec.inactiveMatch!.memberId)}
                                      className="flex-1 flex items-center justify-center gap-1.5 px-2.5 py-1.5 bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/40 text-xs rounded-lg transition cursor-pointer font-semibold"
                                    >
                                      <UserCheck className="w-3.5 h-3.5" />
                                      Change to Active
                                    </button>
                                  )}
                                  {topCandidate && (
                                    <button
                                      type="button"
                                      onClick={() => handleResolveRename(rec.player, topCandidate)}
                                      className="flex-1 flex items-center justify-center gap-1.5 px-2.5 py-1.5 bg-blue-600/20 hover:bg-blue-600/30 text-blue-300 border border-blue-500/40 text-xs rounded-lg transition cursor-pointer"
                                    >
                                      <UserCheck className="w-3.5 h-3.5" />
                                      Rename from {topCandidate.ign}
                                    </button>
                                  )}
                                  {!rec.inactiveMatch && (
                                    <button
                                      type="button"
                                      onClick={() => handleResolveNewMember(rec.player)}
                                      className="px-2.5 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs rounded-lg transition flex items-center gap-1 cursor-pointer"
                                    >
                                      <UserPlus className="w-3.5 h-3.5" />
                                      New Member
                                    </button>
                                  )}
                                  {isResolved && (
                                    <button
                                      type="button"
                                      onClick={() => handleResetResolution(rec.player, rec.resolution?.targetMemberId)}
                                      className="px-2 py-1.5 text-slate-400 hover:text-slate-200 text-xs rounded-lg hover:bg-slate-800 transition cursor-pointer"
                                    >
                                      Reset
                                    </button>
                                  )}
                                </div>

                                {/* Manual Change IGN / Replace Picker for any Missing SQL Member */}
                                {preview.missingSqlRecords.length > 0 && (
                                  <div className="flex items-center gap-2">
                                    <select
                                      id={`guild-import-change-ign-from-${rec.rowNumber}`}
                                      name={`guildImportChangeIgnFrom_${rec.rowNumber}`}
                                      aria-label={`Change IGN from existing member to ${rec.player}`}
                                      value={rec.resolution?.action === "rename" ? rec.resolution.targetMemberId || "" : ""}
                                      onChange={(e) => {
                                        const chosenId = e.target.value;
                                        if (!chosenId) return;
                                        const targetSql = preview.missingSqlRecords.find((m) => m.memberId === chosenId);
                                        if (!targetSql) return;
                                        void handleResolveRename(rec.player, {
                                          memberId: targetSql.memberId,
                                          ign: targetSql.ign,
                                          mainClass: targetSql.mainClass,
                                          currentGearScore: targetSql.currentGearScore,
                                          discordId: targetSql.discordId,
                                          discordName: targetSql.discordName,
                                          matchReason: "Manual Operator IGN Change",
                                          confidence: "high",
                                        });
                                      }}
                                      className="w-full rounded-lg border border-blue-500/30 bg-slate-900/90 px-2.5 py-1.5 text-xs text-blue-200 hover:border-blue-400/60 focus:border-blue-400 focus:outline-none cursor-pointer"
                                    >
                                      <option value="">
                                        ⇄ Change IGN / Replace existing member...
                                      </option>
                                      {[...preview.missingSqlRecords]
                                        .sort((a, b) => {
                                          const aSame = a.mainClass.toLowerCase() === rec.normalizedClass.toLowerCase() ? 0 : 1;
                                          const bSame = b.mainClass.toLowerCase() === rec.normalizedClass.toLowerCase() ? 0 : 1;
                                          if (aSame !== bSame) return aSame - bSame;
                                          return a.ign.localeCompare(b.ign);
                                        })
                                        .map((m) => {
                                          const isSameClass = m.mainClass.toLowerCase() === rec.normalizedClass.toLowerCase();
                                          return (
                                            <option key={m.memberId} value={m.memberId}>
                                              {m.ign} ({m.mainClass}
                                              {isSameClass ? " ★ Same Job" : ""} • Gear: {m.currentGearScore.toLocaleString()})
                                            </option>
                                          );
                                        })}
                                    </select>
                                  </div>
                                )}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {/* Missing SQL Members Review Cards */}
                  <div className="space-y-3">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                      Active SQL Members Missing From CSV ({preview.missingSqlRecords.length})
                    </h3>

                    {preview.missingSqlRecords.length === 0 ? (
                      <div className="p-4 bg-slate-950/40 border border-slate-800 rounded-lg text-center text-xs text-slate-500">
                        All active SQL members are accounted for.
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {preview.missingSqlRecords.map((m, mIdx) => {
                          const isResolved = m.resolution?.action !== "unresolved";
                          const availableUnmatchedCsv = preview.unmatchedCsvRecords.filter(
                            (u) => u.resolution?.action !== "rename" || u.resolution?.targetMemberId === m.memberId
                          );

                          return (
                            <div
                              key={m.memberId}
                              className={`p-4 rounded-xl border transition ${
                                isResolved
                                  ? "bg-slate-950/40 border-slate-800 opacity-75"
                                  : "bg-slate-950/90 border-slate-700 shadow-md"
                              }`}
                            >
                              <div className="flex items-start justify-between gap-3">
                                <div>
                                  <div className="text-sm font-bold text-slate-100 flex items-center gap-2">
                                    {m.ign}
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 font-mono">
                                      SQL Active
                                    </span>
                                  </div>
                                  <div className="text-xs text-slate-400 mt-0.5">
                                    {m.mainClass} • Gear Rating:{" "}
                                    <span className="font-mono text-slate-300">
                                      {m.currentGearScore.toLocaleString()}
                                    </span>
                                  </div>
                                  {m.discordName && (
                                    <div className="text-[11px] text-slate-500 mt-0.5">
                                      Discord: {m.discordName} ({m.discordId})
                                    </div>
                                  )}
                                </div>

                                {m.resolution?.action === "proposed_inactive" && (
                                  <span className="px-2 py-0.5 bg-rose-500/20 text-rose-300 border border-rose-500/30 text-[10px] rounded-full font-semibold">
                                    Proposed Inactive
                                  </span>
                                )}
                              </div>

                              <div className="space-y-2 mt-3 pt-2 border-t border-slate-800/80">
                                {availableUnmatchedCsv.length > 0 && (
                                  <select
                                    id={`guild-import-changed-ign-to-${mIdx}`}
                                    name={`guildImportChangedIgnTo_${mIdx}`}
                                    aria-label={`Select new CSV IGN for ${m.ign}`}
                                    value={m.resolution?.action === "renamed_to_csv" ? m.resolution.matchedCsvPlayer || "" : ""}
                                    onChange={(e) => {
                                      const chosenCsvPlayer = e.target.value;
                                      if (!chosenCsvPlayer) return;
                                      void handleResolveRename(chosenCsvPlayer, {
                                        memberId: m.memberId,
                                        ign: m.ign,
                                        mainClass: m.mainClass,
                                        currentGearScore: m.currentGearScore,
                                        discordId: m.discordId,
                                        discordName: m.discordName,
                                        matchReason: "Manual Operator IGN Change",
                                        confidence: "high",
                                      });
                                    }}
                                    className="w-full rounded-lg border border-blue-500/30 bg-slate-900/90 px-2.5 py-1.5 text-xs text-blue-200 hover:border-blue-400/60 focus:border-blue-400 focus:outline-none cursor-pointer"
                                  >
                                    <option value="">
                                      ⇄ Changed IGN to unmatched CSV player...
                                    </option>
                                    {[...availableUnmatchedCsv]
                                      .sort((a, b) => {
                                        const aSame = a.normalizedClass.toLowerCase() === m.mainClass.toLowerCase() ? 0 : 1;
                                        const bSame = b.normalizedClass.toLowerCase() === m.mainClass.toLowerCase() ? 0 : 1;
                                        if (aSame !== bSame) return aSame - bSame;
                                        return a.player.localeCompare(b.player);
                                      })
                                      .map((u) => {
                                        const isSameClass = u.normalizedClass.toLowerCase() === m.mainClass.toLowerCase();
                                        return (
                                          <option key={u.player} value={u.player}>
                                            {u.player} ({u.normalizedClass}
                                            {isSameClass ? " ★ Same Job" : ""} • Gear: {u.gearScore.toLocaleString()})
                                          </option>
                                        );
                                      })}
                                  </select>
                                )}

                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => handleResolveInactive(m.memberId)}
                                    className="flex-1 flex items-center justify-center gap-1.5 px-2.5 py-1.5 bg-rose-600/20 hover:bg-rose-600/30 text-rose-300 border border-rose-500/40 text-xs rounded-lg transition cursor-pointer"
                                  >
                                    <UserX className="w-3.5 h-3.5" />
                                    Mark Proposed Inactive
                                  </button>
                                  {isResolved && (
                                    <button
                                      type="button"
                                      onClick={() => handleResetResolution(m.resolution?.matchedCsvPlayer, m.memberId)}
                                      className="px-2 py-1.5 text-slate-400 hover:text-slate-200 text-xs rounded-lg hover:bg-slate-800 transition cursor-pointer"
                                    >
                                      Reset
                                    </button>
                                  )}
                                </div>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* Records Table (When Other Tabs are Active) */}
              {activeTab !== "unresolved" && (
                <div className="border border-slate-800 rounded-xl overflow-hidden bg-slate-950/40">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-900 border-b border-slate-800 text-slate-400 font-semibold uppercase tracking-wider text-[10px]">
                      <tr>
                        <th className="px-4 py-3">Player / Current IGN</th>
                        <th className="px-4 py-3">Class</th>
                        <th className="px-4 py-3">Title</th>
                        <th className="px-4 py-3">Gear Rating</th>
                        <th className="px-4 py-3">Classification</th>
                        <th className="px-4 py-3">Audit Details</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 font-normal">
                      {filteredRows.map((r, i) => (
                        <tr key={i} className="hover:bg-slate-900/50 transition">
                          <td className="px-4 py-2.5 font-semibold text-slate-200">
                            {r.player}
                            {r.existingIgn && r.existingIgn !== r.player && (
                              <div className="text-[10px] text-slate-500 font-normal">
                                Was: {r.existingIgn}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-2.5 text-slate-300">
                            {r.normalizedClass}
                            {r.rawClass !== r.normalizedClass && (
                              <span className="text-[10px] text-slate-500 ml-1">
                                (raw: {r.rawClass})
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-2.5 text-slate-300">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span>{r.title || "—"}</span>
                              {isTrailblazerOrHigherTitle(r.title) && (
                                <span
                                  className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[9px] font-bold uppercase tracking-wider"
                                  title="Trailblazer or higher — Ultimate Skills unlocked"
                                >
                                  ULT
                                </span>
                              )}
                            </div>
                            {(() => {
                              const titleDiff = r.diffs?.find((d) => d.field === "title");
                              return titleDiff ? (
                                <div className="text-[10px] text-emerald-400/90 font-normal mt-0.5">
                                  Was: {String(titleDiff.oldValue)}
                                </div>
                              ) : null;
                            })()}
                          </td>
                          <td className="px-4 py-2.5 font-mono text-slate-200">
                            {r.gearScore > 0 ? r.gearScore.toLocaleString() : "—"}
                          </td>
                          <td className="px-4 py-2.5">
                            {r.classification === "updated" && (
                              <span className="px-2 py-0.5 rounded-full bg-blue-500/20 text-blue-300 border border-blue-500/30 text-[10px] font-semibold">
                                Updated
                              </span>
                            )}
                            {r.classification === "new" && (
                              <span className="px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 text-[10px] font-semibold">
                                New Recruit
                              </span>
                            )}
                            {r.classification === "missing" && (
                              <span className="px-2 py-0.5 rounded-full bg-slate-700/60 text-slate-300 border border-slate-600 text-[10px] font-semibold">
                                Proposed Inactive
                              </span>
                            )}
                            {r.classification === "unresolved" && (
                              <span className="px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/30 text-[10px] font-semibold">
                                Unresolved
                              </span>
                            )}
                            {r.classification === "unchanged" && (
                              <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-400 text-[10px]">
                                Unchanged
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-2.5 text-[11px] text-slate-400">
                            {r.notes || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="flex flex-wrap items-center justify-between gap-4 px-6 py-4 border-t border-slate-800 bg-slate-950/60">
          <div className="text-xs text-slate-400 flex items-center gap-2">
            {isImportCompleted ? (
              <span className="text-emerald-400 font-semibold flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                Import Applied — Authoritative SQL snapshot committed and downstream Sheets synchronization scheduled.
              </span>
            ) : (
              <>
                {reviewOnly && (
                  <span className="text-amber-400 font-medium flex items-center gap-1.5">
                    <ShieldAlert className="w-4 h-4 text-amber-400" />
                    Review-Only Mode Active: Confirm & Apply is locked on this deployment.
                  </span>
                )}
                {!reviewOnly && !canConfirmAsAdmin && (
                  <span className="flex items-center gap-1.5 text-amber-400">
                    <ShieldAlert className="w-4 h-4" />
                    Admin role required to confirm and apply guild import.
                  </span>
                )}
                {!reviewOnly && preview && preview.summary.unresolvedCount > 0 && (
                  <span className="text-amber-400 font-medium">
                    {preview.summary.unresolvedCount} records require review before confirmation is unlocked.
                  </span>
                )}
                {!reviewOnly && preview && preview.summary.expectedFinalActiveCount > 150 && (
                  <span className="text-rose-400 font-medium">
                    Active member ceiling exceeded (max 150).
                  </span>
                )}
                {!reviewOnly && preview && preview.summary.canConfirm && canConfirmAsAdmin && (
                  <span className="text-emerald-400 flex items-center gap-1">
                    <Check className="w-4 h-4" />
                    All {preview.summary.totalInExport} records resolved. Ready for authoritative confirmation.
                  </span>
                )}
              </>
            )}
          </div>

          <div className="flex items-center gap-3">
            {isImportCompleted ? (
              <button
                type="button"
                onClick={onClose}
                className="flex items-center gap-2 px-5 py-2 text-xs font-bold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white transition shadow-lg shadow-emerald-500/20 cursor-pointer"
              >
                <Check className="w-4 h-4" />
                Done / Close
              </button>
            ) : (
              <>
                <button
                  onClick={onClose}
                  className="px-4 py-2 text-xs font-semibold text-slate-300 hover:text-white bg-slate-800 hover:bg-slate-700 rounded-lg transition"
                >
                  Cancel
                </button>
                <button
                  onClick={handleConfirmImport}
                  disabled={
                    !preview ||
                    !preview.summary.canConfirm ||
                    !canConfirmAsAdmin ||
                    isConfirming ||
                    reviewOnly
                  }
                  className={`flex items-center gap-2 px-5 py-2 text-xs font-bold rounded-lg transition shadow-lg ${
                    !reviewOnly && preview && preview.summary.canConfirm && canConfirmAsAdmin && !isConfirming
                      ? "bg-emerald-600 hover:bg-emerald-500 text-white cursor-pointer shadow-emerald-500/20"
                      : "bg-slate-800 text-slate-500 border border-slate-700 cursor-not-allowed"
                  }`}
                >
                  {reviewOnly ? (
                    <>
                      <ShieldAlert className="w-4 h-4 text-amber-400" />
                      Confirm Locked (Review-Only Mode)
                    </>
                  ) : isConfirming ? (
                    <>
                      <RefreshCw className="w-4 h-4 animate-spin" />
                      Applying Transactional Import...
                    </>
                  ) : (
                    <>
                      <Database className="w-4 h-4" />
                      Confirm & Apply Authoritative Guild Import
                    </>
                  )}
                </button>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );

  if (mounted && typeof document !== "undefined" && document.body) {
    return createPortal(modalNode, document.body);
  }

  return modalNode;
}
