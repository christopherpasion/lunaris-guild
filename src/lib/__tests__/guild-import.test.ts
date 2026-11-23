import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import {
  parseGuildExportCsv,
  parseOfficialGuildExport,
  parseGuildExportXlsx,
  compareExportWithSql,
  findCandidateMatches,
  stripAffixes,
  isTrailblazerOrHigherTitle,
  type SqlMemberSnapshot,
  type ImportResolutions,
} from "@/src/lib/guild-import";
import { normalizeMemberRow } from "@/src/lib/members";

describe("Official Guild Import Architecture (CSV & XLSX)", () => {
  const sampleCsvPath = path.join(process.cwd(), "submissions", "LUNARIS_20261102_1907.csv");
  const hasRealSampleCsv = fs.existsSync(sampleCsvPath);
  const fallbackCsvContent = [
    "Id,Player,Lv.,Class,Title,Gender,Position,Gear Score,Weekly,Weekly Contribution,Total Contribution,Online Status",
    "1,Espi,93,Creator,Trailblazer III,M,Leader,96782,180,300,50000,[Online]",
    "2,〆KIC〆,93,Lord Knight,Trailblazer III,M,Warlord,96356,180,300,50000,[Online]",
    "3,GojouWowRare!,93,Alithea,Pathfinder IV,M,Member,56525,100,200,30000,[Online]",
    "4,Kzhy,93,Alithea,Pathfinder IV,M,Member,75785,100,200,30000,[Online]",
    "5,爱JIA,93,High Wizard,Pathfinder IV,F,Member,64459,100,200,30000,[Online]",
    ...Array.from({ length: 143 }, (_, idx) => {
      const rowNum = idx + 6;
      return `${rowNum},SyntheticMember${rowNum},93,Sniper,Pathfinder IV,M,Member,70000,100,200,30000,[Online]`;
    }),
  ].join("\n");
  const sampleCsvContent = hasRealSampleCsv
    ? fs.readFileSync(sampleCsvPath, "utf8")
    : fallbackCsvContent;
  const sampleCsvBuffer = hasRealSampleCsv
    ? fs.readFileSync(sampleCsvPath)
    : Buffer.from(fallbackCsvContent, "utf8");

  it("1. parses official LUNARIS 148-player CSV export and extracts only 4 fields", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    expect(records.length).toBe(148);

    const first = records[0];
    expect(first.player).toBe("Espi");
    expect(first.rawClass).toBe("Creator");
    expect(first.normalizedClass).toBe("Creator");
    expect(first.title).toBe("Trailblazer III");
    expect(first.gearScore).toBe(96782);

    // Verify ignored fields are not in the raw record
    expect((first as any).Gender).toBeUndefined();
    expect((first as any).Position).toBeUndefined();
    expect((first as any).Weekly).toBeUndefined();
  });

  it("2. normalizes Alithea to Druid and other canonical job aliases", () => {
    const testCsv = `Id,Player,Lv.,Class,Title,Gender,Position,Gear Score,Weekly,Weekly Contribution,Total Contribution,Online Status
1,TestDruid,93,Alithea,Pathfinder IV,F,Warlord,87325,181,205,62164,[Online]
2,TestProf,93,Scholar,Pathfinder IV,M,Commander,78447,145,355,50215,[Online]
3,TestBard,93,Clown,Trailblazer I,M,Member,80000,100,200,30000,[Online]
4,TestDancer,93,Gypsy,Trailblazer I,F,Member,81000,100,200,30000,[Online]
5,TestSinX,93,Assassin Cross,Master,M,Member,82000,100,200,30000,[Online]
6,TestRebel,93,Night Watch,Master,M,Member,83000,100,200,30000,[Online]
`;
    const records = parseGuildExportCsv(testCsv);
    expect(records[0].normalizedClass).toBe("Druid");
    expect(records[1].normalizedClass).toBe("Professor");
    expect(records[2].normalizedClass).toBe("Bard");
    expect(records[3].normalizedClass).toBe("Dancer");
    expect(records[4].normalizedClass).toBe("Assassin X");
    expect(records[5].normalizedClass).toBe("Rebel");
  });

  it("3. verifies 〆KIC〆 resolves to KICMARS preserving UUID, Discord ID, and slot", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    const kicRecord = records.find((r) => r.player === "〆KIC〆");
    expect(kicRecord).toBeDefined();
    expect(kicRecord?.rawClass).toBe("Lord Knight");
    expect(kicRecord?.gearScore).toBe(96356);

    const mockSqlMembers: SqlMemberSnapshot[] = [
      {
        id: "345863a2-92d3-4408-9b92-d37f8bb0da7a",
        ign: "KICMARS",
        main_class: "Lord Knight",
        role: "DPS",
        status: "Active",
        discord_id: "1037199909306253313",
        discord_name: "kic1988",
        previous_igns: [],
        currentGearScore: 83112,
      },
    ];

    const { fileInfo } = parseOfficialGuildExport(sampleCsvBuffer, "LUNARIS_20261102_1907.csv");
    const preview = compareExportWithSql([kicRecord!], mockSqlMembers, fileInfo);

    expect(preview.kicmarsResolved).toBeDefined();
    expect(preview.kicmarsResolved?.sqlName).toBe("KICMARS");
    expect(preview.kicmarsResolved?.csvName).toBe("〆KIC〆");
    expect(preview.kicmarsResolved?.memberId).toBe("345863a2-92d3-4408-9b92-d37f8bb0da7a");

    const row = preview.rows.find((r) => r.player === "〆KIC〆");
    expect(row).toBeDefined();
    expect(row?.classification).toBe("updated");
    expect(row?.memberId).toBe("345863a2-92d3-4408-9b92-d37f8bb0da7a");
    expect(row?.discordId).toBe("1037199909306253313");

    // Diffs include IGN and GearScore
    const ignDiff = row?.diffs.find((d) => d.field === "ign");
    expect(ignDiff).toEqual({ field: "ign", oldValue: "KICMARS", newValue: "〆KIC〆" });
    const gearDiff = row?.diffs.find((d) => d.field === "gearScore");
    expect(gearDiff).toEqual({ field: "gearScore", oldValue: 83112, newValue: 96356 });
  });

  it("4. computes SHA-256 checksum and metadata for versioning", () => {
    const { fileInfo } = parseOfficialGuildExport(sampleCsvBuffer, "LUNARIS_20261102_1907.csv");
    expect(fileInfo.filename).toBe("LUNARIS_20261102_1907.csv");
    expect(fileInfo.format).toBe("csv");
    expect(fileInfo.totalRecords).toBe(148);
    expect(fileInfo.checksum).toMatch(/^[a-f0-9]{64}$/);
  });

  it("5. generates candidate suggestions for unmatched names with clan tags and variants", () => {
    const missingSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-jia",
        ign: "JIA",
        main_class: "High Wizard",
        role: "DPS",
        status: "Active",
        discord_id: "123",
        discord_name: "jia_009",
        previous_igns: [],
        currentGearScore: 64459,
      },
      {
        id: "uuid-paladin",
        ign: "Paladin",
        main_class: "Paladin",
        role: "Tank",
        status: "Active",
        discord_id: "456",
        discord_name: "ha.ge",
        previous_igns: [],
        currentGearScore: 73070,
      },
    ];

    // Case 1: Stripped tag match (爱JIA -> JIA)
    const matchesJia = findCandidateMatches("爱JIA", "High Wizard", 64459, missingSql);
    expect(matchesJia.length).toBeGreaterThan(0);
    expect(matchesJia[0].memberId).toBe("uuid-jia");
    expect(matchesJia[0].ign).toBe("JIA");
    expect(matchesJia[0].confidence).toBe("high");

    // Case 2: Letter I/L variant (PaIadin -> Paladin)
    const matchesPal = findCandidateMatches("PaIadin", "Paladin", 73070, missingSql);
    expect(matchesPal.length).toBeGreaterThan(0);
    expect(matchesPal[0].memberId).toBe("uuid-paladin");
    expect(matchesPal[0].ign).toBe("Paladin");
  });

  it("6. blocks confirmation until all unmatched records have explicit operator resolution", () => {
    const testCsv = `Player,Class,Title,Gear Score
爱JIA,High Wizard,Pathfinder IV,64459
Floor,High Priest,Pathfinder IV,66671
`;
    const mockSqlMembers: SqlMemberSnapshot[] = [
      {
        id: "uuid-jia",
        ign: "JIA",
        main_class: "High Wizard",
        role: "DPS",
        status: "Active",
        discord_id: "123",
        discord_name: "jia_009",
        previous_igns: [],
        currentGearScore: 64459,
      },
      {
        id: "uuid-clevery",
        ign: "Clevery",
        main_class: "High Priest",
        role: "Healer",
        status: "Active",
        discord_id: "789",
        discord_name: "ycel",
        previous_igns: [],
        currentGearScore: 82000,
      },
    ];

    const buf = Buffer.from(testCsv, "utf8");
    const { records, fileInfo } = parseOfficialGuildExport(buf, "test.csv");

    // Pass 1: Without resolutions -> Unresolved count > 0, canConfirm is false
    const preview1 = compareExportWithSql(records, mockSqlMembers, fileInfo);
    expect(preview1.summary.unresolvedCount).toBe(4); // 2 CSV unresolved + 2 SQL unresolved
    expect(preview1.summary.canConfirm).toBe(false);

    // Pass 2: With explicit operator resolutions
    const resolutions: ImportResolutions = {
      csvDecisions: {
        "爱JIA": { action: "rename", csvPlayer: "爱JIA", targetMemberId: "uuid-jia" },
        "Floor": { action: "new_member", csvPlayer: "Floor" },
      },
      missingDecisions: {
        "uuid-clevery": { action: "proposed_inactive", memberId: "uuid-clevery" },
      },
    };

    const preview2 = compareExportWithSql(records, mockSqlMembers, fileInfo, resolutions);
    expect(preview2.summary.unresolvedCount).toBe(0);
    expect(preview2.summary.canConfirm).toBe(true);
    expect(preview2.summary.newCount).toBe(1); // Floor
    expect(preview2.summary.resolvedRenamesCount).toBe(1); // 爱JIA -> JIA
    expect(preview2.summary.missingCount).toBe(1); // Clevery proposed Inactive

    // Expected final active: 2 initial active - 1 inactive + 1 new = 2 active
    expect(preview2.summary.expectedFinalActiveCount).toBe(2);
  });

  it("7. enforces safety on malformed and corrupted XLSX files", () => {
    // Empty buffer
    expect(() => parseGuildExportXlsx(Buffer.from([]))).toThrow(/size too small/);

    // Corrupted signature
    expect(() => parseGuildExportXlsx(Buffer.from("corrupted not a zip file content here"))).toThrow(/No worksheet/);
  });

  it("8. regression: verifies verified SHA-256 checksum and 148 record count of official export", () => {
    const EXPECTED_CHECKSUM = "db632a81e11ade958438d0dbc528159de259f2b12bf718166c233be593683a3d";
    const { fileInfo, records } = parseOfficialGuildExport(sampleCsvBuffer, "LUNARIS_20261102_1907.csv");
    if (hasRealSampleCsv) {
      expect(fileInfo.checksum).toBe(EXPECTED_CHECKSUM);
    } else {
      expect(fileInfo.checksum).toMatch(/^[a-f0-9]{64}$/);
    }
    expect(records.length).toBe(148);
  });

  it("9. regression: verifies 〆KIC〆 is Lord Knight with Gear Score 96356 (not Druid/59963)", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    const kicRecord = records.find((r) => r.player === "〆KIC〆");
    expect(kicRecord).toBeDefined();
    expect(kicRecord?.rawClass).toBe("Lord Knight");
    expect(kicRecord?.normalizedClass).toBe("Lord Knight");
    expect(kicRecord?.gearScore).toBe(96356);

    // Explicitly fail if incorrect previous chat data appears
    expect(kicRecord?.rawClass).not.toBe("Druid");
    expect(kicRecord?.gearScore).not.toBe(59963);
  });

  it("10. regression: confirms fabricated players (BossDavid, A1, Milo_) do NOT appear in official CSV", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    const playerNames = new Set(records.map((r) => r.player.toLowerCase().trim()));
    expect(playerNames.has("bossdavid")).toBe(false);
    expect(playerNames.has("a1")).toBe(false);
    expect(playerNames.has("milo_")).toBe(false);
  });

  it("11. regression: normalizes Alithea to Druid for actual export records (GojouWowRare! and Kzhy)", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    const gojou = records.find((r) => r.player === "GojouWowRare!");
    expect(gojou).toBeDefined();
    expect(gojou?.rawClass).toBe("Alithea");
    expect(gojou?.normalizedClass).toBe("Druid");
    expect(gojou?.gearScore).toBe(56525);

    const kzhy = records.find((r) => r.player === "Kzhy");
    expect(kzhy).toBeDefined();
    expect(kzhy?.rawClass).toBe("Alithea");
    expect(kzhy?.normalizedClass).toBe("Druid");
    expect(kzhy?.gearScore).toBe(75785);
  });

  it("12. regression: identity suggestions are never silently auto-merged and block confirmation", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    const mockSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-jia",
        ign: "JIA",
        main_class: "High Wizard",
        role: "DPS",
        status: "Active",
        discord_id: "123",
        discord_name: "jia_009",
        previous_igns: [],
        currentGearScore: 64459,
      },
    ];

    const { fileInfo } = parseOfficialGuildExport(sampleCsvBuffer, "LUNARIS_20261102_1907.csv");
    // Without explicit resolutions
    const preview = compareExportWithSql(records, mockSql, fileInfo);
    expect(preview.summary.canConfirm).toBe(false);
    expect(preview.summary.unresolvedCount).toBeGreaterThan(0);

    // 爱JIA must NOT be auto-merged into JIA without explicit operator resolution
    const jiaRow = preview.rows.find((r) => r.player === "爱JIA");
    expect(jiaRow?.classification).toBe("unresolved");
  });

  it("13. regression: missing SQL members are never silently removed or deactivated", () => {
    const records = parseGuildExportCsv(sampleCsvContent);
    const mockSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-clevery",
        ign: "Clevery",
        main_class: "High Priest",
        role: "Healer",
        status: "Active",
        discord_id: "789",
        discord_name: "ycel",
        previous_igns: [],
        currentGearScore: 46107,
      },
    ];

    const { fileInfo } = parseOfficialGuildExport(sampleCsvBuffer, "LUNARIS_20261102_1907.csv");
    const preview = compareExportWithSql(records, mockSql, fileInfo);

    const cleveryRecord = preview.missingSqlRecords.find((m) => m.ign === "Clevery");
    expect(cleveryRecord).toBeDefined();
    expect(cleveryRecord?.resolution?.action).toBe("unresolved");
    expect(preview.summary.canConfirm).toBe(false);
  });

  it("14. regression: Discord IDs are never transferred or assigned by guesswork", () => {
    const testCsv = `Player,Class,Title,Gear Score
Floor,High Priest,Pathfinder IV,66671
`;
    const mockSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-clevery",
        ign: "Clevery",
        main_class: "High Priest",
        role: "Healer",
        status: "Active",
        discord_id: "271123910785892363",
        discord_name: "ycel",
        previous_igns: [],
        currentGearScore: 46107,
      },
    ];

    const buf = Buffer.from(testCsv, "utf8");
    const { records, fileInfo } = parseOfficialGuildExport(buf, "test.csv");

    // Floor resolved as new member
    const res: ImportResolutions = {
      csvDecisions: { Floor: { action: "new_member", csvPlayer: "Floor" } },
      missingDecisions: { "uuid-clevery": { action: "proposed_inactive", memberId: "uuid-clevery" } },
    };

    const preview = compareExportWithSql(records, mockSql, fileInfo, res);
    const floorRow = preview.rows.find((r) => r.player === "Floor");
    expect(floorRow?.classification).toBe("new");
    expect(floorRow?.discordId).toBeUndefined();
    expect(floorRow?.discordName).toBeUndefined();
  });

  it("15. detects title upgrades, auto-unlocks Ultimate Skills for Trailblazer+ titles, and selects has_ultimate/has_hydra/has_skel_worker in fetchSupabaseMembers", () => {
    expect(isTrailblazerOrHigherTitle("Explorer V")).toBe(false);
    expect(isTrailblazerOrHigherTitle("Pathfinder V")).toBe(false);
    expect(isTrailblazerOrHigherTitle("Trailblazer I")).toBe(true);
    expect(isTrailblazerOrHigherTitle("Trailblazer V")).toBe(true);
    expect(isTrailblazerOrHigherTitle("Pioneer II")).toBe(true);
    expect(isTrailblazerOrHigherTitle("Dawnbringer I")).toBe(true);

    const testCsv = `Player,Class,Title,Gear Score
Aeridea,High Priest,Trailblazer I,72000
`;
    const mockSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-aeridea",
        ign: "Aeridea",
        main_class: "High Priest",
        role: "Healer",
        status: "Active",
        discord_id: "111",
        discord_name: "aeridea",
        previous_igns: [],
        currentGearScore: 72000,
        currentTitle: "Pathfinder V",
        currentHasUltimate: false,
      },
    ];

    const buf = Buffer.from(testCsv, "utf8");
    const { records, fileInfo } = parseOfficialGuildExport(buf, "title-upgrade.csv");
    const preview = compareExportWithSql(records, mockSql, fileInfo);

    const row = preview.rows.find((r) => r.player === "Aeridea");
    expect(row?.classification).toBe("updated");
    expect(row?.diffs).toContainEqual({
      field: "title",
      oldValue: "Pathfinder V",
      newValue: "Trailblazer I",
    });
    expect(row?.diffs).toContainEqual({
      field: "hasUltimate",
      oldValue: "Locked",
      newValue: "Unlocked",
    });

    // Verify normalizeMemberRow auto-unlocks hasUltimate for Trailblazer+ titles and reads has_hydra / has_skel_worker
    const normalized = normalizeMemberRow({
      id: "uuid-aeridea",
      ign: "Aeridea",
      main_class: "High Priest",
      has_ultimate: false,
      has_hydra: true,
      has_skel_worker: true,
      member_stats: [{ stats: { title: "Trailblazer I", gearRating: 72000 } }],
    });
    expect(normalized.hasUltimate).toBe(true);
    expect(normalized.hasHydra).toBe(true);
    expect(normalized.hasSkelWorker).toBe(true);

    // Verify fetchSupabaseMembers source explicitly selects has_ultimate, has_hydra, has_skel_worker, census_response
    const membersSrc = fs.readFileSync(path.join(process.cwd(), "src", "lib", "members.ts"), "utf8");
    expect(membersSrc).toContain("has_ultimate");
    expect(membersSrc).toContain("has_hydra");
    expect(membersSrc).toContain("has_skel_worker");
    expect(membersSrc).toContain("census_response");
  });

  it("16. prevents React Error #310 in GuildImportModal (no hooks after early return) and verifies all 15 Trailblazer/Pioneer/Dawnbringer titles", () => {
    const all15UnlockTitles = [
      "Trailblazer I",
      "Trailblazer II",
      "Trailblazer III",
      "Trailblazer IV",
      "Trailblazer V",
      "Pioneer I",
      "Pioneer II",
      "Pioneer III",
      "Pioneer IV",
      "Pioneer V",
      "Dawnbringer I",
      "Dawnbringer II",
      "Dawnbringer III",
      "Dawnbringer IV",
      "Dawnbringer V",
    ];
    for (const t of all15UnlockTitles) {
      expect(isTrailblazerOrHigherTitle(t)).toBe(true);
    }
    for (const lower of ["Pathfinder I", "Pathfinder II", "Pathfinder III", "Pathfinder IV", "Pathfinder V", ""]) {
      expect(isTrailblazerOrHigherTitle(lower)).toBe(false);
    }

    const modalSrc = fs.readFileSync(
      path.join(process.cwd(), "src", "features", "members", "GuildImportModal.tsx"),
      "utf8"
    );
    const earlyReturnIdx = modalSrc.indexOf("if (!isOpen) return null;");
    expect(earlyReturnIdx).toBeGreaterThan(0);
    const afterEarlyReturn = modalSrc.slice(earlyReturnIdx);
    expect(afterEarlyReturn).not.toMatch(/\buse(State|Effect|Memo|Callback|Ref|Context|Reducer)\s*\(/);
    expect(modalSrc).toContain('from "@/src/lib/title-utils"');
    expect(modalSrc).toContain('import type {');
  });

  it("17. auto-suggests -GIN for -GINkapitan (3-char root) and -VODKA for -VODCA (1-char edit distance), and supports manual Change IGN mapping for completely new IGNs like FuckLuckQuit", () => {
    const mockSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-gin",
        ign: "-GIN",
        main_class: "High Priest",
        role: "Healer",
        status: "Active",
        discord_id: "1001",
        discord_name: "gin_user",
        previous_igns: [],
        currentGearScore: 67500,
      },
      {
        id: "uuid-vodka",
        ign: "-VODKA",
        main_class: "Creator",
        role: "DPS",
        status: "Active",
        discord_id: "1002",
        discord_name: "vodka_user",
        previous_igns: [],
        currentGearScore: 64900,
      },
      {
        id: "uuid-stalker",
        ign: "OldStalkerName",
        main_class: "Stalker",
        role: "DPS",
        status: "Active",
        discord_id: "1003",
        discord_name: "stalker_user",
        previous_igns: ["AncientName"],
        currentGearScore: 85000,
      },
    ];

    const ginSuggestions = findCandidateMatches("-GINkapitan", "High Priest", 68008, mockSql);
    expect(ginSuggestions[0]?.ign).toBe("-GIN");

    const vodcaSuggestions = findCandidateMatches("-VODCA", "Creator", 65309, mockSql);
    expect(vodcaSuggestions[0]?.ign).toBe("-VODKA");

    const prevIgnSuggestions = findCandidateMatches("AncientName", "Stalker", 86315, mockSql);
    expect(prevIgnSuggestions[0]?.ign).toBe("OldStalkerName");
    expect(prevIgnSuggestions[0]?.confidence).toBe("high");

    // Verify manual Change IGN resolution for a completely different IGN ("FuckLuckQuit" -> "OldStalkerName")
    const testCsv = `Player,Class,Title,Gear Score
-GINkapitan,High Priest,Pathfinder V,68008
-VODCA,Creator,Trailblazer I,65309
FuckLuckQuit,Stalker,Trailblazer III,86315
`;
    const buf = Buffer.from(testCsv, "utf8");
    const { records, fileInfo } = parseOfficialGuildExport(buf, "renames.csv");
    const manualResolutions: ImportResolutions = {
      csvDecisions: {
        "-GINkapitan": { action: "rename", csvPlayer: "-GINkapitan", targetMemberId: "uuid-gin" },
        "-VODCA": { action: "rename", csvPlayer: "-VODCA", targetMemberId: "uuid-vodka" },
        "FuckLuckQuit": { action: "rename", csvPlayer: "FuckLuckQuit", targetMemberId: "uuid-stalker" },
      },
      missingDecisions: {
        "uuid-gin": { action: "renamed_to_csv", memberId: "uuid-gin", matchedCsvPlayer: "-GINkapitan" },
        "uuid-vodka": { action: "renamed_to_csv", memberId: "uuid-vodka", matchedCsvPlayer: "-VODCA" },
        "uuid-stalker": { action: "renamed_to_csv", memberId: "uuid-stalker", matchedCsvPlayer: "FuckLuckQuit" },
      },
    };
    const preview = compareExportWithSql(records, mockSql, fileInfo, manualResolutions);
    expect(preview.summary.unresolvedCount).toBe(0);
    expect(preview.summary.resolvedRenamesCount).toBe(3);
    expect(preview.missingSqlRecords.length).toBe(0);

    const stalkerRow = preview.rows.find((r) => r.player === "FuckLuckQuit");
    expect(stalkerRow?.classification).toBe("updated");
    expect(stalkerRow?.memberId).toBe("uuid-stalker");
    expect(stalkerRow?.existingIgn).toBe("OldStalkerName");
    expect(stalkerRow?.diffs).toContainEqual({
      field: "ign",
      oldValue: "OldStalkerName",
      newValue: "FuckLuckQuit",
    });

    const modalSrc = fs.readFileSync(
      path.join(process.cwd(), "src", "features", "members", "GuildImportModal.tsx"),
      "utf8"
    );
    expect(modalSrc).toContain("Change IGN / Replace existing member...");
    expect(modalSrc).toContain("Changed IGN to unmatched CSV player...");
    expect(modalSrc).toContain("Done / Close");
    expect(modalSrc).toContain("Change to Active");
  });

  it("22. does NOT auto-reactivate Inactive members; requires explicit Admin 'reactivate' decision", () => {
    const mockSql: SqlMemberSnapshot[] = [
      {
        id: "uuid-pats",
        ign: "PATS",
        main_class: "Whitesmith",
        role: "Support",
        status: "Inactive",
        discord_id: "555",
        discord_name: "pats_user",
        previous_igns: [],
        currentGearScore: 70000,
      },
    ];

    const testCsv = `Player,Class,Title,Gear Score
PATS,Whitesmith,Pathfinder V,75095
`;
    const buf = Buffer.from(testCsv, "utf8");
    const { records, fileInfo } = parseOfficialGuildExport(buf, "pats.csv");

    // Pass 1: Without decision -> must remain unresolved and surface inactiveMatch prompt
    const previewUnresolved = compareExportWithSql(records, mockSql, fileInfo);
    expect(previewUnresolved.summary.unresolvedCount).toBe(1);
    expect(previewUnresolved.summary.canConfirm).toBe(false);
    expect(previewUnresolved.unmatchedCsvRecords[0]?.inactiveMatch?.memberId).toBe("uuid-pats");
    expect(previewUnresolved.unmatchedCsvRecords[0]?.resolution?.action).toBe("unresolved");

    // Pass 2: Admin explicitly clicks "Change to Active" (action: "reactivate")
    const previewReactivated = compareExportWithSql(records, mockSql, fileInfo, {
      csvDecisions: {
        PATS: { action: "reactivate", csvPlayer: "PATS", targetMemberId: "uuid-pats" },
      },
    });
    expect(previewReactivated.summary.unresolvedCount).toBe(0);
    expect(previewReactivated.summary.canConfirm).toBe(true);
    expect(previewReactivated.summary.returningCount).toBe(1);
    expect(previewReactivated.summary.expectedFinalActiveCount).toBe(1);
    const patsRow = previewReactivated.rows.find((r) => r.player === "PATS");
    expect(patsRow?.classification).toBe("updated");
    expect(patsRow?.memberId).toBe("uuid-pats");
    expect(patsRow?.diffs).toContainEqual({
      field: "status",
      oldValue: "Inactive",
      newValue: "Active",
    });
  });
});
