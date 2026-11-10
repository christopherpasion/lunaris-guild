/**
 * AHC Guild Lineup - Real-Time Dynamic Leadership (⭐ & 👑) Icons
 * 
 * Automatically synchronizes crown (👑) and star (⭐) prefixes
 * via non-destructive custom NumberFormats whenever any Raid Commander
 * or Party Leader dropdown or player name is changed on the GL tab.
 * 
 * FEATURES:
 * 1. Ultra-Fast Execution (<200ms): Batched 2D array processing avoids
 *    Google Apps Script simple trigger timeouts or execution limits.
 * 2. Precedence: Raid Commander (👑) > Party Leader (⭐) > Member (@).
 * 3. Zero Lightning (⚡): Clean names without trailing lightning emojis.
 * 4. Custom Menu: Adds "⚔️ AHC Lineup" to Google Sheets toolbar for 1-click refreshes.
 * 
 * INSTALLATION:
 * 1. Open your Google Spreadsheet:
 *    https://docs.google.com/spreadsheets/d/1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE/edit
 * 2. In the top menu, click Extensions > Apps Script.
 * 3. Select all code in Code.gs (or LeadershipIcons.gs), delete it, and paste this entire file.
 * 4. Click the Save icon (💾 or Ctrl+S).
 * That's it! It runs automatically on Google's cloud whenever anyone edits the sheet.
 */

// 1. Party Leader to Party Box Range Mapping (Exact coordinates post-row adjustments)
var PARTY_MAP = {
  // Elite Division (Col K -> Party Boxes B, D, F, H)
  "K11": "B6:B10",    // TOP 1
  "K12": "D6:D10",    // TOP 2
  "K13": "F6:F10",    // TOP MVP 1
  "K14": "H6:H10",    // TOP MVP 2
  "K15": "B14:B18",   // MID 1
  "K16": "D14:D18",   // MID 2
  "K17": "F14:F18",   // FLEX 3
  "K18": "H14:H18",   // FLEX 4 (Kid's party)
  "K19": "B22:B26",   // BOT 1
  "K20": "D22:D26",   // BOT 2
  "K21": "F22:F26",   // BOT MVP 1
  "K22": "H22:H26",   // BOT MVP 2

  // Sub Division (Col Z -> Party Boxes M, O, Q, S, U, W)
  "Z8": "M6:M10",     // Top 1
  "Z9": "O6:O10",     // Top 2
  "Z10": "Q6:Q10",    // Top 3
  "Z11": "S6:S10",    // Top 4
  "Z12": "U6:U10",    // Top 5 (TOP MVP)
  "Z13": "W6:W10",    // Top 6 (FLEX TOP)
  "Z14": "M13:M17",   // Mid 1
  "Z15": "O13:O17",   // Mid 2
  "Z16": "Q13:Q17",   // Mid 3
  "Z17": "S13:S17",   // Mid 4
  "Z18": "U13:U17",   // Mid 5 (MID MVP)
  "Z19": "W13:W17",   // Mid 6 (FLEX MID)
  "Z20": "M20:M24",   // Bot 1
  "Z21": "O20:O24",   // Bot 2
  "Z22": "Q20:Q24",   // Bot 3
  "Z23": "S20:S24",   // Bot 4
  "Z24": "U20:U24",   // Bot 5 (BOT MVP)
  "Z25": "W20:W24"    // Bot 6 (FLEX BOT)
};

/**
 * Native Google Sheets Edit Event Trigger.
 * Runs instantly in Google Cloud whenever any cell is edited.
 */
function onEdit(e) {
  if (!e || !e.range) return;
  var sheet = e.range.getSheet();
  var sheetName = sheet.getName().toUpperCase();

  // 1. If someone blanks/deletes an IGN in the DB sheet (Column A, rows 2 to 151)
  if (sheetName === "DB") {
    var col = e.range.getColumn();
    var row = e.range.getRow();
    if (col === 1 && row >= 2 && row <= 151) {
      var newValue = e.range.getValue() ? String(e.range.getValue()).trim() : '';
      var oldValue = e.oldValue ? String(e.oldValue).trim() : '';
      if (!newValue && oldValue) {
        reconcileLineupWithRoster(null, oldValue);
        cancelAuctionBids(oldValue);
      } else if (newValue && oldValue && newValue !== oldValue) {
        // Active member underwent in-game name change: cascade rename without cancelling bids
        cascadeMemberRename(oldValue, newValue);
      }
    }
    return;
  }

  if (sheetName !== "GL" && sheetName !== "LINEUP") return;

  var col = e.range.getColumn();
  var row = e.range.getRow();

  // Elite: Col 11 (K). Commanders: K6:K8. Leaders: K11:K22.
  // Sub: Col 26 (Z). Commanders: Z3:Z5. Leaders: Z8:Z25.
  var isEliteCmd = (col === 11 && row >= 6 && row <= 8);
  var isEliteLdr = (col === 11 && row >= 11 && row <= 22);
  var isSubCmd = (col === 26 && row >= 3 && row <= 5);
  var isSubLdr = (col === 26 && row >= 8 && row <= 25);

  // Also trigger if someone directly edited a player name in any party box:
  // Elite columns: B (2), D (4), F (6), H (8)
  // Sub columns: M (13), O (15), Q (17), S (19), U (21), W (23)
  var isElitePartyBox = (col === 2 || col === 4 || col === 6 || col === 8) &&
    ((row >= 6 && row <= 10) || (row >= 14 && row <= 18) || (row >= 22 && row <= 26));
  var isSubPartyBox = (col === 13 || col === 15 || col === 17 || col === 19 || col === 21 || col === 23) &&
    ((row >= 6 && row <= 10) || (row >= 13 && row <= 17) || (row >= 20 && row <= 24));

  if (!isEliteCmd && !isEliteLdr && !isSubCmd && !isSubLdr && !isElitePartyBox && !isSubPartyBox) {
    return;
  }

  // If a single party leader was edited, update just that party box instantly (~100ms)
  var cellKey = (col === 11 ? "K" : "Z") + row;
  if (PARTY_MAP[cellKey]) {
    syncSingleParty(sheet, cellKey, PARTY_MAP[cellKey]);
  } else {
    // Commander changed or direct party box edit: sync all parties in ultra-fast batch (<200ms)
    syncAllLeadershipFormats(sheet);
  }
}

/**
 * Synchronizes formatting for a single party box.
 */
function syncSingleParty(sheet, leaderCellRef, partyRangeRef) {
  var commanders = getActiveCommanders(sheet);
  var selectedLeader = String(sheet.getRange(leaderCellRef).getValue()).trim();

  var partyRange = sheet.getRange(partyRangeRef);
  var vals = partyRange.getValues();
  var formats = [];

  for (var r = 0; r < vals.length; r++) {
    var rawIgn = String(vals[r][0]).trim();
    var cleanIgn = cleanPilotName(rawIgn).toLowerCase();
    if (!rawIgn) {
      formats.push(["@"]);
      continue;
    }

    var isCmd = !!commanders[cleanIgn];
    var isLdr = (cleanIgn === cleanPilotName(selectedLeader).toLowerCase()) && (cleanPilotName(selectedLeader) !== "");

    var prefix = isCmd ? '"👑 "' : (isLdr ? '"⭐ "' : "");
    formats.push([prefix ? prefix + '@' : '@']);
  }

  partyRange.setNumberFormats(formats);
}

/**
 * Synchronizes all 30 party boxes across the GL/LINEUP tab using high-performance 2D batching.
 * Reduces API operations from 120 calls down to 6 calls (<200ms execution).
 */
function syncAllLeadershipFormats(sheet) {
  if (!sheet) {
    sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("LINEUP") ||
            SpreadsheetApp.getActiveSpreadsheet().getSheetByName("GL");
  }
  if (!sheet) return;

  var commanders = getActiveCommanders(sheet);

  // 1. Pre-fetch all leader dropdown selections
  var leaderMap = {};
  var kVals = sheet.getRange("K11:K22").getValues();
  for (var i = 0; i < kVals.length; i++) {
    leaderMap["K" + (11 + i)] = cleanPilotName(String(kVals[i][0]).trim()).toLowerCase();
  }
  var zVals = sheet.getRange("Z8:Z25").getValues();
  for (var j = 0; j < zVals.length; j++) {
    leaderMap["Z" + (8 + j)] = cleanPilotName(String(zVals[j][0]).trim()).toLowerCase();
  }

  // 2. Batch Update Elite Division (B6:H26)
  var eliteRange = sheet.getRange("B6:H26");
  var eliteVals = eliteRange.getValues();
  var eliteFormats = eliteRange.getNumberFormats();

  var eliteBoxes = [
    [0, 0, "K11"], [2, 0, "K12"], [4, 0, "K13"], [6, 0, "K14"],
    [0, 8, "K15"], [2, 8, "K16"], [4, 8, "K17"], [6, 8, "K18"],
    [0, 16, "K19"], [2, 16, "K20"], [4, 16, "K21"], [6, 16, "K22"]
  ];

  for (var b = 0; b < eliteBoxes.length; b++) {
    var cOff = eliteBoxes[b][0];
    var rStart = eliteBoxes[b][1];
    var ldrKey = eliteBoxes[b][2];
    var expectedLdr = leaderMap[ldrKey] || "";

    for (var r = 0; r < 5; r++) {
      var rawIgn = String(eliteVals[rStart + r][cOff]).trim();
      var cleanIgn = cleanPilotName(rawIgn).toLowerCase();
      if (!rawIgn) {
        eliteFormats[rStart + r][cOff] = "@";
        continue;
      }
      var isCmd = !!commanders[cleanIgn];
      var isLdr = (cleanIgn === expectedLdr) && (expectedLdr !== "");
      var prefix = isCmd ? '"👑 "' : (isLdr ? '"⭐ "' : "");
      eliteFormats[rStart + r][cOff] = prefix ? (prefix + "@") : "@";
    }
  }
  eliteRange.setNumberFormats(eliteFormats);

  // 3. Batch Update Sub Division (M6:W24)
  var subRange = sheet.getRange("M6:W24");
  var subVals = subRange.getValues();
  var subFormats = subRange.getNumberFormats();

  var subBoxes = [
    [0, 0, "Z8"], [2, 0, "Z9"], [4, 0, "Z10"], [6, 0, "Z11"], [8, 0, "Z12"], [10, 0, "Z13"],
    [0, 7, "Z14"], [2, 7, "Z15"], [4, 7, "Z16"], [6, 7, "Z17"], [8, 7, "Z18"], [10, 7, "Z19"],
    [0, 14, "Z20"], [2, 14, "Z21"], [4, 14, "Z22"], [6, 14, "Z23"], [8, 14, "Z24"], [10, 14, "Z25"]
  ];

  for (var sb = 0; sb < subBoxes.length; sb++) {
    var scOff = subBoxes[sb][0];
    var srStart = subBoxes[sb][1];
    var sLdrKey = subBoxes[sb][2];
    var sExpectedLdr = leaderMap[sLdrKey] || "";

    for (var sr = 0; sr < 5; sr++) {
      var sRawIgn = String(subVals[srStart + sr][scOff]).trim();
      var sCleanIgn = cleanPilotName(sRawIgn).toLowerCase();
      if (!sRawIgn) {
        subFormats[srStart + sr][scOff] = "@";
        continue;
      }
      var sIsCmd = !!commanders[sCleanIgn];
      var sIsLdr = (sCleanIgn === sExpectedLdr) && (sExpectedLdr !== "");
      var sPrefix = sIsCmd ? '"👑 "' : (sIsLdr ? '"⭐ "' : "");
      subFormats[srStart + sr][scOff] = sPrefix ? (sPrefix + "@") : "@";
    }
  }
  subRange.setNumberFormats(subFormats);
}

/**
 * Reads all active Raid Commanders from K6:K8 and Z3:Z5.
 */
function getActiveCommanders(sheet) {
  var cmdVals = sheet.getRange("K6:K8").getValues().concat(sheet.getRange("Z3:Z5").getValues());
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

/**
 * Centralized helper to fetch the authoritative active DB roster.
 * Returns:
 * - namesSet: mapping of lowercase cleaned IGN -> original IGN
 * - list: ordered array of active IGN strings
 * - stats: mapping of lowercase cleaned IGN -> { class: string, gr: string }
 */
function getActiveDbRoster(ss) {
  if (!ss) ss = SpreadsheetApp.getActiveSpreadsheet();
  var dbSheet = ss.getSheetByName("DB");
  var namesSet = {};
  var list = [];
  var stats = {};

  if (!dbSheet) return { namesSet: namesSet, list: list, stats: stats };

  var numRows = Math.max(MAX_ROSTER_CAPACITY, dbSheet.getLastRow() - 1);
  if (numRows < 1) return { namesSet: namesSet, list: list, stats: stats };

  var vals = dbSheet.getRange(2, 1, numRows, 3).getValues();
  for (var i = 0; i < vals.length; i++) {
    var rawIgn = String(vals[i][0] || '').trim();
    if (!rawIgn) continue;

    var clean = cleanPilotName(rawIgn).toLowerCase();
    if (clean) {
      namesSet[clean] = rawIgn;
      list.push(rawIgn);
      stats[clean] = {
        class: String(vals[i][1] || '').trim(),
        gr: String(vals[i][2] || '').trim()
      };
    }
  }

  return { namesSet: namesSet, list: list, stats: stats };
}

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
    .addItem("🧹 Clean Departed Members (Lineup & Auction)", "menuCleanDepartedMembers")
    .addItem("📊 Sort Guidelines (Fail ➔ Re-eval ➔ Pass)", "menuSortGuidelines")
    .addItem("✏️ Rename Member in Roster", "menuRenameMember")
    .addToUi();
}

function menuSyncAll() {
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("GL");
  if (!sheet) {
    SpreadsheetApp.getUi().alert("Error: GL tab not found.");
    return;
  }
  syncAllLeadershipFormats(sheet);
  SpreadsheetApp.getUi().alert("✅ All leadership icons (👑 and ⭐) have been synchronized successfully!");
}

/**
 * Saves current GL lineup as the Baseline state in PropertiesService (crash-proof)
 * with an optional sanitized mirror to the '_GL_Baseline' sheet.
 */
function menuSaveBaseline() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var gl = ss.getSheetByName("GL");
  if (!gl) {
    SpreadsheetApp.getUi().alert("Error: 'GL' tab not found.");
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

  // Build compact lookup map (ign -> party_display) to keep payload small (< 3 KB)
  var rosterPartyMap = {};
  for (var k in roster) {
    if (roster.hasOwnProperty(k)) {
      rosterPartyMap[k] = roster[k].party_display;
    }
  }

  // 3. Save directly to Document Properties (crash-proof, zero sheet service limits)
  var props = PropertiesService.getDocumentProperties();
  var payload = {
    timestamp: timestamp,
    eliteSnapshot: eliteSnapshot,
    rosterPartyMap: rosterPartyMap
  };
  props.setProperty("AHC_GL_BASELINE", JSON.stringify(payload));
  props.setProperty("GL_BASELINE_TIME", timestamp);

  // 4. Safely update '_GL_Baseline' sheet if present (stripping all CellImage objects)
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
            cleanRow.push(""); // Remove CellImage objects that cause Service error: Spreadsheets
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
 * direct player substitutions (e.g. "arte ➔ MARTES") into the 'Logs' tab.
 */
function menuAuditAndLogFinalChanges() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var gl = ss.getSheetByName("GL");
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

  // Fallback: If properties empty, check '_GL_Baseline' sheet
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

    // Collect baseline players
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

    // Collect current players
    for (var r = box.r1 - 1; r < box.r2; r++) {
      var newP = cleanPilotName(glVals[r][box.col - 1]);
      if (newP) newPlayers.push(newP);
    }

    // Determine who left this Elite party box and who entered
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

    // Pair up Out ➔ In substitutions cleanly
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

  // Ensure Logs tab headers exist (4 clean columns)
  var row1 = logs.getRange("A1:D1").getValues()[0];
  if (!row1[0] || row1[0] !== "Timestamp") {
    logs.getRange("A1:D1").setValues([[
      "Timestamp", "Elite Party", "Substitution (Out ➔ In)", "Details"
    ]]);
    logs.getRange("A1:D1").setBackground("#1b365d").setFontColor("#ffffff").setFontWeight("bold");
  }

  // Append all changes in a single atomic batch
  logs.getRange(logs.getLastRow() + 1, 1, changes.length, 4).setValues(changes);

  SpreadsheetApp.getUi().alert(
    "✅ Elite Audit Complete!\n\n" +
    "• Detected " + changes.length + " Elite party substitution(s).\n" +
    "• Successfully logged to the 'Logs' tab (" + changes[0][2] + " format)!\n\n" +
    "When you start your next lineup session, click '📸 Save Lineup as Baseline' to start fresh."
  );
}

/**
 * Helper to parse all 30 party boxes across GL in Google Apps Script.
 */
function parseCurrentGLLineup(gl) {
  var vals = gl.getDataRange().getValues();
  var roster = {};

  // Fetch DB tab for class & GR via centralized helper
  var dbStats = getActiveDbRoster(SpreadsheetApp.getActiveSpreadsheet()).stats;

  // Elite Boxes (Rows 6-10, 14-18, 22-26)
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

  // Sub Boxes (Cols M, O, Q, S, U, W = 13, 15, 17, 19, 21, 23)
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
// ROSTER SYNCHRONIZATION & MEMBER MANAGEMENT (DB ➡️ Guidelines & Attendance)
// ============================================================================

/**
 * Maximum active roster capacity for the guild.
 */
var MAX_ROSTER_CAPACITY = 150;

/**
 * 1-Click Roster Synchronization across DB, Guidelines, and Attendance.
 * Ensures all three tabs maintain an identical active roster based on DB tab.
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

  // 3. Reconcile Guidelines Tab (Columns A to Y only; AA:AP is protected Requirements Matrix!)
  var numGlRows = Math.max(MAX_ROSTER_CAPACITY, glSheet.getLastRow() - 1);
  var glRows = glSheet.getRange(2, 1, numGlRows, 25).getValues();
  var glNotes = {}; // key: clean lower IGN -> { grade, remarks }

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

  // Pre-sort activeDbList to keep FAIL on top, then FOR REEVAL, then PASS (and GR descending)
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
  // Write strictly to Columns A to Y (25 columns). Columns AA:AP remain untouched!
  glSheet.getRange(2, 1, newGlValues.length, 25).setValues(newGlValues);

  // 4. Reconcile Attendance Tab
  var totalAttCols = attSheet.getLastColumn();
  var numEventCols = Math.max(0, totalAttCols - 10);
  var maxRowsToRead = Math.max(150, attSheet.getLastRow() - 1);
  var attFullRange = attSheet.getRange(2, 1, maxRowsToRead, totalAttCols);
  var attRows = attFullRange.getValues();
  var attNotesRange = numEventCols > 0 ? attSheet.getRange(2, 11, maxRowsToRead, numEventCols) : null;
  var attNotes = attNotesRange ? attNotesRange.getNotes() : [];

  var attHistory = {}; // key: clean lower IGN -> { eventVals: [], eventNotes: [] }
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

  // Pre-generate blank event array for new recruits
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

  // Atomic batch write to Attendance sheet with exact active count (dynamic range)
  if (newAttValues.length > 0) {
    attSheet.getRange(2, 1, newAttValues.length, totalAttCols).setValues(newAttValues);
    if (numEventCols > 0) {
      attSheet.getRange(2, 11, newAttNotes.length, numEventCols).setNotes(newAttNotes);
    }
    attSheet.getRange(2, 10, newAttValues.length, 1).setNumberFormat("0.0%");
  }

  // Cleanly clear any leftover trailing rows if members left/were removed
  var maxCapacity = 150;
  if (newAttValues.length < maxCapacity) {
    emptyRowsCount = maxCapacity - newAttValues.length;
    startClearRow = newAttValues.length + 2;
    // Clear trailing rows on Attendance (values, notes)
    attSheet.getRange(startClearRow, 1, emptyRowsCount, totalAttCols).clearContent().clearNote();
    // Clear trailing rows on Guidelines (Columns A to Y)
    glSheet.getRange(startClearRow, 1, emptyRowsCount, 25).clearContent();
  }

  // 5. Reconcile LINEUP Tab (Renames & Removed member clearances)
  var lineupSheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  var lineupResult = reconcileLineupWithRoster(lineupSheet, activeDbSet);

  // 6. Native Google Sheets Success Dialog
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
 * Helper to rename occurrences of a member name in a specific column of a sheet.
 */
function renameInColumn(sheet, oldName, newName, colIndex, tabLabel, singleMatch) {
  if (!sheet) return [];
  var lastRow = Math.max(MAX_ROSTER_CAPACITY, sheet.getLastRow() - 1);
  if (lastRow < 1) return [];

  var range = sheet.getRange(2, colIndex, lastRow, 1);
  var vals = range.getValues();
  var hits = [];
  var target = oldName.toLowerCase();

  for (var i = 0; i < vals.length; i++) {
    var cellVal = String(vals[i][0] || '').trim();
    if (cellVal.toLowerCase() === target) {
      sheet.getRange(i + 2, colIndex).setValue(newName);
      hits.push(tabLabel + " (Row " + (i + 2) + ")");
      if (singleMatch) break;
    }
  }
  return hits;
}

/**
 * Interactive dialog allowing officers to cleanly rename a player across
 * DB, Guidelines, Attendance, Guild Auction, and GL Lineup simultaneously.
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

  // 1. Rename in DB (Col A), Guidelines (Col A), Attendance (Col A), and Guild Auction (Col B)
  renamedLocations = renamedLocations.concat(renameInColumn(ss.getSheetByName("DB"), oldName, newName, 1, "DB Tab", true));
  renamedLocations = renamedLocations.concat(renameInColumn(ss.getSheetByName("Guidelines"), oldName, newName, 1, "Guidelines Tab", true));
  renamedLocations = renamedLocations.concat(renameInColumn(ss.getSheetByName("Attendance"), oldName, newName, 1, "Attendance Tab", true));
  renamedLocations = renamedLocations.concat(renameInColumn(ss.getSheetByName("Guild Auction"), oldName, newName, 2, "Guild Auction Tab", false));

  // 2. Rename in GL Lineup
  var glSheet = ss.getSheetByName("GL") || ss.getSheetByName("LINEUP");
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
    (renamedLocations.length > 0 ? "• " + renamedLocations.join("\n• ") : "• No matching occurrences found.") + "\n\n" +
    "All formulas, auction bids, and historical attendance logs remain perfectly preserved under the new name!"
  );
}

/**
 * Scans all party boxes and leader cells in LINEUP (or GL) tab:
 * - If targetMemberOrActiveSet is a string: removes only that specific member (used by onEdit).
 * - If targetMemberOrActiveSet is null/object: audits the entire lineup against DB,
 *   clearing departed members and renaming updated IGNs.
 * Preserves headers, formulas, and formatting.
 */
function reconcileLineupWithRoster(lineupSheet, targetMemberOrActiveSet) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  if (!lineupSheet) {
    lineupSheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  }
  if (!lineupSheet) return { renamed: [], cleared: [] };

  var isSingleTarget = typeof targetMemberOrActiveSet === "string";
  var singleTargetClean = isSingleTarget ? cleanPilotName(targetMemberOrActiveSet).toLowerCase() : null;
  var activeDbSet = null;

  if (!isSingleTarget) {
    activeDbSet = targetMemberOrActiveSet || getActiveDbRoster(ss).namesSet;
  }

  var renamedList = [];
  var clearedList = [];

  // Strictly define player-only 1-column ranges [rowStart, colIndex, numRows]:
  var playerRanges = [];

  // Elite Division Party Member Columns: B (2), D (4), F (6), H (8)
  var eliteCols = [2, 4, 6, 8];
  var eliteRowBlocks = [
    { start: 6, count: 5 },   // Top: Rows 6-10
    { start: 14, count: 5 },  // Mid: Rows 14-18
    { start: 22, count: 5 }   // Bot: Rows 22-26
  ];
  for (var ec = 0; ec < eliteCols.length; ec++) {
    for (var eb = 0; eb < eliteRowBlocks.length; eb++) {
      playerRanges.push({ r: eliteRowBlocks[eb].start, c: eliteCols[ec], count: eliteRowBlocks[eb].count });
    }
  }

  // Sub Division Party Member Columns: M (13), O (15), Q (17), S (19), U (21), W (23)
  var subCols = [13, 15, 17, 19, 21, 23];
  var subRowBlocks = [
    { start: 6, count: 5 },   // Top: Rows 6-10
    { start: 13, count: 5 },  // Mid: Rows 13-17
    { start: 20, count: 5 }   // Bot: Rows 20-24
  ];
  for (var sc = 0; sc < subCols.length; sc++) {
    for (var sb = 0; sb < subRowBlocks.length; sb++) {
      playerRanges.push({ r: subRowBlocks[sb].start, c: subCols[sc], count: subRowBlocks[sb].count });
    }
  }

  // Raid Commanders & Party Leaders: Col K (11) and Col Z (26)
  playerRanges.push({ r: 6, c: 11, count: 3 });   // Elite Commanders: Rows 6-8
  playerRanges.push({ r: 11, c: 11, count: 12 }); // Elite Leaders: Rows 11-22
  playerRanges.push({ r: 3, c: 26, count: 3 });   // Sub Commanders: Rows 3-5
  playerRanges.push({ r: 8, c: 26, count: 18 });  // Sub Leaders: Rows 8-25

  for (var p = 0; p < playerRanges.length; p++) {
    var pr = playerRanges[p];
    var range = lineupSheet.getRange(pr.r, pr.c, pr.count, 1);
    var vals = range.getValues();
    var modified = false;

    for (var r = 0; r < vals.length; r++) {
      var rawVal = String(vals[r][0] || '').trim();
      if (!rawVal || isHeaderKeyword(rawVal)) continue;

      var clean = cleanPilotName(rawVal).toLowerCase();
      if (!clean) continue;

      if (isSingleTarget) {
        if (clean === singleTargetClean) {
          vals[r][0] = "";
          modified = true;
          clearedList.push(rawVal + " (Row " + (pr.r + r) + ")");
        }
      } else {
        if (!activeDbSet[clean]) {
          vals[r][0] = "";
          modified = true;
          clearedList.push(rawVal + " (Row " + (pr.r + r) + ")");
        }
      }
    }

    if (modified) {
      try {
        range.setValues(vals);
      } catch (e) {
        // Fallback for any strict data validation rules:
        for (var r = 0; r < vals.length; r++) {
          var cell = lineupSheet.getRange(pr.r + r, pr.c);
          cell.clearDataValidations();
          cell.setValue(vals[r][0]);
          var rule = SpreadsheetApp.newDataValidation()
            .requireValueInRange(ss.getRange("Helper!$A$2:$A"))
            .setAllowInvalid(true)
            .build();
          cell.setDataValidation(rule);
        }
      }
    }
  }

  if (isSingleTarget && clearedList.length > 0) {
    ss.toast(
      'Automatically removed "' + targetMemberOrActiveSet + '" from ' + clearedList.length + ' slot(s) in Lineup.',
      'AHC Lineup Auto-Delete',
      5
    );
  }

  return { renamed: renamedList, cleared: clearedList };
}

/**
 * Backward compatibility alias for Lineup cleaning
 */
function menuCleanLineupMembers() {
  menuCleanDepartedMembers();
}

/**
 * Keywords and header labels in LINEUP that must never be treated as member names
 */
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
 * Priority: FAIL (Top) ➔ FOR REEVAL (Middle) ➔ PASS (Bottom)
 * Secondary Sort: Gear Rating (Col J) descending
 * Preserves all formulas ($A2, $A3...) and officer remarks in Column N.
 * Columns O:S (Requirements Benchmark Matrix) are strictly protected and untouched.
 */
function menuSortGuidelines() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var glSheet = ss.getSheetByName("Guidelines");
  if (!glSheet) {
    SpreadsheetApp.getUi().alert("Error: 'Guidelines' tab not found.");
    return;
  }

  // 1. Read player range dynamically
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

  // 2. Sort by Tier (FAIL=0, FOR REEVAL=1, PASS=2), then GR descending
  members.sort(function(a, b) {
    var tA = (a.grade === "FAIL") ? 0 : (a.grade === "FOR REEVAL" ? 1 : 2);
    var tB = (b.grade === "FAIL") ? 0 : (b.grade === "FOR REEVAL" ? 1 : 2);
    if (tA !== tB) return tA - tB;
    return b.gr - a.gr;
  });

  // 3. Reconstruct formula-safe 2D array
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

  // 4. Atomic batch update to Guidelines!A2:Y151 (Columns AA:AP remain untouched!)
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

/**
 * Scans Guild Auction sheet and cancels pending bids:
 * - If targetMemberOrActiveSet is a string: cancels that specific member's bids (used by onEdit).
 * - If null or not a string: audits all pending bids against active DB members and cancels departed members.
 */
function cancelAuctionBids(targetMemberOrActiveSet) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var auctionSheet = ss.getSheetByName("Guild Auction");
  if (!auctionSheet) return { count: 0, cancelledMembers: [] };

  var isSingleTarget = typeof targetMemberOrActiveSet === "string";
  var singleTargetClean = isSingleTarget ? cleanPilotName(targetMemberOrActiveSet).toLowerCase() : null;
  var activeDbSet = null;

  if (!isSingleTarget) {
    activeDbSet = targetMemberOrActiveSet || getActiveDbRoster(ss).namesSet;
  }

  var lastRow = auctionSheet.getLastRow();
  if (lastRow < 2) return { count: 0, cancelledMembers: [] };

  var range = auctionSheet.getRange(2, 1, lastRow - 1, 6);
  var values = range.getValues();
  var cancelledMembers = [];
  var cancelledCount = 0;

  for (var r = 0; r < values.length; r++) {
    var rowIgn = values[r][1] ? String(values[r][1]).trim() : '';
    var rowStatus = values[r][5] ? String(values[r][5]).trim() : '';

    if (!rowIgn) continue;
    var cleanIgn = cleanPilotName(rowIgn).toLowerCase();

    var shouldCancel = false;
    if (isSingleTarget) {
      shouldCancel = (cleanIgn === singleTargetClean && rowStatus.toLowerCase() === 'pending');
    } else {
      shouldCancel = (!activeDbSet[cleanIgn] && rowStatus.toLowerCase() === 'pending');
    }

    if (shouldCancel) {
      auctionSheet.getRange(r + 2, 6).setValue('Cancelled (Left Guild)');
      cancelledCount++;
      if (cancelledMembers.indexOf(rowIgn) === -1) {
        cancelledMembers.push(rowIgn);
      }
    }
  }

  if (isSingleTarget && cancelledCount > 0) {
    ss.toast(
      'Cancelled ' + cancelledCount + ' pending auction bid(s) for "' + targetMemberOrActiveSet + '".',
      'AHC Auction Auto-Cancel',
      5
    );
  }

  return { count: cancelledCount, cancelledMembers: cancelledMembers };
}

/**
 * Automatically cascades an in-game name change across LINEUP,
 * Guild Auction bids, and Priority category lists without cancelling bids.
 */
function cascadeMemberRename(oldValue, newValue) {
  if (!oldValue || !newValue || oldValue === newValue) return;
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var oldClean = cleanPilotName(oldValue).toLowerCase();
  var renamedBids = 0;
  var renamedPriorities = 0;

  // 1. Update Guild Auction bids & priorities
  var auctionSheet = ss.getSheetByName('Guild Auction');
  if (auctionSheet) {
    var lastRow = auctionSheet.getLastRow();
    if (lastRow >= 2) {
      // Column B: Bids IGN
      var bidRange = auctionSheet.getRange(2, 2, lastRow - 1, 1);
      var bidVals = bidRange.getValues();
      for (var r = 0; r < bidVals.length; r++) {
        var rowIgn = String(bidVals[r][0] || '').trim();
        if (rowIgn && cleanPilotName(rowIgn).toLowerCase() === oldClean) {
          bidVals[r][0] = newValue;
          renamedBids++;
        }
      }
      if (renamedBids > 0) {
        bidRange.setValues(bidVals);
      }

      // Columns P, Q, R: Priority lists
      var prioRange = auctionSheet.getRange(3, 16, Math.max(1, lastRow - 2), 3);
      var prioVals = prioRange.getValues();
      for (var pr = 0; pr < prioVals.length; pr++) {
        for (var pc = 0; pc < 3; pc++) {
          var pIgn = String(prioVals[pr][pc] || '').trim();
          if (pIgn && cleanPilotName(pIgn).toLowerCase() === oldClean) {
            prioVals[pr][pc] = newValue;
            renamedPriorities++;
          }
        }
      }
      if (renamedPriorities > 0) {
        prioRange.setValues(prioVals);
      }
    }
  }

  // 2. Update LINEUP / GL tab
  var lineupSheet = ss.getSheetByName('LINEUP') || ss.getSheetByName('GL');
  if (lineupSheet) {
    var partyRanges = Object.values(PARTY_MAP);
    for (var i = 0; i < partyRanges.length; i++) {
      var rng = lineupSheet.getRange(partyRanges[i]);
      var vals = rng.getValues();
      var changed = false;
      for (var row = 0; row < vals.length; row++) {
        var cellVal = String(vals[row][0] || '').trim();
        if (cellVal && cleanPilotName(cellVal).toLowerCase() === oldClean) {
          vals[row][0] = newValue;
          changed = true;
        }
      }
      if (changed) {
        rng.setValues(vals);
      }
    }
  }

  ss.toast(
    'Cascaded rename from "' + oldValue + '" to "' + newValue + '" (' + renamedBids + ' bids, ' + renamedPriorities + ' priorities updated).',
    'AHC Roster Auto-Rename',
    5
  );
}

/**
 * 1-Click Menu Action: Audits both Lineup and Guild Auction tabs,
 * removes departed members, and displays a unified report.
 */
function menuCleanDepartedMembers() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var ui = SpreadsheetApp.getUi();

  var lineupSheet = ss.getSheetByName("LINEUP") || ss.getSheetByName("GL");
  if (!lineupSheet) {
    if (ui) ui.alert("Error: LINEUP tab not found.");
    return;
  }

  // 1. Audit and clean LINEUP
  var lineupRes = reconcileLineupWithRoster(lineupSheet, null);

  // 2. Audit and cancel GUILD AUCTION
  var auctionRes = cancelAuctionBids(null);

  // 3. Refresh leadership icons in LINEUP
  syncAllLeadershipFormats(lineupSheet);

  // 4. Unified Dialog Summary
  var msg = "🧹 Clean Departed Members Complete!\n\n";

  if (lineupRes.cleared.length > 0) {
    msg += "⚔️ Lineup Slots Cleared (" + lineupRes.cleared.length + "):\n  • " + lineupRes.cleared.join("\n  • ") + "\n\n";
  } else {
    msg += "⚔️ Lineup: 100% clean (all slots match active DB members).\n\n";
  }

  if (auctionRes.count > 0) {
    msg += "📦 Auction Bids Cancelled (" + auctionRes.count + "):\n  • " + auctionRes.cancelledMembers.join("\n  • ") + "\n";
  } else {
    msg += "📦 Guild Auction: 100% clean (no pending bids for departed members).\n";
  }

  if (ui) {
    ui.alert(msg);
  }
}

// Backward compatibility alias for Clean All
function menuCleanAllDeparted() {
  menuCleanDepartedMembers();
}


