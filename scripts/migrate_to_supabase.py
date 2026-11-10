import os
import sys
import json
import sqlite3
import psycopg2
from psycopg2.extras import execute_values, Json

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import config
from services import sheets as sheets_service

# Supabase Pooler Connection
DB_HOST = os.getenv("SUPABASE_DB_HOST", "aws-0-ap-northeast-1.pooler.supabase.com")
DB_PORT = int(os.getenv("SUPABASE_DB_PORT", "5432"))
DB_USER = os.getenv("SUPABASE_DB_USER", "postgres")
DB_PASS = os.getenv("SUPABASE_DB_PASS", "")
DB_NAME = os.getenv("SUPABASE_DB_NAME", "postgres")

CLASS_MAP = {
    "lord knight": "Lord Knight",
    "paladin": "Paladin",
    "high wizard": "High Wizard",
    "professor": "Professor",
    "druid": "Druid",
    "sniper": "Sniper",
    "bard": "Bard",
    "dancer": "Dancer",
    "high priest": "High Priest",
    "champion": "Champion",
    "assassin x": "Assassin X",
    "stalker": "Stalker",
    "whitesmith": "Whitesmith",
    "creator": "Creator",
    "rebel": "Rebel"
}

def normalize_class(val, default_class=None):
    if not val:
        return default_class
    c = str(val).strip().lower()
    return CLASS_MAP.get(c, default_class)

def normalize_role(val, main_class):
    if main_class == "High Priest":
        return "Healer"
    if str(val).strip().upper() in ("UTILITY", "SUPPORT") or main_class in ("Lord Knight", "Paladin", "Whitesmith"):
        return "Support"
    return "DPS"

def run_migration(dry_run: bool = True):
    print("=== Starting Production Data Migration to Supabase ===")
    if not DB_PASS:
        raise ValueError("SUPABASE_DB_PASS environment variable must be set.")
    if dry_run:
        print("🛡️ [DRY-RUN] Simulation mode active. Zero database mutations will be executed.")
    
    # 1. Connect to PostgreSQL
    print(f"Connecting to Supabase ({DB_HOST}:{DB_PORT})...")
    pg_conn = psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        password=DB_PASS,
        dbname=DB_NAME,
        connect_timeout=10
    )
    pg_conn.autocommit = True
    pg_cur = pg_conn.cursor()

    if dry_run:
        print("🛡️ [DRY-RUN] Simulation only: skipping database mutations.")
        pg_conn.close()
        return

    # 2. Ensure Guild Exists
    pg_cur.execute("""
        INSERT INTO public.guilds (name, server_name)
        VALUES ('LUNARIS', 'LUNARIS Guild')
        ON CONFLICT DO NOTHING
    """)
    pg_cur.execute("SELECT id FROM public.guilds WHERE name = 'LUNARIS' LIMIT 1")
    guild_id = pg_cur.fetchone()[0]
    print(f"Target Guild UUID: {guild_id}")

    # 3. Read SQLite Data (Discord IDs, IGN mappings, OCR profiles)
    sqlite_conn = sqlite3.connect(os.path.join(PROJECT_ROOT, "onboarding.db"))
    sqlite_cur = sqlite_conn.cursor()
    
    # Discord user ID to IGN map
    ign_to_discord_id = {}
    sqlite_cur.execute("SELECT key, value FROM guild_settings WHERE key LIKE 'user_ign_map_%'")
    for k, ign in sqlite_cur.fetchall():
        uid = k.replace("user_ign_map_", "")
        if ign and uid:
            ign_to_discord_id[ign.strip().lower()] = uid

    sqlite_cur.execute("SELECT user_id, ign, game_class, hp, base_atk, base_matk, p_def, m_def, gear_rating, title, raw_data_json FROM member_profiles")
    sqlite_profiles = {}
    for row in sqlite_cur.fetchall():
        uid, ign, cls, hp, patk, matk, pdef, mdef, gr, title, raw_json = row
        if ign:
            ign_clean = ign.strip().lower()
            ign_to_discord_id[ign_clean] = str(uid)
            try:
                raw_dict = json.loads(raw_json) if raw_json else {}
            except Exception:
                raw_dict = {}
            sqlite_profiles[ign_clean] = {
                "user_id": str(uid),
                "hp": hp,
                "base_atk": patk,
                "base_matk": matk,
                "p_def": pdef,
                "m_def": mdef,
                "gear_rating": gr,
                "title": title,
                "raw": raw_dict
            }
    print(f"Loaded {len(sqlite_profiles)} profiles and {len(ign_to_discord_id)} IGN mappings from SQLite.")

    # 4. Read Live Google Sheets DB Tab
    print("Fetching live members from Google Sheets DB tab...")
    sheet_members = sheets_service.get_full_sheet_member_db()
    print(f"Fetched {len(sheet_members)} member rows from Google Sheet.")

    # Also read Roster divisions (Elite vs Sub)
    roster_divs = sheets_service.get_sheet_roster_divisions()
    elite_set = set()
    sub_set = set()
    if roster_divs and roster_divs.get("success"):
        divs = roster_divs.get("divisions", {})
        elite_set = {str(x).strip().lower() for x in divs.get("Elite", [])}
        sub_set = {str(x).strip().lower() for x in divs.get("Sub", [])}

    # 5. Ingest Members & Member Stats
    migrated_members = 0
    for ign_key, sheet_row in sheet_members.items():
        ign = sheet_row.get("ign", "").strip()
        if not ign:
            continue
        
        main_class = normalize_class(sheet_row.get("class"))
        role = normalize_role(sheet_row.get("role"), main_class)
        build_type = str(sheet_row.get("build") or main_class).strip()
        
        # Division assignment
        ign_lower = ign.lower()
        if ign_lower in elite_set:
            team_assignment = "Elite"
        elif ign_lower in sub_set:
            team_assignment = "Sub Raid 1"
        else:
            team_assignment = "Bench"

        discord_id = ign_to_discord_id.get(ign_lower, "")
        discord_name = sheet_row.get("discord", "")

        # Gear score & stats
        sql_prof = sqlite_profiles.get(ign_lower, {})
        gear_rating = int(sheet_row.get("gear_rating") or sql_prof.get("gear_rating") or 0)
        perf_score = max(0, min(100, round((gear_rating / 80000.0) * 100)))

        # Upsert Member
        pg_cur.execute("""
            INSERT INTO public.members (
                guild_id, ign, discord_name, discord_id, main_class,
                build_type, rank, status, main_team_assignment,
                notes, role, attendance_score, auction_allocation_score, performance_score
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (guild_id, ign) DO UPDATE SET
                discord_name = EXCLUDED.discord_name,
                discord_id = COALESCE(NULLIF(EXCLUDED.discord_id, ''), members.discord_id),
                main_class = EXCLUDED.main_class,
                build_type = EXCLUDED.build_type,
                main_team_assignment = EXCLUDED.main_team_assignment,
                role = EXCLUDED.role,
                performance_score = EXCLUDED.performance_score,
                updated_at = now()
            RETURNING id;
        """, (
            guild_id, ign, discord_name, discord_id, main_class,
            build_type, "Member", "Active", team_assignment,
            None,
            role, 100.0, 0.0, float(perf_score)
        ))
        member_id = pg_cur.fetchone()[0]

        # Prepare Stat Block
        stat_block = {
            "gearRating": gear_rating,
            "hp": int(sheet_row.get("hp") or sql_prof.get("hp") or 0),
            "patk": int(sheet_row.get("base_atk") or sql_prof.get("base_atk") or 0),
            "matk": int(sheet_row.get("base_matk") or sql_prof.get("base_matk") or 0),
            "defense": int(sheet_row.get("p_def") or sheet_row.get("def") or sql_prof.get("p_def") or 0),
            "magicDefense": int(sheet_row.get("m_def") or sheet_row.get("mdef") or sql_prof.get("m_def") or 0),
            "physicalDamageBonus": float(sheet_row.get("pdmg_bonus") or 0.0),
            "magicDamageBonus": float(sheet_row.get("mdmg_bonus") or 0.0),
            "physicalAttackPercent": float(sheet_row.get("patk_percent") or sheet_row.get("patk") or 0.0),
            "magicAttackPercent": float(sheet_row.get("matk_percent") or sheet_row.get("matk") or 0.0),
            "demiHumanDamage": float(sheet_row.get("demi_human_dmg") or 0.0),
            "mediumDamage": float(sheet_row.get("medium_dmg") or 0.0),
            "physicalDamageReduction": float(sheet_row.get("pdmg_reduction") or sheet_row.get("pdmg_red") or 0.0),
            "magicDamageReduction": float(sheet_row.get("mdmg_reduction") or sheet_row.get("mdmg_red") or 0.0),
            "mediumReduction": float(sheet_row.get("medium_reduction") or sheet_row.get("medium_red") or 0.0),
            "demiHumanReduction": float(sheet_row.get("demi_human_reduction") or sheet_row.get("d_human_red") or 0.0),
            "enhancement_weapon": str(sheet_row.get("enhancement_weapon") or sql_prof.get("raw", {}).get("enhancement_weapon") or ""),
            "enhancement_accessories": str(sheet_row.get("enhancement_accessories") or sql_prof.get("raw", {}).get("enhancement_accessories") or ""),
            "enhancement_armor": str(sheet_row.get("enhancement_armor") or sql_prof.get("raw", {}).get("enhancement_armor") or ""),
            "title": str(sheet_row.get("title") or sql_prof.get("title") or "")
        }

        # Insert Member Stat Snapshot
        pg_cur.execute("""
            INSERT INTO public.member_stats (member_id, stats, source)
            SELECT %s, %s, 'sheet_migration'
            WHERE NOT EXISTS (
                SELECT 1 FROM public.member_stats
                WHERE member_id = %s AND source = 'sheet_migration'
            );
        """, (member_id, Json(stat_block), member_id))

        migrated_members += 1

    print(f"Successfully migrated {migrated_members} members and stat records!")

    # 6. Ingest Class Benchmarks (from standard requirements)
    print("Ingesting initial class benchmarks...")
    benchmarks_data = [
        ("High Priest", "Support Healer", "Healer", [
            {"key": "hp", "label": "HP", "min": 120000, "recommended": 150000, "weight": 25, "priority": "Critical"},
            {"key": "magicDefense", "label": "M.DEF", "min": 600, "recommended": 800, "weight": 25, "priority": "High"},
            {"key": "defense", "label": "P.DEF", "min": 800, "recommended": 1000, "weight": 20, "priority": "High"},
            {"key": "magicDamageReduction", "label": "M.DMG Reduction", "min": 10, "recommended": 20, "weight": 15, "priority": "Medium"},
            {"key": "gearRating", "label": "Gear Rating", "min": 45000, "recommended": 55000, "weight": 15, "priority": "Medium"},
        ]),
        ("Lord Knight", "Frontline Tank", "All-Rounder", [
            {"key": "hp", "label": "HP", "min": 250000, "recommended": 350000, "weight": 30, "priority": "Critical"},
            {"key": "defense", "label": "P.DEF", "min": 1400, "recommended": 1800, "weight": 25, "priority": "High"},
            {"key": "physicalDamageReduction", "label": "P.DMG Reduction", "min": 15, "recommended": 25, "weight": 20, "priority": "High"},
            {"key": "patk", "label": "Base ATK", "min": 3000, "recommended": 4000, "weight": 15, "priority": "Medium"},
            {"key": "gearRating", "label": "Gear Rating", "min": 50000, "recommended": 60000, "weight": 10, "priority": "Medium"},
        ]),
        ("Sniper", "Physical Burst DPS", "DPS", [
            {"key": "patk", "label": "Base ATK", "min": 4000, "recommended": 5200, "weight": 30, "priority": "Critical"},
            {"key": "physicalDamageBonus", "label": "P.DMG Bonus %", "min": 35, "recommended": 50, "weight": 25, "priority": "High"},
            {"key": "physicalAttackPercent", "label": "P.ATK %", "min": 30, "recommended": 45, "weight": 20, "priority": "High"},
            {"key": "demiHumanDamage", "label": "Demi-Human DMG", "min": 20, "recommended": 35, "weight": 15, "priority": "Medium"},
            {"key": "gearRating", "label": "Gear Rating", "min": 52000, "recommended": 62000, "weight": 10, "priority": "Medium"},
        ]),
        ("High Wizard", "AoE Magic Nuker", "DPS", [
            {"key": "matk", "label": "Base M.ATK", "min": 4000, "recommended": 5200, "weight": 30, "priority": "Critical"},
            {"key": "magicDamageBonus", "label": "M.DMG Bonus %", "min": 35, "recommended": 50, "weight": 25, "priority": "High"},
            {"key": "magicAttackPercent", "label": "M.ATK %", "min": 30, "recommended": 45, "weight": 20, "priority": "High"},
            {"key": "demiHumanDamage", "label": "Demi-Human DMG", "min": 20, "recommended": 35, "weight": 15, "priority": "Medium"},
            {"key": "gearRating", "label": "Gear Rating", "min": 52000, "recommended": 62000, "weight": 10, "priority": "Medium"},
        ]),
        ("Paladin", "Sacrifice Defender", "All-Rounder", [
            {"key": "hp", "label": "HP", "min": 280000, "recommended": 400000, "weight": 35, "priority": "Critical"},
            {"key": "defense", "label": "P.DEF", "min": 1500, "recommended": 2000, "weight": 25, "priority": "High"},
            {"key": "magicDefense", "label": "M.DEF", "min": 800, "recommended": 1100, "weight": 20, "priority": "High"},
            {"key": "physicalDamageReduction", "label": "P.DMG Reduction", "min": 20, "recommended": 30, "weight": 10, "priority": "Medium"},
            {"key": "gearRating", "label": "Gear Rating", "min": 50000, "recommended": 60000, "weight": 10, "priority": "Medium"},
        ])
    ]

    for cname, btype, role, reqs in benchmarks_data:
        pg_cur.execute("""
            INSERT INTO public.class_benchmarks (guild_id, class_name, build_type, role, requirements)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (guild_id, class_name, build_type) DO UPDATE SET
                role = EXCLUDED.role,
                requirements = EXCLUDED.requirements,
                updated_at = now();
        """, (guild_id, cname, btype, role, Json(reqs)))

    print(f"Ingested {len(benchmarks_data)} core benchmarks.")

    # 7. Verification counts
    pg_cur.execute("SELECT count(*) FROM public.members WHERE guild_id = %s", (guild_id,))
    total_m = pg_cur.fetchone()[0]
    pg_cur.execute("SELECT count(*) FROM public.member_stats")
    total_s = pg_cur.fetchone()[0]
    pg_cur.execute("SELECT count(*) FROM public.class_benchmarks")
    total_b = pg_cur.fetchone()[0]

    print("\n=== Migration Completed Successfully! ===")
    print(f"Total Members in Supabase: {total_m}")
    print(f"Total Stat Snapshots in Supabase: {total_s}")
    print(f"Total Benchmarks in Supabase: {total_b}")

    pg_conn.close()
    sqlite_conn.close()

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Migrate SQLite and Sheet data to Supabase")
    parser.add_argument("--apply", action="store_true", help="Apply migration to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        print("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    run_migration(dry_run=dry_run)
