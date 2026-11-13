import asyncio
import functools
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock

import discord

import database
from cogs.profile import MemberRenameModal
from services import outbox_worker, supabase_service


def async_test(coro):
    @functools.wraps(coro)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))
    return wrapper


def test_update_member_ign_falls_back_to_discord_id(monkeypatch):
    executed = []

    class FakeCursor:
        def __init__(self):
            self.rowcount = 0

        def execute(self, sql, params=()):
            executed.append((sql, params))
            if "WHERE guild_id = %s AND lower(ign) = lower(%s)" in sql:
                self.rowcount = 0
            elif "WHERE guild_id = %s AND discord_id = %s" in sql:
                self.rowcount = 1
            elif "UPDATE public.web_accounts" in sql:
                self.rowcount = 1

    class FakeConn:
        def __init__(self):
            self.cur = FakeCursor()

        def cursor(self):
            return self.cur

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    @contextmanager
    def fake_tx(conn):
        yield conn.cur

    monkeypatch.setattr(supabase_service, "get_pg_connection", lambda: FakeConn())
    monkeypatch.setattr(supabase_service, "_db_transaction", fake_tx)
    monkeypatch.setattr(supabase_service, "get_guild_id", lambda cur: "guild-uuid-1")

    ok = supabase_service.update_member_ign_in_supabase("Sheessshhh", "SheessshhhNew", discord_id="419417016701812736")
    assert ok is True
    assert any("WHERE guild_id = %s AND discord_id = %s" in sql for sql, _ in executed)
    assert any("UPDATE public.web_accounts" in sql for sql, _ in executed)


def test_outbox_worker_dispatches_member_ign_sync(monkeypatch):
    called = {}

    def fake_update(old_ign, new_ign, discord_id=None, *, raise_on_error=False):
        called["args"] = (old_ign, new_ign, discord_id, raise_on_error)
        return True

    monkeypatch.setattr(supabase_service, "update_member_ign_in_supabase", fake_update)
    outbox_worker._dispatch_event_sync(
        "MEMBER_IGN_SYNC",
        {"old_ign": "OldName", "new_ign": "NewName", "discord_id": "123456"},
    )
    assert called["args"] == ("OldName", "NewName", "123456", True)


@async_test
async def test_member_rename_modal_enqueues_outbox_when_supabase_fails(monkeypatch):
    monkeypatch.setattr(
        "cogs.profile.revalidate_guild_member",
        AsyncMock(return_value=MagicMock(ok=True, guild=None, member=None)),
    )
    monkeypatch.setattr("cogs.profile.resolve_member_current_ign", lambda uid: "OldIgn")
    monkeypatch.setattr("cogs.profile.is_ign_already_taken", lambda new_ign, uid: False)
    monkeypatch.setattr("cogs.profile.database.sync_member_name_change", lambda uid, new_ign, old_ign: True)
    monkeypatch.setattr(
        "cogs.profile.supabase_service.update_member_ign_in_supabase",
        lambda old_ign, new_ign, discord_id=None: False,
    )
    monkeypatch.setattr("cogs.profile.sheets_service.rename_member_in_master_roster", lambda o, n: {"ok": True})

    enqueued = []
    monkeypatch.setattr(
        "db.outbox.enqueue_outbox_event",
        lambda event_type, payload: enqueued.append((event_type, payload)) or 1,
    )

    modal = MemberRenameModal(current_ign="OldIgn")
    modal.new_ign_input._value = "NewIgn"

    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = MagicMock()
    interaction.user.id = 999888777
    interaction.guild = None
    interaction.client = MagicMock()
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()

    await modal.on_submit(interaction)

    assert enqueued == [
        ("MEMBER_IGN_SYNC", {"old_ign": "OldIgn", "new_ign": "NewIgn", "discord_id": "999888777"})
    ]
    interaction.followup.send.assert_awaited_once()


def test_ghost_flush_preserves_bid_when_previous_ign_is_active_on_sheet(tmp_path, monkeypatch):
    test_db = tmp_path / "test_ghost.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()
    database.init_auction_tables()

    with database.transaction() as cur:
        cur.execute(
            "INSERT INTO member_profiles (user_id, ign, previous_ign, updated_at) VALUES (?, ?, ?, ?)",
            (496398023992016896, "Wizmeralda", "[SSR]Hard2GET", "2026-11-13 12:05:55"),
        )

    assert database.save_auction_request_units([
        {
            "request_id": "req-1-1",
            "message_id": 1001,
            "user_id": 496398023992016896,
            "ign": "Wizmeralda",
            "team": "Elite",
            "category": "Gear",
            "item": "Royal Cold Heart",
            "canonical_item": "Royal Cold Heart",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com",
            "sheet_synced": 0,
        }
    ]) is True

    flushed = database.flush_inactive_auction_bids(["[SSR]Hard2GET"])
    assert flushed == 0

    row = database.get_auction_request_by_id("req-1-1")
    assert row is not None
    assert row["status"] == "Pending"
