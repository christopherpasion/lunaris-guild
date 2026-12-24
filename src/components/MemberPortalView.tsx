"use client";

import React, { useState, useMemo, useEffect, useRef, useCallback } from "react";
import {
  Crown,
  Upload,
  CheckCircle,
  Clock,
  X,
  RefreshCw,
  LogOut,
  Pencil,
  AlertTriangle,
  Plus,
  Gavel,
  Calendar,
  ImageIcon,
  HelpCircle,
  ShieldAlert,
  Trash2,
  Zap,
  Swords,
  Shield,
  Sparkles,
  Layers
} from "lucide-react";
import type { AuthUser } from "@/src/lib/auth";
import { optimizeScreenshotForScan } from "@/src/lib/image-compression";
import { trackActivity } from "@/src/lib/telemetry";
import type { Member, ClassBenchmark, RosterRaid, ClassName } from "@/src/types";
import {
  ClassIcon,
  classStyles,
  classNameTextStyles,
  resolveMemberBuild,
  getClassBuildType,
  getClassRole,
  getManilaDate,
  getStoredValue,
  setStoredValue
} from "@/src/features/shared/class-styles";
import { getRosterPartyLabel, getTacticalRaidGroups } from "@/src/features/shared/tactical-helpers";
import type { WarMode } from "@/src/types";
import { PortalModal } from "./PortalModal";
import { CalamityZoneView } from "./CalamityZoneView";
import { ThemeToggle } from "@/src/features/shared/ThemeToggle";
import { CANONICAL_CLASS_NAMES } from "@/src/lib/class-names";
import {
  CANONICAL_AUCTION_CATALOG,
  CANONICAL_CARDS,
  CANONICAL_GEARS,
  CANONICAL_RELICS
} from "@/src/data/auction-catalog";

function cx(...classes: Array<string | false | null | undefined>) {
  return classes.filter(Boolean).join(" ");
}

function parseSlashNums(str: any, count = 2): number[] {
  if (!str) return Array(count).fill(0);
  const parts = String(str).split("/").map((p) => Number(p.trim()) || 0);
  while (parts.length < count) parts.push(0);
  return parts;
}

interface MemberPortalViewProps {
  user: AuthUser;
  guildMembers: Member[];
  benchmarks: ClassBenchmark[];
  rosters: RosterRaid[];
  partyNamesMeta?: Record<string, Record<string, string>>;
  raidLeadersByGroup?: Record<string, string>;
  warMode?: WarMode;
  isLoadingMemberData?: boolean;
  isLoadingRoster?: boolean;
  onSignOut: () => void;
  onBackToAdmin?: () => void;
  isPreview?: boolean;
  onUpdateMember?: (updated: Member) => void;
  onUpdateUser?: (updated: Partial<AuthUser>) => void;
}


const CLASS_BUILD_PRESETS: Record<string, string[]> = {
  "Assassin X": ["Crit / Double Attack", "Soul Breaker", "Grimtooth", "Poison Hybrid"],
  "Lord Knight": ["Bowling Bash / Spiral", "Pierce / Spear", "Frenzy DPS", "Tank"],
  "Paladin": ["Sacrifice Defender", "Grand Cross", "Shield Boomerang / Chain", "Pure Tank"],
  "High Wizard": ["Meteor Storm AoE", "Storm Gust / Frost Diver", "Lord of Vermilion", "Single Target Magic"],
  "Professor": ["Magic DPS (Bolts)", "Dispel / Support", "Soul Burn / Debuff"],
  "Sniper": ["Crit Auto-Attack", "Falcon / Trap", "Sharpshooting / Arrow Shower"],
  "High Priest": ["Full Support Healer", "Magnus Exorcismus (ME)", "Battle Priest"],
  "Champion": ["Asura Strike Burst", "Combo DPS", "Spirit Sphere Tank"],
  "Whitesmith": ["Cart Termination", "Mammonite Burst", "Battle / Buff Support"],
  "Creator": ["Acid Demonstration (AD)", "Homunculus / Support", "Plant DPS"],
  "Stalker": ["Bow Stalker (Gank/Strip)", "Dagger / Strip", "Magic Copycat"],
  "Bard": ["Song / Support", "Arrow Vulcan DPS"],
  "Dancer": ["Dance / Support", "Arrow Vulcan DPS"],
  "Druid": ["Full Support", "Hybrid Magic / Heal"],
  "Rebel": ["Pistol / Rapid", "Shotgun / Heavy", "Rifle / Sniper"]
};

export interface StatMetricTabsProps {
  editedStats: Record<string, any>;
  setEditedStats: React.Dispatch<React.SetStateAction<Record<string, any>>>;
  editedBuildType: string;
  setEditedBuildType: (val: string) => void;
  editedHasUltimate: boolean;
  setEditedHasUltimate: (val: boolean) => void;
  editedHasHydra: boolean;
  setEditedHasHydra: (val: boolean) => void;
  editedHasSkelWorker: boolean;
  setEditedHasSkelWorker: (val: boolean) => void;
  editedCensusResponse: string;
  setEditedCensusResponse: (val: string) => void;
  memberClass?: string;
  activeTab: "core" | "offense" | "defense" | "enhancements";
  setActiveTab: (tab: "core" | "offense" | "defense" | "enhancements") => void;
  scannedFields?: Set<string>;
  onFieldChange?: (key: string) => void;
}

export function StatMetricTabs({
  editedStats,
  setEditedStats,
  editedBuildType,
  setEditedBuildType,
  editedHasUltimate,
  setEditedHasUltimate,
  editedHasHydra,
  setEditedHasHydra,
  editedHasSkelWorker,
  setEditedHasSkelWorker,
  editedCensusResponse,
  setEditedCensusResponse,
  memberClass,
  activeTab,
  setActiveTab,
  scannedFields,
  onFieldChange
}: StatMetricTabsProps) {
  const classPresets = memberClass && CLASS_BUILD_PRESETS[memberClass] ? CLASS_BUILD_PRESETS[memberClass] : [];
  const isCustomBuild = editedBuildType && !classPresets.includes(editedBuildType);

  const handleNumChange = (key: string, val: string) => {
    // Preserve empty or allow numbers, single decimal point, optional leading minus
    if (val !== "" && !/^-?\d*\.?\d*$/.test(val)) return;
    onFieldChange?.(key);
    setEditedStats((prev) => ({ ...prev, [key]: val }));
  };

  const handleEnhancementChange = (key: string, val: string) => {
    // Integer enhancement levels only
    if (val !== "" && !/^\d*$/.test(val)) return;
    onFieldChange?.(key);
    setEditedStats((prev) => ({ ...prev, [key]: val }));
  };

  const renderInput = (
    key: string,
    label: string,
    placeholder: string,
    _step = "any",
    accentColor: "amber" | "rose" | "sky" | "emerald" = "amber"
  ) => {
    const isScanned = scannedFields?.has(key);
    const inputId = `portal-stat-${key}`;
    return (
      <div>
        <div className="flex items-center justify-between mb-1">
          <label htmlFor={inputId} className="block text-[11px] font-semibold uppercase text-slate-400">
            {label}
          </label>
          {isScanned ? (
            <span className="text-[9px] font-mono font-semibold text-cyan-300 bg-cyan-950/80 border border-cyan-500/40 px-1.5 py-0.5 rounded tracking-wider">
              Scanned
            </span>
          ) : null}
        </div>
        <input
          id={inputId}
          name={`portalStat_${key}`}
          type="text"
          autoComplete="off"
          inputMode="decimal"
          value={editedStats[key] ?? ""}
          onChange={(e) => handleNumChange(key, e.target.value)}
          placeholder={placeholder}
          className={cx(
            "w-full rounded border bg-slate-950 px-3 py-2 text-xs font-mono text-white placeholder-slate-500 focus:outline-none transition-colors",
            isScanned
              ? "border-cyan-500/60 shadow-[0_0_10px_rgba(6,182,212,0.15)] focus:border-cyan-400"
              : `border-slate-700 focus:border-${accentColor}-400`
          )}
        />
      </div>
    );
  };

  const renderEnhancementInput = (key: string, label: string, placeholder: string) => {
    const isScanned = scannedFields?.has(key);
    const inputId = `portal-enhancement-${key}`;
    return (
      <div>
        <div className="flex items-center justify-between mb-1">
          <label htmlFor={inputId} className="block text-[10px] font-medium uppercase text-slate-400">{label}</label>
          {isScanned ? (
            <span className="text-[8px] font-mono font-semibold text-cyan-300 bg-cyan-950/80 border border-cyan-500/40 px-1 py-0.2 rounded">
              Scanned
            </span>
          ) : null}
        </div>
        <input
          id={inputId}
          name={`portalEnhancement_${key}`}
          type="text"
          autoComplete="off"
          inputMode="numeric"
          value={editedStats[key] ?? ""}
          onChange={(e) => handleEnhancementChange(key, e.target.value)}
          placeholder={placeholder}
          className={cx(
            "w-full rounded border bg-slate-900 px-2.5 py-1.5 text-xs font-mono text-white focus:outline-none transition-colors",
            isScanned
              ? "border-cyan-500/60 shadow-[0_0_8px_rgba(6,182,212,0.15)] focus:border-cyan-400"
              : "border-slate-700 focus:border-emerald-400"
          )}
        />
      </div>
    );
  };

  return (
    <div className="space-y-4">
      {/* Tab Navigation Pills */}
      <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-800 pb-3">
        <button
          type="button"
          onClick={() => {
            setActiveTab("core");
            trackActivity("PORTAL_STAT_TAB_VIEW", "Core Combat");
          }}
          className={cx(
            "inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded transition",
            activeTab === "core"
              ? "bg-amber-500/20 text-amber-300 border border-amber-500/40 shadow-sm"
              : "text-slate-400 hover:text-white hover:bg-slate-800/60"
          )}
        >
          <Zap className="h-3.5 w-3.5" />
          <span>Core Combat</span>
        </button>

        <button
          type="button"
          onClick={() => {
            setActiveTab("offense");
            trackActivity("PORTAL_STAT_TAB_VIEW", "Damage Multipliers");
          }}
          className={cx(
            "inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded transition",
            activeTab === "offense"
              ? "bg-rose-500/20 text-rose-300 border border-rose-500/40 shadow-sm"
              : "text-slate-400 hover:text-white hover:bg-slate-800/60"
          )}
        >
          <Swords className="h-3.5 w-3.5" />
          <span>Damage Multipliers</span>
        </button>

        <button
          type="button"
          onClick={() => {
            setActiveTab("defense");
            trackActivity("PORTAL_STAT_TAB_VIEW", "Reductions");
          }}
          className={cx(
            "inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded transition",
            activeTab === "defense"
              ? "bg-sky-500/20 text-sky-300 border border-sky-500/40 shadow-sm"
              : "text-slate-400 hover:text-white hover:bg-slate-800/60"
          )}
        >
          <Shield className="h-3.5 w-3.5" />
          <span>Reductions</span>
        </button>

        <button
          type="button"
          onClick={() => {
            setActiveTab("enhancements");
            trackActivity("PORTAL_STAT_TAB_VIEW", "Gear & Build");
          }}
          className={cx(
            "inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded transition",
            activeTab === "enhancements"
              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shadow-sm"
              : "text-slate-400 hover:text-white hover:bg-slate-800/60"
          )}
        >
          <Layers className="h-3.5 w-3.5" />
          <span>Gear & Build</span>
        </button>
      </div>

      {/* Tab 1: Core Combat Stats */}
      {activeTab === "core" && (
        <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
          {renderInput("hp", "HP (Max HP)", "e.g. 187838", "any", "amber")}
          {renderInput("gearRating", "Gear Rating", "e.g. 89465", "any", "amber")}
          {renderInput("patk", "Base ATK (P.ATK)", "e.g. 7492", "any", "amber")}
          {renderInput("matk", "Base MATK (M.ATK)", "e.g. 1666", "any", "amber")}
          {renderInput("defense", "P.DEF (Defense)", "e.g. 874", "any", "amber")}
          {renderInput("magicDefense", "M.DEF (Magic Defense)", "e.g. 570", "any", "amber")}
        </div>
      )}

      {/* Tab 2: Damage Multipliers */}
      {activeTab === "offense" && (
        <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
          {renderInput("physicalDamageBonus", "Physical Damage Bonus %", "e.g. 81.92", "0.01", "rose")}
          {renderInput("magicDamageBonus", "Magic Damage Bonus %", "e.g. 20.50", "0.01", "rose")}
          {renderInput("aggressive", "Aggressive Rating", "e.g. 504", "1", "rose")}
          {renderInput("physicalAttackPercent", "P.ATK % (Physical Attack %)", "e.g. 91.21", "0.01", "rose")}
          {renderInput("magicAttackPercent", "M.ATK % (Magic Attack %)", "e.g. 27.60", "0.01", "rose")}
          {renderInput("demiHumanDamage", "Demi-Human DMG %", "e.g. 35.00", "0.01", "rose")}
          {renderInput("mediumDamage", "Medium DMG %", "e.g. 25.00", "0.01", "rose")}
        </div>
      )}

      {/* Tab 3: Damage Reductions */}
      {activeTab === "defense" && (
        <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
          {renderInput("defensive", "Defensive Rating", "e.g. 620", "1", "sky")}
          {renderInput("physicalDamageReduction", "P.DMG Reduction %", "e.g. 14.50", "0.01", "sky")}
          {renderInput("magicDamageReduction", "M.DMG Reduction %", "e.g. 12.00", "0.01", "sky")}
          {renderInput("mediumReduction", "Medium Reduction %", "e.g. 11.34", "0.01", "sky")}
          {renderInput("demiHumanReduction", "Demi-Human Reduction %", "e.g. 27.93", "0.01", "sky")}
          {renderInput("dmgRedDruid", "DMG Red Druid %", "e.g. 10.00", "0.01", "sky")}
          {renderInput("dmgRedMerch", "DMG Red Merchant %", "e.g. 10.00", "0.01", "sky")}
          {renderInput("dmgRedMage", "DMG Red Mage %", "e.g. 10.00", "0.01", "sky")}
        </div>
      )}

      {/* Tab 4: Enhancements, Build & Census */}
      {activeTab === "enhancements" && (
        <div className="space-y-4">
          {/* Equipment Enhancements by Slot */}
          <div className="rounded border border-slate-800 bg-slate-950/60 p-3 space-y-3">
            <div className="text-xs font-bold uppercase tracking-wider text-emerald-300 flex items-center justify-between">
              <span>Equipment Enhancements (Per Slot)</span>
              <span className="text-[10px] text-slate-400 font-normal">Level numbers</span>
            </div>

            {/* Weapons */}
            <div className="grid grid-cols-2 gap-2.5">
              {renderEnhancementInput("enhancement_weapon_main", "Main Weapon (Right)", "86")}
              {renderEnhancementInput("enhancement_weapon_offhand", "Offhand / Shield (Left)", "80")}
            </div>

            {/* Accessories */}
            <div className="grid grid-cols-2 gap-2.5">
              {renderEnhancementInput("enhancement_accessory_right", "Right Accessory", "86")}
              {renderEnhancementInput("enhancement_accessory_left", "Left Accessory", "86")}
            </div>

            {/* Defensive Gear: Armor, Cape, Shoes */}
            <div className="grid grid-cols-3 gap-2">
              {renderEnhancementInput("enhancement_armor_body", "Armor", "83")}
              {renderEnhancementInput("enhancement_garment", "Cape / Garment", "83")}
              {renderEnhancementInput("enhancement_shoes", "Shoes", "83")}
            </div>
          </div>

          {/* Build Type & Presets */}
          <div className="rounded border border-slate-800 bg-slate-950/60 p-3 space-y-2.5">
            <div className="text-xs font-bold uppercase tracking-wider text-blue-300">
              Character Build & Class
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label htmlFor="portal-build-preset" className="block text-[10px] font-medium uppercase text-slate-400">Preset / Style</label>
                <select
                  id="portal-build-preset"
                  name="portalBuildPreset"
                  value={isCustomBuild ? "custom" : editedBuildType}
                  onChange={(e) => {
                    if (e.target.value === "custom") {
                      if (!isCustomBuild) setEditedBuildType("");
                    } else {
                      setEditedBuildType(e.target.value);
                    }
                  }}
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-blue-400 focus:outline-none"
                >
                  <option value="">Select Build Preset...</option>
                  {classPresets.map((p) => (
                    <option key={p} value={p}>{p}</option>
                  ))}
                  <option value="custom">Other / Custom...</option>
                </select>
              </div>

              <div>
                <label htmlFor="portal-active-build-name" className="block text-[10px] font-medium uppercase text-slate-400">Active Build Name</label>
                <input
                  id="portal-active-build-name"
                  name="portalActiveBuildName"
                  type="text"
                  autoComplete="off"
                  value={editedBuildType}
                  onChange={(e) => setEditedBuildType(e.target.value)}
                  placeholder="e.g. Crit / Double Attack"
                  className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-blue-400 focus:outline-none"
                />
              </div>
            </div>
          </div>

          {/* Cards & Ultimates Checklist */}
          <div className="rounded border border-slate-800 bg-slate-950/60 p-3 space-y-2.5">
            <div className="text-xs font-bold uppercase tracking-wider text-amber-300">
              Weapon Cards & Ultimate Skills Census
            </div>

            <div className="grid grid-cols-3 gap-2">
              <button
                type="button"
                onClick={() => setEditedHasHydra(!editedHasHydra)}
                className={cx(
                  "flex items-center justify-center gap-1.5 p-2 rounded border text-xs font-semibold transition",
                  editedHasHydra
                    ? "border-amber-400 bg-amber-500/20 text-amber-200"
                    : "border-slate-800 bg-slate-900/60 text-slate-500 hover:text-slate-300"
                )}
              >
                <span>{editedHasHydra ? "⚔️ Hydra: OWNED" : "Hydra: None"}</span>
              </button>

              <button
                type="button"
                onClick={() => setEditedHasSkelWorker(!editedHasSkelWorker)}
                className={cx(
                  "flex items-center justify-center gap-1.5 p-2 rounded border text-xs font-semibold transition",
                  editedHasSkelWorker
                    ? "border-purple-400 bg-purple-500/20 text-purple-200"
                    : "border-slate-800 bg-slate-900/60 text-slate-500 hover:text-slate-300"
                )}
              >
                <span>{editedHasSkelWorker ? "💀 Skel: OWNED" : "Skel: None"}</span>
              </button>

              <button
                type="button"
                onClick={() => setEditedHasUltimate(!editedHasUltimate)}
                className={cx(
                  "flex items-center justify-center gap-1.5 p-2 rounded border text-xs font-semibold transition",
                  editedHasUltimate
                    ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                    : "border-slate-800 bg-slate-900/60 text-slate-500 hover:text-slate-300"
                )}
              >
                <span>{editedHasUltimate ? "✨ Ultimate: READY" : "Ultimate: None"}</span>
              </button>
            </div>

            <div className="pt-1">
              <label htmlFor="portal-census-note" className="block text-[10px] font-medium uppercase text-slate-400">Census Response / Note</label>
              <input
                id="portal-census-note"
                name="portalCensusNote"
                type="text"
                autoComplete="off"
                value={editedCensusResponse}
                onChange={(e) => setEditedCensusResponse(e.target.value)}
                placeholder="e.g. Both cards equipped, Ultimate Skill Unlocked"
                className="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-amber-400 focus:outline-none"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function MemberPortalView({
  user,
  guildMembers,
  benchmarks,
  rosters,
  partyNamesMeta,
  raidLeadersByGroup,
  warMode,
  isLoadingMemberData = false,
  isLoadingRoster = false,
  onSignOut,
  onBackToAdmin,
  isPreview,
  onUpdateMember,
  onUpdateUser
}: MemberPortalViewProps) {
  const isReadOnlyPreview = Boolean(
    isPreview ||
    user?.id === "admin-preview" ||
    (user?.role === "admin" && Boolean(onBackToAdmin))
  );

  const safeTrackActivity = (action: string, target?: string, details?: Record<string, any>) => {
    if (isReadOnlyPreview) return;
    trackActivity(action, target, details);
  };

  const canEditStats = !isReadOnlyPreview;

  const assertWritable = (): boolean => {
    if (isReadOnlyPreview) {
      console.warn("Blocked mutation in read-only admin preview mode.");
      return false;
    }
    return true;
  };
  const [selectedSubTab, setSelectedSubTab] = useState<"deployment" | "stats" | "auction" | "cz" | "settings">("deployment");
  const hasRestoredSubTabRef = useRef(false);

  useEffect(() => {
    if (isReadOnlyPreview) return;
    const validSubTabs = ["deployment", "stats", "auction", "cz", "settings"] as const;
    const saved = getStoredValue("lunaris.memberSubTab.v1");
    if (saved && (validSubTabs as readonly string[]).includes(saved)) {
      setSelectedSubTab(saved as typeof validSubTabs[number]);
    }
    hasRestoredSubTabRef.current = true;
  }, [isReadOnlyPreview]);

  useEffect(() => {
    if (isReadOnlyPreview || !hasRestoredSubTabRef.current) return;
    setStoredValue("lunaris.memberSubTab.v1", selectedSubTab);
  }, [selectedSubTab, isReadOnlyPreview]);

  useEffect(() => {
    safeTrackActivity("PORTAL_SUBTAB_VIEW", selectedSubTab, { memberIgn: user.ign });
  }, [selectedSubTab, user.ign]);
  const [isEditingStats, setIsEditingStats] = useState(false);
  const [isSavingStats, setIsSavingStats] = useState(false);
  const [statSaveError, setStatSaveError] = useState<string | null>(null);
  const [statSuccessMsg, setStatSuccessMsg] = useState<string | null>(null);
  const [isDraftRestored, setIsDraftRestored] = useState(false);

  // Auction State for Member
  const [auctionItems, setAuctionItems] = useState<any[]>([]);
  const [recentAwards, setRecentAwards] = useState<any[]>([]);
  const [auctionViewer, setAuctionViewer] = useState<{
    memberId: string | null;
    ign: string;
    previousIgns: string[];
  } | null>(null);
  const [isLoadingAuction, setIsLoadingAuction] = useState(false);
  const [auctionError, setAuctionError] = useState<string | null>(null);
  const [cancellingRequestId, setCancellingRequestId] = useState<string | null>(null);
  const [cancelModalError, setCancelModalError] = useState<string | null>(null);
  const [awardingRequestId, setAwardingRequestId] = useState<string | null>(null);
  const [auctionFeedback, setAuctionFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  // Auction Request Modal State
  const [isRequestModalOpen, setIsRequestModalOpen] = useState(false);
  const [requestCategory, setRequestCategory] = useState<"Card" | "Gear" | "Relic" | "Chest" | "Material">("Card");
  const [requestItemName, setRequestItemName] = useState("");
  const [requestQty, setRequestQty] = useState(1);
  const [isSubmittingRequest, setIsSubmittingRequest] = useState(false);
  const [requestModalFeedback, setRequestModalFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  // Attendance RSVP State
  const [rsvpStatus, setRsvpStatus] = useState<"Confirmed" | "Excused" | "Undecided">("Confirmed");
  const [isSavingRsvp, setIsSavingRsvp] = useState(false);

  // Modals confirmation states
  const [bidToAward, setBidToAward] = useState<{
    itemName: string;
    category: string;
    requestId: string;
    rank?: number;
  } | null>(null);

  const [bidToCancel, setBidToCancel] = useState<{
    itemName: string;
    category: string;
    requestId: string;
    rank?: number;
  } | null>(null);

  // Stat Proof Screenshot Upload & Multi-Screenshot Management
  const [proofAttachments, setProofAttachments] = useState<Array<{
    id: string;
    name: string;
    size: number;
    previewUrl: string;
    file?: File;
    scanned: boolean;
    isScanning?: boolean;
    detectedStats?: Record<string, any>;
    storagePath?: string;
    error?: string;
  }>>([]);
  const [selectedProofIndex, setSelectedProofIndex] = useState<number>(0);
  const [isDraggingOverDropzone, setIsDraggingOverDropzone] = useState(false);
  const [isScanningAllScreenshots, setIsScanningAllScreenshots] = useState(false);
  const [ocrConflicts, setOcrConflicts] = useState<Record<string, Array<{ sourceId: string; sourceName: string; value: any }>>>({});

  // Single-file legacy compatibility
  const [selectedProofFile, setSelectedProofFile] = useState<File | null>(null);
  const [proofPreviewUrl, setProofPreviewUrl] = useState<string | null>(null);

  // Screenshot Stat Scanner state
  const [isScanningScreenshot, setIsScanningScreenshot] = useState(false);
  const [scanProgress, setScanProgress] = useState<number>(0);
  const [scanStageText, setScanStageText] = useState<string>("");
  const progressIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const [scannedFields, setScannedFields] = useState<Set<string>>(new Set());
  const [scanNotice, setScanNotice] = useState<{ type: "success" | "warning" | "error"; text: string } | null>(null);

  // Clean up scanner progress timer on unmount
  useEffect(() => {
    return () => {
      if (progressIntervalRef.current) {
        clearInterval(progressIntervalRef.current);
      }
    };
  }, []);

  const startScanProgress = useCallback((isBatch: boolean = false, totalCount: number = 1) => {
    if (progressIntervalRef.current) clearInterval(progressIntervalRef.current);
    setScanProgress(5);
    setScanStageText(isBatch ? `Preparing ${totalCount} screenshots...` : "Preparing image & normalizing contrast...");

    const startTime = Date.now();
    progressIntervalRef.current = setInterval(() => {
      const elapsed = Date.now() - startTime;
      if (elapsed < 600) {
        setScanProgress(Math.min(20, Math.floor(5 + (elapsed / 600) * 15)));
        setScanStageText(isBatch ? `Pre-processing ${totalCount} images...` : "Preparing image & normalizing contrast...");
      } else if (elapsed < 2400) {
        setScanProgress(Math.min(60, Math.floor(20 + ((elapsed - 600) / 1800) * 40)));
        setScanStageText("Gemini AI neural vision OCR pass in progress...");
      } else if (elapsed < 4000) {
        setScanProgress(Math.min(85, Math.floor(60 + ((elapsed - 2400) / 1600) * 25)));
        setScanStageText("Extracting combat metrics & equipment attributes...");
      } else {
        setScanProgress(Math.min(95, Math.floor(85 + Math.min(10, (elapsed - 4000) / 1000))));
        setScanStageText("Validating character parity & benchmarks...");
      }
    }, 100);
  }, []);

  const stopScanProgress = useCallback((detectedCount?: number) => {
    if (progressIntervalRef.current) {
      clearInterval(progressIntervalRef.current);
      progressIntervalRef.current = null;
    }
    if (detectedCount !== undefined && detectedCount > 0) {
      setScanProgress(100);
      setScanStageText(`Scan complete! ${detectedCount} attributes detected.`);
    } else {
      setScanProgress(0);
      setScanStageText("");
    }
  }, []);

  // Absence / LOA Request Modal
  const [isAbsenceModalOpen, setIsAbsenceModalOpen] = useState(false);
  const [absenceDates, setAbsenceDates] = useState<string[]>([]);
  const [absenceStatus, setAbsenceStatus] = useState<"EXCUSED" | "UNDECIDED" | "LATE" | "INCOMPLETE" | "CANCEL">("EXCUSED");
  const [absenceReason, setAbsenceReason] = useState("");
  const [absenceEventName, setAbsenceEventName] = useState("Guild League");
  const [isSubmittingAbsence, setIsSubmittingAbsence] = useState(false);
  const [absenceFeedback, setAbsenceFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [activeLoas, setActiveLoas] = useState<Array<{
    id: string;
    target_date: string;
    status?: string;
    status_type?: string;
    reason?: string;
    event_name?: string;
  }>>([]);
  const [isLoadingLoas, setIsLoadingLoas] = useState(false);

  // Settings Tab State
  const [currentPasswordInput, setCurrentPasswordInput] = useState("");
  const [newPasswordInput, setNewPasswordInput] = useState("");
  const [confirmPasswordInput, setConfirmPasswordInput] = useState("");
  const [passwordFeedback, setPasswordFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [isSavingPassword, setIsSavingPassword] = useState(false);

  const [newIgnInput, setNewIgnInput] = useState(user.ign);
  const [ignFeedback, setIgnFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [isSavingIgn, setIsSavingIgn] = useState(false);

  // Find this member in the guildMembers array
  const currentMember = useMemo(() => {
    const userIgn = (user?.ign || "").toLowerCase().trim();
    if (!userIgn) return null;
    return (
      (guildMembers || []).find((m) => {
        if (!m) return false;
        if (user?.id && user.id !== "admin-preview" && m.id === user.id) return true;
        if (m.ign && m.ign.toLowerCase().trim() === userIgn) return true;
        if (user?.discordId && user.discordId !== "preview" && m.discordId && m.discordId.trim() === user.discordId.trim()) return true;
        return false;
      }) || null
    );
  }, [guildMembers, user?.ign, user?.discordId, user?.id]);

  const [requestedClassInput, setRequestedClassInput] = useState<string>(() => {
    return currentMember?.mainClass || "Sniper";
  });

  useEffect(() => {
    if (currentMember?.mainClass) {
      setRequestedClassInput(currentMember.mainClass);
    }
  }, [currentMember?.mainClass]);

  const [jobReasonInput, setJobReasonInput] = useState("");
  const [jobFeedback, setJobFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [isSubmittingJob, setIsSubmittingJob] = useState(false);

  // Find Benchmark for member's class
  const classBenchmark = useMemo(() => {
    if (!currentMember?.mainClass) return null;
    const targetClass = currentMember.mainClass.toLowerCase().trim();
    return (
      (benchmarks || []).find(
        (b) => (b?.className || "").toLowerCase().trim() === targetClass
      ) || null
    );
  }, [benchmarks, currentMember]);

  // Computed Member Profile Multi-Domain Stats
  const memberProfileStats = useMemo(() => {
    const raw = currentMember?.stats || {};
    const weaponParts = parseSlashNums(raw.enhancement_weapon, 2);
    const accParts = parseSlashNums(raw.enhancement_accessories, 2);
    const armorParts = parseSlashNums(raw.enhancement_armor, 3);

    const fmtNum = (val: any) => {
      if (val === null || val === undefined || val === "" || isNaN(Number(val))) return "No data recorded";
      const num = Number(val);
      return num.toLocaleString();
    };

    const fmtPct = (val: any) => {
      if (val === null || val === undefined || val === "" || isNaN(Number(val))) return "No data recorded";
      const num = Number(val);
      return `${num.toFixed(num % 1 === 0 ? 0 : 2)}%`;
    };

    return {
      raw,
      mainWeaponEnhancement: raw.enhancement_weapon_main ?? weaponParts[0] ?? null,
      offhandEnhancement: raw.enhancement_weapon_offhand ?? weaponParts[1] ?? null,
      rightAccEnhancement: raw.enhancement_accessory_right ?? accParts[0] ?? null,
      leftAccEnhancement: raw.enhancement_accessory_left ?? accParts[1] ?? null,
      armorBodyEnhancement: raw.enhancement_armor_body ?? armorParts[0] ?? null,
      garmentEnhancement: raw.enhancement_garment ?? armorParts[1] ?? null,
      shoesEnhancement: raw.enhancement_shoes ?? armorParts[2] ?? null,
      mainWeaponRefine: raw.enhancement_weapon_main ?? weaponParts[0] ?? 0,
      offhandRefine: raw.enhancement_weapon_offhand ?? weaponParts[1] ?? 0,
      rightAccRefine: raw.enhancement_accessory_right ?? accParts[0] ?? 0,
      leftAccRefine: raw.enhancement_accessory_left ?? accParts[1] ?? 0,
      armorBodyRefine: raw.enhancement_armor_body ?? armorParts[0] ?? 0,
      garmentRefine: raw.enhancement_garment ?? armorParts[1] ?? 0,
      shoesRefine: raw.enhancement_shoes ?? armorParts[2] ?? 0,
      fmtNum,
      fmtPct
    };
  }, [currentMember]);

  // Find Member's Assigned Squad, Party, and Teammates from active rosters
  const deploymentInfo = useMemo(() => {
    let squadName: string = currentMember?.mainTeamAssignment || "Bench";
    let partyName = "Unassigned Party";
    let teammates: Array<{ ign: string; className: ClassName; buildType?: string }> = [];
    let lane = "Unassigned";
    let tacticalGroupName = "";
    let raidLeaderMember: Member | undefined;

    if (currentMember?.ign) {
      const ignClean = currentMember.ign.toLowerCase().trim();

      for (const raid of rosters || []) {
        const isElite = raid.name === "Elite Team";
        const tacticalGroups = getTacticalRaidGroups(warMode || "GL", isElite, raid.parties?.length || 0);

        for (const party of raid.parties || []) {
          const inParty = (party.slots || []).some(
            (slot) => (currentMember.id && slot?.member?.id === currentMember.id) || (slot?.member?.ign && slot.member.ign.toLowerCase().trim() === ignClean)
          );

          if (inParty) {
            squadName = raid.name;
            partyName = getRosterPartyLabel(raid, party, partyNamesMeta, warMode || "GL");
            
            // Find which tactical group this party belongs to
            const matchedGroup = tacticalGroups.find((g) => g.partyNumbers.includes(party.number));
            if (matchedGroup) {
              tacticalGroupName = matchedGroup.name;
              lane = matchedGroup.subtitle;
              const leaderId = raidLeadersByGroup?.[matchedGroup.id];
              if (leaderId && typeof leaderId === "string") {
                const cleanLeader = leaderId.toLowerCase().trim();
                raidLeaderMember = (guildMembers || []).find(
                  (m) => m.id === leaderId || (m?.ign && m.ign.toLowerCase().trim() === cleanLeader)
                );
              }
            }

            teammates = (party.slots || [])
              .filter((s) => s.member && s.member.ign)
              .map((s) => ({
                ign: s.member!.ign,
                className: s.member!.mainClass,
                buildType: resolveMemberBuild(s.member!)
              }));

            break;
          }
        }
      }
    }

    return { squadName, partyName, teammates, lane, tacticalGroupName, raidLeaderMember };
  }, [rosters, currentMember, partyNamesMeta, warMode, raidLeadersByGroup, guildMembers]);

  // Comprehensive Stat form state with individual enhancement slots
  const [editedStats, setEditedStats] = useState<Record<string, any>>(() => {
    const raw = currentMember?.stats || {};
    const weaponParts = parseSlashNums(raw.enhancement_weapon, 2);
    const accParts = parseSlashNums(raw.enhancement_accessories, 2);
    const armorParts = parseSlashNums(raw.enhancement_armor, 3);

    return {
      ...raw,
      enhancement_weapon_main: raw.enhancement_weapon_main ?? weaponParts[0],
      enhancement_weapon_offhand: raw.enhancement_weapon_offhand ?? weaponParts[1],
      enhancement_accessory_right: raw.enhancement_accessory_right ?? accParts[0],
      enhancement_accessory_left: raw.enhancement_accessory_left ?? accParts[1],
      enhancement_armor_body: raw.enhancement_armor_body ?? armorParts[0],
      enhancement_garment: raw.enhancement_garment ?? armorParts[1],
      enhancement_shoes: raw.enhancement_shoes ?? armorParts[2]
    };
  });

  const [editedBuildType, setEditedBuildType] = useState<string>(() => currentMember?.buildType || "");
  const [editedHasUltimate, setEditedHasUltimate] = useState<boolean>(() => Boolean(currentMember?.hasUltimate));
  const [editedHasHydra, setEditedHasHydra] = useState<boolean>(() => Boolean(currentMember?.hasHydra));
  const [editedHasSkelWorker, setEditedHasSkelWorker] = useState<boolean>(() => Boolean(currentMember?.hasSkelWorker));
  const [editedCensusResponse, setEditedCensusResponse] = useState<string>(() => currentMember?.censusResponse || "");
  const [togglingCapability, setTogglingCapability] = useState<"hasUltimate" | "hasHydra" | "hasSkelWorker" | null>(null);
  const [quickToggleError, setQuickToggleError] = useState<string | null>(null);
  const [modalActiveTab, setModalActiveTab] = useState<"core" | "offense" | "defense" | "enhancements">("core");

  // Form dirty state & references for lifecycle management (B17-F02, B17-F07)
  const [isFormDirty, setIsFormDirty] = useState(false);
  const manuallyModifiedFieldsRef = React.useRef<Set<string>>(new Set());
  const scanGenerationRef = React.useRef(0);
  const lastSyncedMemberIdRef = React.useRef<string | null>(null);

  // Invalidate any in-flight asynchronous operations on unmount (B17-F07)
  useEffect(() => {
    return () => {
      scanGenerationRef.current++;
    };
  }, []);

  // Re-sync form state when authoritative currentMember updates, unless user has active dirty edits (B17-F02)
  useEffect(() => {
    if (!currentMember) return;
    const isNewMember = lastSyncedMemberIdRef.current !== currentMember.id;

    if (isNewMember || !isFormDirty) {
      lastSyncedMemberIdRef.current = currentMember.id;
      const raw = currentMember.stats || {};
      const weaponParts = parseSlashNums(raw.enhancement_weapon, 2);
      const accParts = parseSlashNums(raw.enhancement_accessories, 2);
      const armorParts = parseSlashNums(raw.enhancement_armor, 3);

      setEditedStats({
        ...raw,
        enhancement_weapon_main: raw.enhancement_weapon_main ?? weaponParts[0],
        enhancement_weapon_offhand: raw.enhancement_weapon_offhand ?? weaponParts[1],
        enhancement_accessory_right: raw.enhancement_accessory_right ?? accParts[0],
        enhancement_accessory_left: raw.enhancement_accessory_left ?? accParts[1],
        enhancement_armor_body: raw.enhancement_armor_body ?? armorParts[0],
        enhancement_garment: raw.enhancement_garment ?? armorParts[1],
        enhancement_shoes: raw.enhancement_shoes ?? armorParts[2]
      });
      setEditedBuildType(currentMember.buildType || "");
      setEditedHasUltimate(Boolean(currentMember.hasUltimate));
      setEditedHasHydra(Boolean(currentMember.hasHydra));
      setEditedHasSkelWorker(Boolean(currentMember.hasSkelWorker));
      setEditedCensusResponse(currentMember.censusResponse || "");
      if (isNewMember) {
        setIsFormDirty(false);
        manuallyModifiedFieldsRef.current.clear();
        scanGenerationRef.current++;
        setSelectedProofFile(null);
        setProofPreviewUrl(null);
        setScanNotice(null);
      }
    }
  }, [currentMember, isFormDirty]);

  // Draft auto-save and recovery scoped to member and account identity (B17-F02)
  const draftKey = currentMember
    ? `lunaris_stat_draft_${user.id}_${currentMember.id}`
    : null;

  useEffect(() => {
    if (isReadOnlyPreview || !draftKey) return;
    try {
      const saved = localStorage.getItem(draftKey);
      if (saved) {
        const parsed = JSON.parse(saved);
        const isRecent = typeof parsed.savedAt === "number" && Date.now() - parsed.savedAt < 24 * 60 * 60 * 1000;
        if (isRecent) {
          if (parsed.stats) {
            setEditedStats((prev) => ({ ...prev, ...parsed.stats }));
            setIsFormDirty(true);
            setIsDraftRestored(true);
          }
          if (parsed.buildType) setEditedBuildType(parsed.buildType);
          if (parsed.hasUltimate !== undefined) setEditedHasUltimate(parsed.hasUltimate);
          if (parsed.hasHydra !== undefined) setEditedHasHydra(parsed.hasHydra);
          if (parsed.hasSkelWorker !== undefined) setEditedHasSkelWorker(parsed.hasSkelWorker);
          if (parsed.censusResponse) setEditedCensusResponse(parsed.censusResponse);
        } else {
          localStorage.removeItem(draftKey);
        }
      }
    } catch {}
  }, [draftKey, isReadOnlyPreview]);

  const handleDiscardDraft = () => {
    if (draftKey) {
      try { localStorage.removeItem(draftKey); } catch {}
    }
    setIsDraftRestored(false);
    setIsFormDirty(false);
    manuallyModifiedFieldsRef.current.clear();
    if (currentMember) {
      const raw = currentMember.stats || {};
      const weaponParts = parseSlashNums(raw.enhancement_weapon, 2);
      const accParts = parseSlashNums(raw.enhancement_accessories, 2);
      const armorParts = parseSlashNums(raw.enhancement_armor, 3);

      setEditedStats({
        ...raw,
        enhancement_weapon_main: raw.enhancement_weapon_main ?? weaponParts[0],
        enhancement_weapon_offhand: raw.enhancement_weapon_offhand ?? weaponParts[1],
        enhancement_accessory_right: raw.enhancement_accessory_right ?? accParts[0],
        enhancement_accessory_left: raw.enhancement_accessory_left ?? accParts[1],
        enhancement_armor_body: raw.enhancement_armor_body ?? armorParts[0],
        enhancement_garment: raw.enhancement_garment ?? armorParts[1],
        enhancement_shoes: raw.enhancement_shoes ?? armorParts[2]
      });
      setEditedBuildType(currentMember.buildType || "");
      setEditedHasUltimate(Boolean(currentMember.hasUltimate));
      setEditedHasHydra(Boolean(currentMember.hasHydra));
      setEditedHasSkelWorker(Boolean(currentMember.hasSkelWorker));
      setEditedCensusResponse(currentMember.censusResponse || "");
    }
  };

  useEffect(() => {
    if (isReadOnlyPreview || !draftKey || !isFormDirty) return;
    try {
      localStorage.setItem(
        draftKey,
        JSON.stringify({
          stats: editedStats,
          buildType: editedBuildType,
          hasUltimate: editedHasUltimate,
          hasHydra: editedHasHydra,
          hasSkelWorker: editedHasSkelWorker,
          censusResponse: editedCensusResponse,
          savedAt: Date.now()
        })
      );
    } catch {}
  }, [editedStats, editedBuildType, editedHasUltimate, editedHasHydra, editedHasSkelWorker, editedCensusResponse, draftKey, isFormDirty, isReadOnlyPreview]);

  // Fetch Member's Auction Requests with explicit error & retry support (B17-F05)
  const fetchMemberAuction = async (overrideIgn?: string | React.SyntheticEvent) => {
    setIsLoadingAuction(true);
    setAuctionError(null);
    try {
      const explicitIgn =
        typeof overrideIgn === "string" && overrideIgn.trim() ? overrideIgn.trim() : "";
      const targetIgn = explicitIgn || currentMember?.ign || user?.ign;
      const queueUrl = targetIgn
        ? `/api/auction/queue?memberIgn=${encodeURIComponent(targetIgn)}`
        : "/api/auction/queue";
      const res = await fetch(queueUrl, { cache: "no-store" });
      if (res.status === 401 && onSignOut) {
        onSignOut();
        return;
      }
      const json = await res.json().catch(() => ({}));
      if (res.ok && json.success) {
        setAuctionItems(json.items || []);
        setRecentAwards(json.recentAwards || []);
        if (!isReadOnlyPreview && json.viewer && typeof json.viewer === "object") {
          setAuctionViewer({
            memberId: typeof json.viewer.memberId === "string" ? json.viewer.memberId : null,
            ign: typeof json.viewer.ign === "string" ? json.viewer.ign : "",
            previousIgns: Array.isArray(json.viewer.previousIgns) ? json.viewer.previousIgns : []
          });
        }
      } else {
        setAuctionError(json.error || `HTTP ${res.status}: Failed to load auction queue`);
      }
    } catch (e: any) {
      setAuctionError(e?.message || "Failed to load auction queue. Please check your network connection.");
    } finally {
      setIsLoadingAuction(false);
    }
  };

  useEffect(() => {
    void fetchMemberAuction();
  }, [user?.id, isReadOnlyPreview ? user?.ign : null]);

  // Track lowercase current IGNs of OTHER active guild members so vacated previous_igns never collide
  const effectivePortalMemberId = useMemo(() => {
    if (!isReadOnlyPreview && auctionViewer?.memberId) {
      return auctionViewer.memberId;
    }
    if (currentMember?.id) {
      return currentMember.id;
    }
    if (user?.id && user.id !== "admin-preview" && isReadOnlyPreview) {
      return user.id;
    }
    return null;
  }, [isReadOnlyPreview, auctionViewer?.memberId, currentMember?.id, user?.id]);

  const otherActiveMemberIgns = useMemo(() => {
    const set = new Set<string>();
    const myPrimaryIgn = (
      (!isReadOnlyPreview && auctionViewer?.ign) ||
      currentMember?.ign ||
      user?.ign ||
      ""
    )
      .toLowerCase()
      .trim();
    for (const m of guildMembers || []) {
      if (!m || m.status !== "Active" || !m.ign) continue;
      if (effectivePortalMemberId && m.id === effectivePortalMemberId) continue;
      const clean = m.ign.toLowerCase().trim();
      if (!effectivePortalMemberId && clean === myPrimaryIgn) continue;
      if (clean) set.add(clean);
    }
    return set;
  }, [guildMembers, effectivePortalMemberId, isReadOnlyPreview, auctionViewer?.ign, currentMember?.ign, user?.ign]);

  const portalOwnedLowerIgns = useMemo(() => {
    const owned = new Set<string>();
    const viewerIgn = !isReadOnlyPreview && auctionViewer?.ign ? auctionViewer.ign.trim().toLowerCase() : "";
    const memberIgn = (currentMember?.ign || "").trim().toLowerCase();
    const userIgn = (user?.ign || "").trim().toLowerCase();

    if (viewerIgn) owned.add(viewerIgn);
    if (memberIgn && !otherActiveMemberIgns.has(memberIgn)) owned.add(memberIgn);
    if (userIgn && !otherActiveMemberIgns.has(userIgn)) owned.add(userIgn);

    const prevList =
      (!isReadOnlyPreview && auctionViewer?.previousIgns?.length
        ? auctionViewer.previousIgns
        : currentMember?.previousIgns) || [];
    for (const prev of prevList) {
      if (typeof prev === "string" && prev.trim()) {
        const cleanPrev = prev.trim().toLowerCase();
        if (!otherActiveMemberIgns.has(cleanPrev)) {
          owned.add(cleanPrev);
        }
      }
    }
    return owned;
  }, [
    isReadOnlyPreview,
    auctionViewer?.ign,
    auctionViewer?.previousIgns,
    currentMember?.ign,
    currentMember?.previousIgns,
    user?.ign,
    otherActiveMemberIgns
  ]);

  // Filter auction requests specific to this member (immutable memberId first, then collision-safe IGN/aliases)
  const memberActiveBids = useMemo(() => {
    const list: Array<{
      itemName: string;
      category: string;
      qty: number;
      rank: number;
      totalBidders: number;
      requestId?: string;
    }> = [];

    if (!effectivePortalMemberId && portalOwnedLowerIgns.size === 0) return list;

    for (const item of auctionItems || []) {
      if (!Array.isArray(item?.bidders)) continue;
      const idx = item.bidders.findIndex((b: any) => {
        if (!b) return false;
        const bMid = typeof b.memberId === "string" && b.memberId.trim() ? b.memberId.trim() : null;
        if (effectivePortalMemberId && bMid) {
          return bMid === effectivePortalMemberId;
        }
        const bIgn = String(b.ign || "").toLowerCase().trim();
        return Boolean(bIgn && portalOwnedLowerIgns.has(bIgn));
      });
      if (idx !== -1) {
        const myBid = item.bidders[idx];
        list.push({
          itemName: item.itemName,
          category: item.category,
          qty: myBid?.qty || 1,
          rank: idx + 1,
          totalBidders: item.totalBidders || item.bidders.length,
          requestId: myBid?.requestId
        });
      }
    }

    return list;
  }, [auctionItems, effectivePortalMemberId, portalOwnedLowerIgns]);

  const memberPastWins = useMemo(() => {
    if (!effectivePortalMemberId && portalOwnedLowerIgns.size === 0) return [];
    return (recentAwards || []).filter((a: any) => {
      const aMid = typeof a?.memberId === "string" && a.memberId.trim() ? a.memberId.trim() : null;
      if (effectivePortalMemberId && aMid) {
        return aMid === effectivePortalMemberId;
      }
      const rowIgn = String(a?.ign || "").toLowerCase().trim();
      return Boolean(rowIgn && portalOwnedLowerIgns.has(rowIgn));
    });
  }, [recentAwards, effectivePortalMemberId, portalOwnedLowerIgns]);

  const cleanStatsForPayload = (statsObj: Record<string, any>): Record<string, any> => {
    const result: Record<string, any> = {};
    const IGNORED_KEYS = new Set([
      "screenshot_urls",
      "screenshot_url",
      "submitted_at",
      "proof_status",
      "review_status",
      "updated_by_admin",
      "admin_ign"
    ]);
    for (const [k, v] of Object.entries(statsObj)) {
      if (IGNORED_KEYS.has(k)) continue;
      if (typeof v === "string") {
        const trimmed = v.trim();
        if (trimmed === "") {
          result[k] = null;
        } else if (trimmed.endsWith(".")) {
          const withoutDot = trimmed.slice(0, -1);
          result[k] = withoutDot === "" ? null : Number(withoutDot);
        } else if (!Number.isNaN(Number(trimmed))) {
          result[k] = Number(trimmed);
        } else {
          result[k] = trimmed;
        }
      } else {
        result[k] = v;
      }
    }
    return result;
  };

  const handleCloseEditStats = () => {
    setIsEditingStats(false);
    setStatSaveError(null);
    setScanNotice(null);
    setProofAttachments([]);
    setOcrConflicts({});
    setIsFormDirty(false);
    manuallyModifiedFieldsRef.current.clear();
  };

  const handleSaveStats = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canEditStats || isScanningScreenshot || isScanningAllScreenshots) return;
    setIsSavingStats(true);
    setStatSaveError(null);
    setStatSuccessMsg(null);
    try {
      const sanitizedStats = cleanStatsForPayload(editedStats);
      const isOfficerOrAdmin = user.role === "admin" || user.role === "superadmin";
      const payload: Record<string, any> = {
        stats: sanitizedStats,
        buildType: editedBuildType,
        hasUltimate: editedHasUltimate,
        hasHydra: editedHasHydra,
        hasSkelWorker: editedHasSkelWorker,
        censusResponse: editedCensusResponse
      };
      if (isOfficerOrAdmin && currentMember?.id) {
        payload.memberId = currentMember.id;
      }

      const res = await fetch("/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to update stats");
      }

      setStatSuccessMsg("Character stats and build have been updated successfully.");
      safeTrackActivity("PORTAL_STAT_SAVED", user.ign, { buildType: editedBuildType, hasUltimate: editedHasUltimate });
      setIsEditingStats(false);
      setProofAttachments([]);
      setOcrConflicts({});
      if (currentMember) {
        const updatedMember: Member = {
          ...currentMember,
          stats: { ...currentMember.stats, ...sanitizedStats },
          buildType: editedBuildType,
          hasUltimate: editedHasUltimate,
          hasHydra: editedHasHydra,
          hasSkelWorker: editedHasSkelWorker,
          censusResponse: editedCensusResponse
        };
        onUpdateMember?.(updatedMember);
      }
      if (draftKey) {
        try { localStorage.removeItem(draftKey); } catch {}
      }
      setIsFormDirty(false);
      setIsDraftRestored(false);
      manuallyModifiedFieldsRef.current.clear();
      setTimeout(() => setStatSuccessMsg(null), 5000);
    } catch (err: any) {
      setStatSaveError(err?.message || "Failed to save stats");
    } finally {
      setIsSavingStats(false);
    }
  };

  const handleQuickToggleCapability = async (field: "hasUltimate" | "hasHydra" | "hasSkelWorker") => {
    if (!canEditStats || togglingCapability || !currentMember) return;
    const prevValue = Boolean(currentMember[field]);
    const nextValue = !prevValue;
    const labelMap: Record<"hasUltimate" | "hasHydra" | "hasSkelWorker", string> = {
      hasUltimate: "Ultimate Skill",
      hasHydra: "Hydra Card",
      hasSkelWorker: "Skel Worker Card"
    };

    setTogglingCapability(field);
    setQuickToggleError(null);
    setStatSuccessMsg(null);
    try {
      const isOfficerOrAdmin = user.role === "admin" || user.role === "superadmin";
      const payload: Record<string, any> = {
        stats: {},
        [field]: nextValue
      };
      if (isOfficerOrAdmin && currentMember.id) {
        payload.memberId = currentMember.id;
      }

      const res = await fetch("/api/member/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || `Failed to update ${labelMap[field]}.`);
      }

      const resolvedUltimate =
        typeof data.stats?.has_ultimate === "boolean"
          ? data.stats.has_ultimate
          : field === "hasUltimate"
            ? nextValue
            : Boolean(currentMember.hasUltimate);
      const resolvedHydra =
        typeof data.stats?.has_hydra === "boolean"
          ? data.stats.has_hydra
          : field === "hasHydra"
            ? nextValue
            : Boolean(currentMember.hasHydra);
      const resolvedSkel =
        typeof data.stats?.has_skel_worker === "boolean"
          ? data.stats.has_skel_worker
          : field === "hasSkelWorker"
            ? nextValue
            : Boolean(currentMember.hasSkelWorker);

      setEditedHasUltimate(resolvedUltimate);
      setEditedHasHydra(resolvedHydra);
      setEditedHasSkelWorker(resolvedSkel);

      const updatedMember: Member = {
        ...currentMember,
        hasUltimate: resolvedUltimate,
        hasHydra: resolvedHydra,
        hasSkelWorker: resolvedSkel
      };
      onUpdateMember?.(updatedMember);

      const finalVal =
        field === "hasUltimate"
          ? resolvedUltimate
          : field === "hasHydra"
            ? resolvedHydra
            : resolvedSkel;
      setStatSuccessMsg(`${labelMap[field]} updated to ${finalVal ? "Owned / Ready" : "None"}.`);
      safeTrackActivity("PORTAL_CAPABILITY_TOGGLED", user.ign, { field, value: finalVal });
      setTimeout(() => setStatSuccessMsg(null), 4000);
    } catch (err: any) {
      setQuickToggleError(err?.message || `Failed to update ${labelMap[field]}.`);
    } finally {
      setTogglingCapability(null);
    }
  };

  const handleCancelBid = async (requestId?: string) => {
    if (!requestId || !assertWritable()) return;
    setCancellingRequestId(requestId);
    try {
      const res = await fetch("/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId })
      });
      if (res.ok) {
        await fetchMemberAuction();
      }
    } catch (e) {
      console.warn("Failed to cancel bid:", e);
    } finally {
      setCancellingRequestId(null);
    }
  };

  // Determine if member has authority to execute awards (Officer or assigned Raid Leader in member domain, B17-F09)
  const isOfficerOrAdmin = user?.role === "admin";
  const isRaidLeader = useMemo(() => {
    if (!raidLeadersByGroup || !currentMember?.id) return false;
    const myId = currentMember.id.toLowerCase().trim();
    const myIgn = (currentMember.ign || "").toLowerCase().trim();
    return Object.values(raidLeadersByGroup).some((leaderVal) => {
      if (!leaderVal || typeof leaderVal !== "string") return false;
      const cleanVal = leaderVal.toLowerCase().trim();
      return cleanVal === myId || cleanVal === myIgn;
    });
  }, [raidLeadersByGroup, currentMember]);

  const canAward = isOfficerOrAdmin || isRaidLeader;

  const handleAwardBid = (bid: {
    itemName: string;
    category: string;
    requestId?: string;
    rank?: number;
  }) => {
    if (!bid.requestId || !assertWritable()) return;
    setBidToAward({
      itemName: bid.itemName,
      category: bid.category,
      requestId: bid.requestId,
      rank: bid.rank
    });
  };

  const executeAwardBid = async () => {
    if (!bidToAward || !bidToAward.requestId || !assertWritable()) return;
    setAwardingRequestId(bidToAward.requestId);
    setAuctionFeedback(null);
    try {
      const res = await fetch("/api/auction/award", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          itemName: bidToAward.itemName,
          ign: user.ign,
          category: bidToAward.category,
          requestId: bidToAward.requestId,
          discordId: user.discordId
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to award item");
      }
      setAuctionFeedback({
        type: "success",
        text: `Loot awarded: "${bidToAward.itemName}" successfully registered!`
      });
      setBidToAward(null);
      await fetchMemberAuction();
      setTimeout(() => setAuctionFeedback(null), 5000);
    } catch (err: any) {
      setAuctionFeedback({
        type: "error",
        text: err?.message || "Failed to execute award"
      });
    } finally {
      setAwardingRequestId(null);
    }
  };

  const handlePromptCancelBid = (bid: {
    itemName: string;
    category: string;
    requestId?: string;
    rank?: number;
  }) => {
    if (!bid.requestId) return;
    setCancelModalError(null);
    setBidToCancel({
      itemName: bid.itemName,
      category: bid.category,
      requestId: bid.requestId,
      rank: bid.rank
    });
  };

  const executeCancelBid = async () => {
    if (!bidToCancel || !bidToCancel.requestId || !assertWritable()) return;
    safeTrackActivity("PORTAL_AUCTION_CANCEL", bidToCancel.itemName, { requestId: bidToCancel.requestId });
    setCancellingRequestId(bidToCancel.requestId);
    setCancelModalError(null);
    try {
      const res = await fetch("/api/member/auction/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ requestId: bidToCancel.requestId })
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.success) {
        setBidToCancel(null);
        setCancelModalError(null);
        await fetchMemberAuction();
        setAuctionFeedback({
          type: "success",
          text: `Cancelled reservation for ${bidToCancel.itemName}.`
        });
      } else {
        setCancelModalError(data.error || `HTTP ${res.status}: Failed to cancel auction reservation.`);
      }
    } catch (e: any) {
      setCancelModalError(e?.message || "Network error while cancelling auction reservation.");
    } finally {
      setCancellingRequestId(null);
    }
  };

  // Upcoming events for LOA desk
  const upcomingEvents = useMemo(() => {
    const list: Array<{ date: string; label: string; eventName: string }> = [];
    const now = new Date();
    const nowManila = getManilaDate(now);

    for (let i = 0; i <= 14; i++) {
      const d = new Date(nowManila.getTime() + i * 86400000);
      const day = d.getDay(); // 0: Sun, 1: Mon, 2: Tue, 3: Wed, 4: Thu, 5: Fri, 6: Sat
      const yyyy = d.getFullYear();
      const mm = String(d.getMonth() + 1).padStart(2, "0");
      const dd = String(d.getDate()).padStart(2, "0");
      const dateStr = `${yyyy}-${mm}-${dd}`;
      const dayFormatted = d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });

      if (day === 2 || day === 4) {
        list.push({
          date: dateStr,
          label: `${dayFormatted} — Guild League (20:30 UTC+7 / 21:30 PH Time UTC+8)`,
          eventName: "Guild League"
        });
      } else if (day === 6) {
        list.push({
          date: dateStr,
          label: `${dayFormatted} — Siege (20:30 UTC+7 / 21:30 PH Time UTC+8)`,
          eventName: "Siege"
        });
      } else if (day === 0) {
        list.push({
          date: dateStr,
          label: `${dayFormatted} — War of Emperium (21:00 UTC+7 / 22:00 PH Time UTC+8)`,
          eventName: "WoE"
        });
      }
      if (list.length >= 6) break;
    }
    return list;
  }, []);

  const fetchMemberLoas = useCallback(async () => {
    setIsLoadingLoas(true);
    try {
      const res = await fetch("/api/member/absence", { cache: "no-store" });
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (data.success && Array.isArray(data.loas)) {
          setActiveLoas(data.loas);
        }
      }
    } catch {
      // Non-blocking on-demand fetch
    } finally {
      setIsLoadingLoas(false);
    }
  }, []);

  const handleSaveAbsence = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assertWritable()) return;
    if (absenceDates.length === 0) {
      setAbsenceFeedback({ type: "error", text: "Please select at least one upcoming event date." });
      return;
    }
    setIsSubmittingAbsence(true);
    setAbsenceFeedback(null);
    try {
      const res = await fetch("/api/member/absence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dates: absenceDates,
          status: absenceStatus,
          reason: absenceReason.trim() || "Filed via Web Member Portal",
          eventName: absenceEventName || "Guild League / Siege / WoE"
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to record leave of absence.");
      }
      setAbsenceFeedback({ type: "success", text: data.message || "Absence recorded successfully." });
      safeTrackActivity("PORTAL_LOA_SUBMITTED", absenceEventName, {
        memberIgn: user.ign,
        dates: absenceDates,
        status: absenceStatus,
        reason: absenceReason.trim()
      });
      if (absenceStatus === "EXCUSED" || absenceStatus === "INCOMPLETE") {
        setRsvpStatus("Excused");
      } else if (absenceStatus === "UNDECIDED") {
        setRsvpStatus("Undecided");
      } else if (absenceStatus === "CANCEL") {
        setRsvpStatus("Confirmed");
      }
      void fetchMemberLoas();
      setTimeout(() => {
        setIsAbsenceModalOpen(false);
        setAbsenceFeedback(null);
      }, 1500);
    } catch (err: any) {
      setAbsenceFeedback({ type: "error", text: err?.message || "Failed to submit leave of absence." });
    } finally {
      setIsSubmittingAbsence(false);
    }
  };

  const processAndAddFile = async (file: File, defaultName?: string) => {
    if (!assertWritable()) return;
    if (file.size > 10 * 1024 * 1024) {
      setScanNotice({
        type: "error",
        text: `"${file.name || defaultName}" exceeds 10MB limit. Please choose a smaller image.`
      });
      return;
    }

    try {
      const optimized = await optimizeScreenshotForScan(file);
      const newAttachment = {
        id: `proof-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        name: file.name || defaultName || "screenshot.png",
        size: file.size,
        previewUrl: optimized.dataUrl,
        file,
        scanned: false
      };

      setProofAttachments((prev) => {
        const next = [...prev, newAttachment];
        return next;
      });
      setProofPreviewUrl(optimized.dataUrl);
      setSelectedProofFile(file);
      setIsFormDirty(true);
    } catch {
      const reader = new FileReader();
      reader.onload = (event) => {
        const dataUrl = event.target?.result as string;
        const newAttachment = {
          id: `proof-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          name: file.name || defaultName || "screenshot.png",
          size: file.size,
          previewUrl: dataUrl,
          file,
          scanned: false
        };
        setProofAttachments((prev) => [...prev, newAttachment]);
        setProofPreviewUrl(dataUrl);
        setSelectedProofFile(file);
        setIsFormDirty(true);
      };
      reader.readAsDataURL(file);
    }
  };

  const handleProofFilesSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!assertWritable()) return;
    const files = e.target.files;
    if (!files || files.length === 0) return;

    for (let i = 0; i < files.length; i++) {
      await processAndAddFile(files[i]);
    }
    e.target.value = "";
  };

  // Drag and drop handler
  const handleDropProofFiles = async (e: React.DragEvent) => {
    if (!assertWritable()) return;
    e.preventDefault();
    e.stopPropagation();
    setIsDraggingOverDropzone(false);

    const files = e.dataTransfer.files;
    if (!files || files.length === 0) return;

    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      if (file.type.startsWith("image/") || /\.(png|jpe?g|webp)$/i.test(file.name)) {
        await processAndAddFile(file);
      }
    }
  };

  // Repeated Clipboard Paste (Ctrl+V / Cmd+V) Listener
  useEffect(() => {
    if (!isEditingStats) return;

    const handleWindowPaste = async (e: ClipboardEvent) => {
      const clipboardData = e.clipboardData;
      if (!clipboardData || !clipboardData.items) return;

      const imageFiles: File[] = [];
      for (let i = 0; i < clipboardData.items.length; i++) {
        const item = clipboardData.items[i];
        if (item.type.startsWith("image/")) {
          const file = item.getAsFile();
          if (file) {
            imageFiles.push(file);
          }
        }
      }

      if (imageFiles.length === 0) return;

      e.preventDefault();
      e.stopPropagation();

      for (const file of imageFiles) {
        await processAndAddFile(
          file,
          `clipboard-proof-${Date.now()}-${Math.floor(Math.random() * 1000)}.png`
        );
      }
    };

    window.addEventListener("paste", handleWindowPaste);
    return () => window.removeEventListener("paste", handleWindowPaste);
  }, [isEditingStats]);

  const handleRemoveProofAttachment = (idToRemove: string, e?: React.MouseEvent) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    const toRemove = proofAttachments.find((p) => p.id === idToRemove);
    if (toRemove?.storagePath) {
      fetch("/api/member/stats/proof", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: toRemove.storagePath })
      }).catch((err) => console.warn("[Proof] Failed to delete removed attachment:", err));
    }

    setProofAttachments((prev) => {
      const next = prev.filter((p) => p.id !== idToRemove);
      if (next.length === 0) {
        setProofPreviewUrl(null);
        setSelectedProofFile(null);
        setSelectedProofIndex(0);
      } else {
        const newIdx = Math.min(selectedProofIndex, next.length - 1);
        setSelectedProofIndex(newIdx);
        setProofPreviewUrl(next[newIdx].previewUrl);
        setSelectedProofFile(next[newIdx].file || null);
      }
      return next;
    });

    setOcrConflicts((prev) => {
      const next: typeof prev = {};
      for (const [k, confs] of Object.entries(prev)) {
        const filtered = confs.filter((c) => c.sourceId !== idToRemove);
        if (filtered.length > 1) {
          next[k] = filtered;
        }
      }
      return next;
    });
  };

  const handleScanSingleAttachment = async (attachmentId: string) => {
    if (!assertWritable()) return;
    const attachment = proofAttachments.find((p) => p.id === attachmentId);
    if (!attachment) return;

    const currentGen = ++scanGenerationRef.current;
    setIsScanningScreenshot(true);
    setScanNotice(null);
    startScanProgress(false);

    setProofAttachments((prev) =>
      prev.map((p) => (p.id === attachmentId ? { ...p, isScanning: true } : p))
    );

    try {
      const scanPayload: Record<string, any> = {
        knownClass: currentMember?.mainClass
      };
      if (attachment.storagePath) {
        scanPayload.storagePath = attachment.storagePath;
      } else {
        scanPayload.image = attachment.previewUrl;
      }

      const res = await fetch("/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(scanPayload)
      });

      if (currentGen !== scanGenerationRef.current) return;

      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Could not detect combat stats from screenshot.");
      }

      const detected = (data.stats || {}) as Record<string, any>;
      const detectedCount = Object.entries(detected).filter(([_, val]) => 
        val !== null && val !== undefined && val !== "" && val !== 0 && val !== "0"
      ).length;
      stopScanProgress(detectedCount);
      const newlyScannedKeys = new Set<string>();

      // Check for conflicts against previously scanned attachments
      const newConflicts = { ...ocrConflicts };
      for (const [key, val] of Object.entries(detected)) {
        if (val === undefined || val === null || val === "" || val === 0 || val === "0") continue;
        for (const other of proofAttachments) {
          if (other.id === attachmentId || !other.scanned || !other.detectedStats) continue;
          const otherVal = other.detectedStats[key];
          if (
            otherVal !== undefined &&
            otherVal !== null &&
            otherVal !== "" &&
            otherVal !== 0 &&
            otherVal !== "0" &&
            otherVal !== val
          ) {
            newConflicts[key] = [
              { sourceId: other.id, sourceName: other.name, value: otherVal },
              { sourceId: attachment.id, sourceName: attachment.name, value: val }
            ];
          }
        }
      }
      setOcrConflicts(newConflicts);

      // Synchronously pre-compute merged stats delta, counting scanned vs manual attributes
      const nextStatsDelta: Record<string, any> = {};
      let preservedManualCount = 0;

      for (const [key, val] of Object.entries(detected)) {
        if (manuallyModifiedFieldsRef.current.has(key)) {
          preservedManualCount++;
          continue; // Preserve manual user correction
        }
        // Unknown or omitted stats from OCR (null/undefined) must never overwrite existing or manual values
        if (val === undefined || val === null || val === "" || val === "unknown") {
          continue;
        }
        nextStatsDelta[key] = val;
        newlyScannedKeys.add(key);
      }

      setEditedStats((prev) => ({ ...prev, ...nextStatsDelta }));

      setScannedFields((prev) => {
        const next = new Set(prev);
        newlyScannedKeys.forEach((k) => next.add(k));
        return next;
      });

      setProofAttachments((prev) =>
        prev.map((p) =>
          p.id === attachmentId
            ? { ...p, scanned: true, isScanning: false, detectedStats: detected }
            : p
        )
      );

      setIsFormDirty(true);
      safeTrackActivity("PORTAL_PROOF_SCANNED", user.ign, { fieldCount: newlyScannedKeys.size });

      if (data.isRefineScreen) {
        setScanNotice({
          type: "warning",
          text: data.tipMessage || "Wrong screen: Refine Anvil (+12) detected. Equipment enhancements are on the Enhance or Inventory tab. Previous enhancements were kept."
        });
      } else if (newlyScannedKeys.size > 0) {
        const manualNote = preservedManualCount > 0 ? ` (${preservedManualCount} manual edit${preservedManualCount > 1 ? "s" : ""} preserved)` : "";
        setScanNotice({
          type: "success",
          text: `Successfully detected ${newlyScannedKeys.size} attributes from "${attachment.name}".${manualNote}`
        });
      } else if (preservedManualCount > 0) {
        setScanNotice({
          type: "warning",
          text: `Attributes were detected from "${attachment.name}", but all ${preservedManualCount} matching fields currently have manual edits preserved.`
        });
      } else {
        setScanNotice({
          type: "warning",
          text: `No numeric attributes were detected from "${attachment.name}". Please verify the screenshot is clear.`
        });
      }
    } catch (err: any) {
      stopScanProgress();
      if (currentGen === scanGenerationRef.current) {
        const isConfigError = /not configured|misconfigured|quota/i.test(err?.message || "");
        setScanNotice({
          type: isConfigError ? "warning" : "error",
          text: err.message || "Could not scan image."
        });
        setProofAttachments((prev) =>
          prev.map((p) => (p.id === attachmentId ? { ...p, isScanning: false, error: err.message } : p))
        );
      }
    } finally {
      if (currentGen === scanGenerationRef.current) {
        setIsScanningScreenshot(false);
      }
    }
  };

  const handleScanAllAttachments = async () => {
    if (!assertWritable()) return;
    if (proofAttachments.length === 0) {
      setScanNotice({ type: "error", text: "Please add at least one screenshot first." });
      return;
    }

    setIsScanningAllScreenshots(true);
    setIsScanningScreenshot(true);
    setScanNotice(null);
    startScanProgress(true, proofAttachments.length);

    const newlyScannedKeys = new Set<string>();

    try {
      const images: string[] = [];
      const storagePaths: string[] = [];

      for (const att of proofAttachments) {
        if (att.storagePath) {
          storagePaths.push(att.storagePath);
        } else if (att.previewUrl) {
          images.push(att.previewUrl);
        }
      }

      const scanPayload: Record<string, any> = {
        knownClass: currentMember?.mainClass
      };
      if (storagePaths.length > 0) {
        scanPayload.storagePaths = storagePaths;
      }
      if (images.length > 0) {
        scanPayload.images = images;
      }

      const res = await fetch("/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(scanPayload)
      });

      const data = await res.json();
      if (!res.ok || !data.success || !data.stats) {
        throw new Error(data.error || "Failed to scan screenshots. Please verify images or enter stats manually.");
      }

      const detected = (data.stats || {}) as Record<string, any>;
      const detectedCount = Object.entries(detected).filter(([_, val]) => 
        val !== null && val !== undefined && val !== "" && val !== 0 && val !== "0"
      ).length;
      stopScanProgress(detectedCount);

      // Synchronously pre-compute merged stats delta from batch scan
      const nextStatsDelta: Record<string, any> = {};
      let preservedManualCount = 0;

      for (const [key, val] of Object.entries(detected)) {
        if (manuallyModifiedFieldsRef.current.has(key)) {
          preservedManualCount++;
          continue; // Preserve manual user correction
        }
        // Unknown or omitted stats from OCR (null/undefined) must never overwrite existing or manual values
        if (val === undefined || val === null || val === "" || val === "unknown") {
          continue;
        }
        nextStatsDelta[key] = val;
        newlyScannedKeys.add(key);
      }

      setEditedStats((prev) => ({ ...prev, ...nextStatsDelta }));

      setScannedFields((prev) => {
        const next = new Set(prev);
        newlyScannedKeys.forEach((k) => next.add(k));
        return next;
      });

      setProofAttachments((prev) =>
        prev.map((p) => ({
          ...p,
          scanned: true,
          isScanning: false,
          detectedStats: detected
        }))
      );

      setIsFormDirty(true);
      if (newlyScannedKeys.size > 0) {
        const manualNote = preservedManualCount > 0 ? ` (${preservedManualCount} manual edit${preservedManualCount > 1 ? "s" : ""} preserved)` : "";
        setScanNotice({
          type: "success",
          text: `Batch scan complete: detected ${newlyScannedKeys.size} attributes across ${proofAttachments.length} screenshot${proofAttachments.length > 1 ? "s" : ""} in 1 single pass!${manualNote}`
        });
      } else if (preservedManualCount > 0) {
        setScanNotice({
          type: "warning",
          text: `Batch scan detected attributes, but all ${preservedManualCount} matching fields currently have manual edits preserved.`
        });
      } else {
        setScanNotice({
          type: "warning",
          text: `No numeric attributes could be detected across the ${proofAttachments.length} screenshots. Please verify images are clear.`
        });
      }
      safeTrackActivity("PORTAL_PROOF_BATCH_SCANNED", user.ign, {
        count: proofAttachments.length,
        fieldsCount: newlyScannedKeys.size
      });
    } catch (err: any) {
      stopScanProgress();
      setScanNotice({
        type: "error",
        text: err.message || "Failed to scan screenshots."
      });
    } finally {
      setIsScanningAllScreenshots(false);
      setIsScanningScreenshot(false);
    }
  };

  const handleSubmitAuctionRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assertWritable()) return;
    const cleanItem = requestItemName.trim();
    if (!cleanItem) {
      setRequestModalFeedback({ type: "error", text: "Please enter or select an item name." });
      return;
    }
    setIsSubmittingRequest(true);
    setRequestModalFeedback(null);
    try {
      const res = await fetch("/api/member/auction/request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          category: requestCategory,
          itemName: cleanItem,
          quantity: requestQty
        })
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "Failed to submit auction request");
      }
      setRequestItemName("");
      setRequestQty(1);
      setIsRequestModalOpen(false);
      setAuctionFeedback({
        type: "success",
        text: data.message || `Auction request for ${cleanItem} registered!`
      });
      safeTrackActivity("PORTAL_AUCTION_REQUEST", cleanItem, { category: requestCategory, qty: requestQty });
      await fetchMemberAuction();
      setTimeout(() => setAuctionFeedback(null), 5000);
    } catch (err: any) {
      setRequestModalFeedback({ type: "error", text: err?.message || "Failed to submit request" });
    } finally {
      setIsSubmittingRequest(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#050811] text-slate-100">
      {/* Admin Impersonation Notice Bar */}
      {isReadOnlyPreview ? (
        <div className="flex items-center justify-between border-b border-amber-500/40 bg-[#1c1206] px-6 py-2.5 text-xs text-amber-200 sticky top-0 z-50 shadow-md">
          <div className="flex items-center gap-2.5">
            <ShieldAlert className="h-4 w-4 text-amber-400 shrink-0" />
            <span>
              <strong className="text-amber-300 uppercase tracking-wider">ADMIN PREVIEW MODE (READ-ONLY)</strong> — Viewing member portal as <strong>{user.ign}</strong>. Mutation actions and write endpoints are strictly disabled to prevent modifying officer state.
            </span>
          </div>
          {onBackToAdmin && (
            <button
              onClick={onBackToAdmin}
              className="border border-amber-500/50 bg-amber-500/20 px-3 py-1 font-semibold text-amber-100 hover:bg-amber-500/30 rounded cursor-pointer transition active:scale-95 shrink-0"
            >
              Return to Guild Portal
            </button>
          )}
        </div>
      ) : null}

      {/* Top Header */}
      <header className="border-b border-slate-800 bg-[#080d1a] px-3 py-2.5 sm:px-6 sm:py-4">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-2">
          <div className="flex items-center gap-2 sm:gap-3 min-w-0">
            <button
              type="button"
              onClick={() => {
                if (onBackToAdmin) {
                  onBackToAdmin();
                } else {
                  setSelectedSubTab("deployment");
                }
              }}
              title={onBackToAdmin ? "Return to Admin Dashboard" : "Go to Portal Home"}
              className="flex items-center justify-center h-8 w-8 sm:h-10 sm:w-10 shrink-0 select-none cursor-pointer hover:opacity-90 transition focus:outline-none"
            >
              <img
                src="/lunaris-logo-transparent.png"
                alt="LUNARIS Crest"
                className="h-8 w-8 sm:h-10 sm:w-10 object-contain drop-shadow-[0_0_10px_rgba(234,179,8,0.35)]"
              />
            </button>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 sm:gap-2 font-mono text-[10px] sm:text-[11px] font-semibold uppercase tracking-wider text-slate-400 truncate">
                <button
                  type="button"
                  onClick={() => {
                    if (onBackToAdmin) {
                      onBackToAdmin();
                    } else {
                      setSelectedSubTab("deployment");
                    }
                  }}
                  title={onBackToAdmin ? "Return to Admin Dashboard" : "Go to Portal Home"}
                  className="hover:text-white transition cursor-pointer focus:outline-none font-mono font-semibold uppercase tracking-wider"
                >
                  LUNARIS
                </button>
                <span>/</span>
                <span className="text-amber-300 font-bold truncate">MEMBER PORTAL</span>
              </div>
              <h1 className="text-sm sm:text-base font-bold text-white flex items-center gap-1.5 sm:gap-2 flex-wrap">
                <span className={cx("truncate", currentMember?.mainClass && classNameTextStyles[currentMember.mainClass] ? classNameTextStyles[currentMember.mainClass] : "text-white")}>
                  {currentMember?.ign || user?.ign || "Member"}
                </span>
                {currentMember?.mainClass ? (
                  <span className={cx("inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] sm:text-xs font-semibold ring-1 whitespace-nowrap", classStyles[currentMember.mainClass] || "bg-slate-800 text-slate-200")}>
                    <ClassIcon className={currentMember.mainClass} size="w-3 h-3 sm:w-3.5 sm:h-3.5" />
                    <span>{resolveMemberBuild(currentMember)}</span>
                  </span>
                ) : (
                  <span className="border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] sm:text-xs font-normal text-slate-300 whitespace-nowrap">
                    Member
                  </span>
                )}
                {currentMember?.previousIgns && currentMember.previousIgns.length > 0 && (
                  <span className="text-[10px] sm:text-[11px] font-mono font-normal text-slate-400 truncate">
                    (formerly: {currentMember.previousIgns[currentMember.previousIgns.length - 1]})
                  </span>
                )}
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-3 shrink-0">
            <ThemeToggle />
            <div className="hidden text-right text-xs sm:block">
              <div className="font-semibold text-slate-300">{user.discordName || `@${user.username}`}</div>
              <div className="text-[10px] text-slate-500">Verified Guild Member</div>
            </div>
            <button
              onClick={onSignOut}
              className="inline-flex items-center gap-1.5 border border-slate-700 bg-slate-900 px-2.5 sm:px-3 py-1.5 text-[11px] sm:text-xs text-slate-300 hover:border-slate-600 hover:text-white rounded whitespace-nowrap cursor-pointer"
              title="Sign out of your session"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Sign Out</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Content Area */}
      <main className="mx-auto max-w-6xl px-2.5 py-4 sm:px-4 sm:py-8">
        {/* Navigation Tabs */}
        <div className="mb-4 sm:mb-6 grid grid-cols-5 gap-1 md:flex md:flex-wrap md:gap-0 md:border-b border-slate-800 text-[11px] sm:text-xs font-semibold font-heading tracking-wide">
          <button
            onClick={() => setSelectedSubTab("deployment")}
            className={`px-1.5 py-2 md:px-5 md:py-3 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer ${
              selectedSubTab === "deployment"
                ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                : "border-slate-800 bg-[#090e1c] md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <span className="md:hidden">War</span>
            <span className="hidden md:inline">War Deployment</span>
          </button>
          <button
            onClick={() => setSelectedSubTab("stats")}
            className={`px-1.5 py-2 md:px-5 md:py-3 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer ${
              selectedSubTab === "stats"
                ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                : "border-slate-800 bg-[#090e1c] md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <span className="md:hidden">Stats</span>
            <span className="hidden md:inline">Character Stats & Benchmarks</span>
          </button>
          <button
            onClick={() => setSelectedSubTab("auction")}
            className={`px-1.5 py-2 md:px-5 md:py-3 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer ${
              selectedSubTab === "auction"
                ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                : "border-slate-800 bg-[#090e1c] md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <span className="md:hidden">Bids ({memberActiveBids.length})</span>
            <span className="hidden md:inline">My Bids ({memberActiveBids.length})</span>
          </button>
          <button
            onClick={() => setSelectedSubTab("cz")}
            className={`px-1.5 py-2 md:px-5 md:py-3 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer ${
              selectedSubTab === "cz"
                ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                : "border-slate-800 bg-[#090e1c] md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <span className="md:hidden">CZ</span>
            <span className="hidden md:inline">Calamity Zone</span>
          </button>
          <button
            onClick={() => setSelectedSubTab("settings")}
            className={`px-1.5 py-2 md:px-5 md:py-3 text-center transition-colors whitespace-nowrap rounded border md:rounded-none md:rounded-t md:border-0 md:border-b-2 cursor-pointer ${
              selectedSubTab === "settings"
                ? "border-amber-400 text-amber-300 font-bold bg-amber-500/15 md:bg-amber-500/10"
                : "border-slate-800 bg-[#090e1c] md:bg-transparent md:border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <span className="md:hidden">Settings</span>
            <span className="hidden md:inline">Account & Character Settings</span>
          </button>
        </div>

        {/* Feedback Alert */}
        {statSuccessMsg ? (
          <div className="mb-4 sm:mb-6 flex items-center gap-2 border border-emerald-500/40 bg-emerald-950/20 p-2.5 sm:p-3 text-xs text-emerald-300 rounded">
            <CheckCircle className="h-4 w-4 shrink-0" />
            <span>{statSuccessMsg}</span>
          </div>
        ) : null}

        {/* Tab: Calamity Zone Queue */}
        {selectedSubTab === "cz" && <CalamityZoneView embedded currentUser={user} />}

        {/* Tab 1: War Deployment Status */}
        {selectedSubTab === "deployment" && (
          <div className="space-y-4 sm:space-y-6">
            <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-6 rounded-lg">
              <div className="flex flex-col justify-between gap-3 sm:gap-4 border-b border-slate-800/80 pb-3.5 sm:pb-5 md:flex-row md:items-center">
                <div>
                  <div className="text-[10px] sm:text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    Active Assignment · {warMode === "WOE" ? "Siege / WoE" : "Guild League"}
                  </div>
                  <h2 className="mt-1 text-lg sm:text-2xl font-bold tracking-tight text-white flex items-center gap-2 sm:gap-3 flex-wrap">
                    <span>
                      {(isLoadingRoster || (isLoadingMemberData && !currentMember)) && deploymentInfo.teammates.length === 0
                        ? currentMember?.mainTeamAssignment || user?.mainTeamAssignment || "Loading assignment..."
                        : deploymentInfo.squadName}
                    </span>
                    {deploymentInfo.tacticalGroupName ? (
                      <span className="rounded bg-amber-500/20 border border-amber-400/40 px-2 py-0.5 text-[11px] sm:text-xs font-bold text-amber-300">
                        {deploymentInfo.tacticalGroupName}
                      </span>
                    ) : null}
                  </h2>
                  <div className="mt-1 text-xs text-amber-300/90 font-medium">
                    {(isLoadingRoster || (isLoadingMemberData && !currentMember)) && deploymentInfo.teammates.length === 0
                      ? "Syncing active party lineup..."
                      : `${deploymentInfo.lane ? `${deploymentInfo.lane} · ` : ""}${deploymentInfo.partyName}`}
                  </div>
                </div>

                {/* Attendance Status & On-Demand Leave of Absence Modal Trigger */}
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setIsAbsenceModalOpen(true);
                      void fetchMemberLoas();
                      safeTrackActivity("PORTAL_LOA_MODAL_OPEN", "Absence Request", { memberIgn: user.ign });
                      if (absenceDates.length === 0 && upcomingEvents.length > 0) {
                        setAbsenceDates([upcomingEvents[0].date]);
                      }
                    }}
                    className={`border px-3 py-1.5 text-xs font-semibold rounded transition flex items-center gap-1.5 cursor-pointer ${
                      rsvpStatus === "Excused" || rsvpStatus === "Undecided" || activeLoas.length > 0
                        ? "border-amber-500/60 bg-amber-500/20 text-amber-300 shadow-[0_0_12px_rgba(245,158,11,0.2)]"
                        : "border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-600 hover:text-white"
                    }`}
                  >
                    <Calendar className="w-3.5 h-3.5 text-amber-400 shrink-0" />
                    <span>Attendance & Leave of Absence</span>
                  </button>
                </div>
              </div>

              {/* Squadmates Table */}
              <div className="mt-4 sm:mt-6">
                <div className="mb-2.5 sm:mb-3 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                    Party members ({deploymentInfo.teammates.length})
                  </h3>
                  {/* PROMINENT RAID LEADER DISPLAY - JUST RAID LEADER */}
                  <div className="flex items-center gap-1.5 sm:gap-2 rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] sm:text-xs text-amber-200">
                    <Crown className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                    <span className="font-semibold text-slate-300">Raid Leader:</span>
                    {deploymentInfo.raidLeaderMember ? (
                      <span className="font-bold text-amber-300 flex items-center gap-1">
                        <ClassIcon className={deploymentInfo.raidLeaderMember.mainClass} size="w-3.5 h-3.5" />
                        <span className={classNameTextStyles[deploymentInfo.raidLeaderMember.mainClass] || "text-amber-300"}>
                          {deploymentInfo.raidLeaderMember.ign}
                        </span>
                      </span>
                    ) : (
                      <span className="text-slate-400 italic">
                        {isLoadingRoster ? "Loading..." : "Awaiting Officer Assignment"}
                      </span>
                    )}
                  </div>
                </div>

                {deploymentInfo.teammates.length === 0 ? (
                  isLoadingRoster || (isLoadingMemberData && !currentMember) ? (
                    <div className="border border-slate-800/60 bg-[#060a14] p-4 sm:p-6 text-center text-xs text-slate-400 rounded flex items-center justify-center gap-2">
                      <RefreshCw className="w-3.5 h-3.5 animate-spin text-amber-400" />
                      <span>Loading your active party assignment...</span>
                    </div>
                  ) : (
                    <div className="border border-slate-800/60 bg-[#060a14] p-4 sm:p-6 text-center text-xs text-slate-400 rounded">
                      You are currently unassigned to an active party slot. Please check with raid officers on Discord.
                    </div>
                  )
                ) : (
                  <div className="grid gap-2 sm:gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                    {deploymentInfo.teammates.map((mate, i) => {
                      const isMe = (mate?.ign || "").toLowerCase().trim() === (user?.ign || "").toLowerCase().trim();
                      return (
                        <div
                          key={i}
                          className={`rounded border p-2.5 sm:p-3 transition ${
                            isMe
                              ? "border-amber-400/60 bg-amber-500/10 shadow-[0_0_15px_rgba(245,158,11,0.12)]"
                              : "border-slate-800 bg-[#060a14] hover:border-slate-700"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2 text-xs">
                            <div className="flex items-center gap-1.5 min-w-0 truncate">
                              <ClassIcon className={mate.className} size="w-4 h-4" />
                              {deploymentInfo.raidLeaderMember?.ign &&
                              mate?.ign &&
                              mate.ign.toLowerCase().trim() === deploymentInfo.raidLeaderMember.ign.toLowerCase().trim() ? (
                                <Crown className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                              ) : null}
                              <span className={cx("font-bold truncate", classNameTextStyles[mate.className] || "text-white")}>
                                {mate.ign} {isMe ? "(You)" : ""}
                              </span>
                            </div>
                            {mate.buildType ? (
                              <span
                                title={mate.buildType}
                                className={cx(
                                  "shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 max-w-[100px] truncate",
                                  classStyles[mate.className]
                                )}
                              >
                                <span className="truncate">{mate.buildType}</span>
                              </span>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* Tab 2: Character Stats & Benchmarks */}
        {selectedSubTab === "stats" && (
          <div className="space-y-4 sm:space-y-6">
            <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-6 rounded-lg">
              <div className="flex flex-col justify-between gap-3 border-b border-slate-800/80 pb-3 sm:pb-4 sm:flex-row sm:items-center">
                <div>
                  <h2 className="text-base sm:text-lg font-bold text-white">Character stats and targets</h2>
                  <p className="text-xs text-slate-400">
                    Your saved stats compared with guild targets for {currentMember?.mainClass || "your class"}.
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  {canEditStats ? (
                    <button
                      onClick={() => {
                        setIsEditingStats(true);
                        manuallyModifiedFieldsRef.current.clear();
                        safeTrackActivity("PORTAL_STAT_EDIT_START", user.ign);
                      }}
                      className="inline-flex items-center gap-1.5 border border-amber-400/80 bg-gradient-to-r from-amber-500 to-amber-600 px-3.5 py-1.5 sm:px-4 sm:py-2 text-xs font-bold uppercase tracking-wider text-slate-950 hover:from-amber-400 hover:to-amber-500 rounded transition shadow-md shadow-amber-950/20 cursor-pointer"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                      <span>{isPreview ? "Edit Member Stats" : "Update Stats & Build"}</span>
                    </button>
                  ) : null}
                </div>
              </div>

              {/* 1. Full 25-Metric Character Profile Showcase */}
              <div className="mt-4 sm:mt-6">
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-2.5 sm:gap-4">
                  {/* Card 1: Core Combat Profile */}
                  <div className="rounded border border-slate-800/80 bg-[#060a14] p-3 sm:p-4 flex flex-col justify-between">
                    <div>
                      <div className="flex items-center justify-between border-b border-slate-800 pb-2 mb-2.5">
                        <div className="flex items-center gap-2">
                          <Zap className="h-3.5 w-3.5 text-amber-400" />
                          <span className="text-xs font-bold text-amber-200 uppercase tracking-wider">Core Combat</span>
                        </div>
                        <span className="text-[10px] text-slate-500 font-mono">Primary</span>
                      </div>
                      <div className="space-y-1.5 sm:space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-400">Gear Rating</span>
                          <span className="font-mono font-bold text-amber-300 text-xs sm:text-sm">{memberProfileStats.fmtNum(memberProfileStats.raw.gearRating)}</span>
                        </div>
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-400">Max HP</span>
                          <span className="font-mono font-bold text-white text-xs sm:text-sm">{memberProfileStats.fmtNum(memberProfileStats.raw.hp)}</span>
                        </div>
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-400">Base ATK / MATK</span>
                          <span className="font-mono font-semibold text-slate-200">
                            {memberProfileStats.fmtNum(memberProfileStats.raw.patk)} <span className="text-slate-600">/</span> {memberProfileStats.fmtNum(memberProfileStats.raw.matk)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-400">P.DEF / M.DEF</span>
                          <span className="font-mono font-semibold text-slate-200">
                            {memberProfileStats.fmtNum(memberProfileStats.raw.defense)} <span className="text-slate-600">/</span> {memberProfileStats.fmtNum(memberProfileStats.raw.magicDefense)}
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Card 2: Damage Multipliers (Offense) */}
                  <div className="rounded border border-slate-800/80 bg-[#060a14] p-3 sm:p-4 flex flex-col justify-between">
                    <div>
                      <div className="flex items-center justify-between border-b border-slate-800 pb-2 mb-2.5">
                        <div className="flex items-center gap-2">
                          <Swords className="h-3.5 w-3.5 text-rose-400" />
                          <span className="text-xs font-bold text-rose-200 uppercase tracking-wider">Multipliers</span>
                        </div>
                        {Number(memberProfileStats.raw.aggressive || 0) > 0 ? (
                          <span className="bg-rose-500/15 border border-rose-500/40 text-rose-300 px-1.5 py-0.5 rounded text-[10px] font-bold font-mono">
                            A {memberProfileStats.raw.aggressive}
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500 font-mono">Offense</span>
                        )}
                      </div>
                      <div className="space-y-1.5 sm:space-y-2 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">P.DMG / M.DMG Bonus</span>
                          <span className="font-mono font-semibold text-rose-300">
                            {memberProfileStats.fmtPct(memberProfileStats.raw.physicalDamageBonus)} <span className="text-slate-600">/</span> {memberProfileStats.fmtPct(memberProfileStats.raw.magicDamageBonus)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">P.ATK% / M.ATK%</span>
                          <span className="font-mono font-semibold text-slate-200">
                            {memberProfileStats.fmtPct(memberProfileStats.raw.physicalAttackPercent)} <span className="text-slate-600">/</span> {memberProfileStats.fmtPct(memberProfileStats.raw.magicAttackPercent)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Demi-Human DMG</span>
                          <span className="font-mono font-semibold text-rose-300">{memberProfileStats.fmtPct(memberProfileStats.raw.demiHumanDamage)}</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Medium DMG</span>
                          <span className="font-mono font-semibold text-slate-200">{memberProfileStats.fmtPct(memberProfileStats.raw.mediumDamage)}</span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Card 3: Reductions & Resilience (Defense) */}
                  <div className="rounded border border-slate-800/80 bg-[#060a14] p-3 sm:p-4 flex flex-col justify-between">
                    <div>
                      <div className="flex items-center justify-between border-b border-slate-800 pb-2 mb-2.5">
                        <div className="flex items-center gap-2">
                          <Shield className="h-3.5 w-3.5 text-sky-400" />
                          <span className="text-xs font-bold text-sky-200 uppercase tracking-wider">Reductions</span>
                        </div>
                        {Number(memberProfileStats.raw.defensive || 0) > 0 ? (
                          <span className="bg-sky-500/15 border border-sky-500/40 text-sky-300 px-1.5 py-0.5 rounded text-[10px] font-bold font-mono">
                            D {memberProfileStats.raw.defensive}
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500 font-mono">Defense</span>
                        )}
                      </div>
                      <div className="space-y-1.5 sm:space-y-2 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">P.DMG / M.DMG Red</span>
                          <span className="font-mono font-semibold text-sky-300">
                            {memberProfileStats.fmtPct(memberProfileStats.raw.physicalDamageReduction)} <span className="text-slate-600">/</span> {memberProfileStats.fmtPct(memberProfileStats.raw.magicDamageReduction)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Demi-Human / Med Red</span>
                          <span className="font-mono font-semibold text-slate-200">
                            {memberProfileStats.fmtPct(memberProfileStats.raw.demiHumanReduction)} <span className="text-slate-600">/</span> {memberProfileStats.fmtPct(memberProfileStats.raw.mediumReduction)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Druid Red</span>
                          <span className="font-mono font-semibold text-sky-300">{memberProfileStats.fmtPct(memberProfileStats.raw.dmgRedDruid)}</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Merch / Mage Red</span>
                          <span className="font-mono font-semibold text-slate-400">
                            {memberProfileStats.fmtPct(memberProfileStats.raw.dmgRedMerch)} <span className="text-slate-600">/</span> {memberProfileStats.fmtPct(memberProfileStats.raw.dmgRedMage)}
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Card 4: Equipment & Build Showcase */}
                  <div className="rounded border border-slate-800/80 bg-[#060a14] p-3 sm:p-4 flex flex-col justify-between">
                    <div>
                      <div className="flex items-center justify-between border-b border-slate-800 pb-2 mb-2.5">
                        <div className="flex items-center gap-2">
                          <Layers className="h-3.5 w-3.5 text-emerald-400" />
                          <span className="text-xs font-bold text-emerald-200 uppercase tracking-wider">Gear & Build</span>
                        </div>
                        <span className="text-[10px] text-slate-400 font-medium">{currentMember?.buildType || "Standard"}</span>
                      </div>
                      <div className="space-y-1.5 sm:space-y-2 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Weapons</span>
                          <span className="font-mono text-emerald-300">
                            Main Lv. {memberProfileStats.mainWeaponEnhancement ?? "—"} <span className="text-slate-600">•</span> Off Lv. {memberProfileStats.offhandEnhancement ?? "—"}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Accessories</span>
                          <span className="font-mono text-emerald-300">
                            R Lv. {memberProfileStats.rightAccEnhancement ?? "—"} <span className="text-slate-600">•</span> L Lv. {memberProfileStats.leftAccEnhancement ?? "—"}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Armor Set</span>
                          <span className="font-mono text-slate-300 text-[11px]">
                            Lv. {memberProfileStats.armorBodyEnhancement ?? "—"} / Lv. {memberProfileStats.garmentEnhancement ?? "—"} / Lv. {memberProfileStats.shoesEnhancement ?? "—"}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 pt-1">
                          {(
                            [
                              {
                                field: "hasUltimate" as const,
                                label: "Ultimate",
                                active: Boolean(currentMember?.hasUltimate),
                                activeClass: "border-amber-500/50 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                              },
                              {
                                field: "hasHydra" as const,
                                label: "Hydra",
                                active: Boolean(currentMember?.hasHydra),
                                activeClass: "border-emerald-500/50 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                              },
                              {
                                field: "hasSkelWorker" as const,
                                label: "Skel Worker",
                                active: Boolean(currentMember?.hasSkelWorker),
                                activeClass: "border-emerald-500/50 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                              }
                            ] as const
                          ).map(({ field, label, active, activeClass }) =>
                            canEditStats ? (
                              <button
                                key={field}
                                type="button"
                                aria-pressed={active}
                                disabled={togglingCapability !== null}
                                onClick={() => void handleQuickToggleCapability(field)}
                                title={`Click to toggle ${label} (${active ? "Owned / Ready" : "None"})`}
                                className={cx(
                                  "inline-flex items-center gap-1 border px-1.5 py-0.5 text-[9px] font-semibold rounded uppercase tracking-wider transition cursor-pointer disabled:opacity-60 disabled:cursor-wait",
                                  active
                                    ? activeClass
                                    : "border-slate-700 bg-slate-900/60 text-slate-400 hover:border-slate-500 hover:text-slate-200"
                                )}
                              >
                                <span>
                                  {togglingCapability === field
                                    ? `${label} ...`
                                    : `${label} ${active ? "✓" : "✗"}`}
                                </span>
                              </button>
                            ) : (
                              <span
                                key={field}
                                className={cx(
                                  "border px-1.5 py-0.5 text-[9px] font-semibold rounded uppercase tracking-wider",
                                  active
                                    ? activeClass
                                    : "border-slate-800 bg-slate-900/60 text-slate-500"
                                )}
                              >
                                {label} {active ? "✓" : "✗"}
                              </span>
                            )
                          )}
                        </div>
                        {quickToggleError ? (
                          <p className="text-[10px] text-rose-400 pt-0.5">{quickToggleError}</p>
                        ) : null}
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* 2. Guild Benchmark Target Audit */}
              <div className="mt-5 sm:mt-8 pt-3.5 sm:pt-4 border-t border-slate-800/80">
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1.5 pb-2">
                  <div>
                    <h3 className="text-sm font-bold text-white flex flex-wrap items-center gap-2">
                      <span>Guild stat targets</span>
                      <span className="text-[10px] font-normal px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-300 font-sans">
                        {currentMember?.mainClass} Standards
                      </span>
                    </h3>
                    <p className="text-[11px] text-slate-400 mt-0.5">
                      Official guild benchmark targets and minimum threshold comparison for raid readiness.
                    </p>
                  </div>
                </div>

                {/* Mobile Compact Benchmark Rows (md:hidden) */}
                <div className="mt-2.5 space-y-2 md:hidden">
                  {classBenchmark?.requirements && classBenchmark.requirements.length > 0 ? (
                    classBenchmark.requirements.map((req) => {
                      const rawVal = currentMember?.stats?.[req.key];
                      const isMissing = rawVal === null || rawVal === undefined || (rawVal as any) === "";
                      const actualVal = isMissing ? null : Number(rawVal);
                      const targetVal = Number(req.recommended || req.min || 0);
                      const isPct =
                        req.key.toLowerCase().includes("percent") ||
                        req.key.toLowerCase().includes("bonus") ||
                        req.key.toLowerCase().includes("reduction") ||
                        req.key.toLowerCase().includes("dmg");

                      const fmtBenchmarkVal = (val: number | null) => {
                        if (val === null) return "—";
                        return isPct ? `${val.toFixed(val % 1 === 0 ? 0 : 2)}%` : val.toLocaleString();
                      };

                      const delta = actualVal !== null ? actualVal - targetVal : null;
                      const isPassed = actualVal !== null ? actualVal >= targetVal : false;

                      return (
                        <div
                          key={req.key}
                          className="flex items-center justify-between gap-2 rounded border border-slate-800/80 bg-[#060a14] px-3 py-2 text-xs"
                        >
                          <div className="min-w-0">
                            <div className="font-medium text-slate-100 truncate">{req.label}</div>
                            <div className="text-[11px] font-mono text-slate-400">
                              <span className="font-semibold text-white">
                                {isMissing ? "Not recorded" : fmtBenchmarkVal(actualVal)}
                              </span>
                              <span className="text-slate-500"> / {fmtBenchmarkVal(targetVal)}</span>
                              {delta !== null && (
                                <span className={`ml-1.5 ${delta >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                  ({delta >= 0 ? `+${fmtBenchmarkVal(delta)}` : fmtBenchmarkVal(delta)})
                                </span>
                              )}
                            </div>
                          </div>
                          <div className="shrink-0">
                            {isMissing ? (
                              <span className="border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[10px] font-semibold text-slate-400 rounded whitespace-nowrap">
                                UNRECORDED
                              </span>
                            ) : (
                              <span
                                className={`border px-2 py-0.5 text-[10px] font-semibold rounded whitespace-nowrap ${
                                  isPassed
                                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                                    : "border-rose-500/40 bg-rose-500/10 text-rose-300"
                                }`}
                              >
                                {isPassed ? "PASSED" : "PENDING"}
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })
                  ) : (
                    <div className="rounded border border-slate-800/80 bg-[#060a14] px-4 py-5 text-center text-xs text-slate-500">
                      No class benchmark configuration found for {currentMember?.mainClass}.
                    </div>
                  )}
                </div>

                {/* Desktop Stats Table (hidden md:block) */}
                <div className="hidden md:block mt-3 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                    <tr>
                      <th className="px-4 py-2.5">Stat</th>
                      <th className="px-4 py-2.5">My Current Value</th>
                      <th className="px-4 py-2.5">Guild Target</th>
                      <th className="px-4 py-2.5">Difference</th>
                      <th className="px-4 py-2.5 text-right">Readiness</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 font-mono text-slate-300">
                    {classBenchmark?.requirements && classBenchmark.requirements.length > 0 ? (
                      classBenchmark.requirements.map((req) => {
                        const rawVal = currentMember?.stats?.[req.key];
                        const isMissing = rawVal === null || rawVal === undefined || (rawVal as any) === "";
                        const actualVal = isMissing ? null : Number(rawVal);
                        const targetVal = Number(req.recommended || req.min || 0);
                        const isPct = req.key.toLowerCase().includes("percent") ||
                                      req.key.toLowerCase().includes("bonus") ||
                                      req.key.toLowerCase().includes("reduction") ||
                                      req.key.toLowerCase().includes("dmg");

                        const fmtBenchmarkVal = (val: number | null) => {
                          if (val === null) return "—";
                          return isPct ? `${val.toFixed(val % 1 === 0 ? 0 : 2)}%` : val.toLocaleString();
                        };

                        const delta = actualVal !== null ? actualVal - targetVal : null;
                        const isPassed = actualVal !== null ? actualVal >= targetVal : false;

                        return (
                          <tr key={req.key} className="hover:bg-slate-900/40">
                            <td className="px-4 py-3 font-sans font-medium text-slate-100">
                              {req.label}
                            </td>
                            <td className="px-4 py-3 font-semibold text-white">
                              {isMissing ? (
                                <span className="text-slate-500 italic text-[11px]">Not recorded</span>
                              ) : (
                                fmtBenchmarkVal(actualVal)
                              )}
                            </td>
                            <td className="px-4 py-3 text-slate-400">
                              {fmtBenchmarkVal(targetVal)}
                            </td>
                            <td className="px-4 py-3">
                              {delta !== null ? (
                                <span className={delta >= 0 ? "text-emerald-400" : "text-rose-400"}>
                                  {delta >= 0 ? `+${fmtBenchmarkVal(delta)}` : fmtBenchmarkVal(delta)}
                                </span>
                              ) : (
                                <span className="text-slate-600">—</span>
                              )}
                            </td>
                            <td className="px-4 py-3 text-right">
                              {isMissing ? (
                                <span className="border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[10px] font-semibold text-slate-400 rounded">
                                  UNRECORDED
                                </span>
                              ) : (
                                <span
                                  className={`border px-2 py-0.5 text-[10px] font-semibold rounded ${
                                    isPassed
                                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                                      : "border-rose-500/40 bg-rose-500/10 text-rose-300"
                                  }`}
                                >
                                  {isPassed ? "PASSED" : "PENDING"}
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    ) : (
                      <tr>
                        <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                          No class benchmark configuration found for {currentMember?.mainClass}.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

        {/* Tab 3: My Bids */}
        {selectedSubTab === "auction" && (
          <div className="space-y-4 sm:space-y-6">
            {/* Active Bids */}
            <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-6 rounded-lg">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-b border-slate-800/80 pb-3 sm:pb-4">
                <div>
                  <h2 className="text-base sm:text-lg font-bold text-white font-heading">My Active Auction Requests</h2>
                  <p className="text-xs text-slate-400 font-sans">
                    Queue positions for your pending loot requests.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setRequestModalFeedback(null);
                    setIsRequestModalOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 border border-amber-500/50 bg-amber-500/10 hover:bg-amber-500/20 px-3.5 py-1.5 text-xs font-semibold text-amber-300 transition-colors shadow-sm self-start sm:self-auto rounded"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Request Auction Item</span>
                </button>
              </div>

              {auctionFeedback && (
                <div
                  className={`mt-4 border px-4 py-2.5 text-xs flex items-center justify-between ${
                    auctionFeedback.type === "success"
                      ? "border-emerald-500/40 bg-emerald-950/30 text-emerald-300"
                      : "border-rose-500/40 bg-rose-950/30 text-rose-300"
                  }`}
                >
                  <span>{auctionFeedback.text}</span>
                  <button
                    onClick={() => setAuctionFeedback(null)}
                    className="text-slate-400 hover:text-white ml-2"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              )}

              {isLoadingAuction ? (
                <div className="py-8 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
                  <RefreshCw className="w-4 h-4 animate-spin text-amber-400" />
                  <span>Loading auction requests...</span>
                </div>
              ) : auctionError ? (
                <div className="py-6 border border-rose-500/30 bg-rose-950/20 p-4 rounded text-center text-xs space-y-2 text-rose-300">
                  <p>{auctionError}</p>
                  <button
                    type="button"
                    onClick={fetchMemberAuction}
                    className="border border-rose-500/50 bg-rose-900/40 px-3 py-1 text-xs text-rose-200 hover:bg-rose-900/60 rounded transition"
                  >
                    Retry
                  </button>
                </div>
              ) : memberActiveBids.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-400 space-y-3">
                  <p>You have no pending auction requests.</p>
                  <button
                    type="button"
                    onClick={() => {
                      setRequestModalFeedback(null);
                      setIsRequestModalOpen(true);
                    }}
                    className="inline-flex items-center gap-1.5 border border-amber-500/50 bg-amber-500/10 hover:bg-amber-500/20 px-3.5 py-1.5 text-xs font-semibold text-amber-300 transition-colors rounded"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>Submit Your First Auction Request</span>
                  </button>
                </div>
              ) : (
                <>
                  {/* Mobile Compact Active Bids List (md:hidden) */}
                  <div className="mt-3 space-y-2 md:hidden">
                    {memberActiveBids.map((bid, i) => (
                      <div
                        key={i}
                        className="rounded border border-slate-800/80 bg-[#060a14] px-3 py-2.5 text-xs space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-white truncate">{bid.itemName}</span>
                          <span
                            className={`shrink-0 border px-1.5 py-0.5 text-[10px] font-mono font-semibold rounded whitespace-nowrap ${
                              bid.rank === 1
                                ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
                                : "border-slate-700 bg-slate-800 text-slate-400"
                            }`}
                          >
                            #{bid.rank} in Line
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-[11px] text-slate-400">
                            {bid.category} • {bid.qty} unit{bid.qty === 1 ? "" : "s"}
                          </span>
                          <div className="flex items-center gap-1.5">
                            {canAward && (
                              <button
                                type="button"
                                onClick={() => handleAwardBid(bid)}
                                disabled={awardingRequestId === bid.requestId}
                                className="border border-emerald-500/50 bg-emerald-950/30 px-2 py-0.5 text-[10px] font-medium text-emerald-300 hover:bg-emerald-900/40 disabled:opacity-50 inline-flex items-center gap-1 rounded whitespace-nowrap"
                              >
                                <Gavel className="w-2.5 h-2.5 text-emerald-400" />
                                <span>{awardingRequestId === bid.requestId ? "..." : "Award"}</span>
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => handlePromptCancelBid(bid)}
                              disabled={cancellingRequestId === bid.requestId}
                              className="border border-rose-500/40 bg-rose-950/20 px-2 py-0.5 text-[10px] text-rose-300 hover:bg-rose-950/40 disabled:opacity-50 rounded whitespace-nowrap"
                            >
                              {cancellingRequestId === bid.requestId ? "..." : "Cancel"}
                            </button>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Desktop Active Bids Table (hidden md:block) */}
                  <div className="hidden md:block mt-4 overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                        <tr>
                          <th className="px-4 py-2.5">Item Name</th>
                          <th className="px-4 py-2.5">Category</th>
                          <th className="px-4 py-2.5">Units Requested</th>
                          <th className="px-4 py-2.5">Priority Position</th>
                          <th className="px-4 py-2.5 text-right">Action</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60 font-mono text-slate-300">
                        {memberActiveBids.map((bid, i) => (
                          <tr key={i} className="hover:bg-slate-900/40">
                            <td className="px-4 py-3 font-sans font-semibold text-white">
                              {bid.itemName}
                            </td>
                            <td className="px-4 py-3 text-slate-400">{bid.category}</td>
                            <td className="px-4 py-3">{bid.qty} unit(s)</td>
                            <td className="px-4 py-3">
                              <span
                                className={`border px-2 py-0.5 text-[10px] font-semibold ${
                                  bid.rank === 1
                                    ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
                                    : "border-slate-700 bg-slate-800 text-slate-400"
                                }`}
                              >
                                #{bid.rank} in Line
                              </span>
                            </td>
                            <td className="px-4 py-3 text-right">
                              <div className="flex items-center justify-end gap-2">
                                {canAward && (
                                  <button
                                    type="button"
                                    onClick={() => handleAwardBid(bid)}
                                    disabled={awardingRequestId === bid.requestId}
                                    title="Award and claim this drop directly"
                                    className="border border-emerald-500/50 bg-emerald-950/30 px-2.5 py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-900/40 hover:border-emerald-400 disabled:opacity-50 inline-flex items-center gap-1 transition-colors"
                                  >
                                    <Gavel className="w-3 h-3 text-emerald-400" />
                                    <span>{awardingRequestId === bid.requestId ? "Claiming..." : "Award to Me"}</span>
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => handlePromptCancelBid(bid)}
                                  disabled={cancellingRequestId === bid.requestId}
                                  className="border border-rose-500/40 bg-rose-950/20 px-2.5 py-1 text-[11px] text-rose-300 hover:bg-rose-950/40 disabled:opacity-50 transition-colors"
                                >
                                  {cancellingRequestId === bid.requestId ? "Cancelling..." : "Cancel"}
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>

            {/* Historical Loot Wins */}
            <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-6 rounded-lg">
              <div className="border-b border-slate-800/80 pb-3 sm:pb-4">
                <h3 className="text-sm font-semibold text-white">Loot Won & Awarded</h3>
                <p className="text-xs text-slate-400">
                  Confirmed drops distributed to your character.
                </p>
              </div>

              {isLoadingAuction ? (
                <div className="py-6 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
                  <RefreshCw className="w-4 h-4 animate-spin text-amber-400" />
                  <span>Loading loot awards...</span>
                </div>
              ) : auctionError ? (
                <div className="py-4 text-center text-xs text-rose-400">
                  Unable to load historical awards.
                </div>
              ) : memberPastWins.length === 0 ? (
                <div className="py-6 text-center text-xs text-slate-500">
                  No historical loot awards recorded yet.
                </div>
              ) : (
                <>
                  {/* Mobile Compact Loot Wins List (md:hidden) */}
                  <div className="mt-3 space-y-2 md:hidden">
                    {memberPastWins.map((win, i) => (
                      <div
                        key={i}
                        className="rounded border border-slate-800/80 bg-[#060a14] px-3 py-2.5 text-xs space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-white truncate">{win.itemName}</span>
                          <span className="shrink-0 border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-mono text-emerald-300 rounded whitespace-nowrap">
                            {win.status}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-400">
                          <span>{win.category} • Unit {win.unitLabel}</span>
                          <span className="text-slate-500">{win.timestamp}</span>
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Desktop Loot Wins Table (hidden md:block) */}
                  <div className="hidden md:block mt-4 overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-800 bg-[#060a14] uppercase text-slate-400">
                        <tr>
                          <th className="px-4 py-2">Item</th>
                          <th className="px-4 py-2">Category</th>
                          <th className="px-4 py-2">Unit</th>
                          <th className="px-4 py-2">Status</th>
                          <th className="px-4 py-2 text-right">Award Date</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60 font-mono text-slate-300">
                        {memberPastWins.map((win, i) => (
                          <tr key={i}>
                            <td className="px-4 py-2.5 font-sans font-medium text-white">
                              {win.itemName}
                            </td>
                            <td className="px-4 py-2.5 text-slate-400">{win.category}</td>
                            <td className="px-4 py-2.5">{win.unitLabel}</td>
                            <td className="px-4 py-2.5">
                              <span className="border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10px] text-emerald-300">
                                {win.status}
                              </span>
                            </td>
                            <td className="px-4 py-2.5 text-right text-slate-500">
                              {win.timestamp}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          </div>
        )}

        {/* TAB 4: SETTINGS */}
        {selectedSubTab === "settings" && (
          <div className="space-y-4 sm:space-y-6">
            {/* Row 1: Password & IGN */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">
              {/* Card 1: Security & Password */}
              <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-5 rounded-lg">
                <div className="border-b border-slate-800/80 pb-3">
                  <h3 className="text-sm font-semibold text-white">Security & Password</h3>
                  <p className="text-xs text-slate-400">
                    Change your existing password or set an initial password for credentials login.
                  </p>
                </div>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!assertWritable()) return;
                    setPasswordFeedback(null);
                    if (newPasswordInput.length < 6) {
                      setPasswordFeedback({ type: "error", text: "New password must be at least 6 characters." });
                      return;
                    }
                    if (newPasswordInput !== confirmPasswordInput) {
                      setPasswordFeedback({ type: "error", text: "New passwords do not match." });
                      return;
                    }
                    setIsSavingPassword(true);
                    try {
                      const res = await fetch("/api/member/password", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                          currentPassword: currentPasswordInput || undefined,
                          newPassword: newPasswordInput
                        })
                      });
                      const data = await res.json();
                      if (!res.ok || !data.success) {
                        throw new Error(data.error || "Failed to update password");
                      }
                      setPasswordFeedback({ type: "success", text: data.message });
                      safeTrackActivity("PORTAL_PASSWORD_CHANGED", user.ign);
                      setCurrentPasswordInput("");
                      setNewPasswordInput("");
                      setConfirmPasswordInput("");
                    } catch (err: any) {
                      setPasswordFeedback({ type: "error", text: err.message || "Failed to update password" });
                    } finally {
                      setIsSavingPassword(false);
                    }
                  }}
                  className="mt-4 space-y-3"
                >
                  <input
                    id="portal-password-username"
                    name="username"
                    type="text"
                    autoComplete="username"
                    aria-label="Account username"
                    aria-hidden="true"
                    tabIndex={-1}
                    readOnly
                    value={user.username || user.ign || ""}
                    className="sr-only"
                  />
                  <div>
                    <label htmlFor="portal-current-password" className="block text-xs font-semibold uppercase tracking-wider text-slate-300">Current Password (if set)</label>
                    <input
                      id="portal-current-password"
                      name="currentPassword"
                      type="password"
                      autoComplete="current-password"
                      value={currentPasswordInput}
                      onChange={(e) => setCurrentPasswordInput(e.target.value)}
                      placeholder="Leave blank if logged in via Discord without password"
                      className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-400 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                    />
                  </div>

                  <div>
                    <label htmlFor="portal-new-password" className="block text-xs font-semibold uppercase tracking-wider text-slate-300">New Password</label>
                    <input
                      id="portal-new-password"
                      name="newPassword"
                      type="password"
                      autoComplete="new-password"
                      value={newPasswordInput}
                      onChange={(e) => setNewPasswordInput(e.target.value)}
                      placeholder="At least 6 characters"
                      required
                      className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-400 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                    />
                  </div>

                  <div>
                    <label htmlFor="portal-confirm-password" className="block text-xs font-semibold uppercase tracking-wider text-slate-300">Confirm New Password</label>
                    <input
                      id="portal-confirm-password"
                      name="confirmPassword"
                      type="password"
                      autoComplete="new-password"
                      value={confirmPasswordInput}
                      onChange={(e) => setConfirmPasswordInput(e.target.value)}
                      placeholder="Re-enter new password"
                      required
                      className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-400 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                    />
                  </div>

                  {passwordFeedback && (
                    <div className={`p-2.5 text-xs rounded border ${passwordFeedback.type === "success" ? "border-emerald-500/40 bg-emerald-950/20 text-emerald-300" : "border-rose-500/40 bg-rose-950/20 text-rose-300"}`}>
                      {passwordFeedback.text}
                    </div>
                  )}

                  <div className="pt-2">
                    <button
                      type="submit"
                      disabled={isReadOnlyPreview || isSavingPassword}
                      className="border border-amber-400/80 bg-gradient-to-r from-amber-500 to-amber-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 shadow-[0_0_15px_rgba(245,158,11,0.25)] hover:from-amber-400 hover:to-amber-500 active:scale-95 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed rounded"
                    >
                      {isSavingPassword ? "Updating..." : "Update Password"}
                    </button>
                  </div>
                </form>
              </div>

              {/* Card 2: In-Game Name Self-Service */}
              <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-5 rounded-lg">
                <div className="border-b border-slate-800/80 pb-3">
                  <h3 className="text-sm font-semibold text-white">In-Game Name (IGN)</h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Updates your in-game name across your profile, Discord nickname, and guild roster.
                  </p>
                </div>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!assertWritable()) return;
                    setIgnFeedback(null);
                    if (!newIgnInput.trim() || newIgnInput.trim().length < 2) {
                      setIgnFeedback({ type: "error", text: "IGN must be at least 2 characters." });
                      return;
                    }
                    setIsSavingIgn(true);
                    try {
                      const res = await fetch("/api/member/name", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ newIgn: newIgnInput.trim() })
                      });
                      const data = await res.json();
                      if (!res.ok || !data.success) {
                        throw new Error(data.error || "Failed to update IGN");
                      }
                      const updatedIgn = (data.ign || newIgnInput).trim();
                      setIgnFeedback({ type: "success", text: data.message });
                      onUpdateUser?.({ ign: updatedIgn });
                      if (currentMember) {
                        const updatedMember: Member = {
                          ...currentMember,
                          ign: updatedIgn,
                          previousIgns: data.previousIgns || currentMember.previousIgns
                        };
                        onUpdateMember?.(updatedMember);
                      }
                      setAuctionViewer((prev) =>
                        prev
                          ? {
                              ...prev,
                              ign: updatedIgn,
                              previousIgns: Array.isArray(data.previousIgns)
                                ? data.previousIgns
                                : prev.previousIgns
                            }
                          : prev
                      );
                      void fetchMemberAuction(updatedIgn);
                    } catch (err: any) {
                      setIgnFeedback({ type: "error", text: err.message || "Failed to update IGN" });
                    } finally {
                      setIsSavingIgn(false);
                    }
                  }}
                  className="mt-4 space-y-3"
                >
                  <div>
                    <span className="block text-xs font-semibold uppercase tracking-wider text-slate-300">Current In-Game Name</span>
                    <div className="mt-1.5 font-mono text-sm text-slate-100 bg-slate-950 border border-slate-700 px-3.5 py-2 rounded">
                      {currentMember?.ign || user.ign}
                    </div>
                  </div>

                  <div>
                    <label htmlFor="portal-new-ign" className="block text-xs font-semibold uppercase tracking-wider text-slate-300">New In-Game Name</label>
                    <input
                      id="portal-new-ign"
                      name="newIgn"
                      type="text"
                      autoComplete="off"
                      value={newIgnInput}
                      onChange={(e) => setNewIgnInput(e.target.value)}
                      placeholder="e.g. NewIGN"
                      required
                      className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-400 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                    />
                  </div>

                  {currentMember?.previousIgns && currentMember.previousIgns.length > 0 && (
                    <div className="border border-slate-800 bg-slate-900/50 p-2 text-xs rounded">
                      <span className="text-[10px] uppercase text-slate-400 font-semibold block">Former Names History:</span>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {currentMember.previousIgns.map((prev, idx) => (
                          <span key={idx} className="rounded bg-slate-800 border border-slate-700 px-1.5 py-0.5 font-mono text-[11px] text-slate-300">
                            {prev}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {ignFeedback && (
                    <div className={`p-2.5 text-xs rounded border ${ignFeedback.type === "success" ? "border-emerald-500/40 bg-emerald-950/20 text-emerald-300" : "border-rose-500/40 bg-rose-950/20 text-rose-300"}`}>
                      {ignFeedback.text}
                    </div>
                  )}

                  <div className="pt-2">
                    <button
                      type="submit"
                      disabled={isReadOnlyPreview || isSavingIgn}
                      className="border border-amber-400/80 bg-gradient-to-r from-amber-500 to-amber-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 shadow-[0_0_15px_rgba(245,158,11,0.25)] hover:from-amber-400 hover:to-amber-500 active:scale-95 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed rounded"
                    >
                      {isSavingIgn ? "Updating..." : "Update In-Game Name"}
                    </button>
                  </div>
                </form>
              </div>
            </div>

            {/* Row 2: Character Job Class Respec */}
            <div className="border border-slate-800 bg-[#090e1c] p-3.5 sm:p-5 rounded-lg">
              <div className="border-b border-slate-800/80 pb-3">
                <h3 className="text-sm font-semibold text-white">Change job class</h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Switch active Ragnarok Job Class. Class change requests are reviewed and approved by Guild Officers.
                </p>
              </div>

              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!assertWritable()) return;
                  setJobFeedback(null);
                  if (!jobReasonInput.trim() || jobReasonInput.trim().length < 3) {
                    setJobFeedback({ type: "error", text: "Please provide a valid reason (minimum 3 characters)." });
                    return;
                  }
                  setIsSubmittingJob(true);
                  try {
                    const res = await fetch("/api/member/job-change", {
                      method: "POST",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({
                        requestedClass: requestedClassInput,
                        reason: jobReasonInput.trim()
                      })
                    });
                    const data = await res.json();
                    if (!res.ok || !data.success) {
                      throw new Error(data.error || "Failed to submit class request");
                    }
                    setJobFeedback({ type: "success", text: data.message });
                    safeTrackActivity("PORTAL_JOB_CHANGE_REQUEST", requestedClassInput, { reason: jobReasonInput });
                    if (data.autoApproved && currentMember) {
                      const nextClass = requestedClassInput as ClassName;
                      const updatedMember: Member = {
                        ...currentMember,
                        mainClass: nextClass,
                        buildType: getClassBuildType(nextClass),
                        role: getClassRole(nextClass)
                      };
                      onUpdateMember?.(updatedMember);
                    }
                    setJobReasonInput("");
                  } catch (err: any) {
                    setJobFeedback({ type: "error", text: err.message || "Failed to submit class change" });
                  } finally {
                    setIsSubmittingJob(false);
                  }
                }}
                className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-4"
              >
                <div>
                  <label htmlFor="portal-requested-class" className="block text-xs font-semibold uppercase tracking-wider text-slate-300">Target Ragnarok Job Class</label>
                  <select
                    id="portal-requested-class"
                    name="requestedClass"
                    value={requestedClassInput}
                    onChange={(e) => setRequestedClassInput(e.target.value)}
                    className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                  >
                    {CANONICAL_CLASS_NAMES.map((cls) => (
                      <option key={cls} value={cls} className="bg-[#0b1329] text-slate-200">
                        {cls} {cls === currentMember?.mainClass ? "(Current)" : ""}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label htmlFor="portal-job-change-reason" className="block text-xs font-semibold uppercase tracking-wider text-slate-300">Reason for Change</label>
                  <input
                    id="portal-job-change-reason"
                    name="jobChangeReason"
                    type="text"
                    autoComplete="off"
                    value={jobReasonInput}
                    onChange={(e) => setJobReasonInput(e.target.value)}
                    placeholder="e.g. Switching main class for GvG/WoE team composition..."
                    required
                    className="mt-1.5 w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-400 focus:border-amber-400 focus:ring-1 focus:ring-amber-400/50 rounded transition"
                  />
                </div>

                {jobFeedback && (
                  <div className={`col-span-full p-2.5 text-xs rounded border ${jobFeedback.type === "success" ? "border-emerald-500/40 bg-emerald-950/20 text-emerald-300" : "border-rose-500/40 bg-rose-950/20 text-rose-300"}`}>
                    {jobFeedback.text}
                  </div>
                )}

                <div className="col-span-full pt-1">
                  <button
                    type="submit"
                    disabled={isReadOnlyPreview || isSubmittingJob}
                    className="border border-amber-400/80 bg-gradient-to-r from-amber-500 to-amber-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 shadow-[0_0_15px_rgba(245,158,11,0.25)] hover:from-amber-400 hover:to-amber-500 active:scale-95 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed rounded"
                  >
                    {isSubmittingJob ? "Submitting..." : "Submit Job Change"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        )}
      </main>

      {/* Modals with Strict Outside-Click Lockout */}

      {/* 1. Edit Stats & Build Modal (Comprehensive 25-Metric Suite with Batch Screenshot OCR) */}
      <PortalModal
        isOpen={isEditingStats}
        onClose={handleCloseEditStats}
        title="Update Character Stats & Build"
        subtitle={`Review stats and build for ${currentMember?.mainClass || "character"}`}
        icon={<Pencil className="w-5 h-5 text-amber-400" />}
        maxWidth="xl"
      >
        <form onSubmit={handleSaveStats} className="space-y-4">
          {/* Draft Restoration Banner */}
          {isDraftRestored && (
            <div
              data-testid="restored-draft-banner"
              className="p-2.5 rounded bg-amber-950/40 border border-amber-500/40 text-amber-200 text-xs flex items-center justify-between gap-2"
            >
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-amber-400 shrink-0" />
                <span>Unsaved local draft restored from your browser.</span>
              </div>
              <button
                type="button"
                data-testid="discard-draft-button"
                onClick={handleDiscardDraft}
                className="px-2.5 py-1 text-[11px] font-semibold rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 transition cursor-pointer"
              >
                Discard Draft
              </button>
            </div>
          )}

          {/* Multi-Screenshot Dropzone & Management */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setIsDraggingOverDropzone(true);
            }}
            onDragEnter={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setIsDraggingOverDropzone(true);
            }}
            onDragLeave={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setIsDraggingOverDropzone(false);
            }}
            onDrop={handleDropProofFiles}
            className={cx(
              "border-2 border-dashed rounded p-4 text-center transition-colors relative bg-[#060a14]",
              isDraggingOverDropzone
                ? "border-amber-400 bg-amber-950/20"
                : "border-slate-700 hover:border-amber-500/60"
            )}
          >
            <input
              type="file"
              id="stat-proof-file-input"
              name="statProofFiles"
              aria-label="Upload character stat screenshot evidence"
              accept="image/png,image/jpeg,image/webp"
              multiple
              onChange={handleProofFilesSelect}
              className="hidden"
            />

            {proofAttachments.length === 0 && !proofPreviewUrl ? (
              <label htmlFor="stat-proof-file-input" className="cursor-pointer block py-4">
                <ImageIcon className="mx-auto h-9 w-9 text-slate-500 mb-2" />
                <p className="text-xs font-semibold text-slate-200">
                  Drop screenshots here, or click to browse multiple files
                </p>
                <p className="text-[11px] text-amber-400/90 font-medium mt-1">
                  💡 Tip: You can also press <kbd className="px-1 py-0.5 bg-slate-800 border border-slate-700 rounded text-[10px]">Ctrl+V</kbd> / <kbd className="px-1 py-0.5 bg-slate-800 border border-slate-700 rounded text-[10px]">Cmd+V</kbd> repeatedly to paste screenshots
                </p>
                <p className="text-[10px] text-slate-500 mt-1">
                  Supports PNG, JPG, or WEBP up to 10MB each
                </p>
              </label>
            ) : (
              <div className="space-y-3">
                {/* Active Image Preview */}
                {proofAttachments[selectedProofIndex] ? (
                  <div className="space-y-2">
                    <div className="relative max-h-52 mx-auto inline-block overflow-hidden rounded border border-slate-700 shadow-lg">
                      <img
                        src={proofAttachments[selectedProofIndex].previewUrl}
                        alt={proofAttachments[selectedProofIndex].name}
                        className="max-h-52 mx-auto rounded object-contain block"
                      />

                      {/* Active Real-Time Scanner Laser & HUD Overlay */}
                      {(isScanningScreenshot || isScanningAllScreenshots || proofAttachments[selectedProofIndex].isScanning) && (
                        <div className="absolute inset-0 pointer-events-none z-10 flex flex-col justify-between p-2 bg-cyan-950/20">
                          {/* Corner Reticles */}
                          <div className="flex justify-between w-full">
                            <div className="w-3.5 h-3.5 border-t-2 border-l-2 border-cyan-400" />
                            <div className="w-3.5 h-3.5 border-t-2 border-r-2 border-cyan-400" />
                          </div>

                          {/* Center Target Badge & Ticker */}
                          <div className="text-center">
                            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-slate-950/90 border border-cyan-500/60 text-[10px] font-mono text-cyan-300 font-bold uppercase tracking-widest shadow-xl animate-pulse">
                              <Sparkles className="w-3 h-3 text-cyan-400 animate-spin" />
                              Scanning {scanProgress}%
                            </span>
                          </div>

                          <div className="flex justify-between w-full">
                            <div className="w-3.5 h-3.5 border-b-2 border-l-2 border-cyan-400" />
                            <div className="w-3.5 h-3.5 border-b-2 border-r-2 border-cyan-400" />
                          </div>

                          {/* Animated Laser Beam */}
                          <div className="animate-scan-laser h-1 bg-gradient-to-r from-transparent via-cyan-400 to-transparent shadow-[0_0_16px_#22d3ee]" />
                        </div>
                      )}

                      {proofAttachments[selectedProofIndex].scanned && !isScanningScreenshot && !isScanningAllScreenshots && (
                        <span className="absolute top-2 right-2 inline-flex items-center gap-1 text-[9px] font-mono font-bold text-cyan-300 bg-cyan-950/90 border border-cyan-500/50 px-2 py-0.5 rounded shadow">
                          <CheckCircle className="w-3 h-3 text-cyan-400" />
                          Scanned
                        </span>
                      )}
                    </div>

                    {/* Progress Bar & Telemetry Status */}
                    {(isScanningScreenshot || isScanningAllScreenshots || scanProgress > 0) && (
                      <div className="w-full max-w-md mx-auto space-y-1.5 pt-1">
                        <div className="flex items-center justify-between text-[11px] font-mono">
                          <span className={cx(
                            "font-semibold flex items-center gap-1.5 truncate max-w-[80%]",
                            scanProgress === 100 ? "text-emerald-400" : "text-cyan-300"
                          )}>
                            {scanProgress === 100 ? (
                              <CheckCircle className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                            ) : (
                              <RefreshCw className="w-3.5 h-3.5 animate-spin text-cyan-400 shrink-0" />
                            )}
                            <span className="truncate">{scanStageText || "Scanning screenshot..."}</span>
                          </span>
                          <span className={cx(
                            "font-bold shrink-0",
                            scanProgress === 100 ? "text-emerald-400" : "text-cyan-300"
                          )}>
                            {scanProgress}%
                          </span>
                        </div>
                        <div className="h-2 w-full bg-slate-900 border border-slate-700/80 rounded-full overflow-hidden p-0.5">
                          <div
                            className={cx(
                              "h-full rounded-full transition-all duration-200 shadow-sm",
                              scanProgress === 100
                                ? "bg-gradient-to-r from-emerald-500 to-teal-400 shadow-[0_0_8px_rgba(16,185,129,0.5)]"
                                : "bg-gradient-to-r from-cyan-500 to-blue-500 shadow-[0_0_8px_rgba(6,182,212,0.5)]"
                            )}
                            style={{ width: `${scanProgress}%` }}
                          />
                        </div>
                      </div>
                    )}

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800 text-left">
                      <div className="min-w-0">
                        <p className="text-xs text-amber-300 font-semibold truncate max-w-xs">
                          {proofAttachments[selectedProofIndex].name} ({(proofAttachments[selectedProofIndex].size / 1024).toFixed(1)} KB)
                        </p>
                        <p className="text-[10px] text-slate-400">
                          Screenshot {selectedProofIndex + 1} of {proofAttachments.length}
                        </p>
                      </div>

                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            void handleScanSingleAttachment(proofAttachments[selectedProofIndex].id);
                          }}
                          disabled={isScanningScreenshot || isScanningAllScreenshots}
                          className="inline-flex items-center gap-1.5 border border-cyan-500/60 bg-cyan-950/40 px-2.5 py-1 text-xs font-semibold text-cyan-300 hover:bg-cyan-900/50 hover:border-cyan-400 rounded transition disabled:opacity-50 cursor-pointer shadow-sm"
                        >
                          {proofAttachments[selectedProofIndex].isScanning ? (
                            <>
                              <RefreshCw className="w-3.5 h-3.5 animate-spin text-cyan-400" />
                              <span>Scanning...</span>
                            </>
                          ) : (
                            <>
                              <Sparkles className="w-3.5 h-3.5 text-cyan-400" />
                              <span>Scan This Image</span>
                            </>
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={(e) => handleRemoveProofAttachment(proofAttachments[selectedProofIndex].id, e)}
                          className="p-1 text-slate-400 hover:text-rose-400 rounded hover:bg-rose-950/30 transition cursor-pointer"
                          title="Remove this screenshot"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                  </div>
                ) : null}

                {/* Thumbnail strip & Batch Actions */}
                <div className="pt-2 border-t border-slate-800/80">
                  <div className="flex items-center justify-between gap-2 mb-2">
                    <span className="text-[11px] font-bold text-slate-300 uppercase tracking-wider">
                      Attached Screenshots ({proofAttachments.length})
                    </span>
                    <div className="flex items-center gap-2">
                      <label
                        htmlFor="stat-proof-file-input"
                        className="cursor-pointer inline-flex items-center gap-1 text-[11px] font-semibold text-amber-400 hover:text-amber-300 transition"
                      >
                        <Plus className="w-3 h-3" />
                        Add Images
                      </label>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          void handleScanAllAttachments();
                        }}
                        disabled={isScanningAllScreenshots || isScanningScreenshot}
                        className="inline-flex items-center gap-1 border border-cyan-500/60 bg-cyan-950/40 px-2 py-0.5 text-[11px] font-semibold text-cyan-300 hover:bg-cyan-900/50 rounded transition disabled:opacity-50 cursor-pointer"
                      >
                        {isScanningAllScreenshots ? (
                          <>
                            <RefreshCw className="w-3 h-3 animate-spin text-cyan-400" />
                            <span>Scanning All...</span>
                          </>
                        ) : (
                          <>
                            <Sparkles className="w-3 h-3 text-cyan-400" />
                            <span>Scan All Screenshots</span>
                          </>
                        )}
                      </button>
                    </div>
                  </div>

                  {/* Thumbnail Row */}
                  <div className="flex items-center gap-2 overflow-x-auto pb-1 no-scrollbar">
                    {proofAttachments.map((att, idx) => (
                      <div
                        key={att.id}
                        onClick={() => setSelectedProofIndex(idx)}
                        className={cx(
                          "relative w-16 h-16 shrink-0 rounded border cursor-pointer overflow-hidden transition-all group",
                          selectedProofIndex === idx
                            ? "border-amber-400 ring-2 ring-amber-400/40"
                            : "border-slate-700 hover:border-slate-500 opacity-70 hover:opacity-100"
                        )}
                      >
                        <img
                          src={att.previewUrl}
                          alt={att.name}
                          className="w-full h-full object-cover"
                        />
                        {att.scanned && (
                          <span className="absolute bottom-0 right-0 p-0.5 bg-cyan-950/90 text-cyan-400 rounded-tl">
                            <CheckCircle className="w-3 h-3" />
                          </span>
                        )}
                        <button
                          type="button"
                          onClick={(e) => handleRemoveProofAttachment(att.id, e)}
                          className="absolute top-0 right-0 p-0.5 bg-black/80 text-slate-400 hover:text-rose-400 rounded-bl opacity-0 group-hover:opacity-100 transition-opacity"
                          title="Remove image"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </div>
                    ))}

                    <label
                      htmlFor="stat-proof-file-input"
                      className="w-16 h-16 shrink-0 rounded border border-dashed border-slate-700 hover:border-amber-500/60 flex flex-col items-center justify-center cursor-pointer text-slate-500 hover:text-amber-400 transition"
                      title="Add more screenshots or paste with Ctrl+V"
                    >
                      <Plus className="w-4 h-4 mb-0.5" />
                      <span className="text-[9px] font-semibold">Add</span>
                    </label>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* OCR Conflict Resolution Panel */}
          {Object.keys(ocrConflicts).length > 0 && (
            <div className="p-3 rounded border border-amber-500/50 bg-amber-950/30 text-amber-200 text-xs space-y-2">
              <div className="flex items-center gap-2 font-semibold text-amber-300">
                <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
                <span>OCR Conflicts Detected Across Screenshots</span>
              </div>
              <p className="text-[11px] text-slate-300">
                Multiple screenshots detected different values for the fields below. Click a value to select it:
              </p>
              <div className="space-y-1.5 pt-1">
                {Object.entries(ocrConflicts).map(([fieldKey, candidates]) => (
                  <div
                    key={fieldKey}
                    className="p-2 bg-slate-900/90 rounded border border-slate-700/80 flex flex-wrap items-center justify-between gap-2"
                  >
                    <div className="font-mono text-xs font-bold text-white capitalize">
                      {fieldKey.replace(/([A-Z])/g, " $1")}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {candidates.map((cand, cIdx) => (
                        <button
                          key={cIdx}
                          type="button"
                          onClick={() => {
                            setEditedStats((prev) => ({ ...prev, [fieldKey]: cand.value }));
                            setIsFormDirty(true);
                            setOcrConflicts((prev) => {
                              const next = { ...prev };
                              delete next[fieldKey];
                              return next;
                            });
                          }}
                          className="px-2 py-1 text-[11px] font-mono font-semibold rounded bg-amber-500/20 hover:bg-amber-500/40 text-amber-300 border border-amber-500/50 transition cursor-pointer"
                        >
                          Use {cand.value} <span className="text-[10px] text-slate-400 font-sans">({cand.sourceName.slice(0, 15)})</span>
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {scanNotice && (
            <div
              className={cx(
                "p-3 rounded text-xs flex items-center gap-2",
                scanNotice.type === "success" && "bg-cyan-950/40 border border-cyan-500/50 text-cyan-200",
                scanNotice.type === "warning" && "bg-amber-950/40 border border-amber-500/50 text-amber-200",
                scanNotice.type === "error" && "bg-rose-950/40 border border-rose-500/50 text-rose-200"
              )}
            >
              {scanNotice.type === "success" && <CheckCircle className="w-4 h-4 shrink-0 text-cyan-400" />}
              {scanNotice.type === "warning" && <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400" />}
              {scanNotice.type === "error" && <AlertTriangle className="w-4 h-4 shrink-0 text-rose-400" />}
              <span>{scanNotice.text}</span>
            </div>
          )}

          <StatMetricTabs
            editedStats={editedStats}
            setEditedStats={setEditedStats}
            editedBuildType={editedBuildType}
            setEditedBuildType={(val) => {
              setIsFormDirty(true);
              setEditedBuildType(val);
            }}
            editedHasUltimate={editedHasUltimate}
            setEditedHasUltimate={(val) => {
              setIsFormDirty(true);
              setEditedHasUltimate(val);
            }}
            editedHasHydra={editedHasHydra}
            setEditedHasHydra={(val) => {
              setIsFormDirty(true);
              setEditedHasHydra(val);
            }}
            editedHasSkelWorker={editedHasSkelWorker}
            setEditedHasSkelWorker={(val) => {
              setIsFormDirty(true);
              setEditedHasSkelWorker(val);
            }}
            editedCensusResponse={editedCensusResponse}
            setEditedCensusResponse={(val) => {
              setIsFormDirty(true);
              setEditedCensusResponse(val);
            }}
            memberClass={currentMember?.mainClass}
            activeTab={modalActiveTab}
            setActiveTab={setModalActiveTab}
            scannedFields={scannedFields}
            onFieldChange={(key) => {
              setIsFormDirty(true);
              manuallyModifiedFieldsRef.current.add(key);
            }}
          />

          {statSaveError ? (
            <div className="flex items-center gap-2 border border-rose-500/40 bg-rose-950/20 p-2.5 text-xs text-rose-300 rounded">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
              <span>{statSaveError}</span>
            </div>
          ) : null}

          <div className="flex justify-end gap-2 pt-4 border-t border-slate-800">
            <button
              type="button"
              onClick={handleCloseEditStats}
              disabled={isSavingStats || isScanningScreenshot || isScanningAllScreenshots}
              className="border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 rounded transition cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSavingStats || isScanningScreenshot || isScanningAllScreenshots}
              className="border border-emerald-400/80 bg-gradient-to-r from-emerald-500 to-emerald-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 hover:from-emerald-400 hover:to-emerald-500 rounded transition disabled:opacity-50 cursor-pointer shadow-lg shadow-emerald-950/30"
            >
              {isSavingStats ? "Saving..." : "Save Character Stats & Build"}
            </button>
          </div>
        </form>
      </PortalModal>

      {/* 3. Leave of Absence (LOA) Request Modal */}
      <PortalModal
        isOpen={isAbsenceModalOpen}
        onClose={() => setIsAbsenceModalOpen(false)}
        title="Attendance & Leave of Absence"
        subtitle="Members are Confirmed by default. Tell officers when you cannot attend."
        icon={<Calendar className="w-5 h-5 text-amber-400" />}
        maxWidth="lg"
      >
        <form onSubmit={handleSaveAbsence} className="space-y-4">
          <div>
            <div className="flex items-center justify-between mb-2">
              <span className="block text-xs font-semibold text-slate-300 uppercase tracking-wider">
                Upcoming War / Raid Events
              </span>
              {isLoadingLoas && (
                <span className="text-[10px] font-mono text-slate-400">
                  Loading attendance...
                </span>
              )}
            </div>
            <div className="space-y-1.5 max-h-52 overflow-y-auto pr-1">
              {upcomingEvents.length === 0 ? (
                <div className="rounded border border-slate-800 bg-slate-950/60 p-4 text-center text-xs text-slate-500">
                  No upcoming war or raid events scheduled.
                </div>
              ) : (
                upcomingEvents.map((ev) => {
                  const isChecked = absenceDates.includes(ev.date);
                  const existingLoa = activeLoas.find(
                    (l) => String(l.target_date).slice(0, 10) === ev.date
                  );
                  const loaStatusUpper = String(existingLoa?.status_type || existingLoa?.status || "").toUpperCase();
                  const statusBadge = existingLoa
                    ? loaStatusUpper === "LATE"
                      ? { label: "Late / Habol", cls: "border-sky-500/40 bg-sky-500/15 text-sky-300" }
                      : loaStatusUpper === "UNDECIDED" || loaStatusUpper === "UNAVAILABLE"
                        ? { label: "50/50 Undecided", cls: "border-violet-500/40 bg-violet-500/15 text-violet-300" }
                        : loaStatusUpper === "INCOMPLETE"
                          ? { label: "Incomplete", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" }
                          : { label: "Excused (LOA)", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" }
                    : { label: "Confirmed", cls: "border-emerald-500/30 bg-emerald-500/15 text-emerald-300" };
                  return (
                    <label
                      key={ev.date}
                      htmlFor={`portal-absence-date-${ev.date}`}
                      className={cx(
                        "flex items-center justify-between gap-2 p-2.5 rounded border text-xs cursor-pointer transition-colors",
                        isChecked
                          ? "border-amber-500/60 bg-amber-500/15 text-white"
                          : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                      )}
                    >
                      <div className="flex items-start gap-2.5 min-w-0">
                        <input
                          id={`portal-absence-date-${ev.date}`}
                          name={`portalAbsenceDate_${ev.date}`}
                          type="checkbox"
                          checked={isChecked}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setAbsenceDates((prev) => [...prev, ev.date]);
                              const nextDates = [...absenceDates, ev.date];
                              const selectedEvents = upcomingEvents.filter((u) => nextDates.includes(u.date));
                              const uniqueEvents = Array.from(new Set(selectedEvents.map((u) => u.eventName)));
                              setAbsenceEventName(uniqueEvents.length === 1 ? uniqueEvents[0] : "ALL");
                            } else {
                              const nextDates = absenceDates.filter((d) => d !== ev.date);
                              setAbsenceDates(nextDates);
                              const selectedEvents = upcomingEvents.filter((u) => nextDates.includes(u.date));
                              const uniqueEvents = Array.from(new Set(selectedEvents.map((u) => u.eventName)));
                              setAbsenceEventName(uniqueEvents.length === 1 ? uniqueEvents[0] : (uniqueEvents.length > 1 ? "ALL" : "Guild League"));
                            }
                          }}
                          className="mt-0.5 rounded border-slate-700 text-amber-500 focus:ring-amber-500"
                        />
                        <div className="min-w-0">
                          <div className="truncate">{ev.label}</div>
                          {existingLoa?.reason && (
                            <div className="text-[10px] text-amber-300/80 truncate mt-0.5">
                              Reason: {existingLoa.reason}
                            </div>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className={cx("text-[10px] font-semibold px-2 py-0.5 rounded border", statusBadge.cls)}>
                          {statusBadge.label}
                        </span>
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                          {ev.eventName}
                        </span>
                      </div>
                    </label>
                  );
                })
              )}
            </div>
          </div>

          <div>
            <span className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
              Availability Status
            </span>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
              {[
                { id: "EXCUSED", label: "Excused (Absent)", desc: "Full absence" },
                { id: "UNDECIDED", label: "50/50 Undecided", desc: "Tentative" },
                { id: "LATE", label: "Late / Habol", desc: "Mid-event arrival" },
                { id: "INCOMPLETE", label: "Incomplete", desc: "Early out" },
                { id: "CANCEL", label: "Present / Restore", desc: "Cancel leave" }
              ].map((st) => (
                <button
                  key={st.id}
                  type="button"
                  onClick={() => setAbsenceStatus(st.id as any)}
                  className={cx(
                    "p-2.5 rounded border text-left transition-all",
                    absenceStatus === st.id
                      ? "border-amber-500 bg-amber-500/15 text-amber-200 shadow-sm"
                      : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                  )}
                >
                  <div className="text-xs font-bold">{st.label}</div>
                  <div className="text-[10px] text-slate-500 mt-0.5">{st.desc}</div>
                </button>
              ))}
            </div>
          </div>

          <div>
            <label htmlFor="portal-absence-reason" className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5">
              Reason / Remarks (For Raid Leaders)
            </label>
            <textarea
              id="portal-absence-reason"
              name="portalAbsenceReason"
              value={absenceReason}
              onChange={(e) => setAbsenceReason(e.target.value)}
              placeholder="e.g. Overtime at work, Out of town with family, Arriving ~20m late..."
              rows={2}
              className="w-full border border-slate-700 bg-slate-950 p-2.5 text-xs text-white placeholder-slate-500 focus:border-amber-500 focus:outline-none rounded font-sans"
            />
          </div>

          {absenceFeedback && (
            <div
              className={cx(
                "p-3 rounded text-xs flex items-center gap-2",
                absenceFeedback.type === "success"
                  ? "bg-emerald-950/30 border border-emerald-500/40 text-emerald-300"
                  : "bg-rose-950/30 border border-rose-500/40 text-rose-300"
              )}
            >
              {absenceFeedback.type === "success" ? (
                <CheckCircle className="w-4 h-4 shrink-0 text-emerald-400" />
              ) : (
                <AlertTriangle className="w-4 h-4 shrink-0 text-rose-400" />
              )}
              <span>{absenceFeedback.text}</span>
            </div>
          )}

          <div className="flex justify-end gap-2 pt-4 border-t border-slate-800">
            <button
              type="button"
              onClick={() => setIsAbsenceModalOpen(false)}
              disabled={isSubmittingAbsence}
              className="border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 rounded transition"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isReadOnlyPreview || isSubmittingAbsence || absenceDates.length === 0}
              className="border border-amber-500/80 bg-gradient-to-r from-amber-500 to-amber-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 hover:from-amber-400 hover:to-amber-500 rounded transition flex items-center gap-1.5 disabled:opacity-50 shadow-lg shadow-amber-950/30"
            >
              {isSubmittingAbsence ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  <span>Filing Notice...</span>
                </>
              ) : (
                <>
                  <Calendar className="w-3.5 h-3.5" />
                  <span>Submit Absence Notice</span>
                </>
              )}
            </button>
          </div>
        </form>
      </PortalModal>

      {/* 4. Auction Request Modal */}
      <PortalModal
        isOpen={isRequestModalOpen}
        onClose={() => setIsRequestModalOpen(false)}
        title="Request Guild Auction Drop"
        subtitle="Register in the guild auction queue for event loot drops"
        icon={<Gavel className="w-5 h-5 text-amber-400" />}
        maxWidth="lg"
      >
        <form onSubmit={handleSubmitAuctionRequest} className="space-y-4">
          <div>
            <span className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
              Item Category
            </span>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              {(["Card", "Gear", "Relic", "Chest", "Material"] as const).map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => {
                    setRequestCategory(cat);
                    setRequestItemName("");
                  }}
                  className={cx(
                    "py-2 px-3 text-xs font-semibold border transition-all text-center rounded",
                    requestCategory === cat
                      ? "border-amber-500 bg-amber-500/15 text-amber-300 shadow-sm"
                      : "border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                  )}
                >
                  {cat}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label htmlFor="portal-auction-item-name" className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
              Item Name
            </label>
            <input
              id="portal-auction-item-name"
              name="portalAuctionItemName"
              type="text"
              autoComplete="off"
              list="canonical-auction-catalog-options"
              value={requestItemName}
              onChange={(e) => setRequestItemName(e.target.value)}
              placeholder={`Search or select ${requestCategory} name...`}
              required
              className="w-full border border-slate-700 bg-slate-950 px-3.5 py-2 text-xs text-white placeholder-slate-500 focus:border-amber-500 focus:outline-none focus:ring-1 focus:ring-amber-500 font-sans rounded"
            />
            <datalist id="canonical-auction-catalog-options">
              {CANONICAL_AUCTION_CATALOG[requestCategory].map((item) => (
                <option key={item} value={item} />
              ))}
            </datalist>

            <div className="mt-2.5">
              <div className="text-[11px] text-slate-400 mb-1.5 flex items-center justify-between">
                <span>Canonical Guild {requestCategory} Catalog:</span>
                <span className="text-slate-500 text-[10px]">Click to auto-fill</span>
              </div>
              <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto pr-1">
                {CANONICAL_AUCTION_CATALOG[requestCategory].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => setRequestItemName(preset)}
                    className={cx(
                      "px-2 py-0.5 text-[11px] border transition-colors rounded",
                      requestItemName === preset
                        ? "border-amber-500/70 bg-amber-500/20 text-amber-200 font-medium"
                        : "border-slate-800 bg-slate-900/80 text-slate-400 hover:border-slate-700 hover:text-slate-300"
                    )}
                  >
                    {preset}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div>
            <span className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-2">
              Units Needed (Max 5)
            </span>
            <div className="flex items-center gap-3">
              <div className="flex items-center border border-slate-700 bg-slate-950 rounded overflow-hidden">
                <button
                  type="button"
                  onClick={() => setRequestQty((q) => Math.max(1, q - 1))}
                  disabled={requestQty <= 1 || isSubmittingRequest}
                  className="px-3 py-1.5 text-xs text-slate-400 hover:text-white disabled:opacity-30 border-r border-slate-800"
                >
                  -
                </button>
                <span className="px-4 py-1.5 text-xs font-mono font-bold text-amber-300">
                  {requestQty}
                </span>
                <button
                  type="button"
                  onClick={() => setRequestQty((q) => Math.min(5, q + 1))}
                  disabled={requestQty >= 5 || isSubmittingRequest}
                  className="px-3 py-1.5 text-xs text-slate-400 hover:text-white disabled:opacity-30 border-l border-slate-800"
                >
                  +
                </button>
              </div>
              <span className="text-[11px] text-slate-500">
                {requestQty === 1 ? "1 unit registered in queue" : `${requestQty} sequential queue tickets`}
              </span>
            </div>
          </div>

          {requestModalFeedback && (
            <div className="flex items-center gap-2 border border-rose-500/40 bg-rose-950/20 p-2.5 text-xs text-rose-300 rounded">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
              <span>{requestModalFeedback.text}</span>
            </div>
          )}

          <div className="flex justify-end gap-2 pt-4 border-t border-slate-800">
            <button
              type="button"
              onClick={() => setIsRequestModalOpen(false)}
              disabled={isSubmittingRequest}
              className="border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 rounded transition"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isReadOnlyPreview || isSubmittingRequest || !requestItemName.trim()}
              className="border border-amber-500/80 bg-gradient-to-r from-amber-500 to-amber-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 hover:from-amber-400 hover:to-amber-500 rounded transition disabled:opacity-50 flex items-center gap-1.5 shadow-lg shadow-amber-950/30"
            >
              {isSubmittingRequest ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  <span>Submitting...</span>
                </>
              ) : (
                <>
                  <Gavel className="w-3.5 h-3.5" />
                  <span>Submit Auction Request</span>
                </>
              )}
            </button>
          </div>
        </form>
      </PortalModal>

      {/* 5. Award Confirmation Modal */}
      <PortalModal
        isOpen={!!bidToAward}
        onClose={() => setBidToAward(null)}
        title="Confirm Guild Auction Award"
        subtitle="Loot Distribution & Priority Queue Cycle"
        icon={<Gavel className="w-5 h-5 text-emerald-400" />}
        maxWidth="md"
      >
        <div className="space-y-4">
          <div className="border border-amber-500/30 bg-amber-500/10 p-3.5 rounded flex items-start gap-3">
            <HelpCircle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
            <div className="text-xs text-slate-300">
              <p className="font-semibold text-white text-sm mb-1">
                Did you receive or win this auction drop in-game today?
              </p>
              <p className="text-slate-400">
                Please confirm that this item was distributed to your character in the guild auction event.
              </p>
            </div>
          </div>

          <div className="border border-slate-800 bg-slate-950/80 p-4 rounded space-y-2">
            <div className="flex justify-between items-center text-xs">
              <span className="text-slate-400 uppercase">Item Drop:</span>
              <span className="font-bold text-amber-300">{bidToAward?.itemName}</span>
            </div>
            <div className="flex justify-between items-center text-xs">
              <span className="text-slate-400 uppercase">Category:</span>
              <span className="text-slate-200">{bidToAward?.category}</span>
            </div>
            <div className="flex justify-between items-center text-xs">
              <span className="text-slate-400 uppercase">Recipient:</span>
              <span className="font-mono text-emerald-300">{user.ign}</span>
            </div>
          </div>

          <p className="text-[11px] text-slate-400 italic">
            *Confirming marks this unit as awarded in the official ledger and cycles your request in the priority queue.
          </p>

          <div className="flex justify-end gap-2 pt-4 border-t border-slate-800">
            <button
              type="button"
              onClick={() => setBidToAward(null)}
              disabled={!!awardingRequestId}
              className="border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 rounded transition"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={executeAwardBid}
              disabled={!!awardingRequestId}
              className="border border-emerald-500/80 bg-gradient-to-r from-emerald-500 to-emerald-600 px-5 py-2 text-xs font-bold uppercase tracking-wider text-slate-950 hover:from-emerald-400 hover:to-emerald-500 rounded transition flex items-center gap-1.5 shadow-lg shadow-emerald-950/30"
            >
              {awardingRequestId ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  <span>Claiming...</span>
                </>
              ) : (
                <>
                  <CheckCircle className="w-3.5 h-3.5" />
                  <span>Yes, I Received This Drop</span>
                </>
              )}
            </button>
          </div>
        </div>
      </PortalModal>

      {/* 6. Cancel Bid Confirmation Modal */}
      <PortalModal
        isOpen={!!bidToCancel}
        onClose={() => setBidToCancel(null)}
        title="Cancel Auction Reservation"
        subtitle="Cancel this requested unit?"
        icon={<AlertTriangle className="w-5 h-5 text-rose-400" />}
        maxWidth="md"
      >
        <div className="space-y-4">
          <div className="border border-rose-500/30 bg-rose-950/20 p-3.5 rounded flex items-start gap-3">
            <ShieldAlert className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
            <div className="text-xs text-slate-300">
              <p className="font-semibold text-rose-200 text-sm mb-1">
                Are you sure you want to cancel your queue reservation?
              </p>
              <p className="text-slate-400">
                You are cancelling your reservation for <strong className="text-white">{bidToCancel?.itemName}</strong>.
              </p>
            </div>
          </div>

          <div className="border border-slate-800 bg-slate-950/80 p-3.5 rounded text-xs space-y-1.5">
            <div className="flex justify-between items-center">
              <span className="text-slate-400">Current Queue Position:</span>
              <span className="font-bold text-amber-300">#{bidToCancel?.rank || 1} in Line</span>
            </div>
            <p className="text-[11px] text-rose-400/90 pt-1 border-t border-slate-800">
              ⚠️ Warning: If you cancel now, you forfeit your queue spot. If you re-register later, you will start at the back of the line.
            </p>
          </div>

          {cancelModalError && (
            <div className="border border-rose-500/40 bg-rose-950/40 p-3 rounded text-xs text-rose-300">
              {cancelModalError}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-4 border-t border-slate-800">
            <button
              type="button"
              onClick={() => setBidToCancel(null)}
              disabled={!!cancellingRequestId}
              className="border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-700 rounded transition"
            >
              Keep My Position
            </button>
            <button
              type="button"
              onClick={executeCancelBid}
              disabled={!!cancellingRequestId}
              className="border border-rose-500/80 bg-gradient-to-r from-rose-600 to-rose-700 px-5 py-2 text-xs font-bold uppercase tracking-wider text-white hover:from-rose-500 hover:to-rose-600 rounded transition flex items-center gap-1.5 shadow-lg shadow-rose-950/30"
            >
              {cancellingRequestId ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  <span>Cancelling...</span>
                </>
              ) : (
                <>
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>Yes, Cancel My Request</span>
                </>
              )}
            </button>
          </div>
        </div>
      </PortalModal>
    </div>
  );
}
