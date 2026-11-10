import pytest
from unittest.mock import MagicMock, patch
from services import supabase_service


@pytest.fixture(autouse=True)
def isolate_supabase_guild_cache(monkeypatch):
    """B23-F01: Guarantee _cached_guild_id isolation across test runs with clean teardown."""
    orig_cached_id = supabase_service._cached_guild_id
    monkeypatch.setattr(supabase_service, "_cached_guild_id", None)
    try:
        yield
    finally:
        supabase_service._cached_guild_id = orig_cached_id


def test_normalize_class():
    # Existing canonical classes
    assert supabase_service.normalize_class("lord knight") == "Lord Knight"
    assert supabase_service.normalize_class("high wizard") == "High Wizard"
    assert supabase_service.normalize_class("paladin") == "Paladin"
    assert supabase_service.normalize_class("sniper") == "Sniper"
    assert supabase_service.normalize_class("high priest") == "High Priest"
    assert supabase_service.normalize_class("champion") == "Champion"
    assert supabase_service.normalize_class("stalker") == "Stalker"
    assert supabase_service.normalize_class("whitesmith") == "Whitesmith"
    assert supabase_service.normalize_class("creator") == "Creator"
    assert supabase_service.normalize_class("rebel") == "Rebel"
    assert supabase_service.normalize_class("professor") == "Professor"
    assert supabase_service.normalize_class("druid") == "Druid"
    assert supabase_service.normalize_class("bard") == "Bard"
    assert supabase_service.normalize_class("dancer") == "Dancer"

    # B23-F01: Assassin Cross aliases and supported abbreviations
    assert supabase_service.normalize_class("assassin x") == "Assassin X"
    assert supabase_service.normalize_class("Assassin X") == "Assassin X"
    assert supabase_service.normalize_class("Assassin Cross") == "Assassin X"
    assert supabase_service.normalize_class("assassin cross") == "Assassin X"
    assert supabase_service.normalize_class("sinx") == "Assassin X"
    assert supabase_service.normalize_class("SinX") == "Assassin X"
    assert supabase_service.normalize_class("sin x") == "Assassin X"
    assert supabase_service.normalize_class("Sin X") == "Assassin X"

    # Invalid / empty
    assert supabase_service.normalize_class("UNKNOWN_CLASS") is None
    assert supabase_service.normalize_class("") is None
    assert supabase_service.normalize_class(None) is None
    assert supabase_service.normalize_class("invalid", default_class="Sniper") == "Sniper"


def test_normalize_role():
    assert supabase_service.normalize_role("DPS", "High Priest") == "Healer"
    assert supabase_service.normalize_role("DPS", "Lord Knight") == "Support"
    assert supabase_service.normalize_role("UTILITY", "Sniper") == "Support"
    assert supabase_service.normalize_role("support", "Sniper") == "Support"
    assert supabase_service.normalize_role("DPS", "Sniper") == "DPS"


def test_sync_member_profile_resilience():
    # When DB connection fails, function logs warning and returns False without raising
    with patch("services.supabase_service.get_pg_connection", side_effect=Exception("DB Unreachable")):
        res = supabase_service.sync_member_profile_to_supabase("TestIGN", {"class": "Sniper", "gear": 60000})
        assert res is False


def test_sync_member_profile_mocked_success():
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur
    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),  # get_guild_id
        ("11111111-1111-1111-1111-111111111111",),  # insert member RETURNING id
    ]

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        res = supabase_service.sync_member_profile_to_supabase(
            ign="TestAssassin",
            profile_data={"class": "Assassin Cross", "gear_rating": 65000, "hp": 180000},
            discord_id="123456789",
            discord_name="AssassinUser"
        )
        assert res is True
        # B23-F01: Strictly 3 queries (guild select, member upsert, stat insert)
        assert mock_cur.execute.call_count == 3
        # Verify normalized Assassin Cross -> Assassin X in member upsert
        member_upsert_args = mock_cur.execute.call_args_list[1][0][1]
        assert member_upsert_args[4] == "Assassin X"
        mock_conn.close.assert_called_once()


def test_repeated_profile_sync_execution_order_independence():
    """B23-F01: Consecutive syncs produce identical query sequences without cache pollution."""
    for run_idx in range(2):
        supabase_service.invalidate_guild_id_cache()
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_cur.fetchone.side_effect = [
            ("00000000-0000-0000-0000-000000000001",),  # get_guild_id
            ("11111111-1111-1111-1111-111111111111",),  # member id
        ]

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
            res = supabase_service.sync_member_profile_to_supabase(
                ign=f"RepeatedUser{run_idx}",
                profile_data={"class": "assassin cross", "gear_rating": 70000},
                discord_id=f"999{run_idx}",
                discord_name=f"RepeatedDiscord{run_idx}"
            )
            assert res is True
            assert mock_cur.execute.call_count == 3
            member_upsert_args = mock_cur.execute.call_args_list[1][0][1]
            assert member_upsert_args[4] == "Assassin X"
            mock_conn.close.assert_called_once()


def test_pooled_connection_wrapper_closes_on_autocommit_and_rollback_error():
    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_conn.closed = False
    mock_conn.autocommit = True
    mock_conn.rollback.side_effect = Exception("cannot rollback in autocommit mode")

    wrapper = supabase_service.PooledConnectionWrapper(mock_conn, mock_pool)
    wrapper.close()

    # Rollback must NOT have been called due to autocommit=True, and putconn MUST have been called
    mock_conn.rollback.assert_not_called()
    mock_pool.putconn.assert_called_once_with(mock_conn)
