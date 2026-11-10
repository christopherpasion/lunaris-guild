import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch
import discord
import bot


def test_graceful_shutdown_closes_bot_and_tasks():
    """Verify graceful_shutdown stops task loops, calls bot.close(), drains postgres pool, and checkpoints sqlite."""
    async def _run():
        mock_fh = MagicMock()
        bot._INSTANCE_LOCK_FH = mock_fh

        with patch.object(bot.bot, "close", new_callable=AsyncMock) as mock_close, \
             patch.object(bot.bot, "is_closed", return_value=False), \
             patch("services.supabase_service.close_pg_pool") as mock_close_pool, \
             patch("db.connection.checkpoint_sqlite_db") as mock_wal_cp:

            await bot.graceful_shutdown("SIGTERM")

            # Bot close should be awaited
            mock_close.assert_awaited_once()

            # Postgres pool and SQLite checkpoint should be invoked
            mock_close_pool.assert_called_once()
            mock_wal_cp.assert_called_once()

            # File lock should be closed and set to None
            mock_fh.close.assert_called_once()
            assert bot._INSTANCE_LOCK_FH is None

    asyncio.run(_run())


def test_graceful_shutdown_idempotency_when_already_closed():
    """Verify graceful_shutdown does not re-close an already-closed bot."""
    async def _run():
        bot._INSTANCE_LOCK_FH = None

        with patch.object(bot.bot, "close", new_callable=AsyncMock) as mock_close, \
             patch.object(bot.bot, "is_closed", return_value=True), \
             patch("services.supabase_service.close_pg_pool") as mock_close_pool, \
             patch("db.connection.checkpoint_sqlite_db") as mock_wal_cp:

            await bot.graceful_shutdown("SIGINT")

            # Should not call close if already closed
            mock_close.assert_not_called()
            mock_close_pool.assert_called_once()
            mock_wal_cp.assert_called_once()
            assert bot._INSTANCE_LOCK_FH is None

    asyncio.run(_run())


def test_health_heartbeat_writes_valid_timestamp(tmp_path):
    """Verify health_heartbeat writes recent UNIX timestamp to file."""
    async def _run():
        hb_file = tmp_path / "bot_alive.heartbeat"
        with patch("tempfile.gettempdir", return_value=str(tmp_path)), \
             patch("os.path.exists", side_effect=lambda p: False if p == "/tmp" else os.path.exists(p)):
            
            await bot.health_heartbeat.coro()

            assert hb_file.exists()
            raw = hb_file.read_text(encoding="utf-8").strip()
            ts = float(raw)
            import time
            assert abs(time.time() - ts) < 5.0

    asyncio.run(_run())


def test_on_app_command_error_sends_ephemeral_response():
    """Verify on_app_command_error sends an ephemeral reply to the Discord user on error."""
    async def _run():
        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.response = MagicMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.response.send_message = AsyncMock()
        mock_interaction.followup = MagicMock()
        mock_interaction.followup.send = AsyncMock()
        mock_interaction.command = MagicMock()
        mock_interaction.command.qualified_name = "test_cmd"

        fake_error = discord.app_commands.AppCommandError("Test command failure")

        await bot.on_app_command_error(mock_interaction, fake_error)

        mock_interaction.response.send_message.assert_awaited_once()
        args, kwargs = mock_interaction.response.send_message.await_args
        assert "unexpected error" in args[0]
        assert kwargs.get("ephemeral") is True

    asyncio.run(_run())


def test_gateway_watchdog_triggers_graceful_shutdown_on_timeout():
    """Verify gateway_watchdog calls graceful_shutdown before exiting when disconnected > 45s."""
    async def _run():
        import time
        bot.is_connected_to_gateway = False
        bot.disconnected_timestamp = time.time() - 50.0  # > 45s

        with patch.object(bot, "graceful_shutdown", new_callable=AsyncMock) as mock_shut, \
             patch("os._exit") as mock_exit:
            await bot.gateway_watchdog.coro()
            mock_shut.assert_awaited_once_with("WATCHDOG_TIMEOUT")
            mock_exit.assert_called_once_with(1)

        # Reset state
        bot.is_connected_to_gateway = True
        bot.disconnected_timestamp = None

    asyncio.run(_run())
