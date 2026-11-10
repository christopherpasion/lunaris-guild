import os
import sys
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SyncClassesScript")

# Ensure repository root is in python path
repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

import database
from services import sheets as sheets_service

def main(dry_run: bool = True):
    logger.info("=== Starting Character Class Backfill from Google Sheets ===")
    
    logger.info("1. Loading Mapping tab from Attendance Sheet...")
    mapping_data = sheets_service.get_sheet_mapping_members(force_refresh=True)
    logger.info(f"Loaded {len(mapping_data)} entries from Mapping tab.")

    logger.info("2. Loading DB tab from Master Roster Sheet...")
    db_data = sheets_service.get_full_sheet_member_db()
    logger.info(f"Loaded {len(db_data)} entries from DB tab.")

    if dry_run:
        logger.info("3. [DRY-RUN] Simulation only: skipping database updates. Pass --apply to persist changes.")
        results = {"profiles_updated": 0, "applications_updated": 0}
    else:
        logger.info("3. Synchronizing classes into member_profiles and applications...")
        results = database.sync_classes_from_sheet_mapping(mapping_data, db_data)
        logger.info(f"Sync Results: {results['profiles_updated']} member_profiles updated, {results['applications_updated']} applications updated.")

    logger.info("4. Verifying known profiles...")
    test_users = ["jabowskie", "totoybrown", "aldendrei", "petwussy69", "moneyg", "ss_solidus", "marcopogi", "ez", "xgojouw"]
    for test_ign in test_users:
        row = database.execute_query(
            "SELECT user_id, ign, game_class, hp, base_atk, base_matk, enhancement_accessories FROM member_profiles WHERE LOWER(ign) = LOWER(?)",
            (test_ign,),
            fetch_one=True
        )
        if row:
            r = dict(row)
            logger.info(f"  [Profile] IGN: {r.get('ign')} | Class: {r.get('game_class')} | HP: {r.get('hp')} | Accessories: {r.get('enhancement_accessories')}")
        else:
            app_row = database.execute_query(
                "SELECT user_id, ign, current_class FROM applications WHERE LOWER(ign) = LOWER(?)",
                (test_ign,),
                fetch_one=True
            )
            if app_row:
                ar = dict(app_row)
                logger.info(f"  [App] IGN: {ar.get('ign')} | Class: {ar.get('current_class')}")
            else:
                logger.info(f"  IGN {test_ign} not found in database.")

    logger.info("=== Class Backfill Completed Successfully ===")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Synchronize Character Classes from Sheet to SQLite")
    parser.add_argument("--apply", action="store_true", help="Apply class updates to SQLite database (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate sync without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    main(dry_run=dry_run)
