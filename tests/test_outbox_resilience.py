"""
tests/test_outbox_resilience.py
Automated Verification Suite for the Transactional Outbox Pattern & Dual-Write Resilience.
Tests:
1. Table creation, schema verification, and index initialization in SQLite.
2. Transactional enqueueing participating in active SQLite transactions.
3. Pending event retrieval honoring status and next_retry_at timestamps.
4. Successful processing marks events COMPLETED.
5. Transient failures trigger exponential backoff with jitter and retry increments.
6. Dead-letter failure marking and officer alert dispatch after max_retries.
7. Batch draining mechanics.
8. Pruning of aged completed events.
"""

import json
import sqlite3
import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock, AsyncMock

import db
from db.connection import get_sqlite_connection, transaction
from db.outbox import (
    init_outbox_tables,
    enqueue_outbox_event,
    fetch_pending_outbox_events,
    mark_outbox_event_completed,
    mark_outbox_event_retry,
    mark_outbox_event_failed,
    prune_completed_outbox_events,
    get_outbox_stats,
    replay_failed_outbox_events,
)
from services.outbox_worker import (
    process_single_outbox_event,
    drain_outbox_batch,
    OutboxWorker,
    get_outbox_worker,
)


@pytest.fixture(autouse=True)
def isolated_outbox_db(tmp_path, monkeypatch):
    """Isolates each test in a disposable SQLite database."""
    db_file = str(tmp_path / "test_outbox.db")
    monkeypatch.setenv("DATABASE_PATH", db_file)
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: db_file)
    monkeypatch.setattr("database.get_sqlite_db_path", lambda: db_file)

    from db.outbox import _OUTBOX_INIT_PATHS
    _OUTBOX_INIT_PATHS.clear()
    init_outbox_tables(force=True)
    yield db_file


def test_outbox_schema_initialization():
    """Verify outbox_events table and index are created with proper columns."""
    conn = get_sqlite_connection()
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(outbox_events);")
        columns = {row["name"]: row["type"].upper() for row in cur.fetchall()}
        assert "ID" in columns or "id" in columns
        assert "event_type" in columns
        assert "payload" in columns
        assert "retry_count" in columns
        assert "max_retries" in columns
        assert "status" in columns
        assert "next_retry_at" in columns
        assert "created_at" in columns
        assert "updated_at" in columns

        cur.execute("PRAGMA index_list(outbox_events);")
        indexes = [r["name"] for r in cur.fetchall()]
        assert "idx_outbox_pending" in indexes
    finally:
        conn.close()


def test_enqueue_and_fetch_pending_events():
    """Verify events can be enqueued and retrieved when ready."""
    payload = {"ign": "TestHero", "date": "2026-11-08", "status": "EXCUSED"}
    ev_id = enqueue_outbox_event("LOA_SYNC", payload, max_retries=5)
    assert ev_id > 0

    pending = fetch_pending_outbox_events(limit=10)
    assert len(pending) == 1
    event = pending[0]
    assert event["id"] == ev_id
    assert event["event_type"] == "LOA_SYNC"
    assert event["payload"] == payload
    assert event["retry_count"] == 0
    assert event["max_retries"] == 5
    assert event["status"] == "PENDING"


def test_transactional_enqueue_rollback():
    """Verify that if an outer SQLite transaction rolls back, the outbox record is also rolled back."""
    try:
        with transaction() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS sample_items (id INT);")
            cur.execute("INSERT INTO sample_items VALUES (42);")
            enqueue_outbox_event("SAMPLE_EVENT", {"data": 42}, cursor=cur)
            # Force an exception to trigger transaction rollback
            raise ValueError("Intentional transaction failure")
    except ValueError:
        pass

    # The event must NOT exist in the database
    pending = fetch_pending_outbox_events(limit=10)
    assert len(pending) == 0


def test_process_event_success_marks_completed():
    """Verify successful dispatch marks event COMPLETED."""
    async def _run():
        ev_id = enqueue_outbox_event("LOA_SYNC", {"ign": "Alice", "status": "EXCUSED"})
        events = fetch_pending_outbox_events()
        assert len(events) == 1

        with patch("services.supabase_service.sync_member_loa_to_supabase", return_value=True) as mock_sync:
            success = await process_single_outbox_event(events[0])
            assert success is True
            mock_sync.assert_called_once()

        # Should no longer appear in pending
        remaining = fetch_pending_outbox_events()
        assert len(remaining) == 0

        # Status in DB should be COMPLETED
        conn = get_sqlite_connection()
        try:
            row = conn.execute("SELECT status FROM outbox_events WHERE id = ?", (ev_id,)).fetchone()
            assert row["status"] == "COMPLETED"
        finally:
            conn.close()

    asyncio.run(_run())


def test_process_event_failure_triggers_backoff_and_retry():
    """Verify failure increments retry_count and sets future next_retry_at."""
    async def _run():
        ev_id = enqueue_outbox_event("AUCTION_STATUS_SYNC", {"request_id": 99, "status": "Awarded"})
        events = fetch_pending_outbox_events()
        assert len(events) == 1

        with patch("services.supabase_service.update_auction_request_status_in_supabase", side_effect=RuntimeError("Supabase connection reset")):
            success = await process_single_outbox_event(events[0])
            assert success is False

        # Should have updated retry_count to 1 and scheduled in the future
        conn = get_sqlite_connection()
        try:
            row = conn.execute("SELECT retry_count, last_error, next_retry_at, status FROM outbox_events WHERE id = ?", (ev_id,)).fetchone()
            assert row["retry_count"] == 1
            assert "Supabase connection reset" in row["last_error"]
            assert row["status"] == "PENDING"
            # Since next_retry_at is in the future, fetch_pending should return 0 right now
            assert len(fetch_pending_outbox_events()) == 0
        finally:
            conn.close()

    asyncio.run(_run())


def test_process_event_max_retries_marks_failed_and_alerts():
    """Verify exceeding max_retries marks event FAILED and triggers an officer alert."""
    async def _run():
        ev_id = enqueue_outbox_event("AUCTION_CANCEL_ALL", {"message_id": 12345}, max_retries=2)

        # Simulate already at retry 1 (next attempt is 2, hitting max_retries)
        conn = get_sqlite_connection()
        conn.execute("UPDATE outbox_events SET retry_count = 1 WHERE id = ?", (ev_id,))
        conn.commit()
        conn.close()

        events = fetch_pending_outbox_events()
        assert len(events) == 1

        with patch("services.supabase_service.cancel_auction_requests_in_supabase", side_effect=RuntimeError("Deadlock detected")), \
             patch("services.outbox_worker.send_officer_alert", new_callable=AsyncMock) as mock_alert:
            success = await process_single_outbox_event(events[0])
            assert success is False
            mock_alert.assert_called_once()
            assert "Supabase Dual-Write Outbox Failure" in mock_alert.call_args[1]["title"]

        conn = get_sqlite_connection()
        try:
            row = conn.execute("SELECT status, last_error FROM outbox_events WHERE id = ?", (ev_id,)).fetchone()
            assert row["status"] == "FAILED"
            assert "Deadlock detected" in row["last_error"]
        finally:
            conn.close()

    asyncio.run(_run())


def test_drain_outbox_batch():
    """Verify drain_outbox_batch processes multiple events and returns summary counts."""
    async def _run():
        enqueue_outbox_event("LOA_SYNC", {"ign": "User1", "status": "EXCUSED"})
        enqueue_outbox_event("LOA_SYNC", {"ign": "User2", "status": "EXCUSED"})

        with patch("services.supabase_service.sync_member_loa_to_supabase", return_value=True):
            summary = await drain_outbox_batch(batch_size=10)
            assert summary["processed"] == 2
            assert summary["succeeded"] == 2
            assert summary["failed"] == 0

        assert len(fetch_pending_outbox_events()) == 0

    asyncio.run(_run())


def test_prune_completed_outbox_events():
    """Verify pruning removes old completed records while keeping recent ones."""
    conn = get_sqlite_connection()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        old_time = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()

        # 1 old completed, 1 recent completed, 1 pending
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, next_retry_at, created_at, updated_at) VALUES ('T1', '{}', 'COMPLETED', ?, ?, ?)", (now_iso, old_time, old_time))
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, next_retry_at, created_at, updated_at) VALUES ('T2', '{}', 'COMPLETED', ?, ?, ?)", (now_iso, now_iso, now_iso))
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, next_retry_at, created_at, updated_at) VALUES ('T3', '{}', 'PENDING', ?, ?, ?)", (now_iso, now_iso, now_iso))
        conn.commit()

        pruned = prune_completed_outbox_events(older_than_hours=48)
        assert pruned == 1

        rows = conn.execute("SELECT event_type FROM outbox_events").fetchall()
        types = [r["event_type"] for r in rows]
        assert "T1" not in types
        assert "T2" in types
        assert "T3" in types
    finally:
        conn.close()


def test_outbox_worker_lifecycle():
    """Verify OutboxWorker start, stop, and clean shutdown drain."""
    async def _run():
        worker = OutboxWorker(poll_interval_seconds=0.05)
        enqueue_outbox_event("LOA_SYNC", {"ign": "WorkerTest", "status": "EXCUSED"})

        with patch("services.supabase_service.sync_member_loa_to_supabase", return_value=True):
            worker.start()
            await asyncio.sleep(0.15)
            await worker.stop()

        # The event should have been processed
        assert len(fetch_pending_outbox_events()) == 0

    asyncio.run(_run())


def test_get_outbox_stats_and_diagnostics():
    """Verify get_outbox_stats returns counts and failure diagnostics."""
    conn = get_sqlite_connection()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, next_retry_at, created_at, updated_at) VALUES ('P1', '{}', 'PENDING', ?, ?, ?)", (now_iso, now_iso, now_iso))
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, next_retry_at, created_at, updated_at) VALUES ('C1', '{}', 'COMPLETED', ?, ?, ?)", (now_iso, now_iso, now_iso))
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, next_retry_at, created_at, updated_at) VALUES ('C2', '{}', 'COMPLETED', ?, ?, ?)", (now_iso, now_iso, now_iso))
        conn.execute("INSERT INTO outbox_events (event_type, payload, status, last_error, next_retry_at, created_at, updated_at) VALUES ('F1', '{}', 'FAILED', 'Database timeout error', ?, ?, ?)", (now_iso, now_iso, now_iso))
        conn.commit()
    finally:
        conn.close()

    stats = get_outbox_stats()
    assert stats["PENDING"] == 1
    assert stats["COMPLETED"] == 2
    assert stats["FAILED"] == 1
    assert stats["TOTAL"] == 4
    assert stats["latest_failure"] is not None
    assert stats["latest_failure"]["event_type"] == "F1"
    assert "Database timeout" in stats["latest_failure"]["error"]


def test_replay_failed_outbox_events():
    """Verify failed events within max_age_hours are re-queued to PENDING with retry_count=0."""
    conn = get_sqlite_connection()
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        recent_time = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        old_time = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()

        # Recent failed (2h old)
        conn.execute(
            "INSERT INTO outbox_events (event_type, payload, retry_count, status, last_error, next_retry_at, created_at, updated_at) "
            "VALUES ('RECENT_FAIL', '{}', 10, 'FAILED', 'Deadlock', ?, ?, ?)",
            (recent_time, recent_time, recent_time),
        )
        # Old failed (72h old)
        conn.execute(
            "INSERT INTO outbox_events (event_type, payload, retry_count, status, last_error, next_retry_at, created_at, updated_at) "
            "VALUES ('OLD_FAIL', '{}', 10, 'FAILED', 'Old error', ?, ?, ?)",
            (old_time, old_time, old_time),
        )
        # Completed event
        conn.execute(
            "INSERT INTO outbox_events (event_type, payload, retry_count, status, next_retry_at, created_at, updated_at) "
            "VALUES ('DONE', '{}', 0, 'COMPLETED', ?, ?, ?)",
            (now_iso, now_iso, now_iso),
        )
        conn.commit()
    finally:
        conn.close()

    replayed = replay_failed_outbox_events(max_age_hours=48)
    assert replayed == 1

    conn = get_sqlite_connection()
    try:
        rows = conn.execute("SELECT event_type, status, retry_count FROM outbox_events ORDER BY id ASC").fetchall()
        status_map = {r["event_type"]: (r["status"], r["retry_count"]) for r in rows}
        assert status_map["RECENT_FAIL"] == ("PENDING", 0)
        assert status_map["OLD_FAIL"] == ("FAILED", 10)
        assert status_map["DONE"] == ("COMPLETED", 0)
    finally:
        conn.close()


def test_outbox_worker_replay_dead_letters():
    """Verify OutboxWorker programmatically replays dead letters."""
    async def _run():
        worker = OutboxWorker(poll_interval_seconds=0.05)
        ev_id = enqueue_outbox_event("SAMPLE", {"id": 1})
        mark_outbox_event_failed(ev_id, "Simulated network failure")

        stats = get_outbox_stats()
        assert stats["FAILED"] == 1

        replayed = await worker.replay_dead_letters(max_age_hours=48)
        assert replayed == 1

        stats_after = get_outbox_stats()
        assert stats_after["FAILED"] == 0
        assert stats_after["PENDING"] == 1

    asyncio.run(_run())


def test_admin_outbox_slash_commands():
    """Verify admin_outbox_status and admin_outbox_retry slash commands with officer access."""
    async def _run():
        import discord
        from cogs.backup_maintenance import BackupMaintenanceCog

        mock_bot = MagicMock()
        cog = BackupMaintenanceCog(mock_bot)
        cog.daily_backup_loop.cancel()

        # Enqueue and fail an event to test status and retry
        ev_id = enqueue_outbox_event("COMMAND_TEST", {"action": "sync"})
        mark_outbox_event_failed(ev_id, "Upstream HTTP 503")

        # Mock officer interaction
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()

        with patch("cogs.backup_maintenance.is_officer", return_value=True):
            # 1. Test admin_outbox_status
            await cog.admin_outbox_status.callback(cog, interaction)
            interaction.response.defer.assert_awaited_once()
            interaction.followup.send.assert_awaited_once()
            status_embed = interaction.followup.send.call_args[1]["embed"]
            assert "Outbox Queue" in status_embed.title
            assert any(f.name == "🚨 Failed (Dead Letters)" and "`1`" in f.value for f in status_embed.fields)

            # Reset mocks
            interaction.response.defer.reset_mock()
            interaction.followup.send.reset_mock()

            # 2. Test admin_outbox_retry
            await cog.admin_outbox_retry.callback(cog, interaction, max_age_hours=48)
            interaction.response.defer.assert_awaited_once()
            interaction.followup.send.assert_awaited_once()
            retry_embed = interaction.followup.send.call_args[1]["embed"]
            assert "Outbox Dead-Letter Replay" in retry_embed.title
            assert "Successfully re-queued **1** failed event(s)" in retry_embed.description

        # Non-officer denial test
        interaction.response.send_message = AsyncMock()
        with patch("cogs.backup_maintenance.is_officer", return_value=False):
            await cog.admin_outbox_status.callback(cog, interaction)
            interaction.response.send_message.assert_awaited_once()
            assert "Access Denied" in interaction.response.send_message.call_args[0][0]

    asyncio.run(_run())

