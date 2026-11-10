import sqlite3
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import services.sheets as ss

def verify():
    default_db = getattr(config, "DB_PATH", os.getenv("SQLITE_DB_PATH", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "onboarding.db")))
    db_path = sys.argv[1] if len(sys.argv) > 1 else default_db
    print(f"=== 1. Checking Database at {db_path} ===")

    if not os.path.exists(db_path):
        print(f"  ❌ Error: Database file does not exist at {db_path}. Skipping database checks to avoid creating empty file.")
    else:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()

        # Ensure WAL
        wal_res = cur.execute("PRAGMA journal_mode = WAL;").fetchone()[0]
        sync_res = cur.execute("PRAGMA synchronous;").fetchone()[0]
        print(f"  Journal Mode: {wal_res} (Expected: wal)")
        print(f"  Synchronous: {sync_res}")

        # Check status counts in auction_requests
        try:
            cur.execute("SELECT status, count(*) FROM auction_requests GROUP BY status")
            print("  Auction Requests Status Distribution:")
            for status, count in cur.fetchall():
                print(f"    - {status}: {count}")
        except Exception as e_ar:
            print(f"  Note: auction_requests query failed: {e_ar}")

        conn.close()

    print("\n=== 2. Checking Google Sheets Connection ===")
    try:
        client = ss.get_gspread_client()
        sh = client.open_by_key(config.MASTER_ROSTER_SHEET_ID)
        tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
        ws = sh.worksheet(tab_name)
        vals = ws.get_all_values()
        print(f"  Connected to '{tab_name}' tab: {len(vals)} rows found.")
        headers = vals[0] if vals else []
        print(f"  Headers: {headers[:8]}")
    except Exception as e:
        print(f"  ❌ Google Sheets error: {e}")

    print("\n=== 3. Checking Backups Directory ===")
    backup_dir = os.path.join(os.path.dirname(db_path), "backups")
    if os.path.exists(backup_dir):
        files = os.listdir(backup_dir)
        print(f"  Found {len(files)} backup file(s) in {backup_dir}:")
        for f in files[-5:]:
            print(f"    - {f}")
    else:
        print(f"  Backup dir {backup_dir} not yet created.")

if __name__ == "__main__":
    verify()
