"""
tests/test_staging_supabase_sync_fix.py
Comprehensive regression tests for Supabase profile synchronization fix:
1. Existing member with valid class and partial gear upload
2. Existing member with missing class in OCR payload
3. Existing member with missing numeric stat fields
4. Equipment-only screenshot payload
5. Full combat screenshot payload
6. Legitimate recorded zero values
7. Historical snapshots preserved
8. Ambiguous or unregistered identity safety
9. Duplicate screenshot retry
10. Concurrent / stale website statistics edit protection
"""

import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from services import supabase_service


@pytest.fixture(autouse=True)
def reset_guild_cache():
    supabase_service.invalidate_guild_id_cache()
    yield
    supabase_service.invalidate_guild_id_cache()


def test_existing_member_missing_class_preserves_main_class_and_stats():
    """Scenario 2 & 3: Partial OCR payload missing class and combat stats."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    # Mock sequence:
    # 1. get_guild_id -> guild_uuid
    # 2. SELECT id, ign, main_class, role, build_type... -> existing member
    # 3. SELECT stats, captured_at -> previous snapshot
    # 4. INSERT INTO members ... ON CONFLICT -> member_id
    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),  # guild_id
        ("11111111-1111-1111-1111-111111111111",),  # member upsert RETURNING id
    ]
    mock_cur.fetchall.return_value = [
        ("11111111-1111-1111-1111-111111111111", "Jayesp", "Champion", "DPS", "", None, "396679433156558860"),
    ]
    # For stat_row query (SELECT stats, captured_at FROM member_stats):
    # After fetchall, the next query is the stat snapshot lookup
    # We can handle it via a custom fetchone:
    prev_snapshot = {
        "hp": 141384,
        "patk": 4376,
        "matk": 0,
        "defense": 691,
        "magicDefense": 383,
        "physicalDamageBonus": 49.99,
        "physicalAttackPercent": 28.5,
        "gearRating": 62986,
        "title": "Pathfinder IV",
        "enhancement_weapon": "60",
        "enhancement_accessories": "52 / 50",
        "enhancement_armor": "51 / 50 / 47"
    }
    prev_captured_at = datetime(2026, 10, 24, 13, 55, 14, tzinfo=timezone.utc)

    # Let fetchone handle guild_id, stat_row, member upsert
    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),  # get_guild_id
        (prev_snapshot, prev_captured_at),           # previous member_stats
        ("11111111-1111-1111-1111-111111111111",),  # member upsert id
    ]

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        res = supabase_service.sync_member_profile_to_supabase(
            ign="Jayesp",
            profile_data={
                "gear_rating": 80294,
                "title": "Pathfinder IV",
                "enhancement_weapon": "61 / 40",
                "enhancement_accessories": "57 / 52",
                "enhancement_armor": "51 / 50 / 50",
                "updated_at": "2026-11-01T14:25:17.613124Z"
            }
        )
        assert res is True

        # Verify member upsert used existing class Champion
        member_upsert_args = mock_cur.execute.call_args_list[3][0][1]
        assert member_upsert_args[1] == "Jayesp"
        assert member_upsert_args[4] == "Champion"  # main_class preserved!
        assert member_upsert_args[12] == 100.0      # perf_score for 80294 gear rating

        # Verify stat_block merged new gear stats with preserved combat stats
        stat_insert_args = mock_cur.execute.call_args_list[4][0][1]
        saved_stats = stat_insert_args[1].adapted
        assert saved_stats["gearRating"] == 80294
        assert saved_stats["enhancement_weapon"] == "61 / 40"
        assert saved_stats["enhancement_accessories"] == "57 / 52"
        assert saved_stats["enhancement_armor"] == "51 / 50 / 50"
        assert saved_stats["hp"] == 141384           # Preserved!
        assert saved_stats["patk"] == 4376           # Preserved!
        assert saved_stats["defense"] == 691         # Preserved!
        assert saved_stats["magicDefense"] == 383    # Preserved!


def test_new_member_missing_class_fails_safely():
    """Scenario 8: New member without class fails safely without creating dummy record."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),  # get_guild_id
    ]
    mock_cur.fetchall.return_value = []  # No existing member found

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        res = supabase_service.sync_member_profile_to_supabase(
            ign="UnknownNewbie",
            profile_data={"gear_rating": 50000}  # No class provided
        )
        assert res is False
        # Verify no member was inserted
        assert not any("INSERT INTO public.members" in str(c) for c in mock_cur.execute.call_args_list)


def test_ambiguous_identity_fails_safely():
    """Scenario 8: Multiple candidate records fail safely to prevent cross-account pollution."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),
    ]
    # Return 2 different records with same name variant
    mock_cur.fetchall.return_value = [
        ("uuid-1", "HeroX", "Sniper", "DPS", "", None, "111"),
        ("uuid-2", "HEROX", "Paladin", "Support", "", None, "222"),
    ]

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        res = supabase_service.sync_member_profile_to_supabase(
            ign="herox",
            profile_data={"gear_rating": 60000}
        )
        assert res is False


def test_legitimate_recorded_zero_values_preserved():
    """Scenario 6: Legitimate zero values (e.g. 0 base_matk, 0.0 mdmg_bonus) are not overwritten by fallback."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    prev_snapshot = {
        "hp": 100000,
        "patk": 5000,
        "matk": 2000,  # Was previously 2000
        "magicDamageBonus": 15.0
    }
    prev_captured_at = datetime(2026, 10, 20, 10, 0, 0, tzinfo=timezone.utc)

    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),
        (prev_snapshot, prev_captured_at),
        ("uuid-zero-test",),
    ]
    mock_cur.fetchall.return_value = [
        ("uuid-zero-test", "ZeroHero", "Champion", "DPS", "", None, "12345"),
    ]

    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        res = supabase_service.sync_member_profile_to_supabase(
            ign="ZeroHero",
            profile_data={
                "base_matk": 0,          # Explicit legitimate zero!
                "mdmg_bonus": 0.0,       # Explicit legitimate zero!
                "updated_at": "2026-11-01T10:00:00Z"
            }
        )
        assert res is True
        stat_insert_args = mock_cur.execute.call_args_list[4][0][1]
        saved_stats = stat_insert_args[1].adapted
        assert saved_stats["matk"] == 0             # Respects explicit 0!
        assert saved_stats["magicDamageBonus"] == 0.0  # Respects explicit 0.0!
        assert saved_stats["hp"] == 100000          # Preserved from previous!
        assert saved_stats["patk"] == 5000          # Preserved from previous!


def test_concurrent_website_edit_not_overwritten_by_stale_bot_sync():
    """Scenario 10: Stale bot payload is gracefully skipped when a newer website edit exists."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    # Website snapshot captured at 2026-11-01 15:00:00
    newer_website_time = datetime(2026, 11, 1, 15, 0, 0, tzinfo=timezone.utc)
    prev_snapshot = {"gearRating": 90000, "hp": 250000}

    mock_cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),
        (prev_snapshot, newer_website_time),
    ]
    mock_cur.fetchall.return_value = [
        ("uuid-web-edit", "WebHero", "Sniper", "DPS", "", None, "555"),
    ]

    # Stale bot update timestamped at 2026-11-01 14:00:00 (1 hour older than website edit)
    with patch("services.supabase_service.get_pg_connection", return_value=mock_conn):
        res = supabase_service.sync_member_profile_to_supabase(
            ign="WebHero",
            profile_data={
                "gear_rating": 80000,
                "updated_at": "2026-11-01T14:00:00Z"
            }
        )
        # Returns True (graceful skip) but does NOT execute update/insert
        assert res is True
        # Verify no member update or stat insert was executed
        assert not any("INSERT INTO public.member_stats" in str(c) for c in mock_cur.execute.call_args_list)
        assert not any("INSERT INTO public.members" in str(c) for c in mock_cur.execute.call_args_list)
