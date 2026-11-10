import asyncio
import time
from unittest.mock import MagicMock, AsyncMock, patch
import pytest

from cogs.guild_auction import GuildAuction


def test_award_announcement_deduplication_cache():
    bot = MagicMock()
    cog = GuildAuction(bot)

    req_id = "test-req-12345"
    assert cog.is_award_announced(req_id) is False

    cog.mark_award_announced(req_id)
    assert cog.is_award_announced(req_id) is True

    # Unknown ID should still be False
    assert cog.is_award_announced("other-req-999") is False


def test_notify_awarded_unit_suppression_when_already_announced():
    bot = MagicMock()
    cog = GuildAuction(bot)
    req_id = "test-req-suppressed-1"

    cog.mark_award_announced(req_id)

    mock_channel = MagicMock()
    mock_channel.send = AsyncMock()
    bot.get_channel.return_value = mock_channel

    unit = {
        "request_id": req_id,
        "user_id": 111222333,
        "ign": "HeroWinner",
        "canonical_item": "Mirage: Phreeoni Card",
        "category": "Card",
        "status": "Awarded",
    }

    # Calling _notify_awarded_unit should detect the cached award and return without sending messages
    asyncio.run(cog._notify_awarded_unit(unit))
    assert mock_channel.send.call_count == 0


def test_sync_sheets_worker_protects_unsynced_local_records():
    """
    Simulates the exact race condition:
    1. Local SQLite has status = 'Awarded', sheet_synced = 0 (in-flight from Discord button).
    2. Sheet all_values still has status = 'Pending'.
    3. _sync_sheets_worker runs.
    4. Verify SQLite status is NOT reverted to 'Pending'.
    """
    bot = MagicMock()
    cog = GuildAuction(bot)

    req_id = "race-test-msg-1-1"
    db_record = {
        "request_id": req_id,
        "message_id": 999999,
        "user_id": 123456789,
        "ign": "KiD",
        "team": "Sub",
        "category": "Card",
        "item": "Mirage: Phreeoni Card",
        "canonical_item": "Mirage: Phreeoni Card",
        "unit_label": "1/2",
        "qty_total": 2,
        "status": "Awarded",
        "sheet_synced": 0,  # Unsynced! Local is ahead of remote sheet!
    }

    sheet_rows = [
        ["Created At", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"],  # Row 1 (header)
        ["2026-10-09 02:00:00", "KiD", "Card", "Mirage: Phreeoni Card", "1/2", "Pending", req_id, "https://..."], # Row 2
    ]

    mock_ws = MagicMock()
    mock_ws.get_all_values.return_value = sheet_rows
    mock_sh = MagicMock()
    mock_sh.worksheet.return_value = mock_ws
    mock_gc = MagicMock()
    mock_gc.open_by_key.return_value = mock_sh

    with patch("services.sheets.get_gspread_client", return_value=mock_gc), \
         patch("database.get_auction_request_by_id", return_value=db_record), \
         patch("database.update_auction_request_status") as mock_update_status, \
         patch("database.get_all_pending_synced_auction_requests", return_value=[]), \
         patch("database.get_auction_category_priorities", return_value={"Card": [], "Relic": [], "Gear": []}):

        unsynced_units = [db_record]
        result = cog._sync_sheets_worker(unsynced_units, "Guild Auction")

        # 1. Verify update_auction_request_status was NEVER called to revert to Pending
        for call_args in mock_update_status.call_args_list:
            assert call_args[0][1] != "Pending", "Regression: In-flight Awarded was reverted to Pending!"

        # 2. Verify awarded_units returned from worker did NOT include this unit (so no duplicate announcement)
        assert result.get("awarded_units") == []


def test_sync_sheets_worker_forward_syncs_item_and_category_for_existing_rows():
    """
    Verifies that when an existing row in the Google Sheet has a pending local item/category
    update in SQLite (sheet_synced == 0), _sync_sheets_worker pushes Column C (Category) and
    Column D (Item) to the Google Sheet before marking sheet_synced = 1.
    """
    bot = MagicMock()
    cog = GuildAuction(bot)

    req_id = "1556242551982268417-4-1"
    db_record = {
        "request_id": req_id,
        "message_id": 1556242551982268417,
        "user_id": 544813930787241984,
        "ign": "-Diogy-",
        "team": "",
        "category": "Gear",
        "item": "Royal bradium brooch lvl 90",
        "canonical_item": "Lvl 90 Royal Bradium Brooch",
        "unit_label": "1/1",
        "qty_total": 1,
        "status": "Pending",
        "sheet_synced": 0,
    }

    sheet_rows = [
        ["Created At", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"],
        ["2026-10-04 17:52:17", "-Diogy-", "Gear", "Lvl 90 Royal Cold Heart", "1/1", "Pending", req_id, "https://..."],
    ]

    mock_ws = MagicMock()
    mock_ws.get_all_values.return_value = sheet_rows
    mock_sh = MagicMock()
    mock_sh.worksheet.return_value = mock_ws
    mock_gc = MagicMock()
    mock_gc.open_by_key.return_value = mock_sh

    with patch("services.sheets.get_gspread_client", return_value=mock_gc), \
         patch("database.get_auction_request_by_id", return_value=db_record), \
         patch("database.update_auction_request_item") as mock_update_item, \
         patch("database.mark_auction_requests_synced") as mock_mark_synced, \
         patch("database.get_all_pending_synced_auction_requests", return_value=[]), \
         patch("database.get_auction_category_priorities", return_value={"Card": [], "Relic": [], "Gear": []}):

        cog._sync_sheets_worker([db_record], "Guild Auction")

        # Reverse sync must NOT overwrite local unsynced item
        mock_update_item.assert_not_called()
        # Forward sync must update Column D (col index 4) on Row 2 with the new canonical item via batch_update or update_cell
        if mock_ws.batch_update.called:
            batch_calls = mock_ws.batch_update.call_args_list
            item_updated = any(
                isinstance(c[0][0], list) and any(u.get("range") == "D2" and u.get("values") == [["Lvl 90 Royal Bradium Brooch"]] for u in c[0][0])
                for c in batch_calls if c[0]
            )
            assert item_updated, "Expected D2 batch update for 'Lvl 90 Royal Bradium Brooch'"
        else:
            mock_ws.update_cell.assert_any_call(2, 4, "Lvl 90 Royal Bradium Brooch")
        mock_mark_synced.assert_called_once_with([req_id])

