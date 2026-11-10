"""
scripts/migrate_attendance_to_supabase.py
==========================================
Ingests 60 guild war events and historical member attendance logs from the
Google Sheet 'Attendance' tab into Supabase PostgreSQL:
  - public.events
  - public.attendance
  - public.members (attendance_score)
Applies public SELECT RLS policies for Next.js Web Command Center access.
"""

import sys
import re
import logging
from datetime import datetime, timezone, timedelta

sys.path.insert(0, ".")

import config
from services.sheets import get_gspread_client
from services.supabase_service import get_pg_connection, get_guild_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("MigrateAttendance")


def clean_name(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"[👑⭐\[\]\(\)\{\}]", "", s)
    return s.strip().lower()


def parse_event_header(header_str: str) -> dict:
    """
    Parses headers like:
      '2026-09-22 Tue - Guild League Match 1'
      '2026-09-27 Sun - Siege'
    """
    h = header_str.strip()
    date_match = re.search(r"(\d{4}-\d{2}-\d{2})", h)
    
    if date_match:
        date_str = date_match.group(1)
        y, m, d = [int(p) for p in date_str.split("-")]
        # Guild war typically 20:00 (8:00 PM) UTC+8 -> 12:00 UTC
        event_dt = datetime(y, m, d, 12, 0, 0, tzinfo=timezone.utc)
    else:
        date_str = "2026-10-01"
        event_dt = datetime.now(timezone.utc)

    # Determine type
    h_lower = h.lower()
    if "siege" in h_lower or "woe" in h_lower:
        event_type = "WoE"
    else:
        event_type = "Guild League"

    # Clean name
    clean_title = re.sub(r"^\d{4}-\d{2}-\d{2}\s+[A-Za-z]+\s*-\s*", "", h).strip()
    if not clean_title:
        clean_title = h

    return {
        "raw_header": h,
        "name": f"{clean_title} ({date_str})",
        "type": event_type,
        "starts_at": event_dt,
        "date_str": date_str
    }


def map_status_and_penalty(val_str: str) -> tuple[str, float]:
    v = (val_str or "").strip().lower()
    if not v:
        return ("", 0.0)
    if "present" in v or v == "p" or "confirmed" in v:
        return ("Confirmed", 0.0)
    elif "late" in v or v == "l":
        return ("Late", 5.0)
    elif "excused" in v or "loa" in v or v == "e":
        return ("Excused", 0.0)
    elif "afk" in v:
        return ("AFK", 15.0)
    elif "absent" in v or "unexcused" in v or v == "a" or "no show" in v:
        return ("No Show", 20.0)
    elif "rsvp" in v:
        return ("RSVP", 0.0)
    return ("Confirmed", 0.0)


def run_migration(dry_run: bool = True):
    logger.info("🛡️ Starting Google Sheet Attendance -> Supabase Migration...")

    # 1. Fetch Google Sheet 'Attendance' tab
    gc = get_gspread_client()
    ss = gc.open_by_key(config.MASTER_ROSTER_SHEET_ID)
    att_ws = ss.worksheet("Attendance")
    all_rows = att_ws.get_all_values()

    headers = all_rows[0]
    data_rows = all_rows[1:]
    logger.info(f"Loaded Attendance tab: {len(headers)} columns, {len(data_rows)} member rows.")

    event_headers = headers[10:]
    logger.info(f"Found {len(event_headers)} event columns in Attendance tab.")

    # 2. Connect to Supabase
    conn = get_pg_connection()
    conn.autocommit = True
    cur = conn.cursor()

    guild_uuid = get_guild_id(cur)
    logger.info(f"Target Guild UUID: {guild_uuid}")

    # 3. Cache Member UUIDs
    cur.execute("SELECT id, ign FROM public.members WHERE guild_id = %s;", (guild_uuid,))
    member_map = {}
    for m_uuid, ign in cur.fetchall():
        member_map[clean_name(ign)] = str(m_uuid)
    logger.info(f"Loaded {len(member_map)} members from Supabase.")

    if dry_run:
        logger.info(f"🛡️ [DRY-RUN] Simulation only: identified {len(event_headers)} events across {len(member_map)} members. Skipping database updates.")
        cur.close()
        conn.close()
        return

    # 4. Upsert Events into public.events
    event_id_by_col_idx = {}
    events_created = 0
    events_found = 0

    for col_idx, h_text in enumerate(event_headers, start=10):
        e_info = parse_event_header(h_text)
        
        # Check if event already exists by name
        cur.execute("""
            SELECT id FROM public.events 
            WHERE guild_id = %s AND name = %s
            LIMIT 1;
        """, (guild_uuid, e_info["name"]))
        row = cur.fetchone()
        
        if row:
            e_uuid = str(row[0])
            events_found += 1
        else:
            cur.execute("""
                INSERT INTO public.events (
                    guild_id, name, type, starts_at, team_size, party_count, attendance_requirement
                )
                VALUES (%s, %s, %s::event_type, %s, 5, 30, 80.0)
                RETURNING id;
            """, (guild_uuid, e_info["name"], e_info["type"], e_info["starts_at"]))
            e_uuid = str(cur.fetchone()[0])
            events_created += 1

        event_id_by_col_idx[col_idx] = e_uuid

    logger.info(f"Events Processed: {events_created} created, {events_found} reused. Total active events: {len(event_id_by_col_idx)}")

    # 5. Ingest Member Attendance Logs & Update Attendance Scores
    from psycopg2.extras import execute_values

    attendance_map = {}
    members_score_updated = 0
    missing_members = []

    for r in data_rows:
        if not r or not r[0].strip():
            continue

        raw_ign = r[0].strip()
        c_ign = clean_name(raw_ign)
        m_uuid = member_map.get(c_ign)

        if not m_uuid:
            missing_members.append(raw_ign)
            continue

        # Ingest summary attendance rate % (Col 9)
        rate_str = r[9].strip() if len(r) > 9 else ""
        if rate_str and "%" in rate_str:
            try:
                rate_val = float(rate_str.replace("%", "").strip())
                cur.execute("""
                    UPDATE public.members
                    SET attendance_score = %s, updated_at = now()
                    WHERE id = %s;
                """, (rate_val, m_uuid))
                members_score_updated += 1
            except Exception as e_score:
                logger.warning(f"Could not parse attendance rate '{rate_str}' for {raw_ign}: {e_score}")

        # Ingest each event status
        for col_idx, e_uuid in event_id_by_col_idx.items():
            if col_idx >= len(r):
                continue
            cell_val = r[col_idx].strip()
            if not cell_val:
                continue

            pg_status, penalty = map_status_and_penalty(cell_val)
            if not pg_status:
                continue

            # Keyed by (event_id, member_id) to strictly prevent duplicate keys in batch
            attendance_map[(e_uuid, m_uuid)] = (
                e_uuid,
                m_uuid,
                pg_status,
                penalty,
                None
            )

    attendance_batch = list(attendance_map.values())
    logger.info(f"Executing batch insertion of {len(attendance_batch)} unique attendance logs via execute_values...")
    execute_values(
        cur,
        """
        INSERT INTO public.attendance (
            event_id, member_id, status, penalty, note, updated_at
        )
        VALUES %s
        ON CONFLICT (event_id, member_id) DO UPDATE SET
            status = EXCLUDED.status,
            penalty = EXCLUDED.penalty,
            updated_at = now();
        """,
        attendance_batch,
        template="(%s, %s, %s::attendance_status, %s, %s, now())",
        page_size=1000
    )
    attendance_records_inserted = len(attendance_batch)

    logger.info("==========================================")
    logger.info("Attendance Migration Results:")
    logger.info(f"  - Events in PostgreSQL: {len(event_id_by_col_idx)}")
    logger.info(f"  - Members Attendance Scores Updated: {members_score_updated}")
    logger.info(f"  - Attendance Records Ingested: {attendance_records_inserted}")
    if missing_members:
        logger.warning(f"  - Unmatched Member Rows ({len(missing_members)}): {missing_members}")
    logger.info("==========================================")

    # 6. Apply Row Level Security (RLS) Policies (Migration 08 Guild-Scoped Standard)
    logger.info("Applying guild-scoped Row Level Security policies on events and attendance...")
    try:
        cur.execute("ALTER TABLE public.events ENABLE ROW LEVEL SECURITY;")
        cur.execute('DROP POLICY IF EXISTS "Anyone can read events" ON public.events;')
        cur.execute('DROP POLICY IF EXISTS "Authenticated users can read events" ON public.events;')
        cur.execute("""
            CREATE POLICY "Authenticated users can read events" ON public.events
            FOR SELECT TO authenticated, service_role
            USING (
                auth.role() = 'service_role'
                OR guild_id = (SELECT p.guild_id FROM public.profiles p WHERE p.id = auth.uid())
            );
        """)
        cur.execute("ALTER TABLE public.attendance ENABLE ROW LEVEL SECURITY;")
        cur.execute('DROP POLICY IF EXISTS "Anyone can read attendance" ON public.attendance;')
        cur.execute('DROP POLICY IF EXISTS "Authenticated users can read attendance" ON public.attendance;')
        cur.execute("""
            CREATE POLICY "Authenticated users can read attendance" ON public.attendance
            FOR SELECT TO authenticated, service_role
            USING (
                auth.role() = 'service_role'
                OR EXISTS (
                    SELECT 1 FROM public.events e
                    WHERE e.id = attendance.event_id
                      AND e.guild_id = (SELECT p.guild_id FROM public.profiles p WHERE p.id = auth.uid())
                )
            );
        """)
        logger.info("✅ Guild-scoped SELECT policies applied successfully on public.events and public.attendance.")
    except Exception as e_rls:
        logger.error(f"Error applying RLS policies: {e_rls}")

    cur.close()
    conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Migrate Google Sheet Attendance to Supabase")
    parser.add_argument("--apply", action="store_true", help="Apply migration to Supabase PostgreSQL (default is dry-run)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without modifying database")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.apply
    if dry_run:
        logger.info("🛡️ Executing in DRY-RUN mode. Zero database mutations. Pass --apply to persist changes.")
    run_migration(dry_run=dry_run)
