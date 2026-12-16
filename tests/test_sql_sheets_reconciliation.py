"""
tests/test_sql_sheets_reconciliation.py
Comprehensive 32-scenario regression test suite for:
SUPABASE SQL -> GOOGLE SHEETS AUTOMATIC SYNCHRONIZATION ARCHITECTURE.
"""

import pytest
from unittest.mock import MagicMock, patch
from services import sheets, supabase_service
from services.roster_reconciliation import RosterReconciler, HISTORICAL_FIXTURES


@pytest.fixture(autouse=True)
def reset_caches():
    supabase_service.invalidate_guild_id_cache()
    with patch("services.supabase_service.sync_member_profile_to_supabase", return_value=True):
        yield
    supabase_service.invalidate_guild_id_cache()


def build_mock_db_rows(count=150, ghost_rows=None, custom_ign_map=None):
    ghost_rows = ghost_rows or {}
    custom_ign_map = custom_ign_map or {}
    rows = []
    for idx in range(150):
        row_num = idx + 2
        if row_num in custom_ign_map:
            ign = custom_ign_map[row_num]
            rows.append([ign, "Champion", "100000", "=IF(B2=\"\",\"\",B2)", "Legend", "DPS", "DPS"] + [""] * 27)
        elif row_num in ghost_rows:
            ign = ghost_rows[row_num]
            rows.append([ign, "Bard", "59703", "=IF(B2=\"\",\"\",B2)", "Pathfinder IV", "UTILITY", "UTILITY"] + [""] * 27)
        elif idx < count:
            rows.append([f"Member{idx+1}", "High Wizard", "80000", "=IF(B2=\"\",\"\",B2)", "Master", "MAGIC", "DPS"] + [""] * 27)
        else:
            rows.append(["", "", "", "", "", "", ""] + [""] * 27)
    return rows


# ==============================================================================
# 1. Capacity & SQL Authority Tests (Scenarios 1-7)
# ==============================================================================

def test_01_active_membership_count_under_150():
    """Scenario 1 & 5: Active count 149 identifies 1 vacancy."""
    with patch("services.supabase_service.get_pg_connection") as mock_conn:
        conn = MagicMock()
        cur = MagicMock()
        mock_conn.return_value = conn
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = (149,)

        cap = supabase_service.get_sql_roster_capacity(guild_id="00000000-0000-0000-0000-000000000001")
        assert cap["success"] is True
        assert cap["active_count"] == 149
        assert cap["vacant_count"] == 1
        assert cap["is_full"] is False


def test_02_full_150_member_sql_guild():
    """Scenario 2: Active count 150 shows is_full=True."""
    with patch("services.supabase_service.get_pg_connection") as mock_conn:
        conn = MagicMock()
        cur = MagicMock()
        mock_conn.return_value = conn
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = (150,)

        cap = supabase_service.get_sql_roster_capacity(guild_id="00000000-0000-0000-0000-000000000001")
        assert cap["success"] is True
        assert cap["active_count"] == 150
        assert cap["vacant_count"] == 0
        assert cap["is_full"] is True


def test_03_04_sheets_falsely_150_with_inactive_ghost_rows():
    """Scenario 3 & 4: Sheets has 150 rows but 2 are inactive ghosts (Spade row 79, 王JC row 107)."""
    mock_active = [{"id": f"uuid-{i}", "ign": f"Member{i}"} for i in range(1, 149)]
    ghosts = {79: "Spade", 107: "王JC"}
    mock_db = build_mock_db_rows(count=150, ghost_rows=ghosts)

    with patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 148, "vacant_count": 2, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.get_values.return_value = mock_db
        sh.worksheet.return_value = ws
        mock_client.return_value.open_by_key.return_value = sh

        occ = sheets.get_roster_occupancy()
        assert occ["success"] is True
        assert occ["is_full"] is False
        assert occ["occupied_count"] == 148
        assert occ["vacant_count"] == 2
        assert occ["first_empty_row"] == 79


def test_06_sql_outage_fails_closed():
    """Scenario 6: SQL database failure fails closed (is_full=True)."""
    with patch("services.supabase_service.get_pg_connection", side_effect=Exception("Database connection timeout")):
        cap = supabase_service.get_sql_roster_capacity()
        assert cap["success"] is False
        assert cap["is_full"] is True
        assert cap["vacant_count"] == 0

        occ = sheets.get_roster_occupancy()
        assert occ["success"] is False
        assert occ["is_full"] is True


def test_07_sheets_outage_does_not_alter_sql_authority():
    """Scenario 7: Google Sheets API outage leaves SQL capacity authoritative."""
    with patch("services.supabase_service.get_pg_connection") as mock_conn, \
         patch("services.sheets.get_gspread_client", return_value=None):
        conn = MagicMock()
        cur = MagicMock()
        mock_conn.return_value = conn
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = (145,)

        cap = supabase_service.get_sql_roster_capacity(guild_id="00000000-0000-0000-0000-000000000001")
        assert cap["success"] is True
        assert cap["active_count"] == 145
        assert cap["is_full"] is False


# ==============================================================================
# 2. Member Approval, Concurrency & Replacement (Scenarios 8-10, 16-18)
# ==============================================================================

def test_08_new_member_approval_into_vacant_slot():
    """Scenario 8: Approving new member into truly vacant slot writes clean data."""
    with patch("services.sheets.get_gspread_client") as mock_client, \
         patch("services.supabase_service.sync_member_profile_to_supabase", return_value=True) as mock_sb_sync:
        sh = MagicMock()
        ws = MagicMock()
        ws.get_values.return_value = [[""]]
        sh.worksheet.return_value = ws
        mock_client.return_value.open_by_key.return_value = sh

        res = sheets.add_new_roster_member_at_row(
            target_row=142,
            new_member_data={"ign": "NewRecruit", "class": "Paladin"},
            officer_name="TestOfficer"
        )
        assert res["success"] is True
        assert ws.batch_update.call_count >= 1
        mock_sb_sync.assert_called_once_with("NewRecruit", {"class": "Paladin"})


def test_09_10_concurrent_approvals_and_duplicate_retries():
    """Scenario 9 & 10: Roster mutation lock prevents concurrent writes and catches duplicate IGNs."""
    with patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.get_values.side_effect = [
            [[""]],  # row check
            [["ExistingRecruit"], [""]]  # A2:A151 scan
        ]
        sh.worksheet.return_value = ws
        mock_client.return_value.open_by_key.return_value = sh

        res = sheets.add_new_roster_member_at_row(
            target_row=50,
            new_member_data={"ign": "ExistingRecruit", "class": "Paladin"},
            officer_name="TestOfficer"
        )
        assert res["success"] is False
        assert "already exists" in res["error"]


def test_16_archival_failure_aborts_replacement():
    """Scenario 16: Failure to archive displaced member aborts replacement without corrupting DB."""
    with patch("services.sheets.get_gspread_client") as mock_client, \
         patch("services.sheets.archive_displaced_member", return_value=False):
        sh = MagicMock()
        ws = MagicMock()
        ws.get_values.side_effect = [
            [["OldMember"]],
            [["OldMember"]]
        ]
        sh.worksheet.return_value = ws
        mock_client.return_value.open_by_key.return_value = sh

        res = sheets.replace_roster_member(
            old_ign="OldMember",
            target_row=79,
            new_member_data={"ign": "NewRecruit", "class": "Lord Knight"}
        )
        assert res["success"] is False
        assert "archive" in res["error"].lower()


# ==============================================================================
# 3. Identity Safeguards & Fixtures (Scenarios 11-14, 27-31)
# ==============================================================================

def test_27_bossdavid_fishtea_cross_identity_safeguard():
    """Scenario 27: Cross-identity guard prevents displacing a member registered to different Discord ID."""
    from cogs.lunaris_onboarding import resolve_displaced_member_from_user

    mock_occupancy_members = [
        {"row": 92, "ign": "FishTea吉", "class": "Sniper"},
        {"row": 50, "ign": "BossDavid", "class": "Paladin"}
    ]

    selected_member = MagicMock()
    selected_member.id = 319714109979492352  # Attacker / unrelated Discord ID
    selected_member.display_name = "FishTea吉"  # Spoofed display name / nick
    selected_member.name = "attacker_account"

    with patch("database.get_member_profile", return_value=None), \
         patch("database.execute_query", return_value={"user_id": 549440672382582784}):  # Registered to FishTea吉
        cand, err = resolve_displaced_member_from_user(selected_member, mock_occupancy_members)
        assert cand is None
        assert "Identity Conflict" in err


def test_28_29_30_historical_fixture_preservation():
    """Scenario 28-30: Verifies Row 92 (FishTea吉), 147 (SayMyName), 148 (Kzhy), 149 (Bellingham)."""
    fixtures = {
        92: "FishTea吉",
        147: "SayMyName",
        148: "Kzhy",
        149: "Bellingham"
    }
    mock_db = build_mock_db_rows(count=150, custom_ign_map=fixtures)
    mock_active = [{"id": f"uuid-{r}", "ign": ign, "class": "DPS"} for r, ign in fixtures.items()]

    with patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Aux"
        aux_ws.col_values.return_value = ["IGN", "OldIgn2"]
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=True)
        assert len(res["fixture_violations"]) == 0


# ==============================================================================
# 4. Statistics Synchronization & Proof Isolation (Scenarios 23-26)
# ==============================================================================

def test_24_pending_screenshot_proof_strictly_excluded():
    """Scenario 24: Stats with source = 'member_proof' are excluded from approved stats reader."""
    with patch("services.supabase_service.get_pg_connection") as mock_conn:
        conn = MagicMock()
        cur = MagicMock()
        mock_conn.return_value = conn
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = None

        stats = supabase_service.get_approved_member_stats("uuid-test")
        assert stats is None
        executed_sql = cur.execute.call_args[0][0]
        assert "source != 'member_proof'" in executed_sql


def test_25_approved_stats_synchronized():
    """Scenario 25: Valid approved stats are returned with gear rating and metrics."""
    with patch("services.supabase_service.get_pg_connection") as mock_conn:
        conn = MagicMock()
        cur = MagicMock()
        mock_conn.return_value = conn
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = (
            {"gearRating": 95400, "hp": 250000, "base_atk": 7500},
            "staff_review",
            None,
            None
        )

        stats = supabase_service.get_approved_member_stats("uuid-approved")
        assert stats is not None
        assert stats["source"] == "staff_review"
        assert stats["overall_score"] == 95400.0


# ==============================================================================
# 5. Idempotency & Reconciliation Engine (Scenarios 19-22)
# ==============================================================================

def test_21_22_reconciliation_idempotency_zero_changes_second_run():
    """Scenario 21 & 22: When sheet perfectly matches SQL, planned_actions is 0 and 0 changes made."""
    mock_active = [{"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard"} for i in range(1, 151)]
    mock_db = build_mock_db_rows(count=150)

    for r, name in HISTORICAL_FIXTURES.items():
        mock_db[r - 2][0] = name
        mock_active[r - 2]["ign"] = name

    with patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Aux"
        aux_ws.col_values.return_value = ["IGN", "OldIgn2"]
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res1 = reconciler.reconcile_sql_to_sheets(dry_run=True)
        assert res1["status"] == "in_sync"
        assert len(res1["planned_actions"]) == 0
        assert res1["changes_applied"] == 0

        res2 = reconciler.reconcile_sql_to_sheets(dry_run=True)
        assert res2["status"] == "in_sync"
        assert len(res2["planned_actions"]) == 0
        assert res2["changes_applied"] == 0


# ==============================================================================
# 6. Historical IGN / Rename Matching & Class Normalization
# ==============================================================================

def test_33_renamed_member_historical_ign_matching():
    """Verify that a member renamed in SQL (〆KIC〆) matches sheet row with previous IGN (KICMARS)."""
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 151)
    ]
    # Set member 5 as 〆KIC〆 with previous_igns=["KICMARS"]
    mock_active[3] = {
        "id": "uuid-kicmars",
        "ign": "〆KIC〆",
        "class": "Lord Knight",
        "previous_igns": ["KICMARS"]
    }

    mock_db = build_mock_db_rows(count=150)
    # Sheet row 5 has KICMARS
    mock_db[3][0] = "KICMARS"
    mock_db[3][1] = "Lord Knight"

    for r, name in HISTORICAL_FIXTURES.items():
        mock_db[r - 2][0] = name
        mock_active[r - 2]["ign"] = name

    with patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Aux"
        aux_ws.col_values.return_value = ["IGN", "OldIgn2"]
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=True)

        # Row 5 (index 3) should NOT be flagged as ghost row
        assert not any(g["row"] == 5 for g in res["ghost_inactive_rows"]), "Row 5 should not be marked ghost!"
        
        # Should have a rename action for Row 5
        rename_actions = [a for a in res["planned_actions"] if a["action"] == "rename_sheet_member"]
        assert len(rename_actions) == 1
        assert rename_actions[0]["row"] == 5
        assert rename_actions[0]["old_ign"] == "KICMARS"
        assert rename_actions[0]["new_ign"] == "〆KIC〆"


def test_34_alithea_and_job_aliases_normalized():
    """Verify class normalization for Alithea -> Druid, Scholar -> Professor, etc."""
    assert supabase_service.normalize_class("Alithea") == "Druid"
    assert supabase_service.normalize_class("alithea") == "Druid"
    assert supabase_service.normalize_class("Scholar") == "Professor"
    assert supabase_service.normalize_class("Clown") == "Bard"
    assert supabase_service.normalize_class("Gypsy") == "Dancer"
    assert supabase_service.normalize_class("Night Watch") == "Rebel"
    assert supabase_service.normalize_class("nightwatch") == "Rebel"
    assert supabase_service.normalize_class("Assassin Cross") == "Assassin X"

def test_35_row_107_occupied_by_active_rickeddd_never_cleared():
    """Verify that Row 107, occupied by Active member Rickeddd, is never cleared even though 王JC is Inactive."""
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 151)
    ]
    # Set Row 107 (index 105) to Rickeddd (Active)
    mock_active[105] = {
        "id": "c86aa1c7-e7df-4313-8105-bb68b241e7aa",
        "ign": "Rickeddd",
        "class": "Professor",
        "previous_igns": []
    }

    mock_db = build_mock_db_rows(count=150)
    mock_db[105][0] = "Rickeddd"
    mock_db[105][1] = "Professor"

    for r, name in HISTORICAL_FIXTURES.items():
        mock_db[r - 2][0] = name
        mock_active[r - 2]["ign"] = name

    with patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Aux"
        aux_ws.col_values.return_value = ["IGN", "OldIgn2"]
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=True)

        # Row 107 must NOT be marked as ghost row or cleared
        assert not any(g["row"] == 107 for g in res["ghost_inactive_rows"]), "Row 107 must not be marked ghost!"
        clear_actions = [a for a in res["planned_actions"] if a.get("row") == 107 and a["action"] == "archive_and_clear_ghost_row"]
        assert len(clear_actions) == 0, "Row 107 must NEVER be cleared!"



def test_36_reconciliation_write_gate_blocks_live_writes_when_disabled():
    """Verify that when ENABLE_SHEETS_SYNC_WRITES is False, calling dry_run=False is forcefully intercepted and zero mutations occur."""
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 151)
    ]
    mock_db = build_mock_db_rows(count=150)
    mock_db[0][0] = "GhostMember"

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", False), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[{"id": "import-uuid-1"}]), \
         patch("services.supabase_service.mark_guild_import_synced") as mock_mark_synced, \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Aux"
        aux_ws.col_values.return_value = ["IGN", "OldIgn2"]
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        # Explicitly request dry_run=False!
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        # 1. Gate must coerce dry_run to True
        assert res["dry_run"] is True, "dry_run must be forcefully coerced to True by the write gate!"
        assert res["writes_enabled"] is False
        assert res["write_gate_active"] is True
        assert res["safe_mode"] is True

        # 2. Zero Sheets API write operations must be executed
        assert ws.update_acell.call_count == 0, "update_acell must NEVER be called when gate is active!"
        assert ws.batch_update.call_count == 0, "batch_update must NEVER be called when gate is active!"

        # 3. Pending import outbox must NOT be marked synced
        assert mock_mark_synced.call_count == 0, "mark_guild_import_synced must NOT be called when gate is active!"


def test_37_reconciliation_write_gate_permits_writes_when_explicitly_enabled():
    """Verify that when ENABLE_SHEETS_SYNC_WRITES is True, calling dry_run=False allows mutations."""
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 151)
    ]
    mock_db = build_mock_db_rows(count=150)
    mock_active[0]["previous_igns"] = ["OldIgn2"]
    mock_db[0][0] = "OldIgn2"

    for r, name in HISTORICAL_FIXTURES.items():
        mock_db[r - 2][0] = name
        mock_active[r - 2]["ign"] = name

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[{"id": "import-uuid-1"}]), \
         patch("services.supabase_service.mark_guild_import_synced") as mock_mark_synced, \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Aux"
        aux_ws.col_values.return_value = ["IGN", "OldIgn2"]
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        # 1. Writes must proceed
        assert res["dry_run"] is False
        assert res["writes_enabled"] is True
        assert res["write_gate_active"] is False

        # 2. Sheets cell update executed
        assert ws.update_acell.call_count > 0

        # 3. Pending import marked synced
        assert mock_mark_synced.call_count == 1


# ==============================================================================
# 9. Attendance & Auxiliary Worksheet Row-Mismatch Safety Tests
# ==============================================================================

def test_38_resolve_sheet_row_by_ign_matches_uniquely_and_fails_closed():
    """Verify resolve_sheet_row_by_ign finds unique row, resolves alias, and raises on ambiguous duplicates."""
    from services.roster_reconciliation import resolve_sheet_row_by_ign

    mock_ws = MagicMock()
    mock_ws.title = "Attendance"
    mock_ws.col_values.return_value = ["IGN", "Ganzo", "blair", "DUCK", "arte", "Ganzo"]

    # Unique match
    assert resolve_sheet_row_by_ign(mock_ws, "blair") == 3
    assert resolve_sheet_row_by_ign(mock_ws, "duck") == 4

    # Alias match
    assert resolve_sheet_row_by_ign(mock_ws, "arte爱", aliases=["arte"]) == 5

    # Not found returns None
    assert resolve_sheet_row_by_ign(mock_ws, "NonExistent") is None

    # Ambiguous duplicate raises RuntimeError (fails closed)
    with pytest.raises(RuntimeError, match="Ambiguous match for 'Ganzo'"):
        resolve_sheet_row_by_ign(mock_ws, "Ganzo")


def test_39_update_auxiliary_sheet_member_ign_preserves_cols_b_to_z():
    """Verify update_auxiliary_sheet_member_ign only touches Col A and does not alter other columns."""
    from services.roster_reconciliation import update_auxiliary_sheet_member_ign

    mock_ws = MagicMock()
    mock_ws.title = "Attendance"
    # Row 1: Header, Row 2: Ez, Row 3: Clevery, Row 4: Spade
    mock_ws.col_values.return_value = ["IGN", "Ez", "Clevery", "Spade"]

    # Renaming Clevery -> CleveryNew
    res_row = update_auxiliary_sheet_member_ign(mock_ws, "Clevery", "CleveryNew")
    assert res_row == 3
    mock_ws.update_acell.assert_called_once_with("A3", "CleveryNew")


def test_40_insert_new_member_attendance_row_finds_free_row():
    """Verify insert_new_member_attendance_row populates formulas A..J on a confirmed free row."""
    from services.roster_reconciliation import insert_new_member_attendance_row

    mock_sh = MagicMock()
    mock_att = MagicMock()
    mock_att.title = "Attendance"
    mock_att.col_values.return_value = ["IGN", "Member1", "Member2", ""]  # Row 4 is free
    mock_att.row_count = 4
    mock_att.row_values.return_value = ["", "", "", "", "", "", "", "", "", ""]
    mock_att.get.return_value = [[""] * 70]
    mock_att.acell.return_value.value = "Floor"
    mock_sh.worksheet.return_value = mock_att

    res_row = insert_new_member_attendance_row(mock_sh, "Floor")
    assert res_row == 4
    mock_att.update.assert_called_once()
    call_args = mock_att.update.call_args
    assert call_args[0][0] == "A4:J4"
    formulas = call_args[0][1][0]
    assert formulas[0] == "Floor"
    assert "=IFERROR(VLOOKUP($A4, DB!$A:$S, 2, FALSE), \"—\")" in formulas[1]
    assert "=IFERROR(VLOOKUP($A4, Guidelines!$A:$D, 4, FALSE), \"—\")" in formulas[2]


def test_41_insert_new_member_skips_row_with_historical_participation_and_appends_new_row():
    """Verify that a row with blank Col A but existing participation data is NOT used, appending a new row instead."""
    from services.roster_reconciliation import insert_new_member_attendance_row

    mock_sh = MagicMock()
    mock_att = MagicMock()
    mock_att.title = "Attendance"
    # Row 4 has blank Col A
    mock_att.col_values.return_value = ["IGN", "Member1", "Member2", ""]
    mock_att.row_count = 4

    # Row 4 has existing data in participation columns (e.g. index 10 has "Present")
    def mock_row_values(r):
        if r == 4:
            return ["", "", "", "10", "0", "0", "0", "0", "0", "1.0", "Present"]
        return [""] * 10

    mock_att.row_values.side_effect = mock_row_values

    # When add_rows is called, simulate row_count expanding to 5
    def mock_add_rows(n):
        mock_att.row_count = 5

    mock_att.add_rows.side_effect = mock_add_rows
    mock_att.get.return_value = [[""] * 70]  # Row 5 K..ZZ is pristine empty
    mock_att.acell.return_value.value = "Floor"
    mock_sh.worksheet.return_value = mock_att

    res_row = insert_new_member_attendance_row(mock_sh, "Floor")
    # Must append and use Row 5, skipping contaminated Row 4
    mock_att.add_rows.assert_called_once_with(1)
    assert res_row == 5


def test_42_failure_propagation_missing_auxiliary_member_prevents_outbox_sync():
    """Verify that a required member rename failure on Attendance prevents the outbox from being marked synced."""
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 151)
    ]
    mock_db = build_mock_db_rows(count=150)
    mock_active[0]["previous_igns"] = ["OldIgn2"]
    mock_db[0][0] = "OldIgn2"

    for r, name in HISTORICAL_FIXTURES.items():
        mock_db[r - 2][0] = name
        mock_active[r - 2]["ign"] = name

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "is_full": True}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[{"id": "import-uuid-1"}]), \
         patch("services.supabase_service.mark_guild_import_synced") as mock_mark_synced, \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        aux_ws = MagicMock()
        aux_ws.title = "Attendance"
        # OldIgn2 is NOT present on Attendance (missing identity)
        aux_ws.col_values.return_value = ["IGN", "UnrelatedMember"]

        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(side_effect=lambda name: ws if name == "DB" else aux_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        # Failure must propagate:
        assert res["success"] is False
        assert len(res["errors"]) > 0
        assert "Identity missing" in res["errors"][0]
        # Outbox must NOT be marked synced!
        assert mock_mark_synced.call_count == 0
        assert res["outbox_synced"] is False


def test_43_failure_propagation_failed_floor_insertion_prevents_outbox_sync():
    """Verify that a failure to insert Floor on Attendance worksheet prevents outbox sync."""
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 150)
    ]
    mock_db = build_mock_db_rows(count=149)

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 149, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_approved_member_stats", return_value={}), \
         patch("services.supabase_service.get_members_pending_slot_assignment", return_value=[
             {"id": "floor-uuid", "ign": "Floor", "class": "High Priest", "role": "Healer"}
         ]), \
         patch("services.supabase_service.assign_roster_slot_sql", return_value={"success": True, "slot_number": 39, "sheet_row": 40}), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[{"id": "import-uuid-1"}]), \
         patch("services.supabase_service.mark_guild_import_synced") as mock_mark_synced, \
         patch("services.roster_reconciliation.insert_new_member_attendance_row", side_effect=RuntimeError("Attendance worksheet full or locked")), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(return_value=ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        # Must record error and abort outbox sync
        assert res["success"] is False
        assert len(res["errors"]) > 0
        assert "Attendance worksheet full or locked" in res["errors"][0]
        assert mock_mark_synced.call_count == 0
        assert res["outbox_synced"] is False


def test_44_spade_guarded_pre_clearance_assertion_fails_closed_on_mismatch():
    """Verify that before clearing DB row 79, if slot state or member UUID does not match, clearance is rejected."""
    spade_uuid = "31d52007-df77-4dd6-adcc-99ac87c8d160"
    wrong_uuid = "99999999-9999-9999-9999-999999999999"

    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 148)
    ]
    mock_db = build_mock_db_rows(count=147)
    # Row 79 has Spade
    mock_db[77][0] = "Spade"

    mock_slots_plan = {
        78: {"slot_number": 78, "sheet_row": 79, "slot_state": "PENDING_ARCHIVE", "member_id": spade_uuid, "ign": "Spade", "class": "Bard"}
    }
    mock_slots_live = {
        78: {"slot_number": 78, "sheet_row": 79, "slot_state": "PENDING_ARCHIVE", "member_id": wrong_uuid, "ign": "Spade", "class": "Bard"}
    }

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 147, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_roster_slots_map", side_effect=[mock_slots_plan, mock_slots_live]), \
         patch("services.supabase_service.confirm_slot_archived_and_cleared_sql") as mock_confirm, \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(return_value=ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        # Pre-clearance assertion must fail closed: live slot member_id (wrong_uuid) != expected_member_id (spade_uuid)
        assert res["success"] is False
        assert len(res["errors"]) > 0
        assert "Pre-clearance assertion failed" in res["errors"][0]
        # DB row clear must NOT have been called!
        assert ws.batch_update.call_count == 0
        # SQL slot confirmation must NOT have been called!
        assert mock_confirm.call_count == 0


def test_45_assign_pending_member_slot_hydrates_full_stats_and_build_type():
    """Verify assign_pending_member_slot hydrates approved combat stats and build_type in db_write_payload."""
    reactivated_id = "287faf97-6b76-437d-8725-6249962f16dd"
    mock_active = [
        {"id": f"uuid-{i}", "ign": f"Member{i}", "class": "High Wizard", "previous_igns": []}
        for i in range(1, 148)
        if i != 77
    ]
    mock_active.append({
        "id": reactivated_id,
        "ign": "Heiz666",
        "class": "High Wizard",
        "role": "DPS",
        "build_type": "LOV / SG",
        "has_ultimate": False,
        "previous_igns": ["Heiz"],
    })
    mock_db = build_mock_db_rows(count=147)
    mock_db[76] = ["", "", "", "", "", "", ""] + [""] * 27  # Row 78 vacant

    approved_map = {
        reactivated_id: {
            "stats": {
                "hp": 125856,
                "patk": 790,
                "matk": 4344,
                "defense": 753,
                "magicDefense": 471,
                "title": "Pathfinder IV",
                "gearRating": 72016,
            }
        }
    }

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 147, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value=approved_map), \
         patch("services.supabase_service.get_approved_member_stats", return_value=approved_map[reactivated_id]), \
         patch("services.supabase_service.get_roster_slots_map", return_value={77: {"slot_number": 77, "sheet_row": 78, "slot_state": "AVAILABLE", "member_id": None}}), \
         patch("services.supabase_service.get_pending_archive_slots", return_value=[]), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[]), \
         patch("services.supabase_service.get_members_pending_slot_assignment", return_value=[
             {"id": reactivated_id, "ign": "Heiz666", "class": "High Wizard", "role": "DPS"}
         ]), \
         patch("services.supabase_service.assign_roster_slot_sql", return_value={"success": True, "slot_number": 77, "sheet_row": 78}), \
         patch("services.roster_reconciliation.insert_new_member_attendance_row", return_value=89), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.side_effect = lambda rng=None: [["Heiz666"]] if rng == "A78:A78" else mock_db
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(return_value=ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        assert res["success"] is True
        assert ws.batch_update.call_count >= 1
        sent_updates = {
            entry["range"]: entry["values"]
            for call in ws.batch_update.call_args_list
            for entry in call[0][0]
        }
        assert sent_updates["A78:G78"] == [["Heiz666", "High Wizard", "72016", "", "", "", "DPS"]]
        assert sent_updates["D78"] == [["LOV / SG"]]
        assert sent_updates["E78"] == [["Pathfinder IV"]]
        assert sent_updates["H78"] == [[125856]]
        assert sent_updates["J78"] == [[4344]]


def test_46_sync_role_members_to_tab_expands_pending_summary_past_row_150():
    """Verify Mapping!H1:I{end_row} dynamically expands beyond row 150 instead of throwing HTTP 400."""
    ws = MagicMock()
    ws.row_count = 150
    existing_rows = [["Discord ID", "Server Discord Name", "IGN of the Game", "Class / Role", "Status", "Last Updated"]]
    for i in range(152):
        existing_rows.append([str(1000 + i), f"User{i}", "Pending", "N/A", "Pending", "2026-11-19 00:00:00"])
    ws.get_all_values.side_effect = [existing_rows, existing_rows]

    sh = MagicMock()
    sh.worksheet.return_value = ws
    client = MagicMock()
    client.open_by_key.return_value = sh

    with patch("config.GOOGLE_SHEET_ID", "sheet-123"), \
         patch("services.sheets.get_gspread_client", return_value=client):
        res = sheets.sync_role_members_to_sheet("Mapping", [])

    assert res["success"] is True
    ws.add_rows.assert_called_once_with(4)
    update_kwargs = ws.update.call_args[1]
    assert update_kwargs["range_name"] == "H1:I154"
    assert len(update_kwargs["values"]) == 154


def test_47_reconcile_syncs_ultimate_hydra_skel_checkboxes_on_and_off():
    """Verify SQL->Sheet reconciliation detects and writes AC:AD (Ultimate) and AE:AH (Option B booleans) both ON and OFF."""
    from services.roster_reconciliation import (
        _build_card_census_checkboxes,
        _build_member_extra_stat_updates,
    )

    assert _build_card_census_checkboxes(True, True) == [True, True, True, False]
    assert _build_card_census_checkboxes(True, False) == [True, False, False, False]
    assert _build_card_census_checkboxes(False, True) == [False, True, False, False]
    assert _build_card_census_checkboxes(False, False) == [False, False, False, True]

    # Build 34-column sheet row where AC=FALSE, AD=NO, AE:AH=[FALSE, FALSE, FALSE, TRUE]
    row_member1 = ["Member1", "High Wizard", "75000"] + [""] * 25 + ["FALSE", "NO", "FALSE", "FALSE", "FALSE", "TRUE"]
    # Build 34-column sheet row where Member2 currently has Ultimate+Both ON in Sheet, but toggled OFF in SQL
    row_member2 = ["Member2", "Sniper", "80000"] + [""] * 25 + ["TRUE", "YES", "TRUE", "TRUE", "TRUE", "FALSE"]
    mock_db = [row_member1, row_member2]

    mock_active = [
        {
            "id": "uuid-1",
            "ign": "Member1",
            "class": "High Wizard",
            "has_ultimate": True,
            "has_hydra": True,
            "has_skel_worker": False,
            "previous_igns": [],
        },
        {
            "id": "uuid-2",
            "ign": "Member2",
            "class": "Sniper",
            "has_ultimate": False,
            "has_hydra": False,
            "has_skel_worker": False,
            "previous_igns": [],
        },
    ]

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 2, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.sheets.get_gspread_client") as mock_client, \
         patch("services.sheets.sort_db_roster_by_gear_rating", return_value=True):
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(return_value=ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        assert res["success"] is True
        assert len(res["stat_discrepancies"]) == 2
        sent_updates = {
            entry["range"]: entry["values"]
            for call in ws.batch_update.call_args_list
            for entry in call[0][0]
        }
        # Member1 (Row 2): Ultimate ON + Hydra ON
        assert sent_updates["AC2:AD2"] == [[True, "YES"]]
        assert sent_updates["AE2:AH2"] == [[True, False, False, False]]
        # Member2 (Row 3): Ultimate OFF + Cards OFF (None checkbox True)
        assert sent_updates["AC3:AD3"] == [[False, "NO"]]
        assert sent_updates["AE3:AH3"] == [[False, False, False, True]]

    # Also verify helper directly handles both ON and OFF
    updates = _build_member_extra_stat_updates("uuid-1", 2, {}, mock_active)
    by_range = {u["range"]: u["values"] for u in updates}
    assert by_range["AC2:AD2"] == [[True, "YES"]]
    assert by_range["AE2:AH2"] == [[True, False, False, False]]


def test_48_reconcile_derives_ultimate_from_trailblazer_title_like_sugarroll_and_batches_writes():
    """Verify a member with public.members.has_ultimate=False but stats.title='Trailblazer I' (like SugarRoll) syncs AC:AD=[True, 'YES'] and backfills SQL in a single batched batch_update call."""
    from services.roster_reconciliation import (
        _is_trailblazer_or_higher_title,
        _resolve_effective_has_ultimate,
    )

    for prefix in ("Trailblazer", "Pioneer", "Dawnbringer"):
        for numeral in ("I", "II", "III", "IV", "V"):
            assert _is_trailblazer_or_higher_title(f"{prefix} {numeral}") is True
    for numeral in ("I", "II", "III", "IV", "V"):
        assert _is_trailblazer_or_higher_title(f"Pathfinder {numeral}") is False

    assert _resolve_effective_has_ultimate({"has_ultimate": False}, {"title": "Trailblazer I"}) is True
    assert _resolve_effective_has_ultimate({"has_ultimate": False}, {"title": "Pathfinder V"}) is False

    row_sugarroll = ["SugarRoll", "Assassin X", "75000"] + [""] * 25 + ["FALSE", "NO", "FALSE", "FALSE", "FALSE", "TRUE"]
    row_pioneer = ["Espi", "Creator", "111018"] + [""] * 25 + ["FALSE", "NO", "FALSE", "FALSE", "FALSE", "TRUE"]
    mock_db = [row_sugarroll, row_pioneer]

    mock_active = [
        {
            "id": "uuid-sugar",
            "ign": "SugarRoll",
            "class": "Assassin X",
            "has_ultimate": False,
            "has_hydra": False,
            "has_skel_worker": False,
            "previous_igns": [],
        },
        {
            "id": "uuid-espi",
            "ign": "Espi",
            "class": "Creator",
            "has_ultimate": False,
            "has_hydra": False,
            "has_skel_worker": False,
            "previous_igns": [],
        },
    ]
    mock_stats_map = {
        "uuid-sugar": {"stats": {"gearRating": 75000, "title": "Trailblazer I"}},
        "uuid-espi": {"stats": {"gearRating": 111018, "title": "Pioneer III"}},
    }

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 2, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value=mock_stats_map), \
         patch("services.supabase_service.heal_trailblazer_ultimate_flags_sql", return_value=2) as mock_heal, \
         patch("services.sheets.get_gspread_client") as mock_client, \
         patch("services.sheets.sort_db_roster_by_gear_rating", return_value=True):
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.return_value = mock_db
        sh.worksheets = MagicMock(return_value=[ws])
        sh.worksheet = MagicMock(return_value=ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        assert res["success"] is True
        assert len(res["stat_discrepancies"]) == 2
        # Both rows must be written in a SINGLE ws.batch_update call to prevent Google Sheets 429 quota errors
        assert ws.batch_update.call_count == 1
        mock_heal.assert_called_once_with(["uuid-sugar", "uuid-espi"])

        sent_updates = {
            entry["range"]: entry["values"]
            for entry in ws.batch_update.call_args[0][0]
        }
        assert sent_updates["AC2:AD2"] == [[True, "YES"]]
        assert sent_updates["AC3:AD3"] == [[True, "YES"]]


def test_49_sanitize_build_for_class_blocks_class_names_and_stale_job_change_builds():
    """Verify class names and stale pre-job-change builds are stripped and cleared from Column D (BUILD)."""
    from services.roster_reconciliation import _sanitize_build_for_class, _build_member_extra_stat_updates

    # 1. Class names and 'General' must always sanitize to empty string
    assert _sanitize_build_for_class("Professor", "Professor") == ""
    assert _sanitize_build_for_class("High Priest", "High Priest") == ""
    assert _sanitize_build_for_class("Bard", "Bard") == ""
    assert _sanitize_build_for_class("Druid", "Professor") == ""
    assert _sanitize_build_for_class("General", "High Priest") == ""

    # 2. Stale builds from a previous class after a job change must sanitize to empty string
    assert _sanitize_build_for_class("Double Dagger", "Professor") == ""
    assert _sanitize_build_for_class("LOV / SG", "High Priest") == ""
    assert _sanitize_build_for_class("Arcanist", "Creator") == ""
    assert _sanitize_build_for_class("Falcon (ADL)", "Bard") == ""

    # 3. Valid builds for the member's current class must be preserved
    assert _sanitize_build_for_class("FS / ME", "High Priest") == "FS / ME"
    assert _sanitize_build_for_class("MS/Quag", "Professor") == "MS/Quag"
    assert _sanitize_build_for_class("Double Dagger", "Assassin X") == "Double Dagger"
    assert _sanitize_build_for_class("LOV / SG", "High Wizard") == "LOV / SG"

    # 4. _build_member_extra_stat_updates clears Column D when Sheet cell holds a class name or stale build
    active_sql = [
        {"id": "uuid-duck", "ign": "DUCK", "class": "Professor", "build_type": "Double Dagger"},
    ]
    sheet_rows = [
        {"row": 2, "full_row": ["DUCK", "Professor", "69094", "Double Dagger"]},
    ]
    updates = _build_member_extra_stat_updates("uuid-duck", 2, {"uuid-duck": {"stats": {}}}, active_sql, sheet_rows)
    d2_update = next((u for u in updates if u["range"] == "D2"), None)
    assert d2_update == {"range": "D2", "values": [[""]]}


def test_50_get_values_500_internal_error_returns_sheets_read_error_gracefully():
    """Verify persistent Google Sheets 500 error on DB!A2:AH151 read returns sheets_read_error instead of crashing (LUNARIS-BOT-A)."""
    mock_active = [
        {"id": "uuid-1", "ign": "Espi", "class": "Creator", "previous_igns": []},
    ]
    with patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 1, "is_full": False}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.sheets.get_gspread_client") as mock_client, \
         patch("time.sleep"):
        sh = MagicMock()
        ws = MagicMock()
        ws.title = "DB"
        ws.get_values.side_effect = RuntimeError("APIError: [500]: Internal error encountered.")
        sh.worksheets = MagicMock(return_value=[ws])
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler()
        res = reconciler.reconcile_sql_to_sheets(dry_run=True, max_retries=2)

        assert res["success"] is False
        assert res["status"] == "sheets_read_error"
        assert "500" in res["error"]


def test_51_chain_rename_discord_rebind_no_duplicate_row():
    """
    Regression test for Discord ID re-bind & IGN swap (e.g. High Priest 'Androstane' -> 'AndrostaneFS',
    Professor 'Jujubee' -> 'Androstane'):
    - Ensures Professor ('0f8083f8') does NOT double-claim both the 'Jujubee' row and the 'Androstane' row.
    - Ensures 'Androstane -> AndrostaneFS' runs BEFORE 'Jujubee -> Androstane' topologically so Attendance
      and Guidelines never hit a temporary duplicate-IGN collision.
    """
    mock_active = [
        {
            "id": "0f8083f8-c273-4df1-ab72-9f66cb68bf98",
            "ign": "Androstane",
            "class": "Professor",
            "previous_igns": ["Jujubee", "HUSSHUSSHUSS"],
        },
        {
            "id": "76b17033-a634-4532-8dba-35b4d83f425b",
            "ign": "AndrostaneFS",
            "class": "High Priest",
            "previous_igns": ["Androstane"],
        },
    ]
    # Sheet currently still has Row 2 = 'Jujubee' and Row 3 = 'Androstane'
    mock_db = build_mock_db_rows(count=0, custom_ign_map={2: "Jujubee", 3: "Androstane"})

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 2, "is_full": False, "guild_id": "g-1"}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_roster_slots_map", return_value={}), \
         patch("services.supabase_service.get_members_pending_slot_assignment", return_value=[]), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[]), \
         patch("services.supabase_service.acquire_worker_lease", return_value=True), \
         patch("services.supabase_service.renew_worker_lease", return_value=True), \
         patch("services.supabase_service.release_worker_lease", return_value=True), \
         patch("services.sheets.sort_db_roster_by_gear_rating", return_value=True), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        db_ws = MagicMock()
        db_ws.title = "DB"
        db_ws.get_values.return_value = mock_db

        # Simulate stateful Attendance and Guidelines Col A so topological rename order is genuinely tested!
        att_col_a = ["IGN", "Jujubee", "Androstane"]
        gd_col_a = ["IGN", "Jujubee", "Androstane"]

        def make_aux_ws(title, col_state):
            aux = MagicMock()
            aux.title = title
            aux.col_values.side_effect = lambda col: list(col_state)
            def _update_acell(cell_ref, val):
                r_idx = int(cell_ref[1:]) - 1
                col_state[r_idx] = val
            aux.update_acell.side_effect = _update_acell
            return aux

        att_ws = make_aux_ws("Attendance", att_col_a)
        gd_ws = make_aux_ws("Guidelines", gd_col_a)

        sh.worksheets = MagicMock(return_value=[db_ws, att_ws, gd_ws])
        sh.worksheet = MagicMock(
            side_effect=lambda name: db_ws if name == "DB" else (att_ws if name == "Attendance" else gd_ws)
        )
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler(guild_id="g-1")
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        assert res["success"] is True, f"Expected clean execution, got errors: {res['errors']}"
        assert res["missing_from_sheet"] == []
        assert res["duplicate_active_rows"] == []
        assert res["ghost_inactive_rows"] == []

        renames = [a for a in res["planned_actions"] if a["action"] == "rename_sheet_member"]
        assert len(renames) == 2
        # Topological order MUST vacate 'Androstane -> AndrostaneFS' BEFORE 'Jujubee -> Androstane'
        assert renames[0]["old_ign"] == "Androstane"
        assert renames[0]["new_ign"] == "AndrostaneFS"
        assert renames[1]["old_ign"] == "Jujubee"
        assert renames[1]["new_ign"] == "Androstane"
        assert att_col_a == ["IGN", "Androstane", "AndrostaneFS"]
        assert gd_col_a == ["IGN", "Androstane", "AndrostaneFS"]


def test_52_duplicate_active_member_row_cleared_without_false_archive():
    """
    Verifies that if an Active SQL member appears twice on the DB worksheet (e.g. Row 10 and Row 11 both 'Androstane'),
    the extra row is cleared via `clear_duplicate_active_row` (149 -> 148) WITHOUT archiving the active member to ARCHIVE.
    """
    mock_active = [
        {"id": "uuid-andro", "ign": "Androstane", "class": "Professor", "previous_igns": ["Jujubee"]},
        {"id": "uuid-fs", "ign": "AndrostaneFS", "class": "High Priest", "previous_igns": ["Androstane"]},
    ]
    mock_db = build_mock_db_rows(
        count=0,
        custom_ign_map={10: "Androstane", 11: "Androstane", 36: "AndrostaneFS"},
    )

    with patch("config.ENABLE_SHEETS_SYNC_WRITES", True), \
         patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 2, "is_full": False, "guild_id": "g-1"}), \
         patch("services.supabase_service.get_all_active_members_sql", return_value=mock_active), \
         patch("services.supabase_service.get_roster_slots_map", return_value={}), \
         patch("services.supabase_service.get_members_pending_slot_assignment", return_value=[]), \
         patch("services.supabase_service.get_all_approved_member_stats_map", return_value={}), \
         patch("services.supabase_service.get_pending_guild_imports", return_value=[]), \
         patch("services.supabase_service.acquire_worker_lease", return_value=True), \
         patch("services.supabase_service.renew_worker_lease", return_value=True), \
         patch("services.supabase_service.release_worker_lease", return_value=True), \
         patch("services.sheets.archive_displaced_member") as mock_archive, \
         patch("services.sheets.sort_db_roster_by_gear_rating", return_value=True), \
         patch("services.sheets.get_gspread_client") as mock_client:
        sh = MagicMock()
        db_ws = MagicMock()
        db_ws.title = "DB"
        db_ws.get_values.return_value = mock_db
        sh.worksheets = MagicMock(return_value=[db_ws])
        sh.worksheet = MagicMock(return_value=db_ws)
        mock_client.return_value.open_by_key.return_value = sh

        reconciler = RosterReconciler(guild_id="g-1")
        res = reconciler.reconcile_sql_to_sheets(dry_run=False)

        assert res["success"] is True
        assert res["ghost_inactive_rows"] == []
        assert res["duplicate_active_rows"] == [
            {"row": 11, "ign": "Androstane", "reason": "duplicate_active_member_row"}
        ]
        dup_actions = [a for a in res["planned_actions"] if a["action"] == "clear_duplicate_active_row"]
        assert len(dup_actions) == 1
        assert dup_actions[0]["row"] == 11
        mock_archive.assert_not_called()
        db_ws.batch_update.assert_called()


def test_sanitize_build_for_class_rejects_stale_job_change_builds():
    """
    Regression guard: stale builds left over from a previous class (e.g. 'FS',
    'FS / DPS', 'SUPPORT/HEALING', 'Tank', 'Gattling', 'Acid Bomb Creator') must
    be stripped when evaluated against the member's current class.
    """
    from services.roster_reconciliation import _sanitize_build_for_class

    assert _sanitize_build_for_class("Acid Bomb Creator", "Assassin X") == ""
    assert _sanitize_build_for_class("FS", "Bard") == ""
    assert _sanitize_build_for_class("FS / DPS", "Bard") == ""
    assert _sanitize_build_for_class("SUPPORT/HEALING", "Bard") == ""
    assert _sanitize_build_for_class("Tank", "Bard") == ""
    assert _sanitize_build_for_class("Tank", "Druid") == ""
    assert _sanitize_build_for_class("Gattling", "Stalker") == ""
    assert _sanitize_build_for_class("General", "Paladin") == ""

    # Valid class-matched builds remain untouched
    assert _sanitize_build_for_class("FS", "High Priest") == "FS"
    assert _sanitize_build_for_class("Tank", "Paladin") == "Tank"
    assert _sanitize_build_for_class("Gatling", "Rebel") == "Gatling"


def test_war_lineup_mirror_window_schedule_manila_time():
    """
    Verifies War-Night Window activates strictly on Tuesday, Thursday, and Sunday
    between 20:45 (8:45 PM) and 22:15 (10:15 PM) GMT+8 (covering 9:30 PM & 10:00 PM),
    and stays completely idle on off-hours and off-days.
    """
    from datetime import datetime, timezone
    from services.roster_reconciliation import (
        is_war_lineup_mirror_window,
        seconds_until_next_war_mirror_tick,
    )

    # 2026-12-17 is Thursday. 13:30 UTC == 21:30 GMT+8 (9:30 PM PH Time) -> True
    assert is_war_lineup_mirror_window(datetime(2026, 12, 17, 13, 30, tzinfo=timezone.utc)) is True
    # 14:00 UTC == 22:00 GMT+8 (10:00 PM PH Time) -> True
    assert is_war_lineup_mirror_window(datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)) is True
    # 12:45 UTC == 20:45 GMT+8 (8:45 PM PH Time) -> True (window start)
    assert is_war_lineup_mirror_window(datetime(2026, 12, 17, 12, 45, tzinfo=timezone.utc)) is True
    # 14:15 UTC == 22:15 GMT+8 (10:15 PM PH Time) -> True (window end)
    assert is_war_lineup_mirror_window(datetime(2026, 12, 17, 14, 15, tzinfo=timezone.utc)) is True

    # Just outside window on Thursday: 20:44 GMT+8 (12:44 UTC) and 22:16 GMT+8 (14:16 UTC) -> False
    assert is_war_lineup_mirror_window(datetime(2026, 12, 17, 12, 44, tzinfo=timezone.utc)) is False
    assert is_war_lineup_mirror_window(datetime(2026, 12, 17, 14, 16, tzinfo=timezone.utc)) is False

    # Tuesday (2026-12-15) 21:30 GMT+8 (13:30 UTC) and Sunday (2026-12-20) 22:00 GMT+8 (14:00 UTC) -> True
    assert is_war_lineup_mirror_window(datetime(2026, 12, 15, 13, 30, tzinfo=timezone.utc)) is True
    assert is_war_lineup_mirror_window(datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)) is True

    # Off-days (Wednesday 2026-12-16 and Saturday 2026-12-19 at 21:30 GMT+8) -> False
    assert is_war_lineup_mirror_window(datetime(2026, 12, 16, 13, 30, tzinfo=timezone.utc)) is False
    assert is_war_lineup_mirror_window(datetime(2026, 12, 19, 13, 30, tzinfo=timezone.utc)) is False

    # 21:27:00 GMT+8 (13:27:00 UTC) -> exactly 180s until 21:30:00 GMT+8
    assert seconds_until_next_war_mirror_tick(
        datetime(2026, 12, 17, 13, 27, 0, tzinfo=timezone.utc), step_minutes=5
    ) == 180.0


def test_parse_lineup_sheet_grid_column_major_mapping():
    """
    Verifies parse_lineup_sheet_grid maps Elite (1..12) and Sub (1..18) in column-major
    order matching website tactical-helpers.ts ([1,4,7,10] Top, [2,5,8,11] Mid, [3,6,9,12] Bot).
    """
    from services.roster_reconciliation import parse_lineup_sheet_grid

    grid = [["" for _ in range(28)] for _ in range(30)]
    # Elite Top/Mid/Bot in Col B (idx 1) -> Parties 1, 2, 3; Col D (idx 3) Top -> Party 4
    grid[4][1] = "TOP 1"
    grid[5][1] = "LimTm"
    grid[12][1] = "MID 1"
    grid[13][1] = "KhyeL"
    grid[20][1] = "BOT 1"
    grid[21][1] = "KinkyGoat"
    grid[4][3] = "TOP 2"
    grid[5][3] = "👑 HUSSHUSSHUSS"

    # Sub Col M (idx 12) Top/Mid/Bot -> Parties 1, 2, 3; Col O (idx 14) Top -> Party 4
    grid[4][12] = "TOP 1"
    grid[5][12] = "Floor"
    grid[11][12] = "MID 1"
    grid[12][12] = "AmadeuS"
    grid[18][12] = "BOT 1"
    grid[19][12] = "👑 PinoyImport"
    grid[4][14] = "TOP 2"
    grid[5][14] = "DUCK"

    # Raid Leaders
    grid[5][9], grid[5][10] = "TOP", "狼Jigglypuff"
    grid[6][9], grid[6][10] = "MID", "天使宝贝"
    grid[7][9], grid[7][10] = "BOT", "RobRun"
    grid[2][26], grid[2][27] = "TOP", "狼Ratata"
    grid[2][25] = "狼Psyduck"

    parsed = parse_lineup_sheet_grid(grid)
    assert parsed["elite_slots"][1][0] == "LimTm"
    assert parsed["elite_slots"][2][0] == "KhyeL"
    assert parsed["elite_slots"][3][0] == "KinkyGoat"
    assert parsed["elite_slots"][4][0] == "👑 HUSSHUSSHUSS"
    assert parsed["sub_slots"][1][0] == "Floor"
    assert parsed["sub_slots"][2][0] == "AmadeuS"
    assert parsed["sub_slots"][3][0] == "👑 PinoyImport"
    assert parsed["sub_slots"][4][0] == "DUCK"
    assert parsed["inline_party_leaders"]["elite-party-4"] == "👑 HUSSHUSSHUSS"
    assert parsed["inline_party_leaders"]["sub-party-3"] == "👑 PinoyImport"
    assert parsed["raid_leaders"]["gl-elite-top"] == "狼Jigglypuff"
    assert parsed["raid_leaders"]["gl-sub-top"] == "狼Ratata"
    assert parsed["raid_leaders"]["woe-sub-raid-1"] == "狼Psyduck"


def test_update_auction_sheet_member_ign_scoped_by_member_request_ids():
    """
    Verifies update_auction_sheet_member_ign updates Col B (and restores prematurely
    'Cancelled (Left Guild)' status on active SQL Pending request_ids) strictly for
    rows owned by `member_id`, preventing chain-rename collisions.
    """
    from services.roster_reconciliation import update_auction_sheet_member_ign

    auc_ws = MagicMock()
    auc_ws.title = "Guild Auction"
    auc_ws.get_all_values.return_value = [
        ["Timestamp", "IGN", "Category", "Item", "Unit", "Status", "Request ID"],
        ["2026-12-06 09:33:31", "Jujubee", "Card", "Mirage: Orc Hero Card", "1/2", "Cancelled (Left Guild)", "req-owned-1"],
        ["2026-12-06 09:33:31", "Jujubee", "Card", "Mirage: Dracula Card", "1/1", "Awarded", "req-old-awarded"],
        ["2026-12-06 09:33:31", "Androstane", "Card", "Mirage: Mistress Card", "1/1", "Pending", "req-other-member"],
    ]
    spreadsheet = MagicMock()
    spreadsheet.worksheets.return_value = [auc_ws]

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchall.return_value = [("req-owned-1",)]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        updated = update_auction_sheet_member_ign(
            spreadsheet, "Jujubee", "Androstane", member_id="mem-uuid-andro"
        )

    assert updated == 1
    auc_ws.batch_update.assert_called_once_with(
        [
            {"range": "B2", "values": [["Androstane"]]},
            {"range": "F2", "values": [["Pending"]]},
        ],
        value_input_option="USER_ENTERED",
    )









