import os
import sys
import json
import logging
from dotenv import load_dotenv

load_dotenv('.env')
load_dotenv('.env.production.local')

sys.path.insert(0, os.getcwd())
import config
from services import sheets as sheets_service
from services.supabase_service import get_pg_connection
from scripts.sync_auction_priorities import pull_from_google_sheet, save_to_supabase, save_to_sqlite

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("SanitizeAuctionBids")

# The 10 active players whose 36 bids were falsely marked Cancelled (Left Guild)
ACTIVE_NAME_MAP = {
    "joshii": "上帝Joshii",
    "kid": "天使KiD",
    "cunnilingus": "Cunnilingus爱",
    "paladin": "PaIadin",
    "么 docg": "么-docG",
    "kai-cenat": "Kai-Cenat",
    "mozarx?": "Kai-Cenat",
    "heizmiringhoy": "Heizmiringhoy",
    "heiz": "Heizmiringhoy",
    "jabowskie": "Jabowskie",
    "kiminoyawa": "Jabowskie",
    "grood": "Grood神様",
    "grood神様": "Grood神様",
    "ssssssssssssss": "SSSSSSSSSSSSSS",
    "sssss": "SSSSSSSSSSSSSS",
    "helper": "SSSSSSSSSSSSSS"
}

# The 36 request IDs for these bids
RESTORE_REQUEST_IDS = {
    "1556241076824703027-1-1", "1556241076824703027-1-2", "1556241076824703027-1-3", "1556241076824703027-1-4",
    "1556258923193962589-2-1", "1556258923193962589-3-1",
    "1556284747251195926-1-2", "1556284747251195926-2-1", "1556284747251195926-2-2", "1556284747251195926-4-1", "1556284747251195926-5-1",
    "1556296078976884807-1-1", "1556296078976884807-2-1",
    "1556534414006157393-1-1", "1556534414006157393-3-1", "1556534414006157393-4-1", "1556534414006157393-5-1",
    "1556534414006157393-6-1", "1556534414006157393-7-1", "1556534414006157393-8-1",
    "1557322730565541889-1-1", "1557322730565541889-1-2", "1557323037815214131-1-1", "1557323037815214131-1-2",
    "1558355543364468737-1-1",
    "1558834250713792544-2-1",
    "1565313438455046207-1-1",
    "1565372323509440633-1-1", "1565372323509440633-1-2", "1565372323509440633-2-1", "1565372323509440633-2-2",
    "1565372323509440633-3-1", "1565372323509440633-3-2",
    "1565409807719075950-1-1", "1565409807719075950-2-1",
    "1566443702396649636-1-1"
}

# The departed ghost requests in Supabase that must be marked Cancelled
DEPARTED_CANCEL_REQUEST_IDS = {
    # snowhite (5 requests)
    "1556285691753668672-1-1", "1556285691753668672-1-2",
    "1556285691753668672-2-1", "1556285691753668672-3-1",
    "1556289418938163261-1-1", "1556289418938163261-1-2",
    # Moloch (2 requests)
    "1556299176848003164-2-1", "1561367758371946649-1-1"
}

# Mock/Test accounts to remove from Supabase
TEST_PURGE_REQUEST_IDS = {
    "555666777-1-1", "555666777-1-2", "6001-1-1"
}

def sanitize(dry_run: bool = False):
    logger.info("=== Starting Auction Data Sanitization & Recovery ===")
    if dry_run:
        logger.info("🛡️ [DRY-RUN] Simulation mode active. No updates will be committed.")

    # 1. Update Supabase public.auction_requests
    with get_pg_connection() as conn:
        with conn.cursor() as cur:
            # A. Restore 36 active bids
            logger.info("A. Restoring active bids in Supabase...")
            restored_db_count = 0
            for req_id in RESTORE_REQUEST_IDS:
                if not dry_run:
                    cur.execute("""
                        UPDATE public.auction_requests
                        SET status = 'Pending', updated_at = now()
                        WHERE request_id = %s
                    """, (req_id,))
                    restored_db_count += cur.rowcount
                else:
                    restored_db_count += 1
            logger.info(f"Restored {restored_db_count} active bids in Supabase.")

            # B. Cancel departed ghost bids in Supabase
            logger.info("B. Cancelling departed ghost bids in Supabase (snowhite, Moloch)...")
            cancelled_db_count = 0
            for req_id in DEPARTED_CANCEL_REQUEST_IDS:
                if not dry_run:
                    cur.execute("""
                        UPDATE public.auction_requests
                        SET status = 'Cancelled (Left Guild)', updated_at = now()
                        WHERE request_id = %s
                    """, (req_id,))
                    cancelled_db_count += cur.rowcount
                else:
                    cancelled_db_count += 1
            logger.info(f"Cancelled {cancelled_db_count} departed bids in Supabase.")

            # C. Purge mock/test accounts in Supabase
            logger.info("C. Purging mock/test requests in Supabase...")
            purged_db_count = 0
            for req_id in TEST_PURGE_REQUEST_IDS:
                if not dry_run:
                    cur.execute("DELETE FROM public.auction_requests WHERE request_id = %s", (req_id,))
                    purged_db_count += cur.rowcount
                else:
                    purged_db_count += 1
            logger.info(f"Purged {purged_db_count} test bids in Supabase.")

            if not dry_run:
                conn.commit()
                logger.info("Committed database transaction.")

    # 2. Update Google Sheet 'Guild Auction' tab
    logger.info("2. Connecting to Google Sheet 'Guild Auction'...")
    client = sheets_service.get_gspread_client()
    if not client:
        raise RuntimeError("Failed to acquire Google Sheets client")
    sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
    tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
    ws = sh.worksheet(tab_name)
    all_rows = ws.get_all_values()

    # Find rows for RESTORE_REQUEST_IDS
    batch_updates = []
    sheet_restored_count = 0
    for idx, r in enumerate(all_rows[1:], start=2):
        if len(r) >= 7:
            req_id = r[6].strip()
            if req_id in RESTORE_REQUEST_IDS:
                current_ign = r[1].strip()
                canonical_ign = ACTIVE_NAME_MAP.get(current_ign.lower(), current_ign)
                
                # Check if update needed: status -> Pending, ign -> canonical_ign
                needs_ign_update = (current_ign != canonical_ign)
                needs_status_update = (r[5].strip() != "Pending")
                
                if needs_ign_update or needs_status_update:
                    sheet_restored_count += 1
                    batch_updates.append({
                        "range": f"B{idx}:F{idx}",
                        "values": [[canonical_ign, r[2], r[3], r[4], "Pending"]]
                    })
                    logger.info(f"Row {idx} ({req_id}): '{current_ign}' -> '{canonical_ign}', '{r[5]}' -> 'Pending'")

    if not dry_run and batch_updates:
        logger.info(f"Applying {len(batch_updates)} row updates to Google Sheet '{tab_name}'...")
        ws.batch_update(batch_updates, value_input_option="USER_ENTERED")
        logger.info("Google Sheet batch update complete!")
    else:
        logger.info(f"[DRY-RUN or No-Op] Would update {len(batch_updates)} rows on Google Sheet.")

    # 3. Resync Priority Lists from Google Sheet into Supabase & SQLite
    logger.info("3. Syncing Priority Categories from Google Sheet to Supabase & SQLite...")
    if not dry_run:
        priorities = pull_from_google_sheet()
        sb_ok = save_to_supabase(priorities)
        sq_ok = save_to_sqlite(priorities)
        logger.info(f"Priority sync complete: Supabase={sb_ok}, SQLite={sq_ok}")
        logger.info(f"Target Priorities: {json.dumps(priorities)}")
    else:
        logger.info("[DRY-RUN] Skipping priority sync.")

    logger.info("=== Sanitization Complete Successfully ===")

if __name__ == '__main__':
    dry_run = "--no-dry-run" not in sys.argv
    sanitize(dry_run=dry_run)
