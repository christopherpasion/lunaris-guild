"""
scripts/sync_lineup_sheet_to_web.py
Authoritative Synchronization:
Live Google Sheets 'LINEUP' Tab -> Supabase PostgreSQL Active/Upcoming Roster Slots.

Delegates directly to RosterReconciler.reconcile_sheet_lineup_to_sql() so CLI runs,
on-demand triggers, and War-Night Window background syncs share one column-major implementation.
"""

import argparse
import logging
import os
import sys
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv(".env", override=True)

from services.roster_reconciliation import get_roster_reconciler

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SyncLineupSheet")


def sync_lineup(commit: bool = False, force: bool = True):
    reconciler = get_roster_reconciler()
    res = reconciler.reconcile_sheet_lineup_to_sql(dry_run=not commit, force=force)
    logger.info(f"LINEUP Mirror Result: {res}")
    return res


def main():
    parser = argparse.ArgumentParser(description="Sync Google Sheet LINEUP to Supabase")
    parser.add_argument("--commit", action="store_true", help="Persist changes to database")
    args = parser.parse_args()
    res = sync_lineup(commit=args.commit, force=True)
    if not res.get("success"):
        sys.exit(1)


if __name__ == "__main__":
    main()
