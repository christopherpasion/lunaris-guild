"""
scripts/migrate_job_changes_and_name_history.py
Applies schema migration for:
1. previous_igns TEXT[] on public.members and public.web_accounts
2. public.job_change_requests table for class change queue
"""

import sys
import os
import psycopg2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.supabase_service import get_pg_connection

def run_migration(dry_run: bool = True):
    if dry_run:
        print("🛡️ [DRY-RUN] Simulation mode active. Skipping DDL alterations.")
        return

    print("Connecting to Supabase PostgreSQL...")
    conn = get_pg_connection()
    conn.autocommit = True
    cur = conn.cursor()

    try:
        print("1. Adding previous_igns to public.members...")
        cur.execute("""
            ALTER TABLE public.members 
            ADD COLUMN IF NOT EXISTS previous_igns TEXT[] DEFAULT '{}';
        """)

        print("2. Adding previous_igns to public.web_accounts...")
        cur.execute("""
            ALTER TABLE public.web_accounts 
            ADD COLUMN IF NOT EXISTS previous_igns TEXT[] DEFAULT '{}';
        """)

        print("3. Creating public.job_change_requests table...")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS public.job_change_requests (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                discord_id TEXT NOT NULL,
                ign TEXT NOT NULL,
                current_class TEXT NOT NULL,
                requested_class TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                thread_id TEXT,
                reviewed_by TEXT,
                reviewed_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );

            CREATE INDEX IF NOT EXISTS idx_job_change_requests_status 
            ON public.job_change_requests(status);

            CREATE INDEX IF NOT EXISTS idx_job_change_requests_ign 
            ON public.job_change_requests(lower(ign));
        """)

        print("✅ Migration completed successfully!")
    finally:
        cur.close()
        conn.close()

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Migrate job changes and name history schema")
    parser.add_argument("--apply", action="store_true", help="Apply migration to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        print("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    run_migration(dry_run=dry_run)
