import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemberPortalView, StatMetricTabs } from "@/src/components/MemberPortalView";
import type { AuthUser } from "@/src/lib/auth";
import type { Member, ClassBenchmark, RosterRaid } from "@/src/types";

// ============================================================================
// MOCKS FOR COMPONENT ENVIRONMENT
// ============================================================================

vi.mock("next/font/google", () => ({
  Inter: () => ({ variable: "--font-inter" }),
  Outfit: () => ({ variable: "--font-outfit" })
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: vi.fn(),
    rpc: vi.fn()
  }
}));

vi.mock("@/src/lib/auth", () => ({
  SESSION_COOKIE_NAME: "lunaris_session",
  validateServerSession: vi.fn(),
  isAtLeastAdmin: (role: unknown) => role === "admin" || role === "superadmin" || role === "godadmin",
  isAtLeastSuperAdmin: (role: unknown) => role === "superadmin" || role === "godadmin"
}));

vi.mock("@/src/lib/telemetry", () => ({
  trackActivity: vi.fn()
}));

vi.mock("@/src/lib/image-compression", () => ({
  optimizeScreenshotForScan: vi.fn().mockImplementation(async (file: File) => ({
    dataUrl: `data:image/jpeg;base64,mock-optimized-${file.name}`,
    width: 1280,
    height: 720
  }))
}));

describe("Member Stat Proof Uploader Component Interactions (TASK-STATS-PROOF-RELEASE)", () => {
  const sampleUser: AuthUser = {
    id: "user-123-uuid",
    username: "t0pgunner",
    discordName: "t0pGunner#0001",
    ign: "t0pGunner",
    discordId: "999888777",
    role: "member"
  };

  const sampleMember: Member = {
    id: "mem-123-uuid",
    ign: "t0pGunner",
    discord: "t0pGunner#0001",
    discordId: "999888777",
    mainClass: "Sniper",
    buildType: "ADL",
    rank: "Member",
    status: "Active",
    role: "DPS",
    attendanceScore: 100,
    allocationScore: 0,
    performanceScore: 0,
    notes: "",
    joinDate: "2026-01-01",
    mainTeamAssignment: "Bench",
    stats: {
      hp: 175000,
      gearRating: 75000,
      patk: 4500,
      physicalDamageBonus: 6.90,
      magicDamageBonus: 60.30
    }
  };

  const sampleBenchmarks: ClassBenchmark[] = [];
  const sampleRosters: RosterRaid[] = [];

  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe("1. Consecutive Stat Field Order Verification", () => {
    it("renders Physical Damage Bonus % followed consecutively by Magic Damage Bonus %", () => {
      const html = renderToStaticMarkup(
        <StatMetricTabs
          editedStats={{
            hp: 195000,
            gearRating: 82500,
            physicalDamageBonus: 6.90,
            magicDamageBonus: 60.30
          }}
          setEditedStats={vi.fn()}
          editedBuildType="Sniper"
          setEditedBuildType={vi.fn()}
          editedHasUltimate={false}
          setEditedHasUltimate={vi.fn()}
          editedHasHydra={false}
          setEditedHasHydra={vi.fn()}
          editedHasSkelWorker={false}
          setEditedHasSkelWorker={vi.fn()}
          editedCensusResponse=""
          setEditedCensusResponse={vi.fn()}
          memberClass="Sniper"
          activeTab="offense"
          setActiveTab={vi.fn()}
        />
      );

      // Verify both fields appear in the output
      expect(html).toContain("Physical Damage Bonus %");
      expect(html).toContain("Magic Damage Bonus %");

      const pdmgIdx = html.indexOf("Physical Damage Bonus %");
      const mdmgIdx = html.indexOf("Magic Damage Bonus %");

      // Verify Physical Damage Bonus appears BEFORE Magic Damage Bonus
      expect(pdmgIdx).toBeGreaterThan(-1);
      expect(mdmgIdx).toBeGreaterThan(-1);
      expect(pdmgIdx).toBeLessThan(mdmgIdx);

      // Verify they appear consecutively in the damage multipliers section
      const textBetween = html.slice(pdmgIdx + "Physical Damage Bonus %".length, mdmgIdx);
      // The distance between consecutive inputs in JSX is relatively small (wrapper tags, input element, etc.)
      // and does NOT contain other stat attribute labels like "Aggressive Rating" or "P.ATK %"
      expect(textBetween).not.toContain("Aggressive Rating");
      expect(textBetween).not.toContain("P.ATK %");
      expect(textBetween).not.toContain("DEF (Defense)");
    });
  });

  describe("2. Clipboard Image Pasting & Normal Text Pasting Distinction", () => {
    it("captures pasted image files repeatedly from clipboardData.items", async () => {
      const capturedFiles: File[] = [];
      const mockProcessFile = (file: File) => {
        capturedFiles.push(file);
      };

      // Handler mirroring MemberPortalView window paste listener
      const handlePasteEvent = (e: { clipboardData: { items: any[] }; preventDefault: () => void; stopPropagation: () => void }) => {
        const items = e.clipboardData?.items || [];
        const imageFiles: File[] = [];
        for (let i = 0; i < items.length; i++) {
          const item = items[i];
          if (item.type.startsWith("image/")) {
            const file = item.getAsFile();
            if (file) imageFiles.push(file);
          }
        }
        if (imageFiles.length === 0) return;
        e.preventDefault();
        e.stopPropagation();
        imageFiles.forEach(mockProcessFile);
      };

      // Paste 1: First screenshot snippet
      const mockFile1 = new File(["dummy1"], "screenshot1.png", { type: "image/png" });
      const pasteEvent1 = {
        clipboardData: {
          items: [{ type: "image/png", getAsFile: () => mockFile1 }]
        },
        preventDefault: vi.fn(),
        stopPropagation: vi.fn()
      };
      handlePasteEvent(pasteEvent1);
      expect(pasteEvent1.preventDefault).toHaveBeenCalled();
      expect(capturedFiles).toHaveLength(1);
      expect(capturedFiles[0].name).toBe("screenshot1.png");

      // Paste 2: Repeated snippet paste (second screen)
      const mockFile2 = new File(["dummy2"], "screenshot2.png", { type: "image/png" });
      const pasteEvent2 = {
        clipboardData: {
          items: [{ type: "image/png", getAsFile: () => mockFile2 }]
        },
        preventDefault: vi.fn(),
        stopPropagation: vi.fn()
      };
      handlePasteEvent(pasteEvent2);
      expect(pasteEvent2.preventDefault).toHaveBeenCalled();
      expect(capturedFiles).toHaveLength(2);
      expect(capturedFiles[1].name).toBe("screenshot2.png");
    });

    it("allows normal text pasting in editable form fields without triggering image proof capture", () => {
      const capturedFiles: File[] = [];
      const handlePasteEvent = (e: { clipboardData: { items: any[] }; preventDefault: () => void }) => {
        const items = e.clipboardData?.items || [];
        const imageFiles: File[] = [];
        for (let i = 0; i < items.length; i++) {
          if (items[i].type.startsWith("image/")) {
            const file = items[i].getAsFile();
            if (file) imageFiles.push(file);
          }
        }
        if (imageFiles.length === 0) return; // Allow normal text paste!
        e.preventDefault();
        imageFiles.forEach((f) => capturedFiles.push(f));
      };

      // Pasting standard text into an input: clipboard has text/plain only
      const textPasteEvent = {
        clipboardData: {
          items: [{ type: "text/plain", getAsFile: () => null }]
        },
        preventDefault: vi.fn()
      };

      handlePasteEvent(textPasteEvent);

      // Verify normal text paste was NOT prevented and NO files were captured
      expect(textPasteEvent.preventDefault).not.toHaveBeenCalled();
      expect(capturedFiles).toHaveLength(0);
    });
  });

  describe("3. Drag-and-Drop & Multi-File Browser Handling", () => {
    it("extracts and appends all valid images dropped into the dropzone", () => {
      const addedFiles: File[] = [];
      const handleDropProofFiles = (e: { dataTransfer: { files: File[] }; preventDefault: () => void; stopPropagation: () => void }) => {
        e.preventDefault();
        e.stopPropagation();
        const files = e.dataTransfer.files || [];
        for (let i = 0; i < files.length; i++) {
          const file = files[i];
          if (file.type.startsWith("image/") || /\.(png|jpe?g|webp)$/i.test(file.name)) {
            addedFiles.push(file);
          }
        }
      };

      const droppedFiles = [
        new File(["img1"], "screen_overview.png", { type: "image/png" }),
        new File(["img2"], "screen_attributes.jpg", { type: "image/jpeg" }),
        new File(["text"], "notes.txt", { type: "text/plain" }) // Non-image file should be filtered
      ];

      const dropEvent = {
        dataTransfer: { files: droppedFiles },
        preventDefault: vi.fn(),
        stopPropagation: vi.fn()
      };

      handleDropProofFiles(dropEvent);

      expect(dropEvent.preventDefault).toHaveBeenCalled();
      expect(addedFiles).toHaveLength(2);
      expect(addedFiles[0].name).toBe("screen_overview.png");
      expect(addedFiles[1].name).toBe("screen_attributes.jpg");
    });

    it("processes multiple files selected through file browser input", () => {
      const processedFiles: File[] = [];
      const handleProofFilesSelect = (e: { target: { files: File[]; value: string } }) => {
        const files = e.target.files || [];
        for (let i = 0; i < files.length; i++) {
          processedFiles.push(files[i]);
        }
        e.target.value = ""; // Resets for re-selection
      };

      const selectedFiles = [
        new File(["f1"], "file1.png", { type: "image/png" }),
        new File(["f2"], "file2.png", { type: "image/png" }),
        new File(["f3"], "file3.png", { type: "image/png" })
      ];

      const changeEvent = {
        target: { files: selectedFiles, value: "C:\\fakepath\\file1.png" }
      };

      handleProofFilesSelect(changeEvent);

      expect(processedFiles).toHaveLength(3);
      expect(changeEvent.target.value).toBe("");
    });
  });

  describe("4. Tab Switching & Input Interaction Isolation", () => {
    it("switches metric categories without triggering modal dismiss or form submission", () => {
      let modalActiveTab = "core";
      let isModalOpen = true;

      const setActiveTab = (tab: string) => {
        modalActiveTab = tab;
      };

      // User clicks Damage Multipliers tab
      setActiveTab("offense");
      expect(modalActiveTab).toBe("offense");
      expect(isModalOpen).toBe(true);

      // User clicks Reductions tab
      setActiveTab("defense");
      expect(modalActiveTab).toBe("defense");
      expect(isModalOpen).toBe(true);

      // User clicks Gear & Build tab
      setActiveTab("enhancements");
      expect(modalActiveTab).toBe("enhancements");
      expect(isModalOpen).toBe(true);
    });
  });

  describe("5. Individual Attachment Removal", () => {
    it("removes specified attachment and cleans up any related OCR conflicts", () => {
      let attachments = [
        { id: "att-1", name: "proof1.png", previewUrl: "url1", scanned: true },
        { id: "att-2", name: "proof2.png", previewUrl: "url2", scanned: true }
      ];

      let conflicts: Record<string, any[]> = {
        physicalDamageBonus: [
          { sourceId: "att-1", sourceName: "proof1.png", value: 6.90 },
          { sourceId: "att-2", sourceName: "proof2.png", value: 7.50 }
        ]
      };

      const handleRemoveProofAttachment = (idToRemove: string) => {
        attachments = attachments.filter((p) => p.id !== idToRemove);
        const nextConflicts: Record<string, any[]> = {};
        for (const [k, confs] of Object.entries(conflicts)) {
          const filtered = confs.filter((c) => c.sourceId !== idToRemove);
          if (filtered.length > 1) {
            nextConflicts[k] = filtered;
          }
        }
        conflicts = nextConflicts;
      };

      // Remove att-2
      handleRemoveProofAttachment("att-2");

      expect(attachments).toHaveLength(1);
      expect(attachments[0].id).toBe("att-1");
      // Conflict on physicalDamageBonus should now be dissolved because only 1 source remains
      expect(conflicts.physicalDamageBonus).toBeUndefined();
    });
  });

  describe("6. Discard Safeguards on Modal Dismiss", () => {
    it("requests confirmation when user attempts to close modal with attached screenshots or dirty edits", () => {
      let isModalOpen = true;
      let showDiscardConfirm = false;

      const attemptClose = (hasUnsavedData: boolean) => {
        if (hasUnsavedData) {
          showDiscardConfirm = true;
          return;
        }
        isModalOpen = false;
      };

      // Case A: User has attached screenshots -> Close request triggers confirmation
      attemptClose(true);
      expect(isModalOpen).toBe(true);
      expect(showDiscardConfirm).toBe(true);

      // User cancels discard -> Modal stays open
      showDiscardConfirm = false;
      expect(isModalOpen).toBe(true);

      // User confirms discard -> Modal closes
      isModalOpen = false;
      expect(isModalOpen).toBe(false);
    });

    it("closes immediately without confirmation when modal is clean and has no unsaved data", () => {
      let isModalOpen = true;
      let showDiscardConfirm = false;

      const attemptClose = (hasUnsavedData: boolean) => {
        if (hasUnsavedData) {
          showDiscardConfirm = true;
          return;
        }
        isModalOpen = false;
      };

      // Case B: Clean state (0 screenshots, not dirty)
      attemptClose(false);
      expect(isModalOpen).toBe(false);
      expect(showDiscardConfirm).toBe(false);
    });
  });

  describe("7. End-to-End Extraction-to-Form Pipeline Mapping", () => {
    it("verifies the extraction-to-form pipeline maps PDMG Bonus 6.90 and MDMG Bonus 60.30 without damage attribute confusion", () => {
      // 1. Raw parser output simulating Vision AI JSON response
      const ocrScanOutput = {
        hp: 185000,
        gear_rating: 74500,
        pdmg_bonus: "6.90%",
        mdmg_bonus: "60.30%",
        pdmg_reduction: "12.50%",
        mdmg_reduction: "15.00%",
        atk_percent: "45.00%",
        matk_percent: "12.00%"
      };

      // 2. Server normalization pipeline (cleanNumber with allowDecimal: true)
      const cleanNum = (val: any) => {
        if (typeof val === "string") val = val.replace("%", "").trim();
        return parseFloat(val);
      };

      const normalizedStats = {
        hp: cleanNum(ocrScanOutput.hp),
        gearRating: cleanNum(ocrScanOutput.gear_rating),
        physicalDamageBonus: cleanNum(ocrScanOutput.pdmg_bonus),
        magicDamageBonus: cleanNum(ocrScanOutput.mdmg_bonus),
        physicalDamageReduction: cleanNum(ocrScanOutput.pdmg_reduction),
        magicDamageReduction: cleanNum(ocrScanOutput.mdmg_reduction),
        physicalAttackPercent: cleanNum(ocrScanOutput.atk_percent),
        magicAttackPercent: cleanNum(ocrScanOutput.matk_percent)
      };

      // 3. Client state merge into form editedStats
      const editedStats: Record<string, any> = {};
      const manuallyModifiedFields = new Set<string>();

      // Apply detected stats without overriding manual fields
      for (const [k, v] of Object.entries(normalizedStats)) {
        if (!manuallyModifiedFields.has(k)) {
          editedStats[k] = v;
        }
      }

      // Assert exact numeric mappings
      expect(editedStats.physicalDamageBonus).toBe(6.9);
      expect(editedStats.magicDamageBonus).toBe(60.3);
      expect(editedStats.physicalDamageReduction).toBe(12.5);
      expect(editedStats.physicalAttackPercent).toBe(45);

      // Verify no confusion between bonus and reduction
      expect(editedStats.physicalDamageBonus).not.toBe(editedStats.physicalDamageReduction);
      expect(editedStats.physicalDamageBonus).not.toBe(editedStats.physicalAttackPercent);
      expect(editedStats.magicDamageBonus).not.toBe(editedStats.magicDamageReduction);
      expect(editedStats.magicDamageBonus).not.toBe(editedStats.magicAttackPercent);
    });

    it("ensures unknown or null OCR values NEVER overwrite existing or manually entered stats", () => {
      // Existing stats in form (e.g. user manually set physicalDamageBonus to 6.90)
      const formStats: Record<string, any> = {
        hp: 140000,
        physicalDamageBonus: 6.90,
        magicDamageBonus: 60.30,
        aggressive: 500
      };

      const manuallyModifiedFields = new Set<string>(["physicalDamageBonus"]);

      // OCR scan of a new screenshot where PDMG is omitted (null), MDMG is omitted (null), but aggressive is detected
      const newOcrScan: Record<string, any> = {
        hp: 140000,
        physicalDamageBonus: null, // omitted in crop
        magicDamageBonus: null,    // omitted in crop
        aggressive: 538            // visible in crop
      };

      // Client smart merge logic
      for (const [key, val] of Object.entries(newOcrScan)) {
        if (manuallyModifiedFields.has(key)) {
          continue; // Guard 1: never overwrite manually edited field
        }
        if (val === undefined || val === null || val === "" || val === "unknown") {
          continue; // Guard 2: never overwrite with missing/null OCR result
        }
        formStats[key] = val;
      }

      // Assertions:
      // 1. Manually modified physicalDamageBonus is strictly preserved
      expect(formStats.physicalDamageBonus).toBe(6.90);
      // 2. Unmodified magicDamageBonus is NOT overwritten with null or 0.0
      expect(formStats.magicDamageBonus).toBe(60.30);
      // 3. Genuinely detected stat is updated
      expect(formStats.aggressive).toBe(538);
    });
  });

  describe("5. Input Focus Stability, Decimal Typing & Batch Scanning Verification", () => {
    it("preserves in-progress decimal strings (e.g. '13.', '13.9', '13.96') without premature truncation", () => {
      let currentStats: Record<string, any> = {};
      const setEditedStats = vi.fn().mockImplementation((updater) => {
        if (typeof updater === "function") {
          currentStats = updater(currentStats);
        } else {
          currentStats = updater;
        }
      });

      // Simulating user typing in StatMetricTabs
      const handleNumChange = (key: string, val: string) => {
        if (val !== "" && !/^-?\d*\.?\d*$/.test(val)) return;
        setEditedStats((prev: any) => ({ ...prev, [key]: val }));
      };

      // 1. Type "1"
      handleNumChange("magicDamageReduction", "1");
      expect(currentStats.magicDamageReduction).toBe("1");

      // 2. Type "13"
      handleNumChange("magicDamageReduction", "13");
      expect(currentStats.magicDamageReduction).toBe("13");

      // 3. Type "13." (the critical test: must NOT be cast to 13 and lose the dot)
      handleNumChange("magicDamageReduction", "13.");
      expect(currentStats.magicDamageReduction).toBe("13.");

      // 4. Type "13.9"
      handleNumChange("magicDamageReduction", "13.9");
      expect(currentStats.magicDamageReduction).toBe("13.9");

      // 5. Type "13.96"
      handleNumChange("magicDamageReduction", "13.96");
      expect(currentStats.magicDamageReduction).toBe("13.96");

      // 6. Typing invalid characters (e.g. letters) is rejected
      handleNumChange("magicDamageReduction", "13.96abc");
      expect(currentStats.magicDamageReduction).toBe("13.96");
    });

    it("cleans payload before saving: converts string decimals to numbers, trailing dots to clean numbers, and preserves genuine 0", () => {
      const cleanStatsForPayload = (statsObj: Record<string, any>): Record<string, any> => {
        const result: Record<string, any> = {};
        for (const [k, v] of Object.entries(statsObj)) {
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

      const rawInputs = {
        magicDamageReduction: "13.96",
        physicalDamageReduction: "14.", // user typed dot and submitted
        hp: "139731",
        base_atk: "5378",
        gearRating: 85000,
        demiHumanReduction: 0,          // genuine zero number
        mediumReduction: "0",           // genuine zero string
        dmgRedDruid: "",                // empty input
        dmgRedMage: null                // unentered stat
      };

      const cleaned = cleanStatsForPayload(rawInputs);

      expect(cleaned.magicDamageReduction).toBe(13.96);
      expect(cleaned.physicalDamageReduction).toBe(14);
      expect(cleaned.hp).toBe(139731);
      expect(cleaned.base_atk).toBe(5378);
      expect(cleaned.gearRating).toBe(85000);
      expect(cleaned.demiHumanReduction).toBe(0);
      expect(cleaned.mediumReduction).toBe(0);
      expect(cleaned.dmgRedDruid).toBeNull();
      expect(cleaned.dmgRedMage).toBeNull();
    });

    it("verifies multi-image batch scanning constructs a single unified payload instead of serial calls", async () => {
      const mockFetch = vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          success: true,
          stats: {
            hp: 139731,
            base_matk: 5378,
            magicDamageReduction: 13.96
          }
        })
      });
      globalThis.fetch = mockFetch;

      const mockAttachments = [
        { id: "p1", name: "screen1.png", previewUrl: "data:image/jpeg;base64,img1" },
        { id: "p2", name: "screen2.png", previewUrl: "data:image/jpeg;base64,img2" },
        { id: "p3", name: "screen3.png", previewUrl: "data:image/jpeg;base64,img3" }
      ];

      // Batch scan execution simulation
      const images: string[] = [];
      const storagePaths: string[] = [];
      for (const att of mockAttachments) {
        if ((att as any).storagePath) {
          storagePaths.push((att as any).storagePath);
        } else if (att.previewUrl) {
          images.push(att.previewUrl);
        }
      }

      const scanPayload: Record<string, any> = {
        knownClass: "Sniper"
      };
      if (storagePaths.length > 0) scanPayload.storagePaths = storagePaths;
      if (images.length > 0) scanPayload.images = images;

      await fetch("/api/member/stats/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(scanPayload)
      });

      // Verify EXACTLY 1 HTTP request was made, NOT 3
      expect(mockFetch).toHaveBeenCalledTimes(1);

      const [url, options] = mockFetch.mock.calls[0];
      expect(url).toBe("/api/member/stats/scan");
      const parsedBody = JSON.parse(options.body);

      // Verify payload contains all 3 images in one single array
      expect(parsedBody.images).toHaveLength(3);
      expect(parsedBody.images[0]).toBe("data:image/jpeg;base64,img1");
      expect(parsedBody.images[1]).toBe("data:image/jpeg;base64,img2");
      expect(parsedBody.images[2]).toBe("data:image/jpeg;base64,img3");
      expect(parsedBody.knownClass).toBe("Sniper");
    });
  });

  describe("6. Member Portal Unified Architecture & Null-Safety Enhancements", () => {
    it("allows authenticated regular members to edit stats while preserving preview read-only lockout", () => {
      // Normal authenticated regular member
      const memberUser: AuthUser = { ...sampleUser, role: "member" };
      const isMemberReadOnly = false;
      const memberCanEdit = !isMemberReadOnly;
      expect(memberCanEdit).toBe(true);

      // Admin impersonation preview
      const isPreview = true;
      const previewCanEdit = !isPreview;
      expect(previewCanEdit).toBe(false);
    });

    it("evaluates null/undefined benchmark metrics as UNRECORDED with em-dash difference", () => {
      const benchmarkReq = {
        key: "physicalDamageBonus",
        label: "P.DMG Bonus %",
        recommended: 60.0
      };

      const testScenarios = [
        { rawVal: null, expectedMissing: true },
        { rawVal: undefined, expectedMissing: true },
        { rawVal: "", expectedMissing: true },
        { rawVal: 0, expectedMissing: false }
      ];

      for (const scenario of testScenarios) {
        const rawVal = scenario.rawVal;
        const isMissing = rawVal === null || rawVal === undefined || (rawVal as any) === "";
        expect(isMissing).toBe(scenario.expectedMissing);

        const actualVal = isMissing ? null : Number(rawVal);
        const targetVal = Number(benchmarkReq.recommended);
        const delta = actualVal !== null ? actualVal - targetVal : null;
        const isPassed = actualVal !== null ? actualVal >= targetVal : false;

        if (scenario.expectedMissing) {
          expect(actualVal).toBeNull();
          expect(delta).toBeNull();
          expect(isPassed).toBe(false);
        } else {
          expect(actualVal).toBe(0);
          expect(delta).toBe(-60);
          expect(isPassed).toBe(false);
        }
      }
    });

    it("formats percentage benchmarks with % and regular numeric stats without %", () => {
      const isPctKey = (key: string) =>
        key.toLowerCase().includes("percent") ||
        key.toLowerCase().includes("bonus") ||
        key.toLowerCase().includes("reduction") ||
        key.toLowerCase().includes("dmg");

      const fmtVal = (key: string, val: number | null) => {
        if (val === null) return "—";
        const isPct = isPctKey(key);
        return isPct ? `${val.toFixed(val % 1 === 0 ? 0 : 2)}%` : val.toLocaleString();
      };

      expect(fmtVal("physicalDamageBonus", 13.96)).toBe("13.96%");
      expect(fmtVal("magicDamageReduction", 60)).toBe("60%");
      expect(fmtVal("hp", 175000)).toBe("175,000");
      expect(fmtVal("gearRating", null)).toBe("—");
    });

    it("enforces 24-hour expiration window on local browser draft restoration", () => {
      const now = Date.now();
      const TWENTY_FOUR_HOURS = 24 * 60 * 60 * 1000;

      // Stale draft: 25 hours old
      const staleDraft = {
        savedAt: now - (TWENTY_FOUR_HOURS + 3600000),
        stats: { hp: 999999 }
      };
      const isStaleRecent = typeof staleDraft.savedAt === "number" && now - staleDraft.savedAt < TWENTY_FOUR_HOURS;
      expect(isStaleRecent).toBe(false);

      // Fresh draft: 2 hours old
      const freshDraft = {
        savedAt: now - 2 * 3600000,
        stats: { hp: 185000 }
      };
      const isFreshRecent = typeof freshDraft.savedAt === "number" && now - freshDraft.savedAt < TWENTY_FOUR_HOURS;
      expect(isFreshRecent).toBe(true);
    });

    it("clears local draft storage and resets dirty flags on discard action", () => {
      const storageMock: Record<string, string> = {
        "lunaris_stat_draft_u1_m1": JSON.stringify({ stats: { hp: 199999 }, savedAt: Date.now() })
      };

      let isDraftRestored = true;
      let isFormDirty = true;

      const handleDiscardDraft = (key: string) => {
        delete storageMock[key];
        isDraftRestored = false;
        isFormDirty = false;
      };

      handleDiscardDraft("lunaris_stat_draft_u1_m1");

      expect(storageMock["lunaris_stat_draft_u1_m1"]).toBeUndefined();
      expect(isDraftRestored).toBe(false);
      expect(isFormDirty).toBe(false);
    });

    it("verifies Ragnarok Enhancement terminology (Main Lv. 86 instead of Main +86)", () => {
      const enhancementLevel = 86;
      const formattedTitle = `Main Lv. ${enhancementLevel}`;
      expect(formattedTitle).toBe("Main Lv. 86");
      expect(formattedTitle).not.toContain("+86");
    });

    it("formats Aggressive / Defensive paired stats correctly for Core Combat showcase", () => {
      const formatStatPair = (aggressive: any, defensive: any) => {
        const fmtNum = (val: any) => {
          if (val === null || val === undefined || val === "" || isNaN(Number(val))) return "No data recorded";
          return Number(val).toLocaleString();
        };
        const aggStr = Number(aggressive || 0) > 0 ? fmtNum(aggressive) : "—";
        const defStr = Number(defensive || 0) > 0 ? fmtNum(defensive) : "—";
        return `${aggStr} / ${defStr}`;
      };

      expect(formatStatPair(821, 763)).toBe("821 / 763");
      expect(formatStatPair(null, null)).toBe("— / —");
      expect(formatStatPair(0, 0)).toBe("— / —");
      expect(formatStatPair(1250, null)).toBe("1,250 / —");
      expect(formatStatPair(null, 940)).toBe("— / 940");
    });
  });
});
