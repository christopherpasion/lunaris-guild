from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import sqlite3
import pytest
import discord
from discord.ext import commands

import config
import database
import cogs.attendance as att_mod
from cogs.attendance import (
    AttendanceCog,
    AttendanceConfirmView,
    AttendanceEventChoiceView,
    AttendanceSetupView,
    InteractiveAttendanceView,
    resolve_signup_status_contract,
    resolve_verified_member_ign,
)
import services.attendance_ocr as attendance_ocr
import services.gl_absent_sync as gl_absent_sync
import services.loa_parser as loa_parser


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def isolated_sqlite_db(tmp_path, monkeypatch):
    """Provides an isolated temporary SQLite database with core onboarding + attendance tables."""
    db_file = str(tmp_path / "test_step_1_8a.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setattr("db.connection.DB_PATH", db_file)
    monkeypatch.setattr("db.members.DB_PATH", db_file)
    monkeypatch.setattr("db.attendance._ATTENDANCE_INIT_PATHS", set())
    database.init_db()
    database.init_attendance_tables(force=True)
    return db_file


def _seed_approved_member(user_id: int, ign: str, current_class: str = "High Wizard", status: str = "approved"):
    now = "2026-10-29 10:00:00"
    database.execute_query(
        """
        INSERT INTO applications (
            user_id, username, ign, current_class, alt_class, title, gears,
            ticket_channel_id, status, created_at, updated_at, game_profile_name, field_data
        )
        VALUES (?, ?, ?, ?, '', '', '', ?, ?, ?, ?, 'General Guild', '{}')
        """,
        (user_id, f"user_{user_id}", ign, current_class, user_id + 1000, status, now, now),
        commit=True,
    )


def _make_fake_pg(events_by_id=None, members_by_discord=None, existing_attendance=None):
    """Builds a transactional in-memory PostgreSQL connection/cursor double tracking commits and rollbacks."""
    state = {
        "events": dict(events_by_id or {}),  # event_id -> guild_uuid
        "members": dict(members_by_discord or {}),  # (guild_uuid, discord_id_or_ign) -> member_uuid
        "attendance": dict(existing_attendance or {}),  # (event_id, member_id) -> (status, penalty, note)
        "queries": [],
        "commits": 0,
        "rollbacks": 0,
        "autocommit_set": False,
        "event_seq": len(events_by_id or {}),
    }

    class FakeCursor:
        def __init__(self, conn):
            self._conn = conn
            self._last_rows = []

        def execute(self, sql, params=()):
            norm_sql = " ".join(sql.split())
            state["queries"].append((norm_sql, params))
            self._last_rows = []

            if "INSERT INTO public.events" in norm_sql:
                guild_uuid, name, ev_type, _starts_at = params
                state["event_seq"] += 1
                new_id = f"ev-{state['event_seq']}"
                self._conn.staged_events[new_id] = (guild_uuid, name, ev_type)
                self._last_rows = [(new_id,)]
            elif "SELECT id FROM public.events WHERE id = %s AND guild_id = %s" in norm_sql:
                ev_id, g_uuid = params
                owner_guild = self._conn.staged_events.get(ev_id, (state["events"].get(ev_id),))[0]
                if owner_guild == g_uuid:
                    self._last_rows = [(ev_id,)]
            elif "SELECT id FROM public.members" in norm_sql:
                g_uuid, d_id, clean_ign, _d_id2 = params
                m_id = state["members"].get((g_uuid, str(d_id))) or state["members"].get(
                    (g_uuid, f"unlinked:{clean_ign.lower()}")
                )
                if m_id:
                    self._last_rows = [(m_id,)]
            elif "SELECT status::text FROM public.attendance" in norm_sql:
                ev_id, m_id = params
                cur_val = self._conn.staged_attendance.get((ev_id, m_id)) or state["attendance"].get((ev_id, m_id))
                if cur_val:
                    self._last_rows = [(cur_val[0],)]
            elif "INSERT INTO public.attendance" in norm_sql:
                ev_id, m_id, pg_status, pen, note = params
                valid_enum = {"RSVP", "Confirmed", "Late", "Excused", "Unavailable", "No Show", "AFK"}
                if pg_status not in valid_enum:
                    raise ValueError(f"invalid input value for enum attendance_status: {pg_status}")
                self._conn.staged_attendance[(ev_id, m_id)] = (pg_status, pen, note)
            elif "UPDATE public.members SET discord_id = %s" in norm_sql:
                self._conn.staged_member_updates.append(params)

        def fetchone(self):
            return self._last_rows[0] if self._last_rows else None

        def close(self):
            pass

    class FakeConn:
        def __init__(self):
            self._autocommit = False
            self.staged_attendance = {}
            self.staged_events = {}
            self.staged_member_updates = []

        @property
        def autocommit(self):
            return self._autocommit

        @autocommit.setter
        def autocommit(self, val):
            if val:
                state["autocommit_set"] = True
            self._autocommit = val

        def cursor(self):
            return FakeCursor(self)

        def commit(self):
            state["commits"] += 1
            for k, v in self.staged_events.items():
                state["events"][k] = v[0]
            self.staged_events.clear()
            state["attendance"].update(self.staged_attendance)
            self.staged_attendance.clear()
            state.setdefault("member_updates", []).extend(self.staged_member_updates)
            self.staged_member_updates.clear()

        def rollback(self):
            state["rollbacks"] += 1
            self.staged_events.clear()
            self.staged_attendance.clear()
            self.staged_member_updates.clear()

        def close(self):
            pass

    @contextmanager
    def fake_db_tx(conn):
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return FakeConn, fake_db_tx, state


# ---------------------------------------------------------------------------
# 1. B07-F01: Signup Status Mapping Contract & Approved LOA Preservation
# ---------------------------------------------------------------------------

def test_b07_f01_signup_status_contract_valid_and_invalid():
    yes_bool = resolve_signup_status_contract(True)
    assert (yes_bool.canonical, yes_bool.sheet_value, yes_bool.pg_status, yes_bool.penalty) == (
        "YES",
        True,
        "Confirmed",
        0,
    )

    maybe_spec = resolve_signup_status_contract("MAYBE")
    assert (maybe_spec.canonical, maybe_spec.sheet_value, maybe_spec.pg_status, maybe_spec.penalty) == (
        "MAYBE",
        "MAYBE",
        "RSVP",
        0,
    )

    no_str = resolve_signup_status_contract("NO")
    assert (no_str.canonical, no_str.sheet_value, no_str.pg_status, no_str.penalty, no_str.preserve_excused) == (
        "NO",
        "NO",
        "No Show",
        20,
        True,
    )

    no_bool = resolve_signup_status_contract(False)
    assert (no_bool.canonical, no_bool.pg_status, no_bool.penalty, no_bool.preserve_excused) == (
        "NO",
        "No Show",
        20,
        True,
    )

    assert resolve_signup_status_contract("LATE").pg_status == "Late"
    assert resolve_signup_status_contract("EXCUSED").pg_status == "Excused"
    assert resolve_signup_status_contract("UNAVAILABLE").pg_status == "Unavailable"
    assert resolve_signup_status_contract("AFK").pg_status == "AFK"
    assert resolve_signup_status_contract("NO_SHOW").pg_status == "No Show"

    # Reject invalid, numeric, empty, or non-signup lifecycle statuses instead of defaulting to 'No Show'
    for bad in (None, 0, 1, "", "   ", "PENDING", "REJECTED", "CANCELLED", "UNKNOWN_STATUS"):
        with pytest.raises(ValueError):
            resolve_signup_status_contract(bad)


@pytest.mark.anyio
async def test_b07_f01_yes_maybe_no_and_preserve_excused_in_supabase(isolated_sqlite_db):
    _seed_approved_member(1001, "AlphaHero")
    _seed_approved_member(1002, "LoaHero")

    # LoaHero has an active advance EXCUSED LOA on 2026-10-29
    database.record_loa(
        message_id="msg_loa_1002",
        user_id="1002",
        ign="LoaHero",
        status="EXCUSED",
        affected_events=["GUILD_LEAGUE"],
        target_date_utc7="2026-10-29",
        raw_text="Out of town",
    )

    FakeConn, fake_tx, pg_state = _make_fake_pg(
        events_by_id={"ev-gl-1": "guild-uuid-1"},
        members_by_discord={
            ("guild-uuid-1", "1001"): "mem-1001",
            ("guild-uuid-1", "1002"): "mem-1002",
        },
    )

    database.register_attendance_signup_panel(
        event_key="ev-gl-1",
        pg_event_id="ev-gl-1",
        discord_guild_id=777,
        event_title="Guild League",
        sheet_tab="Elite",
        event_date_utc7="2026-10-29",
    )

    view = InteractiveAttendanceView(
        event_title="Guild League",
        host_mention="<@999>",
        sheet_tab="Elite",
        event_id="ev-gl-1",
        event_key="ev-gl-1",
        guild_uuid="guild-uuid-1",
        discord_guild_id=777,
        event_date_utc7="2026-10-29",
    )

    with patch("cogs.attendance.sheets_service.update_single_member_attendance_in_sheet") as mock_sheet, patch(
        "services.supabase_service.get_pg_connection", side_effect=FakeConn
    ), patch("services.supabase_service.get_guild_id", return_value="guild-uuid-1"), patch(
        "services.supabase_service._db_transaction", side_effect=fake_tx
    ):
        # 1. AlphaHero clicks Yes -> Confirmed (0)
        await view._sync_member_to_sheet(1001, "AlphaHero", True, seq=0)
        assert pg_state["attendance"][("ev-gl-1", "mem-1001")][:2] == ("Confirmed", 0)
        assert mock_sheet.call_args[0][2] is True

        # 2. AlphaHero clicks Maybe -> RSVP (0) (previously misclassified as 'No Show', 20!)
        await view._sync_member_to_sheet(1001, "AlphaHero", "MAYBE", seq=0)
        assert pg_state["attendance"][("ev-gl-1", "mem-1001")][:2] == ("RSVP", 0)

        # 3. AlphaHero clicks No (without LOA) -> No Show (20)
        await view._sync_member_to_sheet(1001, "AlphaHero", "NO", seq=0)
        assert pg_state["attendance"][("ev-gl-1", "mem-1001")][:2] == ("No Show", 20)

        # 4. LoaHero clicks No (WITH active approved LOA) -> Preserves Excused (0)!
        await view._sync_member_to_sheet(1002, "LoaHero", "NO", seq=0)
        assert pg_state["attendance"][("ev-gl-1", "mem-1002")][:2] == ("Excused", 0)
        assert pg_state["autocommit_set"] is False


# ---------------------------------------------------------------------------
# 2. B07-F02: Event Binding, Isolation, Duplicates, Cross-Guild & Stale Guard
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b07_f02_concurrent_elite_sub_and_same_title_event_isolation(isolated_sqlite_db):
    _seed_approved_member(2001, "EliteKnight")
    _seed_approved_member(2002, "SubSniper")

    FakeConn, fake_tx, pg_state = _make_fake_pg(
        members_by_discord={
            ("guild-uuid-1", "2001"): "mem-2001",
            ("guild-uuid-1", "2002"): "mem-2002",
        }
    )

    with patch("services.supabase_service.get_pg_connection", side_effect=FakeConn), patch(
        "services.supabase_service.get_guild_id", return_value="guild-uuid-1"
    ), patch("services.supabase_service._db_transaction", side_effect=fake_tx):
        ev_elite, g_uuid1 = att_mod.create_attendance_panel_event_in_supabase(
            "Guild League", "Elite", "2026-10-29", "20:00"
        )
        ev_sub, g_uuid2 = att_mod.create_attendance_panel_event_in_supabase(
            "Guild League", "Sub", "2026-10-29", "20:00"
        )
        ev_repeat, _ = att_mod.create_attendance_panel_event_in_supabase(
            "Guild League", "Elite", "2026-11-05", "20:00"
        )

    assert ev_elite != ev_sub != ev_repeat
    assert g_uuid1 == g_uuid2 == "guild-uuid-1"

    database.register_attendance_signup_panel(
        event_key=ev_elite, pg_event_id=ev_elite, discord_guild_id=555, event_title="Guild League", sheet_tab="Elite"
    )
    database.register_attendance_signup_panel(
        event_key=ev_sub, pg_event_id=ev_sub, discord_guild_id=555, event_title="Guild League", sheet_tab="Sub"
    )

    view_elite = InteractiveAttendanceView(
        "Guild League", "<@1>", "Elite", event_id=ev_elite, event_key=ev_elite, guild_uuid=g_uuid1, discord_guild_id=555
    )
    view_sub = InteractiveAttendanceView(
        "Guild League", "<@1>", "Sub", event_id=ev_sub, event_key=ev_sub, guild_uuid=g_uuid2, discord_guild_id=555
    )

    def _mk_inter(uid: int, gid: int = 555):
        inter = MagicMock(spec=discord.Interaction)
        inter.guild_id = gid
        inter.user = MagicMock()
        inter.user.id = uid
        inter.user.display_name = f"Disp_{uid}"
        inter.response.edit_message = AsyncMock()
        inter.response.send_message = AsyncMock()
        return inter

    with patch("cogs.attendance.sheets_service.update_single_member_attendance_in_sheet"), patch(
        "services.supabase_service.get_pg_connection", side_effect=FakeConn
    ), patch("services.supabase_service.get_guild_id", return_value="guild-uuid-1"), patch(
        "services.supabase_service._db_transaction", side_effect=fake_tx
    ):
        await view_elite.yes_button.callback(_mk_inter(2001))
        await view_sub.maybe_button.callback(_mk_inter(2002))
        import asyncio
        await asyncio.gather(*list(view_elite._pending_sync_tasks), *list(view_sub._pending_sync_tasks))

        assert pg_state["attendance"][(ev_elite, "mem-2001")][:2] == ("Confirmed", 0)
        assert pg_state["attendance"][(ev_sub, "mem-2002")][:2] == ("RSVP", 0)
        assert (ev_sub, "mem-2001") not in pg_state["attendance"]
        assert (ev_elite, "mem-2002") not in pg_state["attendance"]
        # Ensure zero ILIKE or ORDER BY starts_at DESC fallback queries were issued
        for sql, _ in pg_state["queries"]:
            assert "ILIKE" not in sql
            assert "ORDER BY starts_at DESC" not in sql

        # Duplicate click on Elite panel is suppressed without extra writes
        commits_before = pg_state["commits"]
        dup_inter = _mk_inter(2001)
        await view_elite.yes_button.callback(dup_inter)
        dup_inter.response.send_message.assert_called_once()
        assert "already recorded" in dup_inter.response.send_message.call_args[0][0]
        assert pg_state["commits"] == commits_before

        # Cross-guild interaction is blocked
        wrong_guild_inter = _mk_inter(2001, gid=999)
        await view_elite.no_button.callback(wrong_guild_inter)
        wrong_guild_inter.response.send_message.assert_called_once()
        assert "Guild mismatch" in wrong_guild_inter.response.send_message.call_args[0][0]


@pytest.mark.anyio
async def test_b07_f02_deleted_event_and_stale_sequence_blocked(isolated_sqlite_db):
    _seed_approved_member(2010, "ChronoMage")

    # 1. Deleted event in Supabase -> no fallback write to another event!
    FakeConn, fake_tx, pg_state = _make_fake_pg(
        events_by_id={"other-latest-event": "guild-uuid-1"},
        members_by_discord={("guild-uuid-1", "2010"): "mem-2010"},
    )
    view = InteractiveAttendanceView(
        "Guild League",
        "<@1>",
        "Elite",
        event_id="deleted-ev-id",
        event_key="deleted-ev-id",
        guild_uuid="guild-uuid-1",
        discord_guild_id=555,
    )

    with patch("cogs.attendance.sheets_service.update_single_member_attendance_in_sheet"), patch(
        "services.supabase_service.get_pg_connection", side_effect=FakeConn
    ), patch("services.supabase_service.get_guild_id", return_value="guild-uuid-1"), patch(
        "services.supabase_service._db_transaction", side_effect=fake_tx
    ):
        await view._sync_member_to_sheet(2010, "ChronoMage", True, seq=0)
        assert pg_state["attendance"] == {}
        assert pg_state["rollbacks"] == 1

    # 2. Stale sequence guard in SQLite & view background task
    database.register_attendance_signup_panel(
        event_key="panel-seq-1",
        discord_guild_id=555,
        event_title="Siege",
        sheet_tab="Elite",
    )
    res_new = database.record_attendance_event_signup(
        event_key="panel-seq-1",
        discord_guild_id=555,
        user_id=2010,
        ign="ChronoMage",
        status="YES",
        pg_status="Confirmed",
        penalty=0,
        version_seq=2,
    )
    assert res_new["applied"] is True

    res_stale = database.record_attendance_event_signup(
        event_key="panel-seq-1",
        discord_guild_id=555,
        user_id=2010,
        ign="ChronoMage",
        status="NO",
        pg_status="No Show",
        penalty=20,
        version_seq=1,
    )
    assert res_stale["stale"] is True
    rows = database.get_attendance_event_signups("panel-seq-1")
    assert len(rows) == 1
    assert rows[0]["status"] == "YES"
    assert rows[0]["version_seq"] == 2

    # Deleted SQLite panel row raises LookupError on signup
    database.execute_query("DELETE FROM attendance_signup_panels WHERE event_key = 'panel-seq-1';", commit=True)
    with pytest.raises(LookupError):
        database.record_attendance_event_signup(
            event_key="panel-seq-1",
            discord_guild_id=555,
            user_id=2010,
            ign="ChronoMage",
            status="YES",
            pg_status="Confirmed",
            penalty=0,
            version_seq=3,
        )


# ---------------------------------------------------------------------------
# 3. B07-F03: Verified Member Identity Binding (No Display-Name Spoofing)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b07_f03_rejects_unmapped_pending_and_numeric_collision_users(isolated_sqlite_db):
    # Approved member whose IGN happens to be numeric "555001", owned by user_id=888888
    _seed_approved_member(888888, "555001")
    # Pending applicant with user_id=555002
    _seed_approved_member(555002, "PendingApplicant", status="pending")
    # Rejected applicant with user_id=555003
    _seed_approved_member(555003, "RejectedApplicant", status="rejected")

    # Unmapped user 555001 must NOT collide with IGN "555001"!
    assert resolve_verified_member_ign(555001) is None
    assert resolve_verified_member_ign(555002) is None
    assert resolve_verified_member_ign(555003) is None
    assert resolve_verified_member_ign(888888) == "555001"

    # InteractiveAttendanceView rejects unmapped user trying to spoof an officer's display_name
    view = InteractiveAttendanceView("Guild League", "<@1>", "Elite", discord_guild_id=777)
    spoof_inter = MagicMock(spec=discord.Interaction)
    spoof_inter.guild_id = 777
    spoof_inter.user = MagicMock()
    spoof_inter.user.id = 555001
    spoof_inter.user.display_name = "GuildLeaderIGN"
    spoof_inter.response.send_message = AsyncMock()
    spoof_inter.response.edit_message = AsyncMock()

    await view.yes_button.callback(spoof_inter)
    assert view.yes_members == set()
    spoof_inter.response.edit_message.assert_not_called()
    spoof_inter.response.send_message.assert_called_once()
    assert "not mapped to an approved guild member IGN" in spoof_inter.response.send_message.call_args[0][0]

    # LOA channel listener ignores unmapped user without calling loa_parser or recording LOA
    intents = discord.Intents.default()
    bot = commands.Bot(command_prefix="!", intents=intents)
    with patch("discord.ext.tasks.Loop.start"):
        cog = AttendanceCog(bot)

    msg = MagicMock(spec=discord.Message)
    msg.author.bot = False
    msg.author.id = 555001
    msg.author.name = "spoofer"
    msg.author.display_name = "GuildLeaderIGN"
    msg.channel.id = getattr(config, "LOA_CHANNEL_ID", 1555966967116996628)
    msg.content = "absent today guild league emergency"

    with patch("services.loa_parser.parse_loa_message_async", new_callable=AsyncMock) as mock_parse:
        await cog.on_loa_channel_message(msg)
        mock_parse.assert_not_called()

    # Role grant / loss & member remove refuse to use nickname/display_name for unmapped user
    role_member = MagicMock(spec=discord.Role)
    role_member.id = config.MEMBER_ROLE_ID
    role_member.name = "Member - RONW"

    before = MagicMock(spec=discord.Member)
    before.id = 555001
    before.roles = []
    before.display_name = "GuildLeaderIGN"
    before.nick = "GuildLeaderIGN"

    after = MagicMock(spec=discord.Member)
    after.id = 555001
    after.roles = [role_member]
    after.name = "spoofer"
    after.display_name = "GuildLeaderIGN"
    after.nick = "GuildLeaderIGN"

    FakeConn, fake_tx, pg_state = _make_fake_pg()
    with patch("services.supabase_service.get_pg_connection", side_effect=FakeConn), patch(
        "services.supabase_service._db_transaction", side_effect=fake_tx
    ), patch("cogs.attendance.sheets_service.sync_role_members_to_sheet") as mock_sync_role:
        await cog.on_member_update(before, after)
        assert pg_state["queries"] == []
        await cog.on_member_update(after, before)
        await cog.on_member_remove(after)
        mock_sync_role.assert_not_called()


# ---------------------------------------------------------------------------
# 4. B07-F04: Preview Isolation (Preview -> Discard Zero Mutation & Rollback)
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b07_f04_preview_discard_zero_db_writes_and_confirm_rollback(isolated_sqlite_db):
    # Seed an existing active Discord LOA for "ExistingLoaHero"
    database.record_loa(
        message_id="discord_msg_99",
        user_id="3001",
        ign="ExistingLoaHero",
        status="EXCUSED",
        affected_events=["GUILD_LEAGUE"],
        target_date_utc7="2026-10-29",
        raw_text="Doctor appointment",
    )

    def _snapshot_loas():
        return database.execute_query(
            "SELECT message_id, user_id, ign, status, affected_events, target_date_utc7, is_active FROM attendance_loas ORDER BY id ASC",
            fetch_all=True,
        )

    baseline_snapshot = _snapshot_loas()

    # Mock Google Sheets where:
    # - DB tab has ["ExistingLoaHero", "ManualSheetHero", "OfflineAwolHero"]
    # - Attendance tab has manual edits on 2026-10-29 Guild League:
    #   * ExistingLoaHero marked "Present" (would clear LOA if synced!)
    #   * ManualSheetHero marked "Excused" (would insert sheet_ LOA if synced!)
    ws_db = MagicMock()
    ws_db.col_values.return_value = ["IGN", "ExistingLoaHero", "ManualSheetHero", "OfflineAwolHero"]

    ws_att = MagicMock()
    ws_att.row_values.return_value = ["IGN", "2026-10-29 Thu - Guild League"]
    ws_att.get_all_values.return_value = [
        ["IGN", "2026-10-29 Thu - Guild League"],
        ["ExistingLoaHero", "Present"],
        ["ManualSheetHero", "Excused"],
        ["OfflineAwolHero", ""],
    ]

    fake_sh = MagicMock()
    fake_sh.worksheet.side_effect = lambda name: ws_db if name == "DB" else ws_att
    fake_gc = MagicMock()
    fake_gc.open_by_key.return_value = fake_sh

    with patch("services.attendance_ocr.get_gspread_client", return_value=fake_gc), patch(
        "services.gl_absent_sync.get_gspread_client", return_value=fake_gc
    ):
        preview = attendance_ocr.cross_reference_attendance(
            scanned_members=[{"ign": "OfflineAwolHero", "is_offline": True, "status_text": "Offline 2h"}],
            target_date_utc7="2026-10-29",
            event_name="Guild League",
        )

    # Preview reflects planned sheet edits accurately in memory:
    assert preview["member_statuses"]["ManualSheetHero"] == "Excused"
    assert preview["member_statuses"]["ExistingLoaHero"] == "Present"
    assert preview["member_statuses"]["OfflineAwolHero"] == "Absent"
    assert len(preview["pending_loa_db_actions"]) == 2

    # CRITICAL (B07-F04): SQLite database MUST remain 100% untouched during preview!
    assert _snapshot_loas() == baseline_snapshot

    # Preview -> Discard leaves SQLite 100% identical to baseline
    confirm_view_discard = AttendanceConfirmView("2026-10-29 Thu - Guild League", dict(preview))
    inter_discard = MagicMock(spec=discord.Interaction)
    inter_discard.response.edit_message = AsyncMock()
    with patch("cogs.attendance.is_officer", return_value=True):
        await confirm_view_discard.discard_button.callback(inter_discard)
    assert _snapshot_loas() == baseline_snapshot

    # Confirm with simulated mid-transaction DB failure rolls back ALL SQLite mutations!
    bad_actions = list(preview["pending_loa_db_actions"]) + [{"op": "INVALID_UNSUPPORTED_OP"}]
    with pytest.raises(ValueError):
        gl_absent_sync.apply_pending_loa_db_actions(bad_actions, raise_on_error=True)
    assert _snapshot_loas() == baseline_snapshot

    # Confirm with sheet failure leaves is_saved=False and commits zero SQLite mutations
    confirm_view_fail = AttendanceConfirmView("2026-10-29 Thu - Guild League", dict(preview))
    inter_fail = MagicMock(spec=discord.Interaction)
    inter_fail.response.defer = AsyncMock()
    inter_fail.followup.send = AsyncMock()
    with patch("cogs.attendance.is_officer", return_value=True), patch(
        "services.attendance_ocr.sync_attendance_to_sheet", side_effect=RuntimeError("Sheets API 503")
    ):
        await confirm_view_fail.confirm_button.callback(inter_fail)
    assert confirm_view_fail.is_saved is False
    assert _snapshot_loas() == baseline_snapshot

    # Successful Confirm commits sheet + atomic SQLite LOA actions cleanly
    confirm_view_ok = AttendanceConfirmView("2026-10-29 Thu - Guild League", dict(preview))
    inter_ok = MagicMock(spec=discord.Interaction)
    inter_ok.response.defer = AsyncMock()
    inter_ok.edit_original_response = AsyncMock()
    with patch("cogs.attendance.is_officer", return_value=True), patch(
        "services.attendance_ocr.sync_attendance_to_sheet",
        return_value={"success": True, "col_idx": 11, "updated_rows": 3},
    ):
        await confirm_view_ok.confirm_button.callback(inter_ok)

    assert confirm_view_ok.is_saved is True
    after_confirm = {r["ign"]: r for r in _snapshot_loas()}
    assert after_confirm["ExistingLoaHero"]["is_active"] == 0
    assert after_confirm["ManualSheetHero"]["status"] == "EXCUSED"
    assert after_confirm["ManualSheetHero"]["is_active"] == 1


# ---------------------------------------------------------------------------
# 5. B07-F06: Weekday Resolution & Strict ISO Calendar Date Validation
# ---------------------------------------------------------------------------

def test_b07_f06_scheduled_event_weekday_resolution_across_all_days():
    utc7 = timezone(timedelta(hours=7))
    # 2026-10-26 is Monday (weekday=0) through 2026-11-01 Sunday (weekday=6)
    for offset in range(7):
        cur_dt = datetime(2026, 10, 26, 15, 0, tzinfo=utc7) + timedelta(days=offset)
        siege_date = loa_parser.resolve_scheduled_event_date_utc7("Siege", current_dt=cur_dt)
        gl1_date = loa_parser.resolve_scheduled_event_date_utc7("Guild League Match 1", current_dt=cur_dt)
        gl2_date = loa_parser.resolve_scheduled_event_date_utc7("Guild League Match 2", current_dt=cur_dt)
        gl_thu_date = loa_parser.resolve_scheduled_event_date_utc7("Guild League", current_dt=cur_dt)

        assert datetime.strptime(siege_date, "%Y-%m-%d").weekday() == 6  # Always Sunday!
        assert datetime.strptime(gl1_date, "%Y-%m-%d").weekday() == 1    # Always Tuesday!
        assert datetime.strptime(gl2_date, "%Y-%m-%d").weekday() == 1    # Always Tuesday!
        assert datetime.strptime(gl_thu_date, "%Y-%m-%d").weekday() == 3 # Always Thursday!


@pytest.mark.anyio
async def test_b07_f06_screenshot_cmd_rejects_invalid_calendar_dates():
    for invalid_d in ("2026-99-99", "2026-02-29", "2026-02-30", "2026-13-01", "2026-00-10", "29-10-2026"):
        with pytest.raises(ValueError):
            loa_parser.validate_iso_calendar_date(invalid_d)

    assert loa_parser.validate_iso_calendar_date("2026-10-29") == "2026-10-29"

    intents = discord.Intents.default()
    bot = commands.Bot(command_prefix="!", intents=intents)
    with patch("discord.ext.tasks.Loop.start"):
        cog = AttendanceCog(bot)

    inter = MagicMock(spec=discord.Interaction)
    inter.channel_id = 1556059568113717291
    inter.response.send_message = AsyncMock()
    inter.response.defer = AsyncMock()

    mock_att = MagicMock(spec=discord.Attachment)
    mock_att.read = AsyncMock(return_value=b"fake_img")

    with patch("cogs.attendance.is_officer", return_value=True):
        await cog.screenshot_cmd.callback(
            cog,
            inter,
            event="Siege",
            screenshot1=mock_att,
            event_date="2026-99-99",
        )

    inter.response.defer.assert_not_called()
    mock_att.read.assert_not_called()
    inter.response.send_message.assert_called_once()
    assert "Invalid `event_date`" in inter.response.send_message.call_args[0][0]
