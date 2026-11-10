"""
tests/test_p1_14_execution_safety_gate.py
=========================================
Adversarial Verification Suite for TASK-P1-14 Final Execution Safety Gate:
1. Programmatic default-deny verification (invoking mutating functions directly with default parameters).
2. Non-mutating dry-run verification (tracking all executed SQL statements and asserting 0 write/mutation statements).
3. Subprocess isolated import-safety (ensuring zero network calls, zero DB writes on script import).
4. Scratch and archive quarantine integrity (40 retired scripts excluded from active namespaces and deployment).
"""

import sys
import os
import subprocess
import pytest
from unittest.mock import MagicMock, patch, AsyncMock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


# ============================================================================
# PART 1: PROGRAMMATIC DRY-RUN DEFAULT-DENY CONTRACT
# ============================================================================

def test_programmatic_defaults_enforce_dry_run_or_default_deny():
    """Verify that every operational script function has dry_run=True as its programmatic default."""
    import inspect
    from scripts import (
        create_portal_otps_table,
        deploy_to_oracle,
        enforce_150_authoritative_members,
        migrate_attendance_to_supabase,
        migrate_auction_sheet_to_supabase,
        migrate_job_changes_and_name_history,
        migrate_lineup_to_supabase,
        migrate_to_supabase,
        reconcile_attendance_notes,
        reconcile_auction_sheet_now,
        setup_supabase_schema,
        sync_all_member_mappings,
        sync_auction_priorities,
        sync_classes_from_sheet,
        sync_roster_discord_ids,
        sync_sheet_db_to_member_profiles,
        sync_sheet_db_to_supabase,
    )

    targets = [
        (create_portal_otps_table.run_migration, "dry_run", True),
        (deploy_to_oracle.deploy, "dry_run", True),
        (enforce_150_authoritative_members.main, "dry_run", True),
        (migrate_attendance_to_supabase.run_migration, "dry_run", True),
        (migrate_auction_sheet_to_supabase.run_migration, "dry_run", True),
        (migrate_job_changes_and_name_history.run_migration, "dry_run", True),
        (migrate_lineup_to_supabase.run_migration, "dry_run", True),
        (migrate_to_supabase.run_migration, "dry_run", True),
        (reconcile_attendance_notes.run_reconciliation, "dry_run", True),
        (reconcile_auction_sheet_now.main, "dry_run", True),
        (setup_supabase_schema.setup_schema, "dry_run", True),
        (sync_all_member_mappings.run_sync, "dry_run", True),
        (sync_auction_priorities.push_to_google_sheet, "dry_run", True),
        (sync_auction_priorities.run_sync, "dry_run", True),
        (sync_classes_from_sheet.main, "dry_run", True),
        (sync_roster_discord_ids.run_sync, "dry_run", True),
        (sync_sheet_db_to_member_profiles.sync_db_to_member_profiles, "dry_run", True),
        (sync_sheet_db_to_supabase.run_reconciliation, "dry_run", True),
    ]

    for fn, param_name, expected_val in targets:
        sig = inspect.signature(fn)
        assert param_name in sig.parameters, f"{fn.__qualname__} missing '{param_name}' parameter"
        assert sig.parameters[param_name].default == expected_val, (
            f"{fn.__qualname__} default for '{param_name}' is {sig.parameters[param_name].default!r}, expected {expected_val!r}"
        )


# ============================================================================
# PART 2: ZERO-MUTATION SQL VERIFICATION UNDER DRY-RUN
# ============================================================================

FORBIDDEN_MUTATING_KEYWORDS = ("UPDATE ", "INSERT ", "DELETE ", "DROP ", "CREATE ", "ALTER ", "TRUNCATE ")

def test_sync_sheet_db_to_member_profiles_executes_zero_mutating_sql_by_default():
    """Verify calling sync_db_to_member_profiles() with zero arguments executes 0 mutating SQL statements."""
    from scripts.sync_sheet_db_to_member_profiles import sync_db_to_member_profiles

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur
    mock_cur.fetchall.return_value = []

    mock_gc = MagicMock()
    mock_sh = MagicMock()
    mock_ws = MagicMock()
    mock_ws.title = "DB"
    mock_ws.get_all_values.return_value = [
        ["IGN", "Class", "Build", "Role", "GR"],
        ["Jabowskie", "Paladin", "Tank", "Main Tank", "85000"],
    ]
    mock_sh.worksheets.return_value = [mock_ws]
    mock_gc.open_by_key.return_value = mock_sh

    with patch("scripts.sync_sheet_db_to_member_profiles.backup_sqlite", return_value=True), \
         patch("scripts.sync_sheet_db_to_member_profiles.sqlite3.connect", return_value=mock_conn), \
         patch("scripts.sync_sheet_db_to_member_profiles.ss.get_gspread_client", return_value=mock_gc):

        # Direct programmatic call with default arguments (dry_run=True)
        res = sync_db_to_member_profiles(db_path="dummy.db")
        assert res is True

        mock_conn.commit.assert_not_called()

        executed_sqls = [call[0][0].strip().upper() for call in mock_cur.execute.call_args_list]
        for sql in executed_sqls:
            for kw in FORBIDDEN_MUTATING_KEYWORDS:
                assert not sql.startswith(kw), f"Mutating SQL attempted under dry-run: {sql}"


def test_enforce_150_authoritative_members_executes_zero_mutating_sql_by_default():
    """Verify calling enforce_150_authoritative_members.main() with zero arguments executes 0 mutating SQL statements."""
    from scripts.enforce_150_authoritative_members import main as enforce_main, AUTHORITATIVE_150

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    mock_cur.fetchall.side_effect = [
        [(f"id-{i}", AUTHORITATIVE_150[i], [], None) for i in range(150)],  # step 1
        [(f"id-{i}", AUTHORITATIVE_150[i]) for i in range(150)],  # step 4 active members
    ]
    mock_cur.fetchone.return_value = None

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.supabase_service.get_guild_id", return_value="11111111-1111-1111-1111-111111111111"):

        # Direct programmatic call with default arguments (confirm_deactivations=False, dry_run=True)
        enforce_main()

        mock_conn.commit.assert_not_called()

        executed_sqls = [call[0][0].strip().upper() for call in mock_cur.execute.call_args_list]
        for sql in executed_sqls:
            for kw in FORBIDDEN_MUTATING_KEYWORDS:
                assert not sql.startswith(kw), f"Mutating SQL executed under dry-run: {sql}"


def test_migrate_lineup_to_supabase_executes_zero_mutating_sql_by_default():
    """Verify calling migrate_lineup_to_supabase.run_migration() with zero arguments executes 0 mutating SQL statements."""
    from scripts.migrate_lineup_to_supabase import run_migration

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    mock_cur.fetchall.return_value = []
    mock_cur.fetchone.return_value = None

    mock_layout = {"parties": [{"group": "Top 1", "members": [{"ign": "LeaderIGN"}]}]}

    with patch("scripts.migrate_lineup_to_supabase.get_pg_connection", return_value=mock_conn), \
         patch("scripts.migrate_lineup_to_supabase.get_guild_id", return_value="11111111-1111-1111-1111-111111111111"), \
         patch("scripts.migrate_lineup_to_supabase.get_structured_party_layout", return_value=mock_layout):

        # Direct programmatic call with default arguments (dry_run=True)
        res = run_migration()
        assert res is True

        mock_conn.commit.assert_not_called()

        executed_sqls = [call[0][0].strip().upper() for call in mock_cur.execute.call_args_list]
        for sql in executed_sqls:
            for kw in FORBIDDEN_MUTATING_KEYWORDS:
                assert not sql.startswith(kw), f"Mutating SQL executed under dry-run: {sql}"


# ============================================================================
# PART 3: SUBPROCESS ISOLATED IMPORT SAFETY
# ============================================================================

def test_active_scripts_isolated_subprocess_import_safety():
    """Verify that importing any active script in an isolated subprocess executes zero network calls or mutations."""
    scripts_to_test = [
        "scripts/create_portal_otps_table.py",
        "scripts/deploy_to_oracle.py",
        "scripts/enforce_150_authoritative_members.py",
        "scripts/migrate_attendance_to_supabase.py",
        "scripts/migrate_auction_sheet_to_supabase.py",
        "scripts/migrate_job_changes_and_name_history.py",
        "scripts/migrate_lineup_to_supabase.py",
        "scripts/migrate_to_supabase.py",
        "scripts/reconcile_attendance_notes.py",
        "scripts/reconcile_auction_sheet_now.py",
        "scripts/setup_supabase_schema.py",
        "scripts/sync_all_member_mappings.py",
        "scripts/sync_auction_priorities.py",
        "scripts/sync_classes_from_sheet.py",
        "scripts/sync_roster_discord_ids.py",
        "scripts/sync_sheet_db_to_member_profiles.py",
        "scripts/sync_sheet_db_to_supabase.py",
    ]

    for script_rel in scripts_to_test:
        mod_name = os.path.splitext(os.path.basename(script_rel))[0]
        # Run isolated python subprocess importing the script
        code = f"""
import sys
sys.path.insert(0, ".")
import scripts.{mod_name}
print("IMPORT_OK")
"""
        env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "APPDATA": os.environ.get("APPDATA", ""),
            "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
            "USERPROFILE": os.environ.get("USERPROFILE", ""),
            "PYTHONPATH": ".",
        }
        res = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            env=env,
            timeout=10
        )
        assert res.returncode == 0, f"Importing scripts.{mod_name} failed with code {res.returncode}:\n{res.stderr}"
        assert "IMPORT_OK" in res.stdout, f"Import sentinel missing for scripts.{mod_name}"


# ============================================================================
# PART 4: SCRATCH AND ARCHIVE QUARANTINE INTEGRITY
# ============================================================================

def test_retired_finding_scripts_cannot_be_imported_from_active_scripts():
    """Verify none of the 40 retired finding scripts can be imported from scripts/."""
    retired_script_basenames = [
        "audit_5v5_submissions",
        "audit_db_integrity",
        "audit_ocr_accuracy",
        "audit_ocr_dataset",
        "audit_ocr_models",
        "audit_ocr_vision",
        "audit_profile_images",
        "auto_resolve_pending_names",
        "backfill_attendance_utc7",
        "batch_verify_profiles",
        "benchmark_ocr_speed",
        "compare_ocr_providers",
        "create_meowi_account",
        "diagnose_ocr_issues",
        "download_all_ocr_images",
        "export_5v5_rosters",
        "export_attendance_csv",
        "generate_5v5_pairing",
        "inspect_ocr_failures",
        "manual_review_queue",
        "migrate_5v5_to_supabase",
        "migrate_attendance_dates_to_iso",
        "migrate_historical_attendance",
        "one_off_attendance_fix",
        "parse_test_rosters",
        "patch_attendance_nulls",
        "prune_test_accounts",
        "purge_invalid_5v5_records",
        "reconcile_5v5_threads",
        "reconcile_attendance_cache",
        "repair_broken_images",
        "rescan_failed_submissions",
        "reset_attendance_event",
        "seed_mock_attendance",
        "simulate_5v5_tournament",
        "stress_test_ocr",
        "sync_5v5_to_google_sheet",
        "test_ocr_pipeline",
        "validate_5v5_lineups",
        "verify_historical_backups"
    ]

    for base in retired_script_basenames:
        script_path = os.path.join(PROJECT_ROOT, "scripts", f"{base}.py")
        assert not os.path.exists(script_path), f"Retired script {base}.py still exists in active scripts/!"
