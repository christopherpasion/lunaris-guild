"use client";

import React, { useEffect, useMemo, useState } from "react";
import type { BenchmarkRequirement, ClassBenchmark, ClassName, Member } from "@/src/types";
import type { AuthUser } from "@/src/lib/auth";
import { formatNumber, rankMembersByClass } from "@/src/lib/scoring";
import { MemberName, formatClassLabel, cx, CLASS_DISTRIBUTION_ORDER } from "@/src/features/shared/class-styles";
import {
  DEFAULT_CLASS_BENCHMARKS,
  SUPPORTED_BENCHMARK_METRICS,
  calculateGuildClassPercentiles,
  statLabels
} from "@/src/lib/benchmarks";

export const gradeStyles: Record<string, string> = {
  S: "text-relic-300",
  A: "text-emerald-300",
  B: "text-ether-300",
  C: "text-amber-300",
  "Needs Improvement": "text-rose-300"
};

function ChevronDownIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg
      className={className}
      fill="none"
      stroke="currentColor"
      viewBox="0 0 24 24"
      aria-hidden="true"
    >
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
    </svg>
  );
}

export function BenchmarksView({
  guildMembers,
  classBenchmarks,
  authUser,
  onUpdateBenchmark
}: {
  guildMembers: Member[];
  classBenchmarks: ClassBenchmark[];
  authUser?: AuthUser | null;
  onUpdateBenchmark?: (benchmark: ClassBenchmark) => Promise<{ success: boolean; error?: string }>;
}) {
  const [selectedClass, setSelectedClass] = useState<ClassName>("Lord Knight");
  const [selectedMemberId, setSelectedMemberId] = useState<string | null>(null);

  // Standards Editor State
  const [isEditing, setIsEditing] = useState(false);
  const [editRequirements, setEditRequirements] = useState<BenchmarkRequirement[]>([]);
  const [editBuildType, setEditBuildType] = useState<string>("Standard");
  const [isSaving, setIsSaving] = useState(false);
  const [saveStatus, setSaveStatus] = useState<{ type: "idle" | "success" | "error"; message?: string }>({
    type: "idle"
  });

  const canEditStandards = Boolean(
    authUser && (authUser.role === "admin" || authUser.role === "superadmin")
  );

  // Active benchmark: matches selectedClass from classBenchmarks or fallback default
  const benchmark = useMemo(() => {
    const found = classBenchmarks.find((entry) => entry.className === selectedClass);
    if (found) return found;
    return DEFAULT_CLASS_BENCHMARKS.find((entry) => entry.className === selectedClass) ?? classBenchmarks[0];
  }, [classBenchmarks, selectedClass]);

  // Dynamic guild percentiles calculated from actual member statistics for the selected class
  const guildStatsContext = useMemo(() => {
    return calculateGuildClassPercentiles(guildMembers, selectedClass);
  }, [guildMembers, selectedClass]);

  // Ranking & scoring computed using authoritative standards
  const ranking = useMemo(() => {
    return rankMembersByClass(guildMembers, classBenchmarks, selectedClass);
  }, [guildMembers, classBenchmarks, selectedClass]);

  const selectedEntry = ranking.find((entry) => entry.member.id === selectedMemberId) ?? ranking[0];

  useEffect(() => {
    if (!ranking.some((entry) => entry.member.id === selectedMemberId)) {
      setSelectedMemberId(ranking[0]?.member.id ?? null);
    }
  }, [ranking, selectedMemberId]);

  // Enter edit mode
  const handleStartEdit = () => {
    if (!benchmark) return;
    setEditRequirements(
      (benchmark.requirements || []).map((req) => ({ ...req }))
    );
    setEditBuildType(benchmark.buildType || "Standard");
    setSaveStatus({ type: "idle" });
    setIsEditing(true);
  };

  const handleCancelEdit = () => {
    setIsEditing(false);
    setSaveStatus({ type: "idle" });
  };

  const handleResetToSaved = () => {
    if (!benchmark) return;
    setEditRequirements(
      (benchmark.requirements || []).map((req) => ({ ...req }))
    );
    setEditBuildType(benchmark.buildType || "Standard");
    setSaveStatus({ type: "idle" });
  };

  const handleApplyGuildPercentiles = () => {
    setEditRequirements((prev) =>
      prev.map((req) => {
        const calculated = guildStatsContext.percentiles[req.key];
        if (calculated && calculated.p40 > 0 && calculated.p75 > 0) {
          return {
            ...req,
            min: calculated.p40,
            recommended: Math.max(calculated.p75, calculated.p40)
          };
        }
        return req;
      })
    );
    setSaveStatus({
      type: "success",
      message: `Populated ${selectedClass} percentiles from ${guildStatsContext.sampleSize} active guild members.`
    });
  };

  const handleUpdateReqField = (
    index: number,
    field: keyof BenchmarkRequirement,
    value: any
  ) => {
    setEditRequirements((prev) => {
      const next = [...prev];
      next[index] = { ...next[index], [field]: value };
      return next;
    });
  };

  const handleRemoveReq = (index: number) => {
    setEditRequirements((prev) => prev.filter((_, i) => i !== index));
  };

  const handleAddMetric = (metricKey: string) => {
    if (!metricKey) return;
    const meta = SUPPORTED_BENCHMARK_METRICS.find((m) => m.key === metricKey);
    if (!meta) return;

    // Check if already in list
    if (editRequirements.some((r) => r.key === metricKey)) {
      return;
    }

    const calculated = guildStatsContext.percentiles[metricKey];
    const defaultMin = calculated?.p40 || 1000;
    const defaultRec = calculated?.p75 || Math.round(defaultMin * 1.3);

    setEditRequirements((prev) => [
      ...prev,
      {
        key: meta.key,
        label: meta.label,
        min: defaultMin,
        recommended: Math.max(defaultRec, defaultMin),
        weight: meta.defaultWeight,
        priority: meta.defaultPriority
      }
    ]);
  };

  const totalEditWeight = useMemo(() => {
    return editRequirements.reduce((sum, r) => sum + (Number(r.weight) || 0), 0);
  }, [editRequirements]);

  const handleSaveStandards = async () => {
    // Basic validations
    for (const req of editRequirements) {
      if (req.min < 0 || req.recommended < 0) {
        setSaveStatus({ type: "error", message: `${req.label}: thresholds cannot be negative.` });
        return;
      }
      if (req.recommended < req.min) {
        setSaveStatus({
          type: "error",
          message: `${req.label}: recommended threshold (${req.recommended}) must be >= minimum threshold (${req.min}).`
        });
        return;
      }
    }

    setIsSaving(true);
    setSaveStatus({ type: "idle" });

    const payload: ClassBenchmark = {
      id: benchmark?.id || `bench-${selectedClass.toLowerCase().replace(/\s+/g, "-")}`,
      className: selectedClass,
      buildType: editBuildType,
      role: benchmark?.role || "All-Rounder",
      requirements: editRequirements
    };

    try {
      if (onUpdateBenchmark) {
        const res = await onUpdateBenchmark(payload);
        if (!res.success) {
          setSaveStatus({ type: "error", message: res.error || "Failed to save standards." });
          setIsSaving(false);
          return;
        }
      } else {
        const res = await fetch("/api/benchmarks", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        const json = await res.json();
        if (!res.ok || !json.success) {
          setSaveStatus({ type: "error", message: json.error || "Server error saving standards." });
          setIsSaving(false);
          return;
        }
      }

      setSaveStatus({ type: "success", message: "Standards successfully saved and applied to guild rankings!" });
      setIsSaving(false);
      setTimeout(() => {
        setIsEditing(false);
      }, 700);
    } catch (err: any) {
      setSaveStatus({ type: "error", message: err?.message || "Network exception saving standards." });
      setIsSaving(false);
    }
  };

  // Metrics available to add (not yet in requirements)
  const availableToAdd = useMemo(() => {
    const existing = new Set(editRequirements.map((r) => r.key));
    return SUPPORTED_BENCHMARK_METRICS.filter((m) => !existing.has(m.key));
  }, [editRequirements]);

  const hasBenchmarkRequirements = Boolean(benchmark && benchmark.requirements && benchmark.requirements.length > 0);
  const isApprovedBenchmark = Boolean(
    benchmark && (benchmark.isApproved === true || (benchmark.isApproved !== false && !benchmark.id.startsWith("default-")))
  );

  return (
    <section className="grid gap-5 xl:grid-cols-[0.85fr_1.15fr] min-w-0 w-full">
      {/* LEFT COLUMN: Class Standards & Comparison */}
      <div className="border border-slate-800 bg-slate-950/60 min-w-0 xl:sticky xl:top-20 xl:self-start rounded-lg shadow-sm">
        <div className="border-b border-slate-800 px-4 py-3 flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h2 className="font-semibold text-slate-100 flex items-center gap-2">
              <span>Class Standards</span>
              <span className="text-xs font-normal px-2 py-0.5 rounded bg-blue-500/10 border border-blue-500/30 text-blue-300">
                {selectedClass}
              </span>
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Class stat targets (40th and 75th percentiles) for active guild members.
            </p>
          </div>
          {canEditStandards ? (
            <button
              type="button"
              onClick={isEditing ? handleCancelEdit : handleStartEdit}
              className={cx(
                "px-3 py-1.5 rounded-lg text-xs font-semibold tracking-wide border transition focus:outline-none focus:ring-2 focus:ring-blue-500/40",
                isEditing
                  ? "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                  : "border-blue-500/40 bg-blue-600/20 text-blue-300 hover:bg-blue-600/30 hover:border-blue-400"
              )}
            >
              {isEditing ? "Close Editor" : "Edit Standards"}
            </button>
          ) : null}
        </div>

        <div className="p-4">
          {/* Class Selector Dropdown */}
          <div className="relative mb-4">
            <label htmlFor="benchmark-class-selector" className="sr-only">
              Select Class Standard
            </label>
            <select
              id="benchmark-class-selector"
              name="benchmarkClassSelector"
              aria-label="Select Class Standard"
              value={selectedClass}
              onChange={(event) => {
                setSelectedClass(event.target.value as ClassName);
                setIsEditing(false);
                setSaveStatus({ type: "idle" });
              }}
              className="h-10 sm:h-11 w-full appearance-none rounded-lg border border-slate-700/80 bg-slate-900/90 pl-2.5 sm:pl-3.5 pr-7 sm:pr-9 text-xs sm:text-sm text-slate-100 shadow-inner hover:border-blue-500/50 focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/40 truncate"
            >
              {CLASS_DISTRIBUTION_ORDER.map((cName) => {
                const count = guildMembers.filter(
                  (m) => m.status === "Active" && m.mainClass === cName
                ).length;
                return (
                  <option key={cName} value={cName} className="bg-slate-900 text-slate-100 py-1">
                    {cName} ({count} active {count === 1 ? "member" : "members"})
                  </option>
                );
              })}
            </select>
            <ChevronDownIcon className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          </div>

            {/* EDIT MODE: Standards Editor Panel */}
            {!isEditing && !isApprovedBenchmark ? (
              <div className="mb-4 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200 flex items-center justify-between gap-3">
                <div>
                  <span className="font-semibold uppercase tracking-wider text-[11px] text-amber-300 block">
                    Suggested Baseline (Pending Admin Approval)
                  </span>
                  <span className="text-amber-200/90 text-xs">
                    These targets are suggested starting templates and require administrator review and approval before becoming authoritative guild standards.
                  </span>
                </div>
                {canEditStandards && (
                  <button
                    type="button"
                    onClick={handleStartEdit}
                    className="shrink-0 px-2.5 py-1 bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-200 text-xs rounded font-medium transition"
                  >
                    Review & Approve
                  </button>
                )}
              </div>
            ) : null}

            {isEditing ? (
            <div className="mb-4 rounded-lg border border-blue-500/30 bg-slate-900/90 p-4 shadow-md space-y-4">
              <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-blue-300">
                    Editing Standards: {selectedClass}
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Configure minimum and recommended targets. Weights should ideally sum to 100%.
                  </p>
                </div>
                <div className="text-right">
                  <span className={cx(
                    "text-xs font-mono font-semibold px-2 py-0.5 rounded",
                    totalEditWeight === 100
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-amber-500/15 text-amber-300"
                  )}>
                    Total Weight: {totalEditWeight}%
                  </span>
                </div>
              </div>

              {saveStatus.message ? (
                <div
                  className={cx(
                    "rounded px-3 py-2 text-xs",
                    saveStatus.type === "error"
                      ? "bg-rose-500/15 border border-rose-500/30 text-rose-300"
                      : "bg-emerald-500/15 border border-emerald-500/30 text-emerald-300"
                  )}
                >
                  {saveStatus.message}
                </div>
              ) : null}

              {/* Requirements Table */}
              <div className="space-y-3 max-h-[380px] overflow-y-auto pr-1">
                {editRequirements.map((req, idx) => (
                  <div key={req.key} className="rounded border border-slate-800 bg-slate-950/70 p-3 text-xs space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-slate-100">{req.label}</span>
                      <button
                        type="button"
                        onClick={() => handleRemoveReq(idx)}
                        className="text-[11px] text-rose-400 hover:text-rose-300 px-2 py-0.5 rounded bg-rose-500/10 hover:bg-rose-500/20"
                      >
                        Remove
                      </button>
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                      <div>
                        <label htmlFor={`benchmark-min-${req.key}`} className="text-[10px] uppercase text-slate-400 block mb-0.5">Min Target</label>
                        <input
                          id={`benchmark-min-${req.key}`}
                          name={`benchmarkMin_${req.key}`}
                          type="number"
                          value={req.min}
                          onChange={(e) => handleUpdateReqField(idx, "min", Number(e.target.value))}
                          className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100 font-mono text-xs focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label htmlFor={`benchmark-rec-${req.key}`} className="text-[10px] uppercase text-slate-400 block mb-0.5">Recommended</label>
                        <input
                          id={`benchmark-rec-${req.key}`}
                          name={`benchmarkRecommended_${req.key}`}
                          type="number"
                          value={req.recommended}
                          onChange={(e) => handleUpdateReqField(idx, "recommended", Number(e.target.value))}
                          className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100 font-mono text-xs focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label htmlFor={`benchmark-weight-${req.key}`} className="text-[10px] uppercase text-slate-400 block mb-0.5">Weight %</label>
                        <input
                          id={`benchmark-weight-${req.key}`}
                          name={`benchmarkWeight_${req.key}`}
                          type="number"
                          min="0"
                          max="100"
                          value={req.weight}
                          onChange={(e) => handleUpdateReqField(idx, "weight", Number(e.target.value))}
                          className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100 font-mono text-xs focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label htmlFor={`benchmark-priority-${req.key}`} className="text-[10px] uppercase text-slate-400 block mb-0.5">Priority</label>
                        <select
                          id={`benchmark-priority-${req.key}`}
                          name={`benchmarkPriority_${req.key}`}
                          value={req.priority}
                          onChange={(e) => handleUpdateReqField(idx, "priority", e.target.value)}
                          className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100 text-xs focus:border-blue-500 focus:outline-none"
                        >
                          <option value="Critical">Critical</option>
                          <option value="High">High</option>
                          <option value="Medium">Medium</option>
                        </select>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* Add Metric & Auto-fill controls */}
              <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-2 pt-2 border-t border-slate-800">
                <div className="flex items-center gap-2">
                  <select
                    id="benchmark-add-metric-selector"
                    name="benchmarkAddMetricSelector"
                    aria-label="Add supported benchmark metric"
                    defaultValue=""
                    onChange={(e) => {
                      handleAddMetric(e.target.value);
                      e.target.value = "";
                    }}
                    className="h-8 rounded border border-slate-700 bg-slate-900 px-2 text-xs text-slate-200 focus:border-blue-500 focus:outline-none"
                  >
                    <option value="" disabled>+ Add Supported Metric...</option>
                    {availableToAdd.map((m) => (
                      <option key={m.key} value={m.key}>
                        {m.label} ({m.category})
                      </option>
                    ))}
                  </select>
                </div>

                {guildStatsContext.hasSufficientSample ? (
                  <button
                    type="button"
                    onClick={handleApplyGuildPercentiles}
                    className="text-xs text-blue-300 hover:text-blue-200 bg-blue-500/10 border border-blue-500/30 px-2.5 py-1 rounded hover:bg-blue-500/20 transition"
                  >
                    Apply Guild 40th/75th Percentiles (N={guildStatsContext.sampleSize})
                  </button>
                ) : null}
              </div>

              {/* Action Buttons */}
              <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-800">
                <button
                  type="button"
                  onClick={handleResetToSaved}
                  disabled={isSaving}
                  className="px-3 py-1.5 rounded text-xs text-slate-400 hover:text-slate-200 border border-slate-700 hover:bg-slate-800 transition"
                >
                  Reset to Saved
                </button>
                <button
                  type="button"
                  onClick={handleCancelEdit}
                  disabled={isSaving}
                  className="px-3 py-1.5 rounded text-xs text-slate-400 hover:text-slate-200 border border-slate-700 hover:bg-slate-800 transition"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleSaveStandards}
                  disabled={isSaving}
                  className="px-4 py-1.5 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white transition disabled:opacity-50"
                >
                  {isSaving ? "Saving..." : "Save Standards"}
                </button>
              </div>
            </div>
          ) : null}

          {/* Member Comparison Header */}
          {selectedEntry ? (
            <div className="mb-3 space-y-1.5 border border-blue-400/25 bg-blue-500/10 px-3 py-2.5 sm:px-3.5 sm:py-3 rounded-lg">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-[10px] font-semibold uppercase tracking-[0.08em] text-blue-300">Comparing</div>
                {hasBenchmarkRequirements ? (
                  <span className={cx("shrink-0 font-semibold text-xs sm:text-sm whitespace-nowrap", gradeStyles[selectedEntry.grade])}>
                    {selectedEntry.grade} · {selectedEntry.score}%
                  </span>
                ) : (
                  <span className="shrink-0 text-xs text-amber-300 font-medium px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/30 whitespace-nowrap">
                    No Standards Configured
                  </span>
                )}
              </div>
              <div className="min-w-0">
                <MemberName member={selectedEntry.member} className="font-bold text-sm sm:text-base text-slate-100 max-w-full" />
              </div>
            </div>
          ) : (
            <div className="mb-3 border border-dashed border-slate-700 px-3 py-2 text-sm text-slate-500 rounded-lg">
              No active members in this class.
            </div>
          )}

          {/* Standards Cards (View Mode) */}
          {hasBenchmarkRequirements ? (
            <div className="space-y-2.5">
              {!guildStatsContext.hasSufficientSample && guildStatsContext.sampleSize > 0 ? (
                <div className="rounded border border-slate-800 bg-slate-900/50 px-2.5 py-1.5 text-[11px] text-slate-400">
                  Guild 40th/75th percentiles require 3+ active {selectedClass} members with recorded stats (currently N={guildStatsContext.sampleSize}).
                </div>
              ) : null}
              {benchmark?.requirements.map((requirement) => {
                const actual = selectedEntry?.member.stats[requirement.key];
                const hasActual = typeof actual === "number" && Number.isFinite(actual);
                const actualTone = !hasActual
                  ? "text-slate-500"
                  : actual >= requirement.recommended
                    ? "text-emerald-300"
                    : actual >= requirement.min
                      ? "text-amber-300"
                      : "text-rose-300";

                const guildP = guildStatsContext.percentiles[requirement.key];

                return (
                  <div key={requirement.key} className="border border-slate-800 bg-slate-900/45 p-3 rounded-lg shadow-sm">
                    <div className="mb-2 flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-1.5 sm:gap-2 flex-wrap min-w-0">
                        <span className="font-semibold text-slate-100 text-xs sm:text-sm">{requirement.label}</span>
                        {guildP && guildP.sampleCount >= 3 ? (
                          <span className="text-[10px] text-slate-400">
                            (Guild 40th: {formatNumber(guildP.p40)} · 75th: {formatNumber(guildP.p75)} · N={guildP.sampleCount})
                          </span>
                        ) : null}
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="text-xs text-slate-400 font-mono">{requirement.weight}% wt</span>
                        <span
                          className={cx(
                            "rounded px-1.5 py-0.5 text-[10px] font-medium",
                            requirement.priority === "Critical"
                              ? "bg-rose-500/20 text-rose-300 border border-rose-500/30"
                              : requirement.priority === "High"
                                ? "bg-amber-500/20 text-amber-300 border border-amber-500/30"
                                : "bg-slate-800 text-slate-300"
                          )}
                        >
                          {requirement.priority}
                        </span>
                      </div>
                    </div>

                    <div className="grid grid-cols-3 gap-1.5 sm:gap-2 text-xs sm:text-sm">
                      <div className="bg-slate-950/40 px-1.5 py-1 sm:p-2 rounded border border-slate-800/80 min-w-0">
                        <div className="text-[9px] sm:text-[11px] text-slate-400 truncate">Min Target</div>
                        <div className="text-slate-200 font-mono font-medium text-xs sm:text-sm truncate">{formatNumber(requirement.min)}</div>
                      </div>
                      <div className="bg-slate-950/40 px-1.5 py-1 sm:p-2 rounded border border-slate-800/80 min-w-0">
                        <div className="text-[9px] sm:text-[11px] text-slate-400 truncate">
                          <span className="sm:hidden">Rec. Target</span>
                          <span className="hidden sm:inline">Recommended</span>
                        </div>
                        <div className="text-slate-200 font-mono font-medium text-xs sm:text-sm truncate">{formatNumber(requirement.recommended)}</div>
                      </div>
                      <div className="bg-slate-950/40 px-1.5 py-1 sm:p-2 rounded border border-slate-800/80 min-w-0">
                        <div className="text-[9px] sm:text-[11px] text-slate-400 truncate">
                          {selectedEntry?.member ? selectedEntry.member.ign : "Selected"}
                        </div>
                        <div className={cx("font-mono font-semibold text-xs sm:text-sm truncate", actualTone)}>
                          {hasActual ? formatNumber(actual) : "—"}
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="border border-dashed border-slate-800 bg-slate-900/30 p-6 rounded-lg text-center space-y-2">
              <p className="text-sm text-slate-400">
                No recommended standards defined for {selectedClass}.
              </p>
              {canEditStandards ? (
                <button
                  type="button"
                  onClick={handleStartEdit}
                  className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-blue-600/20 border border-blue-500/40 text-blue-300 hover:bg-blue-600/30"
                >
                  Configure Standards
                </button>
              ) : null}
            </div>
          )}
        </div>
      </div>

      {/* RIGHT COLUMN: Best In Class Leaderboard */}
      <div className="border border-slate-800 bg-slate-950/60 min-w-0 rounded-lg shadow-sm overflow-hidden">
        <div className="border-b border-slate-800 px-3 py-2.5 sm:px-4 sm:py-3 flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="font-semibold text-slate-100 text-sm sm:text-base flex flex-wrap items-center gap-1.5 sm:gap-2">
              <span className="whitespace-nowrap">Best In Class</span>
              <span className="text-xs text-slate-400 font-normal whitespace-nowrap">({selectedClass})</span>
            </h2>
            <p className="text-[11px] sm:text-xs text-slate-400 mt-0.5">
              Ranked by benchmark score, attendance, then overall guild performance.
            </p>
          </div>
          <span className="text-[11px] sm:text-xs font-mono text-slate-400 bg-slate-900 px-2 py-0.5 sm:px-2.5 sm:py-1 rounded border border-slate-800 whitespace-nowrap shrink-0">
            {ranking.length} Active {ranking.length === 1 ? "Member" : "Members"}
          </span>
        </div>

        {/* Mobile Leaderboard Cards */}
        <div className="md:hidden divide-y divide-slate-800/80">
          {ranking.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500">
              No active guild members found for {selectedClass}.
            </div>
          ) : (
            ranking.map((entry, index) => {
              const isSelected = selectedEntry?.member.id === entry.member.id;
              return (
                <div
                  key={`mobile-${entry.member.id}`}
                  role="button"
                  tabIndex={0}
                  aria-label={`Compare ${entry.member.ign}`}
                  onClick={() => setSelectedMemberId(entry.member.id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") setSelectedMemberId(entry.member.id);
                  }}
                  className={cx(
                    "p-3 space-y-1.5 cursor-pointer transition focus:outline-none focus:ring-1 focus:ring-blue-400 min-h-[44px]",
                    isSelected ? "bg-blue-500/15 border-l-2 border-l-blue-400" : "hover:bg-slate-900/50"
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                    <div className="flex items-center gap-1.5 sm:gap-2 min-w-[170px] flex-1">
                      <span className={cx(
                        "font-mono text-[11px] sm:text-xs font-bold px-1.5 py-0.5 rounded shrink-0",
                        index === 0 ? "bg-amber-500/20 text-amber-300 border border-amber-500/40" :
                        index === 1 ? "bg-slate-300/20 text-slate-200 border border-slate-300/40" :
                        index === 2 ? "bg-orange-500/20 text-orange-300 border border-orange-500/40" :
                        "text-slate-500"
                      )}>
                        #{index + 1}
                      </span>
                      <MemberName member={entry.member} className="font-semibold text-slate-100 text-xs sm:text-sm truncate" />
                    </div>
                    <div className="shrink-0">
                      {!hasBenchmarkRequirements ? (
                        <span className="text-xs text-slate-500 font-mono">—</span>
                      ) : !isApprovedBenchmark ? (
                        <span className="text-xs text-amber-400 font-mono">Pending</span>
                      ) : (
                        <div className="flex items-center gap-1">
                          <span className={cx("font-bold font-mono text-[11px] sm:text-xs", gradeStyles[entry.grade])}>
                            {entry.grade}
                          </span>
                          <span className="font-mono text-slate-400 text-[11px] sm:text-xs">({entry.score}%)</span>
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center justify-between text-xs text-slate-400 pt-1">
                    <span className="text-[11px] text-slate-500 font-mono">
                      Att: <strong className="text-slate-300 font-medium">{entry.member.attendanceScore}%</strong>
                      {entry.member.buildType ? ` • ${entry.member.buildType}` : ""}
                    </span>
                    <div className="flex items-center gap-1 flex-wrap justify-end">
                      {!hasBenchmarkRequirements ? (
                        <span className="text-[10px] text-slate-500">No standards</span>
                      ) : !isApprovedBenchmark ? (
                        <span className="rounded bg-amber-500/15 border border-amber-500/30 px-1.5 py-0.5 text-[10px] text-amber-300">
                          Pending
                        </span>
                      ) : entry.results.length > 0 ? (
                        entry.results.some((result) => !result.passed) ? (
                          entry.results
                            .filter((result) => !result.passed)
                            .slice(0, 2)
                            .map((result) => (
                              <span
                                key={result.key}
                                className="rounded bg-rose-500/15 border border-rose-500/30 px-1.5 py-0.5 text-[10px] text-rose-300"
                              >
                                {result.label}
                              </span>
                            ))
                        ) : (
                          <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            Meets standards
                          </span>
                        )
                      ) : (
                        <span className="text-[10px] text-slate-500">No standards</span>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Desktop Table View */}
        <div className="hidden md:block overflow-x-auto w-full min-w-0">
          <table className="w-full min-w-[580px] sm:min-w-[680px] text-left text-sm">
            <thead className="bg-slate-900/80 text-xs uppercase tracking-[0.08em] text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-3.5 py-3">Rank</th>
                <th className="px-3.5 py-3">Member</th>
                <th className="px-3.5 py-3">Grade</th>
                <th className="px-3.5 py-3">Attendance</th>
                <th className="px-3.5 py-3">Weak Points</th>
              </tr>
            </thead>
            <tbody>
              {ranking.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-sm text-slate-500">
                    No active guild members found for {selectedClass}.
                  </td>
                </tr>
              ) : (
                ranking.map((entry, index) => (
                  <tr
                    key={entry.member.id}
                    role="button"
                    tabIndex={0}
                    aria-label={`Compare ${entry.member.ign}`}
                    onClick={() => setSelectedMemberId(entry.member.id)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") setSelectedMemberId(entry.member.id);
                    }}
                    className={cx(
                      "cursor-pointer border-t border-slate-800/80 transition hover:bg-blue-500/10 focus:outline-none focus:ring-1 focus:ring-inset focus:ring-blue-300",
                      selectedEntry?.member.id === entry.member.id && "bg-blue-500/15"
                    )}
                  >
                    <td className="px-3.5 py-3 font-mono text-slate-400">#{index + 1}</td>
                    <td className="px-3.5 py-3">
                      <MemberName member={entry.member} className="font-medium text-slate-100" />
                      <div className="text-xs text-slate-500">{entry.member.buildType || "Standard"}</div>
                    </td>
                    <td className="px-3.5 py-3">
                      {!hasBenchmarkRequirements ? (
                        <span className="text-xs text-slate-500 font-mono">—</span>
                      ) : !isApprovedBenchmark ? (
                        <span className="text-xs text-amber-400 font-mono">Pending</span>
                      ) : (
                        <>
                          <span className={cx("font-semibold font-mono", gradeStyles[entry.grade])}>
                            {entry.grade}
                          </span>
                          <span className="ml-2 font-mono text-slate-400 text-xs">{entry.score}%</span>
                        </>
                      )}
                    </td>
                    <td className="px-3.5 py-3 font-mono text-slate-300">{entry.member.attendanceScore}%</td>
                    <td className="px-3.5 py-3">
                      {!hasBenchmarkRequirements ? (
                        <span className="text-xs text-slate-500">No standards set</span>
                      ) : !isApprovedBenchmark ? (
                        <span className="rounded bg-amber-500/15 border border-amber-500/30 px-2 py-0.5 text-xs text-amber-300">
                          Pending Approval
                        </span>
                      ) : entry.results.length > 0 ? (
                        entry.results.some((result) => !result.passed) ? (
                          entry.results
                            .filter((result) => !result.passed)
                            .slice(0, 2)
                            .map((result) => (
                              <span
                                key={result.key}
                                className="mr-1.5 rounded bg-rose-500/15 border border-rose-500/30 px-2 py-0.5 text-xs text-rose-300"
                              >
                                {result.label}
                              </span>
                            ))
                        ) : (
                          <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-xs text-emerald-300">
                            Meets standards
                          </span>
                        )
                      ) : (
                        <span className="text-xs text-slate-500">No standards set</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
