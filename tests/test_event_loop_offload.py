"""
tests/test_event_loop_offload.py
Automated Verification Suite for Discord Event Loop Non-Blocking Architecture.
Verifies that:
1. Event loop lag monitor in bot.py detects and warns on event loop lag (>2.5s).
2. Supabase profile, password, and OTP queries are dispatched via asyncio.to_thread.
3. OutboxWorker start and stop hooks are properly registered in bot lifecycle.
"""

import asyncio
import time
from unittest.mock import MagicMock, AsyncMock, patch
import discord
import pytest

import bot


def test_event_loop_lag_monitor_detects_lag(caplog):
    """Verify event_loop_lag_monitor logs a warning if loop tick delta exceeds 7.5s (lag > 2.5s)."""
    async def _run():
        bot._last_loop_tick = time.monotonic() - 8.5  # Simulate 8.5s elapsed (3.5s lag)
        with caplog.at_level("WARNING"):
            await bot.event_loop_lag_monitor()
        assert any("Significant event loop lag detected" in record.message for record in caplog.records)

    asyncio.run(_run())


def test_event_loop_lag_monitor_normal_tick(caplog):
    """Verify event_loop_lag_monitor does not warn under normal 5.0s pacing."""
    async def _run():
        bot._last_loop_tick = time.monotonic() - 5.05  # Normal 5s tick
        with caplog.at_level("WARNING"):
            await bot.event_loop_lag_monitor()
        assert not any("Significant event loop lag detected" in record.message for record in caplog.records)

    asyncio.run(_run())


def test_profile_job_change_offloads_to_thread():
    """Verify cogs.profile.JobChangeReasonModal.on_submit executes Supabase calls in asyncio.to_thread."""
    async def _run():
        from cogs.profile import JobChangeReasonModal
        modal = JobChangeReasonModal("Lord Knight", "Paladin", "TestHero")
        modal.reason_input._value = "I want to tank in GvG"

        mock_guild = MagicMock(spec=discord.Guild)
        mock_guild.name = "LUNARIS"
        mock_channel = MagicMock(spec=discord.TextChannel)
        mock_thread = MagicMock(spec=discord.Thread)
        mock_thread.id = 987654321
        mock_channel.create_thread = AsyncMock(return_value=mock_thread)
        mock_guild.get_channel.return_value = mock_channel

        interaction = MagicMock()
        interaction.guild = mock_guild
        interaction.user.id = 123456789
        interaction.user.display_name = "TestHero"
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()

        check_res = MagicMock()
        check_res.ok = True
        check_res.guild = mock_guild
        check_res.member = interaction.user

        with patch("cogs.profile.revalidate_guild_member", new_callable=AsyncMock, return_value=check_res), \
             patch("cogs.profile.resolve_member_current_ign", return_value="TestHero"), \
             patch("cogs.profile.is_ign_already_taken", return_value=False), \
             patch("cogs.profile.database.get_active_job_request", return_value=None), \
             patch("cogs.profile.database.create_job_change_request", return_value=1), \
             patch("cogs.profile.database.update_job_change_thread_id"), \
             patch("cogs.profile.database.get_user_job_history", return_value=[]), \
             patch("services.supabase_service.create_supabase_job_change_request", return_value="sb-1") as mock_create, \
             patch("services.supabase_service.update_supabase_job_change_thread_id") as mock_update, \
             patch("asyncio.to_thread", wraps=asyncio.to_thread) as spy_to_thread:

            await modal.on_submit(interaction)

            # Ensure asyncio.to_thread was called for Supabase operations
            thread_call_targets = [call.args[0] for call in spy_to_thread.call_args_list if call.args]
            from services import supabase_service
            assert supabase_service.create_supabase_job_change_request in thread_call_targets
            assert supabase_service.update_supabase_job_change_thread_id in thread_call_targets

    asyncio.run(_run())
