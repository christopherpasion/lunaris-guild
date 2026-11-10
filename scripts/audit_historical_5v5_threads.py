"""
Audit & Inventory Script for Historical Valkyrie 5v5 Strategy Threads.

OPERATOR-FACING AUDIT UTILITY (READ-ONLY).
Does NOT mutate, delete, or modify any Discord channels, threads, or permissions.

Context:
Prior to retirement, CreatePartyModal in cogs/valkyrie_pvp.py fell back to creating
public threads (prefixed with '🛡️-') if private thread creation failed (Finding B11-F07).
Retirement de-registers the bot cog, but does NOT alter existing historical Discord threads.
This script provides operators with a complete inventory of historical 5v5 threads
recorded in SQLite so operators can inspect access permissions directly in Discord.
"""

import argparse
import os
import sqlite3
import sys
from typing import List, Dict, Any


def inventory_5v5_threads(db_path: str) -> List[Dict[str, Any]]:
    """Read all historical 5v5 team threads from the SQLite database."""
    if not os.path.isfile(db_path):
        print(f"❌ Database file not found at: {db_path}")
        return []

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # Check if table exists
    tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    if "pvp5v5_teams" not in tables:
        print("ℹ️ pvp5v5_teams table does not exist in this database (fresh database).")
        conn.close()
        return []

    cur.execute("""
        SELECT team_id, team_name, captain_user_id, captain_ign, captain_class, thread_id, status, created_at
        FROM pvp5v5_teams
        ORDER BY team_id ASC;
    """)
    rows = cur.fetchall()
    conn.close()

    return [dict(r) for r in rows]


def main():
    parser = argparse.ArgumentParser(description="Inventory historical 5v5 PvP threads for permission review.")
    parser.add_argument("--db-path", default=os.getenv("DB_PATH", "lunaris.db"), help="Path to SQLite database")
    args = parser.parse_args()

    print("================================================================================")
    print("   HISTORICAL VALKYRIE 5v5 THREAD INVENTORY & OPERATOR AUDIT PROCEDURE")
    print("================================================================================")
    print(f"Target Database: {args.db_path}\n")

    threads = inventory_5v5_threads(args.db_path)
    if not threads:
        print("No historical 5v5 teams found.")
        return

    print(f"Total Teams Found: {len(threads)}")
    print("--------------------------------------------------------------------------------")
    print(f"{'Team ID':<8} | {'Thread ID':<20} | {'Team Name':<25} | {'Captain IGN':<15} | {'Status':<8}")
    print("--------------------------------------------------------------------------------")

    flagged_public_risk = 0
    for t in threads:
        th_id = str(t.get("thread_id") or "NO_THREAD")
        t_name = str(t.get("team_name") or "")
        c_ign = str(t.get("captain_ign") or "")
        status = str(t.get("status") or "")
        print(f"{t['team_id']:<8} | {th_id:<20} | {t_name:<25} | {c_ign:<15} | {status:<8}")
        if th_id != "NO_THREAD":
            flagged_public_risk += 1

    print("--------------------------------------------------------------------------------\n")
    print("OPERATOR ACTION REQUIRED:")
    print("1. Review threads listed above in Discord (#5v5-pvp channel: 1553368598658158664).")
    print("2. Specifically inspect threads prefixed with '🛡️-' (created under public-thread fallback).")
    print("   Public threads are visible to anyone with 'View Channel' in #5v5-pvp.")
    print("3. For sensitive tactical discussions, server administrators should either:")
    print("   a) Archive or delete the thread manually via Discord UI.")
    print("   b) Adjust the #5v5-pvp channel permission overwrites to restrict viewing.")
    print("4. Threads prefixed with '🔒-' were created as private threads.")
    print("================================================================================")


if __name__ == "__main__":
    main()
