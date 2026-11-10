import asyncio
import json
import os
import sqlite3
import pytest
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, AsyncMock, patch

import database
from db.connection import get_sqlite_connection, transaction
from db.attendance import init_attendance_tables, replace_event_loa
from cogs.loa_desk import (
    parse_loa_status,
    get_event_timing,
    get_habol_target_events,
    HabolConfirmView,
    LOASubmissionModal,
    EventMultiSelectView,
    UTC7,
    EVENT_SCHEDULE,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path, monkeypatch):
    """Sets up an isolated SQLite database for each test."""
    db_file = str(tmp_path / "test_loa_desk.db")
    monkeypatch.setenv("DATABASE_PATH", db_file)
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: db_file)
    monkeypatch.setattr("database.get_sqlite_db_path", lambda: db_file)

    # Reset any cached init paths
    from db.attendance import _ATTENDANCE_INIT_PATHS
    _ATTENDANCE_INIT_PATHS.clear()
    init_attendance_tables(force=True)

    yield db_file


@pytest.fixture
def mock_discord_interaction():
    """Builds a mock discord.Interaction with standard response/followup mocks."""
    interaction = MagicMock()
    interaction.response = MagicMock()
    interaction.response.is_done.return_value = False
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    interaction.client = MagicMock()
    return interaction


# ============================================================================
# 1. B09-F01: AVAILABILITY STATUS PARSING TESTS
# ============================================================================

class TestAvailabilityParsingB09F01:
    """Tests that parse_loa_status accurately handles negation, lateness, and single-letter 'g'."""

    @pytest.mark.parametrize(
        "input_text, expected_status",
        [
            ("arriving late", "LATE"),
            ("late", "LATE"),
            ("habol ako", "LATE"),
            ("traffic delay", "LATE"),
            ("delayed 20 mins", "LATE"),
            ("catch up later", "LATE"),
            ("sunod na lang", "LATE"),
            ("tardy", "LATE"),
            ("not going", "EXCUSED"),
            ("cannot attend", "EXCUSED"),
            ("can't attend", "EXCUSED"),
            ("cant attend", "EXCUSED"),
            ("won't attend", "EXCUSED"),
            ("unavailable", "EXCUSED"),
            ("not available", "EXCUSED"),
            ("hindi makakapunta", "EXCUSED"),
            ("di makakapunta", "EXCUSED"),
            ("hindi makakaattend", "EXCUSED"),
            ("di makakaattend", "EXCUSED"),
            ("absent", "EXCUSED"),
            ("sick leave", "EXCUSED"),
            ("going", "EXCUSED"),  # 'going' alone without 'can' must NOT be CANCEL
            ("family dinner", "EXCUSED"),
            ("50/50", "UNDECIDED"),
            ("50-50", "UNDECIDED"),
            ("50", "UNDECIDED"),
            ("undecided", "UNDECIDED"),
            ("tentative", "UNDECIDED"),
            ("maybe", "UNDECIDED"),
            ("not sure", "UNDECIDED"),
            ("depende pa", "UNDECIDED"),
            ("baka hindi", "UNDECIDED"),
            ("incomplete", "INCOMPLETE"),
            ("incomp", "INCOMPLETE"),
            ("half", "INCOMPLETE"),
            ("early out", "INCOMPLETE"),
            ("alis agad", "INCOMPLETE"),
            ("present", "CANCEL"),
            ("cancel", "CANCEL"),
            ("attend", "CANCEL"),
            ("attending", "CANCEL"),
            ("available", "CANCEL"),
            ("can go", "CANCEL"),
            ("makakapunta", "CANCEL"),
            ("punta", "CANCEL"),
            ("restore", "CANCEL"),
            ("g", "CANCEL"),
            ("g!", "CANCEL"),
            ("g.", "CANCEL"),
        ],
    )
    def test_parse_loa_status_exact_mappings(self, input_text, expected_status):
        status, display = parse_loa_status(input_text)
        assert status == expected_status, f"Expected {expected_status} for {input_text!r}, got {status} ({display})"

    def test_single_letter_g_not_matched_as_substring(self):
        """Verifies that the letter 'g' inside words like 'arriving' or 'going' does not trigger CANCEL."""
        status1, _ = parse_loa_status("arriving late")
        assert status1 == "LATE"

        status2, _ = parse_loa_status("not going")
        assert status2 == "EXCUSED"

        status3, _ = parse_loa_status("giving up")
        assert status3 == "EXCUSED"

    def test_whitespace_and_casing(self):
        """Verifies parsing is robust against mixed casing and surrounding whitespace."""
        assert parse_loa_status("  Arriving Late  ")[0] == "LATE"
        assert parse_loa_status("CANNOT ATTEND")[0] == "EXCUSED"
        assert parse_loa_status("  G  ")[0] == "CANCEL"
        assert parse_loa_status("50 / 50")[0] == "UNDECIDED"
        assert parse_loa_status("")[0] == "EXCUSED"
        assert parse_loa_status(None)[0] == "EXCUSED"


# ============================================================================
# 2. B09-F02: ATOMIC EVENT-SPECIFIC LOA KEYING & ISOLATION TESTS
# ============================================================================

class TestEventSpecificLoaKeyingB09F02:
    """Tests atomic per-event replacement, event isolation on the same date, and transactional rollback."""

    def test_two_same_date_events_different_statuses_survive(self):
        """Filing Match 1 as EXCUSED then Match 2 as LATE on the same date must preserve BOTH records."""
        uid = "1001"
        ign = "AlphaKnight"
        t_date = "2026-11-03"

        # 1. File Match 1 as EXCUSED
        res1 = database.replace_event_loa(
            user_id=uid,
            ign=ign,
            target_date_utc7=t_date,
            event_key="GUILD_LEAGUE_MATCH_1",
            status="EXCUSED",
            notes="Doctor appointment"
        )
        assert res1["is_active"] == 1

        # 2. File Match 2 as LATE on the same date
        res2 = database.replace_event_loa(
            user_id=uid,
            ign=ign,
            target_date_utc7=t_date,
            event_key="GUILD_LEAGUE_MATCH_2",
            status="LATE",
            notes="Traffic delay"
        )
        assert res2["is_active"] == 1

        # 3. Query active LOAs for this member on this date
        active_loas = database.get_user_active_loas(uid, t_date)
        assert len(active_loas) == 2, f"Expected 2 active records, got {len(active_loas)}"

        loa_by_event = {loa["affected_events"][0]: loa["status"] for loa in active_loas}
        assert loa_by_event.get("GUILD_LEAGUE_MATCH_1") == "EXCUSED"
        assert loa_by_event.get("GUILD_LEAGUE_MATCH_2") == "LATE"

    def test_cancellation_scoped_to_one_event(self):
        """Cancelling Match 1 leave must deactivate Match 1 but preserve Match 2."""
        uid = "1002"
        ign = "BetaWizard"
        t_date = "2026-11-03"

        database.replace_event_loa(uid, ign, t_date, "GUILD_LEAGUE_MATCH_1", "EXCUSED")
        database.replace_event_loa(uid, ign, t_date, "GUILD_LEAGUE_MATCH_2", "LATE")

        # Cancel Match 1
        cancel_res = database.replace_event_loa(uid, ign, t_date, "GUILD_LEAGUE_MATCH_1", "CANCEL")
        assert cancel_res["cancelled"] is True

        active_loas = database.get_user_active_loas(uid, t_date)
        assert len(active_loas) == 1
        assert active_loas[0]["affected_events"] == ["GUILD_LEAGUE_MATCH_2"]
        assert active_loas[0]["status"] == "LATE"

    def test_sqlite_insert_failure_rollback_preserves_old_record(self, monkeypatch):
        """If an error occurs during replacement, rollback must NOT leave the old record deactivated."""
        uid = "1003"
        ign = "GammaPriest"
        t_date = "2026-11-03"

        # Record initial valid LOA
        database.replace_event_loa(uid, ign, t_date, "GUILD_LEAGUE_MATCH_1", "EXCUSED", notes="Initial valid")
        active_before = database.get_user_active_loas(uid, t_date)
        assert len(active_before) == 1
        assert active_before[0]["status"] == "EXCUSED"

        class MockCursorWrapper:
            def __init__(self, real_cur):
                self.real_cur = real_cur
            def execute(self, sql, params=()):
                if "INSERT INTO attendance_loas" in sql:
                    raise sqlite3.OperationalError("Simulated disk error during insert")
                return self.real_cur.execute(sql, params)
            def fetchall(self):
                return self.real_cur.fetchall()
            def __getattr__(self, name):
                return getattr(self.real_cur, name)

        from contextlib import contextmanager
        @contextmanager
        def failing_transaction():
            conn = database.get_sqlite_connection()
            try:
                yield MockCursorWrapper(conn.cursor())
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        monkeypatch.setattr("db.attendance.transaction", failing_transaction)

        with pytest.raises(sqlite3.OperationalError, match="Simulated disk error"):
            replace_event_loa(uid, ign, t_date, "GUILD_LEAGUE_MATCH_1", "LATE")

        # Verify old record was NOT left deactivated
        active_after = database.get_user_active_loas(uid, t_date)
        assert len(active_after) == 1
        assert active_after[0]["status"] == "EXCUSED"
        assert active_after[0]["notes"] == "Initial valid"

    def test_member_isolation_unrelated_members_untouched(self):
        """Updating an LOA for Member A must not touch Member B's LOA for the same event and date."""
        t_date = "2026-11-03"
        ev_key = "GUILD_LEAGUE_MATCH_1"

        database.replace_event_loa("user_A", "PlayerA", t_date, ev_key, "EXCUSED")
        database.replace_event_loa("user_B", "PlayerB", t_date, ev_key, "EXCUSED")

        # Member A updates to CANCEL
        database.replace_event_loa("user_A", "PlayerA", t_date, ev_key, "CANCEL")

        # Member B's record must still be active EXCUSED
        loas_b = database.get_user_active_loas("user_B", t_date)
        assert len(loas_b) == 1
        assert loas_b[0]["status"] == "EXCUSED"
        assert loas_b[0]["ign"] == "PlayerB"

    def test_validation_rejects_missing_fields(self):
        """replace_event_loa must raise ValueError on missing required parameters."""
        with pytest.raises(ValueError, match="user_id"):
            replace_event_loa("", "IGN", "2026-11-03", "MATCH_1", "EXCUSED")

        with pytest.raises(ValueError, match="ign"):
            replace_event_loa("123", "", "2026-11-03", "MATCH_1", "EXCUSED")

        with pytest.raises(ValueError, match="target_date_utc7"):
            replace_event_loa("123", "IGN", "", "MATCH_1", "EXCUSED")

        with pytest.raises(ValueError, match="event_key"):
            replace_event_loa("123", "IGN", "2026-11-03", "", "EXCUSED")

        with pytest.raises(ValueError, match="status"):
            replace_event_loa("123", "IGN", "2026-11-03", "MATCH_1", "")


# ============================================================================
# 3. B09-F03: HABOL ARRIVAL SYNCHRONIZATION TESTS
# ============================================================================

class TestHabolArrivalSyncB09F03:
    """Tests that Habol check-in transitions SQLite records and handles Sheets errors gracefully."""

    @pytest.mark.anyio
    async def test_habol_pre_event_marks_present_and_clears_sqlite(self, mock_discord_interaction, monkeypatch):
        """Pre-event Habol arrival clears active leave in SQLite and marks Present."""
        uid = "2001"
        ign = "HabolEarlyBird"
        target_date = "2026-11-03"  # Tuesday
        user_mock = MagicMock()
        user_mock.id = uid
        user_mock.mention = f"<@{uid}>"

        # Record active leave in SQLite
        database.replace_event_loa(uid, ign, target_date, "GUILD_LEAGUE_MATCH_1", "EXCUSED")
        assert len(database.get_user_active_loas(uid, target_date)) == 1

        # Simulate current time at 20:45 UTC+7 (before Match 1 kickoff at 21:00)
        simulated_now = datetime(2026, 11, 3, 20, 45, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: simulated_now)

        # Mock Sheets call
        monkeypatch.setattr("cogs.loa_desk.record_loa_to_attendance_sheet", lambda *args, **kwargs: {"success": True})

        view = HabolConfirmView(
            ign=ign,
            author=user_mock,
            next_event_key="GUILD_LEAGUE_MATCH_1",
            next_event_label="GL Match 1",
            target_date=target_date,
            is_mid_event=False,
            subsequent_events=[{"key": "GUILD_LEAGUE_MATCH_2", "label": "GL Match 2"}]
        )

        await view.confirm_habol.callback(mock_discord_interaction)

        # SQLite active leave must be cancelled (empty)
        assert database.get_user_active_loas(uid, target_date) == []

        # Verification of UI response
        assert mock_discord_interaction.edit_original_response.called
        call_kwargs = mock_discord_interaction.edit_original_response.call_args[1]
        embed = call_kwargs.get("embed")
        assert "Arrival Confirmed!" in embed.title

    @pytest.mark.anyio
    async def test_habol_mid_event_marks_late_and_preserves_future_events(self, mock_discord_interaction, monkeypatch):
        """Mid-event Habol transitions target event to LATE, clears subsequent, and preserves future days."""
        uid = "2002"
        ign = "HabolMidPlayer"
        tue_date = "2026-11-03"  # Tuesday
        sun_date = "2026-11-08"  # Sunday Siege
        user_mock = MagicMock()
        user_mock.id = uid
        user_mock.mention = f"<@{uid}>"

        # Record leave for Tuesday Match 1, Tuesday Match 2, and Sunday Siege
        database.replace_event_loa(uid, ign, tue_date, "GUILD_LEAGUE_MATCH_1", "EXCUSED")
        database.replace_event_loa(uid, ign, tue_date, "GUILD_LEAGUE_MATCH_2", "EXCUSED")
        database.replace_event_loa(uid, ign, sun_date, "SIEGE", "EXCUSED")

        # Simulate current time at 21:15 UTC+7 (during Tuesday Match 1: 21:00-21:35)
        simulated_now = datetime(2026, 11, 3, 21, 15, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: simulated_now)
        monkeypatch.setattr("cogs.loa_desk.record_loa_to_attendance_sheet", lambda *args, **kwargs: {"success": True})

        view = HabolConfirmView(
            ign=ign,
            author=user_mock,
            next_event_key="GUILD_LEAGUE_MATCH_1",
            next_event_label="GL Match 1",
            target_date=tue_date,
            is_mid_event=True,
            subsequent_events=[{"key": "GUILD_LEAGUE_MATCH_2", "label": "GL Match 2"}]
        )

        await view.confirm_habol.callback(mock_discord_interaction)

        # Tuesday records: Match 1 must be LATE; Match 2 must be CANCEL (inactive)
        tue_loas = database.get_user_active_loas(uid, tue_date)
        assert len(tue_loas) == 1
        assert tue_loas[0]["affected_events"] == ["GUILD_LEAGUE_MATCH_1"]
        assert tue_loas[0]["status"] == "LATE"

        # Sunday Siege leave must be completely preserved!
        sun_loas = database.get_user_active_loas(uid, sun_date)
        assert len(sun_loas) == 1
        assert sun_loas[0]["affected_events"] == ["SIEGE"]
        assert sun_loas[0]["status"] == "EXCUSED"

    @pytest.mark.anyio
    async def test_habol_sheets_write_failure_preserves_sqlite_and_notes_warning(self, mock_discord_interaction, monkeypatch):
        """When Sheets sync raises an error or fails, SQLite must still update and receipt notes the warning."""
        uid = "2003"
        ign = "DivergentPlayer"
        target_date = "2026-11-03"
        user_mock = MagicMock()
        user_mock.id = uid
        user_mock.mention = f"<@{uid}>"

        database.replace_event_loa(uid, ign, target_date, "GUILD_LEAGUE_MATCH_1", "EXCUSED")

        simulated_now = datetime(2026, 11, 3, 21, 10, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: simulated_now)

        # Force Sheets failure
        monkeypatch.setattr("cogs.loa_desk.record_loa_to_attendance_sheet", lambda *args, **kwargs: {"success": False, "reason": "Quota exceeded"})

        view = HabolConfirmView(
            ign=ign,
            author=user_mock,
            next_event_key="GUILD_LEAGUE_MATCH_1",
            next_event_label="GL Match 1",
            target_date=target_date,
            is_mid_event=True
        )

        await view.confirm_habol.callback(mock_discord_interaction)

        # SQLite must still reflect LATE transition!
        active = database.get_user_active_loas(uid, target_date)
        assert len(active) == 1
        assert active[0]["status"] == "LATE"

        # Receipt embed must mention sheet issue
        call_kwargs = mock_discord_interaction.edit_original_response.call_args[1]
        embed = call_kwargs.get("embed")
        assert "Quota exceeded" in embed.description or "Roster sheet sync" in embed.description


# ============================================================================
# 4. B09-F04: CALLBACK-TIME SCHEDULE VALIDATION TESTS
# ============================================================================

class TestScheduleValidationB09F04:
    """Tests kickoff boundaries, dynamic MID_EVENT transition, and partial expired submission."""

    def test_get_event_timing_canonical_schedule(self):
        """Verifies get_event_timing calculates kickoff and end times in UTC+7."""
        # Tuesday Match 1
        timing_tue_m1 = get_event_timing("2026-11-03", "GUILD_LEAGUE_MATCH_1")
        assert timing_tue_m1 is not None
        assert timing_tue_m1[0] == datetime(2026, 11, 3, 21, 0, tzinfo=UTC7)
        assert timing_tue_m1[1] == datetime(2026, 11, 3, 21, 35, tzinfo=UTC7)

        # Tuesday Match 2
        timing_tue_m2 = get_event_timing("2026-11-03", "GUILD_LEAGUE_MATCH_2")
        assert timing_tue_m2 is not None
        assert timing_tue_m2[0] == datetime(2026, 11, 3, 21, 40, tzinfo=UTC7)
        assert timing_tue_m2[1] == datetime(2026, 11, 3, 22, 25, tzinfo=UTC7)

        # Thursday GL
        timing_thu = get_event_timing("2026-11-05", "GUILD_LEAGUE")
        assert timing_thu is not None
        assert timing_thu[0] == datetime(2026, 11, 5, 22, 0, tzinfo=UTC7)

        # Sunday Siege
        timing_sun = get_event_timing("2026-11-08", "SIEGE")
        assert timing_sun is not None
        assert timing_sun[0] == datetime(2026, 11, 8, 21, 0, tzinfo=UTC7)

        # Non-event day (Wednesday)
        assert get_event_timing("2026-11-04", "GUILD_LEAGUE") is None

    @pytest.mark.anyio
    async def test_habol_view_opened_pre_kickoff_confirmed_after_kickoff_switches_to_late(
        self, mock_discord_interaction, monkeypatch
    ):
        """Opening HabolConfirmView at 20:59:30 and clicking confirm at 21:00:30 must record LATE."""
        uid = "3001"
        ign = "BoundaryCheckPlayer"
        t_date = "2026-11-03"
        user_mock = MagicMock()
        user_mock.id = uid

        # 1. View rendered at 20:59:30 (pre-event)
        view = HabolConfirmView(
            ign=ign,
            author=user_mock,
            next_event_key="GUILD_LEAGUE_MATCH_1",
            next_event_label="GL Match 1",
            target_date=t_date,
            is_mid_event=False  # Stored snapshot at render time
        )

        # 2. Clock advances to 21:01:00 (match underway!)
        advanced_now = datetime(2026, 11, 3, 21, 1, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: advanced_now)
        monkeypatch.setattr("cogs.loa_desk.record_loa_to_attendance_sheet", lambda *args, **kwargs: {"success": True})

        # 3. User clicks confirm
        await view.confirm_habol.callback(mock_discord_interaction)

        # Must be recorded as LATE, not CANCEL!
        active = database.get_user_active_loas(uid, t_date)
        assert len(active) == 1
        assert active[0]["affected_events"] == ["GUILD_LEAGUE_MATCH_1"]
        assert active[0]["status"] == "LATE"

        # Embed must reflect Late Arrival Confirmed!
        call_kwargs = mock_discord_interaction.edit_original_response.call_args[1]
        assert "Late Arrival Confirmed!" in call_kwargs.get("embed").title

    @pytest.mark.anyio
    async def test_habol_view_confirmed_after_all_matches_concluded_aborts(
        self, mock_discord_interaction, monkeypatch
    ):
        """Opening HabolConfirmView but confirming after all matches ended aborts without saving."""
        uid = "3002"
        ign = "LateConcludedPlayer"
        t_date = "2026-11-03"
        user_mock = MagicMock()
        user_mock.id = uid

        view = HabolConfirmView(
            ign=ign,
            author=user_mock,
            next_event_key="GUILD_LEAGUE_MATCH_2",
            next_event_label="GL Match 2",
            target_date=t_date,
            is_mid_event=True
        )

        # Clock advances past 23:00 (all matches concluded)
        ended_now = datetime(2026, 11, 3, 23, 0, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: ended_now)

        await view.confirm_habol.callback(mock_discord_interaction)

        # No LOA records created
        assert database.get_user_active_loas(uid, t_date) == []

        # Message indicates all matches concluded
        call_kwargs = mock_discord_interaction.response.edit_message.call_args[1]
        assert "concluded" in call_kwargs.get("content").lower()

    @pytest.mark.anyio
    async def test_modal_submission_after_kickoff_rejected_when_all_expired(
        self, mock_discord_interaction, monkeypatch
    ):
        """Submitting LOASubmissionModal after all selected events started is rejected."""
        uid = "3003"
        ign = "LateModalSubmitter"
        t_date = "2026-11-03"
        user_mock = MagicMock()
        user_mock.id = uid

        # Selected Match 1 (starts at 21:00)
        modal = LOASubmissionModal(
            selected_events=[f"{t_date}:GUILD_LEAGUE_MATCH_1"],
            target_ign=ign,
            author=user_mock
        )
        modal.status_input._value = "Absent"
        modal.reason_input._value = "Sick"

        # Simulated time at 21:05 (past kickoff)
        past_kickoff = datetime(2026, 11, 3, 21, 5, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: past_kickoff)

        await modal.on_submit(mock_discord_interaction)

        # Submission expired message shown
        assert mock_discord_interaction.response.edit_message.called
        call_content = mock_discord_interaction.response.edit_message.call_args[1].get("content")
        assert "Submission Expired" in call_content

        # No records saved in database
        assert database.get_user_active_loas(uid, t_date) == []

    @pytest.mark.anyio
    async def test_modal_partial_submission_skips_past_and_saves_upcoming(
        self, mock_discord_interaction, monkeypatch
    ):
        """When Match 1 is already past but Match 2 is upcoming, Match 1 is skipped and Match 2 is saved."""
        uid = "3004"
        ign = "PartialSubmitter"
        t_date = "2026-11-03"
        user_mock = MagicMock()
        user_mock.id = uid

        modal = LOASubmissionModal(
            selected_events=[f"{t_date}:GUILD_LEAGUE_MATCH_1", f"{t_date}:GUILD_LEAGUE_MATCH_2"],
            target_ign=ign,
            author=user_mock
        )
        modal.status_input._value = "Absent"
        modal.reason_input._value = "Traffic"

        # Time at 21:10 (Match 1 started at 21:00, Match 2 starts at 21:40)
        mid_time = datetime(2026, 11, 3, 21, 10, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: mid_time)
        monkeypatch.setattr("cogs.loa_desk.record_loa_to_attendance_sheet", lambda *args, **kwargs: {"success": True})

        await modal.on_submit(mock_discord_interaction)

        # Match 2 must be saved, Match 1 must NOT be saved!
        loas = database.get_user_active_loas(uid, t_date)
        assert len(loas) == 1
        assert loas[0]["affected_events"] == ["GUILD_LEAGUE_MATCH_2"]
        assert loas[0]["status"] == "EXCUSED"

        # Receipt embed must note skipped Match 1
        call_kwargs = mock_discord_interaction.edit_original_response.call_args[1]
        embed = call_kwargs.get("embed")
        assert "Skipped already-started events" in embed.description
        assert "GUILD_LEAGUE_MATCH_1" in embed.description

    @pytest.mark.anyio
    async def test_continue_button_rejects_past_events_before_modal(
        self, mock_discord_interaction, monkeypatch
    ):
        """Clicking continue in EventMultiSelectView blocks modal if all selected events have passed."""
        uid = "3005"
        ign = "ContinueTester"
        t_date = "2026-11-03"
        user_mock = MagicMock()
        user_mock.id = uid

        view = EventMultiSelectView(target_ign=ign, author=user_mock)
        view.selected_events = [f"{t_date}:GUILD_LEAGUE_MATCH_1"]

        # Advance time to 21:05 (past Match 1 start at 21:00)
        past_time = datetime(2026, 11, 3, 21, 5, tzinfo=UTC7)
        monkeypatch.setattr("cogs.loa_desk.get_current_utc7_time", lambda: past_time)

        await view.continue_btn.callback(mock_discord_interaction)

        # Must send ephemeral warning, not launch modal
        assert mock_discord_interaction.response.send_message.called
        msg = mock_discord_interaction.response.send_message.call_args[0][0]
        assert "already started or concluded" in msg
        assert not mock_discord_interaction.response.send_modal.called
