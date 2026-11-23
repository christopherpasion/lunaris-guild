/**
 * src/lib/guild-import.ts
 * Authoritative In-Game Guild Export (CSV/XLSX) Parser & Comparison Engine.
 *
 * Requirements:
 * 1. Primary source for in-game snapshot: IGN, Job/Class, Title, Gear Score.
 * 2. Ignores: Id, Lv., Gender, Position, Weekly, Weekly Contribution, Total Contribution, Online Status.
 * 3. Normalizes official classes:
 *    - Alithea -> Druid
 *    - Scholar -> Professor
 *    - Clown -> Bard
 *    - Gypsy -> Dancer
 *    - Assassin Cross -> Assassin X
 *    - Night Watch -> Rebel
 * 4. Verified Member Identity:
 *    - 〆KIC〆 = KICMARS (resolves UUID, preserves Discord ID, preserves slot, retains KICMARS in previous_igns).
 * 5. Strictly zero database writes during parse & preview.
 * 6. Computes SHA-256 checksum for audit and idempotent versioning.
 * 7. Identity Resolution Interface:
 *    - Unmatched CSV records classified as Verified Rename, Genuinely New, or Unresolved.
 *    - Missing SQL members classified as Renamed to CSV, Proposed Inactive, or Unresolved.
 *    - All 148 CSV records must have an explicit validated outcome.
 *    - Confirmation disabled while any unresolved records remain.
 */

import crypto from "node:crypto";
import zlib from "node:zlib";
import { normalizeSavedClassName } from "@/src/lib/class-names";
import { isTrailblazerOrHigherTitle } from "@/src/lib/title-utils";

export { isTrailblazerOrHigherTitle };

export const KNOWN_MEMBER_ALIASES: Record<string, string> = {
  "〆kic〆": "kicmars",
  "kicmars": "〆kic〆",
};

export interface RawGuildExportRecord {
  player: string;
  rawClass: string;
  normalizedClass: string;
  title: string;
  gearScore: number;
  rowNumber: number;
}

export interface GuildExportFileInfo {
  filename: string;
  checksum: string;
  format: "csv" | "xlsx";
  totalRecords: number;
  parsedAt: string;
}

export interface MemberDiff {
  field: "ign" | "class" | "title" | "gearScore" | "hasUltimate" | "status";
  oldValue: string | number | boolean;
  newValue: string | number | boolean;
}

export interface PreviewRow {
  player: string;
  rawClass: string;
  normalizedClass: string;
  title: string;
  gearScore: number;
  classification: "unchanged" | "updated" | "new" | "returning" | "missing" | "conflict" | "unresolved";
  memberId?: string;
  existingIgn?: string;
  discordId?: string | null;
  discordName?: string | null;
  diffs: MemberDiff[];
  notes?: string;
}

export interface SuggestedCandidate {
  memberId: string;
  ign: string;
  mainClass: string;
  currentGearScore: number;
  discordId: string | null;
  discordName: string | null;
  matchReason: string;
  confidence: "high" | "medium" | "low";
}

export interface InactiveMemberCandidate {
  memberId: string;
  ign: string;
  mainClass: string;
  currentGearScore: number;
  discordId: string | null;
  discordName: string | null;
}

export interface UnmatchedCsvRecord {
  player: string;
  rawClass: string;
  normalizedClass: string;
  title: string;
  gearScore: number;
  rowNumber: number;
  suggestedCandidates: SuggestedCandidate[];
  inactiveMatch?: InactiveMemberCandidate;
  resolution?: {
    action: "rename" | "reactivate" | "new_member" | "unresolved";
    targetMemberId?: string;
    targetIgn?: string;
  };
}

export interface MissingSqlRecord {
  memberId: string;
  ign: string;
  mainClass: string;
  currentGearScore: number;
  discordId: string | null;
  discordName: string | null;
  previousIgns: string[];
  suggestedCsvCandidates: {
    csvPlayer: string;
    csvClass: string;
    csvGearScore: number;
    matchReason: string;
  }[];
  resolution?: {
    action: "renamed_to_csv" | "proposed_inactive" | "unresolved";
    matchedCsvPlayer?: string;
  };
}

export interface ImportResolutionDecision {
  csvPlayer: string;
  action: "rename" | "reactivate" | "new_member" | "unresolved";
  targetMemberId?: string;
}

export interface MissingMemberDecision {
  memberId: string;
  action: "renamed_to_csv" | "proposed_inactive" | "unresolved";
  matchedCsvPlayer?: string;
}

export interface ImportResolutions {
  csvDecisions?: Record<string, ImportResolutionDecision>;
  missingDecisions?: Record<string, MissingMemberDecision>;
}

export interface GuildImportPreview {
  success: boolean;
  error?: string;
  fileInfo: GuildExportFileInfo;
  summary: {
    totalInExport: number;
    matchedCount: number;
    unchangedCount: number;
    updatedCount: number;
    newCount: number;
    returningCount: number;
    missingCount: number;
    conflictCount: number;
    resolvedRenamesCount: number;
    unresolvedCount: number;
    currentActiveSqlCount: number;
    expectedFinalActiveCount: number;
    canConfirm: boolean;
  };
  rows: PreviewRow[];
  unmatchedCsvRecords: UnmatchedCsvRecord[];
  missingSqlRecords: MissingSqlRecord[];
  kicmarsResolved?: {
    csvName: string;
    sqlName: string;
    memberId: string;
  };
}

/**
 * Parses raw CSV line into fields respecting quotes.
 */
function parseCsvLine(line: string): string[] {
  const fields: string[] = [];
  let current = "";
  let inQuotes = false;

  for (let i = 0; i < line.length; i++) {
    const char = line[i];
    if (char === '"') {
      if (inQuotes && i + 1 < line.length && line[i + 1] === '"') {
        current += '"';
        i++;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (char === "," && !inQuotes) {
      fields.push(current.trim());
      current = "";
    } else {
      current += char;
    }
  }
  fields.push(current.trim());
  return fields;
}

/**
 * Parses in-game guild export CSV text.
 */
export function parseGuildExportCsv(content: string): RawGuildExportRecord[] {
  // Strip BOM if present
  const cleanContent = content.charCodeAt(0) === 0xfeff ? content.slice(1) : content;
  const lines = cleanContent.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) {
    throw new Error("CSV file does not contain enough rows (header + records required).");
  }

  const header = parseCsvLine(lines[0]).map((h) => h.trim().toLowerCase());
  const playerIdx = header.findIndex((h) => h === "player");
  const classIdx = header.findIndex((h) => h === "class");
  const titleIdx = header.findIndex((h) => h === "title");
  const gearScoreIdx = header.findIndex((h) => h === "gear score" || h === "gearscore");

  if (playerIdx === -1 || classIdx === -1) {
    throw new Error("Official CSV export missing required 'Player' or 'Class' columns.");
  }

  const records: RawGuildExportRecord[] = [];

  for (let i = 1; i < lines.length; i++) {
    const cols = parseCsvLine(lines[i]);
    if (cols.length <= Math.max(playerIdx, classIdx)) continue;

    const player = cols[playerIdx]?.trim();
    if (!player) continue;

    const rawClass = cols[classIdx]?.trim() || "Adventurer";
    const normalizedClass = normalizeSavedClassName(rawClass) || rawClass;
    const title = titleIdx !== -1 && cols[titleIdx] ? cols[titleIdx].trim() : "";
    const rawGear = gearScoreIdx !== -1 && cols[gearScoreIdx] ? cols[gearScoreIdx].trim() : "0";
    const gearScore = parseFloat(rawGear) || 0;

    records.push({
      player,
      rawClass,
      normalizedClass,
      title,
      gearScore,
      rowNumber: i + 1,
    });
  }

  return records;
}

const MAX_DECOMPRESSED_ENTRY_SIZE = 20 * 1024 * 1024; // 20 MB safety ceiling against zip bombs
const MAX_EXPORT_ROWS_CEILING = 500;

/**
 * Hardened ZIP/XLSX parser with validation, decompressed size limits and error containment.
 */
export function parseGuildExportXlsx(buffer: Buffer): RawGuildExportRecord[] {
  if (!buffer || buffer.length < 30) {
    throw new Error("Invalid or corrupted XLSX file (file size too small).");
  }

  const entries: Record<string, string> = {};
  let offset = 0;

  try {
    while (offset < buffer.length - 30) {
      const sig = buffer.readUInt32LE(offset);
      if (sig !== 0x04034b50) break;

      const compression = buffer.readUInt16LE(offset + 8);
      const compressedSize = buffer.readUInt32LE(offset + 18);
      const uncompressedSize = buffer.readUInt32LE(offset + 22);
      const nameLen = buffer.readUInt16LE(offset + 26);
      const extraLen = buffer.readUInt16LE(offset + 28);

      if (uncompressedSize > MAX_DECOMPRESSED_ENTRY_SIZE) {
        throw new Error(`XLSX entry exceeds safety decompression limit (20MB max).`);
      }

      const filename = buffer.toString("utf8", offset + 30, offset + 30 + nameLen);
      const dataStart = offset + 30 + nameLen + extraLen;

      if (dataStart + compressedSize > buffer.length) {
        throw new Error("Corrupted XLSX archive: truncated zip entry data.");
      }

      const compressedData = buffer.subarray(dataStart, dataStart + compressedSize);

      if (filename === "xl/sharedStrings.xml" || filename.startsWith("xl/worksheets/sheet")) {
        let content: Buffer;
        if (compression === 0) {
          content = compressedData;
        } else if (compression === 8) {
          content = zlib.inflateRawSync(compressedData, { maxOutputLength: MAX_DECOMPRESSED_ENTRY_SIZE });
        } else {
          throw new Error(`Unsupported compression method ${compression} in XLSX.`);
        }
        entries[filename] = content.toString("utf8");
      }

      offset = dataStart + compressedSize;
    }
  } catch (err: any) {
    throw new Error(`Failed to read XLSX structure: ${err.message}`);
  }

  // Find sheet xml (sheet1.xml or first available worksheet)
  let sheetXml = entries["xl/worksheets/sheet1.xml"];
  if (!sheetXml) {
    const sheetKey = Object.keys(entries).find((k) => k.startsWith("xl/worksheets/sheet"));
    if (sheetKey) {
      sheetXml = entries[sheetKey];
    }
  }

  if (!sheetXml) {
    throw new Error("Unsupported XLSX structure: No worksheet xml found in archive.");
  }

  // Parse Shared Strings safely
  const sharedStrings: string[] = [];
  const sstXml = entries["xl/sharedStrings.xml"];
  if (sstXml) {
    const siRegex = /<si>(.*?)<\/si>/gs;
    let match: RegExpExecArray | null;
    while ((match = siRegex.exec(sstXml)) !== null) {
      const textMatches = match[1].match(/<t[^>]*>(.*?)<\/t>/gs);
      if (textMatches) {
        const text = textMatches.map((t) => t.replace(/<[^>]+>/g, "")).join("");
        sharedStrings.push(text);
      } else {
        sharedStrings.push("");
      }
    }
  }

  // Parse Rows from sheet XML
  const rowRegex = /<row[^>]*>(.*?)<\/row>/gs;
  const rowsData: string[][] = [];
  let rMatch: RegExpExecArray | null;

  while ((rMatch = rowRegex.exec(sheetXml)) !== null) {
    if (rowsData.length >= MAX_EXPORT_ROWS_CEILING) {
      throw new Error(`XLSX export exceeds allowable limit (${MAX_EXPORT_ROWS_CEILING} rows max).`);
    }

    const rowContent = rMatch[1];
    const cellRegex = /<c\s+r="([A-Z]+)[0-9]+"(?:\s+t="([a-z]+)")?[^>]*>(?:<v>(.*?)<\/v>|<is><t>(.*?)<\/t><\/is>)?<\/c>/gs;
    const rowCells: Record<string, string> = {};
    let cMatch: RegExpExecArray | null;

    while ((cMatch = cellRegex.exec(rowContent)) !== null) {
      const colLetter = cMatch[1];
      const cellType = cMatch[2];
      const cellVal = cMatch[3] ?? cMatch[4] ?? "";
      let val = cellVal;

      if (cellType === "s" && cellVal) {
        const idx = parseInt(cellVal, 10);
        val = sharedStrings[idx] ?? "";
      }
      rowCells[colLetter] = val;
    }

    const maxCol = Math.max(
      ...Object.keys(rowCells).map((c) => c.charCodeAt(0) - 65),
      0
    );
    const rowArr: string[] = [];
    for (let c = 0; c <= maxCol; c++) {
      const colLetter = String.fromCharCode(65 + c);
      rowArr.push(rowCells[colLetter] ?? "");
    }
    rowsData.push(rowArr);
  }

  if (rowsData.length < 2) {
    throw new Error("XLSX file does not contain enough rows (header + records required).");
  }

  const header = rowsData[0].map((h) => h.trim().toLowerCase());
  const playerIdx = header.findIndex((h) => h === "player");
  const classIdx = header.findIndex((h) => h === "class");
  const titleIdx = header.findIndex((h) => h === "title");
  const gearScoreIdx = header.findIndex((h) => h === "gear score" || h === "gearscore");

  if (playerIdx === -1 || classIdx === -1) {
    throw new Error("Official XLSX export missing required 'Player' or 'Class' columns.");
  }

  const records: RawGuildExportRecord[] = [];

  for (let i = 1; i < rowsData.length; i++) {
    const cols = rowsData[i];
    const player = cols[playerIdx]?.trim();
    if (!player) continue;

    const rawClass = cols[classIdx]?.trim() || "Adventurer";
    const normalizedClass = normalizeSavedClassName(rawClass) || rawClass;
    const title = titleIdx !== -1 && cols[titleIdx] ? cols[titleIdx].trim() : "";
    const rawGear = gearScoreIdx !== -1 && cols[gearScoreIdx] ? cols[gearScoreIdx].trim() : "0";
    const gearScore = parseFloat(rawGear) || 0;

    records.push({
      player,
      rawClass,
      normalizedClass,
      title,
      gearScore,
      rowNumber: i + 1,
    });
  }

  return records;
}

/**
 * Universal export parser supporting both .csv and .xlsx.
 */
export function parseOfficialGuildExport(
  buffer: Buffer,
  filename: string
): { records: RawGuildExportRecord[]; fileInfo: GuildExportFileInfo } {
  const checksum = crypto.createHash("sha256").update(buffer).digest("hex");
  const isXlsx = filename.toLowerCase().endsWith(".xlsx") || (buffer.length > 4 && buffer.readUInt32LE(0) === 0x04034b50);
  const format = isXlsx ? "xlsx" : "csv";

  let records: RawGuildExportRecord[] = [];
  if (isXlsx) {
    records = parseGuildExportXlsx(buffer);
  } else {
    records = parseGuildExportCsv(buffer.toString("utf8"));
  }

  return {
    records,
    fileInfo: {
      filename,
      checksum,
      format,
      totalRecords: records.length,
      parsedAt: new Date().toISOString(),
    },
  };
}

export interface SqlMemberSnapshot {
  id: string;
  ign: string;
  main_class: string;
  role: string;
  status: "Active" | "Inactive";
  discord_id: string | null;
  discord_name: string | null;
  previous_igns: string[];
  currentGearScore: number;
  currentTitle?: string;
  currentHasUltimate?: boolean;
}

/**
 * Strips common clan tags, decorative unicode affixes, and spacing for suggested identity matching.
 */
export function stripAffixes(name: string): string {
  return name
    .replace(/^[〆爱ホ海上帝天使么\-_\[\]\s]+/, "")
    .replace(/[〆爱神様!\[\]\s]+$/, "")
    .replace(/^TRH_/i, "")
    .replace(/^\[GM\]\s*/i, "")
    .replace(/^[xX_]+/, "")
    .replace(/[\s\-_]/g, "")
    .toLowerCase();
}

/**
 * Returns true if two strings of length >= 4 differ by at most 1 edit
 * (1 substitution, 1 insertion, or 1 deletion — e.g. "vodca" vs "vodka").
 */
function isWithinOneEditDistance(a: string, b: string): boolean {
  if (!a || !b || a.length < 4 || b.length < 4) return false;
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;

  if (a.length === b.length) {
    let diffs = 0;
    for (let i = 0; i < a.length; i++) {
      if (a[i] !== b[i]) {
        diffs++;
        if (diffs > 1) return false;
      }
    }
    return diffs === 1;
  }

  const shorter = a.length < b.length ? a : b;
  const longer = a.length < b.length ? b : a;
  let i = 0;
  let j = 0;
  let skipped = false;
  while (i < shorter.length && j < longer.length) {
    if (shorter[i] === longer[j]) {
      i++;
      j++;
    } else {
      if (skipped) return false;
      skipped = true;
      j++;
    }
  }
  return true;
}

/**
 * Generates candidate suggestions for an unmatched CSV record against missing SQL members.
 */
export function findCandidateMatches(
  csvPlayer: string,
  csvClass: string,
  csvGearScore: number,
  missingSql: SqlMemberSnapshot[]
): SuggestedCandidate[] {
  const normCsv = csvPlayer.trim().toLowerCase();
  const strippedCsv = stripAffixes(csvPlayer);
  const candidates: SuggestedCandidate[] = [];

  for (const sql of missingSql) {
    const normSql = sql.ign.trim().toLowerCase();
    const strippedSql = stripAffixes(sql.ign);
    const classMatch = sql.main_class.trim().toLowerCase() === csvClass.trim().toLowerCase();
    const isJobDiff = !classMatch;

    // 0. Historical previous_igns match
    const prevMatch = (sql.previous_igns || []).find((p) => {
      const cleanP = (p || "").trim().toLowerCase();
      return cleanP && (cleanP === normCsv || stripAffixes(p) === strippedCsv);
    });
    if (prevMatch) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: isJobDiff
          ? `Matches Previous IGN "${prevMatch}" (${sql.main_class} -> ${csvClass})`
          : `Matches Previous IGN "${prevMatch}"`,
        confidence: classMatch ? "high" : "medium",
      });
      continue;
    }

    // 1. Case variation exact match
    if (normCsv === normSql) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: "Exact name with case difference",
        confidence: "high",
      });
      continue;
    }

    // 2. Stripped affixes exact match
    if (strippedCsv && strippedCsv === strippedSql) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: classMatch ? "Stripped Clan Tag (Same Job)" : "Stripped Clan Tag",
        confidence: classMatch ? "high" : "medium",
      });
      continue;
    }

    // 3. Spacing / Punctuation variant
    const punctCsv = normCsv.replace(/[\s\-_]/g, "");
    const punctSql = normSql.replace(/[\s\-_]/g, "");
    if (punctCsv === punctSql) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: "Spacing or Punctuation Variation",
        confidence: "high",
      });
      continue;
    }

    // 4. Letter I / L variant (e.g. PaIadin vs Paladin)
    if (strippedCsv.replace(/i/g, "l") === strippedSql.replace(/i/g, "l")) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: "Letter substitution variant (I / l)",
        confidence: "medium",
      });
      continue;
    }

    // 4b. 1-character spelling variant (e.g. -VODCA vs -VODKA)
    if (isWithinOneEditDistance(strippedCsv, strippedSql)) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: isJobDiff
          ? `1-Character Spelling Variant (${sql.main_class} -> ${csvClass})`
          : "1-Character Spelling Variant (Same Job)",
        confidence: classMatch ? "high" : "medium",
      });
      continue;
    }

    // 5. Substring / Prefix match with possible job change (allows 3-char prefix roots like -GIN -> -GINkapitan)
    if (
      (strippedCsv.length >= 4 && strippedSql.includes(strippedCsv)) ||
      (strippedSql.length >= 4 && strippedCsv.includes(strippedSql)) ||
      (strippedSql.length >= 3 && strippedCsv.startsWith(strippedSql)) ||
      (strippedCsv.length >= 3 && strippedSql.startsWith(strippedCsv))
    ) {
      candidates.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        matchReason: isJobDiff
          ? `Possible Rename & Job Change (${sql.main_class} -> ${csvClass})`
          : "Name Substring Match (Same Job)",
        confidence: "medium",
      });
      continue;
    }
  }

  const rankMap = { high: 0, medium: 1, low: 2 };
  candidates.sort((a, b) => rankMap[a.confidence] - rankMap[b.confidence]);
  return candidates;
}

/**
 * Compares parsed export records against current Supabase SQL members and approved stats,
 * integrating operator resolution decisions for unmatched entries.
 */
export function compareExportWithSql(
  records: RawGuildExportRecord[],
  sqlMembers: SqlMemberSnapshot[],
  fileInfo: GuildExportFileInfo,
  resolutions?: ImportResolutions
): GuildImportPreview {
  const activeSqlByNorm = new Map<string, SqlMemberSnapshot>();
  const inactiveSqlByNorm = new Map<string, SqlMemberSnapshot>();
  const activeSqlById = new Map<string, SqlMemberSnapshot>();
  const inactiveSqlById = new Map<string, SqlMemberSnapshot>();

  for (const m of sqlMembers) {
    const cleanIgn = m.ign.trim().toLowerCase();
    if (m.status === "Active") {
      activeSqlByNorm.set(cleanIgn, m);
      activeSqlById.set(m.id, m);
    } else {
      inactiveSqlByNorm.set(cleanIgn, m);
      inactiveSqlById.set(m.id, m);
    }
  }

  const previewRows: PreviewRow[] = [];
  const matchedActiveMemberIds = new Set<string>();
  let kicmarsResolvedInfo: { csvName: string; sqlName: string; memberId: string } | undefined;

  let unchangedCount = 0;
  let updatedCount = 0;
  let newCount = 0;
  let returningCount = 0;
  let conflictCount = 0;
  let resolvedRenamesCount = 0;
  let unresolvedCount = 0;

  const unmatchedCsvRecords: UnmatchedCsvRecord[] = [];
  const initialMissingSql = sqlMembers.filter((m) => m.status === "Active");

  // First Pass: Find exact matches and pre-confirmed alias (〆KIC〆 = KICMARS)
  const remainingCsvRecords: RawGuildExportRecord[] = [];

  for (const rec of records) {
    const pNorm = rec.player.trim().toLowerCase();
    const aliasTarget = KNOWN_MEMBER_ALIASES[pNorm];

    let targetMember: SqlMemberSnapshot | undefined = activeSqlByNorm.get(pNorm);

    // Verified Pre-Confirmed Alias Check: 〆KIC〆 -> KICMARS
    if (!targetMember && aliasTarget) {
      targetMember = activeSqlByNorm.get(aliasTarget);
      if (targetMember) {
        kicmarsResolvedInfo = {
          csvName: rec.player,
          sqlName: targetMember.ign,
          memberId: targetMember.id,
        };
      }
    }

    if (targetMember) {
      matchedActiveMemberIds.add(targetMember.id);
      const diffs: MemberDiff[] = [];

      if (rec.player.trim() !== targetMember.ign.trim()) {
        diffs.push({ field: "ign", oldValue: targetMember.ign, newValue: rec.player });
      }
      if (rec.normalizedClass.trim().toLowerCase() !== targetMember.main_class.trim().toLowerCase()) {
        diffs.push({ field: "class", oldValue: targetMember.main_class, newValue: rec.normalizedClass });
      }
      if (Math.abs(rec.gearScore - targetMember.currentGearScore) > 0.01) {
        diffs.push({ field: "gearScore", oldValue: targetMember.currentGearScore, newValue: rec.gearScore });
      }
      if (
        targetMember.currentTitle !== undefined &&
        rec.title.trim() !== "" &&
        rec.title.trim().toLowerCase() !== (targetMember.currentTitle || "").trim().toLowerCase()
      ) {
        diffs.push({ field: "title", oldValue: targetMember.currentTitle || "None", newValue: rec.title.trim() });
      }
      if (
        targetMember.currentHasUltimate !== undefined &&
        !targetMember.currentHasUltimate &&
        isTrailblazerOrHigherTitle(rec.title)
      ) {
        diffs.push({ field: "hasUltimate", oldValue: "Locked", newValue: "Unlocked" });
      }

      if (diffs.length > 0) {
        previewRows.push({
          player: rec.player,
          rawClass: rec.rawClass,
          normalizedClass: rec.normalizedClass,
          title: rec.title,
          gearScore: rec.gearScore,
          classification: "updated",
          memberId: targetMember.id,
          existingIgn: targetMember.ign,
          discordId: targetMember.discord_id,
          discordName: targetMember.discord_name,
          diffs,
          notes: aliasTarget ? `Verified operator alias match (${targetMember.ign} -> ${rec.player})` : undefined,
        });
        updatedCount++;
      } else {
        previewRows.push({
          player: rec.player,
          rawClass: rec.rawClass,
          normalizedClass: rec.normalizedClass,
          title: rec.title,
          gearScore: rec.gearScore,
          classification: "unchanged",
          memberId: targetMember.id,
          existingIgn: targetMember.ign,
          discordId: targetMember.discord_id,
          discordName: targetMember.discord_name,
          diffs: [],
        });
        unchangedCount++;
      }
    } else {
      remainingCsvRecords.push(rec);
    }
  }

  // Second Pass: Process Unmatched CSV records against Operator Decisions or Suggestions
  const candidateMissingSql = initialMissingSql.filter((m) => !matchedActiveMemberIds.has(m.id));

  for (const rec of remainingCsvRecords) {
    const decision = resolutions?.csvDecisions?.[rec.player];
    const suggestions = findCandidateMatches(rec.player, rec.normalizedClass, rec.gearScore, candidateMissingSql);
    const matchedInactiveSql = inactiveSqlByNorm.get(rec.player.trim().toLowerCase());
    const inactiveCandidate: InactiveMemberCandidate | undefined = matchedInactiveSql
      ? {
          memberId: matchedInactiveSql.id,
          ign: matchedInactiveSql.ign,
          mainClass: matchedInactiveSql.main_class,
          currentGearScore: matchedInactiveSql.currentGearScore,
          discordId: matchedInactiveSql.discord_id,
          discordName: matchedInactiveSql.discord_name,
        }
      : undefined;

    if (decision?.action === "reactivate") {
      const targetInactive =
        (decision.targetMemberId ? inactiveSqlById.get(decision.targetMemberId) : undefined) ||
        matchedInactiveSql;
      if (targetInactive) {
        returningCount++;
        updatedCount++;
        const diffs: MemberDiff[] = [
          { field: "status", oldValue: "Inactive", newValue: "Active" },
        ];
        if (rec.player.trim() !== targetInactive.ign.trim()) {
          diffs.push({ field: "ign", oldValue: targetInactive.ign, newValue: rec.player });
        }
        if (rec.normalizedClass.trim().toLowerCase() !== targetInactive.main_class.trim().toLowerCase()) {
          diffs.push({ field: "class", oldValue: targetInactive.main_class, newValue: rec.normalizedClass });
        }
        if (Math.abs(rec.gearScore - targetInactive.currentGearScore) > 0.01) {
          diffs.push({ field: "gearScore", oldValue: targetInactive.currentGearScore, newValue: rec.gearScore });
        }
        if (
          targetInactive.currentTitle !== undefined &&
          rec.title.trim() !== "" &&
          rec.title.trim().toLowerCase() !== (targetInactive.currentTitle || "").trim().toLowerCase()
        ) {
          diffs.push({ field: "title", oldValue: targetInactive.currentTitle || "None", newValue: rec.title.trim() });
        }
        if (
          targetInactive.currentHasUltimate !== undefined &&
          !targetInactive.currentHasUltimate &&
          isTrailblazerOrHigherTitle(rec.title)
        ) {
          diffs.push({ field: "hasUltimate", oldValue: "Locked", newValue: "Unlocked" });
        }

        previewRows.push({
          player: rec.player,
          rawClass: rec.rawClass,
          normalizedClass: rec.normalizedClass,
          title: rec.title,
          gearScore: rec.gearScore,
          classification: "updated",
          memberId: targetInactive.id,
          existingIgn: targetInactive.ign,
          discordId: targetInactive.discord_id,
          discordName: targetInactive.discord_name,
          diffs,
          notes: `Admin-approved reactivation (${targetInactive.ign}: Inactive -> Active)`,
        });
        unmatchedCsvRecords.push({
          player: rec.player,
          rawClass: rec.rawClass,
          normalizedClass: rec.normalizedClass,
          title: rec.title,
          gearScore: rec.gearScore,
          rowNumber: rec.rowNumber,
          suggestedCandidates: suggestions,
          inactiveMatch: inactiveCandidate,
          resolution: { action: "reactivate", targetMemberId: targetInactive.id, targetIgn: targetInactive.ign },
        });
        continue;
      }
    }

    if (decision?.action === "rename" && decision.targetMemberId) {
      const targetMember = activeSqlById.get(decision.targetMemberId);
      if (targetMember && !matchedActiveMemberIds.has(targetMember.id)) {
        matchedActiveMemberIds.add(targetMember.id);
        resolvedRenamesCount++;
        const diffs: MemberDiff[] = [
          { field: "ign", oldValue: targetMember.ign, newValue: rec.player },
        ];
        if (rec.normalizedClass.trim().toLowerCase() !== targetMember.main_class.trim().toLowerCase()) {
          diffs.push({ field: "class", oldValue: targetMember.main_class, newValue: rec.normalizedClass });
        }
        if (Math.abs(rec.gearScore - targetMember.currentGearScore) > 0.01) {
          diffs.push({ field: "gearScore", oldValue: targetMember.currentGearScore, newValue: rec.gearScore });
        }
        if (
          targetMember.currentTitle !== undefined &&
          rec.title.trim() !== "" &&
          rec.title.trim().toLowerCase() !== (targetMember.currentTitle || "").trim().toLowerCase()
        ) {
          diffs.push({ field: "title", oldValue: targetMember.currentTitle || "None", newValue: rec.title.trim() });
        }
        if (
          targetMember.currentHasUltimate !== undefined &&
          !targetMember.currentHasUltimate &&
          isTrailblazerOrHigherTitle(rec.title)
        ) {
          diffs.push({ field: "hasUltimate", oldValue: "Locked", newValue: "Unlocked" });
        }

        previewRows.push({
          player: rec.player,
          rawClass: rec.rawClass,
          normalizedClass: rec.normalizedClass,
          title: rec.title,
          gearScore: rec.gearScore,
          classification: "updated",
          memberId: targetMember.id,
          existingIgn: targetMember.ign,
          discordId: targetMember.discord_id,
          discordName: targetMember.discord_name,
          diffs,
          notes: `Operator-verified rename (${targetMember.ign} -> ${rec.player})`,
        });
        updatedCount++;
        unmatchedCsvRecords.push({
          player: rec.player,
          rawClass: rec.rawClass,
          normalizedClass: rec.normalizedClass,
          title: rec.title,
          gearScore: rec.gearScore,
          rowNumber: rec.rowNumber,
          suggestedCandidates: suggestions,
          inactiveMatch: inactiveCandidate,
          resolution: { action: "rename", targetMemberId: targetMember.id, targetIgn: targetMember.ign },
        });
        continue;
      }
    }

    if (decision?.action === "new_member") {
      newCount++;
      previewRows.push({
        player: rec.player,
        rawClass: rec.rawClass,
        normalizedClass: rec.normalizedClass,
        title: rec.title,
        gearScore: rec.gearScore,
        classification: "new",
        diffs: [],
        notes: `Confirmed new guild recruit.`,
      });
      unmatchedCsvRecords.push({
        player: rec.player,
        rawClass: rec.rawClass,
        normalizedClass: rec.normalizedClass,
        title: rec.title,
        gearScore: rec.gearScore,
        rowNumber: rec.rowNumber,
        suggestedCandidates: suggestions,
        inactiveMatch: inactiveCandidate,
        resolution: { action: "new_member" },
      });
      continue;
    }

    // Unresolved CSV Record
    unresolvedCount++;
    previewRows.push({
      player: rec.player,
      rawClass: rec.rawClass,
      normalizedClass: rec.normalizedClass,
      title: rec.title,
      gearScore: rec.gearScore,
      classification: "unresolved",
      diffs: [],
      notes: inactiveCandidate
        ? `Matches Inactive SQL member "${inactiveCandidate.ign}" — awaiting Admin confirmation to set Active.`
        : `Unmatched CSV entry requiring operator resolution.`,
    });
    unmatchedCsvRecords.push({
      player: rec.player,
      rawClass: rec.rawClass,
      normalizedClass: rec.normalizedClass,
      title: rec.title,
      gearScore: rec.gearScore,
      rowNumber: rec.rowNumber,
      suggestedCandidates: suggestions,
      inactiveMatch: inactiveCandidate,
      resolution: { action: "unresolved" },
    });
  }

  // Third Pass: Process Missing SQL members
  const missingSqlRecords: MissingSqlRecord[] = [];
  let proposedInactiveCount = 0;

  for (const sql of candidateMissingSql) {
    if (matchedActiveMemberIds.has(sql.id)) continue;

    const missingDecision = resolutions?.missingDecisions?.[sql.id];
    const candidateCsvMatches = unmatchedCsvRecords.map((c) => ({
      csvPlayer: c.player,
      csvClass: c.normalizedClass,
      csvGearScore: c.gearScore,
      matchReason: stripAffixes(c.player) === stripAffixes(sql.ign) ? "Matching Affix Root" : "Available Unmatched",
    }));

    if (missingDecision?.action === "proposed_inactive") {
      proposedInactiveCount++;
      previewRows.push({
        player: sql.ign,
        rawClass: sql.main_class,
        normalizedClass: sql.main_class,
        title: "",
        gearScore: sql.currentGearScore,
        classification: "missing",
        memberId: sql.id,
        existingIgn: sql.ign,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        diffs: [{ field: "status", oldValue: "Active", newValue: "Inactive" }],
        notes: "Missing from export; operator proposed Inactive status.",
      });
      missingSqlRecords.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        previousIgns: sql.previous_igns || [],
        suggestedCsvCandidates: candidateCsvMatches,
        resolution: { action: "proposed_inactive" },
      });
    } else {
      unresolvedCount++;
      previewRows.push({
        player: sql.ign,
        rawClass: sql.main_class,
        normalizedClass: sql.main_class,
        title: "",
        gearScore: sql.currentGearScore,
        classification: "unresolved",
        memberId: sql.id,
        existingIgn: sql.ign,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        diffs: [],
        notes: "Active in SQL but missing from export (unresolved).",
      });
      missingSqlRecords.push({
        memberId: sql.id,
        ign: sql.ign,
        mainClass: sql.main_class,
        currentGearScore: sql.currentGearScore,
        discordId: sql.discord_id,
        discordName: sql.discord_name,
        previousIgns: sql.previous_igns || [],
        suggestedCsvCandidates: candidateCsvMatches,
        resolution: { action: "unresolved" },
      });
    }
  }

  const currentActiveSqlCount = initialMissingSql.length;
  const expectedFinalActiveCount = currentActiveSqlCount - proposedInactiveCount + newCount + returningCount;
  const allResolved = unresolvedCount === 0;
  const canConfirm = allResolved && expectedFinalActiveCount <= 150;

  return {
    success: true,
    fileInfo,
    summary: {
      totalInExport: records.length,
      matchedCount: matchedActiveMemberIds.size,
      unchangedCount,
      updatedCount,
      newCount,
      returningCount,
      missingCount: missingSqlRecords.length,
      conflictCount,
      resolvedRenamesCount,
      unresolvedCount,
      currentActiveSqlCount,
      expectedFinalActiveCount,
      canConfirm,
    },
    rows: previewRows,
    unmatchedCsvRecords,
    missingSqlRecords,
    kicmarsResolved: kicmarsResolvedInfo,
  };
}
