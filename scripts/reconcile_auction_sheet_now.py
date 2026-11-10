import os
import sys
import logging
import psycopg2

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services import sheets as sheets_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("ReconcileAuctionSheet")

DB_HOST = os.getenv("SUPABASE_DB_HOST", "aws-0-ap-northeast-1.pooler.supabase.com")
DB_PORT = int(os.getenv("SUPABASE_DB_PORT", "5432"))
DB_USER = os.getenv("SUPABASE_DB_USER", "postgres")
DB_PASS = os.getenv("SUPABASE_DB_PASS", "")
DB_NAME = os.getenv("SUPABASE_DB_NAME", "postgres")

def main(dry_run: bool = True):
    logger.info("=== Starting Auction Sheet to Supabase Reconciliation ===")
    if dry_run:
        logger.info("🛡️ [DRY-RUN] Simulation mode active. Skipping database updates.")

    # 1. Connect to Supabase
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
    try:
        pg_cur.execute("SELECT request_id, status FROM public.auction_requests")
        db_records = dict(pg_cur.fetchall())
        logger.info(f"Loaded {len(db_records)} records from Supabase auction_requests.")

        # 2. Fetch rows from Google Sheet
        client = sheets_service.get_gspread_client()
        if not client:
            logger.error("Failed to acquire Google Sheets client")
            return False

        sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
        tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
        ws = sh.worksheet(tab_name)
        all_rows = ws.get_all_values()

        if not all_rows or len(all_rows) < 2:
            logger.warning("No rows in sheet.")
            return False

        logger.info(f"Loaded {len(all_rows)-1} rows from Google Sheet tab '{tab_name}'.")

        updated_awarded = 0
        updated_cancelled = 0
        updated_other = 0

        for idx, r in enumerate(all_rows[1:], start=2):
            if len(r) < 6:
                continue
            sheet_status = r[5].strip() if len(r) > 5 else ""
            req_id = r[6].strip() if len(r) > 6 else ""

            if not req_id:
                continue

            curr_db_status = db_records.get(req_id)
            if not curr_db_status:
                continue

            if sheet_status == "Awarded" and curr_db_status != "Awarded":
                if not dry_run:
                    pg_cur.execute(
                        "UPDATE public.auction_requests SET status = 'Awarded', updated_at = now() WHERE request_id = %s",
                        (req_id,)
                    )
                updated_awarded += 1
                logger.info(f"Row {idx} ({r[1]} - {r[3]}): DB status '{curr_db_status}' -> 'Awarded'")
            elif "cancel" in sheet_status.lower() and "cancel" not in curr_db_status.lower():
                norm_cancelled = "Cancelled (Left Guild)" if "left" in sheet_status.lower() else "Cancelled"
                if not dry_run:
                    pg_cur.execute(
                        "UPDATE public.auction_requests SET status = %s, updated_at = now() WHERE request_id = %s",
                        (norm_cancelled, req_id)
                    )
                updated_cancelled += 1
                logger.info(f"Row {idx} ({r[1]} - {r[3]}): DB status '{curr_db_status}' -> '{norm_cancelled}'")

        logger.info(f"Reconciliation complete!")
        logger.info(f"  - Newly Awarded synced: {updated_awarded}")
        logger.info(f"  - Newly Cancelled synced: {updated_cancelled}")

        # Summary counts
        pg_cur.execute("SELECT status, count(*) FROM public.auction_requests GROUP BY status ORDER BY count(*) DESC")
        status_counts = pg_cur.fetchall()
        logger.info("Current Supabase Auction Statuses:")
        for stat, cnt in status_counts:
            logger.info(f"  {stat}: {cnt}")
    finally:
        pg_conn.close()
    return True


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Reconcile auction requests between Google Sheets and Supabase")
    parser.add_argument("--apply", action="store_true", help="Apply updates to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate reconciliation without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    main(dry_run=dry_run)
