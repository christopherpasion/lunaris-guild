import sys
import os
import re
import json
import sqlite3
import hashlib
import logging
from datetime import datetime, timezone

# Path setup for local or Oracle VM execution
cur_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(cur_dir)
sys.path.insert(0, parent_dir)
sys.path.insert(0, cur_dir)

from backup_database import backup_sqlite
import config
import services.sheets as ss

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("SyncSheetDBToMemberProfiles")


def derive_stable_synthetic_uid(
    target_guild_id: str | int,
    member_identity: str,
    existing_uids: set | None = None,
    salt: str = "lunaris:synthetic:v1"
) -> int:
    """
    Derives a stable, deterministic 63-bit integer synthetic UID using SHA-256 over a
    canonical namespaced tenant + member identity.

    Guarantees:
    1. Independent of Python interpreter process / PYTHONHASHSEED.
    2. Tenant-isolated: incorporates target_guild_id in canonical seed.
    3. Prefers stable member UUID when available; falls back to canonical IGN.
    4. Detects collisions against existing UIDs and fails closed.
    """
    if not member_identity or not str(member_identity).strip():
        raise ValueError("Cannot derive synthetic UID for empty member identity")
    if not target_guild_id or str(target_guild_id).strip() in ("0", ""):
        raise ValueError("Cannot derive synthetic UID without valid target_guild_id")

    canonical_seed = f"{salt}:{target_guild_id}:{str(member_identity).strip().lower()}".encode("utf-8")
    raw_hash = hashlib.sha256(canonical_seed).digest()

    int_val = int.from_bytes(raw_hash[:8], byteorder="big")
    derived_uid = 880000000000000000 + (int_val % 1000000000000000)

    if existing_uids is not None and derived_uid in existing_uids:
        raise RuntimeError(f"Synthetic UID collision detected for identity '{member_identity}' in guild '{target_guild_id}': UID {derived_uid}")

    return derived_uid


def parse_clean_int(val) -> int:
    if not val:
        return 0
    clean = re.sub(r"[^\d]", "", str(val))
    return int(clean) if clean else 0


def parse_clean_float(val) -> float:
    if not val:
        return 0.0
    clean = str(val).replace("%", "").strip()
    clean = re.sub(r"[^\d.]", "", clean)
    try:
        return float(clean) if clean else 0.0
    except ValueError:
        return 0.0


def sync_db_to_member_profiles(
    db_path: str = "/home/ubuntu/ahc-bot/onboarding.db",
    member_uuid_map: dict | None = None,
    dry_run: bool = True
):
    if not os.path.exists(db_path) and os.path.exists("onboarding.db"):
        db_path = "onboarding.db"

    logger.info(f"Target SQLite database: {db_path}")

    # 1. Safety backup
    backup_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "backups")
    logger.info(f"Creating safety backup in {backup_dir}...")
    backup_ok = backup_sqlite(db_path, backup_dir)
    if not backup_ok:
        logger.error("❌ Backup failed! Aborting sync.")
        return False

    # 2. Fetch all rows from Google Sheet 'DB' tab
    logger.info("Connecting to Google Sheets and fetching 'DB' tab...")
    gc = ss.get_gspread_client()
    sh = gc.open_by_key(config.MASTER_ROSTER_SHEET_ID)
    ws = None
    for w in sh.worksheets():
        if w.title.strip().upper() == "DB":
            ws = w
            break

    if not ws:
        logger.error("❌ 'DB' worksheet not found in Master Sheet!")
        return False

    sheet_rows = ws.get_all_values()
    if not sheet_rows or len(sheet_rows) < 2:
        logger.error("❌ No data rows found in 'DB' worksheet!")
        return False

    logger.info(f"Found {len(sheet_rows) - 1} rows in Google Sheet 'DB' tab.")

    # 3. Connect to SQLite
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Pre-load known user_id mappings
    app_map = {}
    for r in cur.execute("SELECT user_id, ign FROM applications WHERE status = 'approved'").fetchall():
        if r[1]:
            app_map[r[1].lower().strip()] = int(r[0])

    prof_map = {}
    prof_synthetic_flags = {}
    for r in cur.execute("SELECT user_id, ign, raw_data_json FROM member_profiles").fetchall():
        if r[1]:
            u_id = int(r[0])
            prof_map[r[1].lower().strip()] = u_id
            try:
                raw_j = json.loads(r[2]) if r[2] else {}
                prof_synthetic_flags[u_id] = bool(raw_j.get("is_synthetic_uid", False))
            except Exception:
                prof_synthetic_flags[u_id] = False

    known_uids = set(app_map.values()) | set(prof_map.values())

    inserted_count = 0
    updated_count = 0
    skipped_count = 0

    now_iso = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()

    try:
        cur.execute("BEGIN TRANSACTION;")

        for idx, row in enumerate(sheet_rows[1:], start=1):
            if not row or not row[0]:
                continue
            ign = str(row[0]).strip()
            if not ign or ign.lower() == "ign":
                continue

            ign_lower = ign.lower()

            # Resolve user_id
            target_guild_id = getattr(config, "GUILD_ID", 1313387745241989181)
            is_synthetic = False
            member_uuid = member_uuid_map.get(ign_lower) if member_uuid_map else None

            # Prioritize genuine Discord IDs from approved applications
            if ign_lower in app_map:
                user_id = app_map[ign_lower]
                is_synthetic = False
            elif ign_lower in prof_map:
                user_id = prof_map[ign_lower]
                is_synthetic = prof_synthetic_flags.get(user_id, False)
            else:
                is_synthetic = True
                identity_key = member_uuid if member_uuid else ign_lower
                user_id = derive_stable_synthetic_uid(
                    target_guild_id=target_guild_id,
                    member_identity=identity_key,
                    existing_uids=known_uids
                )
                known_uids.add(user_id)

            game_class = str(row[1]).strip() if len(row) > 1 else ""
            gear_rating = parse_clean_int(row[2]) if len(row) > 2 else 0
            build = str(row[3]).strip() if len(row) > 3 else ""
            title = str(row[4]).strip() if len(row) > 4 else ""
            role = str(row[6]).strip() if len(row) > 6 else ""

            hp = parse_clean_int(row[7]) if len(row) > 7 else 0
            base_atk = parse_clean_int(row[8]) if len(row) > 8 else 0
            base_matk = parse_clean_int(row[9]) if len(row) > 9 else 0
            p_def = parse_clean_int(row[10]) if len(row) > 10 else 0
            m_def = parse_clean_int(row[11]) if len(row) > 11 else 0
            pdmg_bonus = parse_clean_float(row[12]) if len(row) > 12 else 0.0
            mdmg_bonus = parse_clean_float(row[13]) if len(row) > 13 else 0.0
            patk_percent = parse_clean_float(row[14]) if len(row) > 14 else 0.0
            matk_percent = parse_clean_float(row[15]) if len(row) > 15 else 0.0
            atk_matk_percent = max(patk_percent, matk_percent)
            dmg_bonus = max(pdmg_bonus, mdmg_bonus)

            # Check existing profile
            cur.execute("SELECT user_id, raw_data_json, enhancement_weapon, enhancement_accessories, enhancement_armor FROM member_profiles WHERE user_id = ?", (user_id,))
            existing = cur.fetchone()

            raw_dict = {
                "ign": ign,
                "class": game_class,
                "gear_rating": gear_rating,
                "title": title,
                "build": build,
                "role": role,
                "hp": hp,
                "base_atk": base_atk,
                "base_matk": base_matk,
                "p_def": p_def,
                "m_def": m_def,
                "pdmg_bonus": pdmg_bonus,
                "mdmg_bonus": mdmg_bonus,
                "patk_percent": patk_percent,
                "matk_percent": matk_percent,
                "is_synthetic_uid": is_synthetic,
                "discord_verified": not is_synthetic,
                "tenant_guild_id": str(target_guild_id),
                "member_uuid": member_uuid or "",
            }

            if existing:
                # Merge existing raw_data_json if present
                old_raw = {}
                if existing[1]:
                    try:
                        old_raw = json.loads(existing[1])
                    except Exception:
                        pass
                merged_raw = {**old_raw, **raw_dict}

                # Update existing profile (non-mutating in dry-run)
                if not dry_run:
                    cur.execute(
                        """
                        UPDATE member_profiles SET
                            ign = ?,
                            game_class = ?,
                            gear_rating = ?,
                            title = ?,
                            hp = CASE WHEN ? > 0 THEN ? ELSE hp END,
                            base_atk = CASE WHEN ? > 0 THEN ? ELSE base_atk END,
                            base_matk = CASE WHEN ? > 0 THEN ? ELSE base_matk END,
                            p_def = CASE WHEN ? > 0 THEN ? ELSE p_def END,
                            m_def = CASE WHEN ? > 0 THEN ? ELSE m_def END,
                            pdmg_bonus = CASE WHEN ? > 0 THEN ? ELSE pdmg_bonus END,
                            mdmg_bonus = CASE WHEN ? > 0 THEN ? ELSE mdmg_bonus END,
                            dmg_bonus = CASE WHEN ? > 0 THEN ? ELSE dmg_bonus END,
                            atk_matk_percent = CASE WHEN ? > 0 THEN ? ELSE atk_matk_percent END,
                            raw_data_json = ?,
                            updated_at = ?
                        WHERE user_id = ?
                        """,
                        (
                            ign, game_class, gear_rating, title,
                            hp, hp,
                            base_atk, base_atk,
                            base_matk, base_matk,
                            p_def, p_def,
                            m_def, m_def,
                            pdmg_bonus, pdmg_bonus,
                            mdmg_bonus, mdmg_bonus,
                            dmg_bonus, dmg_bonus,
                            atk_matk_percent, atk_matk_percent,
                            json.dumps(merged_raw),
                            now_iso,
                            user_id
                        )
                    )
                updated_count += 1
            else:
                # Insert new member_profiles record (non-mutating in dry-run)
                if not dry_run:
                    cur.execute(
                        """
                        INSERT INTO member_profiles (
                            user_id, guild_id, ign, game_class,
                            hp, base_atk, base_matk, p_def, m_def,
                            dmg_bonus, atk_matk_percent, pdmg_bonus, mdmg_bonus,
                            raw_data_json, updated_at, gear_rating, title,
                            enhancement_weapon, enhancement_accessories, enhancement_armor, previous_ign
                        ) VALUES (
                            ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?, ?, ?
                        )
                        """,
                        (
                            user_id, target_guild_id, ign, game_class,
                            hp, base_atk, base_matk, p_def, m_def,
                            dmg_bonus, atk_matk_percent, pdmg_bonus, mdmg_bonus,
                            json.dumps(raw_dict), now_iso, gear_rating, title,
                            "", "", "", ""
                        )
                    )
                inserted_count += 1

            # Also ensure applications table has updated gear_rating (only for genuine Discord users)
            if not is_synthetic and user_id in app_map.values():
                if not dry_run:
                    cur.execute(
                        "UPDATE applications SET gear_rating = ?, current_class = ? WHERE user_id = ? AND status = 'approved'",
                        (gear_rating, game_class, user_id)
                    )

        if dry_run:
            conn.rollback()
            logger.info(f"🛡️ [DRY-RUN] Simulation only: {inserted_count} new profiles to insert, {updated_count} existing profiles to update. Zero SQLite mutations executed.")
            conn.close()
            return True

        conn.commit()
        logger.info(f"✅ Sync successfully committed: {inserted_count} new profiles inserted, {updated_count} existing profiles updated.")

    except Exception as e:
        conn.rollback()
        logger.error(f"❌ Error during sync transaction, rolled back: {e}", exc_info=True)
        conn.close()
        return False

    # 4. Verification: Show new Top 15 by Gear Rating
    print("\n" + "="*60)
    print("🏆 NEW TOP 15 COMBAT GEAR RATING LEADERBOARD IN SQLITE")
    print("="*60)
    cur.execute(
        "SELECT user_id, ign, game_class, gear_rating FROM member_profiles WHERE gear_rating > 0 GROUP BY lower(ign) ORDER BY gear_rating DESC LIMIT 15"
    )
    for idx, r in enumerate(cur.fetchall(), 1):
        print(f"  #{idx:2d}: {r[1]:<18} • {r[2]:<12} — {r[3]:,} Gear Rating (UID: {r[0]})")

    print("\n" + "="*60)
    print("⚔️ TOP 5 PHYSICAL ATTACK (P.ATK)")
    print("="*60)
    cur.execute(
        "SELECT user_id, ign, game_class, base_atk FROM member_profiles WHERE base_atk > 0 GROUP BY lower(ign) ORDER BY base_atk DESC LIMIT 5"
    )
    for idx, r in enumerate(cur.fetchall(), 1):
        print(f"  #{idx:2d}: {r[1]:<18} • {r[2]:<12} — {r[3]:,} P.ATK")

    print("\n" + "="*60)
    print("🔮 TOP 5 MAGIC ATTACK (M.ATK)")
    print("="*60)
    cur.execute(
        "SELECT user_id, ign, game_class, base_matk FROM member_profiles WHERE base_matk > 0 GROUP BY lower(ign) ORDER BY base_matk DESC LIMIT 5"
    )
    for idx, r in enumerate(cur.fetchall(), 1):
        print(f"  #{idx:2d}: {r[1]:<18} • {r[2]:<12} — {r[3]:,} M.ATK")

    conn.close()
    return True


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Sync Master Roster DB tab to SQLite member_profiles")
    parser.add_argument("db_path", nargs="?", default="/home/ubuntu/ahc-bot/onboarding.db", help="Path to SQLite database")
    parser.add_argument("--apply", action="store_true", help="Apply updates to SQLite database (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate sync without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    sync_db_to_member_profiles(args.db_path, dry_run=dry_run)
