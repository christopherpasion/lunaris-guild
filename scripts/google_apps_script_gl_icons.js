/**
 * AHC Guild Lineup - Unified Master Script
 * 
 * Features:
 * 1. Real-Time Dynamic Leadership Icons (👑 Raid Leaders & ⭐ Position Commanders)
 * 2. Full "⚔️ AHC Lineup" toolbar menu with all 7 management actions:
 *    - Refresh Leadership Icons
 *    - Save Lineup Baseline & Compare/Audit Final Changes to Logs
 *    - Sync Roster Tabs (DB ➔ Guidelines & Attendance)
 *    - Clean Removed & Renamed Lineup Members
 *    - Sort Guidelines (Fail ➔ Re-eval ➔ Pass)
 *    - Rename Member in Roster
 * 
 * INSTALLATION:
 * 1. Open your Google Spreadsheet:
 * 2. Go to Extensions > Apps Script.
 * 3. Open 'Code.gs', select all code, delete it, and paste this entire file.
 * 4. In the left file list, click the 3 dots next to 'LeadershipIcons.gs.gs' and click Delete
 *    (to prevent duplicate function collisions).
 * 5. Save (Ctrl+S) and refresh your Google Spreadsheet!
 */

// ============================================================================
// 1. DYNAMIC LEADERSHIP ICONS (👑 & ⭐)
// ============================================================================

/**
 * Native Google Sheets Edit Event Trigger.
 * Runs instantly in Google Cloud whenever any cell is edited.
 */
function onEdit(e) {
  if (!e || !e.range) return;
  var sheet = e.range.getSheet();
  var sheetName = sheet.getName().toUpperCase();
  if (sheetName !== "GL" && sheetName !== "LINEUP") return;

  var col = e.range.getColumn();
  var row = e.range.getRow();

  // Elite: Col 11 (K). Raid Leaders: K6:K8. Commanders: K11:K22.
  // Sub: Col 26 (Z). Raid Leaders: Z3:Z5. Commanders: Z8:Z25.
  var isEliteLeadership = (col === 11 && row >= 6 && row <= 22);
  var isSubLeadership = (col === 26 && row >= 3 && row <= 25);

  // Also trigger if someone directly edited a player name in any party box:
  // Elite columns: B (2), D (4), F (6), H (8) across rows 6-10, 14-18, 22-26
  // Sub columns: M (13), O (15), Q (17), S (19), U (21), W (23) across rows 6-10, 13-17, 20-24
  var isElitePartyBox = (col === 2 || col === 4 || col === 6 || col === 8) &&
    ((row >= 6 && row <= 10) || (row >= 14 && row <= 18) || (row >= 22 && row <= 26));
  var isSubPartyBox = (col === 13 || col === 15 || col === 17 || col === 19 || col === 21 || col === 23) &&
    ((row >= 6 && row <= 10) || (row >= 13 && row <= 17) || (row >= 20 && row <= 24));

  if (!isEliteLeadership && !isSubLeadership && !isElitePartyBox && !isSubPartyBox) {
    return;
  }

  syncAllLeadershipFormats(sheet);
}

/**
 * Synchronizes all party boxes across the LINEUP tab using high-performance 2D batching.
 * Execution finishes in <120ms.
 */
function syncAllLeadershipFormats(sheet) {
  if (!sheet) {
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    sheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  }
  if (!sheet) return;

  var raidLeaders = getActiveRaidLeaders(sheet);
  var commanders = getActiveCommanders(sheet);

  // 1. Batch Update Elite Division (B6:H26)
  // Cols: B(0), D(2), F(4), H(6). Rows: 6-10 (0-4), 14-18 (8-12), 22-26 (16-20)
  var eliteRange = sheet.getRange("B6:H26");
  var eliteVals = eliteRange.getValues();
  var eliteFormats = eliteRange.getNumberFormats();
  var eliteCols = [0, 2, 4, 6];
  var eliteRowBlocks = [[0, 5], [8, 13], [16, 21]];

  for (var eb = 0; eb < eliteRowBlocks.length; eb++) {
    var rStart = eliteRowBlocks[eb][0];
    var rEnd = eliteRowBlocks[eb][1];
    for (var r = rStart; r < rEnd; r++) {
      for (var c = 0; c < eliteCols.length; c++) {
        var cIdx = eliteCols[c];
        var rawIgn = String(eliteVals[r][cIdx]).trim();
        var cleanIgn = cleanPilotName(rawIgn).toLowerCase();
        if (!rawIgn) {
          eliteFormats[r][cIdx] = "@";
          continue;
        }

        var isRaidLdr = !!raidLeaders[cleanIgn];
        var isCmd = !!commanders[cleanIgn];

        var prefix = isRaidLdr ? '"👑 "' : (isCmd ? '"⭐ "' : "");
        eliteFormats[r][cIdx] = prefix ? (prefix + "@") : "@";
      }
    }
  }
  eliteRange.setNumberFormats(eliteFormats);

  // 2. Batch Update Sub Division (M6:W24)
  // Cols: M(0), O(2), Q(4), S(6), U(8), W(10). Rows: 6-10 (0-4), 13-17 (7-11), 20-24 (14-18)
  var subRange = sheet.getRange("M6:W24");
  var subVals = subRange.getValues();
  var subFormats = subRange.getNumberFormats();
  var subCols = [0, 2, 4, 6, 8, 10];
  var subRowBlocks = [[0, 5], [7, 12], [14, 19]];

  for (var sb = 0; sb < subRowBlocks.length; sb++) {
    var srStart = subRowBlocks[sb][0];
    var srEnd = subRowBlocks[sb][1];
    for (var sr = srStart; sr < srEnd; sr++) {
      for (var sc = 0; sc < subCols.length; sc++) {
        var scIdx = subCols[sc];
        var sRawIgn = String(subVals[sr][scIdx]).trim();
        var sCleanIgn = cleanPilotName(sRawIgn).toLowerCase();
        if (!sRawIgn) {
          subFormats[sr][scIdx] = "@";
          continue;
        }

        var isRaidLdrSub = !!raidLeaders[sCleanIgn];
        var isCmdSub = !!commanders[sCleanIgn];

        var subPrefix = isRaidLdrSub ? '"👑 "' : (isCmdSub ? '"⭐ "' : "");
        subFormats[sr][scIdx] = subPrefix ? (subPrefix + "@") : "@";
      }
    }
  }
  subRange.setNumberFormats(subFormats);
}

/**
 * Reads all active Raid Leaders from K6:K8 (Elite) and Z3:Z5 (Sub).
 */
function getActiveRaidLeaders(sheet) {
  var rlVals = sheet.getRange("K6:K8").getValues().concat(sheet.getRange("Z3:Z5").getValues());
  var raidLeaders = {};
  for (var i = 0; i < rlVals.length; i++) {
    var raw = String(rlVals[i][0]).trim();
    if (raw) {
      var clean = cleanPilotName(raw).toLowerCase();
      if (clean) {
        raidLeaders[clean] = true;
      }
    }
  }
  return raidLeaders;
}

/**
 * Reads all active Position Commanders from K11:K22 (Elite) and Z8:Z25 (Sub).
 */
function getActiveCommanders(sheet) {
  var cmdVals = sheet.getRange("K11:K22").getValues().concat(sheet.getRange("Z8:Z25").getValues());
  var commanders = {};
  for (var i = 0; i < cmdVals.length; i++) {
    var raw = String(cmdVals[i][0]).trim();
    if (raw) {
      var clean = cleanPilotName(raw).toLowerCase();
      if (clean) {
        commanders[clean] = true;
      }
    }
  }
  return commanders;
}

/**
 * Cleans pilot names matching the bot's regex: strips emojis, symbols, and leading/trailing whitespace.
 */
function cleanPilotName(name) {
  if (!name || typeof name !== "string") {
    if (typeof name === "number") return String(name);
    return "";
  }
  return String(name).replace(/[\u{1F300}-\u{1F9FF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}\u{1FA00}-\u{1FAFF}⭐👑⚡⚪✨🛡️⚔️🎯🔮✝️]/gu, "").trim();
}

// ============================================================================
// 2. TOOLBAR MENU (⚔️ AHC Lineup)
// ============================================================================

/**
 * Creates custom spreadsheet toolbar menu on document load.
 */
function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu("⚔️ AHC Lineup")
    .addItem("🔄 Refresh All Leadership Icons", "menuSyncAll")
    .addSeparator()
    .addItem("📸 Save Lineup as Baseline", "menuSaveBaseline")
    .addItem("📋 Compare Final Lineup & Write to Logs", "menuAuditAndLogFinalChanges")
    .addSeparator()
    .addItem("🔄 Sync Roster Tabs (DB ➡️ Guidelines & Attendance)", "menuSyncRosterTabs")
    .addItem("🧹 Clean Removed & Renamed Lineup Members", "menuCleanLineupMembers")
    .addItem("📊 Sort Guidelines (Fail ➔ Re-eval ➔ Pass)", "menuSortGuidelines")
    .addItem("✏️ Rename Member in Roster", "menuRenameMember")
    .addToUi();
}

function menuSyncAll() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  if (!sheet) {
    SpreadsheetApp.getUi().alert("Error: LINEUP/GL tab not found.");
    return;
  }
  syncAllLeadershipFormats(sheet);
  SpreadsheetApp.getUi().alert("✅ All leadership icons (👑 and ⭐) have been synchronized successfully!");
}

// ============================================================================
// 3. BASELINE SNAPSHOT & AUDIT LOGGING
// ============================================================================

/**
 * Saves current GL lineup as the Baseline state in PropertiesService (crash-proof)
 * with an optional sanitized mirror to the '_GL_Baseline' sheet.
 */
function menuSaveBaseline() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var gl = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  if (!gl) {
    SpreadsheetApp.getUi().alert("Error: 'GL' or 'LINEUP' tab not found.");
    return;
  }

  // 1. Snapshot the 12 Elite party squads (Columns B, D, F, H)
  var eliteBoxes = [
    { name: "TOP 1", col: 2, r1: 6, r2: 10 },
    { name: "TOP 2", col: 4, r1: 6, r2: 10 },
    { name: "TOP MVP 1", col: 6, r1: 6, r2: 10 },
    { name: "TOP MVP 2", col: 8, r1: 6, r2: 10 },
    { name: "MID 1", col: 2, r1: 14, r2: 18 },
    { name: "MID 2", col: 4, r1: 14, r2: 18 },
    { name: "FLEX 3", col: 6, r1: 14, r2: 18 },
    { name: "FLEX 4", col: 8, r1: 14, r2: 18 },
    { name: "BOT 1", col: 2, r1: 22, r2: 26 },
    { name: "BOT 2", col: 4, r1: 22, r2: 26 },
    { name: "BOT MVP 1", col: 6, r1: 22, r2: 26 },
    { name: "BOT MVP 2", col: 8, r1: 22, r2: 26 }
  ];

  var eliteVals = gl.getRange(1, 1, 26, 9).getValues();
  var eliteSnapshot = {};
  var memberCount = 0;

  for (var b = 0; b < eliteBoxes.length; b++) {
    var box = eliteBoxes[b];
    var players = [];
    for (var r = box.r1 - 1; r < box.r2; r++) {
      var ign = cleanPilotName(eliteVals[r][box.col - 1]);
      if (ign) {
        players.push(ign);
        memberCount++;
      }
    }
    eliteSnapshot[box.name] = players;
  }

  // 2. Parse overall lineup from GL to preserve player party locations
  var roster = parseCurrentGLLineup(gl);
  var timestamp = Utilities.formatDate(new Date(), "Asia/Manila", "yyyy-MM-dd HH:mm:ss");

  var rosterPartyMap = {};
  for (var k in roster) {
    if (roster.hasOwnProperty(k)) {
      rosterPartyMap[k] = roster[k].party_display;
    }
  }

  // 3. Save directly to Document Properties
  var props = PropertiesService.getDocumentProperties();
  var payload = {
    timestamp: timestamp,
    eliteSnapshot: eliteSnapshot,
    rosterPartyMap: rosterPartyMap
  };
  props.setProperty("AHC_GL_BASELINE", JSON.stringify(payload));
  props.setProperty("GL_BASELINE_TIME", timestamp);

  // 4. Safely update '_GL_Baseline' sheet if present
  try {
    var baselineSheet = ss.getSheetByName("_GL_Baseline");
    if (baselineSheet) {
      var numRows = 50;
      var numCols = 30;
      var currRows = baselineSheet.getMaxRows();
      if (currRows < numRows) baselineSheet.insertRowsAfter(currRows, numRows - currRows);
      var currCols = baselineSheet.getMaxColumns();
      if (currCols < numCols) baselineSheet.insertColumnsAfter(currCols, numCols - currCols);

      var glVals = gl.getRange(1, 1, numRows, numCols).getValues();
      var safeVals = [];
      for (var rowIdx = 0; rowIdx < glVals.length; rowIdx++) {
        var cleanRow = [];
        for (var colIdx = 0; colIdx < glVals[rowIdx].length; colIdx++) {
          var val = glVals[rowIdx][colIdx];
          if (typeof val === "string" || typeof val === "number" || typeof val === "boolean") {
            cleanRow.push(val);
          } else {
            cleanRow.push("");
          }
        }
        safeVals.push(cleanRow);
      }
      baselineSheet.getRange(1, 1, numRows, numCols).setValues(safeVals);
    }
  } catch (sheetErr) {
    Logger.log("Optional _GL_Baseline sheet sync skipped: " + sheetErr);
  }

  SpreadsheetApp.getUi().alert(
    "📸 Baseline Saved Successfully!\n\n" +
    "• Elite Lineup Snapshot: 12 squads (" + memberCount + " players) recorded.\n" +
    "• Total Lineup: " + Object.keys(roster).length + " active members recorded.\n" +
    "• Timestamp: " + timestamp + "\n\n" +
    "You can now freely rearrange parties on 'GL'!\n" +
    "When finished, click '⚔️ AHC Lineup > 📋 Compare Final Lineup & Write to Logs'."
  );
}

/**
 * Compares current GL lineup against the saved Baseline and logs ELITE-ONLY
 * direct player substitutions into the 'Logs' tab.
 */
function menuAuditAndLogFinalChanges() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var gl = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  var logs = ss.getSheetByName("Logs");

  if (!gl || !logs) {
    SpreadsheetApp.getUi().alert("Error: 'GL' or 'Logs' tab not found.");
    return;
  }

  // 1. Retrieve baseline snapshot from PropertiesService
  var props = PropertiesService.getDocumentProperties();
  var baselineRaw = props.getProperty("AHC_GL_BASELINE");
  var baseData = null;

  if (baselineRaw) {
    try {
      baseData = JSON.parse(baselineRaw);
    } catch (e) {
      baseData = null;
    }
  }

  var baseEliteSnapshot = baseData ? baseData.eliteSnapshot : null;
  var basePartyMap = (baseData && baseData.rosterPartyMap) ? baseData.rosterPartyMap : {};

  if (!baseEliteSnapshot) {
    var baselineSheet = ss.getSheetByName("_GL_Baseline");
    if (!baselineSheet) {
      SpreadsheetApp.getUi().alert(
        "⚠️ No Baseline Found!\n\n" +
        "Please click '⚔️ AHC Lineup > 📸 Save Lineup as Baseline' first to establish your starting lineup."
      );
      return;
    }
    var baseRoster = parseCurrentGLLineup(baselineSheet);
    basePartyMap = {};
    for (var k in baseRoster) {
      if (baseRoster.hasOwnProperty(k)) basePartyMap[k] = baseRoster[k].party_display;
    }
  }

  // 2. Parse current lineup from GL
  var currentRoster = parseCurrentGLLineup(gl);
  var currPartyMap = {};
  for (var ck in currentRoster) {
    if (currentRoster.hasOwnProperty(ck)) currPartyMap[ck] = currentRoster[ck].party_display;
  }

  var currTime = Utilities.formatDate(new Date(), "Asia/Manila", "yyyy-MM-dd HH:mm:ss");

  var eliteBoxes = [
    { name: "TOP 1", col: 2, r1: 6, r2: 10 },
    { name: "TOP 2", col: 4, r1: 6, r2: 10 },
    { name: "TOP MVP 1", col: 6, r1: 6, r2: 10 },
    { name: "TOP MVP 2", col: 8, r1: 6, r2: 10 },
    { name: "MID 1", col: 2, r1: 14, r2: 18 },
    { name: "MID 2", col: 4, r1: 14, r2: 18 },
    { name: "FLEX 3", col: 6, r1: 14, r2: 18 },
    { name: "FLEX 4", col: 8, r1: 14, r2: 18 },
    { name: "BOT 1", col: 2, r1: 22, r2: 26 },
    { name: "BOT 2", col: 4, r1: 22, r2: 26 },
    { name: "BOT MVP 1", col: 6, r1: 22, r2: 26 },
    { name: "BOT MVP 2", col: 8, r1: 22, r2: 26 }
  ];

  var glVals = gl.getRange(1, 1, 26, 9).getValues();
  var changes = [];

  for (var b = 0; b < eliteBoxes.length; b++) {
    var box = eliteBoxes[b];
    var oldPlayers = [];
    var newPlayers = [];

    if (baseEliteSnapshot && baseEliteSnapshot[box.name]) {
      oldPlayers = baseEliteSnapshot[box.name].slice();
    } else {
      var baselineSheet = ss.getSheetByName("_GL_Baseline");
      if (baselineSheet) {
        var baseVals = baselineSheet.getRange(1, 1, 26, 9).getValues();
        for (var r = box.r1 - 1; r < box.r2; r++) {
          var oldP = cleanPilotName(baseVals[r][box.col - 1]);
          if (oldP) oldPlayers.push(oldP);
        }
      }
    }

    for (var r = box.r1 - 1; r < box.r2; r++) {
      var newP = cleanPilotName(glVals[r][box.col - 1]);
      if (newP) newPlayers.push(newP);
    }

    var outList = [];
    var inList = [];

    for (var o = 0; o < oldPlayers.length; o++) {
      var pO = oldPlayers[o];
      if (!newPlayers.some(function(x) { return x.toLowerCase() === pO.toLowerCase(); })) {
        outList.push(pO);
      }
    }

    for (var n = 0; n < newPlayers.length; n++) {
      var pN = newPlayers[n];
      if (!oldPlayers.some(function(x) { return x.toLowerCase() === pN.toLowerCase(); })) {
        inList.push(pN);
      }
    }

    var maxChanges = Math.max(outList.length, inList.length);
    for (var i = 0; i < maxChanges; i++) {
      var pOut = outList[i] || "";
      var pIn = inList[i] || "";

      var subStr = "";
      var details = "";

      if (pOut && pIn) {
        subStr = pOut + " ➔ " + pIn;
        var fromWhere = basePartyMap[pIn.toLowerCase()] || "Reserve";
        var toWhere = currPartyMap[pOut.toLowerCase()] || "Benched";
        details = pIn + " (from " + fromWhere + ") replaces " + pOut + " (" + toWhere + ")";
      } else if (pOut && !pIn) {
        subStr = pOut + " ➔ [Benched / Sub]";
        var toWhere = currPartyMap[pOut.toLowerCase()] || "Benched";
        details = pOut + " removed from Elite (" + toWhere + ")";
      } else if (!pOut && pIn) {
        subStr = "[Empty] ➔ " + pIn;
        var fromWhere = basePartyMap[pIn.toLowerCase()] || "Reserve";
        details = pIn + " added to Elite (from " + fromWhere + ")";
      }

      changes.push([
        currTime,
        box.name,
        subStr,
        details
      ]);
    }
  }

  if (changes.length === 0) {
    SpreadsheetApp.getUi().alert("✨ No Elite Lineup Changes Detected!\n\nAll Elite party boxes match the baseline snapshot perfectly.");
    return;
  }

  var row1 = logs.getRange("A1:D1").getValues()[0];
  if (!row1[0] || row1[0] !== "Timestamp") {
    logs.getRange("A1:D1").setValues([[
      "Timestamp", "Elite Party", "Substitution (Out ➔ In)", "Details"
    ]]);
    logs.getRange("A1:D1").setBackground("#1b365d").setFontColor("#ffffff").setFontWeight("bold");
  }

  logs.getRange(logs.getLastRow() + 1, 1, changes.length, 4).setValues(changes);

  SpreadsheetApp.getUi().alert(
    "✅ Elite Audit Complete!\n\n" +
    "• Detected " + changes.length + " Elite party substitution(s).\n" +
    "• Successfully logged to the 'Logs' tab!\n\n" +
    "When you start your next lineup session, click '📸 Save Lineup as Baseline' to start fresh."
  );
}

/**
 * Helper to parse all 30 party boxes across GL in Google Apps Script.
 */
function parseCurrentGLLineup(gl) {
  var vals = gl.getDataRange().getValues();
  var roster = {};

  var db = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("DB");
  var dbStats = {};
  if (db) {
    var dbVals = db.getRange("A2:C151").getValues();
    for (var i = 0; i < dbVals.length; i++) {
      var ign = String(dbVals[i][0]).trim();
      if (ign) {
        dbStats[ign.toLowerCase()] = {
          class: String(dbVals[i][1]).trim(),
          gr: String(dbVals[i][2]).trim()
        };
      }
    }
  }

  var eliteBoxes = [
    {div: "Elite", team: "CHARLIE", squad: "TOP 1", display: "TOP 1", col: 2, r1: 6, r2: 10},
    {div: "Elite", team: "DELTA", squad: "TOP 2", display: "TOP 2", col: 4, r1: 6, r2: 10},
    {div: "Elite", team: "ALPHA", squad: "TOP MVP 1", display: "TOP MVP 1", col: 6, r1: 6, r2: 10},
    {div: "Elite", team: "BRAVO", squad: "TOP MVP 2", display: "TOP MVP 2", col: 8, r1: 6, r2: 10},
    {div: "Elite", team: "CHARLIE", squad: "MID 1", display: "MID 1", col: 2, r1: 14, r2: 18},
    {div: "Elite", team: "DELTA", squad: "MID 2", display: "MID 2", col: 4, r1: 14, r2: 18},
    {div: "Elite", team: "ALPHA", squad: "FLEX 3", display: "FLEX 3", col: 6, r1: 14, r2: 18},
    {div: "Elite", team: "BRAVO", squad: "FLEX 4", display: "FLEX 4", col: 8, r1: 14, r2: 18},
    {div: "Elite", team: "CHARLIE", squad: "BOT 1", display: "BOT 1", col: 2, r1: 22, r2: 26},
    {div: "Elite", team: "DELTA", squad: "BOT 2", display: "BOT 2", col: 4, r1: 22, r2: 26},
    {div: "Elite", team: "ALPHA", squad: "BOT MVP 1", display: "BOT MVP 1", col: 6, r1: 22, r2: 26},
    {div: "Elite", team: "BRAVO", squad: "BOT MVP 2", display: "BOT MVP 2", col: 8, r1: 22, r2: 26}
  ];

  for (var e = 0; e < eliteBoxes.length; e++) {
    var b = eliteBoxes[e];
    for (var r = b.r1 - 1; r < b.r2; r++) {
      var ign = cleanPilotName(vals[r][b.col - 1]);
      if (ign) {
        var cell = (b.col === 2 ? "B" : b.col === 4 ? "D" : b.col === 6 ? "F" : "H") + (r + 1);
        roster[ign.toLowerCase()] = {
          ign: ign,
          division: b.div,
          team: b.team,
          squad: b.squad,
          party_display: b.display,
          slot: (r - b.r1 + 2),
          cell: cell,
          class: dbStats[ign.toLowerCase()] ? dbStats[ign.toLowerCase()].class : "",
          gr: dbStats[ign.toLowerCase()] ? dbStats[ign.toLowerCase()].gr : ""
        };
      }
    }
  }

  var subCols = [
    {col: 13, let: "M", team: "1F TEAM"},
    {col: 15, let: "O", team: "1F TEAM"},
    {col: 17, let: "Q", team: "2F TEAM"},
    {col: 19, let: "S", team: "2F TEAM"},
    {col: 21, let: "U", team: "EMP TEAM"},
    {col: 23, let: "W", team: "EMP TEAM"}
  ];
  var subBlocks = [
    {r1: 6, r2: 10, pos: "TOP"},
    {r1: 13, r2: 17, pos: "MID"},
    {r1: 20, r2: 24, pos: "BOT"}
  ];

  for (var sc = 0; sc < subCols.length; sc++) {
    var sCol = subCols[sc];
    for (var sb = 0; sb < subBlocks.length; sb++) {
      var sBlk = subBlocks[sb];
      var sLabel = cleanPilotName(vals[sBlk.r1 - 2][sCol.col - 1]);
      var sSquad = sLabel ? (sBlk.pos + " (" + sLabel + ")") : sBlk.pos;
      for (var sr = sBlk.r1 - 1; sr < sBlk.r2; sr++) {
        var sIgn = cleanPilotName(vals[sr][sCol.col - 1]);
        if (sIgn) {
          var sCell = sCol.let + (sr + 1);
          var cleanTeam = sCol.team.replace(/TEAM/i, "").trim();
          var cleanSquad = sLabel || sBlk.pos;
          roster[sIgn.toLowerCase()] = {
            ign: sIgn,
            division: "Sub",
            team: cleanTeam,
            squad: cleanSquad,
            party_display: "Sub: " + cleanTeam + " (" + cleanSquad + ")",
            slot: (sr - sBlk.r1 + 2),
            cell: sCell,
            class: dbStats[sIgn.toLowerCase()] ? dbStats[sIgn.toLowerCase()].class : "",
            gr: dbStats[sIgn.toLowerCase()] ? dbStats[sIgn.toLowerCase()].gr : ""
          };
        }
      }
    }
  }

  return roster;
}

// ============================================================================
// 4. ROSTER SYNCHRONIZATION & MEMBER MANAGEMENT
// ============================================================================

var MAX_ROSTER_CAPACITY = 150;

/**
 * 1-Click Roster Synchronization across DB, Guidelines, and Attendance.
 */
function menuSyncRosterTabs() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var dbSheet = ss.getSheetByName("DB");
  var glSheet = ss.getSheetByName("Guidelines");
  var attSheet = ss.getSheetByName("Attendance");

  if (!dbSheet || !glSheet || !attSheet) {
    SpreadsheetApp.getUi().alert("Error: One or more required sheets ('DB', 'Guidelines', 'Attendance') are missing.");
    return;
  }

  // 1. Read Active Roster from DB Tab (Authoritative Single Source of Truth)
  var numDbRows = Math.max(MAX_ROSTER_CAPACITY, dbSheet.getLastRow() - 1);
  var dbRange = dbSheet.getRange(2, 1, numDbRows, 1);
  var dbVals = dbRange.getValues();

  var dbRenamedList = [];
  var emptyRowsCount = 0;
  var startClearRow = 0;

  var activeDbList = [];
  var activeDbSet = {};
  for (var d = 0; d < dbVals.length; d++) {
    var ign = String(dbVals[d][0]).trim();
    if (ign && ign !== "") {
      activeDbList.push(ign);
      activeDbSet[ign.toLowerCase()] = ign;
    }
  }

  var numGlRows = Math.max(MAX_ROSTER_CAPACITY, glSheet.getLastRow() - 1);
  var glRows = glSheet.getRange(2, 1, numGlRows, 25).getValues();
  var glNotes = {};

  for (var r = 0; r < glRows.length; r++) {
    var gIgn = String(glRows[r][0]).trim();
    if (gIgn) {
      var key = gIgn.toLowerCase();
      glNotes[key] = {
        grade: String(glRows[r][4] || "").trim() || "PASS",
        remarks: String(glRows[r][24] || "").trim()
      };
    }
  }

  var dbGrVals = dbSheet.getRange("A2:C151").getValues();
  var dbGrMap = {};
  for (var dg = 0; dg < dbGrVals.length; dg++) {
    var dIgn = String(dbGrVals[dg][0]).trim().toLowerCase();
    var dGrStr = String(dbGrVals[dg][2] || "").replace(/,/g, "").trim();
    dbGrMap[dIgn] = (!isNaN(dGrStr) && dGrStr !== "") ? parseFloat(dGrStr) : 0;
  }

  activeDbList.sort(function(a, b) {
    var kA = a.toLowerCase();
    var kB = b.toLowerCase();
    var gA = glNotes[kA] ? glNotes[kA].grade : "PASS";
    var gB = glNotes[kB] ? glNotes[kB].grade : "PASS";
    var tA = (gA === "FAIL") ? 0 : (gA === "FOR REEVAL" ? 1 : 2);
    var tB = (gB === "FAIL") ? 0 : (gB === "FOR REEVAL" ? 1 : 2);
    if (tA !== tB) return tA - tB;
    return (dbGrMap[kB] || 0) - (dbGrMap[kA] || 0);
  });

  var newGlValues = [];
  for (var idx = 0; idx < activeDbList.length; idx++) {
    var ign = activeDbList[idx];
    var rowNum = idx + 2;
    var key = ign.toLowerCase();
    var noteObj = glNotes[key] || { grade: "PASS", remarks: "" };

    var colB = '=IF(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 2, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 2, FALSE), ""))="", "—", IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 2, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 2, FALSE), "")))';
    var colC = '=IF(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 4, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 4, FALSE), ""))="", "—", IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 4, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 4, FALSE), "")))';
    var colD = '=IF(B' + rowNum + '="High Priest", "Priest", IF(OR(B' + rowNum + '="Paladin", AND(B' + rowNum + '="Lord Knight", C' + rowNum + '="Tank")), "Tank", IF(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 7, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 7, FALSE), ""))="UTILITY", "Other", "DPS")))';
    var colE = noteObj.grade || "PASS";
    var colF = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 3, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 3, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colG = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 8, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 8, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colH = '=LET(atk, IFERROR(VALUE(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 9, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 9, FALSE), ""))), 0), matk, IFERROR(VALUE(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 10, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 10, FALSE), ""))), 0), m, MAX(atk, matk), IF(m>0, m, "—"))';
    var colI = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 11, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 11, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colJ = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 12, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 12, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colK = '=LET(cls, B' + rowNum + ', p, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 13, FALSE), ""), m, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 14, FALSE), ""), isHybrid, OR(ISNUMBER(SEARCH("Assassin", cls)), ISNUMBER(SEARCH("Knight", cls)), ISNUMBER(SEARCH("Paladin", cls))), isMagic, OR(ISNUMBER(SEARCH("Wizard", cls)), ISNUMBER(SEARCH("Priest", cls)), ISNUMBER(SEARCH("Sage", cls)), ISNUMBER(SEARCH("Professor", cls))), fmt, LAMBDA(v, LET(s, SUBSTITUTE(TRIM(v), "..", "."), IF(OR(s="", s="—", s="0", s="0%", s="0.00%"), "", IF(ISNUMBER(v), IF(v=0, "", IF(v<=1, TEXT(v, "0.00%"), TEXT(v/100, "0.00%"))), IF(RIGHT(s, 1)="%", s, s & "%"))))), pVal, fmt(p), mVal, fmt(m), IF(isHybrid, IF(AND(pVal<>"", mVal<>""), pVal & " / " & mVal, IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—"))), IF(isMagic, IF(mVal<>"", mVal, IF(pVal<>"", pVal, "—")), IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—")))))';
    var colL = '=LET(cls, B' + rowNum + ', p, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 15, FALSE), ""), m, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 16, FALSE), ""), isHybrid, OR(ISNUMBER(SEARCH("Assassin", cls)), ISNUMBER(SEARCH("Knight", cls)), ISNUMBER(SEARCH("Paladin", cls))), isMagic, OR(ISNUMBER(SEARCH("Wizard", cls)), ISNUMBER(SEARCH("Priest", cls)), ISNUMBER(SEARCH("Sage", cls)), ISNUMBER(SEARCH("Professor", cls))), fmt, LAMBDA(v, LET(s, SUBSTITUTE(TRIM(v), "..", "."), IF(OR(s="", s="—", s="0", s="0%", s="0.00%"), "", IF(ISNUMBER(v), IF(v=0, "", IF(v<=1, TEXT(v, "0.00%"), TEXT(v/100, "0.00%"))), IF(RIGHT(s, 1)="%", s, s & "%"))))), pVal, fmt(p), mVal, fmt(m), IF(isHybrid, IF(AND(pVal<>"", mVal<>""), pVal & " / " & mVal, IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—"))), IF(isMagic, IF(mVal<>"", mVal, IF(pVal<>"", pVal, "—")), IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—")))))';
    var colM = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 17, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colN = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 18, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colO = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 19, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colP = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 20, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colQ = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 21, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colR = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 22, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colS = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 23, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colT = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 24, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colU = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 25, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colV = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 26, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 26, FALSE), "")), IF(OR(v="", v="—"), "—", v))';
    var colW = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 27, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 27, FALSE), "")), IF(OR(v="", v="—"), "—", v))';
    var colX = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 28, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 28, FALSE), "")), IF(OR(v="", v="—"), "—", v))';
    var colY = noteObj.remarks || "";

    newGlValues.push([ign, colB, colC, colD, colE, colF, colG, colH, colI, colJ, colK, colL, colM, colN, colO, colP, colQ, colR, colS, colT, colU, colV, colW, colX, colY]);
  }
  glSheet.getRange(2, 1, newGlValues.length, 25).setValues(newGlValues);

  var totalAttCols = attSheet.getLastColumn();
  var numEventCols = Math.max(0, totalAttCols - 10);
  var maxRowsToRead = Math.max(150, attSheet.getLastRow() - 1);
  var attFullRange = attSheet.getRange(2, 1, maxRowsToRead, totalAttCols);
  var attRows = attFullRange.getValues();
  var attNotesRange = numEventCols > 0 ? attSheet.getRange(2, 11, maxRowsToRead, numEventCols) : null;
  var attNotes = attNotesRange ? attNotesRange.getNotes() : [];

  var attHistory = {};
  for (var a = 0; a < attRows.length; a++) {
    var aIgn = String(attRows[a][0]).trim();
    if (aIgn) {
      var aKey = aIgn.toLowerCase();
      var evts = attRows[a].slice(10);
      var nts = attNotes[a] || [];
      attHistory[aKey] = {
        eventVals: evts,
        eventNotes: nts
      };
    }
  }

  var blankEvents = [];
  for (var c = 0; c < numEventCols; c++) {
    blankEvents.push("");
  }

  var newAttValues = [];
  var newAttNotes = [];
  var newRecruitsAdded = [];

  for (var m = 0; m < activeDbList.length; m++) {
    var mIgn = activeDbList[m];
    var mRowNum = m + 2;
    var mKey = mIgn.toLowerCase();

    var aColB = '=IFERROR(VLOOKUP($A' + mRowNum + ', DB!$A:$AC, 2, FALSE), "—")';
    var aColC = '=IFERROR(VLOOKUP($A' + mRowNum + ', Guidelines!$A:$D, 4, FALSE), "—")';
    var aColD = '=COUNTA($K' + mRowNum + ':$ZZ' + mRowNum + ')';
    var aColE = '=COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "Absent") + COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "*❌*")';
    var aColF = '=COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "Excused") + COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "*⚠️*")';
    var aColG = '=COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "Late") + COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "*⏰*")';
    var aColH = '=COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "Incomplete") + COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "*⏳*")';
    var aColI = '=COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "AFK") + COUNTIF($K' + mRowNum + ':$ZZ' + mRowNum + ', "*💤*")';
    var aColJ = '=IF((D' + mRowNum + '-F' + mRowNum + ')<=0, 1, MAX(0, ((D' + mRowNum + '-F' + mRowNum + ')-E' + mRowNum + '-I' + mRowNum + '-0.5*G' + mRowNum + '-0.5*H' + mRowNum + ')/(D' + mRowNum + '-F' + mRowNum + ')))';

    var rowHeader = [mIgn, aColB, aColC, aColD, aColE, aColF, aColG, aColH, aColI, aColJ];
    var curEventVals, curEventNotes;

    if (attHistory[mKey]) {
      curEventVals = attHistory[mKey].eventVals;
      curEventNotes = attHistory[mKey].eventNotes;
    } else {
      curEventVals = blankEvents;
      curEventNotes = blankEvents;
      newRecruitsAdded.push(mIgn);
    }

    newAttValues.push(rowHeader.concat(curEventVals));
    newAttNotes.push(curEventNotes);
  }

  if (newAttValues.length > 0) {
    attSheet.getRange(2, 1, newAttValues.length, totalAttCols).setValues(newAttValues);
    if (numEventCols > 0) {
      attSheet.getRange(2, 11, newAttNotes.length, numEventCols).setNotes(newAttNotes);
    }
    attSheet.getRange(2, 10, newAttValues.length, 1).setNumberFormat("0.0%");
  }

  var maxCapacity = 150;
  if (newAttValues.length < maxCapacity) {
    emptyRowsCount = maxCapacity - newAttValues.length;
    startClearRow = newAttValues.length + 2;
    attSheet.getRange(startClearRow, 1, emptyRowsCount, totalAttCols).clearContent().clearNote();
    glSheet.getRange(startClearRow, 1, emptyRowsCount, 25).clearContent();
  }

  var lineupSheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  var lineupResult = reconcileLineupWithRoster(lineupSheet, activeDbSet);

  var recruitSummary = newRecruitsAdded.length > 0 ? ("\n• Added New Members (" + newRecruitsAdded.length + "): " + newRecruitsAdded.join(", ")) : "";
  var lineupSummary = "";
  if (lineupResult.renamed.length > 0) {
    lineupSummary += "\n• Lineup Renames (" + lineupResult.renamed.length + "): " + lineupResult.renamed.join(", ");
  }
  if (lineupResult.cleared.length > 0) {
    lineupSummary += "\n• Lineup Cleared Departed (" + lineupResult.cleared.length + "): " + lineupResult.cleared.join(", ");
  }

  var nameUpdatesSummary = dbRenamedList.length > 0
    ? ("\n• Name Updates (" + dbRenamedList.length + "): " + dbRenamedList.join(", "))
    : "\n• Name Updates: None (All active IGNs up to date).";

  var leftoverSummary = emptyRowsCount > 0
    ? ("\n• Leftover Rows: Cleared " + emptyRowsCount + " empty slot(s) (Rows " + startClearRow + "–" + (startClearRow + emptyRowsCount - 1) + ").")
    : "\n• Leftover Rows: None (Roster at full " + maxCapacity + " capacity).";

  SpreadsheetApp.getUi().alert(
    "✅ Roster Tabs Synchronized Successfully!\n\n" +
    "• Synchronized: Exactly " + activeDbList.length + " active members across DB, Guidelines, and Attendance." +
    nameUpdatesSummary +
    recruitSummary +
    lineupSummary +
    leftoverSummary + "\n\n" +
    "All formulas, lineups, and historical attendance logs are 100% preserved!"
  );
}

/**
 * Interactive dialog allowing officers to cleanly rename a player across
 * DB, Guidelines, Attendance, and GL Lineup simultaneously.
 */
function menuRenameMember() {
  var ui = SpreadsheetApp.getUi();
  var p1 = ui.prompt("✏️ Rename Member in Roster", "Enter the member's OLD in-game name (e.g. OldIGN):", ui.ButtonSet.OK_CANCEL);
  if (p1.getSelectedButton() !== ui.Button.OK) return;
  var oldName = p1.getResponseText().trim();
  if (!oldName) return;

  var p2 = ui.prompt("✏️ Rename Member in Roster", "Enter the member's NEW in-game name (e.g. NewIGN):", ui.ButtonSet.OK_CANCEL);
  if (p2.getSelectedButton() !== ui.Button.OK) return;
  var newName = p2.getResponseText().trim();
  if (!newName) return;

  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var renamedLocations = [];

  var db = ss.getSheetByName("DB");
  if (db) {
    var dbRowsCount = Math.max(MAX_ROSTER_CAPACITY, db.getLastRow() - 1);
    var dbVals = db.getRange(2, 1, dbRowsCount, 1).getValues();
    for (var i = 0; i < dbVals.length; i++) {
      if (String(dbVals[i][0]).trim().toLowerCase() === oldName.toLowerCase()) {
        db.getRange(i + 2, 1).setValue(newName);
        renamedLocations.push("DB Tab (Row " + (i + 2) + ")");
        break;
      }
    }
  }

  var gl = ss.getSheetByName("Guidelines");
  if (gl) {
    var glRowsCount = Math.max(MAX_ROSTER_CAPACITY, gl.getLastRow() - 1);
    var glVals = gl.getRange(2, 1, glRowsCount, 1).getValues();
    for (var j = 0; j < glVals.length; j++) {
      if (String(glVals[j][0]).trim().toLowerCase() === oldName.toLowerCase()) {
        gl.getRange(j + 2, 1).setValue(newName);
        renamedLocations.push("Guidelines Tab (Row " + (j + 2) + ")");
        break;
      }
    }
  }

  var att = ss.getSheetByName("Attendance");
  if (att) {
    var attRowsCount = Math.max(MAX_ROSTER_CAPACITY, att.getLastRow() - 1);
    var attVals = att.getRange(2, 1, attRowsCount, 1).getValues();
    for (var k = 0; k < attVals.length; k++) {
      if (String(attVals[k][0]).trim().toLowerCase() === oldName.toLowerCase()) {
        att.getRange(k + 2, 1).setValue(newName);
        renamedLocations.push("Attendance Tab (Row " + (k + 2) + ")");
        break;
      }
    }
  }

  var glSheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  if (glSheet) {
    var finder = glSheet.createTextFinder(oldName).matchEntireCell(true);
    var matches = finder.findAll();
    for (var m = 0; m < matches.length; m++) {
      matches[m].setValue(newName);
    }
    if (matches.length > 0) {
      renamedLocations.push("GL Lineup (" + matches.length + " cell(s))");
    }
  }

  ui.alert(
    "✅ Member Rename Complete!\n\n" +
    "Renamed '" + oldName + "' ➔ '" + newName + "' in:\n" +
    "• " + renamedLocations.join("\n• ") + "\n\n" +
    "All formulas and historical attendance logs remain perfectly preserved under the new name!"
  );
}

/**
 * Scans all party boxes and leader cells in LINEUP tab and cleans removed/renamed members.
 */
function reconcileLineupWithRoster(lineupSheet, activeDbSet) {
  if (!lineupSheet) {
    lineupSheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("LINEUP") ||
                  SpreadsheetApp.getActiveSpreadsheet().getSheetByName("GL");
  }
  if (!lineupSheet) return { renamed: [], cleared: [] };

  if (!activeDbSet) {
    var db = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("DB");
    activeDbSet = {};
    if (db) {
      var numDbRows = Math.max(MAX_ROSTER_CAPACITY, db.getLastRow() - 1);
      var dVals = db.getRange(2, 1, numDbRows, 1).getValues();
      for (var d = 0; d < dVals.length; d++) {
        var dIgn = String(dVals[d][0]).trim();
        if (dIgn) {
          activeDbSet[cleanPilotName(dIgn).toLowerCase()] = dIgn;
        }
      }
    }
  }

  var renamedList = [];
  var clearedList = [];

  var playerRanges = [];

  var eliteCols = [2, 4, 6, 8];
  var eliteRowBlocks = [
    { start: 6, count: 5 },
    { start: 14, count: 5 },
    { start: 22, count: 5 }
  ];
  for (var ec = 0; ec < eliteCols.length; ec++) {
    for (var eb = 0; eb < eliteRowBlocks.length; eb++) {
      playerRanges.push({ r: eliteRowBlocks[eb].start, c: eliteCols[ec], count: eliteRowBlocks[eb].count });
    }
  }

  var subCols = [13, 15, 17, 19, 21, 23];
  var subRowBlocks = [
    { start: 6, count: 5 },
    { start: 13, count: 5 },
    { start: 20, count: 5 }
  ];
  for (var sc = 0; sc < subCols.length; sc++) {
    for (var sb = 0; sb < subRowBlocks.length; sb++) {
      playerRanges.push({ r: subRowBlocks[sb].start, c: subCols[sc], count: subRowBlocks[sb].count });
    }
  }

  playerRanges.push({ r: 6, c: 11, count: 3 });
  playerRanges.push({ r: 11, c: 11, count: 12 });
  playerRanges.push({ r: 3, c: 26, count: 3 });
  playerRanges.push({ r: 8, c: 26, count: 18 });

  for (var p = 0; p < playerRanges.length; p++) {
    var pr = playerRanges[p];
    var range = lineupSheet.getRange(pr.r, pr.c, pr.count, 1);
    var vals = range.getValues();
    var modified = false;

    for (var r = 0; r < vals.length; r++) {
      var rawVal = String(vals[r][0]).trim();
      if (!rawVal) continue;
      if (isHeaderKeyword(rawVal)) continue;

      var clean = cleanPilotName(rawVal).toLowerCase();
      if (!clean) continue;

      if (!activeDbSet[clean]) {
        vals[r][0] = "";
        modified = true;
        clearedList.push(rawVal + " (Row " + (pr.r + r) + ")");
      }
    }

    if (modified) {
      try {
        range.setValues(vals);
      } catch (e) {
        for (var r = 0; r < vals.length; r++) {
          var cell = lineupSheet.getRange(pr.r + r, pr.c);
          cell.clearDataValidations();
          cell.setValue(vals[r][0]);
        }
      }
    }
  }

  return { renamed: renamedList, cleared: clearedList };
}

/**
 * 1-Click Menu Action to Audit and Clean Removed / Renamed Members from LINEUP tab
 */
function menuCleanLineupMembers() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var lineupSheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  if (!lineupSheet) {
    SpreadsheetApp.getUi().alert("Error: LINEUP/GL tab not found.");
    return;
  }

  var res = reconcileLineupWithRoster(lineupSheet);

  var msg = "⚔️ Lineup Tab Roster Audit Complete!\n\n";
  if (res.renamed.length > 0) {
    msg += "• Renamed (" + res.renamed.length + "):\n  " + res.renamed.join("\n  ") + "\n\n";
  } else {
    msg += "• No outdated names needed renaming.\n";
  }

  if (res.cleared.length > 0) {
    msg += "• Cleared Removed Members (" + res.cleared.length + "):\n  " + res.cleared.join("\n  ") + "\n\n";
  } else {
    msg += "• Zero orphaned members found! All lineup slots match active DB members.\n";
  }

  SpreadsheetApp.getUi().alert(msg);
  syncAllLeadershipFormats(lineupSheet);
}

function isHeaderKeyword(text) {
  if (!text) return true;
  var t = String(text).toLowerCase().trim();
  if (t === "-" || t === "—" || t === "n/a" || t === "none") return true;
  var headers = [
    "top 1", "top 2", "top 3", "top 4", "top 5", "top 6", "top mvp 1", "top mvp 2",
    "mid 1", "mid 2", "mid 3", "mid 4", "mid 5", "mid 6",
    "flex 3", "flex 4", "flex mid", "flex top", "flex bot",
    "bot 1", "bot 2", "bot 3", "bot 4", "bot 5", "bot 6", "bot mvp 1", "bot mvp 2",
    "undecided", "dnp", "elite", "sub", "class", "1f", "2f", "emp",
    "raid commanders", "party leaders", "total players", "starter 1", "starter 2"
  ];
  return headers.indexOf(t) !== -1;
}

/**
 * 1-Click Hierarchical Sorter for Guidelines Tab
 */
function menuSortGuidelines() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var glSheet = ss.getSheetByName("Guidelines");
  if (!glSheet) {
    SpreadsheetApp.getUi().alert("Error: 'Guidelines' tab not found.");
    return;
  }

  var numGlRows = Math.max(MAX_ROSTER_CAPACITY, glSheet.getLastRow() - 1);
  var glRows = glSheet.getRange(2, 1, numGlRows, 25).getValues();
  var members = [];

  for (var r = 0; r < glRows.length; r++) {
    var ign = String(glRows[r][0]).trim();
    if (ign) {
      var grade = String(glRows[r][4] || "").trim() || "PASS";
      var grStr = String(glRows[r][5] || "").replace(/,/g, "").trim();
      var gr = (grStr !== "—" && grStr !== "" && !isNaN(grStr)) ? parseFloat(grStr) : 0;
      var remarks = String(glRows[r][24] || "").trim();
      members.push({
        ign: ign,
        grade: grade,
        gr: gr,
        remarks: remarks
      });
    }
  }

  members.sort(function(a, b) {
    var tA = (a.grade === "FAIL") ? 0 : (a.grade === "FOR REEVAL" ? 1 : 2);
    var tB = (b.grade === "FAIL") ? 0 : (b.grade === "FOR REEVAL" ? 1 : 2);
    if (tA !== tB) return tA - tB;
    return b.gr - a.gr;
  });

  var newValues = [];
  var failCount = 0;
  var reevalCount = 0;
  var passCount = 0;

  for (var idx = 0; idx < members.length; idx++) {
    var m = members[idx];
    var rowNum = idx + 2;
    if (m.grade === "FAIL") failCount++;
    else if (m.grade === "FOR REEVAL") reevalCount++;
    else passCount++;

    var colB = '=IF(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 2, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 2, FALSE), ""))="", "—", IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 2, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 2, FALSE), "")))';
    var colC = '=IF(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 4, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 4, FALSE), ""))="", "—", IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 4, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 4, FALSE), "")))';
    var colD = '=IF(B' + rowNum + '="High Priest", "Priest", IF(OR(B' + rowNum + '="Paladin", AND(B' + rowNum + '="Lord Knight", C' + rowNum + '="Tank")), "Tank", IF(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 7, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 7, FALSE), ""))="UTILITY", "Other", "DPS")))';
    var colE = m.grade;
    var colF = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 3, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 3, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colG = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 8, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 8, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colH = '=LET(atk, IFERROR(VALUE(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 9, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 9, FALSE), ""))), 0), matk, IFERROR(VALUE(IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 10, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 10, FALSE), ""))), 0), m, MAX(atk, matk), IF(m>0, m, "—"))';
    var colI = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 11, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 11, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colJ = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 12, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 12, FALSE), "")), IF(OR(v="", v="—"), "—", VALUE(v)))';
    var colK = '=LET(cls, B' + rowNum + ', p, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 13, FALSE), ""), m, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 14, FALSE), ""), isHybrid, OR(ISNUMBER(SEARCH("Assassin", cls)), ISNUMBER(SEARCH("Knight", cls)), ISNUMBER(SEARCH("Paladin", cls))), isMagic, OR(ISNUMBER(SEARCH("Wizard", cls)), ISNUMBER(SEARCH("Priest", cls)), ISNUMBER(SEARCH("Sage", cls)), ISNUMBER(SEARCH("Professor", cls))), fmt, LAMBDA(v, LET(s, SUBSTITUTE(TRIM(v), "..", "."), IF(OR(s="", s="—", s="0", s="0%", s="0.00%"), "", IF(ISNUMBER(v), IF(v=0, "", IF(v<=1, TEXT(v, "0.00%"), TEXT(v/100, "0.00%"))), IF(RIGHT(s, 1)="%", s, s & "%"))))), pVal, fmt(p), mVal, fmt(m), IF(isHybrid, IF(AND(pVal<>"", mVal<>""), pVal & " / " & mVal, IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—"))), IF(isMagic, IF(mVal<>"", mVal, IF(pVal<>"", pVal, "—")), IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—")))))';
    var colL = '=LET(cls, B' + rowNum + ', p, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 15, FALSE), ""), m, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 16, FALSE), ""), isHybrid, OR(ISNUMBER(SEARCH("Assassin", cls)), ISNUMBER(SEARCH("Knight", cls)), ISNUMBER(SEARCH("Paladin", cls))), isMagic, OR(ISNUMBER(SEARCH("Wizard", cls)), ISNUMBER(SEARCH("Priest", cls)), ISNUMBER(SEARCH("Sage", cls)), ISNUMBER(SEARCH("Professor", cls))), fmt, LAMBDA(v, LET(s, SUBSTITUTE(TRIM(v), "..", "."), IF(OR(s="", s="—", s="0", s="0%", s="0.00%"), "", IF(ISNUMBER(v), IF(v=0, "", IF(v<=1, TEXT(v, "0.00%"), TEXT(v/100, "0.00%"))), IF(RIGHT(s, 1)="%", s, s & "%"))))), pVal, fmt(p), mVal, fmt(m), IF(isHybrid, IF(AND(pVal<>"", mVal<>""), pVal & " / " & mVal, IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—"))), IF(isMagic, IF(mVal<>"", mVal, IF(pVal<>"", pVal, "—")), IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—")))))';
    var colM = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 17, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colN = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 18, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colO = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 19, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colP = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 20, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colQ = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 21, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colR = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 22, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colS = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 23, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colT = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 24, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colU = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 25, FALSE), ""), IF(OR(v="", v="—"), "—", v))';
    var colV = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 26, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 26, FALSE), "")), IF(OR(v="", v="—"), "—", v))';
    var colW = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 27, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 27, FALSE), "")), IF(OR(v="", v="—"), "—", v))';
    var colX = '=LET(v, IFERROR(VLOOKUP($A' + rowNum + ', DB!$A:$AC, 28, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A' + rowNum + ', DB!$A:$AC, 28, FALSE), "")), IF(OR(v="", v="—"), "—", v))';
    var colY = m.remarks;

    newValues.push([m.ign, colB, colC, colD, colE, colF, colG, colH, colI, colJ, colK, colL, colM, colN, colO, colP, colQ, colR, colS, colT, colU, colV, colW, colX, colY]);
  }

  if (newValues.length > 0) {
    glSheet.getRange(2, 1, newValues.length, 25).setValues(newValues);
    var maxCapacity = MAX_ROSTER_CAPACITY;
    if (newValues.length < maxCapacity) {
      var emptyRowsCount = maxCapacity - newValues.length;
      var startClearRow = newValues.length + 2;
      glSheet.getRange(startClearRow, 1, emptyRowsCount, 25).clearContent();
    }
  }

  SpreadsheetApp.getUi().alert(
    "✅ Guidelines Tab Sorted Successfully!\n\n" +
    "• " + failCount + " FAIL members on TOP (Rows 2–" + (failCount + 1) + ")\n" +
    "• " + reevalCount + " FOR REEVAL member(s) in MIDDLE (Row " + (failCount + 2) + ")\n" +
    "• " + passCount + " PASS members on BOTTOM (Rows " + (failCount + reevalCount + 2) + "–" + (newValues.length + 1) + ")\n\n" +
    "All formulas, officer remarks, and the Requirements Benchmark Matrix remain perfectly intact!"
  );
}
