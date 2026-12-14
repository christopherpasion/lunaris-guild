"""
Unit tests for the LUNARIS Auction Watchdog active-ledger parity check
in services/roster_reconciliation.py.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from services import roster_reconciliation as rr


def _mock_sheet_and_pg(sheet_rows, db_rows):
    """Helper returning mocked gspread client and psycopg2 connection."""
    mock_ws = MagicMock()
    mock_ws.get_all_values.return_value = [
        ["Timestamp", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"]
    ] + sheet_rows

    mock_sh = MagicMock()
    mock_sh.worksheet.return_value = mock_ws

    mock_client = MagicMock()
    mock_client.open_by_key.return_value = mock_sh

    mock_cur = MagicMock()
    mock_cur.fetchall.return_value = db_rows
    mock_cur.__enter__.return_value = mock_cur
    mock_cur.__exit__.return_value = False

    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    return mock_client, mock_conn


def test_watchdog_ignores_cancelled_rows_in_supabase_only():
    sheet_rows = [
        ["2026-12-13 10:00:00", "Alice", "Chest", "Ymir's Radiant Orange Chest", "1/1", "Pending", "req-1", ""],
        ["2026-12-13 10:01:00", "Bob", "Card", "Mirage: Dracula Card", "1/1", "Awarded", "req-2", ""],
        ["2026-12-13 10:02:00", "Charlie", "Gear", "Lvl 90 Royal Cold Heart", "1/1", "Cancelled", "req-3", ""],
        ["2026-12-13 10:03:00", "TestBot", "Chest", "Ymir's Radiant Orange Chest", "1/1", "Pending", "stg-test-1", ""],
    ]
    # Supabase has req-1 (Pending), req-2 (Awarded) — Cancelled rows are filtered by SQL WHERE,
    # and even if returned by a mock cursor they are ignored by _normalize_active_auction_status.
    db_rows = [
        ("req-1", "Pending"),
        ("req-2", "Awarded"),
        ("req-cancelled-only-in-db", "Cancelled (Removed from Sheet)"),
    ]
    mock_client, mock_conn = _mock_sheet_and_pg(sheet_rows, db_rows)
    mock_alert = AsyncMock(return_value=True)

    with patch("services.sheets.get_gspread_client", return_value=mock_client), \
         patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.alert_service.send_officer_alert", mock_alert):
        res = asyncio.run(rr.verify_auction_queue_alignment())

    assert res["in_sync"] is True
    assert res["delta"] == 0
    assert res["sheet_count"] == 2
    assert res["db_count"] == 2
    assert res["missing_from_sheet"] == []
    assert res["missing_from_db"] == []
    assert res["status_mismatches"] == []
    mock_alert.assert_not_awaited()


def test_watchdog_detects_active_row_missing_from_sheet():
    sheet_rows = [
        ["2026-12-13 10:00:00", "Alice", "Chest", "Ymir's Radiant Orange Chest", "1/1", "Pending", "req-1", ""],
    ]
    db_rows = [
        ("req-1", "Pending"),
        ("1581621695897149512-1-1", "Pending"),
    ]
    mock_client, mock_conn = _mock_sheet_and_pg(sheet_rows, db_rows)
    mock_alert = AsyncMock(return_value=True)

    with patch("services.sheets.get_gspread_client", return_value=mock_client), \
         patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.alert_service.send_officer_alert", mock_alert):
        res = asyncio.run(rr.verify_auction_queue_alignment())

    assert res["in_sync"] is False
    assert res["delta"] == 1
    assert res["missing_from_sheet"] == ["1581621695897149512-1-1"]
    mock_alert.assert_awaited_once()
    kwargs = mock_alert.call_args.kwargs
    field_values = " ".join(f["value"] for f in kwargs["fields"])
    assert "1581621695897149512-1-1" in field_values


def test_watchdog_detects_status_mismatch_even_when_counts_match():
    sheet_rows = [
        ["2026-12-13 10:00:00", "Alice", "Chest", "Ymir's Radiant Orange Chest", "1/1", "Pending", "req-1", ""],
    ]
    db_rows = [
        ("req-1", "Awarded"),
    ]
    mock_client, mock_conn = _mock_sheet_and_pg(sheet_rows, db_rows)
    mock_alert = AsyncMock(return_value=True)

    with patch("services.sheets.get_gspread_client", return_value=mock_client), \
         patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.alert_service.send_officer_alert", mock_alert):
        res = asyncio.run(rr.verify_auction_queue_alignment())

    assert res["in_sync"] is False
    assert res["delta"] == 1
    assert res["status_mismatches"] == ["req-1"]
    mock_alert.assert_awaited_once()


def test_watchdog_detects_symmetric_drift_when_counts_match():
    sheet_rows = [
        ["2026-12-13 10:00:00", "Alice", "Chest", "Ymir's Radiant Orange Chest", "1/1", "Pending", "req-only-sheet", ""],
    ]
    db_rows = [
        ("req-only-db", "Pending"),
    ]
    mock_client, mock_conn = _mock_sheet_and_pg(sheet_rows, db_rows)
    mock_alert = AsyncMock(return_value=True)

    with patch("services.sheets.get_gspread_client", return_value=mock_client), \
         patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
         patch("services.alert_service.send_officer_alert", mock_alert):
        res = asyncio.run(rr.verify_auction_queue_alignment())

    assert res["in_sync"] is False
    assert res["delta"] == 2
    assert res["missing_from_sheet"] == ["req-only-db"]
    assert res["missing_from_db"] == ["req-only-sheet"]
    mock_alert.assert_awaited_once()
