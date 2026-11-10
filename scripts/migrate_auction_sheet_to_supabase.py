import os
import sys
import hashlib
import logging
import psycopg2
from psycopg2.extras import execute_values

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services import sheets as sheets_service
from services.supabase_service import get_guild_id
from services.auction_parser import canonicalize_item_name, sanitize_item_name

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("MigrateAuctionToSupabase")

DB_HOST = os.getenv("SUPABASE_DB_HOST", "aws-0-ap-northeast-1.pooler.supabase.com")
DB_PORT = int(os.getenv("SUPABASE_DB_PORT", "5432"))
DB_USER = os.getenv("SUPABASE_DB_USER", "postgres")
DB_PASS = os.getenv("SUPABASE_DB_PASS", "")
DB_NAME = os.getenv("SUPABASE_DB_NAME", "postgres")

def run_migration(dry_run: bool = True):
    logger.info("=== Starting Auction Google Sheet to Supabase Migration ===")
    if dry_run:
        logger.info("🛡️ [DRY-RUN] Simulation mode active. Zero database mutations will be executed.")

    # 1. Connect to Supabase PostgreSQL
    logger.info(f"Connecting to Supabase ({DB_HOST}:{DB_PORT})...")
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
        guild_uuid = get_guild_id(pg_cur)
    except Exception:
        guild_uuid = "00000000-0000-0000-0000-000000000000" 

    # 2. Create public.auction_requests table in Supabase
    logger.info("Ensuring public.auction_requests table exists...")
    pg_cur.execute("""
        CREATE TABLE IF NOT EXISTS public.auction_requests (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            request_id text UNIQUE NOT NULL,
            ign text NOT NULL,
            category text NOT NULL,
            item text NOT NULL,
            canonical_item text NOT NULL,
            unit_label text NOT NULL,
            status text NOT NULL DEFAULT 'Pending',
            message_link text DEFAULT '',
            sheet_timestamp text DEFAULT '',
            created_at timestamptz DEFAULT now(),
            updated_at timestamptz DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_auction_req_status ON public.auction_requests(status);
        CREATE INDEX IF NOT EXISTS idx_auction_req_cat ON public.auction_requests(category);
        CREATE INDEX IF NOT EXISTS idx_auction_req_item ON public.auction_requests(canonical_item);
        CREATE INDEX IF NOT EXISTS idx_auction_req_ign ON public.auction_requests(ign);
    """)

    # 3. Fetch all rows from Google Sheet 'Guild Auction' tab
    logger.info("Fetching rows from Google Sheet 'Guild Auction' tab...")
    client = sheets_service.get_gspread_client()
    if not client:
        logger.error("Failed to acquire Google Sheets client")
        return False

    sh = client.open_by_key(sheets_service.config.MASTER_ROSTER_SHEET_ID)
    tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
    ws = sh.worksheet(tab_name)
    all_rows = ws.get_all_values()
    if not all_rows or len(all_rows) < 2:
        logger.warning("No auction rows found in Google Sheet.")
        return False

    header = all_rows[0]
    data_rows = all_rows[1:]
    logger.info(f"Found {len(data_rows)} auction rows in Google Sheet.")

    records = []
    skipped = 0

    for idx, r in enumerate(data_rows):
        if len(r) < 6:
            skipped += 1
            continue
        ts = r[0].strip() if len(r) > 0 else ""
        ign = r[1].strip() if len(r) > 1 else ""
        category = r[2].strip() if len(r) > 2 else "Card"
        item = r[3].strip() if len(r) > 3 else ""
        unit_label = r[4].strip() if len(r) > 4 else "1/1"
        status = r[5].strip() if len(r) > 5 else "Pending"
        if len(r) > 6 and r[6].strip():
            req_id = r[6].strip()
        else:
            seed = f"{guild_uuid}:{idx}:{ts}:{ign.lower()}:{item.lower()}:{unit_label.lower()}"
            req_id = f"sheet-gen-{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:24]}"
        msg_link = r[7].strip() if len(r) > 7 else ""

        if not ign or not item:
            skipped += 1
            continue

        canonical_item = canonicalize_item_name(item, category) or sanitize_item_name(item)

        records.append((
            req_id,
            ign,
            category,
            item,
            canonical_item,
            unit_label,
            status,
            msg_link,
            ts
        ))

    logger.info(f"Parsed {len(records)} valid bid records ({skipped} skipped/blank).")

    # 4. Upsert into Supabase public.auction_requests
    upsert_sql = """
        INSERT INTO public.auction_requests (
            request_id, ign, category, item, canonical_item, unit_label, status, message_link, sheet_timestamp
        )
        VALUES %s
        ON CONFLICT (request_id) DO UPDATE SET
            ign = EXCLUDED.ign,
            category = EXCLUDED.category,
            item = EXCLUDED.item,
            canonical_item = EXCLUDED.canonical_item,
            unit_label = EXCLUDED.unit_label,
            status = EXCLUDED.status,
            message_link = EXCLUDED.message_link,
            sheet_timestamp = EXCLUDED.sheet_timestamp,
            updated_at = now();
    """

    if dry_run:
        logger.info(f"🛡️ [DRY-RUN] Simulation only: parsed {len(records)} auction records to upsert. Skipping database write.")
        pg_conn.close()
        return True

    execute_values(pg_cur, upsert_sql, records, page_size=100)
    logger.info(f"Successfully upserted {len(records)} auction records into Supabase!")

    # 5. Verification & Summary
    pg_cur.execute("SELECT status, count(*) FROM public.auction_requests GROUP BY status ORDER BY count(*) DESC")
    status_counts = pg_cur.fetchall()
    pg_cur.execute("SELECT category, count(*) FROM public.auction_requests WHERE status = 'Pending' GROUP BY category")
    cat_counts = pg_cur.fetchall()
    pg_cur.execute("SELECT count(DISTINCT canonical_item) FROM public.auction_requests WHERE status = 'Pending'")
    unique_pending_items = pg_cur.fetchone()[0]

    logger.info("=== Migration Summary ===")
    logger.info(f"Total Unique Pending Items: {unique_pending_items}")
    for stat, cnt in status_counts:
        logger.info(f"Status '{stat}': {cnt} records")
    for cat, cnt in cat_counts:
        logger.info(f"Pending in Category '{cat}': {cnt} units")

    pg_conn.close()
    return True


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Migrate Google Sheet Auction Requests to Supabase")
    parser.add_argument("--apply", action="store_true", help="Apply migration to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    run_migration(dry_run=dry_run)
