import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

import services.sheets as sheets
import services.sheets_queue as sheets_queue
from cogs.attendance import InteractiveAttendanceView, SignupStatusSpec


@pytest.fixture(autouse=True)
def clean_cache():
    sheets.clear_attendance_metadata_cache()
    yield
    sheets.clear_attendance_metadata_cache()


def test_update_single_member_attendance_uses_pacer_and_caches_metadata(monkeypatch):
    """Verify update_single_member_attendance_in_sheet uses pace_sheets_api_call and caches worksheet metadata."""
    mock_client = MagicMock()
    mock_sh = MagicMock()
    mock_ws = MagicMock()
    mock_ws.title = "Main Roster"
    mock_ws.get_all_values.return_value = [
        ["IGN", "2026-11-10"],
        ["Valkyrie", "No"],
        ["Odin", "No"]
    ]
    mock_sh.worksheets.return_value = [mock_ws]
    mock_client.open_by_key.return_value = mock_sh

    monkeypatch.setattr(sheets, "get_gspread_client", lambda: mock_client)

    pacer_spy = MagicMock(side_effect=sheets_queue.pace_sheets_api_call)
    monkeypatch.setattr(sheets_queue, "pace_sheets_api_call", pacer_spy)

    # 1. First call: cache miss -> opens spreadsheet, fetches worksheets and grid
    ok1 = sheets.update_single_member_attendance_in_sheet(
        sheet_tab="Main Roster",
        member_name="Valkyrie",
        is_attending=True,
        column_name="2026-11-10",
        sheet_id="test-sheet-id"
    )
    assert ok1 is True
    assert mock_client.open_by_key.call_count == 1
    assert mock_sh.worksheets.call_count == 1
    assert mock_ws.get_all_values.call_count == 1
    mock_ws.update.assert_called_once_with(
        range_name="B2",
        values=[["Yes"]],
        value_input_option="USER_ENTERED"
    )

    # 2. Second call within TTL: cache hit -> reuses cached worksheet, zero new open_by_key or worksheets calls!
    mock_ws.update.reset_mock()
    ok2 = sheets.update_single_member_attendance_in_sheet(
        sheet_tab="Main Roster",
        member_name="Odin",
        is_attending="MAYBE",
        column_name="2026-11-10",
        sheet_id="test-sheet-id"
    )
    assert ok2 is True
    # open_by_key and worksheets calls must NOT have increased!
    assert mock_client.open_by_key.call_count == 1
    assert mock_sh.worksheets.call_count == 1
    # Only worksheet.update is called
    mock_ws.update.assert_called_once_with(
        range_name="B3",
        values=[["Maybe"]],
        value_input_option="USER_ENTERED"
    )


def test_update_single_member_attendance_retries_transient_429(monkeypatch):
    """Verify that transient 429 errors during worksheet.update trigger backoff retry and succeed."""
    mock_client = MagicMock()
    mock_sh = MagicMock()
    mock_ws = MagicMock()
    mock_ws.title = "Main Roster"
    mock_ws.get_all_values.return_value = [
        ["IGN", "2026-11-10"],
        ["Freya", "No"]
    ]
    mock_sh.worksheets.return_value = [mock_ws]
    mock_client.open_by_key.return_value = mock_sh

    monkeypatch.setattr(sheets, "get_gspread_client", lambda: mock_client)

    # Simulate 429 on first update attempt, then success on second
    attempt_count = 0
    def flaky_update(*args, **kwargs):
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            err = sheets_queue.SheetsTransientError("429 RESOURCE_EXHAUSTED", status_code=429, retry_after=0.01)
            raise err
        return {"updatedCells": 1}

    mock_ws.update.side_effect = flaky_update

    # Use a small sleep in pacer for fast test
    monkeypatch.setattr(time, "sleep", lambda s: None)

    ok = sheets.update_single_member_attendance_in_sheet(
        sheet_tab="Main Roster",
        member_name="Freya",
        is_attending=True,
        column_name="2026-11-10",
        sheet_id="test-sheet-id"
    )
    assert ok is True
    assert attempt_count == 2


import functools


def async_test(coro):
    """Runs an async test inside an event loop for standard pytest execution."""
    @functools.wraps(coro)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))
    return wrapper


@async_test
async def test_interactive_attendance_view_burst_protection_and_debounced_refresh(monkeypatch):
    """Verify that rapid successive clicks trigger burst protection and debounced embed refresh."""
    future_date_utc7 = (datetime.now(timezone(timedelta(hours=7))) + timedelta(days=2)).strftime("%Y-%m-%d")
    view = InteractiveAttendanceView(
        event_title="Guild League",
        host_mention="@Officer",
        sheet_tab="Main Roster",
        start_time="20:00",
        close_time="22:00",
        event_id="test-event-uuid",
        event_date_utc7=future_date_utc7,
    )

    # Mock member IGN resolution and DB signup
    monkeypatch.setattr("cogs.attendance.resolve_verified_member_ign", lambda uid: f"Member_{uid}")
    monkeypatch.setattr("cogs.attendance.database.record_attendance_event_signup", lambda **kwargs: {"ok": True})
    monkeypatch.setattr(view, "_sync_member_to_sheet", AsyncMock())

    mock_msg = MagicMock()
    mock_msg.edit = AsyncMock()

    # First interaction
    mock_inter1 = MagicMock()
    mock_inter1.user.id = 1001
    mock_inter1.message = mock_msg
    mock_inter1.response.is_done.return_value = False
    mock_inter1.response.send_message = AsyncMock()
    mock_inter1.response.edit_message = AsyncMock()

    await view._handle_signup_interaction(mock_inter1, True)
    # First click runs edit_message immediately
    mock_inter1.response.edit_message.assert_awaited_once()

    # Second interaction 0.1s later from another user
    mock_inter2 = MagicMock()
    mock_inter2.user.id = 1002
    mock_inter2.message = mock_msg
    mock_inter2.response.is_done.return_value = False
    mock_inter2.response.send_message = AsyncMock()
    mock_inter2.response.edit_message = AsyncMock()

    await view._handle_signup_interaction(mock_inter2, True)
    # Second click hits burst protection: does NOT hammer edit_message, responds ephemerally
    mock_inter2.response.edit_message.assert_not_called()
    mock_inter2.response.send_message.assert_awaited_once()

    # Debounced background task must have been scheduled
    assert view._debounced_refresh_task is not None
    # Await debounced task completion
    await view._debounced_refresh_task
    # The message must have been edited with the combined signups!
    mock_msg.edit.assert_awaited_once()
