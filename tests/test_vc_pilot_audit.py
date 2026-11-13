import pytest
from unittest.mock import MagicMock
import discord

import database
import db
from cogs.vc_audit import (
    check_is_pilot_for_member,
    get_member_candidate_names,
    find_pilot_for_member,
    KNOWN_PILOT_ALIASES,
)


@pytest.fixture
def isolated_pilot_db(tmp_path, monkeypatch):
    """B23-F02: Isolated temporary SQLite database fixture with controlled cleanup."""
    test_db = tmp_path / "vc_pilot_isolated.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    for mod in (database, db, db.connection, db.attendance):
        if hasattr(mod, "DB_PATH"):
            monkeypatch.setattr(mod, "DB_PATH", str(test_db))
    db.attendance._VC_PILOT_INIT_PATHS.discard(str(test_db))
    database.init_vc_pilot_tables(force=True)
    try:
        yield test_db
    finally:
        db.attendance._VC_PILOT_INIT_PATHS.discard(str(test_db))


def test_database_pilot_facade_parity():
    """Ensure all pilot management functions are properly exported and mirrored."""
    pilot_functions = [
        "init_vc_pilot_tables",
        "add_pilot_mapping",
        "remove_pilot_mapping",
        "get_pilot_mappings",
    ]
    for fn in pilot_functions:
        assert hasattr(db, fn), f"db is missing {fn}"
        assert hasattr(database, fn), f"database facade is missing {fn}"
        assert getattr(database, fn) is getattr(db, fn)


def test_database_pilot_mapping_crud(isolated_pilot_db):
    """Verify SQLite CRUD operations for VC pilot mappings with isolated temporary database and try/finally."""
    guild_id = 999888777
    pilot_id = 111222333
    member_id = 444555666

    try:
        # 1. Clean previous state (scoped specific delete)
        database.remove_pilot_mapping(guild_id, pilot_id)

        # 2. Add mapping
        success = database.add_pilot_mapping(
            guild_id=guild_id,
            pilot_user_id=pilot_id,
            pilot_name="PilotBob",
            member_user_id=member_id,
            member_name="MissingAlex"
        )
        assert success is True

        # 3. Retrieve mapping
        mappings = database.get_pilot_mappings(guild_id)
        matched = [m for m in mappings if m["pilot_user_id"] == pilot_id]
        assert len(matched) == 1
        assert matched[0]["pilot_name"] == "PilotBob"
        assert matched[0]["member_user_id"] == member_id
        assert matched[0]["member_name"] == "MissingAlex"

        # 4. Upsert update
        database.add_pilot_mapping(
            guild_id=guild_id,
            pilot_user_id=pilot_id,
            pilot_name="PilotBobUpdated",
            member_user_id=member_id,
            member_name="MissingAlex"
        )
        mappings_updated = database.get_pilot_mappings(guild_id)
        matched_updated = [m for m in mappings_updated if m["pilot_user_id"] == pilot_id]
        assert len(matched_updated) == 1
        assert matched_updated[0]["pilot_name"] == "PilotBobUpdated"

        # 5. Delete mapping
        del_success = database.remove_pilot_mapping(guild_id, pilot_id)
        assert del_success is True
        mappings_after = database.get_pilot_mappings(guild_id)
        assert not any(m["pilot_user_id"] == pilot_id for m in mappings_after)
    finally:
        database.remove_pilot_mapping(guild_id, pilot_id)


def test_database_pilot_mapping_cleanup_on_failure(isolated_pilot_db):
    """B23-F02: Verify that try/finally cleanup guarantees removal of pilot mappings even upon failure."""
    guild_id = 999888777
    pilot_id = 111222333
    member_id = 444555666

    try:
        database.add_pilot_mapping(
            guild_id=guild_id,
            pilot_user_id=pilot_id,
            pilot_name="PilotCrashTest",
            member_user_id=member_id,
            member_name="MissingCrash"
        )
        assert len(database.get_pilot_mappings(guild_id)) == 1
        # Simulate unexpected error/assertion failure caught by test harness
        raise ValueError("Simulated unexpected failure during test execution")
    except ValueError:
        pass
    finally:
        database.remove_pilot_mapping(guild_id, pilot_id)

    # Verification: Ensure zero residual pilot mapping records
    assert len(database.get_pilot_mappings(guild_id)) == 0


def test_check_is_pilot_for_member_patterns():
    """Test comprehensive regex detection for pilot tags and bracketed names in VC."""
    candidates = {"alex"}

    # Standard suffix/prefix tags
    assert check_is_pilot_for_member("Alex (Pilot)", candidates) is True
    assert check_is_pilot_for_member("[Pilot] Alex", candidates) is True
    assert check_is_pilot_for_member("Alex - Pilot", candidates) is True
    assert check_is_pilot_for_member("Alex_pilot", candidates) is True
    assert check_is_pilot_for_member("Pilot: Alex", candidates) is True
    assert check_is_pilot_for_member("Pilot Alex", candidates) is True
    assert check_is_pilot_for_member("Alex Pilot", candidates) is True

    # Parentheses / brackets with different pilot user
    assert check_is_pilot_for_member("Bob (Alex)", candidates) is True
    assert check_is_pilot_for_member("Bob [Alex]", candidates) is True
    assert check_is_pilot_for_member("Bob {Alex}", candidates) is True
    assert check_is_pilot_for_member("Bob (Pilot Alex)", candidates) is True
    assert check_is_pilot_for_member("Bob (Alex - Pilot)", candidates) is True
    assert check_is_pilot_for_member("👑 Bob (Alex)", candidates) is True
    assert check_is_pilot_for_member("⭐ Alex (Pilot)", candidates) is True

    # Negative / False Positive checks
    assert check_is_pilot_for_member("Alexander", candidates) is False
    assert check_is_pilot_for_member("Alex", candidates) is False  # Exact name alone without pilot tag is direct, not pilot pattern
    assert check_is_pilot_for_member("Bob", candidates) is False
    assert check_is_pilot_for_member("Bob (AFK)", candidates) is False
    assert check_is_pilot_for_member("Bob (Alt)", candidates) is False
    assert check_is_pilot_for_member("", candidates) is False
    assert check_is_pilot_for_member("Alex (Pilot)", set()) is False


def test_get_member_candidate_names():
    """Test candidate identifier generation for missing guild members."""
    mock_member = MagicMock(spec=discord.Member)
    mock_member.id = 12345
    mock_member.display_name = "👑 Alex | SinX"
    mock_member.name = "alex_gamer"
    mock_member.global_name = "AlexGlobal"

    ign_map = {
        "12345": {"ign": "AlexIGN", "username": "alex_gamer", "user_id": 12345, "class": "Assassin Cross"}
    }

    candidates = get_member_candidate_names(mock_member, ign_map=ign_map)
    assert "alex" in candidates
    assert "alex_gamer" in candidates
    assert "alexglobal" in candidates
    assert "alexign" in candidates


def test_find_pilot_for_member_db_mapping():
    """Test that DB pilot mapping links an absent member to their pilot in VC."""
    mock_member = MagicMock(spec=discord.Member)
    mock_member.id = 101
    mock_member.display_name = "Alex"
    mock_member.name = "alex101"
    mock_member.global_name = None

    mock_pilot_vc = MagicMock(spec=discord.Member)
    mock_pilot_vc.id = 202
    mock_pilot_vc.display_name = "Bob"
    mock_pilot_vc.name = "bob202"

    mock_unrelated_vc = MagicMock(spec=discord.Member)
    mock_unrelated_vc.id = 303
    mock_unrelated_vc.display_name = "Charlie"
    mock_unrelated_vc.name = "charlie303"

    available_vc = [mock_pilot_vc, mock_unrelated_vc]
    db_mappings = [
        {"pilot_user_id": 202, "pilot_name": "Bob", "member_user_id": 101, "member_name": "Alex"}
    ]

    pilot = find_pilot_for_member(
        member=mock_member,
        candidate_names={"alex", "alex101"},
        available_voice_members=available_vc,
        db_mappings=db_mappings,
    )
    assert pilot == mock_pilot_vc


def test_find_pilot_for_member_known_alias():
    """Test known guild pilot aliases (e.g. dongkiee -> 6th, yuckfou -> sykoジ)."""
    mock_member = MagicMock(spec=discord.Member)
    mock_member.id = 501
    mock_member.display_name = "6th"
    mock_member.name = "sixth_user"
    mock_member.global_name = None

    mock_pilot_vc = MagicMock(spec=discord.Member)
    mock_pilot_vc.id = 601
    mock_pilot_vc.display_name = "dongkiee"
    mock_pilot_vc.name = "dongkiee"

    pilot = find_pilot_for_member(
        member=mock_member,
        candidate_names={"6th", "sixth_user"},
        available_voice_members=[mock_pilot_vc],
        db_mappings=[],
    )
    assert pilot == mock_pilot_vc


def test_find_pilot_for_member_nickname_bracket():
    """Test that display name 'Bob (Alex)' in VC is found as pilot for missing Alex."""
    mock_member = MagicMock(spec=discord.Member)
    mock_member.id = 701
    mock_member.display_name = "Alex"
    mock_member.name = "alex701"
    mock_member.global_name = None

    mock_pilot_vc = MagicMock(spec=discord.Member)
    mock_pilot_vc.id = 801
    mock_pilot_vc.display_name = "Bob (Alex)"
    mock_pilot_vc.name = "bob801"

    pilot = find_pilot_for_member(
        member=mock_member,
        candidate_names={"alex", "alex701"},
        available_voice_members=[mock_pilot_vc],
        db_mappings=[],
    )
    assert pilot == mock_pilot_vc


def test_many_to_many_pilot_mappings_and_selective_remove(isolated_pilot_db):
    """One pilot can link to multiple members, and selective remove unlinks only the target member."""
    guild_id = 999888777
    pilot_id = 111222333
    member_a = 444555666
    member_b = 444555667

    database.add_pilot_mapping(guild_id, pilot_id, "[P] Incenity", member_a, "Rome")
    database.add_pilot_mapping(guild_id, pilot_id, "[P] Incenity", member_b, "AltMember")

    mappings = database.get_pilot_mappings(guild_id)
    assert len(mappings) == 2
    assert {m["member_user_id"] for m in mappings} == {member_a, member_b}

    database.remove_pilot_mapping(guild_id, pilot_id, member_a)
    remaining = database.get_pilot_mappings(guild_id)
    assert len(remaining) == 1
    assert remaining[0]["member_user_id"] == member_b


def test_get_pilot_mappings_ssot_refreshes_cache_and_falls_back(isolated_pilot_db, monkeypatch):
    """_get_pilot_mappings_ssot syncs Supabase rows to SQLite cache and falls back when Supabase is unavailable."""
    from cogs import vc_audit

    guild_id = 999888777
    remote_rows = [
        {
            "pilot_user_id": 775714116413030411,
            "pilot_name": "[P] Senku",
            "member_user_id": 123456789012345678,
            "member_name": "TargetIGN",
            "member_id": "uuid-1",
        }
    ]
    monkeypatch.setattr(vc_audit.supabase_service, "get_active_member_pilots_from_supabase", lambda: remote_rows)

    res = vc_audit._get_pilot_mappings_ssot(guild_id)
    assert len(res) == 1
    assert res[0]["pilot_name"] == "[P] Senku"

    # Cached in SQLite
    cached = database.get_pilot_mappings(guild_id)
    assert len(cached) == 1
    assert cached[0]["member_name"] == "TargetIGN"

    # Fallback to SQLite when Supabase returns None
    monkeypatch.setattr(vc_audit.supabase_service, "get_active_member_pilots_from_supabase", lambda: None)
    fallback = vc_audit._get_pilot_mappings_ssot(guild_id)
    assert len(fallback) == 1
    assert fallback[0]["pilot_user_id"] == 775714116413030411


def test_sentry_before_send_drops_transient_discord_ws_reconnect():
    """bot._sentry_before_send drops handled discord.client WSServerHandshakeError reconnect noise."""
    import bot

    ws_event = {
        "logger": "discord.client",
        "logentry": {"formatted": "Attempting a reconnect in 1.92s"},
        "exception": {"values": [{"type": "WSServerHandshakeError", "value": "Invalid response status"}]},
    }
    assert bot._sentry_before_send(ws_event, {}) is None

    real_event = {
        "logger": "bot",
        "logentry": {"formatted": "Unhandled database error"},
        "exception": {"values": [{"type": "RuntimeError", "value": "boom"}]},
    }
    assert bot._sentry_before_send(real_event, {}) == real_event
