import pytest
from datetime import datetime, timezone, timedelta
from cogs.loa_desk import get_upcoming_event_blocks, EVENT_SCHEDULE, get_habol_target_events, HabolConfirmView
from services.loa_parser import parse_loa_message, parse_loa_heuristics

UTC7 = timezone(timedelta(hours=7))

def test_rolling_calendar_tuesday():
    # Tuesday 2026-09-22 at 14:00 (before matches)
    dt_tue = datetime(2026, 9, 22, 14, 0, tzinfo=UTC7)
    blocks = get_upcoming_event_blocks(now_dt=dt_tue, max_days=3)
    assert len(blocks) == 3
    assert blocks[0]["date_str"] == "2026-09-22"
    assert blocks[0]["day_name"] == "Tue"
    assert len(blocks[0]["events"]) == 2  # Match 1 and Match 2
    assert blocks[1]["date_str"] == "2026-09-24"
    assert blocks[1]["day_name"] == "Thu"
    assert len(blocks[1]["events"]) == 1  # GL only
    assert blocks[2]["date_str"] == "2026-09-27"
    assert blocks[2]["day_name"] == "Sun"
    assert len(blocks[2]["events"]) == 1  # Siege only

def test_rolling_calendar_thursday():
    # Thursday 2026-09-24 at 15:00
    dt_thu = datetime(2026, 9, 24, 15, 0, tzinfo=UTC7)
    blocks = get_upcoming_event_blocks(now_dt=dt_thu, max_days=3)
    assert len(blocks) == 3
    assert blocks[0]["date_str"] == "2026-09-24"
    assert blocks[0]["day_name"] == "Thu"
    assert len(blocks[0]["events"]) == 1  # GL only
    assert blocks[1]["date_str"] == "2026-09-27"
    assert blocks[1]["day_name"] == "Sun"
    assert blocks[2]["date_str"] == "2026-09-29"
    assert blocks[2]["day_name"] == "Tue"

def test_rolling_calendar_mid_event_time_lock():
    # Tuesday 2026-09-22 at 21:15 (Match 1 started at 21:00, Match 2 at 21:40)
    dt_mid_tue = datetime(2026, 9, 22, 21, 15, tzinfo=UTC7)
    blocks = get_upcoming_event_blocks(now_dt=dt_mid_tue, max_days=3)
    active_ev_keys = [e["key"] for e in blocks[0]["events"]]
    # Match 1 should be locked/excluded from active selection
    assert "GUILD_LEAGUE_MATCH_1" not in active_ev_keys
    assert "GUILD_LEAGUE_MATCH_2" in active_ev_keys

def test_questions_and_inquiries_are_none(monkeypatch):
    import io
    import json
    import urllib.request

    def _fake_urlopen(req, timeout=12):
        resp = io.BytesIO(
            json.dumps({
                "candidates": [{
                    "content": {
                        "parts": [{"text": json.dumps({
                            "status": "NONE",
                            "affected_events": [],
                            "target_date_utc7": "2026-09-22",
                            "notes": "Question / inquiry in chat",
                        })}]
                    }
                }]
            }).encode("utf-8")
        )
        resp.__enter__ = lambda s: s
        resp.__exit__ = lambda s, *exc: False
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    q1 = "why are you absent in that channel"
    q2 = "bakit ka absent bro?"
    q3 = "sino absent mamaya?"
    
    for q in (q1, q2, q3):
        res = parse_loa_message(q)
        assert res["status"] == "NONE", f"Expected NONE for question '{q}', got {res['status']}"

def test_pilot_chatter_evaluates_to_none(monkeypatch):
    """Verify that casual statements mentioning pilots evaluate to NONE, not CANCEL or EXCUSED."""
    import io
    import json
    import urllib.request

    def _fake_urlopen(req, timeout=12):
        resp = io.BytesIO(
            json.dumps({
                "candidates": [{
                    "content": {
                        "parts": [{"text": json.dumps({
                            "status": "NONE",
                            "affected_events": [],
                            "target_date_utc7": "2026-09-22",
                            "notes": "Casual chatter in chat",
                        })}]
                    }
                }]
            }).encode("utf-8")
        )
        resp.__enter__ = lambda s: s
        resp.__exit__ = lambda s, *exc: False
        return resp

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    phrases = [
        "technically present since may pilot",
        "may pilot po ako",
        "since may pilot naman",
        "with pilot ako mamaya",
        "ay meron pala to haha"
    ]
    for p in phrases:
        res = parse_loa_message(p)
        assert res["status"] == "NONE", f"Expected NONE for '{p}', got {res['status']}"

def test_database_user_active_loas_gatekeeper():
    """Verify that get_user_active_loas accurately reflects active leave records."""
    import database
    uid = "999988887777"
    date_str = "2026-09-22"
    
    # 1. Start clean
    database.cancel_user_loas(uid, date_str)
    assert database.get_user_active_loas(uid, date_str) == []
    
    # 2. Record an LOA
    database.record_loa(
        message_id="msg_test_123",
        user_id=uid,
        ign="TestPilotTarget",
        status="EXCUSED",
        affected_events=["ALL"],
        target_date_utc7=date_str,
        raw_text="Sick today",
        notes="Sick"
    )
    active = database.get_user_active_loas(uid, date_str)
    assert len(active) == 1
    assert active[0]["status"] == "EXCUSED"
    
    # 3. Cancel LOA
    database.cancel_user_loas(uid, date_str)
    assert database.get_user_active_loas(uid, date_str) == []


def test_habol_non_event_day():
    # Wednesday 2026-09-23 at 15:00
    dt_wed = datetime(2026, 9, 23, 15, 0, tzinfo=UTC7)
    res = get_habol_target_events(now_dt=dt_wed)
    assert res["status"] == "NO_EVENTS_TODAY"


def test_habol_pre_event_tuesday():
    # Tuesday 2026-09-22 at 14:00 (hours before Match 1 at 21:00)
    dt_pre = datetime(2026, 9, 22, 14, 0, tzinfo=UTC7)
    res = get_habol_target_events(now_dt=dt_pre)
    assert res["status"] == "PRE_EVENT"
    assert res["is_mid_event"] is False
    assert res["target_date"] == "2026-09-22"
    assert res["target_event"]["key"] == "GUILD_LEAGUE_MATCH_1"
    assert len(res["subsequent_events"]) == 1
    assert res["subsequent_events"][0]["key"] == "GUILD_LEAGUE_MATCH_2"


def test_habol_mid_event_tuesday_match1():
    # Tuesday 2026-09-22 at 21:15 (Match 1 runs 21:00-21:35)
    dt_mid = datetime(2026, 9, 22, 21, 15, tzinfo=UTC7)
    res = get_habol_target_events(now_dt=dt_mid)
    assert res["status"] == "MID_EVENT"
    assert res["is_mid_event"] is True
    assert res["target_date"] == "2026-09-22"
    assert res["target_event"]["key"] == "GUILD_LEAGUE_MATCH_1"
    # Match 2 is upcoming at 21:40
    assert len(res["subsequent_events"]) == 1
    assert res["subsequent_events"][0]["key"] == "GUILD_LEAGUE_MATCH_2"


def test_habol_between_matches_tuesday():
    # Tuesday 2026-09-22 at 21:36 (Match 1 ended at 21:35, Match 2 at 21:40)
    dt_between = datetime(2026, 9, 22, 21, 36, tzinfo=UTC7)
    res = get_habol_target_events(now_dt=dt_between)
    assert res["status"] == "PRE_EVENT"
    assert res["is_mid_event"] is False
    assert res["target_event"]["key"] == "GUILD_LEAGUE_MATCH_2"
    assert res["subsequent_events"] == []


def test_habol_mid_event_thursday():
    # Thursday 2026-09-24 at 22:15 (Guild League 22:00-22:45 is ongoing)
    dt_mid = datetime(2026, 9, 24, 22, 15, tzinfo=UTC7)
    res = get_habol_target_events(now_dt=dt_mid)
    assert res["status"] == "MID_EVENT"
    assert res["is_mid_event"] is True
    assert res["target_event"]["key"] == "GUILD_LEAGUE"
    sub_keys = [e["key"] for e in res["subsequent_events"]]
    assert sub_keys == []


def test_habol_all_concluded():
    # Thursday 2026-09-24 at 23:00 (All matches finished)
    dt_end = datetime(2026, 9, 24, 23, 0, tzinfo=UTC7)
    res = get_habol_target_events(now_dt=dt_end)
    assert res["status"] == "ALL_CONCLUDED"


def test_habol_view_button_configuration():
    import asyncio
    import discord
    from unittest.mock import MagicMock

    async def _test():
        mock_user = MagicMock(spec=discord.User)
        mock_user.id = 12345
        mock_user.mention = "<@12345>"

        # Pre-event view
        view_pre = HabolConfirmView(
            ign="TestPlayer",
            author=mock_user,
            next_event_key="GUILD_LEAGUE",
            next_event_label="Guild League",
            target_date="2026-09-24",
            is_mid_event=False
        )
        assert view_pre.confirm_habol.style == discord.ButtonStyle.success
        assert "Present" in view_pre.confirm_habol.label

        # Mid-event view (Late)
        view_mid = HabolConfirmView(
            ign="TestPlayer",
            author=mock_user,
            next_event_key="GUILD_LEAGUE",
            next_event_label="Guild League",
            target_date="2026-09-24",
            is_mid_event=True
        )
        assert view_mid.confirm_habol.style == discord.ButtonStyle.secondary
        assert "Late" in view_mid.confirm_habol.label

    asyncio.run(_test())


def test_build_loa_desk_embed():
    from cogs.loa_desk import build_loa_desk_embed
    embed = build_loa_desk_embed()
    assert "LUNARIS Guild Leave of Absence (LOA) Desk" in embed.title
    assert "LUNARIS Attendance & Availability Portal" in embed.description
    assert "File Leave / Report Availability" in embed.description
    assert "I'm Online / Here Now! (Habol)" in embed.description
    assert embed.footer.text == "LUNARIS Guild Management • Attendance & LOA Portal"


def test_is_loa_channel_matching():
    from unittest.mock import MagicMock
    from cogs.loa_desk import LOADeskCog
    import config
    cog = LOADeskCog(MagicMock())

    chan_by_id = MagicMock()
    chan_by_id.id = config.LOA_CHANNEL_ID
    chan_by_id.name = "general"
    assert cog.is_loa_channel(chan_by_id) is True

    chan_by_name = MagicMock()
    chan_by_name.id = 999999999
    chan_by_name.name = "excuse-letter"
    assert cog.is_loa_channel(chan_by_name) is True

    chan_by_plural = MagicMock()
    chan_by_plural.id = 888888888
    chan_by_plural.name = "leave-of-absence"
    assert cog.is_loa_channel(chan_by_plural) is True

    unrelated = MagicMock()
    unrelated.id = 777777777
    unrelated.name = "general-chat"
    assert cog.is_loa_channel(unrelated) is False

    assert cog.is_loa_channel(None) is False


def test_loa_desk_debounce_schedule():
    import asyncio
    from unittest.mock import MagicMock, AsyncMock
    from cogs.loa_desk import LOADeskCog

    async def _test():
        cog = LOADeskCog(MagicMock())
        mock_channel = MagicMock()
        mock_channel.id = 1529718494508220507
        mock_channel.name = "leave-of-absence"
        cog.repost_loa_desk = AsyncMock()

        # Rapidly schedule 3 messages within debounce period
        cog.schedule_loa_desk_repost(mock_channel, delay=0.05)
        task1 = cog._loa_tasks[mock_channel.id]

        cog.schedule_loa_desk_repost(mock_channel, delay=0.05)
        task2 = cog._loa_tasks[mock_channel.id]
        # In Python 3.11+, cancelling() returns > 0 immediately after cancel() is called
        assert task1.cancelled() or task1.done() or (hasattr(task1, "cancelling") and task1.cancelling() > 0)

        cog.schedule_loa_desk_repost(mock_channel, delay=0.05)
        task3 = cog._loa_tasks[mock_channel.id]
        assert task2.cancelled() or task2.done() or (hasattr(task2, "cancelling") and task2.cancelling() > 0)

        await asyncio.sleep(0.1)
        assert task1.cancelled()
        assert task2.cancelled()
        assert task3.done() and not task3.cancelled()
        # Ensure repost was called only once despite 3 triggers
        assert cog.repost_loa_desk.await_count == 1

    asyncio.run(_test())


def test_human_resources_desk_view_and_embed():
    import asyncio
    from cogs.loa_desk import build_human_resources_desk_embed, HumanResourcesDeskView
    embed = build_human_resources_desk_embed()
    assert "LUNARIS GUILD MEMBER DESK" in embed.title
    assert "Update Character Name" in embed.description
    assert "Change Class / Job" in embed.description
    assert "File Absence / Leave" in embed.description
    assert "I'm Online Now / Habol" in embed.description
    assert "Siege and Guild League only" in embed.description
    assert "Google Sheets" not in embed.description

    async def _test():
        view = HumanResourcesDeskView()
        # Ensure all 4 buttons exist
        assert len(view.children) == 4
        custom_ids = [c.custom_id for c in view.children]
        assert "ahc:self_service_rename" in custom_ids
        assert "ahc:self_service_job" in custom_ids
        assert "hr_desk:file_leave" in custom_ids
        assert "hr_desk:habol" in custom_ids

        # Test surge cooldown
        assert view._check_cooldown(12345, window=1.0) is True
        # Immediate second click should be blocked
        assert view._check_cooldown(12345, window=1.0) is False
        # Different user should NOT be blocked
        assert view._check_cooldown(67890, window=1.0) is True

    asyncio.run(_test())


def test_format_attendance_event_summary():
    from services.discord_utils import format_attendance_event_summary

    # 1. Tuesday single event with Match 1 and Match 2
    res1 = format_attendance_event_summary(
        date_events_map={"2026-10-06": ["GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"]},
        status="EXCUSED"
    )
    assert res1 == "GL Tuesday 10/06/2026 (Match 1, Match 2)"

    # 2. Tuesday Match 1 only
    res2 = format_attendance_event_summary(
        date_events_map={"2026-10-06": ["GUILD_LEAGUE_MATCH_1"]},
        status="LATE"
    )
    assert res2 == "GL Tuesday 10/06/2026 (Match 1)"

    # 3. Tuesday Match 2 only
    res3 = format_attendance_event_summary(
        date_events_map={"2026-10-06": ["GUILD_LEAGUE_MATCH_2"]},
        status="EXCUSED"
    )
    assert res3 == "GL Tuesday 10/06/2026 (Match 2)"

    # 4. Multi-day (Tuesday and Thursday)
    res4 = format_attendance_event_summary(
        date_events_map={
            "2026-10-06": ["GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"],
            "2026-10-08": ["GUILD_LEAGUE"]
        },
        status="EXCUSED"
    )
    assert res4 == "GL Tuesday 10/06/2026, GL Thursday 10/08/2026"

    # 5. Sunday Siege
    res5 = format_attendance_event_summary(
        date_events_map={"2026-10-11": ["SIEGE"]},
        status="UNDECIDED"
    )
    assert res5 == "Siege Sunday 10/11/2026"

    # 6. Cancel / Restore Present
    res6 = format_attendance_event_summary(
        date_events_map={"2026-10-06": ["GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"]},
        status="CANCEL"
    )
    assert res6 == "GL Tuesday 10/06/2026"

    # 7. Helper with target_dates and events arguments
    res7 = format_attendance_event_summary(
        target_dates=["2026-10-06"],
        events=["GUILD_LEAGUE_MATCH_1"],
        status="LATE"
    )
    assert res7 == "GL Tuesday 10/06/2026 (Match 1)"


def test_dispatch_attendance_notice_mock(monkeypatch):
    """
    B22-F04: Uses monkeypatch fixture to guarantee automatic restoration of mutated
    config attributes (ATTENDANCE_NOTICE_CHANNEL_ID, ROW_WARDEN_ROLE_ID, ROW_OFFICER_ROLE_ID).
    """
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from services.discord_utils import dispatch_attendance_notice
    import config

    async def _test():
        # Test disabled notice
        monkeypatch.setattr(config, "ATTENDANCE_NOTICE_CHANNEL_ID", 0)
        mock_bot = MagicMock()
        success_disabled = await dispatch_attendance_notice(
            bot=mock_bot,
            ign="SugarRoll",
            status="LATE",
            event_summary="GL Tuesday 10/06/2026 (Match 1)"
        )
        assert success_disabled is True
        mock_bot.get_channel.assert_not_called()

        # Test enabled notice with clean teardown
        monkeypatch.setattr(config, "ATTENDANCE_NOTICE_CHANNEL_ID", 1555967818900574268)
        monkeypatch.setattr(config, "ROW_WARDEN_ROLE_ID", 1533493352043909395)
        monkeypatch.setattr(config, "ROW_OFFICER_ROLE_ID", 1527203718595088434)

        mock_channel = MagicMock()
        mock_channel.send = AsyncMock()
        mock_bot.get_channel.return_value = mock_channel

        success = await dispatch_attendance_notice(
            bot=mock_bot,
            ign="SugarRoll",
            status="LATE",
            event_summary="GL Tuesday 10/06/2026 (Match 1)"
        )

        assert success is True
        mock_bot.get_channel.assert_called_with(config.ATTENDANCE_NOTICE_CHANNEL_ID)
        mock_channel.send.assert_awaited_once()

        args, kwargs = mock_channel.send.call_args
        msg = args[0]
        # Verify no role pings or tags present
        assert "<@&" not in msg
        # Verify IGN only (no user ID ping)
        assert "IGN: **SugarRoll**" in msg
        assert "<@1" not in msg
        # Verify normalized status
        assert "**Late (Habol)**" in msg
        # Verify event summary
        assert "on GL Tuesday 10/06/2026 (Match 1)" in msg
        # Verify no reason text
        assert "Reason" not in msg
        # Verify allowed mentions
        assert kwargs["allowed_mentions"].roles is False
        assert kwargs["allowed_mentions"].users is False

    asyncio.run(_test())





def test_loa_desk_on_message_moves_sticky_on_portal_bot_embed_and_ignores_own_desk():
    import asyncio
    from unittest.mock import MagicMock, patch
    import discord
    from cogs.loa_desk import LOADeskCog, build_loa_desk_embed

    async def _test():
        bot = MagicMock()
        cog = LOADeskCog(bot)

        loa_channel = MagicMock()
        loa_channel.id = 1556059862306259025
        loa_channel.name = "leave-of-absence"

        # 1. Portal LOA embed from bot triggers schedule_loa_desk_repost
        portal_loa_msg = MagicMock(spec=discord.Message)
        portal_loa_msg.id = 444111
        portal_loa_msg.channel = loa_channel
        portal_loa_msg.author = MagicMock()
        portal_loa_msg.author.bot = True
        portal_loa_msg.embeds = [discord.Embed(title="📋 Leave of Absence Filed (Web Portal)")]
        portal_loa_msg.components = []

        # 2. Desk sticky itself is ignored even before ID is persisted
        desk_sticky_msg = MagicMock(spec=discord.Message)
        desk_sticky_msg.id = 444222
        desk_sticky_msg.channel = loa_channel
        desk_sticky_msg.author = MagicMock()
        desk_sticky_msg.author.bot = True
        desk_sticky_msg.embeds = [build_loa_desk_embed()]
        desk_sticky_msg.components = []

        with patch("database.get_setting", return_value=""):
            with patch.object(cog, "schedule_loa_desk_repost") as mock_sched:
                await cog.on_message(portal_loa_msg)
                mock_sched.assert_called_once_with(loa_channel, delay=2.5)

                mock_sched.reset_mock()
                await cog.on_message(desk_sticky_msg)
                mock_sched.assert_not_called()

    asyncio.run(_test())
