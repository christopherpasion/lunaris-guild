/**
 * AHC Valkyrie 5v5 PvP Tournament - Automated Google Form Generator
 * 
 * Creates a professional, branching Google Form with:
 *   - Section 1: Registration Mode (Full Team vs Solo Free Agent)
 *   - Section 2: Full 5-Man Team (Team Name, Captain + 4 Starters + 1 Sub with 14-class dropdowns)
 *   - Section 3: Solo Free Agent (IGN, Class Dropdown, Role Preference)
 *   - Links form responses directly into this Master Spreadsheet as a tab!
 * 
 * INSTRUCTIONS:
 * 1. Open the Master Google Spreadsheet:
 *    https://docs.google.com/spreadsheets/d/1Qdorrdue5l7iL6UN2KElxpJVxv0Kyo2UPupe9HQVv8o/edit
 * 2. In the top menu, click Extensions > Apps Script.
 * 3. Click the '+' button to add a new script file, name it 'Generate5v5Form.gs'.
 * 4. Paste this entire code into the editor.
 * 5. In the toolbar function dropdown, select 'createValkyrie5v5GoogleForm' and click 'Run'.
 * 6. Grant permissions if prompted.
 * 7. Check the Execution Log (View > Execution log) for your public Form link!
 */

function createValkyrie5v5GoogleForm() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var formTitle = "🏆 AHC Valkyrie 5v5 PvP Tournament Registration";
  
  // 1. Create the Form
  var form = FormApp.create(formTitle);
  
  // 2. Link Responses directly to this Master Spreadsheet
  form.setDestination(FormApp.DestinationType.SPREADSHEET, ss.getId());
  
  // 3. Configure Header & Description
  form.setDescription(
    "Official registration for the upcoming AHC Valkyrie 5v5 Inter-Guild PvP Tournament.\n\n" +
    "• Register your complete 5-man squad (Captain + 4 Starters + 1 Optional Reserve), OR\n" +
    "• Sign up as a Solo Free Agent looking for a team.\n" +
    "• Note: Only Character In-Game Names (IGNs) and Classes are needed—no Discord handles required!"
  );
  
  form.setConfirmationMessage(
    "🎉 Thank you for registering for the AHC Valkyrie 5v5 PvP Tournament!\n\n" +
    "Your response has been synchronized with the Guild 5v5 War Room roster.\n" +
    "Good luck in the arena!"
  );
  
  // Ragnarok 14 Playable Classes for Dropdowns
  var CLASSES = [
    "Lord Knight",
    "Paladin",
    "High Wizard",
    "Professor / Sage",
    "Sniper",
    "Bard",
    "Dancer",
    "High Priest",
    "Champion",
    "Assassin Cross",
    "Whitesmith",
    "Creator",
    "Rebel",
    "Druid"
  ];
  
  // ===========================================================================
  // SECTION 2: Full 5-Man Team Registration
  // ===========================================================================
  var teamPage = form.addPageBreakItem().setTitle("🛡️ Full 5-Man Team Registration");
  teamPage.setHelpText("Please enter your team name, captain details, and starting 5 lineup.");
  
  // Team Name
  form.addTextItem()
    .setTitle("Team Name")
    .setHelpText("e.g. AHC Alpha, Team Valkyrie, The Undefeated")
    .setRequired(true);

  // Confirmed Members in Team
  form.addMultipleChoiceItem()
    .setTitle("Confirmed Members in Team")
    .setHelpText("How many players are currently ready in your squad? (Teams with 2 to 4 players will be listed as recruiting)")
    .setChoiceValues([
      "2 Players (Captain + 1 Starter)",
      "3 Players (Captain + 2 Starters)",
      "4 Players (Captain + 3 Starters)",
      "5 Players (Complete 5-Man Squad)",
      "6 Players (Full Squad + 1 Reserve)"
    ])
    .setRequired(true);
    
  // Captain
  form.addTextItem()
    .setTitle("Captain In-Game Name (IGN)")
    .setRequired(true);
  form.addListItem()
    .setTitle("Captain Class / Job")
    .setChoiceValues(CLASSES)
    .setRequired(true);
    
  // Starter 2
  form.addTextItem()
    .setTitle("Starter 2 In-Game Name (IGN)")
    .setRequired(true);
  form.addListItem()
    .setTitle("Starter 2 Class / Job")
    .setChoiceValues(CLASSES)
    .setRequired(true);
    
  // Starter 3 (Optional)
  form.addTextItem()
    .setTitle("Starter 3 In-Game Name (IGN) [Optional]")
    .setHelpText("Leave blank if this slot is open / recruiting.")
    .setRequired(false);
  form.addListItem()
    .setTitle("Starter 3 Class / Job [Optional]")
    .setChoiceValues(CLASSES)
    .setRequired(false);
    
  // Starter 4 (Optional)
  form.addTextItem()
    .setTitle("Starter 4 In-Game Name (IGN) [Optional]")
    .setHelpText("Leave blank if this slot is open / recruiting.")
    .setRequired(false);
  form.addListItem()
    .setTitle("Starter 4 Class / Job [Optional]")
    .setChoiceValues(CLASSES)
    .setRequired(false);
    
  // Starter 5 (Optional)
  form.addTextItem()
    .setTitle("Starter 5 In-Game Name (IGN) [Optional]")
    .setHelpText("Leave blank if this slot is open / recruiting.")
    .setRequired(false);
  form.addListItem()
    .setTitle("Starter 5 Class / Job [Optional]")
    .setChoiceValues(CLASSES)
    .setRequired(false);
    
  // Optional Reserve
  form.addTextItem()
    .setTitle("Official Reserve In-Game Name (IGN) [Optional]")
    .setHelpText("Leave blank if you do not have an official substitute yet.")
    .setRequired(false);
  form.addListItem()
    .setTitle("Official Reserve Class / Job [Optional]")
    .setChoiceValues(CLASSES)
    .setRequired(false);

  // Roles Needed for Open Slots
  form.addCheckboxItem()
    .setTitle("Roles Needed for Open Slots [Optional]")
    .setHelpText("If your team has fewer than 5 players, what roles do you need?")
    .setChoiceValues([
      "🛡️ Tank (Paladin / Lord Knight)",
      "💚 Healer / Support (High Priest / Druid)",
      "🏹 Ranged DPS (Sniper / High Wizard / Rebel)",
      "⚔️ Melee DPS (Assassin Cross / Champion / Whitesmith)",
      "🎵 Utility / Buffs (Bard / Dancer / Professor)",
      "✨ Open to any class"
    ])
    .setRequired(false);
    
  // Team Notes
  form.addParagraphTextItem()
    .setTitle("Team Availability / Strategy Notes [Optional]")
    .setHelpText("e.g. Preferred scrimmage practice times, team focus")
    .setRequired(false);
    
  // After Section 2, the user submits the form
  teamPage.setGoToPage(FormApp.PageNavigationType.SUBMIT);
  
  // ===========================================================================
  // SECTION 3: Solo Free Agent Registration
  // ===========================================================================
  var soloPage = form.addPageBreakItem().setTitle("🙋 Solo Free Agent Registration");
  soloPage.setHelpText("Looking for a team? Register your character here so captains and officers can draft you!");
  
  // Solo IGN
  form.addTextItem()
    .setTitle("Your In-Game Name (IGN)")
    .setRequired(true);
    
  // Solo Class
  form.addListItem()
    .setTitle("Your Class / Job")
    .setChoiceValues(CLASSES)
    .setRequired(true);
    
  // Role Preference
  form.addMultipleChoiceItem()
    .setTitle("Role Preference")
    .setChoiceValues(["Starter", "Reserve / Substitute", "Flexible"])
    .setRequired(true);
    
  // Solo Notes
  form.addParagraphTextItem()
    .setTitle("Play Availability & Notes [Optional]")
    .setHelpText("e.g. Available every evening after 8 PM UTC+7, looking for competitive squad")
    .setRequired(false);
    
  // After Section 3, the user submits the form
  soloPage.setGoToPage(FormApp.PageNavigationType.SUBMIT);
  
  // ===========================================================================
  // SECTION 1: Category Selection with Branching
  // ===========================================================================
  var typeItem = form.addMultipleChoiceItem();
  typeItem.setTitle("Select Registration Category")
    .setHelpText("Are you registering a complete 5-man team or looking to join a team as a solo member?")
    .setRequired(true);
    
  var choiceTeam = typeItem.createChoice("🛡️ Full 5-Man Team (Captain registering squad)", teamPage);
  var choiceSolo = typeItem.createChoice("🙋 Solo Free Agent (Looking for a squad)", soloPage);
  typeItem.setChoices([choiceTeam, choiceSolo]);
  
  // Move typeItem to the very first position (index 0)
  form.moveItem(typeItem.getIndex(), 0);
  
  var pubUrl = form.getPublishedUrl();
  var editUrl = form.getEditUrl();
  
  Logger.log("==================================================================");
  Logger.log("🎉 VALKYRIE 5v5 GOOGLE FORM CREATED SUCCESSFULLY!");
  Logger.log("==================================================================");
  Logger.log("📋 PUBLIC SHAREABLE LINK (Send to Guild):");
  Logger.log(pubUrl);
  Logger.log("------------------------------------------------------------------");
  Logger.log("✏️ FORM EDIT LINK (Admin):");
  Logger.log(editUrl);
  Logger.log("------------------------------------------------------------------");
  Logger.log("📊 RESPONSES DESTINATION: Linked directly to Master Spreadsheet.");
  Logger.log("==================================================================");
  
  // Rename newly generated Form Responses tab to '5v5_Form_Responses'
  Utilities.sleep(1500);
  var sheets = ss.getSheets();
  for (var i = 0; i < sheets.length; i++) {
    var title = sheets[i].getName();
    if (title.indexOf("Form Responses") !== -1 || title.indexOf("Form responses") !== -1) {
      try {
        sheets[i].setName("5v5_Form_Responses");
        Logger.log("✅ Automatically renamed responses tab to: '5v5_Form_Responses'");
      } catch (e) {
        Logger.log("Responses tab: " + title);
      }
      break;
    }
  }
}
