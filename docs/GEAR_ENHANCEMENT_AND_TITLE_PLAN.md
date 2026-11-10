# Technical Architecture & Plan: Gear Enhancement, Rating & Title Auto-Extraction & Manual Editing

## 1. Executive Summary
Guild leadership maintains tracking columns in the Google Sheet `DB` tab:
- **Col 26 (Z)**: `Enhancement Weapon` (historically Col 17 / Q in 25-col layout)
- **Col 27 (AA)**: `Enhancement Accessories` (historically Col 18 / R)
- **Col 28 (AB)**: `Enhancement Armor` (historically Col 19 / S)
Alongside existing:
- **Col 3 (C)**: `GEAR RATING`
- **Col 5 (E)**: `TITLE`

> [!NOTE]
> **Column Mapping Evolution (34-Column Layout)**:
> In the active 34-column sheet layout, enhancement tracking columns reside at **Cols Z, AA, AB** (indices 25, 26, 27). Earlier references to Cols Q, R, S reflect the initial 25-column sheet revision prior to census and stat expansion.

This plan establishes **two complete, seamless workflows** for guild members:
1. **Automated AI Vision Extraction**: Attach in-game screenshots of the Guild Roster row, Title screen, or Enhance screen to `/profile`.
2. **Direct In-Discord Manual Editing (Zero Uploads Required)**: Members who do not want to upload screenshots can simply type `/profile`, click `🛡️ Edit Gear & Title`, enter their Title, Gear Rating, and 3 Enhancement levels directly into an interactive Discord modal, and save instantly.

---

## 2. Manual Editing Architecture (Zero-Upload Flow)

### A. The Discord Modal 5-Input Constraint
Discord limits every modal dialog to a strict maximum of 5 text inputs.
Attempting to combine combat stats (HP, ATK, DEF, MDEF, DMG Bonus) and gear stats (Title, Gear Rating, Weapon, Accessories, Armor) into a single 10-input modal will trigger `discord.HTTPException: 400 Bad Request` and crash the interaction.

### B. Two-Modal Clean Design
We organize the interactive buttons on `/profile` into two distinct, focused modals:
- **Button 1 (`⚔️ Edit Combat Stats`)**:
  - HP
  - Base ATK / MATK
  - DEF / MDEF
  - DMG Bonus %
  - ATK/MATK %
- **Button 2 (`🛡️ Edit Gear & Title`)**:
  - 1. **Title Rank** (e.g. `Pathfinder II`, `Trailblazer I`)
  - 2. **Combat Gear Rating** (e.g. `47493`)
  - 3. **Enhancement Weapon** (e.g. `60`)
  - 4. **Enhancement Accessories** (e.g. `60`)
  - 5. **Enhancement Armor** (e.g. `50`)

### C. Live Sync & Non-Destructive Update
When a member or officer submits the modal:
1. Validates and parses numeric values.
2. Updates SQLite `member_profiles` and Supabase PostgreSQL.
3. Batch updates Google Sheet `DB` tab:
   - `Col C`: Gear Rating
   - `Col E`: Title
   - `Col Z`: Enhancement Weapon (Col 26)
   - `Col AA`: Enhancement Accessories (Col 27)
   - `Col AB`: Enhancement Armor (Col 28)
4. Re-renders the profile card embed in place with live updated values and sends an ephemeral success confirmation.

---

## 3. In-Game Screenshot Cues & UI Anchors

### Screen A: Guild Member List / Roster Row
- Rating column -> `gear_rating`
- Title icon -> `title` (Blue star = Explorer, Purple star = Pathfinder, Gold sun = Trailblazer)

### Screen B: Title Screen
- `Now: <Title>` or `Current Title: <Title>` -> `title`

### Screen C: Gear Enhancement Screen (`Enhance`)
- Left equipment list badge levels:
  - Weapon -> `enhancement_weapon`
  - Accessories (Gloves, Rings) -> `enhancement_accessories`
  - Armor (Armor, Cape, Boots) -> `enhancement_armor`
- Right detail pane (`Enhance LV.XX`)

---

## 4. Implementation Steps

1. **`cogs/profile.py`**:
   - Create `GearEditModal` class with the 5 gear fields.
   - Add `🛡️ Edit Gear & Title` button to `ProfileView`.
   - Update `build_profile_embed()` to display Title, Gear Rating, and Enhancements.
   - Add `image4` and `image5` to `/profile`.
2. **`services/sheets.py`**:
   - Read and write active columns Z (26), AA (27), AB (28), C (3), and E (5).
3. **`database.py`**:
   - Add SQLite / PostgreSQL schema columns: `title`, `enhancement_weapon`, `enhancement_accessories`, `enhancement_armor`.
   - Update `save_member_profile()` and `get_member_profile()`.
4. **`services/ai_vision.py`**:
   - Update multimodal prompt and schema for Guild Roster, Title, and Enhancement screens.
5. **Testing & Deployment**:
   - Verify modal submission and sheet sync.
   - Deploy to Oracle Cloud VM and restart PM2 `ahc-bot`.
