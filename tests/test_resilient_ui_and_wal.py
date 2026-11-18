import asyncio
import sqlite3
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from services.discord_utils import ResilientView, ResilientModal
import bot


class SampleTestView(ResilientView):
    pass


class SampleTestModal(ResilientModal):
    def __init__(self):
        super().__init__(title="Sample Modal")


def test_resilient_view_on_error_not_done():
    async def _test():
        view = SampleTestView()
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        interaction.user = MagicMock()
        interaction.user.id = 123456
        interaction.user.name = "TestUser"

        item = MagicMock()
        item.custom_id = "test_button"

        err = RuntimeError("Simulated button crash")
        await view.on_error(interaction, err, item)

        interaction.response.send_message.assert_awaited_once()
        args, kwargs = interaction.response.send_message.call_args
        assert "unexpected error occurred" in args[0]
        assert kwargs.get("ephemeral") is True

    asyncio.run(_test())


def test_resilient_view_on_error_already_done():
    async def _test():
        view = SampleTestView()
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = True
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()
        interaction.user = MagicMock()
        interaction.user.id = 123456
        interaction.user.name = "TestUser"

        item = MagicMock()
        item.custom_id = "test_button"

        err = RuntimeError("Simulated crash after deferral")
        await view.on_error(interaction, err, item)

        interaction.followup.send.assert_awaited_once()
        args, kwargs = interaction.followup.send.call_args
        assert "unexpected error occurred" in args[0]
        assert kwargs.get("ephemeral") is True

    asyncio.run(_test())


def test_resilient_view_sentry_capture():
    async def _test():
        view = SampleTestView()
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        interaction.user = MagicMock()
        interaction.user.id = 999
        interaction.user.name = "SentryTestUser"

        item = MagicMock()
        item.custom_id = "sample_item"

        err = ValueError("Invalid UI state")

        mock_sentry = MagicMock()
        mock_scope = MagicMock()
        mock_sentry.new_scope.return_value.__enter__.return_value = mock_scope

        with patch.dict("sys.modules", {"sentry_sdk": mock_sentry}):
            await view.on_error(interaction, err, item)

            mock_scope.set_tag.assert_any_call("discord.ui.view", "SampleTestView")
            mock_scope.set_tag.assert_any_call("discord.ui.item", "sample_item")
            mock_scope.set_user.assert_called_once_with({"id": "999", "username": "SentryTestUser"})
            mock_sentry.capture_exception.assert_called_once_with(err)

    asyncio.run(_test())


def test_resilient_modal_on_error():
    async def _test():
        modal = SampleTestModal()
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        interaction.user = MagicMock()
        interaction.user.id = 555
        interaction.user.name = "ModalUser"

        err = RuntimeError("Modal submission error")
        await modal.on_error(interaction, err)

        interaction.response.send_message.assert_awaited_once()
        args, kwargs = interaction.response.send_message.call_args
        assert "submitting this form" in args[0]
        assert kwargs.get("ephemeral") is True

    asyncio.run(_test())


def test_sqlite_wal_maintenance_loop_execution():
    async def _test():
        with patch("db.connection.checkpoint_sqlite_db") as mock_checkpoint:
            await bot.sqlite_wal_maintenance_loop.coro()
            mock_checkpoint.assert_called_once()

    asyncio.run(_test())


def test_sqlite_wal_maintenance_loop_error_handling():
    async def _test():
        with patch("db.connection.checkpoint_sqlite_db", side_effect=sqlite3.OperationalError("database is locked")):
            # Should not raise exception
            await bot.sqlite_wal_maintenance_loop.coro()

    asyncio.run(_test())


def test_resilient_view_and_modal_suppress_expired_10062_sentry_noise():
    async def _test():
        mock_resp = MagicMock()
        mock_resp.status = 404
        mock_resp.reason = "Not Found"
        expired_err = discord.NotFound(mock_resp, {"code": 10062, "message": "Unknown interaction"})

        view = SampleTestView()
        modal = SampleTestModal()
        interaction = MagicMock(spec=discord.Interaction)
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()
        interaction.user = MagicMock()
        interaction.user.id = 561764185864667162
        interaction.user.name = "nzl4187h"

        item = MagicMock()
        item.custom_id = "auction_queue_btn_card"

        mock_sentry = MagicMock()
        with patch.dict("sys.modules", {"sentry_sdk": mock_sentry}):
            await view.on_error(interaction, expired_err, item)
            await modal.on_error(interaction, expired_err)

        mock_sentry.capture_exception.assert_not_called()
        interaction.response.send_message.assert_not_called()
        interaction.followup.send.assert_not_called()

    asyncio.run(_test())

