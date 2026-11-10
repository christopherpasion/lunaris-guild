import re
from pathlib import Path
from unittest.mock import MagicMock, patch, AsyncMock
import asyncio
import functools
import pytest

def async_test(coro):
    @functools.wraps(coro)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))
    return wrapper

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_migration_10_file_structure_and_transaction():
    """TASK-P1-12 Step 1.12B: Migration 10 exists, is non-empty, and wraps execution in BEGIN...COMMIT."""
    mig_path = PROJECT_ROOT / "scripts" / "migrations" / "10_atomic_auction_and_absence_rpcs.sql"
    assert mig_path.exists(), "Migration 10 script must exist in scripts/migrations/"

    content = mig_path.read_text(encoding="utf-8").strip()
    assert len(content) > 200, "Migration 10 must contain valid SQL definitions"

    clean_lines = [
        line.split("--", 1)[0].strip()
        for line in content.splitlines()
        if line.split("--", 1)[0].strip()
    ]
    clean_sql = " ".join(clean_lines)

    assert clean_sql.startswith("BEGIN;"), "Migration 10 must start with explicit BEGIN;"
    assert clean_sql.endswith("COMMIT;"), "Migration 10 must terminate with explicit COMMIT;"


def test_migration_10_attendance_loas_table_schema():
    """TASK-P1-12 Step 1.12B: public.attendance_loas table schema, RLS, and constraints (B14-F03)."""
    mig_path = PROJECT_ROOT / "scripts" / "migrations" / "10_atomic_auction_and_absence_rpcs.sql"
    sql = mig_path.read_text(encoding="utf-8").lower()

    assert "create table if not exists public.attendance_loas" in sql
    assert "target_date date not null" in sql
    assert "guild_id uuid not null" in sql
    assert "member_id uuid not null" in sql
    assert "status text not null default 'excused'" in sql
    assert "unique (guild_id, member_id, target_date, event_name)" in sql
    assert "alter table public.attendance_loas enable row level security" in sql
    assert "grant select on public.attendance_loas to authenticated" in sql
    assert "grant all on public.attendance_loas to service_role" in sql


def test_migration_10_cancel_auction_request_atomic_schema():
    """TASK-P1-12 Step 1.12B: cancel_auction_request_atomic RPC has row lock, status check, and search_path (B14-F01)."""
    mig_path = PROJECT_ROOT / "scripts" / "migrations" / "10_atomic_auction_and_absence_rpcs.sql"
    sql = mig_path.read_text(encoding="utf-8").lower()

    assert "create or replace function public.cancel_auction_request_atomic" in sql
    assert "security definer" in sql
    assert "set search_path = public, pg_temp" in sql
    assert "for update" in sql
    assert "v_req.status <> 'pending'" in sql
    assert "status = 'cancelled'" in sql
    assert "revoke execute on function public.cancel_auction_request_atomic" in sql
    assert "grant execute on function public.cancel_auction_request_atomic" in sql


def test_supabase_service_job_change_and_absence_helpers():
    """TASK-P1-12 Step 1.12B: Validates Supabase service helper signatures and transaction handling."""
    from services.supabase_service import (
        get_supabase_job_change_by_thread_id,
        resolve_supabase_job_change_request,
        create_supabase_job_change_request,
        update_supabase_job_change_thread_id,
        reconcile_future_absences_for_event
    )

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur
    mock_cur.__enter__.return_value = mock_cur

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        # 1. get_supabase_job_change_by_thread_id
        mock_cur.fetchone.return_value = (
            "uuid-1", "123456789", "TestIgn", "Sniper", "High Priest",
            "WoE Respec", "pending", "999888777", "", "", "2026-10-30T12:00:00Z"
        )
        req = get_supabase_job_change_by_thread_id(999888777)
        assert req is not None
        assert req["id"] == "uuid-1"
        assert req["ign"] == "TestIgn"
        assert req["requested_class"] == "High Priest"
        assert req["status"] == "pending"

        # 2. resolve_supabase_job_change_request (success)
        mock_cur.rowcount = 1
        resolved = resolve_supabase_job_change_request("uuid-1", "approved", "OfficerAlice")
        assert resolved is True

        # 3. resolve_supabase_job_change_request (already processed / 0 rows updated)
        mock_cur.rowcount = 0
        resolved_stale = resolve_supabase_job_change_request("uuid-1", "approved", "OfficerAlice")
        assert resolved_stale is False

        # 4. reconcile_future_absences_for_event
        mock_cur.rowcount = 3
        count = reconcile_future_absences_for_event("ev-1", "g-1", "2026-12-25", "Guild League")
        assert count == 3


@async_test
async def test_job_change_button_fails_closed_when_supabase_unavailable():
    """TASK-P1-12 Step 1.12B: Discord approval button fails closed instead of approving from stale SQLite."""
    from cogs.profile import JobChangeThreadApprovalView

    view = JobChangeThreadApprovalView()
    mock_interaction = AsyncMock()
    mock_interaction.channel.id = 123456
    mock_interaction.response.defer = AsyncMock()
    mock_interaction.followup.send = AsyncMock()

    # Mock officer check ok
    officer_check = MagicMock()
    officer_check.ok = True
    officer_check.guild = MagicMock()

    with patch("cogs.profile.revalidate_guild_member", AsyncMock(return_value=officer_check)), \
         patch("services.supabase_service.get_supabase_job_change_by_thread_id", side_effect=Exception("Connection refused")):

        await view.handle_approval(mock_interaction)

        # Confirm error sent and request was NOT approved
        mock_interaction.followup.send.assert_called_once()
        args, kwargs = mock_interaction.followup.send.call_args
        assert "Database connection unavailable" in args[0]
        assert kwargs.get("ephemeral") is True
