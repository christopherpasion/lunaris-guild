"""
scripts/create_portal_otps_table.py
Provisions public.web_accounts, public.portal_otps (with SHA-256 secret hashing,
attempt counters, and active-uniqueness partial indexes), RLS policies, and the
canonical SECURITY DEFINER portal authentication RPCs from Migration 05.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.supabase_service import get_pg_connection


def _load_portal_auth_sql() -> str:
    mig_file = Path(__file__).resolve().parent / "migrations" / "05_auth_schema_and_atomic_otp_rpcs.sql"
    lines = []
    for line in mig_file.read_text(encoding="utf-8").splitlines():
        if line.strip().upper() in ("BEGIN;", "COMMIT;"):
            continue
        lines.append(line)
    return "\n".join(lines)


PORTAL_AUTH_SQL = _load_portal_auth_sql()


def run_migration(dry_run: bool = True) -> None:
    print("Connecting to Supabase PostgreSQL...")
    conn = get_pg_connection()
    prev_autocommit = bool(getattr(conn, "autocommit", False))
    cur = None

    try:
        conn.autocommit = False
        cur = conn.cursor()

        if dry_run:
            print("🛡️ [DRY-RUN] Simulation mode active. Skipping execution of portal authentication schema SQL.")
            return

        print("Applying canonical portal authentication schema and atomic OTP RPCs...")
        cur.execute(PORTAL_AUTH_SQL)
        conn.commit()
        print("✅ public.web_accounts, public.portal_otps, and portal auth RPCs configured successfully!")
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        try:
            conn.autocommit = prev_autocommit
        except Exception:
            pass
        conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Create portal OTPs table and auth schema")
    parser.add_argument("--apply", action="store_true", help="Apply migration to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        print("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    run_migration(dry_run=dry_run)
