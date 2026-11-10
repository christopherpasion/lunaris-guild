import type { ClassName, Member, RoleName, StatBlock } from "@/src/types";

const spreadsheetId = "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE";
const databaseSheetId = "146571883";

type GoogleVisualizationCell = {
  v?: string | number | boolean | null;
  f?: string;
};

type GoogleVisualizationResponse = {
  table?: {
    cols?: Array<{ label?: string }>;
    rows?: Array<{ c?: Array<GoogleVisualizationCell | null> }>;
  };
};

const classMap: Record<string, ClassName> = {
  "lord knight": "Lord Knight",
  paladin: "Paladin",
  "high wizard": "High Wizard",
  professor: "Professor",
  druid: "Druid",
  sniper: "Sniper",
  bard: "Bard",
  clown: "Bard",
  dancer: "Dancer",
  "high priest": "High Priest",
  champion: "Champion",
  "assassin x": "Assassin X",
  stalker: "Stalker",
  whitesmith: "Whitesmith",
  creator: "Creator",
  rebel: "Rebel"
};

function normalizeHeader(value: string) {
  return value.trim().toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function toNumber(value: unknown) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value !== "string") return 0;
  const parsed = Number(value.replace(/[% ,]/g, ""));
  return Number.isFinite(parsed) ? parsed : 0;
}

function getCellValue(cell: GoogleVisualizationCell | null | undefined) {
  if (!cell) return "";
  return cell.v ?? cell.f ?? "";
}

function getRole(className: ClassName, sheetRole: string): RoleName {
  if (className === "High Priest") return "Healer";
  if (className === "Lord Knight" || className === "Paladin" || className === "Whitesmith") {
    return "All-Rounder";
  }
  if (sheetRole.trim().toUpperCase() === "UTILITY") return "Support";
  return "DPS";
}

function makeStats(row: Record<string, unknown>): StatBlock {
  const hp = toNumber(row.hp);
  const def = toNumber(row.def);
  const mdef = toNumber(row.mdef);
  return {
    gearRating: toNumber(row["gear rating"]),
    hp,
    maxHp: hp,
    patk: toNumber(row["base atk"]),
    matk: toNumber(row["base matk"]),
    defense: def,
    pdef: def,
    magicDefense: mdef,
    mdef: mdef,
    physicalDamageBonus: toNumber(row["pdmg bonus"]),
    magicDamageBonus: toNumber(row["mdmg bonus"]),
    physicalAttackPercent: toNumber(row["patk"]),
    magicAttackPercent: toNumber(row["matk"]),
    demiHumanDamage: toNumber(row["demi human dmg"]),
    mediumDamage: toNumber(row["medium dmg"]),
    physicalDamageReduction: toNumber(row["pdmg red"]),
    magicDamageReduction: toNumber(row["mdmg red"]),
    mediumReduction: toNumber(row["medium red"]),
    demiHumanReduction: toNumber(row["d human red"])
  };
}

function parseVisualizationPayload(raw: string): GoogleVisualizationResponse {
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");
  if (start < 0 || end < start) throw new Error("Google Sheets returned an invalid response.");
  return JSON.parse(raw.slice(start, end + 1)) as GoogleVisualizationResponse;
}

export async function fetchGoogleSheetMembers(): Promise<Member[]> {
  const queryUrl = new URL(`https://docs.google.com/spreadsheets/d/${spreadsheetId}/gviz/tq`);
  queryUrl.searchParams.set("tqx", "out:json");
  queryUrl.searchParams.set("gid", databaseSheetId);

  const response = await fetch(queryUrl, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(
      `Google Sheets request failed with ${response.status}. Use Supabase database for member records.`
    );
  }

  const payload = parseVisualizationPayload(await response.text());
  const columns = payload.table?.cols ?? [];
  const rows = payload.table?.rows ?? [];
  const headers = columns.map((column) => normalizeHeader(column.label ?? ""));
  const seen = new Set<string>();
  const members: Member[] = [];

  rows.forEach((sourceRow) => {
    const row = Object.fromEntries(
      headers.map((header, index) => [header, getCellValue(sourceRow.c?.[index])])
    );
    const ign = String(row.ign ?? "").trim();
    const sourceClass = String(row.class ?? "").trim();
    const mainClass = classMap[sourceClass.toLowerCase()];
    const duplicateKey = ign.toLowerCase();
    if (!ign || !mainClass || seen.has(duplicateKey)) return;
    seen.add(duplicateKey);

    const stats = makeStats(row);
    const gearRating = stats.gearRating ?? 0;
    const ultVal = String(row["ultimate skills"] ?? "").trim().toUpperCase();
    const hasUltimate = ultVal === "TRUE" || ultVal === "YES" || ultVal === "1" || row["ultimate skills"] === true;

    // B20-F07: Preserve authoritative member ID if present; use stable deterministic ID otherwise
    const rawId = row.id ?? row.uuid ?? row.member_id ?? row["member id"];
    const memberId =
      rawId && String(rawId).trim()
        ? String(rawId).trim()
        : `sheet-member-${encodeURIComponent(duplicateKey)}`;

    // B20-F07: Parse rank without silent elevation to officer
    const rawRank = String(row.rank ?? "").trim();
    const VALID_RANKS = ["Guild Leader", "Officer", "Core", "Member", "Trial", "Leadership"];
    const rank: any = VALID_RANKS.includes(rawRank) ? rawRank : "Member";

    // B20-F07: Preserve attendance score (including legitimate 0)
    const rawAtt = row["attendance score"] ?? row["attendance"] ?? row["attendance rate"];
    let attendanceScore = 100;
    if (rawAtt !== undefined && rawAtt !== null && String(rawAtt).trim() !== "") {
      const parsedAtt = toNumber(rawAtt);
      if (Number.isFinite(parsedAtt)) {
        attendanceScore = Math.max(0, Math.min(100, parsedAtt));
      }
    }

    const rawStatus = String(row.status ?? "Active").trim();
    const isInactive =
      rawStatus.toLowerCase().includes("inactive") ||
      rawStatus.toLowerCase().includes("retired") ||
      rawStatus.toLowerCase().includes("left");
    const status = isInactive ? "Inactive" : "Active";

    members.push({
      id: memberId,
      ign,
      discord: row.discord === true ? "Linked" : String(row.discord ?? "").trim(),
      discordId: "",
      mainClass,
      buildType: String(row.build ?? "").trim() || sourceClass,
      joinDate: "",
      rank,
      status,
      mainTeamAssignment: "Bench",
      notes: `Google Sheets class: ${sourceClass}`,
      role: getRole(mainClass, String(row.role ?? "")),
      stats,
      attendanceScore,
      allocationScore: toNumber(row["allocation score"] ?? row["allocation"]),
      performanceScore: Math.max(0, Math.min(100, Math.round((gearRating / 80000) * 100))),
      hasUltimate
    });
  });

  if (members.length === 0) throw new Error("No compatible member rows were found in the DB sheet.");
  return members;
}

export const googleSheetDatabase = {
  spreadsheetId,
  sheetId: databaseSheetId,
  sheetName: "DB"
};
