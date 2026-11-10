"""
scripts/sync_sheet_db_to_supabase.py
====================================
Authoritative reconciliation engine between Google Sheets DB tab and Supabase PostgreSQL.
1. Detects members in Supabase public.members marked 'Active' who are no longer in the DB tab,
   marks them 'Inactive', and clears them from active public.roster_slots BEFORE inserting new members
   to prevent tripping the 150-active-member capacity trigger.
2. Upserts all active members from Google Sheets DB tab into public.members (status='Active').
3. Reactivates returning members who were previously 'Inactive' or 'Retired'.
4. Syncs has_ultimate, class, build, role, and attendance scores.
"""

import os
import sys
import json
import logging
from typing import Dict, Any, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from services.sheets import get_gspread_client, is_valid_member_ign
from services.supabase_service import (
    get_pg_connection,
    get_guild_id,
    normalize_class,
    normalize_role
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SyncSheetDBToSupabase")


def run_reconciliation(allow_bulk_deactivation: bool = False, max_deactivation_limit: int = 5, dry_run: bool = True) -> Dict[str, Any]:
    logger.info("🔄 Starting Master Roster Google Sheet -> Supabase PostgreSQL reconciliation...")

    # 1. Fetch live Google Sheets DB Tab
    client = get_gspread_client()
    if not client:
        raise RuntimeError("Google Sheets client unavailable. Check service account credentials.")

    sheet_id = getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    sh = client.open_by_key(sheet_id)
    db_ws = sh.worksheet("DB")
    all_db = db_ws.get_all_values()

    # Pre-parse validation: ensure sheet is not empty and header row matches schema
    if not all_db or len(all_db) < 2:
        raise RuntimeError("Google Sheets DB tab is empty or missing data rows.")
    header_col0 = str(all_db[0][0]).strip().lower() if all_db[0] else ""
    if "ign" not in header_col0 and "name" not in header_col0:
        raise RuntimeError(f"Google Sheets DB tab header invalid or misaligned: column 0 is '{header_col0}', expected 'IGN'")

    sheet_members: Dict[str, Dict[str, Any]] = {}
    for row_idx, r in enumerate(all_db[1:], start=2):
        if not r or not r[0]:
            continue
        ign = str(r[0]).strip()
        cls_name = str(r[1]).strip() if len(r) > 1 else ""
        if not ign or not is_valid_member_ign(ign) or cls_name.lower() in ("n/a", "none", "", "class"):
            continue

        gear_rating = 0
        try:
            gear_rating = int(str(r[2]).strip().replace(",", "").replace("%", "")) if len(r) > 2 and r[2] else 0
        except ValueError:
            gear_rating = 0

        build = str(r[3]).strip() if len(r) > 3 else ""
        title = str(r[4]).strip() if len(r) > 4 else ""
        discord_str = str(r[5]).strip() if len(r) > 5 else ""
        role_str = str(r[6]).strip() if len(r) > 6 else ""

        ult_val = str(r[28]).strip().upper() if len(r) > 28 else ""
        has_ultimate = ult_val in ("TRUE", "YES", "1")

        sheet_members[ign.lower()] = {
            "row": row_idx,
            "ign": ign,
            "class": cls_name,
            "gear_rating": gear_rating,
            "build": build or cls_name,
            "title": title,
            "discord": discord_str,
            "role": role_str,
            "has_ultimate": has_ultimate
        }

    logger.info(f"Loaded {len(sheet_members)} active guild members from Google Sheet DB tab.")

    # Safety floor check: prevent accidental mass deactivation if sheet fetch is partial or empty
    MINIMUM_AUTHORITATIVE_MEMBERS_THRESHOLD = 100
    if len(sheet_members) < MINIMUM_AUTHORITATIVE_MEMBERS_THRESHOLD:
        raise RuntimeError(
            f"Aborting sync: Source Google Sheet DB tab returned only {len(sheet_members)} members "
            f"(safety threshold is >= {MINIMUM_AUTHORITATIVE_MEMBERS_THRESHOLD}). Potential partial snapshot or empty sheet."
        )

    # 2. Connect to Supabase PostgreSQL
    conn = get_pg_connection()
    conn.autocommit = False
    cur = conn.cursor()

    try:
        guild_uuid = get_guild_id(cur)
        if not guild_uuid:
            raise ValueError("Target guild UUID could not be determined. Aborting reconciliation to prevent tenant corruption.")

        # Serialize concurrent sync operations on the target guild using transaction advisory lock
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('sync_sheet_db_' || %s::text));", (str(guild_uuid),))

        # 3. Deactivate Members who left or were removed from the DB tab
        # IMPORTANT: Execute deactivations BEFORE insertions to prevent tripping trg_check_active_member_cap
        cur.execute("""
            SELECT id, ign, COALESCE(previous_igns, '{}') FROM public.members
            WHERE guild_id = %s AND status = 'Active';
        """, (guild_uuid,))
        active_in_db = cur.fetchall()

        # Compute proposed deactivations preflight diff before modifying database
        candidates_to_deactivate: List[tuple] = []
        for member_id, db_ign, prev_igns in active_in_db:
            if db_ign.strip().lower() in sheet_members:
                continue

            # Safeguard: Check if this member is in sheet under one of their former names
            former_match = False
            for prev in (prev_igns or []):
                if prev and str(prev).strip().lower() in sheet_members:
                    logger.info(f"ℹ️ Member '{db_ign}' matched sheet under former IGN '{prev}'. Skipping deactivation.")
                    former_match = True
                    break
            if not former_match:
                candidates_to_deactivate.append((member_id, db_ign))

        logger.info(f"Preflight diff: Active in DB = {len(active_in_db)}, Sheet count = {len(sheet_members)}, Proposed deactivations = {len(candidates_to_deactivate)}")

        # Safety Guard 1: Severe truncation check - source completeness must be independently verified.
        # A bulk flag alone cannot make a truncated or corrupted source snapshot safe!
        # If sheet returned significantly fewer than expected members or proposed massive churn (>20 members), fail closed.
        if len(sheet_members) < 140 and len(candidates_to_deactivate) > 20:
            raise RuntimeError(
                f"Aborting sync: Source Google Sheet snapshot appears truncated ({len(sheet_members)} members loaded, "
                f"{len(candidates_to_deactivate)} deactivations proposed). Bulk deactivation flag cannot override "
                f"an incomplete or truncated source snapshot."
            )

        # Safety Guard 2: Require explicit bulk authorization for any churn exceeding limit
        if len(candidates_to_deactivate) > max_deactivation_limit and not allow_bulk_deactivation:
            raise RuntimeError(
                f"Safety guard tripped: Reconciliation would deactivate {len(candidates_to_deactivate)} active members "
                f"(safety threshold is {max_deactivation_limit}). This indicates a potentially truncated or corrupted sheet snapshot. "
                f"Deactivation candidates: {[name for _, name in candidates_to_deactivate]}. Pass allow_bulk_deactivation=True if intentional."
            )

        if dry_run:
            logger.info(f"[DRY-RUN] Preflight diff verified. Sheet members: {len(sheet_members)}, Deactivations: {len(candidates_to_deactivate)}. Skipping database mutations.")
            conn.rollback()
            return {
                "status": "dry_run",
                "sheet_count": len(sheet_members),
                "proposed_deactivations": [name for _, name in candidates_to_deactivate],
                "proposed_upserts": len(sheet_members)
            }

        deactivated_names: List[str] = []
        for member_id, db_ign in candidates_to_deactivate:
            cur.execute("""
                UPDATE public.members
                SET status = 'Inactive',
                    notes = 'Archived - Left Guild / Removed from Master Sheet (' || now()::text || ')',
                    updated_at = now()
                WHERE id = %s AND status != 'Retired';
            """, (member_id,))

            cur.execute("""
                UPDATE public.roster_slots
                SET member_id = NULL
                WHERE member_id = %s;
            """, (member_id,))

            deactivated_names.append(db_ign)
            logger.info(f"🛑 Deactivated obsolete member in Supabase: '{db_ign}' (ID: {member_id})")

        # 4. Upsert Active Sheet Members (re-activates Inactive returning members)
        upsert_count = 0
        for ign_lower, m in sheet_members.items():
            main_class = normalize_class(m["class"])
            role = normalize_role(m["role"], main_class)
            perf_score = max(0, min(100, round((m["gear_rating"] / 80000.0) * 100)))

            cur.execute("""
                INSERT INTO public.members (
                    guild_id, ign, discord_name, main_class,
                    build_type, rank, status, main_team_assignment,
                    role, attendance_score, auction_allocation_score, performance_score,
                    has_ultimate, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (guild_id, ign) DO UPDATE SET
                    main_class = COALESCE(EXCLUDED.main_class, members.main_class),
                    build_type = COALESCE(NULLIF(EXCLUDED.build_type, ''), members.build_type),
                    role = COALESCE(NULLIF(EXCLUDED.role, ''), members.role),
                    status = CASE WHEN members.status = 'Retired' THEN 'Retired' ELSE 'Active' END,
                    has_ultimate = EXCLUDED.has_ultimate,
                    performance_score = CASE WHEN EXCLUDED.performance_score > 0 THEN EXCLUDED.performance_score ELSE members.performance_score END,
                    updated_at = now();
            """, (
                guild_uuid, m["ign"], m["discord"], main_class,
                m["build"], "Member", "Active", "Bench",
                role, 100.0, 0.0, float(perf_score),
                m["has_ultimate"]
            ))
            upsert_count += 1

        conn.commit()
        logger.info(f"✅ Roster reconciliation complete: {upsert_count} active members synced, {len(deactivated_names)} deactivated ({deactivated_names}).")

        return {
            "success": True,
            "syncedCount": upsert_count,
            "deactivatedCount": len(deactivated_names),
            "deactivatedNames": deactivated_names
        }

    except Exception as e:
        conn.rollback()
        logger.error(f"Reconciliation error: {e}", exc_info=True)
        raise e
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Sync Master Roster Google Sheet DB tab to Supabase PostgreSQL")
    parser.add_argument("--apply", action="store_true", help="Apply updates to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate reconciliation without modifying database")
    parser.add_argument("--allow-bulk-deactivation", action="store_true", help="Authorize bulk deactivations exceeding safety limit")
    parser.add_argument("--max-deactivation-limit", type=int, default=5, help="Maximum allowed deactivations before failing closed")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")

    result = run_reconciliation(
        allow_bulk_deactivation=args.allow_bulk_deactivation,
        max_deactivation_limit=args.max_deactivation_limit,
        dry_run=dry_run
    )
    print(json.dumps(result, indent=2))
