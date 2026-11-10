import pytest
import database
import db


def test_facade_export_parity():
    """Verify that database.py exports every symbol present in db.__all__."""
    for symbol in db.__all__:
        assert hasattr(database, symbol), f"database.py is missing symbol: {symbol}"
        facade_obj = getattr(database, symbol)
        db_obj = getattr(db, symbol)
        assert facade_obj is db_obj, f"Symbol {symbol} in database.py does not match db package"


def test_settings_and_ticket_counter():
    """Verify settings read/write and atomic ticket sequence counter."""
    test_key = "test_config_param"
    test_val = "verified_production_ready"
    try:
        database.set_setting(test_key, test_val)
        assert database.get_setting(test_key) == test_val

        all_settings = database.get_all_settings()
        assert test_key in all_settings
        assert all_settings[test_key] == test_val

        prev_num = int(database.get_setting("ticket_counter", "0"))
        next_num = database.get_next_ticket_number()
        assert next_num == prev_num + 1
    finally:
        database.execute_query("DELETE FROM guild_settings WHERE key = ?", (test_key,), commit=True)


def test_security_audit_logging():
    """Verify security event logging writes valid audit entries."""
    try:
        database.log_security_event(
            event_type="UNIT_TEST_FACADE_VERIFICATION",
            user_id=123456789,
            username="TestArchitect",
            details="Testing facade persistence",
            ip_address="127.0.0.1"
        )
        rows = database.execute_query(
            "SELECT * FROM security_audit_logs WHERE event_type = ? ORDER BY id DESC LIMIT 1",
            ("UNIT_TEST_FACADE_VERIFICATION",),
            fetch_one=True
        )
        assert rows is not None
        assert rows.get("user_name") == "TestArchitect"
        assert rows["ip_address"] == "127.0.0.1"
    finally:
        database.execute_query("DELETE FROM security_audit_logs WHERE event_type = ?", ("UNIT_TEST_FACADE_VERIFICATION",), commit=True)


def test_game_profiles_and_fields():
    """Verify active game profile and profile field lookups."""
    profile = database.get_active_game_profile()
    assert profile is not None
    assert "id" in profile
    assert "name" in profile

    fields = database.get_profile_fields(profile["id"])
    assert len(fields) >= 1
    assert any(f["field_key"] == "ign" for f in fields)


def test_voice_presets_and_hubs():
    """Verify temporary voice channel hub and preset configurations."""
    test_guild_id = 987654321
    preset_id = database.create_vc_preset(test_guild_id, "Test VC Preset", 111111, 222222)
    assert preset_id > 0

    preset = database.get_vc_preset_by_id(preset_id)
    assert preset["name"] == "Test VC Preset"

    database.delete_vc_preset(preset_id)
    assert database.get_vc_preset_by_id(preset_id) == {}


def test_activity_and_xp_math():
    """Verify EXP leveling curves and math models."""
    assert database.calculate_xp_for_level(1) == 0
    assert database.calculate_xp_for_level(2) == 100
    assert database.calculate_xp_for_level(3) == 400

    assert database.calculate_level_from_xp(0) == 1
    assert database.calculate_level_from_xp(99) == 1
    assert database.calculate_level_from_xp(100) == 2
    assert database.calculate_level_from_xp(399) == 2
    assert database.calculate_level_from_xp(400) == 3

    progress = database.get_level_progress(150)
    assert progress["level"] == 2
    assert progress["current_progress"] == 50
    assert progress["needed_for_next"] == 300


def test_cascading_member_identity_resolution():
    """Verify cascading member identity resolution across member_profiles, applications, and KV cache."""
    test_uid_profile = 888111222
    test_uid_app = 888333444
    test_uid_kv = 888555666

    try:
        # 1. Profile-only member (simulates members who joined via stat uploads / roster sync like gageru)
        database.execute_query(
            "INSERT OR REPLACE INTO member_profiles (user_id, guild_id, ign, game_class, title, gear_rating, updated_at) VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
            (test_uid_profile, 1313387745241989181, "GageruRebel", "Rebel", "Pathfinder III", 54454)
        )
        # Ensure no application record exists
        database.execute_query("DELETE FROM applications WHERE user_id = ?", (test_uid_profile,))

        res_profile = database.get_member_by_user_id(test_uid_profile)
        assert res_profile["user_id"] == test_uid_profile
        assert res_profile["ign"] == "GageruRebel"
        assert res_profile["current_class"] == "Rebel"
        assert res_profile["title"] == "Pathfinder III"
        assert res_profile["status"] == "approved"

        # 2. Application-ticket-only member
        database.execute_query("DELETE FROM member_profiles WHERE user_id = ?", (test_uid_app,))
        database.execute_query(
            "INSERT OR REPLACE INTO applications (user_id, username, ign, current_class, alt_class, title, gears, status, created_at, updated_at) VALUES (?, ?, ?, ?, 'None', 'None', 'None', 'approved', datetime('now'), datetime('now'))",
            (test_uid_app, "TicketUser", "TicketIGN", "Priest")
        )
        res_app = database.get_member_by_user_id(test_uid_app)
        assert res_app["user_id"] == test_uid_app
        assert res_app["ign"] == "TicketIGN"
        assert res_app["current_class"] == "Priest"
        assert res_app["status"] == "approved"

        # 3. KV-cache fallback member
        database.execute_query("DELETE FROM member_profiles WHERE user_id = ?", (test_uid_kv,))
        database.execute_query("DELETE FROM applications WHERE user_id = ?", (test_uid_kv,))
        database.set_setting(f"user_ign_map_{test_uid_kv}", "CachedIGN")

        res_kv = database.get_member_by_user_id(test_uid_kv)
        assert res_kv["user_id"] == test_uid_kv
        assert res_kv["ign"] == "CachedIGN"
        assert res_kv["status"] == "approved"

        # 4. Unknown user returns empty dict
        res_unknown = database.get_member_by_user_id(999999999999)
        assert res_unknown == {}
    finally:
        database.execute_query("DELETE FROM member_profiles WHERE user_id IN (?, ?, ?)", (test_uid_profile, test_uid_app, test_uid_kv), commit=True)
        database.execute_query("DELETE FROM applications WHERE user_id IN (?, ?, ?)", (test_uid_profile, test_uid_app, test_uid_kv), commit=True)
        database.execute_query("DELETE FROM guild_settings WHERE key = ?", (f"user_ign_map_{test_uid_kv}",), commit=True)

