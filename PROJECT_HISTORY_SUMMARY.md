# LUNARIS: Master Project History & Architectural Record

**Generated / Updated**: November 10, 2026  
**System**: LUNARIS Command Center (Next.js 16 Web Portal, Discord Bot `LUNARIS Bot #9504`, Oracle Cloud Infrastructure, Supabase PostgreSQL, Google Sheets Downstream Mirror, Cloudflare R2)  
**Author / Lead Architect**: 30-Year Veteran Senior Software Engineer / Technical Architect  
**Active Repository**: `christopherpasion/lunaris-guild`  
**Archival Cold Backup**: `christopherpasion/lunaris-onboarding` (Milestone 1–3 Complete Audit Trail)  

---

## Table of Contents
1. [System Architecture & Hybrid Topology](#1-system-architecture--hybrid-topology)
2. [Guild Identity, Division Restructuring & Role Architecture](#2-guild-identity-division-restructuring--role-architecture)
3. [Canonical Class Standardization & 4-Combat-Role Matrix](#3-canonical-class-standardization--4-combat-role-matrix)
4. [Member Identity & Existing Member Safeguard](#4-member-identity--existing-member-safeguard)
5. [Calamity Zone (CZ) Raid Engine](#5-calamity-zone-cz-raid-engine)
6. [Option A Web Authority & Downstream Sheets Mirror](#6-option-a-web-authority--downstream-sheets-mirror)
7. [Guild Auction Ledger & Inactive Exclusion Engine](#7-guild-auction-ledger--inactive-exclusion-engine)
8. [Security, Session Versioning & Disaster Recovery](#8-security-session-versioning--disaster-recovery)
9. [Historical Foundations: Census, Vision & Attendance](#9-historical-foundations-census-vision--attendance)
10. [Complete Slash Command & API Route Index](#10-complete-slash-command--api-route-index)
11. [Deployment & Operational Runbook](#11-deployment--operational-runbook)

---

## 1. System Architecture & Hybrid Topology

The LUNARIS platform is a mission-critical, enterprise guild management platform designed for competitive MMORPG operations (War of Emperium, Nightmare Calamity Zone raids, tactical roster management, and gear progression).

```mermaid
flowchart TD
    subgraph Clients & Ingress
        U1[Guild Members & Officers] -->|Browser / HTTPS| Web[Next.js 16 Web Portal: Vercel]
        U2[Discord Community] -->|Slash Commands & Modals| Bot[Python Discord Bot: LUNARIS Bot #9504]
    end

    subgraph Authoritative Single Source of Truth SSOT
        Web <-->|PostgreSQL Client / RPCs| DB[(Supabase Cloud PostgreSQL)]
        Bot <-->|psycopg2 Connection Pool / RPCs| DB
    end

    subgraph Downstream Mirror & Worker Loops
        Bot -->|30-min Periodic Reconciliation Loop| GSheets[Google Sheets 34-Col Master DB]
        Web -->|On-Demand Sync Trigger: guild_settings| Bot
        Bot -->|Tier 1 / Tier 2 Embed Notices| DiscordAlerts[Discord #officer-alerts Channel]
    end

    subgraph Auxiliary & Storage Services
        Bot <-->|Gemini Multimodal API| Vision[Google Gemini AI Vision: OCR]
        Bot & Web <-->|S3 Compatible API| R2[Cloudflare R2: Backups & Screenshots]
        Bot -->|Local WAL-mode State| SQLite[(Local SQLite: onboarding.db)]
    end
```

### Production Specifications:
- **Web Portal**: Next.js 16 (App Router), React 18, Tailwind CSS, TypeScript 5.5, hosted on Vercel (`https://www.lunaris-guild.online`).
- **Discord Bot**: Python 3.10 running under PM2 daemon (`ahc-bot`) on Oracle Cloud Infrastructure (OCI) Ubuntu VM (`<PRODUCTION_OCI_VM_IP>`).
- **Authoritative Datastore**: Supabase Cloud PostgreSQL 15 with Row-Level Security (RLS), atomic transactional PL/pgSQL RPCs, and connection pooling.
- **Downstream Synchronization Mirror**: Google Sheets API v4 with pace-limited backoff and automatic retry queues.
- **Disaster Recovery**: Automated daily encrypted database snapshots and screenshot archives stored in Cloudflare R2 bucket `lunaris-backups`.

---

## 2. Guild Identity, Division Restructuring & Role Architecture

As the guild expanded across multiple game titles, the organizational hierarchy was restructured to maintain operational clarity, strict access gating, and division-level exclusivity.

### A. Division Exclusivity & Member Tiers
Guild membership is divided into two primary operational game divisions:
1. **RONW (`Ragnarok Online: The New World`)**:
   - **Role ID**: `1526892371487227924` (`Member / RONW`)
   - Primary competitive division for War of Emperium and Nightmare Calamity Zone progression.
2. **ROMC (`Ragnarok Origin Classic`)**:
   - **Role ID**: `1340143822113476650` (`ROMC Member`)
   - Classic division operations with isolated roster, attendance, and guild channels.

> [!IMPORTANT]
> **Strict Division Exclusivity**: Enforced in [`cogs/attendance.py`](file:///c:/projects/ahc-onboarding/cogs/attendance.py) and [`cogs/lunaris_onboarding.py`](file:///c:/projects/ahc-onboarding/cogs/lunaris_onboarding.py). The bot strictly prevents cross-assignment between RONW and ROMC memberships, preventing attendance pollution.

#### Operational Tiers:
- **Elite Member** (`1556145924244377600`): Core WoE first-line roster with priority auction weight and dedicated strategy voice channels.
- **Sub Member** (`1556145925926428713`): Roster substitutes and tactical bench members.

---

### B. Officer Role Set Unification (`TASK-P1-05 Step 1.5B`)
Historically, Discord officer roles and Web Portal admin permissions drifted. Under Step 1.5B, Python [`config.py`](file:///c:/projects/ahc-onboarding/config.py) and Next.js `src/lib/officer.ts` were unified to evaluate the **Canonical Officer Set**:

| Role Name / Function | Role ID | Scope & Capabilities |
| :--- | :---: | :--- |
| **Primary Officer** | `1313389172643463209` | Full administrative control across Web Portal, SQL mutations, and Bot `/admin`. |
| **Recruiter / Job Change Reviewer** | `1559808903665946634` | Member onboarding screening, IGN binding, and class change approval rights. |
| **Bot Moderator** | `1559809488637268029` | Command oversight, voice channel audits, and rate-limit administration. |
| **Legacy ROW Officer** | `1527203718595088434` | Backward-compatible officer permissions for historical thread maintenance. |
| **Legacy ROW Warden** | `1533493352043909395` | Backward-compatible moderation permissions. |
| **Legacy ROW Officer Alt** | `1556059862348202077` | Backward-compatible officer permissions. |

**Cross-System Demotion Security**:
- If an officer is demoted or leaves the Discord guild, Next.js server session validation (`validateServerSession`) queries the Discord Gateway API. If the user no longer possesses a valid officer role, their admin portal session is **revoked immediately** (403 Forbidden).

---

## 3. Canonical Class Standardization & 4-Combat-Role Matrix

To resolve discrepancies caused by translated client versions, user typos, and community slang, the platform enforces **15 Canonical Class Names** in [`src/lib/class-names.ts`](file:///c:/projects/ahc-onboarding/src/lib/class-names.ts) and [`cogs/lunaris_onboarding.py`](file:///c:/projects/ahc-onboarding/cogs/lunaris_onboarding.py).

### The Canonical 15 Classes & Combat Matrix:

| Canonical Class | Normalized Slang / Aliases | Combat Role | Tactical Battlefield Focus |
| :--- | :--- | :---: | :--- |
| **Lord Knight** | Knight | **Tank** | Frontline physical disruption, Bowling Bash, charge control |
| **Paladin** | Crusader | **Tank** | Devotion bodyguarding, Grand Cross burst, sacrificial shield |
| **High Wizard** | Wizard | **DPS** | AoE elemental storm control, Meteor Storm, zone denial |
| **Professor** | Scholar, Sage | **Support** | Dispel, SP battery, Land Protector magical immunity |
| **Druid** | Alithea | **Healer** | Nature restoration, team cleanse, sustained party heals |
| **Sniper** | Hunter | **DPS** | Long-range physical burst, Falcon assault, tactical ankle snares |
| **Bard** | Clown | **Support** | Poem of Bragi (cast delay reduction), Dissonance disruption |
| **Dancer** | Gypsy | **Support** | Service for You (SP reduction/pool boost), Slow Grace utility |
| **High Priest** | Priest | **Healer** | Resurrection, Kyrie Eleison shields, Holy Light, buffs |
| **Champion** | Monk | **DPS** | Asura Strike single-target boss/high-value execution |
| **Assassin X** | Assassin Cross, SinX | **DPS** | Sonic Blow burst, Enchant Poison infiltration |
| **Stalker** | Rogue | **DPS** | Full Strip gear denial, Chase Walk stealth skirmishing |
| **Whitesmith** | Blacksmith | **DPS** | Cart Boost melee burst, Maximum Overthrust team damage buffs |
| **Creator** | Alchemist | **DPS** | Acid Demonstration armor-shredding anti-tank burst |
| **Rebel** | Night Watch | **DPS** | Firearm firearm suppression, rapid physical burst coverage |

> [!TIP]
> **Automated Support Role Reclassification**:
> When an officer approves a job change to **Professor** or **Bard** via the Web Portal (`/api/admin/job-change`) or Discord modal, the backend automatically transitions the member's combat role to **Support** in both SQL and Google Sheets, updating tactical party composition metrics in real time.

---

## 4. Member Identity & Existing Member Safeguard

### A. The Existing Member Safeguard (`TASK-P1-03`)
In early iterations, when an existing roster member joined the Discord server after their character was already tracked in Google Sheets/SQL, the intake flow would accidentally create duplicate rows or overwrite historical gear stats with blank values.

**The Solution**:
- Implemented `find_existing_member_by_ign` and `link_existing_member_discord_id_sql` in [`services/supabase_service.py`](file:///c:/projects/ahc-onboarding/services/supabase_service.py).
- When a new Discord member enters an in-game name during onboarding:
  1. The system checks if the IGN already exists in public.members.
  2. If found, it **links the Discord ID** to the existing UUID without overwriting combat gear scores, historical attendance, or auction priority.
  3. Seamlessly welcomes the member and upgrades them to active Discord roles.

### B. Character Rename Audit & Alias Tracking
When members change their In-Game Name in Ragnarok:
- The system executes `database.sync_member_name_change` and appends the old name to the member's `previous_igns` JSON array.
- This ensures:
  - Historical attendance records remain linked.
  - Priority auction scores carry forward under the new IGN.
  - Private submission threads (`#dps-<old>` / `#util-<old>`) are automatically renamed to `#dps-<new>` / `#util-<new>`.

---

## 5. Calamity Zone (CZ) Raid Engine

Deployed in November 2026, the Calamity Zone engine manages competitive Nightmare Calamity Zone carries, queue tracking, and carry contributions across the guild.

```mermaid
flowchart LR
    A[Member Clicks Queue in Portal /cz] --> B[(Supabase: calamity_zone_queue)]
    B --> C[Live Waiting Queue Display]
    C --> D[Runner Claims & Completes Run]
    D --> E[Record in calamity_zone_runs]
    E --> F[Dual-Horizon Leaderboards: This Week & All-Time]
    E --> G[Rolling 50-Run Completed Historical Feed]
    H[Scheduled Daemon: Midnight UTC+8] -->|Reset Prior Day Stale Queue| B
```

### Key Technical Subsystems:
1. **Canonical 12-Boss Sequence**:
   - Enforced across bot and web:
     `Spallation` $\rightarrow$ `Lord of Death` $\rightarrow$ `Orc Hero` $\rightarrow$ `Eddga` $\rightarrow$ `Doppelganger` $\rightarrow$ `Mistress` $\rightarrow$ `Phreeoni` $\rightarrow$ `Osiris` $\rightarrow$ `Drake` $\rightarrow$ `Moonlight Flower` $\rightarrow$ `Dracula` $\rightarrow$ `Anubis`.
2. **Automated Daily Midnight Queue Reset Daemon**:
   - Runs daily at `00:00:00 UTC+8` (Manila Time) via `@tasks.loop(time=MIDNIGHT_MANILA_TIME)` in [`cogs/calamity_zone.py`](file:///c:/projects/ahc-onboarding/cogs/calamity_zone.py).
   - Cancels stale queue entries created prior to midnight with audit note `[CZ Daily Reset: Prior day queue expired]`.
   - Preserves all runs queued on the current calendar day.
3. **Dual-Horizon Leaderboards**:
   - **`[ This Week ]`**: Tracks runner completions during the current weekly reset cycle for guild contribution awards.
   - **`[ All-Time / Historical ]`**: Lifetime Hall of Fame recognizing the guild's greatest Nightmare carries.
4. **Rolling 50-Run Completed Historical Feed**:
   - Displays the last 50 completed Nightmare runs with localized timestamps (`Nov 8, 2026, 12:17 AM`).

---

## 6. Option A Web Authority & Downstream Sheets Mirror

In November 2026, the guild completed the architectural migration to **Option A (Web Authority)**, establishing the Supabase Cloud PostgreSQL database as the authoritative single source of truth for all roster records, gear scores, and player profiles.

### Technical Architecture & Synchronization Loop:
- **Web Portal Authority**: Member profiles, gear ratings, and stat updates are written directly to PostgreSQL.
- **30-Minute Background Reconciliation Loop** in [`services/roster_reconciliation.py`](file:///c:/projects/ahc-onboarding/services/roster_reconciliation.py):
  - Every 30 minutes, the Discord bot reads authoritative SQL state and compares it against the Google Sheets mirror.
  - Automatically pushes stat updates, IGN renames, ghost row cleanups, and new member slot allocations into Google Sheets.
- **On-Demand Web Sync Listener**:
  - Background task polling `public.guild_settings` every 15 seconds.
  - When an officer clicks "Sync to Sheets" on the Web Portal, the bot executes an immediate on-demand reconciliation.

### Two-Tier Notification Architecture (Zero Alert Fatigue):
To eliminate false alarms when members routinely update their stats on the website:
- **Tier 1 (Auto-Sync Success)**:
  - Dispatches an informational notice (`severity="success"`, Discord Green `#57F287`) titled `✅ [Roster Sync] Google Sheets Mirror Updated`.
  - Details exact human-readable changes:
    ```text
    • Stat Sync: Senku (Row 42) — Gear: 57,666 ➔ 84,591
    • Stat Sync: MarcoPogi (Row 108) — Gear: 57,666 ➔ 65,573
    Mirror Parity: ✅ In Sync
    ```
- **Tier 2 (Real Discrepancies / API Errors / Safe Mode)**:
  - Dispatches a warning alert (`severity="warning"`, Discord Yellow `#FEE75C`) titled `⚠️ [Roster Sync] Discrepancies Detected (Safe Mode / Dry Run)` or `⚠️ [Roster Sync] Sync Execution Errors` only when live writes fail or unresolvable ghost rows exist.

---

## 7. Guild Auction Ledger & Inactive Exclusion Engine

The Guild Auction Ledger in [`cogs/guild_auction.py`](file:///c:/projects/ahc-onboarding/cogs/guild_auction.py) and `app/api/auction/*` manages high-value MVP card drops, relic blueprints, and equipment distribution.

### Core Capabilities:
1. **Priority Bidding Formula**:
   - Calculates dynamic member priority scores based on attendance frequency, WoE participation, and historical loot awards.
   - Selects the highest priority bidder over earlier FIFO bidders, with FIFO tie-breaking for equal priority scores.
2. **Inactive Member Exclusion Guard**:
   - Members marked as `INACTIVE` or departed are automatically filtered out from active bidding queues, preventing ghost bidders from locking high-tier loot drops.
3. **Sticky Live Embeds**:
   - The bot maintains an auto-refreshing sticky auction summary board in Discord with interactive claim and bid modal buttons.

---

## 8. Security, Session Versioning & Disaster Recovery

### A. Authentication & Session Versioning
- **Discord OAuth2**: Authenticates users and cross-verifies active membership in the Discord server.
- **Argon2 & Bcrypt**: Password hashing with salt generation for direct portal logins.
- **One-Time Passcodes (OTP)**: 6-digit cryptographic PINs for passwordless portal entry.
- **Global Session Revocation (`session_version`)**:
  - Each web account contains a `session_version` integer.
  - If a user changes their password or clicks "Log Out Everywhere", `session_version` increments, instantaneously invalidating active JWT tokens across all devices.

### B. Disaster Recovery & Cloudflare R2 Backups
- **Automated Backups** in [`services/backup_service.py`](file:///c:/projects/ahc-onboarding/services/backup_service.py) and [`cogs/backup_maintenance.py`](file:///c:/projects/ahc-onboarding/cogs/backup_maintenance.py):
  - Encrypted daily SQLite and PostgreSQL snapshots uploaded to Cloudflare R2 bucket `lunaris-backups`.
  - Automated retention policies prune backups older than 30 days while preserving weekly milestones.
- **Dual-Write Outbox Worker** in [`services/outbox_worker.py`](file:///c:/projects/ahc-onboarding/services/outbox_worker.py):
  - Ensures critical mutations (attendance records, member imports) survive temporary network drops via transactional outbox tables and exponential backoff retry loops.

---

## 9. Historical Foundations: Census, Vision & Attendance

### A. Guild Census Systems (Milestone 1.0)
- **Ultimate Skill Census (Cols T & U)**:
  - Replaced lossy booleans with a 3-state model: `YES` (confirmed unlocked), `NO` (confirmed locked), and `PENDING` (unanswered).
- **PvP Weapon Card Census (Cols V to Y)**:
  - "Semantic Truth" model tracking ownership of Hydra and Skeleton Worker cards (`Both`, `Hydra`, `Skel Worker`, `None`, `Pending`).
- **500ms Debounce Flusher**:
  - Direct `message.edit()` calls are queued via `_queue_post_edit()`, batching rapid button clicks within 500ms to eliminate Discord `HTTP 429` rate limits.

### B. Gemini Vision OCR Scanner
- Automated character sheet extraction via Google Gemini Multimodal Vision API (`services/ai_vision.py`) in `#stat-check`.
- OCR extraction of gear ratings, enhancement levels, character classes, and base attributes with automatic database insertion.

---

## 10. Complete Slash Command & API Route Index

### Discord Bot Slash Commands:
| Command | Permission | Description |
| :--- | :---: | :--- |
| `/cz` | Member | Inspects the Calamity Zone waiting queue and current runners. |
| `/cz_queue` | Member | Adds a member to the Calamity Zone waiting queue for today. |
| `/cz_reset_queue` | Officer | Manually executes the daily Calamity Zone queue reset. |
| `/spawn_census` | Officer | Spawns the permanent Ultimate Skill census post in the channel. |
| `/census_report` | Officer | Displays categorized report of Ultimate Skill responses. |
| `/spawn_card_census`| Officer | Spawns the permanent PvP Weapon Card census post in the channel. |
| `/card_census_report`| Officer | Displays categorized report of weapon card ownership. |
| `/profile` | Member | Inspects a player's scanned combat gear, stats, and guild standing. |
| `/scanner_metrics` | Officer | Displays Gemini OCR latency and accuracy metrics. |
| `/attendance` | Officer | Manual and automated guild raid attendance tools. |
| `/sync_member_names`| Officer | Audits and synchronizes member IGNs between Google Sheets and SQL. |
| `/auction` | Member | Opens the live interactive auction board and loot queues. |
| `/role` | Officer | Batch-assigns or audits in-game guild roles in Discord. |
| `/lineup` | Officer | Generates tactical 5-player party lineups for WoE based on gear rating. |
| `/rank` | Member | Displays leveling, experience, and activity ranking. |
| `/leaderboard` | Member | Displays top guild damage, gear ratings, and activity scores. |
| `/admin` | Officer | Administrative system controls and sheet reload utilities. |

### Next.js Web Portal API Routes:
| Endpoint | Method | Role | Purpose |
| :--- | :---: | :---: | :--- |
| `/api/cz/queue` | GET / POST | Member | Fetches live Calamity Zone queue, leaderboards, and historical runs. |
| `/api/cz/cancel` | POST | Member | Cancels an active Calamity Zone queue entry. |
| `/api/cz/complete` | POST | Runner | Marks a Calamity Zone run as completed and awards credit. |
| `/api/roster/current` | GET | Member | Fetches authoritative roster, party compositions, and member stats. |
| `/api/roster/sync-sheet` | POST | Officer | Triggers on-demand synchronization from PostgreSQL to Google Sheets. |
| `/api/auction/queue` | GET | Member | Fetches active loot auction drops and priority bidder queues. |
| `/api/auction/award` | POST | Officer | Atomically awards an auction item to the winning priority bidder. |
| `/api/admin/job-change` | POST | Officer | Approves member job change requests and auto-reassigns combat roles. |
| `/api/admin/roles` | POST | Officer | Manages officer and member permissions with Discord verification. |
| `/api/admin/logs` | GET | Officer | Inspects system audit logs and administrative change history. |
| `/api/auth/discord` | GET | Public | Initiates Discord OAuth2 authentication. |
| `/api/auth/otp` | POST | Public | Validates 6-digit one-time PINs for passwordless login. |

---

## 11. Deployment & Operational Runbook

### Primary Git Repository Workflow:
- Active development repository: **`christopherpasion/lunaris-guild`** (`origin main`).
- Single-commit invariant: All updates to `main` are amended into 1 clean commit to maintain a pristine history for external collaborators.
- Archival repository: `christopherpasion/lunaris-onboarding` (retained as cold historical audit backup).

### Web Portal (Vercel):
- Connected to `christopherpasion/lunaris-guild` on branch `main`.
- Continuous deployment automatically deploys commits to `https://www.lunaris-guild.online`.

### Discord Bot Daemon (Oracle Cloud VM):
1. **VM Specifications**:
   - Host: Oracle Cloud Infrastructure Ubuntu VM (`<PRODUCTION_OCI_VM_IP>`).
   - SSH Key: `c:\projects\ahc-onboarding\ssh-key-2026-07-26.key`.
   - Process Daemon: PM2 running `ahc-bot` in `/home/ubuntu/ahc-bot`.
2. **Deployment Execution**:
   ```powershell
   python scripts/deploy_to_oracle.py --apply
   ```
   *Validates pinned SSH host keys, bundles verified production files, uploads tarball, and performs zero-downtime PM2 reload.*
3. **PM2 Service Verification**:
   ```bash
   ssh -i c:\projects\ahc-onboarding\ssh-key-2026-07-26.key ubuntu@<PRODUCTION_OCI_VM_IP> "pm2 logs ahc-bot --lines 30 --nostream"
   ```

---

*End of Master Architectural Record. Maintained for production reference.*
