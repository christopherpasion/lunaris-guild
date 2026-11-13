import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import config
from cogs.calamity_zone import (
    CALAMITY_BOSS_TABLE_TEXT,
    CalamityStatsModal,
    CalamityZoneCog,
    CalamityZoneStickyView,
    EphemeralBossSelectView,
    _MEMBER_STATS_CACHE,
    build_cz_sticky_embed,
    is_cz_runner,
)


def test_cz_sticky_embed_is_clean_with_no_public_queue_list_or_eab():
    assert "%" not in CALAMITY_BOSS_TABLE_TEXT
    assert "EAB" not in CALAMITY_BOSS_TABLE_TEXT
    queue_rows = [
        {
            "id": "cz-1",
            "discord_id": "111222333",
            "ign": "Paladin",
            "main_class": "Paladin",
            "defensive_stat": 420,
            "aggressive_stat": 500,
            "boss_scope": "Amon Ra",
            "status": "Queued",
        }
    ]
    embed = build_cz_sticky_embed(queue_rows)
    assert embed.title == "CALAMITY ZONE — NIGHTMARE QUEUE"
    full_text = (embed.description or "") + " ".join(f.value for f in embed.fields)
    assert "%" not in full_text
    assert "EAB" not in full_text
    assert "1567821423710437459" not in full_text
    assert "Paladin" not in full_text
    assert "<#1564007896180592740>" in full_text
    assert "https://www.lunaris-guild.online/cz" in full_text
    assert len(embed.fields) == 0


def test_cz_modal_requires_stats_only_if_not_already_saved():
    async def _run():
        bot = MagicMock()
        cog = CalamityZoneCog(bot)

        # Member WITHOUT saved stats -> required=True
        first_time_modal = CalamityStatsModal(
            cog=cog,
            ign="NewMember",
            main_class="Druid",
            current_a=0,
            current_d=0,
        )
        assert first_time_modal.aggressive_input.required is True
        assert first_time_modal.defensive_input.required is True

        # Member WITH already saved A > 0 and D > 0 -> required=False ("Leave blank if already updated")
        returning_modal = CalamityStatsModal(
            cog=cog,
            ign="Jujubee",
            main_class="Druid",
            current_a=664,
            current_d=670,
        )
        assert returning_modal.aggressive_input.required is False
        assert returning_modal.defensive_input.required is False
        assert "Leave blank if already updated" in (returning_modal.aggressive_input.placeholder or "")
        assert "Leave blank if already updated" in (returning_modal.defensive_input.placeholder or "")

        # Public sticky view has ONLY "Queue" and "Website" (no Cancel or Done buttons)
        view = CalamityZoneStickyView(cog)
        labels = [getattr(item, "label", "") for item in view.children]
        assert "Queue" in labels
        assert "Website" in labels
        assert "Cancel" not in labels
        assert "Done" not in labels
        assert len(view.children) == 2

        # Ephemeral boss select view includes private "Cancel My Queue" button
        eph_view = EphemeralBossSelectView(cog, "Jujubee", "Druid", 664, 670)
        eph_labels = [getattr(item, "label", "") for item in eph_view.children]
        assert "Cancel My Queue" in eph_labels

        # btn_join opens modal immediately from in-memory cache with zero DB queries
        _MEMBER_STATS_CACHE[424242] = {
            "ign": "Jujubee",
            "main_class": "Druid",
            "aggressive": 664,
            "defensive": 670,
        }
        interaction = MagicMock()
        interaction.user = SimpleNamespace(id=424242, display_name="JujubeeDiscord")
        interaction.response.send_modal = AsyncMock()
        await view.btn_join.callback(interaction)
        interaction.response.send_modal.assert_awaited_once()
        sent_modal = interaction.response.send_modal.call_args.args[0]
        assert sent_modal.current_a == 664
        assert sent_modal.current_d == 670
        assert sent_modal.aggressive_input.required is False

    asyncio.run(_run())


def test_is_cz_runner_checks_role_1567821423710437459():
    non_runner_member = MagicMock(spec=discord.Member)
    non_runner_member.guild_permissions = SimpleNamespace(administrator=False, manage_guild=False)
    non_runner_member.roles = [SimpleNamespace(id=123456)]
    non_runner = SimpleNamespace(user=non_runner_member)
    assert is_cz_runner(non_runner) is False

    runner_member = MagicMock(spec=discord.Member)
    runner_member.guild_permissions = SimpleNamespace(administrator=False, manage_guild=False)
    runner_member.roles = [SimpleNamespace(id=config.CALAMITY_RUNNER_ROLE_ID)]
    runner = SimpleNamespace(user=runner_member)
    assert is_cz_runner(runner) is True


def test_cz_refresh_sticky_posts_at_bottom_when_forced():
    async def _run():
        bot = MagicMock()
        bot.user = SimpleNamespace(id=999999)
        cog = CalamityZoneCog(bot)

        channel = MagicMock()
        old_msg = MagicMock()
        old_msg.delete = AsyncMock()
        new_msg = SimpleNamespace(id=888777666)
        channel.fetch_message = AsyncMock(return_value=old_msg)
        channel.send = AsyncMock(return_value=new_msg)

        async def empty_history(*args, **kwargs):
            if False:
                yield None

        channel.history = empty_history

        with patch("database.get_setting", return_value="555444333"), \
             patch("database.set_setting") as mock_set_setting:
            await cog.refresh_sticky(channel, force_repost=True)
            old_msg.delete.assert_awaited_once()
            channel.send.assert_awaited_once()
            mock_set_setting.assert_called_once_with("cz_sticky_message_id", "888777666")

    asyncio.run(_run())


def test_save_member_profile_never_nests_raw_data_json():
    import database
    import json

    uid = 9876543210123
    database.save_member_profile(
        uid,
        1313387745241989181,
        {"ign": "CleanProfileTest", "class": "Druid", "aggressive": 600, "defensive": 500},
    )
    prof1 = database.get_member_profile(uid)
    assert prof1 is not None
    raw_len_1 = len(prof1.get("raw_data_json") or "")

    # Simulate caller passing get_member_profile() dict (which includes raw_data_json) back into save_member_profile
    current = database.get_member_profile(uid)
    database.save_member_profile(uid, 1313387745241989181, current)
    steady_len = len(database.get_member_profile(uid).get("raw_data_json") or "")

    for _ in range(5):
        current = database.get_member_profile(uid)
        database.save_member_profile(uid, 1313387745241989181, current)

    prof2 = database.get_member_profile(uid)
    assert prof2 is not None
    raw_len_2 = len(prof2.get("raw_data_json") or "")
    parsed = json.loads(prof2["raw_data_json"])
    assert "raw_data_json" not in parsed
    assert raw_len_2 == steady_len
    assert raw_len_2 < 1000


def test_cz_reset_queue_command_runner_access():
    async def _run():
        bot = MagicMock()
        cog = CalamityZoneCog(bot)

        # 1. Non-runner interaction -> Access Denied
        non_runner_member = MagicMock(spec=discord.Member)
        non_runner_member.guild_permissions = SimpleNamespace(administrator=False, manage_guild=False)
        non_runner_member.roles = [SimpleNamespace(id=111)]
        int_non_runner = MagicMock()
        int_non_runner.user = non_runner_member
        int_non_runner.response.send_message = AsyncMock()

        await cog.cz_reset_queue.callback(cog, int_non_runner)
        int_non_runner.response.send_message.assert_awaited_once()
        assert "Access Denied" in int_non_runner.response.send_message.call_args.args[0]

        # 2. Runner interaction -> Calls reset_stale_calamity_zone_queue and succeeds
        runner_member = MagicMock(spec=discord.Member)
        runner_member.guild_permissions = SimpleNamespace(administrator=False, manage_guild=False)
        runner_member.roles = [SimpleNamespace(id=config.CALAMITY_RUNNER_ROLE_ID)]
        int_runner = MagicMock()
        int_runner.user = runner_member
        int_runner.response.defer = AsyncMock()
        int_runner.edit_original_response = AsyncMock()

        with patch("services.supabase_service.reset_stale_calamity_zone_queue", return_value=12) as mock_reset,              patch.object(cog, "resolve_cz_channel", AsyncMock(return_value=None)):
            await cog.cz_reset_queue.callback(cog, int_runner)
            mock_reset.assert_called_once()
            int_runner.edit_original_response.assert_awaited_once()
            assert "12" in int_runner.edit_original_response.call_args.kwargs["content"]

    asyncio.run(_run())


def test_cz_weekly_reset_cutoff_monday_6am_utc8():
    """Weekly CZ cutoff resolves to Monday 06:00:00 UTC+8 (Sunday 22:00:00 UTC)."""
    from datetime import datetime, timezone
    from services.supabase_service import get_cz_weekly_reset_cutoff_utc

    # Saturday 2026-11-14 02:40 UTC+8 (Friday 2026-11-13 18:40 UTC) -> Monday 2026-11-09 06:00 UTC+8 (Nov 8 22:00 UTC)
    sat = datetime(2026, 11, 13, 18, 40, tzinfo=timezone.utc)
    assert get_cz_weekly_reset_cutoff_utc(sat) == datetime(2026, 11, 8, 22, 0, tzinfo=timezone.utc)

    # Monday 2026-11-16 05:59 UTC+8 (Sunday 2026-11-15 21:59 UTC) -> still previous Monday Nov 9 06:00 UTC+8
    mon_before = datetime(2026, 11, 15, 21, 59, tzinfo=timezone.utc)
    assert get_cz_weekly_reset_cutoff_utc(mon_before) == datetime(2026, 11, 8, 22, 0, tzinfo=timezone.utc)

    # Monday 2026-11-16 06:01 UTC+8 (Sunday 2026-11-15 22:01 UTC) -> new week Monday Nov 16 06:00 UTC+8
    mon_after = datetime(2026, 11, 15, 22, 1, tzinfo=timezone.utc)
    assert get_cz_weekly_reset_cutoff_utc(mon_after) == datetime(2026, 11, 15, 22, 0, tzinfo=timezone.utc)


def test_weekly_cz_reset_loop_skips_non_monday():
    """Automated CZ reset loop only executes on Monday in UTC+8."""
    import asyncio
    from datetime import datetime, timezone
    from unittest.mock import MagicMock, patch
    import cogs.calamity_zone as cz_module

    async def _run():
        bot = MagicMock()
        bot.is_ready.return_value = True
        cog = cz_module.CalamityZoneCog(bot)

        # Saturday UTC+8 (2026-11-14 06:00 UTC+8 == 2026-11-13 22:00 UTC) -> should NOT reset
        sat_utc = datetime(2026, 11, 13, 22, 0, tzinfo=timezone.utc)
        with patch("cogs.calamity_zone.datetime") as mock_dt, \
             patch("services.supabase_service.reset_stale_calamity_zone_queue") as mock_reset:
            mock_dt.now.side_effect = lambda tz=None: sat_utc.astimezone(tz) if tz else sat_utc
            await cog.daily_cz_queue_reset_loop.coro(cog)
            mock_reset.assert_not_called()

        # Monday UTC+8 (2026-11-16 06:00 UTC+8 == 2026-11-15 22:00 UTC) -> SHOULD reset
        mon_utc = datetime(2026, 11, 15, 22, 0, tzinfo=timezone.utc)
        with patch("cogs.calamity_zone.datetime") as mock_dt, \
             patch("services.supabase_service.reset_stale_calamity_zone_queue", return_value=0) as mock_reset:
            mock_dt.now.side_effect = lambda tz=None: mon_utc.astimezone(tz) if tz else mon_utc
            await cog.daily_cz_queue_reset_loop.coro(cog)
            mock_reset.assert_called_once()

    asyncio.run(_run())
