# ⚔️ LUNARIS Command Center & Discord Bot

Automated guild management, tactical War of Emperium roster coordination, Nightmare Calamity Zone carries, priority auction ledger, and member onboarding system for **LUNARIS**.

---

## 🌟 Architecture Overview

The LUNARIS platform operates as a hybrid architecture designed for high availability, transactional integrity, and tactical guild coordination:

```
┌─────────────────────────────────┐       ┌─────────────────────────────────┐
│     Next.js 16 Web Portal       │       │       Python Discord Bot        │
│    (App Router, React 18,       │       │    (discord.py 2.4+, asyncio,   │
│   Tailwind CSS, TypeScript)     │       │     Gemini Vision Pipeline)     │
│  https://www.lunaris-guild.online │     │       LUNARIS Bot #9504         │
└────────────────┬────────────────┘       └────────────────┬────────────────┘
                 │                                         │
                 ▼                                         ▼
┌───────────────────────────────────────────────────────────────────────────┐
│                           Data Layer & Services                           │
│                                                                           │
│  • Supabase Cloud PostgreSQL: Authoritative single source of truth        │
│    for members, rosters, attendance, auction ledgers, and web accounts    │
│  • Google Sheets API v4: Downstream synchronization mirror for officers   │
│    (auto-reconciled every 30 mins with Two-Tier Discord alert routing)    │
│  • Google Gemini Vision API: Automated OCR character stat extraction      │
│  • Cloudflare R2: Encrypted daily database backups and screenshot storage │
│  • Local SQLite (onboarding.db): WAL-mode operational state cache         │
└───────────────────────────────────────────────────────────────────────────┘
```

---

## 🌟 Key Subsystems

### 🌐 Next.js Web Portal
- **Tactical Roster View**: Real-time 5-player party grids with lane assignments, class styling, and drag-and-drop slot assignment.
- **Calamity Zone Portal (`/cz`)**:
  - Live waiting queue manager with boss filtering.
  - Dual-horizon leaderboards: **`[ This Week ]`** (active weekly reset) and **`[ All-Time / Historical ]`** (lifetime Hall of Fame).
  - Rolling 50-run completed historical feed with localized Manila timestamps.
- **Member Self-Service**: Combat stat inspection, benchmark variance deltas, Leave of Absence (LOA) filing, and auction item requests.
- **Officer Command Center**: Roster locking, on-demand Google Sheets sync, member creation/deletion, and audit logs.
- **Guild Auction Ledger**: Live loot drop queue, priority bidding points tracking, and transactional award allocation with automated inactive member exclusion.
- **Multi-Factor Authentication**: Discord OAuth2 authentication, secure bcrypt-hashed passwords, and temporary one-time PIN (OTP) verification.

### 🤖 Discord Bot (`LUNARIS Bot #9504`)
- **Calamity Zone Management**: Discord slash commands (`/cz`, `/cz_queue`, `/cz_reset_queue`) and automated midnight UTC+8 daily queue reset daemon.
- **Two-Tier Reconciliation Watchdog**: 30-minute background sync comparing SQL state against Google Sheets, sending green informational success notices (`✅ [Roster Sync]`) for routine updates and yellow alerts (`⚠️ [Roster Sync]`) for unresolved conflicts.
- **AI Vision OCR Scanner**: Automated character sheet and enhancement extraction via Google Gemini Vision (`#stat-check`).
- **Guild Census Engine**: Ternary state Ultimate Skills census (`YES` / `NO` / `PENDING`) and weapon card ownership tracker with 500ms button edit debouncing.
- **Temporary Voice Channels**: Dynamic on-demand voice room creation with automated lifecycle cleanup.
- **Existing Member Safeguard**: Automatically links Discord accounts to pre-existing roster members without creating duplicate profiles.

---

## 🛡️ Canonical Classes & 4-Combat-Role Matrix

The platform enforces **15 Canonical Classes** across all web forms, database entries, and bot commands to eliminate regional slang and spelling variations:

| Canonical Class | Normalized Slang / Aliases | Combat Role | Primary Tactical Responsibility |
| :--- | :--- | :---: | :--- |
| **Lord Knight** | Knight | **Tank** | Frontline physical damage mitigation & disruption |
| **Paladin** | Crusader | **Tank** | Devotion bodyguarding & sacrificial burst protection |
| **High Wizard** | Wizard | **DPS** | AoE elemental zone control & burst magic |
| **Professor** | Scholar, Sage | **Support** | Dispel, SP battery, Land Protector magical immunity |
| **Druid** | Alithea | **Healer** | Nature restoration, sustain & team cleanse |
| **Sniper** | Hunter | **DPS** | Long-range physical burst & ankle snare utility |
| **Bard** | Clown | **Support** | Poem of Bragi cast delay reduction & battle synergy |
| **Dancer** | Gypsy | **Support** | Service for You SP reduction & Slow Grace utility |
| **High Priest** | Priest | **Healer** | Resurrection, Kyrie Eleison shields & holy buffs |
| **Champion** | Monk | **DPS** | Asura Strike high-priority execution |
| **Assassin X** | Assassin Cross, SinX | **DPS** | Sonic Blow assassination & stealth infiltration |
| **Stalker** | Rogue | **DPS** | Strip gear denial & stealth skirmishing |
| **Whitesmith** | Blacksmith | **DPS** | Cart boost burst physical & weapon repair buffs |
| **Creator** | Alchemist | **DPS** | Acid Demonstration armor-shredding anti-tank burst |
| **Rebel** | Night Watch | **DPS** | Firearm firearm suppression & physical burst coverage |

---

## 🚀 Quick Start & Installation

### Prerequisites
- **Node.js**: v22.x LTS recommended (v20.x minimum, with `npm`)
- **Python**: v3.10 or v3.11
- **Git**

### 1. Clone & Install Dependencies

```bash
# Clone the repository
git clone https://github.com/christopherpasion/lunaris-guild.git
cd lunaris-guild

# Install Python backend dependencies
pip install -r requirements.txt

# Install Node.js portal dependencies
npm install
```

### 2. Configure Environment (`.env`)

Copy the configuration template and populate required local settings:

```bash
cp .env.example .env
```

> [!NOTE]
> Local development and unit tests do **not** require live production credentials. Fallback in-memory and mock services allow offline development without live Discord, Google Cloud, or Supabase connections.

### 3. Launch Services

#### Start the Next.js Web Portal:
```bash
npm run dev
# Portal accessible at http://localhost:3000
```

#### Start the Discord Bot:
```bash
python bot.py
```

---

## 🧪 Testing & Verification

The repository enforces strict testing across both Python and TypeScript stacks:

```bash
# Run Vitest integration suite (TypeScript & API routes)
npm test

# Run TypeScript typecheck
npm run typecheck

# Verify Next.js production build
npm run build

# Run Pytest suite (Discord bot, database facade, OCR services)
pytest tests/ -q
```

---

## 📁 Repository Structure

```text
├── app/                  # Next.js 16 App Router pages & API routes
│   ├── api/              # REST endpoints (auth, cz, roster, auction, admin)
│   ├── cz/               # Calamity Zone portal page & leaderboards
│   └── page.tsx          # Main Tactical Roster & Command Center
├── src/                  # Core frontend React components & client libraries
│   ├── components/       # Tactical roster, Calamity Zone, auction modals
│   └── lib/              # Supabase client, auth validators, class-names
├── cogs/                 # Discord.py bot extension modules
│   ├── calamity_zone.py  # CZ queue manager & midnight reset daemon
│   ├── guild_auction.py  # Live auction sessions & priority bidding
│   ├── attendance.py     # Raid attendance & multi-column tracking
│   ├── profile.py        # Player profile inspections & gear scans
│   └── lunaris_onboarding.py # Member screening & division role assignment
├── services/             # Core backend business logic & integrations
│   ├── roster_reconciliation.py # Option A 30-min SQL-to-Sheets mirror loop
│   ├── ai_vision.py      # Google Gemini Multimodal OCR pipeline
│   ├── backup_service.py # Cloudflare R2 backup & restore engine
│   └── alert_service.py  # Discord officer alerts & debounced webhooks
├── scripts/              # Migration scripts & Oracle VM deployment runner
└── tests/                # Pytest Python test suite
```

---

## 🛠️ Tech Stack

- **Web Portal**: Next.js 16 (App Router), React 18, Tailwind CSS, TypeScript 5.5, Lucide React, Vitest.
- **Discord Bot**: Python 3.10+, `discord.py` 2.4+, `asyncio`, Pytest.
- **Authoritative Database**: Supabase Cloud PostgreSQL 15 (Single Source of Truth with RLS & PL/pgSQL RPCs).
- **Auxiliary Storage**: Google Sheets API v4 (Downstream Mirror), Cloudflare R2 (S3-compatible disaster recovery backups).
- **AI Vision Engine**: Google Gemini Multimodal Vision API.
