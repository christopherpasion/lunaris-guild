from concurrent.futures import ThreadPoolExecutor
import sqlite3
import pytest

import database
import db
import db.activity as db_activity
import db.attendance as db_attendance
import db.connection as db_conn
import db.members as db_members
import db.profiles as db_profiles
import db.settings as db_settings
import db.voice as db_voice


@pytest.fixture()
def isolated_sqlite_db(tmp_path, monkeypatch):
    test_db = tmp_path / "test_p1_03.db"
    monkeypatch.setenv("DB_PATH", str(test_db))
    db_attendance._ATTENDANCE_INIT_PATHS.clear()
    db_attendance._VC_PILOT_INIT_PATHS.clear()
    db.initialize_all_databases(raise_on_error=True)
    return test_db


class TestStep13AAtomicCountersEventsAndProfiles:
    """Verifies B03-F01, B03-F02, B03-F16, B03-F17, and B03-F03 (db/voice.py)."""

    def test_ticket_counter_and_xp_increments_do_not_lose_concurrent_updates(self, isolated_sqlite_db):
        # 1. Concurrent ticket counter increments
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: db_settings.get_next_ticket_number(), range(20)))
        assert sorted(results) == list(range(1, 21))
        assert int(db_settings.get_setting("ticket_counter")) == 20

        # 2. Concurrent text XP increments on same (user_id, guild_id)
        with ThreadPoolExecutor(max_workers=4) as pool:
            xp_results = list(pool.map(lambda _: db_activity.add_text_xp(1001, 500, 25), range(12)))
        act = db_activity.get_member_activity(1001, 500)
        assert act["xp"] == 300
        assert act["messages_count"] == 12
        assert act["level"] == db_activity.calculate_level_from_xp(300)
        assert any(r["leveled_up"] for r in xp_results)

        # 3. Voice XP batch atomic accumulation
        updated = db_activity.add_voice_xp_batch([
            (1001, 500, 50, 10),
            (1001, 500, 50, 15),
            (1002, 500, 100, 30),
        ])
        assert updated == 3
        act_after_vc = db_activity.get_member_activity(1001, 500)
        assert act_after_vc["xp"] == 400
        assert act_after_vc["voice_minutes"] == 25

    def test_save_attendance_event_log_binds_lastrowid_and_rolls_back_on_log_error(self, isolated_sqlite_db):
        ev1_id = db_activity.save_attendance_event_log(
            event_title="KVM Night",
            event_type="KVM",
            event_date="2026-10-29",
            event_time="21:00",
            host="OfficerA",
            message_id=111,
            log_entries=[
                {"user_id": 10, "discord_name": "u10", "ign": "Hero10", "status": "Accepted"},
                {"user_id": 11, "discord_name": "u11", "ign": "Hero11", "status": "Accepted"},
            ],
        )
        ev2_id = db_activity.save_attendance_event_log(
            event_title="GVG Siege",
            event_type="GVG",
            event_date="2026-10-29",
            event_time="21:00",
            host="OfficerB",
            message_id=222,
            log_entries=[
                {"user_id": 20, "discord_name": "u20", "ign": "Hero20", "status": "Accepted"},
            ],
        )
        assert ev1_id != ev2_id
        ev1_logs = db_conn.execute_query(
            "SELECT ign FROM attendance_logs WHERE event_id = ? ORDER BY id ASC",
            (ev1_id,),
            fetch_all=True,
        )
        ev2_logs = db_conn.execute_query(
            "SELECT ign FROM attendance_logs WHERE event_id = ? ORDER BY id ASC",
            (ev2_id,),
            fetch_all=True,
        )
        assert [r["ign"] for r in ev1_logs] == ["Hero10", "Hero11"]
        assert [r["ign"] for r in ev2_logs] == ["Hero20"]

        # Inject a non-dict entry that fails mid-loop; verify parent attendance_events row rolls back
        with pytest.raises(AttributeError):
            db_activity.save_attendance_event_log(
                event_title="Broken Event",
                event_type="KVM",
                event_date="2026-10-29",
                event_time="22:00",
                host="OfficerC",
                message_id=333,
                log_entries=[
                    {"user_id": 30, "discord_name": "u30", "ign": "Hero30", "status": "Accepted"},
                    None,  # triggers AttributeError on .get()
                ],
            )
        broken_rows = db_conn.execute_query(
            "SELECT * FROM attendance_events WHERE event_title = 'Broken Event'",
            fetch_all=True,
        )
        assert broken_rows == []

    def test_guild_scoping_in_inactive_members_and_stat_leaderboard(self, isolated_sqlite_db):
        app_id = db_members.save_application(
            user_id=501,
            username="u501",
            ign="GuildHero",
            current_class="Sniper",
            alt_class="N/A",
            title="MVP",
            gears="N/A",
            ticket_channel_id=10,
        )
        claim = db_members.claim_application_for_review(app_id, 1, "Admin")
        db_members.finalize_application_approval(app_id, 1, claim["claim_token"], "Admin")

        # User 501 is active in guild 100 but has never been active in guild 200
        db_activity.add_text_xp(user_id=501, guild_id=100, xp_amount=50)
        assert db_activity.get_inactive_members(guild_id=100, days=30) == []
        inactive_g200 = db_activity.get_inactive_members(guild_id=200, days=30)
        assert len(inactive_g200) == 1
        assert inactive_g200[0]["user_id"] == 501

        # Stat leaderboard filters by guild_id when supplied
        db_members.save_member_profile(501, 100, {"ign": "GuildHero", "class": "Sniper", "gear_rating": 85000})
        db_members.save_member_profile(502, 200, {"ign": "OtherGuildHero", "class": "Paladin", "gear_rating": 92000})

        lb_100 = db_members.get_stat_leaderboard(guild_id=100, category="gear", limit=10)
        lb_200 = db_members.get_stat_leaderboard(guild_id=200, category="gear", limit=10)
        assert [r["ign"] for r in lb_100] == ["GuildHero"]
        assert [r["ign"] for r in lb_200] == ["OtherGuildHero"]

    def test_set_active_game_profile_never_leaves_zero_or_multiple_active_rows(self, isolated_sqlite_db):
        active_initial = db_profiles.get_active_game_profile()
        assert active_initial["id"] == 1

        # Switching to valid profile 2 activates profile 2 and deactivates profile 1
        switched = db_profiles.set_active_game_profile(2)
        assert switched["id"] == 2
        active_rows = db_conn.execute_query("SELECT id FROM game_profiles WHERE is_active = 1", fetch_all=True)
        assert [r["id"] for r in active_rows] == [2]

        # Switching to non-existent profile 9999 must NOT clear profile 2's active flag
        after_invalid = db_profiles.set_active_game_profile(9999)
        assert after_invalid["id"] == 2
        active_rows_after = db_conn.execute_query("SELECT id FROM game_profiles WHERE is_active = 1", fetch_all=True)
        assert [r["id"] for r in active_rows_after] == [2]

    def test_vc_preset_crud_returns_accurate_results(self, isolated_sqlite_db):
        preset_id = db_voice.create_vc_preset(guild_id=777, name="Main Raid", channel_id=1111, role_id=2222)
        assert preset_id >= 1
        assert db_voice.update_vc_preset(preset_id, "Updated Raid", 3333, 4444) is True
        assert db_voice.update_vc_preset(999999, "Missing", 0, 0) is False
        assert db_voice.delete_vc_preset(preset_id) is True
        assert db_voice.delete_vc_preset(preset_id) is False


class TestStep13BMemberIdentityBindingAndZeroStatReset:
    """Verifies B03-F03, B03-F04, B03-F05, B03-F06, and B66-F01."""

    def test_save_member_profile_blocks_cross_user_ign_hijacking(self, isolated_sqlite_db):
        real_uid = 123456789012345678
        fake_uid = 999999999999999999

        app_id = db_members.save_application(
            user_id=real_uid,
            username="real_member",
            ign="Meowi",
            current_class="High Wizard",
            alt_class="Professor",
            title="Guild Leader",
            gears="Max",
            ticket_channel_id=101,
        )
        claim = db_members.claim_application_for_review(app_id, 1, "System")
        db_members.finalize_application_approval(app_id, 1, claim["claim_token"], "System")
        assert db_members.save_member_profile(
            real_uid,
            1,
            {"ign": "Meowi", "class": "High Wizard", "hp": 500000, "gear_rating": 90000},
        ) is True

        # Synthetic/different positive user_id attempting to save profile with 'Meowi' must be rejected
        ok = db_members.save_member_profile(
            fake_uid,
            1,
            {"ign": "Meowi", "class": "Assassin Cross", "hp": 100, "gear_rating": 100},
        )
        assert ok is False

        # Verify real member's profile and approved application were NOT overwritten
        real_prof = db_members.get_member_profile(real_uid)
        assert real_prof["ign"] == "Meowi"
        assert real_prof["game_class"] == "High Wizard"
        assert real_prof["hp"] == 500000
        assert db_members.get_member_profile(fake_uid) is None

        real_app = db_members.get_member_by_user_id_and_profile(real_uid)
        assert real_app["current_class"] == "High Wizard"

        # update_member_class_by_ign with wrong user_id also refuses to overwrite
        assert db_members.update_member_class_by_ign("Meowi", "Stalker", user_id=fake_uid) is False
        assert db_members.get_member_by_user_id_and_profile(real_uid)["current_class"] == "High Wizard"

    def test_save_member_profile_persists_explicit_zero_and_clear_resets(self, isolated_sqlite_db):
        uid = 222333444
        assert db_members.save_member_profile(
            uid,
            1,
            {
                "ign": "StatResetHero",
                "class": "Lord Knight",
                "hp": 150,
                "base_atk": 4500,
                "pdmg_bonus": 25.5,
                "gear_rating": 80000,
                "enhancement_weapon": "+15",
                "title": "Conqueror",
            },
        ) is True

        # 1. Partial update omitting hp/base_atk preserves existing values, while explicit 0 resets hp and pdmg_bonus
        assert db_members.save_member_profile(
            uid,
            1,
            {
                "hp": 0,
                "pdmg_bonus": 0.0,
                "enhancement_weapon": "",
                "title": "",
            },
        ) is True

        prof = db_members.get_member_profile(uid)
        assert prof["hp"] == 0
        assert prof["pdmg_bonus"] == 0.0
        assert prof["enhancement_weapon"] == ""
        assert prof["title"] == ""
        # Omitted fields remain intact
        assert prof["base_atk"] == 4500
        assert prof["gear_rating"] == 80000

    def test_get_member_ign_map_prioritizes_newest_approved_application(self, isolated_sqlite_db):
        uid = 777888999
        app1 = db_members.save_application(
            user_id=uid,
            username="old_user",
            ign="HeroName",
            current_class="Archbishop",
            alt_class="N/A",
            title="N/A",
            gears="N/A",
            ticket_channel_id=1,
        )
        db_conn.execute_query(
            "UPDATE applications SET status = 'approved', approved_at = '2026-01-01 00:00:00' WHERE id = ?",
            (app1,),
        )

        app2 = db_members.save_application(
            user_id=uid,
            username="new_user",
            ign="HeroName",
            current_class="Warlock",
            alt_class="N/A",
            title="N/A",
            gears="N/A",
            ticket_channel_id=2,
        )
        db_conn.execute_query(
            "UPDATE applications SET status = 'approved', approved_at = '2026-06-01 00:00:00' WHERE id = ?",
            (app2,),
        )

        ign_map = db_members.get_member_ign_map()
        assert ign_map["heroname"]["class"] == "Warlock"
        assert ign_map[str(uid)]["class"] == "Warlock"


class TestStep13CAtomicRenameAndEventScopedLoa:
    """Verifies B03-F18 and B03-F07."""

    def test_rename_member_atomic_updates_all_tables_and_rolls_back_on_3rd_table_failure(
        self, isolated_sqlite_db, monkeypatch
    ):
        uid = 888111222
        app_id = db_members.save_application(
            user_id=uid,
            username="rename_user",
            ign="OldName",
            current_class="Paladin",
            alt_class="N/A",
            title="N/A",
            gears="N/A",
            ticket_channel_id=50,
        )
        claim = db_members.claim_application_for_review(app_id, 1, "Officer")
        db_members.finalize_application_approval(app_id, 1, claim["claim_token"], "Officer")
        db_members.save_member_profile(uid, 1, {"ign": "OldName", "class": "Paladin", "hp": 1000})
        db_settings.set_setting(f"user_ign_map_{uid}", "OldName")
        db.save_tactical_lineup_db("Elite", [{"group": "G1", "members": [{"ign": "OldName"}]}])
        db.create_job_change_request(uid, "OldName", "Paladin", "Lord Knight", "Need DPS")

        # 1. Inject a failure on the 3rd table (UPDATE member_profiles) and verify 1st (applications) and 2nd (guild_settings) roll back
        real_get_conn = db_conn.get_sqlite_connection

        class FailingThirdTableCursor:
            def __init__(self, real_cur):
                self._cur = real_cur

            def execute(self, sql, params=()):
                if "UPDATE member_profiles" in sql:
                    raise sqlite3.OperationalError("simulated failure on 3rd table member_profiles")
                return self._cur.execute(sql, params)

            def fetchone(self):
                return self._cur.fetchone()

            def fetchall(self):
                return self._cur.fetchall()

            def __getattr__(self, name):
                return getattr(self._cur, name)

        class FailingThirdTableConn:
            def __init__(self, real_c):
                self._c = real_c

            def cursor(self):
                return FailingThirdTableCursor(self._c.cursor())

            def commit(self):
                return self._c.commit()

            def rollback(self):
                return self._c.rollback()

            def close(self):
                return self._c.close()

        monkeypatch.setattr(db_conn, "get_sqlite_connection", lambda: FailingThirdTableConn(real_get_conn()))

        with pytest.raises(sqlite3.OperationalError, match="simulated failure on 3rd table"):
            database.rename_member_atomic(uid, "AbortedName", old_ign="OldName")

        # Restore normal connection and verify full rollback across all tables
        monkeypatch.setattr(db_conn, "get_sqlite_connection", real_get_conn)
        assert db_members.get_member_by_user_id_and_profile(uid)["ign"] == "OldName"
        assert db_settings.get_setting(f"user_ign_map_{uid}") == "OldName"
        assert db_members.get_member_profile(uid)["ign"] == "OldName"

        # 2. Normal atomic rename updates all tables including tactical_lineups and job_change_requests
        assert database.rename_member_atomic(uid, "NewName", old_ign="OldName") is True
        assert db_members.get_member_by_user_id_and_profile(uid)["ign"] == "NewName"
        assert db_settings.get_setting(f"user_ign_map_{uid}") == "NewName"
        assert db_members.get_member_profile(uid)["ign"] == "NewName"
        lineup = db.get_tactical_lineup_db("Elite")
        assert lineup[0]["members"][0]["ign"] == "NewName"
        job_req = db.get_active_job_request(uid)
        assert job_req["ign"] == "NewName"

    def test_get_member_loa_does_not_hide_earlier_event_loa_behind_newer_unrelated_loa(
        self, isolated_sqlite_db
    ):
        # Member records an LOA for KVM first, then a second LOA for GVG on the same date
        db_attendance.record_loa(
            message_id="msg-1",
            user_id="444",
            ign="MultiLoaHero",
            status="LOA",
            affected_events=["KVM"],
            target_date_utc7="2026-10-29",
            raw_text="LOA KVM tonight",
        )
        db_attendance.record_loa(
            message_id="msg-2",
            user_id="444",
            ign="MultiLoaHero",
            status="LATE",
            affected_events=["GVG"],
            target_date_utc7="2026-10-29",
            raw_text="Late for GVG tonight",
        )

        loa_gvg = db_attendance.get_member_loa("MultiLoaHero", "2026-10-29", "GVG")
        assert loa_gvg is not None
        assert loa_gvg["message_id"] == "msg-2"

        loa_kvm = db_attendance.get_member_loa("MultiLoaHero", "2026-10-29", "KVM")
        assert loa_kvm is not None
        assert loa_kvm["message_id"] == "msg-1"

        loa_other = db_attendance.get_member_loa("MultiLoaHero", "2026-10-29", "MVP_HUNT")
        assert loa_other is None
