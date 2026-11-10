# AHC Guild Bi-Weekly Progress Check & Benchmark System Specification
**Target Deadline**: Friday, September 18th, 6:00 PM  
**Status**: Saved for Upcoming Implementation

---

## 1. Context & Objectives

The AHC Guild leadership has established strict minimum progression benchmarks across its 150-player roster (100 submissions collected as of early September). The goal of this system is to:
1. **Empower Members**: Provide an automated self-audit command (`/benchmark`) and profile badge in `/profile` showing exact metric shortfalls toward the Sept 18 deadline.
2. **Support Leadership**: Provide an automated guild audit command (`/benchmark audit`) for officers to identify compliant members, track missing submissions, and identify at-risk DPS members for role rebalancing or slot replacement.
3. **Encourage Balanced Roster**: Clarify progression paths between DPS and Support/Utility roles.

---

## 2. Official Guild Benchmark Standards

### Universal Member Requirements
- **Minimum Gear Rating (GR)**: **37,000**
- **Minimum Equipment Enhancements**:
  - Weapon: Level 60
  - Accessories: Level 60
  - Armor: Level 50

---

### Archetype Stat Requirements

| Archetype | Qualifying Criteria | Raw HP | Offensive Stat | DEF | MDEF | Gear Rating |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **⚔️ DPS Classes** | Role = `DPS` (or pure DPS class with unset role) | **80,000** | **2,800** (ATK or M.ATK) | **500** | **300** | **37,000** |
| **✨ Utility — Priest** | Role = `UTILITY` & Class is Priest / High Priest | **95,000** | **2,200** M.ATK | **600** | **350** | **37,000** |
| **🛡️ Utility — Paladin / Knight** | Role = `UTILITY` & Class is Paladin / Crusader / Knight | **105,000** | *None* | **750** | **350** | **37,000** |
| **✨ Other Utility** | Role = `UTILITY` & Class is Whitesmith, Sage, Bard, etc. | **85,000** | *None* | **500** | **300** | **37,000** |

> **Note on Offensive Stats for DPS**:
> Evaluation evaluates `max(base_atk, base_matk) >= 2800` to support physical classes (Sniper, SinX), magic classes (High Wizard), and hybrid classes (Lord Knight).

### DPS-Specific Qualitative Checklist
For members running DPS, officers verify:
- Skel Worker Cards
- Hydra Cards
- Ultimate Skills

*Failure Policy*: DPS members consistently failing benchmarks are recommended to switch to Support/Utility or risk slot replacement for competitive content.

---

## 3. Architecture & Technical Design

### A. Engine Layer (`services/benchmarks.py`)
- **`BENCHMARK_DEADLINE`**: `datetime(2026, 9, 18, 18, 0, 0)`
- **`resolve_benchmark_archetype(game_class, role)`**: Determines whether to apply DPS, Priest, Paladin/Knight, or Other Utility rules based on player choice.
- **`evaluate_member_benchmarks(profile_data)`**:
  - Compares HP, ATK/MATK, DEF, MDEF, and Gear Rating against archetype targets.
  - Computes exact shortfalls (e.g. `{"hp": -8448, "atk": -208}`).
  - Returns status: `PASSED`, `IN_PROGRESS` (with `X/5 Met`), or `UNSCANNED`.
  - Generates human-readable shortfall summary string.
  - Flags DPS role warning if DPS player is underperforming.
- **`generate_roster_audit(all_profiles, sheet_members)`**:
  - Segregates entire guild into `compliant`, `dps_at_risk`, `utility_under`, and `unsubmitted`.
  - Calculates guild compliance rate percentage.

### B. User Experience & Commands (`cogs/profile.py`)

#### 1. Integrated Profile Card Badge (`/profile`)
- In `build_profile_embed()`, displays a benchmark compliance indicator:
  - Compliant: `🎯 Sept 18 Benchmark: ✅ COMPLIANT (5/5 Targets Met)`
  - In Progress: `🎯 Sept 18 Benchmark: ⚠️ 3/5 MET • Needs: +8,448 HP, +208 ATK • ⏳ 14d left`
  - Unscanned: `🎯 Sept 18 Benchmark: ❓ NO DATA (Upload screenshot with /profile)`

#### 2. Member Diagnostic Command (`/benchmark [member]`)
- Shows a dedicated prestige diagnostic card:
  - Header with Job Badge, IGN, Combat Role, Prestige Tier.
  - Progress gauges for all 5 stats (HP, ATK/MATK, DEF, MDEF, GR).
  - Countdown timer to September 18th, 6:00 PM.
  - Enhancement Level Checklist (Weapon Lv.60, Acc Lv.60, Armor Lv.50).
  - DPS Qualitative Checklist (Hydra, Skel Worker, Ultimates).
  - Official Guild Advisory warning if DPS is failing.

#### 3. Officer Roster Audit (`/benchmark audit`)
- Restricted via `is_officer()` check.
- Executive summary embed showing:
  - Submission progress (e.g. `100/150 Submissions`).
  - Total Compliant vs Failing.
  - Targeted **DPS At-Risk List** (IGN, Class, current ATK/HP, shortfall) for fast 1-on-1 reachout.
  - Missing submissions list.

### C. Database Helpers (`database.py`)
- `get_all_member_profiles()`: Batch query returning all recorded profiles for performant audits.

---

## 4. Implementation Steps (When Ready to Build)

1. Create `services/benchmarks.py` with rules, archetype resolution, and calculation helpers.
2. Add `get_all_member_profiles()` in `database.py`.
3. Update `build_profile_embed()` in `cogs/profile.py` to display the benchmark badge.
4. Add `/benchmark` command and `/benchmark audit` subcommand in `cogs/profile.py`.
5. Create unit tests in `scratch/test_benchmarks.py` covering all 4 archetypes and edge cases.
6. Deploy to Oracle Cloud VM (`<PRODUCTION_OCI_VM_IP>`) and restart PM2 `ahc-bot`.
