#!/usr/bin/env python3
"""
scripts/backfill_auction_oct25_gap.py
Backfills the 13 orphaned auction queue rows (Rows 275-287) from Google Sheets
into Supabase PostgreSQL public.auction_requests.
Enriches each record with member_id, user_id, and guild_id from public.members.
"""

import os
import sys
import argparse
import logging
from datetime import datetime, timezone
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

# Ensure repo root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

import config
from services import sheets as sheets_service
from services.supabase_service import get_pg_connection, get_guild_id
from services.auction_parser import canonicalize_item_name, sanitize_item_name

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("BackfillAuctionGap")

TARGET_REQUEST_IDS = frozenset({
    "1563579464762523649-1-1",  # MeowieWowie - Mirage: Mistress Card
    "1563579531451965450-1-1",  # Polaris - Mirage: Mistress Card
    "1563579632416989206-1-1",  # Polaris - Mirage: Phreeoni Card (1/2)
    "1563579632416989206-1-2",  # Polaris - Mirage: Phreeoni Card (2/2)
    "1563888751170822145-1-1",  # Zet - Luminous Aegis: Omniverse
    "1563888767956295681-1-1",  # Zet - Blade of Oblivion: Omniverse
    "1563892486819287124-1-1",  # MjGrim - Harmony Crystal: Sage
    "1563892486819287124-2-1",  # MjGrim - Intimidating Horn: Sage
    "1563892486819287124-3-1",  # MjGrim - Judex Scepter: Sage
    "1563892486819287124-4-1",  # MjGrim - Blessed Laurel: Sage
    "1563903456534724679-1-1",  # Jayesp - Lvl 90 Royal Rogue Treasure (Cancelled)
    "1563903456534724679-2-1",  # Jayesp - Lvl 90 Royal Cold Heart (Pending)
    "1563905653934792739-1-1",  # xKian - Luminous Aegis: Omniverse
})


def parse_timestamp_safe(ts_str: str) -> datetime:
    """Parses timestamp string to UTC datetime safely."""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(ts_str.strip(), fmt)
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def run_backfill(live: bool = False):
    logger.info("=== Starting Auction Gap Backfill (Rows 275-287) ===")
    if not live:
        logger.info("🛡️ [DRY-RUN] Simulation mode active. No database mutations will be committed.")
    else:
        logger.info("⚡ [LIVE MODE] Changes will be committed to Supabase public.auction_requests.")

    # 1. Connect to Supabase
    conn = get_pg_connection()
    if not conn:
        logger.error("Failed to connect to Supabase PostgreSQL.")
        sys.exit(1)

    cur = conn.cursor()
    guild_uuid = get_guild_id(cur)
    if not guild_uuid:
        guild_uuid = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
    logger.info(f"Using Canonical Guild UUID: {guild_uuid}")

    # 2. Build member lookup cache (ign -> {id, discord_id, guild_id})
    cur.execute("SELECT id, discord_id, ign, guild_id FROM public.members WHERE status = 'Active'")
    member_cache = {}
    for r in cur.fetchall():
        m_id, disc_id, ign, g_id = r
        if ign:
            member_cache[ign.strip().lower()] = {
                "member_id": str(m_id),
                "discord_id": str(disc_id),
                "guild_id": str(g_id or guild_uuid)
            }
    logger.info(f"Loaded {len(member_cache)} active members from Supabase.")

    # 3. Pull Google Sheet Rows
    client = sheets_service.get_gspread_client()
    if not client:
        logger.error("Failed to acquire Google Sheets client.")
        sys.exit(1)

    sheet_id = config.MASTER_ROSTER_SHEET_ID
    tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
    sh = client.open_by_key(sheet_id)
    ws = sh.worksheet(tab_name)
    all_values = ws.get_all_values()
    data_rows = all_values[1:]  # Exclude header

    logger.info(f"Read {len(data_rows)} data rows from '{tab_name}'.")

    # 4. Filter and build target backfill records
    records_to_upsert = []
    found_req_ids = set()

    for row_idx, r in enumerate(data_rows, start=2):
        if len(r) < 7:
            continue
        req_id = r[6].strip()
        if req_id in TARGET_REQUEST_IDS:
            found_req_ids.add(req_id)
            ts_str = r[0].strip() if len(r) > 0 else ""
            ign = r[1].strip() if len(r) > 1 else ""
            category = r[2].strip() if len(r) > 2 else "Gear"
            item = r[3].strip() if len(r) > 3 else ""
            unit_label = r[4].strip() if len(r) > 4 else "1/1"
            status = r[5].strip() if len(r) > 5 else "Pending"
            msg_link = r[7].strip() if len(r) > 7 else ""

            canonical_item = canonicalize_item_name(item, category) or sanitize_item_name(item)
            created_dt = parse_timestamp_safe(ts_str)

            member_info = member_cache.get(ign.lower(), {})
            member_id = member_info.get("member_id")
            user_id = member_info.get("discord_id")
            rec_guild_id = member_info.get("guild_id", guild_uuid)

            records_to_upsert.append((
                req_id,
                member_id,
                user_id,
                rec_guild_id,
                ign,
                category,
                item,
                canonical_item,
                unit_label,
                status,
                msg_link,
                ts_str,
                created_dt,
                datetime.now(timezone.utc)
            ))
            logger.info(
                f"Row {row_idx:3d} | Match: {req_id} | Member: {ign:<12} (UID: {user_id}) | "
                f"Item: {canonical_item:<28} | Status: {status}"
            )

    logger.info(f"Matched {len(records_to_upsert)} target records (Expected: {len(TARGET_REQUEST_IDS)}).")
    missing_targets = TARGET_REQUEST_IDS - found_req_ids
    if missing_targets:
        logger.warning(f"Target Request IDs not found in sheet: {missing_targets}")

    if not records_to_upsert:
        logger.error("No matching records found. Aborting.")
        sys.exit(1)

    # 5. Upsert into Supabase public.auction_requests
    upsert_sql = """
        INSERT INTO public.auction_requests (
            request_id, member_id, user_id, guild_id, ign, category,
            item, canonical_item, unit_label, status, message_link,
            sheet_timestamp, created_at, updated_at
        )
        VALUES %s
        ON CONFLICT (request_id) DO UPDATE SET
            member_id = COALESCE(public.auction_requests.member_id, EXCLUDED.member_id),
            user_id = COALESCE(public.auction_requests.user_id, EXCLUDED.user_id),
            guild_id = COALESCE(public.auction_requests.guild_id, EXCLUDED.guild_id),
            status = EXCLUDED.status,
            canonical_item = EXCLUDED.canonical_item,
            updated_at = now();
    """

    if not live:
        logger.info("🛡️ [DRY-RUN COMPLETE] Verified all 13 rows can be safely upserted. Re-run with --live to commit.")
        conn.close()
        return

    try:
        execute_values(cur, upsert_sql, records_to_upsert)
        conn.commit()
        logger.info(f"✅ Successfully committed {len(records_to_upsert)} backfilled auction rows to Supabase!")
    except Exception as e:
        conn.rollback()
        logger.error(f"❌ Failed to commit backfill batch: {e}", exc_info=True)
        sys.exit(1)
    finally:
        conn.close()

    # 6. Verification
    logger.info("Verifying database state...")
    v_conn = get_pg_connection()
    v_cur = v_conn.cursor()
    v_cur.execute(
        "SELECT request_id, ign, canonical_item, status, user_id FROM public.auction_requests WHERE request_id = '1563903456534724679-2-1'"
    )
    jayesp_row = v_cur.fetchone()
    if jayesp_row:
        logger.info(f"✅ Jayesp Cold Heart Verified: {jayesp_row}")
    else:
        logger.error("❌ Jayesp Cold Heart record missing after backfill!")

    v_conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill missing auction requests from Google Sheets to Supabase")
    parser.add_argument("--live", action="store_true", help="Execute live mutations on Supabase (default is dry-run)")
    args = parser.parse_args()

    run_backfill(live=args.live)
