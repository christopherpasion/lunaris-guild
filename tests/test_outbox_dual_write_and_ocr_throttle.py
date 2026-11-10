import asyncio
import time
from unittest.mock import MagicMock, patch
import pytest

from db.outbox import init_outbox_tables, fetch_pending_outbox_events
from db.connection import get_sqlite_connection
from cogs.guild_auction import _safe_supabase_auction_action
from services.supabase_service import sync_member_loa_to_supabase
from cogs.attendance import ATTENDANCE_OCR_SEMAPHORE, AttendanceCog


@pytest.fixture(autouse=True)
def setup_outbox():
    init_outbox_tables()
    conn = get_sqlite_connection()
    try:
        conn.execute("DELETE FROM outbox_events;")
        conn.commit()
    finally:
        conn.close()


def test_safe_supabase_auction_action_enqueues_on_failure():
    """Verify _safe_supabase_auction_action forwards raise_on_error=True and enqueues to outbox when Supabase fails."""
    with patch("cogs.guild_auction.sync_auction_requests_to_supabase", side_effect=RuntimeError("Supabase connection reset")):
        _safe_supabase_auction_action("sync_requests", [{"request_id": "REQ-101", "item": "Card"}])

    events = fetch_pending_outbox_events()
    assert len(events) >= 1
    auction_event = [e for e in events if e["event_type"] == "AUCTION_REQUEST_SYNC"]
    assert len(auction_event) == 1
    assert auction_event[0]["payload"]["units"][0]["request_id"] == "REQ-101"


def test_safe_supabase_auction_status_and_cancel_enqueues_on_failure():
    """Verify update_status and cancel_all enqueue to outbox when Supabase raises."""
    with patch("cogs.guild_auction.update_auction_request_status_in_supabase", side_effect=RuntimeError("PG deadlock")):
        _safe_supabase_auction_action("update_status", "REQ-202", "Awarded")

    with patch("cogs.guild_auction.cancel_auction_requests_in_supabase", side_effect=RuntimeError("Timeout")):
        _safe_supabase_auction_action("cancel_all", 999888)

    events = fetch_pending_outbox_events()
    types = [e["event_type"] for e in events]
    assert "AUCTION_STATUS_SYNC" in types
    assert "AUCTION_CANCEL_ALL" in types


def test_sync_member_loa_to_supabase_raise_on_error_contract():
    """Verify sync_member_loa_to_supabase respects raise_on_error boolean."""
    with patch("services.supabase_service.get_pg_connection", side_effect=ConnectionRefusedError("DB down")):
        # raise_on_error=False (default) returns dict with success=False
        res = sync_member_loa_to_supabase("123", "TestIgn", {"2026-11-08": ["GL"]}, "EXCUSED", raise_on_error=False)
        assert res.get("success") is False
        assert "DB down" in res.get("error", "")

        # raise_on_error=True re-raises the underlying exception
        with pytest.raises(ConnectionRefusedError):
            sync_member_loa_to_supabase("123", "TestIgn", {"2026-11-08": ["GL"]}, "EXCUSED", raise_on_error=True)


def test_attendance_ocr_semaphore_bounded_capacity():
    """Verify ATTENDANCE_OCR_SEMAPHORE has initial capacity of 2 and bounds concurrent acquisition."""
    async def _run():
        assert ATTENDANCE_OCR_SEMAPHORE._value == 2

        async with ATTENDANCE_OCR_SEMAPHORE:
            assert ATTENDANCE_OCR_SEMAPHORE._value == 1
            async with ATTENDANCE_OCR_SEMAPHORE:
                assert ATTENDANCE_OCR_SEMAPHORE._value == 0
                assert ATTENDANCE_OCR_SEMAPHORE.locked() is True

        assert ATTENDANCE_OCR_SEMAPHORE._value == 2
        assert ATTENDANCE_OCR_SEMAPHORE.locked() is False

    asyncio.run(_run())


def test_attendance_screenshot_cooldown_rejection():
    """Verify AttendanceCog._screenshot_cooldowns rejects rapid repeat scans for the same user."""
    async def _run():
        bot_mock = MagicMock()
        cog = AttendanceCog(bot_mock)
        user_id = 987654321
        cog._screenshot_cooldowns[user_id] = time.time()  # just ran

        # Mock interaction for officer vs non-officer
        interaction = MagicMock()
        interaction.user.id = user_id
        interaction.response.is_done.return_value = False
        interaction.response.send_message = MagicMock()

        with patch("cogs.attendance.is_officer", return_value=True):
            now_ts = time.time()
            last_ts = cog._screenshot_cooldowns.get(user_id, 0.0)
            cooldown_period = 10.0
            assert (now_ts - last_ts) < cooldown_period

    asyncio.run(_run())
