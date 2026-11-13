"use client";

import React, { useEffect, useState } from "react";
import { RefreshCw, Trash2, UserPlus, X } from "lucide-react";
import { Member } from "@/src/types";

interface PilotLink {
  id: string;
  memberId: string;
  memberIgn: string;
  memberDiscordId: string;
  pilotDiscordId: string;
  pilotDiscordName: string;
  notes: string;
  createdAt: string;
}

interface PilotRegistryModalProps {
  isOpen: boolean;
  onClose: () => void;
  members: Member[];
}

export function PilotRegistryModal({ isOpen, onClose, members }: PilotRegistryModalProps) {
  const [pilots, setPilots] = useState<PilotLink[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [memberId, setMemberId] = useState("");
  const [pilotDiscordId, setPilotDiscordId] = useState("");
  const [pilotDiscordName, setPilotDiscordName] = useState("");
  const [notes, setNotes] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);

  const activeMembers = React.useMemo(
    () =>
      [...members]
        .filter((m) => (m.status || "").toLowerCase() === "active")
        .sort((a, b) => a.ign.localeCompare(b.ign)),
    [members]
  );

  const loadPilots = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/admin/pilots", { cache: "no-store" });
      const body = await res.json();
      if (!res.ok || !body.success) {
        setError(body.error || "Failed to load [P] pilot registry.");
      } else {
        setPilots(Array.isArray(body.data) ? body.data : []);
      }
    } catch {
      setError("Network error while loading [P] pilot registry.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      loadPilots();
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;
    setError(null);
    setIsSubmitting(true);
    try {
      const res = await fetch("/api/admin/pilots", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: memberId.trim(),
          pilotDiscordId: pilotDiscordId.trim(),
          pilotDiscordName: pilotDiscordName.trim(),
          notes: notes.trim(),
        }),
      });
      const body = await res.json();
      if (!res.ok || !body.success) {
        setError(body.error || "Failed to link pilot.");
        return;
      }
      setPilotDiscordId("");
      setPilotDiscordName("");
      setNotes("");
      await loadPilots();
    } catch {
      setError("Network error while saving pilot link.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRemove = async (id: string) => {
    if (removingId) return;
    setRemovingId(id);
    setError(null);
    try {
      const res = await fetch("/api/admin/pilots", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const body = await res.json();
      if (!res.ok || !body.success) {
        setError(body.error || "Failed to remove pilot link.");
        return;
      }
      setPilots((prev) => prev.filter((p) => p.id !== id));
    } catch {
      setError("Network error while removing pilot link.");
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="[P] Pilot Registry"
    >
      <div className="w-full max-w-2xl rounded-xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div>
            <h2 className="text-sm font-bold uppercase tracking-wider text-white">
              [P] Pilot Registry (Officer Only)
            </h2>
            <p className="text-[11px] text-slate-400">
              Links external or alt [P] pilot Discord IDs to guild members for VC/WoE attendance.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close pilot registry"
            className="inline-flex h-9 w-9 items-center justify-center rounded border border-slate-700 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-5 max-h-[75vh] overflow-y-auto">
          {error && (
            <div className="rounded border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <form onSubmit={handleAdd} className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
            <select
              id="pilot-registry-member-id"
              name="memberId"
              value={memberId}
              onChange={(e) => setMemberId(e.target.value)}
              required
              aria-label="Target Member"
              className="h-9 rounded border border-slate-700 bg-slate-900 px-2.5 text-xs text-slate-100"
            >
              <option value="">Select piloted member...</option>
              {activeMembers.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.ign}
                </option>
              ))}
            </select>

            <input
              id="pilot-registry-discord-id"
              name="pilotDiscordId"
              type="text"
              value={pilotDiscordId}
              onChange={(e) => setPilotDiscordId(e.target.value)}
              placeholder="Pilot Discord ID (e.g. 775714116413030411)"
              required
              aria-label="Pilot Discord ID"
              className="h-9 rounded border border-slate-700 bg-slate-900 px-2.5 text-xs text-slate-100 placeholder-slate-500"
            />

            <input
              id="pilot-registry-discord-name"
              name="pilotDiscordName"
              type="text"
              value={pilotDiscordName}
              onChange={(e) => setPilotDiscordName(e.target.value)}
              placeholder="Pilot Tag / Name (e.g. [P] Senku)"
              aria-label="Pilot Tag or Name"
              className="h-9 rounded border border-slate-700 bg-slate-900 px-2.5 text-xs text-slate-100 placeholder-slate-500"
            />

            <div className="flex gap-2">
              <input
                id="pilot-registry-notes"
                name="notes"
                type="text"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Notes (optional)"
                aria-label="Notes"
                className="h-9 flex-1 rounded border border-slate-700 bg-slate-900 px-2.5 text-xs text-slate-100 placeholder-slate-500"
              />
              <button
                type="submit"
                disabled={isSubmitting}
                className="inline-flex h-9 items-center gap-1.5 rounded border border-amber-500/50 bg-amber-500/20 px-3 text-xs font-semibold text-amber-200 hover:bg-amber-500/30 disabled:opacity-50"
              >
                <UserPlus className="h-3.5 w-3.5" />
                {isSubmitting ? "Saving..." : "Link"}
              </button>
            </div>
          </form>

          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Active Links ({pilots.length})</span>
            <button
              type="button"
              onClick={loadPilots}
              disabled={loading}
              className="inline-flex items-center gap-1 text-slate-300 hover:text-white disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>

          {loading && pilots.length === 0 ? (
            <div className="py-6 text-center text-xs text-slate-400">Loading [P] pilot registry...</div>
          ) : pilots.length === 0 ? (
            <div className="rounded border border-slate-800 bg-slate-950/40 py-6 text-center text-xs text-slate-500">
              No [P] pilot links registered yet.
            </div>
          ) : (
            <div className="divide-y divide-slate-800 rounded-lg border border-slate-800 bg-slate-950/40">
              {pilots.map((p) => (
                <div key={p.id} className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs">
                  <div className="min-w-0">
                    <div className="font-semibold text-slate-100 truncate">
                      <span className="text-amber-300">{p.pilotDiscordName}</span>
                      <span className="mx-1.5 text-slate-500">→</span>
                      <span>{p.memberIgn}</span>
                    </div>
                    <div className="text-[11px] font-mono text-slate-400 truncate">
                      Pilot ID: {p.pilotDiscordId}
                      {p.notes ? ` • ${p.notes}` : ""}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRemove(p.id)}
                    disabled={removingId === p.id}
                    aria-label={`Unlink ${p.pilotDiscordName}`}
                    className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded border border-rose-500/40 bg-rose-950/30 text-rose-300 hover:bg-rose-950/60 disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
