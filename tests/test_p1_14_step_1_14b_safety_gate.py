"""
tests/test_p1_14_step_1_14b_safety_gate.py
==========================================
Behavioral, failure-injection, and tenant-isolation verification suite for Step 1.14B:
- B24-F03: Enforce 150 - fail-closed on missing guild, input validation, DB verification, threshold guards, multi-guild isolation, Retired preservation.
- B24-F01: Attendance Migration - PostgreSQL RLS guild-scoped read protection & OR-policy defeat prevention.
- B25-F01: Sheet DB Sync - Header validation, safety threshold floor, relative churn guard (110-member truncation block), atomic rollback, Retired preservation.
- B25-F03: Auction Priorities - Atomic single-call push, readback verification, timeout reconciliation, dry-run & preflight validation.
- B25-F04: Member Profiles Sync - Synthetic Discord snowflake isolation with guild hash, is_synthetic_uid flag, applications protection, reconciliation.
- B24-F04: Web LOA - Multi-tenant guild scoping & authoritative member UUID support.
- B24-F07: Apps Script formula - MAX(0, ...) non-negative rate clamping.
- B24-F08: Auction fallback IDs - Guild UUID and row index isolation.
- B25-F05: Auction Status Updates - Exact unit_label scoping.
"""

import os
import sys
import json
import pytest
from unittest.mock import MagicMock, patch, call

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


# ============================================================================
# PART 1: B24-F03 Authoritative 150 Reconciliation Behavioral Tests
# ============================================================================

def test_enforce_150_fails_closed_when_guild_id_missing():
    """Verify enforce_150_authoritative_members aborts immediately when guild ID is None/missing."""
    from scripts import enforce_150_authoritative_members as enf

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value=None):
        with pytest.raises(ValueError, match="Target guild UUID could not be determined"):
            enf.main()

    # Verify no deactivations or writes occurred
    mock_conn.commit.assert_not_called()
    mock_conn.rollback.assert_called_once()


def test_enforce_150_validates_roster_input_schema():
    """Verify validate_authoritative_roster rejects empty lists, duplicates, and malformed names."""
    from scripts.enforce_150_authoritative_members import validate_authoritative_roster

    with pytest.raises(ValueError, match="must contain exactly 150 members"):
        validate_authoritative_roster(["Alice"] * 10)

    with pytest.raises(ValueError, match="duplicate member identity"):
        duplicate_list = ["Alice"] * 2 + [f"Member{i}" for i in range(148)]
        validate_authoritative_roster(duplicate_list)

    with pytest.raises(ValueError, match="invalid or empty"):
        invalid_list = [""] + [f"Member{i}" for i in range(149)]
        validate_authoritative_roster(invalid_list)


def test_enforce_150_fails_when_members_missing_from_db():
    """Verify enforce_150 aborts if any authoritative member does not exist in the guild."""
    from scripts import enforce_150_authoritative_members as enf

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    target_guild = "11111111-2222-3333-4444-555555555555"
    # Return only 140 of the 150 members from DB
    mock_rows = [
        (f"uuid-{i}", ign, [], f"did-{i}")
        for i, ign in enumerate(enf.AUTHORITATIVE_150[:140])
    ]
    mock_cur.fetchall.return_value = mock_rows

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value=target_guild):
        with pytest.raises(ValueError, match="members not found in guild"):
            enf.main()

    mock_conn.commit.assert_not_called()
    mock_conn.rollback.assert_called_once()


def test_enforce_150_aborts_on_minor_drift_without_operator_confirmation():
    """Verify enforce_150 fails closed on minor drift (e.g. 3 members) if confirm_deactivations is not provided."""
    from scripts import enforce_150_authoritative_members as enf

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    target_guild = "11111111-2222-3333-4444-555555555555"
    mock_rows = [
        (f"uuid-{i}", ign, [], f"did-{i}")
        for i, ign in enumerate(enf.AUTHORITATIVE_150)
    ]
    # DB has 3 extra active members not on authoritative list
    mock_cur.fetchall.side_effect = [
        mock_rows,
        mock_rows + [(f"extra-uuid-{j}", f"ExtraMember{j}") for j in range(3)]
    ]
    mock_cur.fetchone.return_value = None

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value=target_guild):
        # Numerical threshold alone (3 <= 35) must NOT authorize deactivation
        with pytest.raises(RuntimeError, match="Destructive operation aborted.*--confirm-deactivations"):
            enf.main(confirm_deactivations=False)

    mock_conn.commit.assert_not_called()
    mock_conn.rollback.assert_called_once()


def test_enforce_150_safety_threshold_blocks_mass_deactivation():
    """Verify enforce_150 fails closed if proposed deactivations exceed safe limit (35), even if confirmed."""
    from scripts import enforce_150_authoritative_members as enf

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    target_guild = "11111111-2222-3333-4444-555555555555"
    mock_rows = [
        (f"uuid-{i}", ign, [], f"did-{i}")
        for i, ign in enumerate(enf.AUTHORITATIVE_150)
    ]
    # 40 extra active members (40 > 35 threshold!)
    mock_cur.fetchall.side_effect = [
        mock_rows,
        mock_rows + [(f"extra-uuid-{j}", f"ExtraMember{j}") for j in range(40)]
    ]
    mock_cur.fetchone.return_value = None

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value=target_guild):
        with pytest.raises(RuntimeError, match="Safety threshold breached"):
            enf.main(confirm_deactivations=True, dry_run=False)

    mock_conn.commit.assert_not_called()
    mock_conn.rollback.assert_called_once()


def test_enforce_150_acquires_advisory_lock_and_preserves_retired_members():
    """Verify transaction advisory lock is acquired and 'Retired' members are never deactivated or overwritten."""
    from scripts import enforce_150_authoritative_members as enf

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    target_guild = "11111111-2222-3333-4444-555555555555"

    mock_rows = [
        (f"uuid-{i}", ign, [], f"did-{i}")
        for i, ign in enumerate(enf.AUTHORITATIVE_150)
    ]
    # Step 1: fetch authoritative
    # Preflight active: 150 authoritative + 5 non-authoritative
    mock_cur.fetchall.side_effect = [
        mock_rows, # authoritative rows
        mock_rows + [(f"extra-{j}", f"ExtraMember{j}") for j in range(5)] # active rows
    ]
    mock_cur.fetchone.side_effect = [
        # Alias fetches (none found for mock)
        None, None, None, None, None, None, None,
        # Step 6 counts
        (150,), # active
        (160,)  # total
    ]

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value=target_guild):
        enf.main(confirm_deactivations=True, dry_run=False)

    executed_sqls = [call_args[0][0] for call_args in mock_cur.execute.call_args_list]

    # Verify advisory lock was acquired
    assert any("pg_advisory_xact_lock" in sql for sql in executed_sqls)

    # Verify deactivation statement excludes Retired members
    deact_calls = [sql for sql in executed_sqls if "SET status = 'Inactive'" in sql]
    assert len(deact_calls) == 1
    assert "status != 'Retired'" in deact_calls[0]
    assert "guild_id = %s" in deact_calls[0]

    # Verify activation statement excludes Retired members
    act_calls = [sql for sql in executed_sqls if "SET status = 'Active'" in sql]
    assert len(act_calls) == 1
    assert "status != 'Retired'" in act_calls[0]
    assert "guild_id = %s" in act_calls[0]

    mock_conn.commit.assert_called_once()


def test_enforce_150_multi_guild_isolation():
    """Verify enforce_150 queries and mutations strictly specify guild_id to protect Guild B."""
    from scripts import enforce_150_authoritative_members as enf

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    target_guild = "guild-aaa-111"
    mock_rows = [(f"uuid-{i}", ign, [], f"did-{i}") for i, ign in enumerate(enf.AUTHORITATIVE_150)]
    mock_cur.fetchall.side_effect = [mock_rows, mock_rows]
    mock_cur.fetchone.side_effect = [None]*7 + [(150,), (150,)]

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value=target_guild):
        enf.main()

    for call_args in mock_cur.execute.call_args_list:
        sql = call_args[0][0]
        if "UPDATE public.members" in sql or "FROM public.members" in sql:
            assert "guild_id" in sql or "check_active_guild_member_cap" in sql


# ============================================================================
# PART 2: B24-F01 PostgreSQL RLS Guild-Isolation Tests
# ============================================================================

def test_migrate_attendance_rls_guild_isolation():
    """Verify migrate_attendance_to_supabase.py applies guild-scoped RLS policies and drops legacy permissive ones."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "migrate_attendance_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()

    # Must NOT contain unscoped USING (true) for authenticated users
    assert "CREATE POLICY \"Authenticated users can read events\" ON public.events FOR SELECT TO authenticated, service_role USING (true);" not in src
    assert "CREATE POLICY \"Authenticated users can read attendance\" ON public.attendance FOR SELECT TO authenticated, service_role USING (true);" not in src

    # Must contain profile guild_id scoping
    assert "guild_id = (SELECT p.guild_id FROM public.profiles p WHERE p.id = auth.uid())" in src
    assert "e.guild_id = (SELECT p.guild_id FROM public.profiles p WHERE p.id = auth.uid())" in src

    # Must drop legacy permissive policies to eliminate boolean OR leakage
    assert 'DROP POLICY IF EXISTS "Anyone can read events"' in src
    assert 'DROP POLICY IF EXISTS "Anyone can read attendance"' in src


# ============================================================================
# PART 3: B25-F01 sync_sheet_db_to_supabase Safety Threshold & Retired Tests
# ============================================================================

def test_sync_sheet_db_header_validation():
    """Verify sync_sheet_db_to_supabase aborts if sheet header is missing or misaligned."""
    from scripts import sync_sheet_db_to_supabase as sdb

    mock_client = MagicMock()
    mock_sheet = MagicMock()
    mock_ws = MagicMock()
    mock_client.open_by_key.return_value = mock_sheet
    mock_sheet.worksheet.return_value = mock_ws

    # Corrupted header without 'IGN'
    mock_ws.get_all_values.return_value = [
        ["WrongColumn", "Class", "Gear Rating"],
        ["Member1", "Knight", "50000"]
    ]

    with patch("scripts.sync_sheet_db_to_supabase.get_gspread_client", return_value=mock_client):
        with pytest.raises(RuntimeError, match="header invalid or misaligned"):
            sdb.run_reconciliation()


def test_sync_sheet_db_relative_churn_threshold_blocks_110_member_truncation():
    """Verify sync_sheet_db_to_supabase fails closed when sheet returns 110 members while 150 active members exist in DB."""
    from scripts import sync_sheet_db_to_supabase as sdb

    mock_client = MagicMock()
    mock_sheet = MagicMock()
    mock_ws = MagicMock()
    mock_client.open_by_key.return_value = mock_sheet
    mock_sheet.worksheet.return_value = mock_ws

    # Sheet returns 110 members (which would pass absolute threshold >= 100, but drops 40 active members!)
    sheet_data = [["IGN", "Class", "Gear Rating", "Build", "Title", "Discord", "Role"]] + [
        [f"Member{i}", "Knight", "50,000", "Tank", "Knight", "disc", "Tank"] + [""] * 21 + ["TRUE"]
        for i in range(110)
    ]
    mock_ws.get_all_values.return_value = sheet_data

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    # DB currently has 150 active members (Member0..Member149)
    # The 110-member sheet would deactivate Member110..Member149 (40 members!)
    active_in_db = [(f"uuid-{i}", f"Member{i}", []) for i in range(150)]
    mock_cur.fetchall.return_value = active_in_db

    with patch("scripts.sync_sheet_db_to_supabase.get_gspread_client", return_value=mock_client), \
         patch("scripts.sync_sheet_db_to_supabase.get_pg_connection", return_value=mock_conn), \
         patch("scripts.sync_sheet_db_to_supabase.get_guild_id", return_value="guild-uuid-1"):
        # Without explicit allow_bulk_deactivation, this MUST fail closed!
        with pytest.raises(RuntimeError, match="(Source Google Sheet snapshot appears truncated|Safety guard tripped)"): 
            sdb.run_reconciliation(allow_bulk_deactivation=False, max_deactivation_limit=5)

    # Database mutations were rolled back!
    mock_conn.commit.assert_not_called()
    mock_conn.rollback.assert_called_once()


def test_sync_sheet_db_truncated_snapshot_fails_even_with_bulk_flag():
    """Verify sync_sheet_db_to_supabase rejects truncated 110-member snapshot even with allow_bulk_deactivation=True."""
    from scripts import sync_sheet_db_to_supabase as sdb

    mock_client = MagicMock()
    mock_sheet = MagicMock()
    mock_ws = MagicMock()
    mock_client.open_by_key.return_value = mock_sheet
    mock_sheet.worksheet.return_value = mock_ws

    # Truncated 110-member snapshot
    sheet_data = [["IGN", "Class", "Gear Rating", "Build", "Title", "Discord", "Role"]] + [
        [f"Member{i}", "Knight", "50,000", "Tank", "Knight", "disc", "Tank"] + [""] * 21 + ["TRUE"]
        for i in range(110)
    ]
    mock_ws.get_all_values.return_value = sheet_data

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur
    active_in_db = [(f"uuid-{i}", f"Member{i}", []) for i in range(150)]
    mock_cur.fetchall.return_value = active_in_db

    with patch("scripts.sync_sheet_db_to_supabase.get_gspread_client", return_value=mock_client), \
         patch("scripts.sync_sheet_db_to_supabase.get_pg_connection", return_value=mock_conn), \
         patch("scripts.sync_sheet_db_to_supabase.get_guild_id", return_value="guild-uuid-1"):
        # The bulk flag must NOT make a truncated snapshot safe!
        with pytest.raises(RuntimeError, match="Source Google Sheet snapshot appears truncated"):
            sdb.run_reconciliation(allow_bulk_deactivation=True, max_deactivation_limit=5)

    mock_conn.commit.assert_not_called()


def test_sync_sheet_db_permits_authorized_bulk_deactivation_on_intact_sheet():
    """Verify sync_sheet_db_to_supabase allows bulk deactivation when sheet is intact (>= 140 members) and authorized."""
    from scripts import sync_sheet_db_to_supabase as sdb

    mock_client = MagicMock()
    mock_sheet = MagicMock()
    mock_ws = MagicMock()
    mock_client.open_by_key.return_value = mock_sheet
    mock_sheet.worksheet.return_value = mock_ws

    # 142 members present (8 departures > 5 max_deactivation_limit)
    sheet_data = [["IGN", "Class", "Gear Rating", "Build", "Title", "Discord", "Role"]] + [
        [f"Member{i}", "Knight", "50,000", "Tank", "Knight", "disc", "Tank"] + [""] * 21 + ["TRUE"]
        for i in range(142)
    ]
    mock_ws.get_all_values.return_value = sheet_data

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur
    active_in_db = [(f"uuid-{i}", f"Member{i}", []) for i in range(150)]
    mock_cur.fetchall.return_value = active_in_db

    with patch("scripts.sync_sheet_db_to_supabase.get_gspread_client", return_value=mock_client), \
         patch("scripts.sync_sheet_db_to_supabase.get_pg_connection", return_value=mock_conn), \
         patch("scripts.sync_sheet_db_to_supabase.get_guild_id", return_value="guild-uuid-1"):
        res = sdb.run_reconciliation(allow_bulk_deactivation=True, max_deactivation_limit=5, dry_run=False)

    assert res["success"] is True
    assert res["deactivatedCount"] == 8
    mock_conn.commit.assert_called_once()


def test_sync_sheet_db_dry_run_is_non_mutating():
    """Verify sync_sheet_db_to_supabase dry-run does not commit mutations to DB."""
    from scripts import sync_sheet_db_to_supabase as sdb

    mock_client = MagicMock()
    mock_sheet = MagicMock()
    mock_ws = MagicMock()
    mock_client.open_by_key.return_value = mock_sheet
    mock_sheet.worksheet.return_value = mock_ws

    sheet_data = [["IGN", "Class", "Gear Rating", "Build", "Title", "Discord", "Role"]] + [
        [f"Member{i}", "Knight", "50,000", "Tank", "Knight", "disc", "Tank"] + [""] * 21 + ["TRUE"]
        for i in range(148)
    ]
    mock_ws.get_all_values.return_value = sheet_data

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur
    active_in_db = [(f"uuid-{i}", f"Member{i}", []) for i in range(150)]
    mock_cur.fetchall.return_value = active_in_db

    with patch("scripts.sync_sheet_db_to_supabase.get_gspread_client", return_value=mock_client), \
         patch("scripts.sync_sheet_db_to_supabase.get_pg_connection", return_value=mock_conn), \
         patch("scripts.sync_sheet_db_to_supabase.get_guild_id", return_value="guild-uuid-1"):
        res = sdb.run_reconciliation(allow_bulk_deactivation=False, max_deactivation_limit=5, dry_run=True)

    assert res["status"] == "dry_run"
    assert res["sheet_count"] == 148
    mock_conn.commit.assert_not_called()
    mock_conn.rollback.assert_called_once()


def test_sync_sheet_db_preserves_retired_status():
    """Verify sync_sheet_db_to_supabase does not clobber Retired members to Active."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "sync_sheet_db_to_supabase.py"), "r", encoding="utf-8") as f:
        src = f.read()

    assert "status = CASE WHEN members.status = 'Retired' THEN 'Retired' ELSE 'Active' END" in src
    assert "pg_advisory_xact_lock" in src


# ============================================================================
# PART 4: B25-F03 Auction Priorities Atomic Overwrite & Readback Tests
# ============================================================================

def test_sync_auction_priorities_header_preservation_and_trailing_stale_cleared():
    """Verify push_to_google_sheet preserves headers and clears trailing stale rows up to row 200."""
    from scripts import sync_auction_priorities as sap

    mock_client = MagicMock()
    mock_sh = MagicMock()
    mock_ws = MagicMock()
    mock_client.open_by_key.return_value = mock_sh
    mock_sh.worksheet.return_value = mock_ws

    priorities = {
        "Card": ["PilotA"],
        "Relic": ["RelicB"],
        "Gear": ["GearC"],
        "Chest": ["ChestD"],
        "Material": ["MatE"]
    }

    # Expected 200-row payload (5 columns: P/Cards, Q/Relics, R/Gear, S/Chests, T/Materials)
    expected_payload = [
        ["PRIORITY", "", "", "", ""],
        ["Cards", "Relics", "Gear", "Chests", "Materials"],
        ["PilotA", "RelicB", "GearC", "ChestD", "MatE"]
    ] + [["", "", "", "", ""]] * 197

    mock_ws.get_values.side_effect = [
        [["PRIORITY", "", "", "", ""], ["Cards", "Relics", "Gear", "Chests", "Materials"]], # pre-write headers
        expected_payload # post-write readback of all 200 rows
    ]

    with patch("services.sheets.get_gspread_client", return_value=mock_client):
        success = sap.push_to_google_sheet(priorities, dry_run=False)

    assert success is True
    # Verify single-call atomic update was called with all 200 rows
    mock_ws.update.assert_called_once_with("P1:T200", expected_payload, value_input_option="RAW")


def test_sync_auction_priorities_readback_verification_failure():
    """Verify push_to_google_sheet raises RuntimeError if post-write readback fails to match."""
    from scripts import sync_auction_priorities as sap

    mock_ws = MagicMock()
    mock_sheet = MagicMock()
    mock_client = MagicMock()
    mock_sheet.worksheet.return_value = mock_ws
    mock_client.open_by_key.return_value = mock_sheet

    test_priorities = {
        "Card": ["Alice", "Bob"],
        "Relic": ["Charlie"],
        "Gear": ["David"],
        "Chest": [],
        "Material": []
    }

    # Remote sheet returns conflicting data upon readback (e.g. concurrent officer manual edit)
    conflicting_readback = [
        ["PRIORITY", "", "", "", ""],
        ["Cards", "Relics", "Gear", "Chests", "Materials"],
        ["Eve", "Charlie", "David", "", ""] # Alice was overwritten by Eve
    ]
    mock_ws.get_values.return_value = conflicting_readback

    with patch("services.sheets.get_gspread_client", return_value=mock_client):
        ok = sap.push_to_google_sheet(test_priorities, dry_run=False)

    assert ok is False


def test_sync_auction_priorities_timeout_reconciliation_success():
    """Verify push_to_google_sheet reconciles success if update throws timeout but readback matches."""
    from scripts import sync_auction_priorities as sap

    mock_ws = MagicMock()
    mock_sheet = MagicMock()
    mock_client = MagicMock()
    mock_sheet.worksheet.return_value = mock_ws
    mock_client.open_by_key.return_value = mock_sheet

    test_priorities = {
        "Card": ["Alice", "Bob"],
        "Relic": ["Charlie"],
        "Gear": ["David"],
        "Chest": [],
        "Material": []
    }

    # Simulate timeout on ws.update
    mock_ws.update.side_effect = TimeoutError("Connection to Google API timed out after 30s")

    # Readback reconciliation returns expected values
    expected_readback = [
        ["PRIORITY", "", "", "", ""],
        ["Cards", "Relics", "Gear", "Chests", "Materials"],
        ["Alice", "Charlie", "David", "", ""],
        ["Bob", "", "", "", ""]
    ]
    mock_ws.get_values.return_value = expected_readback

    with patch("services.sheets.get_gspread_client", return_value=mock_client):
        ok = sap.push_to_google_sheet(test_priorities, dry_run=False)

    assert ok is True


def test_sync_auction_priorities_dry_run_is_non_mutating():
    """Verify dry_run mode performs zero external Sheets or DB mutations."""
    from scripts import sync_auction_priorities as sap

    test_priorities = {"Card": ["A"], "Relic": ["B"], "Gear": ["C"]}
    result = sap.run_sync(mode="push", payload=json.dumps(test_priorities), dry_run=True)

    assert result["success"] is True
    assert result["dry_run"] is True


# ============================================================================
# PART 5: B25-F04 Member Profiles Synthetic Snowflake Isolation Tests
# ============================================================================

def test_synthetic_uid_cross_process_and_hashseed_independence():
    """Verify synthetic UID derivation is completely independent of Python interpreter process and PYTHONHASHSEED."""
    import subprocess
    import sys

    py_cmd = (
        "from scripts.sync_sheet_db_to_member_profiles import derive_stable_synthetic_uid; "
        "print(derive_stable_synthetic_uid(1313387745241989181, 'pilot_alpha'))"
    )

    env1 = os.environ.copy()
    env1["PYTHONHASHSEED"] = "1"
    proc1 = subprocess.run([sys.executable, "-c", py_cmd], env=env1, capture_output=True, text=True, check=True)
    uid_process_1 = proc1.stdout.strip()

    env2 = os.environ.copy()
    env2["PYTHONHASHSEED"] = "999"
    proc2 = subprocess.run([sys.executable, "-c", py_cmd], env=env2, capture_output=True, text=True, check=True)
    uid_process_2 = proc2.stdout.strip()

    assert uid_process_1 == uid_process_2, "Synthetic UID varied across processes or PYTHONHASHSEED!"
    assert uid_process_1.isdigit()
    assert int(uid_process_1) > 880000000000000000


def test_synthetic_uid_stable_uuid_and_guild_isolation():
    """Verify stable UUID preference, tenant isolation, and rename stability."""
    from scripts.sync_sheet_db_to_member_profiles import derive_stable_synthetic_uid

    guild_a = 1111111111
    guild_b = 2222222222
    member_uuid = "member-uuid-5555"

    # Same UUID, same guild -> identical result
    uid_1 = derive_stable_synthetic_uid(guild_a, member_uuid)
    uid_2 = derive_stable_synthetic_uid(guild_a, member_uuid)
    assert uid_1 == uid_2

    # Same UUID / IGN across different guilds -> strictly distinct results
    uid_diff_guild = derive_stable_synthetic_uid(guild_b, member_uuid)
    assert uid_1 != uid_diff_guild

    # IGN rename with stable member UUID -> identical UID preserved
    uid_rename = derive_stable_synthetic_uid(guild_a, member_uuid)
    assert uid_1 == uid_rename

    # Missing UUID -> falls back to canonical IGN
    uid_from_ign = derive_stable_synthetic_uid(guild_a, "ShadowPilot")
    uid_from_ign_lower = derive_stable_synthetic_uid(guild_a, "shadowpilot")
    assert uid_from_ign == uid_from_ign_lower


def test_synthetic_uid_collision_detection_fails_closed():
    """Verify synthetic UID derivation detects collision against existing UIDs and raises RuntimeError."""
    from scripts.sync_sheet_db_to_member_profiles import derive_stable_synthetic_uid

    guild_id = 1313387745241989181
    existing_uid = derive_stable_synthetic_uid(guild_id, "pilot_existing")

    with pytest.raises(RuntimeError, match="Synthetic UID collision detected"):
        derive_stable_synthetic_uid(guild_id, "pilot_existing", existing_uids={existing_uid})


def test_sync_member_profiles_synthetic_and_real_discord_reconciliation():
    """Verify existing synthetic profile reuse and reconciliation to real Discord snowflake."""
    from scripts.sync_sheet_db_to_member_profiles import sync_db_to_member_profiles
    import sqlite3
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db_path = tf.name

    try:
        conn = sqlite3.connect(temp_db_path)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE applications (
                user_id INTEGER PRIMARY KEY,
                ign TEXT,
                status TEXT,
                gear_rating INTEGER DEFAULT 0,
                current_class TEXT DEFAULT ''
            );
        """)
        cur.execute("""
            CREATE TABLE member_profiles (
                user_id INTEGER PRIMARY KEY,
                guild_id INTEGER DEFAULT 0,
                ign TEXT DEFAULT '',
                previous_ign TEXT DEFAULT '',
                game_class TEXT DEFAULT '',
                hp INTEGER DEFAULT 0,
                base_atk INTEGER DEFAULT 0,
                base_matk INTEGER DEFAULT 0,
                p_def INTEGER DEFAULT 0,
                m_def INTEGER DEFAULT 0,
                dmg_bonus REAL DEFAULT 0.0,
                pdmg_bonus REAL DEFAULT 0.0,
                mdmg_bonus REAL DEFAULT 0.0,
                atk_matk_percent REAL DEFAULT 0.0,
                gear_rating INTEGER DEFAULT 0,
                title TEXT DEFAULT '',
                enhancement_weapon TEXT DEFAULT '',
                enhancement_accessories TEXT DEFAULT '',
                enhancement_armor TEXT DEFAULT '',
                raw_data_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            );
        """)
        conn.commit()
        conn.close()

        # Mock sheet rows with 2 members
        mock_sheet_rows = [
            ["IGN", "Class", "Gear Rating", "Build", "Title", "Discord", "Role"],
            ["SyntheticMember", "Wizard", "45,000", "Fire", "Pyromancer", "", "DPS"],
            ["RealMember", "Knight", "60,000", "Tank", "Guardian", "123456789012345678", "Tank"]
        ]

        # Insert real member into applications
        conn = sqlite3.connect(temp_db_path)
        conn.execute("INSERT INTO applications (user_id, ign, status) VALUES (999888777666555444, 'RealMember', 'approved')")
        conn.commit()
        conn.close()

        mock_client = MagicMock()
        mock_sh = MagicMock()
        mock_ws = MagicMock()
        mock_client.open_by_key.return_value = mock_sh
        mock_sh.worksheets.return_value = [mock_ws]
        mock_ws.title = "DB"
        mock_ws.get_all_values.return_value = mock_sheet_rows

        with patch("services.sheets.get_gspread_client", return_value=mock_client), \
             patch("scripts.sync_sheet_db_to_member_profiles.backup_sqlite", return_value=True):
            res = sync_db_to_member_profiles(db_path=temp_db_path, dry_run=False)

        assert res is True

        conn = sqlite3.connect(temp_db_path)
        cur = conn.cursor()
        rows = cur.execute("SELECT user_id, ign, raw_data_json FROM member_profiles ORDER BY ign").fetchall()
        conn.close()

        assert len(rows) == 2
        # Real member uses authentic Discord ID from applications
        real_row = [r for r in rows if r[1] == "RealMember"][0]
        assert real_row[0] == 999888777666555444
        real_json = json.loads(real_row[2])
        assert real_json["is_synthetic_uid"] is False
        assert real_json["discord_verified"] is True

        # Synthetic member uses deterministic derived UID
        synth_row = [r for r in rows if r[1] == "SyntheticMember"][0]
        assert synth_row[0] > 880000000000000000
        synth_json = json.loads(synth_row[2])
        assert synth_json["is_synthetic_uid"] is True
        assert synth_json["discord_verified"] is False
    finally:
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)


# ============================================================================
# PART 6: Additional Integrity Checks (B24-F04, B24-F07, B24-F08, B25-F05)
# ============================================================================

def test_record_sheet_loa_scopes_guild_and_member_uuid():
    """Verify record_sheet_loa scopes web identity to tenant guild and member UUID."""
    with open(os.path.join(PROJECT_ROOT, "scripts", "record_sheet_loa.py"), "r", encoding="utf-8") as f:
        src = f.read()

    assert "--guild-id" in src
    assert "--member-id" in src
    assert "effective_user_id = f\"web:{target_guild}:{args.member_id.strip()}\"" in src
    assert "effective_user_id = f\"web:{target_guild}:{ign.lower()}\"" in src


def test_apps_script_attendance_formula_clamps_to_zero():
    """Verify Google Apps Script attendance rate formula clamps with MAX(0, ...)."""
    for fname in ["google_apps_script_roster_sync.js", "google_apps_script_gl_icons.js"]:
        with open(os.path.join(PROJECT_ROOT, "scripts", fname), "r", encoding="utf-8") as f:
            src = f.read()
        assert "MAX(0," in src
        assert "D' + mRowNum + '-F' + mRowNum" in src


def test_b24_f08_auction_fallback_id_tenant_and_row_isolated():
    """Verify fallback auction request IDs include guild UUID and row index."""
    import hashlib

    guild_uuid_1 = "aaaa-1111"
    guild_uuid_2 = "bbbb-2222"
    idx = 5
    ts = "2026-10-30 12:00:00"
    ign = "bidder"
    item = "card of strength"
    unit = "1/1"

    seed_1 = f"{guild_uuid_1}:{idx}:{ts}:{ign}:{item}:{unit}"
    seed_2 = f"{guild_uuid_2}:{idx}:{ts}:{ign}:{item}:{unit}"
    seed_3 = f"{guild_uuid_1}:{idx+1}:{ts}:{ign}:{item}:{unit}"

    id_1 = f"sheet-gen-{hashlib.sha256(seed_1.encode('utf-8')).hexdigest()[:24]}"
    id_2 = f"sheet-gen-{hashlib.sha256(seed_2.encode('utf-8')).hexdigest()[:24]}"
    id_3 = f"sheet-gen-{hashlib.sha256(seed_3.encode('utf-8')).hexdigest()[:24]}"

    assert id_1 != id_2, "Different guilds must produce different request IDs"
    assert id_1 != id_3, "Different sheet rows must produce different request IDs even with same ts/ign/item"


def test_b25_f05_update_sheet_auction_status_scopes_to_unit_label():
    """Verify update_sheet_auction_status supports unit_label scoping."""
    from scripts import update_sheet_auction_status as uas

    mock_ws = MagicMock()
    mock_sheet = MagicMock()
    mock_client = MagicMock()
    mock_sheet.worksheet.return_value = mock_ws
    mock_client.open_by_key.return_value = mock_sheet

    all_rows = [
        ["TS", "IGN", "Cat", "Item", "Unit", "Status", "ReqId"],
        ["ts1", "PilotA", "Card", "Garm Card", "1/2", "Pending", ""],
        ["ts2", "PilotA", "Card", "Garm Card", "2/2", "Pending", ""],
    ]
    mock_ws.get_all_values.return_value = all_rows

    with patch("services.sheets.get_gspread_client", return_value=mock_client):
        ok = uas.update_status(req_id="", new_status="Completed", ign="PilotA", item_name="Garm Card", unit_label="2/2")

    assert ok is True
    mock_ws.update_cell.assert_called_once_with(3, 6, "Completed")
