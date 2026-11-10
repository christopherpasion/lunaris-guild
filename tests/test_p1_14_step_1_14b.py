"""
tests/test_p1_14_step_1_14b.py
==============================
Unit and regression tests verifying Step 1.14B operational script safety,
data migration integrity, and concurrency safeguards across findings:
- B24-F01: Safe sheets import, authenticated RLS policies, connection closure in finally.
- B24-F03: Guild-scoped trigger and soft-deactivation instead of unscoped hard delete.
- B24-F04: Formula sanitization, RAW append, and scoped web_portal user ID.
- B24-F05: Assassin Cross role mapping, UnboundLocalError fix, and GL row coordinates.
- B24-F06: Apps Script Elite party boxes alignment (rows 6..10, 14..18, 22..26).
- B24-F07: Apps Script attendance rate denominator exclusion and 0-stat preservation.
- B24-F08: Configurable DB_USER, idempotent stats snapshots, and deterministic fallback request IDs.
- B25-F01: Deactivation before insertion (150-cap trigger deadlock fix), reactivation to 'Active'.
- B25-F02: Row-major Elite & Sub party numbering, K11:K22 / Z8:Z25 / Z3:Z5 leader detection.
- B25-F03: Auction priorities clear tail rows, RAW update, and header row index skip.
- B25-F04: SQLite execute_query with commit=True, deterministic synthetic user IDs.
- B25-F05: Configurable SQLite path, no subword collision, multi-unit exact match, DB exists check.
"""

import os
import sys
import re
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


# ============================================================================
# B24-F01: Attendance Migration Imports, RLS, and Connection Leaks
# ============================================================================

def test_b24_f01_safe_sheets_imports():
    """Verify attendance migration scripts do not import non-existent services.sheets_engine."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "migrate_attendance_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "services.sheets_engine" not in src
    assert "from services.sheets import get_gspread_client" in src

    with open(os.path.join(PROJECT_ROOT, "scripts", "reconcile_attendance_notes.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "services.sheets_engine" not in src
    assert "from services.sheets import get_gspread_client" in src


def test_b24_f01_authenticated_rls_policies():
    """Verify migrate_attendance_to_supabase.py applies guild-scoped RLS rather than public or unrestricted read."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "migrate_attendance_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert 'DROP POLICY IF EXISTS "Anyone can read events"' in src
    assert 'DROP POLICY IF EXISTS "Anyone can read attendance"' in src
    assert "TO authenticated, service_role" in src
    assert 'CREATE POLICY "Anyone can read' not in src
    assert "auth.role() = 'service_role'" in src
    assert "SELECT p.guild_id FROM public.profiles p WHERE p.id = auth.uid()" in src


def test_b24_f01_reconcile_notes_connection_closure():
    """Verify reconcile_attendance_notes.py wraps cursor/connection in try...finally."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "reconcile_attendance_notes.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "try:" in src
    assert "finally:" in src
    assert "cur.close()" in src
    assert "conn.close()" in src


# ============================================================================
# B24-F03: 150 Cap Trigger and Scoped Soft Deactivation
# ============================================================================

def test_b24_f03_trigger_guild_scoping():
    """Verify trg_check_active_member_cap counts members filtered by guild_id."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "enforce_150_authoritative_members.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "AND guild_id = NEW.guild_id" in src
    assert "DELETE FROM public.members" not in src
    assert "SET status = 'Inactive'" in src
    assert "WHERE guild_id = %s" in src


# ============================================================================
# B24-F04: Formula Injection, RAW Input, and web_portal User ID
# ============================================================================

def test_b24_f04_formula_sanitization_in_append_units():
    """Verify formula injection prefixes are escaped and RAW input option is specified."""
    from scripts.append_sheet_auction_request import sanitize_formula_prefix
    assert sanitize_formula_prefix("=cmd|'/C calc'!A0") == "'=cmd|'/C calc'!A0"
    assert sanitize_formula_prefix("+12345") == "'+12345"
    assert sanitize_formula_prefix("-SUM(A1:A10)") == "'-SUM(A1:A10)"
    assert sanitize_formula_prefix("@user") == "'@user"
    assert sanitize_formula_prefix("\tTabbed") == "'\tTabbed"
    assert sanitize_formula_prefix("Normal Name") == "Normal Name"

    with open(os.path.join(PROJECT_ROOT, "scripts", "append_sheet_auction_request.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert 'value_input_option="RAW"' in src


def test_b24_f04_record_sheet_loa_effective_user_id():
    """Verify generic web_portal user ID is scoped to prevent collision across web users."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "record_sheet_loa.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert 'effective_user_id = f"web:{target_guild}:{ign.lower()}"' in src
    assert 'database.cancel_user_loas(effective_user_id, target_date)' in src


# ============================================================================
# B24-F05: Assassin Cross, UnboundLocalError, and GL Coordinates
# ============================================================================

def test_b24_f05_assassin_cross_role_mapping():
    """Verify assassin cross is present in CLASS_ROLES for Discord role sync."""
    from scripts.execute_discord_role_sync import CLASS_ROLES
    assert "assassin cross" in CLASS_ROLES
    assert CLASS_ROLES["assassin cross"] == "1556145948802162789"


def test_b24_f05_audit_ocr_threads_with_screens_defined_before_cache():
    """Verify threads_with_screens is defined before reading ocr_audit_cache.json."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "audit_and_ocr_submissions.py"), "r", encoding="utf-8") as f:
        src = f.read()
    def_idx = src.find('threads_with_screens = [t for t in threads if t.get("has_screenshots")]')
    cache_idx = src.find('cache_path = os.path.join(base_dir, "ocr_audit_cache.json")')
    assert def_idx != -1
    assert cache_idx != -1
    assert def_idx < cache_idx, "threads_with_screens must be defined before cache inspection"


def test_b24_f05_gl_row_coordinates_alignment():
    """Verify GL row coordinates in audit scripts use post-adjustment rows (5, 10), (13, 18), (21, 26)."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "audit_and_ocr_submissions.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "[(5, 10), (13, 18), (21, 26)]" in src
    assert "[((5, 10), 4), ((12, 17), 11), ((19, 24), 18)]" in src

    with open(os.path.join(PROJECT_ROOT, "scripts", "audit_guild_readiness.py"), "r", encoding="utf-8") as f:
        src_gr = f.read()
    assert "[(5, 10), (13, 18), (21, 26)]" in src_gr
    assert "[((5, 10), 4), ((12, 17), 11), ((19, 24), 18)]" in src_gr


# ============================================================================
# B24-F06: Apps Script Elite Party Boxes
# ============================================================================

def test_b24_f06_apps_script_party_box_coordinates():
    """Verify Apps Script baseline and audit functions capture rows 6..10, 14..18, 22..26."""
    for script_name in ["google_apps_script_roster_sync.js", "google_apps_script_gl_icons.js"]:
        with open(os.path.join(PROJECT_ROOT, "scripts", script_name), "r", encoding="utf-8") as f:
            content = f.read()
        assert "r1: 5, r2: 9" not in content, f"Found stale r1: 5 in {script_name}"
        assert "r1: 21, r2: 25" not in content, f"Found stale r1: 21 in {script_name}"
        assert content.count("r1: 6, r2: 10") >= 8
        assert content.count("r1: 14, r2: 18") >= 8
        assert content.count("r1: 22, r2: 26") >= 8


# ============================================================================
# B24-F07: Attendance Rate Denominator and 0-Stat Preservation
# ============================================================================

def test_b24_f07_attendance_formula_and_zero_stats():
    """Verify attendance rate excludes Excused and Guidelines formulas preserve 0."""
    for script_name in ["google_apps_script_roster_sync.js", "google_apps_script_gl_icons.js"]:
        with open(os.path.join(PROJECT_ROOT, "scripts", script_name), "r", encoding="utf-8") as f:
            content = f.read()
        assert 'IF(OR(v="", v="—", v=0), "—", VALUE(v))' not in content
        assert 'IF(OR(v="", v="—"), "—", VALUE(v))' in content
        # Check attendance formula excludes Excused (F) from denominator
        assert "D' + mRowNum + '-F' + mRowNum" in content


# ============================================================================
# B24-F08: Hardcoded Credentials, Idempotence, and Deterministic Fallback IDs
# ============================================================================

def test_b24_f08_no_hardcoded_supabase_username():
    """Verify default SUPABASE_DB_USER is 'postgres' rather than hardcoded tenant username."""
    for script_name in ["migrate_to_supabase.py", "migrate_auction_sheet_to_supabase.py", "reconcile_auction_sheet_now.py"]:
        with open(os.path.join(PROJECT_ROOT, "scripts", script_name), "r", encoding="utf-8") as f:
            content = f.read()
        assert "postgres.tfqhplolzyntugivmens" not in content, f"Hardcoded tenant username in {script_name}"
        assert 'os.getenv("SUPABASE_DB_USER", "postgres")' in content


def test_b24_f08_idempotent_member_stats_snapshot():
    """Verify migrate_to_supabase.py inserts member_stats with WHERE NOT EXISTS idempotence."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "migrate_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "WHERE NOT EXISTS" in src
    assert "source = 'sheet_migration'" in src


def test_b24_f08_deterministic_auction_fallback_id():
    """Verify migrate_auction_sheet_to_supabase.py uses deterministic hash for fallback request ID."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "migrate_auction_sheet_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert 'f"sheet-gen-{idx+1}"' not in src
    assert "hashlib.sha256" in src


# ============================================================================
# B25-F01: sync_sheet_db_to_supabase Reconciliation Flow
# ============================================================================

def test_b25_f01_deactivate_before_insert_and_reactivation():
    """Verify sync_sheet_db_to_supabase.py deactivates departed members before inserting active ones."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_sheet_db_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert "services.sheets_engine" not in src
    assert "from services.sheets import get_gspread_client, is_valid_member_ign" in src

    deact_idx = src.find("# 3. Deactivate Members who left")
    upsert_idx = src.find("# 4. Upsert Active Sheet Members")
    assert deact_idx != -1
    assert upsert_idx != -1
    assert deact_idx < upsert_idx, "Deactivation must strictly precede upsertion to prevent 150-cap trigger deadlock"
    assert "status = 'Active'" in src


# ============================================================================
# B25-F02: Row-Major Party Layout and Leader Detection
# ============================================================================

def test_b25_f02_row_major_party_maps_and_leader_coords():
    """Verify ELITE_PARTY_MAP and SUB_PARTY_MAP are row-major and leaders are read from correct cells."""
    from scripts.sync_lineup_sheet_to_web import ELITE_PARTY_MAP, SUB_PARTY_MAP

    # Elite Party 1: TOP 1 (col 1, rows 5..10)
    assert ELITE_PARTY_MAP[1] == (1, 5, 10)
    # Elite Party 2: TOP 2 (col 3, rows 5..10)
    assert ELITE_PARTY_MAP[2] == (3, 5, 10)
    # Elite Party 5: MID 1 (col 1, rows 13..18)
    assert ELITE_PARTY_MAP[5] == (1, 13, 18)
    # Elite Party 9: BOT 1 (col 1, rows 21..26)
    assert ELITE_PARTY_MAP[9] == (1, 21, 26)

    # Sub Party 1: (col 12, rows 5..10)
    assert SUB_PARTY_MAP[1] == (12, 5, 10)
    # Sub Party 2: (col 14, rows 5..10)
    assert SUB_PARTY_MAP[2] == (14, 5, 10)
    # Sub Party 7: (col 12, rows 12..17)
    assert SUB_PARTY_MAP[7] == (12, 12, 17)
    # Sub Party 13: (col 12, rows 19..24)
    assert SUB_PARTY_MAP[13] == (12, 19, 24)

    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_lineup_sheet_to_web.py"), "r", encoding="utf-8") as f:
        src = f.read()
    # K11:K22 leader detection
    assert "vals[r][10]" in src
    # Z8:Z25 leader detection
    assert "vals[r][25]" in src
    # Z3:Z5 Sub raid leader detection
    assert 'f"SUB_RAID_{r-1}"' in src


# ============================================================================
# B25-F03: Stale Tail Rows and RAW Push
# ============================================================================

def test_b25_f03_auction_priorities_clear_tail_and_skip_headers():
    """Verify push_to_google_sheet atomically updates without destructive batch_clear, and pull skips header rows."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_auction_priorities.py"), "r", encoding="utf-8") as f:
        src = f.read()
    assert 'ws.batch_clear' not in src
    assert 'value_input_option="RAW"' in src
    assert "for row in all_rows[2:]:" in src


# ============================================================================
# B25-F04: SQLite execute_query Commits and Deterministic User IDs
# ============================================================================

def test_b25_f04_sqlite_commit_and_deterministic_uids():
    """Verify class updates commit to SQLite and synthetic user IDs are derived from IGN hashes."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_all_member_mappings.py"), "r", encoding="utf-8") as f:
        src_map = f.read()
    assert 'database.execute_query("UPDATE applications SET current_class = ? WHERE user_id = ?", (c_role, uid), commit=True)' in src_map
    assert 'database.execute_query("UPDATE member_profiles SET game_class = ? WHERE user_id = ?", (c_role, uid), commit=True)' in src_map

    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_sheet_db_to_member_profiles.py"), "r", encoding="utf-8") as f:
        src_prof = f.read()
    assert "user_id = 880000000000000000 + idx" not in src_prof
    assert "hashlib.sha256(" in src_prof and "ign_lower" in src_prof


# ============================================================================
# B25-F05: Dynamic SQLite Path, Subword Collision, Multi-unit Match, Path Check
# ============================================================================

def test_b25_f05_sync_roster_discord_ids_and_update_status():
    """Verify dynamic SQLite path, exact item matching, and DB existence validation."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_roster_discord_ids.py"), "r", encoding="utf-8") as f:
        src_disc = f.read()
    assert '"C:\\\\projects\\\\ahc-onboarding\\\\onboarding.db"' not in src_disc
    assert 'sqlite_db_path = getattr(config, "DB_PATH"' in src_disc

    with open(os.path.join(PROJECT_ROOT, "scripts", "update_sheet_auction_status.py"), "r", encoding="utf-8") as f:
        src_up = f.read()
    assert "item_name.strip().lower() in row_item" not in src_up
    assert "row_item == target_item" in src_up
    assert "for r_i in matching_rows:" in src_up

    with open(os.path.join(PROJECT_ROOT, "scripts", "verify_system_health.py"), "r", encoding="utf-8") as f:
        src_vh = f.read()
    assert "if not os.path.exists(db_path):" in src_vh
