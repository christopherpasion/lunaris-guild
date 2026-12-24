from unittest.mock import MagicMock, patch

import database
import db.members as members_db
from cogs.guild_auction import GuildAuction
from services import sheets as sheets_service
from services import supabase_service


def test_fetch_pending_web_auction_requests_includes_renamed_discord_pending_rows(monkeypatch):
    executed = []

    class FakeCursor:
        def execute(self, sql, params=()):
            executed.append((sql, params))

        def fetchall(self):
            return []

        def close(self):
            pass

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    monkeypatch.setattr(supabase_service, "get_pg_connection", lambda: FakeConn())

    supabase_service.fetch_pending_web_auction_requests(
        limit=50,
        after_updated_at="2026-12-22T00:00:00Z",
        after_request_id="",
        include_status_updates=True,
    )
    assert len(executed) == 1
    sql_sent = executed[0][0]
    assert "status = 'Pending' AND updated_at IS NOT NULL AND updated_at > created_at" in sql_sent


def test_insert_web_auction_requests_if_missing_reconciles_website_ign_rename(tmp_path, monkeypatch):
    test_db = tmp_path / "test_web_ign_rename.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()
    database.init_auction_tables()

    # Seed an already-synced Pending bid under old IGN
    database.save_auction_request_units([
        {
            "request_id": "1580816038168371344-1-1",
            "message_id": 1580816038168371344,
            "user_id": 1528807526366187619,
            "ign": "Kirbyyy",
            "category": "Chest",
            "item": "Ymir's Radiant Orange Chest",
            "canonical_item": "Ymir's Radiant Orange Chest",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-12-13 15:13:30",
            "updated_at": "2026-12-13 15:13:30",
            "sheet_synced": 1,
        }
    ])

    # Website rename cascades IGN in Supabase without changing status or created_at
    database.insert_web_auction_requests_if_missing([
        {
            "request_id": "1580816038168371344-1-1",
            "user_id": "1528807526366187619",
            "ign": "Kirbeezlemon",
            "category": "Chest",
            "item": "Ymir's Radiant Orange Chest",
            "canonical_item": "Ymir's Radiant Orange Chest",
            "unit_label": "1/1",
            "status": "Pending",
            "created_at": "2026-12-13T15:13:30Z",
            "updated_at": "2026-12-22T15:28:03Z",
        }
    ])

    rec = database.get_auction_request_by_id("1580816038168371344-1-1")
    assert rec is not None
    assert rec["ign"] == "Kirbeezlemon"
    assert rec["status"] == "Pending"
    assert rec["sheet_synced"] == 0  # Marked dirty so bot pushes new IGN to Google Sheets Col B!


def test_sync_sheets_worker_refuses_to_revert_renamed_ign_and_heals_sheet_forward(tmp_path, monkeypatch):
    test_db = tmp_path / "test_anti_revert.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()
    database.init_auction_tables()

    uid = 581410595325214731
    req_id = "web-1795781031781-1-fa985f"

    database.execute_query(
        "INSERT OR REPLACE INTO member_profiles (user_id, ign, previous_ign, updated_at) VALUES (?, ?, ?, ?)",
        (uid, "Teytacool", "Tey", "2026-12-19 22:17:27"),
        commit=True,
    )
    database.set_setting(f"user_ign_map_{uid}", "Teytacool")

    database.save_auction_request_units([
        {
            "request_id": req_id,
            "message_id": 0,
            "user_id": uid,
            "ign": "Teytacool",
            "category": "Relic",
            "item": "Blade of Oblivion: Omniverse",
            "canonical_item": "Blade of Oblivion: Omniverse",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-11-27 12:03:51",
            "updated_at": "2026-12-19 22:17:27",
            "sheet_synced": 1,
        }
    ])

    # Google Sheet still holds stale 'Tey' in Col B AND stale 'Tey' in Priority Col Q (index 16)
    header = ["Created At", "IGN", "Category", "Item", "Unit", "Status", "Request ID", "Link"] + [""] * 7 + [
        "Cards", "Relics", "Gear", "Chests", "Materials"
    ]
    row2 = [
        "2026-11-27 12:03:51", "Tey", "Relic", "Blade of Oblivion: Omniverse", "1/1", "Pending", req_id, ""
    ] + [""] * 7 + ["", "Tey", "", "", ""]

    mock_ws = MagicMock()
    mock_ws.get_all_values.return_value = [header, row2]
    mock_sh = MagicMock()
    mock_sh.worksheet.side_effect = lambda name: mock_ws if name == "Guild Auction" else MagicMock(get_values=MagicMock(return_value=[["Teytacool"]]))
    mock_gc = MagicMock()
    mock_gc.open_by_key.return_value = mock_sh

    cog = GuildAuction(MagicMock())
    with patch("services.sheets.get_gspread_client", return_value=mock_gc):
        cog._sync_sheets_worker([], "Guild Auction")

    # 1. SQLite IGN must remain Teytacool (never reverted to stale 'Tey')
    rec = database.get_auction_request_by_id(req_id)
    assert rec["ign"] == "Teytacool"

    # 2. Priority list ingested into SQLite must canonicalize 'Tey' -> 'Teytacool'
    prios = database.get_auction_category_priorities()
    assert prios["Relic"] == ["Teytacool"]

    # 3. Google Sheet batch_update must heal both Q2 (priority) and B2 (bidder IGN) to 'Teytacool'
    batch_payloads = [c[0][0] for c in mock_ws.batch_update.call_args_list if c[0] and isinstance(c[0][0], list)]
    flattened = [item for sublist in batch_payloads for item in sublist]
    assert {"range": "Q2", "values": [["Teytacool"]]} in flattened
    assert {"range": "B2", "values": [["Teytacool"]]} in flattened


def test_sync_member_name_change_updates_pending_and_unlinked_bids_preserving_history(tmp_path, monkeypatch):
    test_db = tmp_path / "test_scoped_rename.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()
    database.init_auction_tables()

    uid = 414007477315698690
    database.save_auction_request_units([
        {
            "request_id": "pending-linked-1",
            "message_id": 101,
            "user_id": uid,
            "ign": "Koreanimport",
            "category": "Card",
            "item": "Mirage: Mistress Card",
            "canonical_item": "Mirage: Mistress Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-12-01 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "web-unlinked-1",
            "message_id": 0,
            "user_id": 0,
            "ign": "Koreanimport",
            "category": "Chest",
            "item": "Ymir's Radiant Orange Chest",
            "canonical_item": "Ymir's Radiant Orange Chest",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "",
            "created_at": "2026-12-02 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "awarded-history-1",
            "message_id": 100,
            "user_id": uid,
            "ign": "Koreanimport",
            "category": "Gear",
            "item": "Lvl 90 Royal Cold Heart",
            "canonical_item": "Lvl 90 Royal Cold Heart",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Awarded",
            "message_link": "",
            "created_at": "2026-11-10 10:00:00",
            "sheet_synced": 1,
        },
    ])

    assert members_db.sync_member_name_change(uid, "狼Moltres", old_ign="Koreanimport") is True

    linked = database.get_auction_request_by_id("pending-linked-1")
    unlinked = database.get_auction_request_by_id("web-unlinked-1")
    awarded = database.get_auction_request_by_id("awarded-history-1")

    assert linked["ign"] == "狼Moltres" and linked["sheet_synced"] == 0
    assert unlinked["ign"] == "狼Moltres" and unlinked["user_id"] == uid and unlinked["sheet_synced"] == 0
    # Historical Awarded row preserves original audit IGN
    assert awarded["ign"] == "Koreanimport" and awarded["sheet_synced"] == 1


def test_priority_map_expands_non_colliding_previous_ign_only(tmp_path, monkeypatch):
    test_db = tmp_path / "test_prio_alias.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()
    database.init_auction_tables()

    # 狼MewTwo renamed from MeowieWowie (non-colliding)
    # Androstane renamed from Jujubee, while another active member currently holds Jujubee (colliding!)
    database.execute_query(
        "INSERT INTO member_profiles (user_id, ign, previous_ign, updated_at) VALUES (?, ?, ?, ?)",
        (1, "狼MewTwo", "MeowieWowie", "2026-12-16 00:00:00"),
        commit=True,
    )
    database.execute_query(
        "INSERT INTO member_profiles (user_id, ign, previous_ign, updated_at) VALUES (?, ?, ?, ?)",
        (2, "Androstane", "Jujubee", "2026-12-16 00:00:00"),
        commit=True,
    )
    database.execute_query(
        "INSERT INTO member_profiles (user_id, ign, previous_ign, updated_at) VALUES (?, ?, ?, ?)",
        (3, "Jujubee", "Helper", "2026-12-16 00:00:00"),
        commit=True,
    )

    database.set_auction_category_priorities({
        "Card": ["MeowieWowie", "Androstane"],
        "Relic": [],
        "Gear": [],
        "Chest": [],
        "Material": [],
    })

    from db.guild_auction import _get_priority_map_for_category

    prio_map = _get_priority_map_for_category("Card")
    assert prio_map["meowiewowie"] == 0
    assert prio_map["狼mewtwo"] == 0  # Preserved across rename!
    assert prio_map["androstane"] == 1
    assert "jujubee" not in prio_map  # Colliding active IGN must NOT inherit Androstane's priority!


def test_rename_member_in_master_roster_scopes_auction_col_b_and_updates_priority_cols(monkeypatch):
    header = ["Timestamp", "IGN", "Category", "Item", "Unit", "Status", "ReqID", "Link"] + [""] * 7 + [
        "Cards", "Relics", "Gear", "Chests", "Materials"
    ]
    rows = [
        header,
        ["2026-12-01", "MeowieWowie", "Card", "Mirage: Mistress Card", "1/1", "Pending", "r-1", ""] + [""] * 7 + ["MeowieWowie", "", "", "", ""],
        ["2026-11-01", "MeowieWowie", "Card", "Mirage: Dracula Card", "1/1", "Awarded", "r-2", ""] + [""] * 7 + ["", "", "", "", ""],
    ]

    mock_auc_ws = MagicMock()
    mock_auc_ws.title = "Guild Auction"
    mock_auc_ws.get_all_values.return_value = rows

    mock_sh = MagicMock()
    mock_sh.worksheets.return_value = [mock_auc_ws]
    mock_gc = MagicMock()
    mock_gc.open_by_key.return_value = mock_sh

    monkeypatch.setattr(sheets_service, "get_gspread_client", lambda: mock_gc)
    monkeypatch.setattr("config.MASTER_ROSTER_SHEET_ID", "fake-sheet-id")

    res = sheets_service.rename_member_in_master_roster("MeowieWowie", "狼MewTwo")
    assert res["success"] is True
    mock_auc_ws.batch_update.assert_called_once()
    updates = mock_auc_ws.batch_update.call_args[0][0]
    # B2 (Pending) and P2 (Card Priority) updated; B3 (Awarded) preserved!
    assert {"range": "B2", "values": [["狼MewTwo"]]} in updates
    assert {"range": "P2", "values": [["狼MewTwo"]]} in updates
    assert not any(u["range"] == "B3" for u in updates)
