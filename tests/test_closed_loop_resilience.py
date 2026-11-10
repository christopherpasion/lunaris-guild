"""
tests/test_closed_loop_resilience.py
Unit tests for Closed-Loop Production Resilience:
- Continuous Automated DR Verification Drill in Backup Lifecycle
- Dual-Write Reconciliation Drift & Partition Alerting
"""

import os
import sys
import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import cogs.backup_maintenance as backup_cog_module
import services.alert_service as alert_service
import services.roster_reconciliation as roster_recon_module


@pytest.fixture(autouse=True)
def reset_alerts():
    alert_service.clear_alert_history()
    yield
    alert_service.clear_alert_history()


def test_daily_backup_triggers_dr_drill_and_dispatches_certified_embed():
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        cog = backup_cog_module.BackupMaintenanceCog(mock_bot)
        cog.daily_backup_loop.cancel()

        mock_backup_res = {
            "success": True,
            "archive_name": "lunaris_backup_test.enc",
            "archive_size_bytes": 102400,
            "r2_uploaded": True,
            "duration_seconds": 1.25,
        }

        mock_drill_res = {
            "success": True,
            "tables_verified": 29,
            "duration_seconds": 0.45,
            "integrity_ok": True,
        }

        with patch("services.backup_service.execute_full_backup", return_value=mock_backup_res), \
             patch("scripts.restore_from_r2.execute_restore_drill", autospec=True, return_value=mock_drill_res), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await cog.daily_backup_loop.coro(cog)

            mock_alert.assert_awaited_once()
            call_kwargs = mock_alert.await_args[1]
            assert call_kwargs["severity"] == "success"
            assert "🛡️ [Disaster Recovery] Daily Encrypted Backup Succeeded" in call_kwargs["title"]
            
            fields = call_kwargs["fields"]
            drill_field = next((f for f in fields if f["name"] == "🛡️ DR Restore Drill"), None)
            assert drill_field is not None
            assert "✅ 100% Certified (29 SQLite tables, PRAGMA OK, 0.45s)" in drill_field["value"]

    asyncio.run(_run())


def test_daily_backup_reports_critical_alert_when_dr_drill_fails():
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        cog = backup_cog_module.BackupMaintenanceCog(mock_bot)
        cog.daily_backup_loop.cancel()

        mock_backup_res = {
            "success": True,
            "archive_name": "lunaris_backup_test.enc",
            "archive_size_bytes": 102400,
            "r2_uploaded": True,
            "duration_seconds": 1.25,
        }

        mock_drill_res = {
            "success": False,
            "error": "SQLite PRAGMA integrity_check failed: row 42 corrupted",
        }

        with patch("services.backup_service.execute_full_backup", return_value=mock_backup_res), \
             patch("scripts.restore_from_r2.execute_restore_drill", autospec=True, return_value=mock_drill_res), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await cog.daily_backup_loop.coro(cog)

            mock_alert.assert_awaited_once()
            call_kwargs = mock_alert.await_args[1]
            assert call_kwargs["severity"] == "critical"
            assert "🚨 [Disaster Recovery] Backup Stored but DR Drill Failed" in call_kwargs["title"]
            
            fields = call_kwargs["fields"]
            drill_field = next((f for f in fields if f["name"] == "🛡️ DR Restore Drill"), None)
            assert drill_field is not None
            assert "❌ FAILED: SQLite PRAGMA integrity_check failed" in drill_field["value"]

    asyncio.run(_run())


def test_reconciliation_loop_dispatches_warning_on_discrepancies():
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        # Ensure loop runs only 1 iteration
        mock_bot.is_closed = MagicMock(side_effect=[False, True])

        mock_reconciler = MagicMock()
        mock_reconciler.reconcile_sql_to_sheets_async = AsyncMock(return_value={
            "status": "discrepancies_detected",
            "dry_run": True,
            "active_sql_count": 149,
            "planned_actions": [
                {"type": "update", "ign": "PlayerAlpha", "discord_id": "111222333"},
                {"type": "insert", "ign": "PlayerBeta", "discord_id": "444555666"},
            ],
        })

        with patch("services.roster_reconciliation.get_roster_reconciler", return_value=mock_reconciler), \
             patch("asyncio.sleep", AsyncMock()), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await roster_recon_module.run_periodic_reconciliation_loop(mock_bot, interval_seconds=1800)

            mock_alert.assert_awaited_once()
            call_kwargs = mock_alert.await_args[1]
            assert call_kwargs["severity"] == "warning"
            assert "⚠️ [Roster Sync] Discrepancies Detected" in call_kwargs["title"]
            assert call_kwargs["category"] == "roster_reconciliation_drift"
            fields = call_kwargs["fields"]
            count_field = next((f for f in fields if f["name"] == "Discrepancy Count"), None)
            assert count_field["value"] == "`2`"
            sample_field = next((f for f in fields if f["name"] == "Sample Differences"), None)
            assert "PlayerAlpha" in sample_field["value"]

    asyncio.run(_run())


def test_reconciliation_loop_suppresses_alerts_when_in_sync():
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        mock_bot.is_closed = MagicMock(side_effect=[False, True])

        mock_reconciler = MagicMock()
        mock_reconciler.reconcile_sql_to_sheets_async = AsyncMock(return_value={
            "status": "in_sync",
            "dry_run": True,
            "active_sql_count": 149,
            "planned_actions": [],
        })

        with patch("services.roster_reconciliation.get_roster_reconciler", return_value=mock_reconciler), \
             patch("asyncio.sleep", AsyncMock()), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await roster_recon_module.run_periodic_reconciliation_loop(mock_bot, interval_seconds=1800)

            mock_alert.assert_not_called()

    asyncio.run(_run())


def test_reconciliation_loop_handles_exception_with_critical_alert():
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        mock_bot.is_closed = MagicMock(side_effect=[False, True])

        mock_reconciler = MagicMock()
        mock_reconciler.reconcile_sql_to_sheets_async = AsyncMock(side_effect=RuntimeError("Google Sheets 429 Quota Exceeded"))

        with patch("services.roster_reconciliation.get_roster_reconciler", return_value=mock_reconciler), \
             patch("asyncio.sleep", AsyncMock()), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await roster_recon_module.run_periodic_reconciliation_loop(mock_bot, interval_seconds=1800)

            mock_alert.assert_awaited_once()
            call_kwargs = mock_alert.await_args[1]
            assert call_kwargs["severity"] == "critical"
            assert "🚨 [CRITICAL] Roster Reconciliation Loop Error" in call_kwargs["title"]
            assert "Google Sheets 429 Quota Exceeded" in call_kwargs["description"]

    asyncio.run(_run())


def test_reconciliation_loop_dispatches_success_notice_on_applied_sync():
    """
    Tier 1: When periodic reconciliation successfully mirrors changes to Google Sheets,
    it should send an informational success notice (severity='success') with detailed stat diffs.
    """
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        mock_bot.is_closed = MagicMock(side_effect=[False, True])

        mock_reconciler = MagicMock()
        mock_reconciler.reconcile_sql_to_sheets_async = AsyncMock(return_value={
            "status": "in_sync",
            "dry_run": False,
            "sync_applied": True,
            "changes_applied": 1,
            "active_sql_count": 147,
            "planned_actions": [
                {
                    "action": "update_approved_stats",
                    "ign": "Senku",
                    "row": 42,
                    "differences": {
                        "gear_rating": {"sheet": 57666, "sql": 84591},
                    },
                },
            ],
            "errors": [],
        })

        with patch("services.roster_reconciliation.get_roster_reconciler", return_value=mock_reconciler), \
             patch("asyncio.sleep", AsyncMock()), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await roster_recon_module.run_periodic_reconciliation_loop(mock_bot, interval_seconds=1800)

            mock_alert.assert_awaited_once()
            call_kwargs = mock_alert.await_args[1]
            assert call_kwargs["severity"] == "success"
            assert "✅ [Roster Sync] Google Sheets Mirror Updated" in call_kwargs["title"]
            assert call_kwargs["category"] == "roster_reconciliation_sync"
            fields = call_kwargs["fields"]
            sample_field = next((f for f in fields if f["name"] == "Sync Summary"), None)
            assert sample_field is not None
            assert "Senku (Row 42)" in sample_field["value"]
            assert "57,666 ➔ 84,591" in sample_field["value"]

    asyncio.run(_run())


def test_reconciliation_loop_dispatches_warning_on_execution_errors():
    """
    Tier 2A: When live sync encounters write execution errors, it should dispatch
    a warning alert (severity='warning') detailing the errors and pending actions.
    """
    async def _run():
        mock_bot = MagicMock()
        mock_bot.wait_until_ready = AsyncMock()
        mock_bot.is_closed = MagicMock(side_effect=[False, True])

        mock_reconciler = MagicMock()
        mock_reconciler.reconcile_sql_to_sheets_async = AsyncMock(return_value={
            "status": "discrepancies_detected",
            "dry_run": False,
            "sync_applied": False,
            "changes_applied": 0,
            "active_sql_count": 147,
            "planned_actions": [
                {
                    "action": "update_approved_stats",
                    "ign": "MarcoPogi",
                    "row": 108,
                    "differences": {"gear_rating": {"sheet": 57666, "sql": 65573}},
                },
            ],
            "errors": ["Google Sheets API 429 Quota Exceeded"],
        })

        with patch("services.roster_reconciliation.get_roster_reconciler", return_value=mock_reconciler), \
             patch("asyncio.sleep", AsyncMock()), \
             patch("services.alert_service.send_officer_alert", new_callable=AsyncMock) as mock_alert:

            await roster_recon_module.run_periodic_reconciliation_loop(mock_bot, interval_seconds=1800)

            mock_alert.assert_awaited_once()
            call_kwargs = mock_alert.await_args[1]
            assert call_kwargs["severity"] == "warning"
            assert "⚠️ [Roster Sync] Sync Execution Errors" in call_kwargs["title"]
            assert call_kwargs["category"] == "roster_reconciliation_error"
            fields = call_kwargs["fields"]
            err_field = next((f for f in fields if f["name"] == "Errors"), None)
            assert err_field is not None
            assert "Google Sheets API 429 Quota Exceeded" in err_field["value"]

    asyncio.run(_run())
