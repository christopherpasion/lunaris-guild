import asyncio
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord

import database
from cogs.guild_auction import GuildAuction


@pytest.fixture
def isolated_sync_db(tmp_path, monkeypatch):
    import db

    db_file = tmp_path / "test_step_1_4c_sync.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    db.initialize_all_databases(raise_on_error=True)
    return db_file


@pytest.fixture
def auction_cog():
    import sys
    import cogs
    import cogs.guild_auction as ga_mod

    setattr(cogs, "guild_auction", ga_mod)
    sys.modules["cogs.guild_auction"] = ga_mod

    bot = MagicMock()
    bot.loop = MagicMock()
    bot.user = MagicMock()
    bot.wait_until_ready = AsyncMock()
    with patch("discord.ext.tasks.Loop.start"):
        cog = ga_mod.GuildAuction(bot)
    return cog


def _make_mock_gspread_sheet(all_values, db_igns=None):
    ws = MagicMock()
    ws.get_all_values.return_value = all_values
    ws.batch_update = MagicMock()
    ws.update = MagicMock()

    db_ws = MagicMock()
    db_ws.get_values.return_value = [[ign] for ign in (db_igns or ["WebPilotA", "WebPilotB", "AlphaBidder", "BravoBidder"])]

    sh = MagicMock()

    def _get_ws(name):
        if name == "DB":
            return db_ws
        return ws

    sh.worksheet.side_effect = _get_ws
    gc = MagicMock()
    gc.open_by_key.return_value = sh
    return gc, ws, db_ws


def test_b10_f01_web_bids_ingested_unsynced_and_exported_not_cancelled(isolated_sync_db, auction_cog):
    """
    B10-F01:
    - Web-submitted bids are ingested with sheet_synced = 0.
    - _sync_sheets_worker does NOT soft-delete them as 'Cancelled (Removed from Sheet)';
      instead it appends them to Google Sheets and marks them sheet_synced = 1 after ws.update succeeds.
    """
    inserted = database.insert_web_auction_requests_if_missing([
        {
            "request_id": "web-1001-1",
            "ign": "WebPilotA",
            "category": "Card",
            "item": "Ghostring Card",
            "canonical_item": "Ghostring Card",
            "unit_label": "1/1",
            "status": "Pending",
            "created_at": "2026-10-10T08:30:00.000Z",
            "updated_at": "2026-10-10T08:30:00.000Z",
        }
    ])
    assert inserted == 1

    rec_before = database.get_auction_request_by_id("web-1001-1")
    assert rec_before["sheet_synced"] == 0
    assert rec_before["status"] == "Pending"
    assert rec_before["created_at"] == "2026-10-10 08:30:00"

    sheet_rows = [
        ["Timestamp", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"]
    ]
    gc, ws, _ = _make_mock_gspread_sheet(sheet_rows)
    unsynced = database.get_unsynced_auction_requests(limit=50)
    assert len(unsynced) == 1

    with patch("services.sheets.get_gspread_client", return_value=gc):
        with patch("cogs.guild_auction.update_auction_request_status_in_supabase"):
            auction_cog._sync_sheets_worker(unsynced, "Guild Auction")

    ws.update.assert_called_once()
    appended_values = ws.update.call_args.kwargs["values"]
    assert len(appended_values) == 1
    assert appended_values[0][6] == "web-1001-1"
    assert appended_values[0][5] == "Pending"

    rec_after = database.get_auction_request_by_id("web-1001-1")
    assert rec_after["status"] == "Pending"
    assert rec_after["sheet_synced"] == 1


def test_b10_f02_and_f03_cursor_pagination_and_bidirectional_status_reconciliation(isolated_sync_db, auction_cog):
    """
    B10-F02 & B10-F03:
    - Cursor pagination fetches all >50 pending web bids across multiple pages without starvation.
    - Newer remote status updates (e.g. web portal cancellation) update synced SQLite rows and mark sheet_synced = 0.
    - Stale remote timestamps or unsynced local changes (sheet_synced = 0) are NEVER overwritten by stale remote state.
    """
    # Create 65 web rows across 2 pages (50 + 15)
    all_remote_rows = [
        {
            "request_id": f"web-page-{i:03d}",
            "ign": "WebPilotA",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "status": "Pending",
            "message_link": "",
            "created_at": f"2026-10-11T10:{i // 60:02d}:{i % 60:02d}Z",
            "updated_at": f"2026-10-11T10:{i // 60:02d}:{i % 60:02d}Z",
        }
        for i in range(65)
    ]

    calls = []

    def _mock_fetch(limit=50, after_updated_at=None, after_request_id=None, include_status_updates=False):
        calls.append((limit, after_updated_at, after_request_id, include_status_updates))
        if after_updated_at is None:
            return all_remote_rows[:limit]
        filtered = [
            r for r in all_remote_rows
            if (r["updated_at"], r["request_id"]) > (after_updated_at, after_request_id or "")
        ]
        return filtered[:limit]

    with patch("cogs.guild_auction.fetch_pending_web_auction_requests", side_effect=_mock_fetch):
        total = auction_cog._ingest_web_auction_requests_paginated(page_size=50)

    assert total == 65
    assert len(calls) == 2
    assert database.get_auction_request_by_id("web-page-000") is not None
    assert database.get_auction_request_by_id("web-page-064") is not None

    # Mark web-page-000 and web-page-001 as synced to sheet
    database.mark_auction_requests_synced(["web-page-000", "web-page-001"])
    assert database.get_auction_request_by_id("web-page-000")["sheet_synced"] == 1

    # 1. Newer remote cancellation on web-page-000 updates SQLite and flags sheet_synced = 0
    database.insert_web_auction_requests_if_missing([
        {
            **all_remote_rows[0],
            "status": "Cancelled",
            "updated_at": "2026-10-11T12:00:00Z",
        }
    ])
    r0 = database.get_auction_request_by_id("web-page-000")
    assert r0["status"] == "Cancelled"
    assert r0["sheet_synced"] == 0

    # 2. Stale remote 'Pending' with older updated_at must NOT overwrite newer local state
    database.mark_auction_requests_synced(["web-page-000"])
    database.insert_web_auction_requests_if_missing([
        {
            **all_remote_rows[0],
            "status": "Pending",
            "updated_at": "2026-10-11T11:00:00Z",  # older than 12:00:00
        }
    ])
    assert database.get_auction_request_by_id("web-page-000")["status"] == "Cancelled"


def test_b10_f04_batch_update_failure_does_not_mark_synced(isolated_sync_db, auction_cog):
    """
    B10-F04:
    - If ws.batch_update fails, modified existing rows remain sheet_synced = 0 so reverse sync
      does NOT overwrite local SQLite state on the next cycle.
    - If ws.update (append) succeeds in the same run, only the appended rows are marked sheet_synced = 1.
    """
    # Existing row on sheet that was locally cancelled (sheet_synced = 0)
    database.save_auction_request_units([
        {
            "request_id": "5001-1-1",
            "message_id": 5001,
            "user_id": 1001,
            "ign": "AlphaBidder",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Cancelled",
            "message_link": "https://discord.com/5001",
            "created_at": "2026-10-12 09:00:00",
            "updated_at": "2026-10-12 09:30:00",
            "sheet_synced": 0,
        },
        {
            "request_id": "5002-1-1",
            "message_id": 5002,
            "user_id": 1002,
            "ign": "BravoBidder",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/5002",
            "created_at": "2026-10-12 09:05:00",
            "updated_at": "2026-10-12 09:05:00",
            "sheet_synced": 0,
        },
    ])

    # Sheet still shows 5001-1-1 as 'Pending', and does not have 5002-1-1 yet
    sheet_rows = [
        ["Timestamp", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"],
        ["2026-10-12 09:00:00", "AlphaBidder", "Card", "Dracula Card", "1/1", "Pending", "5001-1-1", "https://discord.com/5001"],
    ]
    gc, ws, _ = _make_mock_gspread_sheet(sheet_rows)
    ws.batch_update.side_effect = RuntimeError("Google Sheets API 503 Unavailable")

    unsynced = database.get_unsynced_auction_requests(limit=50)
    with patch("services.sheets.get_gspread_client", return_value=gc):
        with patch("cogs.guild_auction.update_auction_request_status_in_supabase"):
            auction_cog._sync_sheets_worker(unsynced, "Guild Auction")

    # 5001-1-1 batch_update failed -> MUST remain sheet_synced = 0 and status = 'Cancelled'!
    r_failed = database.get_auction_request_by_id("5001-1-1")
    assert r_failed["status"] == "Cancelled"
    assert r_failed["sheet_synced"] == 0

    # 5002-1-1 ws.update (append) succeeded -> marked sheet_synced = 1!
    r_appended = database.get_auction_request_by_id("5002-1-1")
    assert r_appended["sheet_synced"] == 1

    # Now retry cycle where ws.batch_update succeeds:
    # Because 5001-1-1 stayed sheet_synced = 0, reverse sync does NOT overwrite 'Cancelled' with sheet's 'Pending',
    # and batch_update pushes 'Cancelled' to the sheet and marks 5001-1-1 sheet_synced = 1!
    ws.batch_update.side_effect = None
    unsynced_retry = database.get_unsynced_auction_requests(limit=50)
    with patch("services.sheets.get_gspread_client", return_value=gc):
        with patch("cogs.guild_auction.update_auction_request_status_in_supabase"):
            auction_cog._sync_sheets_worker(unsynced_retry, "Guild Auction")

    r_retried = database.get_auction_request_by_id("5001-1-1")
    assert r_retried["status"] == "Cancelled"
    assert r_retried["sheet_synced"] == 1


def test_b10_f05_utc_timestamp_normalization_in_discord_and_web(isolated_sync_db, auction_cog):
    """
    B10-F05:
    - Discord message created_at is stored in canonical UTC ('%Y-%m-%d %H:%M:%S'), not UTC+8.
    - Web ISO-8601 timestamps ('Z' or '+08:00') normalize to the same UTC format.
    """
    async def _run():
        msg = MagicMock(spec=discord.Message)
        msg.id = 6001
        msg.jump_url = "https://discord.com/channels/1/2/6001"
        msg.created_at = datetime(2026, 10, 15, 10, 0, 0, tzinfo=timezone.utc)
        msg.author = MagicMock(spec=discord.Member)
        msg.author.id = 3001
        msg.author.bot = False
        msg.content = "Category: Card\nItem: Orc Hero Card\nQty: 1"
        msg.channel = MagicMock()
        msg.add_reaction = AsyncMock()
        msg.remove_reaction = AsyncMock()

        with patch.object(auction_cog, "_resolve_member_identity", return_value=("AlphaBidder", "Main")):
            with patch.object(auction_cog, "sync_to_sheets", new_callable=AsyncMock):
                with patch.object(auction_cog, "trigger_sticky"):
                    with patch("cogs.guild_auction.sync_auction_requests_to_supabase"):
                        await auction_cog._process_auction_message(msg)

    asyncio.run(_run())
    discord_rec = database.get_auction_request_by_id("6001-1-1")
    assert discord_rec is not None
    # Strictly UTC 10:00:00, NOT 18:00:00 (UTC+8)
    assert discord_rec["created_at"] == "2026-10-15 10:00:00"

    # Normalize +08:00 timestamp -> converts to UTC
    assert database.normalize_utc_timestamp("2026-10-15T18:05:00+08:00") == "2026-10-15 10:05:00"
    assert database.normalize_utc_timestamp("2026-10-15T10:05:00.456Z") == "2026-10-15 10:05:00"


def test_b10_f06_and_f09_sheet_award_rotates_queue_and_quarantines_duplicate_ids(isolated_sync_db, auction_cog):
    """
    B10-F06 & B10-F09:
    - Awarding a unit in Google Sheets routes through award_auction_unit_direct, rotating the
      winner's remaining pending units behind other waiting bidders and syncing the rotated timestamp.
    - Duplicate Request IDs on the Google Sheet are quarantined and skipped without creating
      '-dup{row}' phantom records in SQLite.
    """
    database.save_auction_request_units([
        {
            "request_id": "7001-1-1",
            "message_id": 7001,
            "user_id": 4001,
            "ign": "AlphaBidder",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/7001",
            "created_at": "2026-10-16 10:00:00",
            "updated_at": "2026-10-16 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "7001-1-2",
            "message_id": 7001,
            "user_id": 4001,
            "ign": "AlphaBidder",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/7001",
            "created_at": "2026-10-16 10:00:00",
            "updated_at": "2026-10-16 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "7002-1-1",
            "message_id": 7002,
            "user_id": 4002,
            "ign": "BravoBidder",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/7002",
            "created_at": "2026-10-16 10:05:00",
            "updated_at": "2026-10-16 10:05:00",
            "sheet_synced": 1,
        },
    ])

    # Officer marks 7001-1-1 as 'Awarded' on row 2, and accidentally pasted a duplicate '7001-1-1' on row 5
    sheet_rows = [
        ["Timestamp", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"],
        ["2026-10-16 10:00:00", "AlphaBidder", "Card", "Dracula Card", "1/2", "Awarded", "7001-1-1", "https://discord.com/7001"],
        ["2026-10-16 10:00:00", "AlphaBidder", "Card", "Dracula Card", "2/2", "Pending", "7001-1-2", "https://discord.com/7001"],
        ["2026-10-16 10:05:00", "BravoBidder", "Card", "Dracula Card", "1/1", "Pending", "7002-1-1", "https://discord.com/7002"],
        ["2026-10-16 10:00:00", "AlphaBidder", "Card", "Dracula Card", "1/2", "Pending", "7001-1-1", "https://discord.com/7001"],
    ]
    gc, ws, _ = _make_mock_gspread_sheet(sheet_rows)

    with patch("services.sheets.get_gspread_client", return_value=gc):
        with patch("cogs.guild_auction.update_auction_request_status_in_supabase") as mock_sb_status:
            res = auction_cog._sync_sheets_worker([], "Guild Auction")

    assert res["changes_detected"] is True
    assert len(res["awarded_units"]) == 1
    assert res["awarded_units"][0]["request_id"] == "7001-1-1"

    # B10-F09: Duplicate row 5 was quarantined and NO '-dup5' row exists in SQLite
    assert len(res["quarantined_duplicates"]) == 1
    assert res["quarantined_duplicates"][0] == {"row": 5, "request_id": "7001-1-1"}
    assert database.get_auction_request_by_id("7001-1-1-dup5") is None

    # B10-F06: 7001-1-1 is Awarded, and sibling 7001-1-2 was rotated behind BravoBidder (7002-1-1)
    u1 = database.get_auction_request_by_id("7001-1-1")
    u2 = database.get_auction_request_by_id("7001-1-2")
    bravo = database.get_auction_request_by_id("7002-1-1")
    assert u1["status"] == "Awarded"
    assert u1["sheet_synced"] == 1
    assert u2["status"] == "Pending"
    assert u2["created_at"] > bravo["created_at"]
    # And the rotated timestamp for 7001-1-2 was batch-updated back to the sheet in the same pass!
    ws.batch_update.assert_called_once()
    assert u2["sheet_synced"] == 1
    mock_sb_status.assert_called_with("7001-1-1", "Awarded", raise_on_error=True)


def test_fetch_pending_web_auction_requests_includes_rotated_discord_siblings_and_reconciles(isolated_sync_db):
    """
    When unit 1/2 of a Discord-originated bid is awarded via Web Portal, unit 2/2 stays Pending
    with original_created_at IS NOT NULL and a rotated created_at timestamp.
    Verify fetch_pending_web_auction_requests(include_status_updates=True) queries
    original_created_at IS NOT NULL and insert_web_auction_requests_if_missing rotates SQLite!
    """
    from services.supabase_service import fetch_pending_web_auction_requests

    executed_sqls = []
    fake_cur = MagicMock()
    fake_cur.fetchall.return_value = [
        (
            "9001-1-2",
            "4001",
            "AlphaBidder",
            "Relic",
            "Blade of Oblivion: Sage",
            "Blade of Oblivion: Sage",
            "2/2",
            "Pending",
            "https://discord.com/9001",
            "2026-11-05 08:09:05+00:00",
            "2026-11-05 08:09:04+00:00",
        )
    ]
    fake_cur.execute.side_effect = lambda sql, params=None: executed_sqls.append(sql)
    fake_conn = MagicMock()
    fake_conn.cursor.return_value = fake_cur

    with patch("services.supabase_service.get_pg_connection", return_value=fake_conn):
        rows = fetch_pending_web_auction_requests(limit=50, include_status_updates=True)

    assert len(rows) == 1
    assert "original_created_at IS NOT NULL" in executed_sqls[0]

    # Seed original pre-rotation Discord bid in SQLite (synced to sheet)
    database.save_auction_request_units([
        {
            "request_id": "9001-1-2",
            "message_id": 9001,
            "user_id": 4001,
            "ign": "AlphaBidder",
            "category": "Relic",
            "item": "Blade of Oblivion: Sage",
            "canonical_item": "Blade of Oblivion: Sage",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/9001",
            "created_at": "2026-11-01 10:00:00",
            "updated_at": "2026-11-01 10:00:00",
            "sheet_synced": 1,
        }
    ])

    database.insert_web_auction_requests_if_missing(rows)
    rotated = database.get_auction_request_by_id("9001-1-2")
    assert rotated["status"] == "Pending"
    assert rotated["created_at"] == "2026-11-05 08:09:05"
    assert rotated["sheet_synced"] == 0


def test_web_ingest_high_water_mark_delta_and_hourly_resync(monkeypatch):
    """_ingest_web_auction_requests_paginated tracks high-water mark to avoid full-table re-reads."""
    import cogs.guild_auction as ga

    cog = ga.GuildAuction.__new__(ga.GuildAuction)
    calls = []
    now_clock = [1000.0]

    def fake_fetch(limit, after_updated_at=None, after_request_id=None, include_status_updates=False):
        calls.append((after_updated_at, after_request_id))
        if after_updated_at is None:
            return [{"request_id": "web-10", "updated_at": "2026-11-16T01:00:00+00:00"}]
        return []

    monkeypatch.setattr(ga, "fetch_pending_web_auction_requests", fake_fetch)
    monkeypatch.setattr(ga.database, "insert_web_auction_requests_if_missing", lambda rows: len(rows))
    monkeypatch.setattr(ga.time, "monotonic", lambda: now_clock[0])

    # 1. Initial boot poll starts from None and records high-water mark
    assert cog._ingest_web_auction_requests_paginated(page_size=50) == 1
    assert calls[0] == (None, None)

    # 2. Subsequent poll within 60 minutes starts at high-water mark (returns 0 rows)
    now_clock[0] = 1030.0
    assert cog._ingest_web_auction_requests_paginated(page_size=50) == 0
    assert calls[1] == ("2026-11-16T01:00:00+00:00", "web-10")

    # 3. After 60 minutes, performs safety full resync from None
    now_clock[0] = 4605.0
    assert cog._ingest_web_auction_requests_paginated(page_size=50) == 1
    assert calls[2] == (None, None)
