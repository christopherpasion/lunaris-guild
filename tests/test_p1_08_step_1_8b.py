import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import db
import db.attendance as attendance_db
from cogs.attendance import (
    AttendanceCog,
    InteractiveAttendanceView,
    LOADMChoiceView,
    is_attendance_panel_expired,
    resolve_loa_events_for_date,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def isolated_sqlite_db(tmp_path, monkeypatch):
    """Sets up an isolated SQLite database for Step 1.8B regression testing."""
    db_file = str(tmp_path / "test_p1_08_step_1_8b.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setattr("db.connection.DB_PATH", db_file)
    monkeypatch.setattr("db.members.DB_PATH", db_file)
    monkeypatch.setattr("db.attendance._ATTENDANCE_INIT_PATHS", set())

    attendance_db.init_attendance_tables(force=True)
    return db_file


# ==============================================================================
# B07-F05 & B07-F08: Awaited Persistence & Entry Guards in LOADMChoiceView
# ==============================================================================


@pytest.mark.anyio
async def test_b07_f05_entry_guard_blocks_duplicate_clicks(isolated_sqlite_db):
    """Verifies LOADMChoiceView blocks duplicate rapid clicks once confirmed (B07-F05)."""
    mock_author = MagicMock()
    mock_author.id = 12345
    mock_author.mention = "<@12345>"
    mock_orig_msg = AsyncMock()
    mock_orig_msg.id = 9999
    mock_orig_msg.content = "absent next tue"

    view = LOADMChoiceView(
        author=mock_author,
        ign="TestPlayer",
        target_date="2026-11-03",
        status="EXCUSED",
        notes="Sick",
        original_message=mock_orig_msg,
        target_dates=["2026-11-03"],
    )
    view.is_confirmed = True

    mock_interaction = AsyncMock()
    mock_interaction.response.is_done = MagicMock(return_value=False)

    await view.record_selection(mock_interaction, ["ALL"], "Both Matches", "EXCUSED")

    # Should send informational message and exit early without mutating records
    mock_interaction.response.send_message.assert_called_once_with(
        "ℹ️ This leave request has already been processed.", ephemeral=True
    )
    assert attendance_db.get_user_active_loas("12345") == []


@pytest.mark.anyio
async def test_b07_f05_f08_persistence_failure_resets_guard_and_shows_error(isolated_sqlite_db):
    """Verifies that DB/Sheets persistence errors reset confirmation and notify user without claiming success (B07-F05, B07-F08)."""
    mock_author = MagicMock()
    mock_author.id = 55555
    mock_author.mention = "<@55555>"
    mock_orig_msg = AsyncMock()
    mock_orig_msg.id = 8888
    mock_orig_msg.content = "absent"

    view = LOADMChoiceView(
        author=mock_author,
        ign="FailingPlayer",
        target_date="2026-11-03",
        status="EXCUSED",
        notes="Doctor",
        original_message=mock_orig_msg,
        target_dates=["2026-11-03"],
    )

    mock_interaction = AsyncMock()
    mock_interaction.response.is_done = MagicMock(return_value=True)

    # Simulate database or sheets error
    with patch("database.record_loa", side_effect=RuntimeError("Disk I/O failure")), patch("services.gl_absent_sync.record_loa_to_attendance_sheet"):
        await view.record_selection(mock_interaction, ["GUILD_LEAGUE_MATCH_1"], "Match 1", "EXCUSED")

    # Entry guard should be reset so user can retry
    assert view.is_confirmed is False
    # No reaction added to original message
    mock_orig_msg.add_reaction.assert_not_called()
    # Error message dispatched
    mock_interaction.followup.send.assert_called_once()
    sent_embed = mock_interaction.followup.send.call_args[1]["embed"]
    assert "Error Saving Leave" in sent_embed.title
    assert "Disk I/O failure" in sent_embed.description


@pytest.mark.anyio
async def test_b07_f05_f08_awaited_persistence_confirms_after_writes(isolated_sqlite_db):
    """Verifies that DB and sheets writes complete before confirmation embed and reactions are sent (B07-F05, B07-F08)."""
    mock_author = MagicMock()
    mock_author.id = 77777
    mock_author.mention = "<@77777>"
    mock_orig_msg = AsyncMock()
    mock_orig_msg.id = 7770
    mock_orig_msg.content = "pass match 1"

    view = LOADMChoiceView(
        author=mock_author,
        ign="AwaitedPlayer",
        target_date="2026-11-03",
        status="EXCUSED",
        notes="Family dinner",
        original_message=mock_orig_msg,
        target_dates=["2026-11-03"],
    )

    mock_interaction = AsyncMock()
    mock_interaction.response.is_done = MagicMock(return_value=False)

    sheet_mock = MagicMock()
    with patch("services.gl_absent_sync.record_loa_to_attendance_sheet", sheet_mock):
        await view.record_selection(mock_interaction, ["GUILD_LEAGUE_MATCH_1"], "Guild League Match 1", "EXCUSED")

    assert view.is_confirmed is True
    # Verify row was persisted in SQLite
    loas = attendance_db.get_user_active_loas("77777", "2026-11-03")
    assert len(loas) == 1
    assert loas[0]["ign"] == "AwaitedPlayer"
    assert loas[0]["status"] == "EXCUSED"
    # Verify sheets sync was called
    sheet_mock.assert_called_once_with(
        "AwaitedPlayer",
        ["2026-11-03"],
        "EXCUSED",
        ["GUILD_LEAGUE_MATCH_1"],
        "Family dinner"
    )
    # Reaction was added
    mock_orig_msg.add_reaction.assert_called_once_with("⚠️")


# ==============================================================================
# B07-F07: Event-Specific Leave Cancellation & Multi-Date Event Scoping
# ==============================================================================


def test_b07_f07_cancel_user_loas_with_event_keys(isolated_sqlite_db):
    """Verifies cancel_user_loas narrows affected_events or deactivates only matching event LOAs (B07-F07)."""
    user_id = "998877"
    date_str = "2026-11-03"

    # Record multi-match LOA
    attendance_db.record_loa(
        message_id="msg_1",
        user_id=user_id,
        ign="DualMatchMember",
        status="EXCUSED",
        affected_events=["GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"],
        target_date_utc7=date_str,
        raw_text="pass both",
        notes="Work",
    )

    # Cancel only MATCH_1
    cancelled = attendance_db.cancel_user_loas(user_id, date_str, event_keys=["GUILD_LEAGUE_MATCH_1"])
    assert cancelled == 1

    # LOA must still be active for MATCH_2
    active = attendance_db.get_user_active_loas(user_id, date_str)
    assert len(active) == 1
    remaining_events = active[0]["affected_events"]
    assert remaining_events == ["GUILD_LEAGUE_MATCH_2"]

    # Cancelling a non-matching event (e.g. SIEGE) should not touch MATCH_2
    cancelled_siege = attendance_db.cancel_user_loas(user_id, date_str, event_keys=["SIEGE"])
    assert cancelled_siege == 0
    active = attendance_db.get_user_active_loas(user_id, date_str)
    assert len(active) == 1

    # Now cancel MATCH_2
    cancelled_m2 = attendance_db.cancel_user_loas(user_id, date_str, event_keys=["GUILD_LEAGUE_MATCH_2"])
    assert cancelled_m2 == 1
    # Now row should be fully inactive
    active = attendance_db.get_user_active_loas(user_id, date_str)
    assert len(active) == 0


def test_b07_f07_multi_date_event_scoping_resolution():
    """Verifies resolve_loa_events_for_date maps events per weekday accurately (B07-F07)."""
    # 2026-11-03 is Tuesday (weekday 1)
    # 2026-11-05 is Thursday (weekday 3)
    # 2026-11-08 is Sunday (weekday 6)

    chosen_gl1 = ["GUILD_LEAGUE_MATCH_1"]
    # On Tuesday: preserves GL Match 1
    assert resolve_loa_events_for_date("2026-11-03", chosen_gl1) == ["GUILD_LEAGUE_MATCH_1"]
    # On Thursday: maps to Thursday's single Guild League event
    assert resolve_loa_events_for_date("2026-11-05", chosen_gl1) == ["GUILD_LEAGUE"]
    # On Sunday: falls back to ALL (or doesn't apply non-applicable GL Match 1)
    assert resolve_loa_events_for_date("2026-11-08", chosen_gl1) == ["ALL"]

    # When ALL was chosen: preserves ALL across all days
    assert resolve_loa_events_for_date("2026-11-03", ["ALL"]) == ["ALL"]
    assert resolve_loa_events_for_date("2026-11-08", ["ALL"]) == ["ALL"]


# ==============================================================================
# B07-F21: Persistent Views Restoration on Restart & Close Time Enforcement
# ==============================================================================


def test_b07_f21_is_attendance_panel_expired():
    """Verifies close_time enforcement handles ISO strings and formatted timestamps (B07-F21)."""
    tz_utc7 = timezone(timedelta(hours=7))

    # Past close time (9:00 PM UTC+7 on 2026-10-25) evaluated at 10:00 PM UTC+7
    eval_now = datetime(2026, 10, 25, 22, 0, tzinfo=tz_utc7)
    assert is_attendance_panel_expired("2026-10-25", "21:00 (9:00 PM)", now_dt=eval_now) is True

    # Future close time evaluated at 8:00 PM UTC+7
    eval_future = datetime(2026, 10, 25, 20, 0, tzinfo=tz_utc7)
    assert is_attendance_panel_expired("2026-10-25", "21:00 (9:00 PM)", now_dt=eval_future) is False

    # ISO string format
    assert is_attendance_panel_expired(
        "2026-10-25",
        "2026-10-25T21:00:00+07:00",
        now_dt=eval_now
    ) is True


@pytest.mark.anyio
async def test_b07_f21_signup_rejected_when_close_time_expired(isolated_sqlite_db):
    """Verifies InteractiveAttendanceView rejects signups past close_time and updates SQLite panel (B07-F21)."""
    event_key = "panel_test_expired"
    attendance_db.register_attendance_signup_panel(
        event_key=event_key,
        discord_guild_id=123,
        event_title="Expired Guild League",
        sheet_tab="Main",
        event_date_utc7="2026-10-25",
        close_time="21:00 (9:00 PM UTC+7)",
    )

    view = InteractiveAttendanceView(
        event_title="Expired Guild League",
        host_mention="@Host",
        sheet_tab="Main",
        close_time="21:00 (9:00 PM UTC+7)",
        event_key=event_key,
        discord_guild_id=123,
        event_date_utc7="2026-10-25",
    )

    # Simulate interaction well past the close time
    mock_interaction = AsyncMock()
    mock_interaction.guild_id = 123
    mock_interaction.user.id = 1001

    with patch("cogs.attendance.resolve_verified_member_ign", return_value="VerifiedPlayer"):
        with patch("cogs.attendance.is_attendance_panel_expired", return_value=True):
            await view._handle_signup_interaction(mock_interaction, True)

    assert view.is_closed is True
    mock_interaction.response.send_message.assert_called_once_with(
        "❌ Attendance for this event is closed.", ephemeral=True
    )
    # Verify panel was marked closed in SQLite
    panel = attendance_db.get_attendance_signup_panel(event_key)
    assert panel["is_closed"] == 1


@pytest.mark.anyio
async def test_b07_f21_attendance_cog_restores_open_panels_on_startup(isolated_sqlite_db):
    """Verifies AttendanceCog.cog_load queries SQLite and restores views with member signup states (B07-F21)."""
    # 1. Register an open panel and signups in SQLite
    event_key = "startup_restore_panel"
    attendance_db.register_attendance_signup_panel(
        event_key=event_key,
        discord_guild_id=999,
        event_title="Restored Match",
        sheet_tab="Main",
        message_id="777888",
        event_date_utc7="2026-11-03",
        close_time="21:00 (9:00 PM)",
    )
    attendance_db.record_attendance_event_signup(
        event_key=event_key,
        discord_guild_id=999,
        user_id=101,
        ign="Hero1",
        status="YES",
        pg_status="Confirmed",
        penalty=0,
        version_seq=1,
    )
    attendance_db.record_attendance_event_signup(
        event_key=event_key,
        discord_guild_id=999,
        user_id=102,
        ign="Hero2",
        status="MAYBE",
        pg_status="Tentative",
        penalty=0,
        version_seq=1,
    )

    # 2. Mock Bot and load cog
    mock_bot = MagicMock()
    cog = AttendanceCog(mock_bot)

    with patch("cogs.attendance.is_attendance_panel_expired", return_value=False):
        await cog.cog_load()

    # 3. Assert bot.add_view was called with restored view and message_id
    assert mock_bot.add_view.called
    added_view = mock_bot.add_view.call_args[0][0]
    msg_kwarg = mock_bot.add_view.call_args[1].get("message_id")

    assert isinstance(added_view, InteractiveAttendanceView)
    assert added_view.event_key == event_key
    assert msg_kwarg == 777888
    # Assert signups were restored into view memory
    assert "Hero1" in added_view.yes_members
    assert "Hero2" in added_view.maybe_members
    assert added_view._user_signup_state[101] == "YES"
    assert added_view._user_signup_state[102] == "MAYBE"
