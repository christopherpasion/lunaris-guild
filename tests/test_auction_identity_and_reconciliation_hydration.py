import asyncio
import functools
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock

import discord

import database
from cogs.guild_auction import GuildAuction
from services import roster_reconciliation, supabase_service


def async_test(coro):
    @functools.wraps(coro)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))
    return wrapper


@async_test
async def test_guild_auction_resolves_via_supabase_fallback_and_caches(tmp_path, monkeypatch):
    test_db = tmp_path / "test_auction_identity.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()

    mock_bot = MagicMock()
    cog = GuildAuction(mock_bot)

    member = MagicMock(spec=discord.Member)
    member.id = 544813930787241984

    # Ensure SQLite initially has nothing for this user
    assert database.get_member_by_user_id(member.id) == {}

    monkeypatch.setattr(
        "cogs.guild_auction.get_active_member_by_discord_id",
        lambda did: {"discord_id": did, "ign": "-Diogy-", "status": "Active"} if did == str(member.id) else None,
    )

    ign, team = await cog._resolve_member_identity_async(member)
    assert ign == "-Diogy-"
    assert team == ""

    # Second resolution hits local SQLite cache directly
    assert database.get_setting(f"user_ign_map_{member.id}") == "-Diogy-"
    sync_ign, _ = cog._resolve_member_identity(member)
    assert sync_ign == "-Diogy-"


def test_sync_web_accounts_ign_drift_updates_drifted_rows(monkeypatch):
    executed = []

    class FakeCursor:
        def __init__(self):
            self.rowcount = 1

        def execute(self, sql, params=()):
            executed.append((sql, params))

    class FakeConn:
        def __init__(self):
            self.cur = FakeCursor()

        def close(self):
            pass

    @contextmanager
    def fake_tx(conn):
        yield conn.cur

    monkeypatch.setattr(supabase_service, "get_pg_connection", lambda: FakeConn())
    monkeypatch.setattr(supabase_service, "_db_transaction", fake_tx)

    healed = supabase_service.sync_web_accounts_ign_drift("guild-uuid-1")
    assert healed == 1
    assert any("UPDATE public.web_accounts wa" in sql and params == ("guild-uuid-1",) for sql, params in executed)


def test_hydrate_sqlite_ign_cache_skips_synthetic_and_upserts_real_ids(tmp_path, monkeypatch):
    test_db = tmp_path / "test_hydrate.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()

    members = [
        {"discord_id": "544813930787241984", "ign": "-Diogy-"},
        {"discord_id": "880000000000000099", "ign": "SyntheticUser"},
        {"discord_id": "", "ign": "EmptyDid"},
        {"discord_id": "336517646667218954", "ign": "ホElation"},
    ]

    first_count = roster_reconciliation._hydrate_sqlite_ign_cache(members)
    assert first_count == 2
    assert database.get_setting("user_ign_map_544813930787241984") == "-Diogy-"
    assert database.get_setting("user_ign_map_336517646667218954") == "ホElation"
    assert database.get_setting("user_ign_map_880000000000000099", "") == ""

    # Idempotent second run
    second_count = roster_reconciliation._hydrate_sqlite_ign_cache(members)
    assert second_count == 0


def test_hydrate_sqlite_ign_cache_updates_stale_member_profiles(tmp_path, monkeypatch):
    test_db = tmp_path / "test_hydrate_profiles.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    monkeypatch.setattr("db.connection.DB_PATH", str(test_db))
    database.init_db()

    uid = 708944771074359316
    database.execute_query(
        "INSERT OR REPLACE INTO member_profiles (user_id, ign, previous_ign, game_class, updated_at) VALUES (?, ?, ?, ?, ?)",
        (uid, "Jujubee", "", "Professor", "2026-10-01 00:00:00"),
        commit=True,
    )

    members = [
        {"discord_id": str(uid), "ign": "HUSSHUSSHUSS", "class": "Druid"},
    ]

    first_count = roster_reconciliation._hydrate_sqlite_ign_cache(members)
    assert first_count == 1
    assert database.get_setting(f"user_ign_map_{uid}") == "HUSSHUSSHUSS"

    prof = database.execute_query(
        "SELECT ign, previous_ign, game_class FROM member_profiles WHERE user_id = ?",
        (uid,),
        fetch_one=True,
    )
    assert prof["ign"] == "HUSSHUSSHUSS"
    assert prof["previous_ign"] == "Jujubee"
    assert prof["game_class"] == "Druid"

    # Idempotent second run
    second_count = roster_reconciliation._hydrate_sqlite_ign_cache(members)
    assert second_count == 0

