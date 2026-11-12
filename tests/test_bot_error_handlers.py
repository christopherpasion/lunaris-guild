import asyncio
import functools
import logging
import time
from unittest.mock import MagicMock

from discord.ext import commands

import bot as bot_module
from cogs.guild_auction import GuildAuction


def async_test(coro):
    @functools.wraps(coro)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro(*args, **kwargs))
    return wrapper


@async_test
async def test_on_command_error_suppresses_command_not_found(caplog):
    ctx = MagicMock()
    ctx.command = None
    ctx.author.id = 12345

    with caplog.at_level(logging.DEBUG, logger="DiscordBot"):
        await bot_module.on_command_error(ctx, commands.CommandNotFound('Command "m" is not found'))

    assert not any(r.levelno >= logging.ERROR for r in caplog.records)
    assert len(caplog.records) == 0


@async_test
async def test_on_command_error_handles_permissions_and_unexpected_errors(caplog):
    ctx = MagicMock()
    ctx.command.name = "sync"
    ctx.author.id = 12345

    with caplog.at_level(logging.INFO, logger="DiscordBot"):
        await bot_module.on_command_error(ctx, commands.MissingPermissions(["administrator"]))
        assert any(r.levelno == logging.INFO for r in caplog.records)
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)

        caplog.clear()
        await bot_module.on_command_error(ctx, commands.CommandInvokeError(RuntimeError("boom")))
        assert any(r.levelno == logging.ERROR for r in caplog.records)


@async_test
async def test_guild_auction_sync_429_cooldown_and_escalation(monkeypatch, caplog):
    mock_bot = MagicMock()
    cog = GuildAuction(mock_bot)

    monkeypatch.setattr(cog, "_ingest_web_auction_requests_paginated", lambda limit=50: 0)
    monkeypatch.setattr("cogs.guild_auction.database.get_unsynced_auction_requests", lambda limit=50: [])

    class Fake429Error(Exception):
        def __init__(self, msg: str):
            super().__init__(msg)
            self.response = MagicMock(status_code=429, headers={}, text=msg)

    calls = {"count": 0}

    def raise_429(unsynced, tab_name):
        calls["count"] += 1
        raise Fake429Error("APIError: [429]: Quota exceeded for quota metric 'Read requests'")

    monkeypatch.setattr(cog, "_sync_sheets_worker", raise_429)

    with caplog.at_level(logging.WARNING, logger="GuildAuction"):
        # Attempt 1 -> WARNING + cooldown active
        await cog.sync_to_sheets()
        assert calls["count"] == 1
        assert cog._consecutive_transient_sync_failures == 1
        assert cog._sync_cooldown_until > time.monotonic()
        assert any(r.levelno == logging.WARNING for r in caplog.records)
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)

        # Call during active cooldown -> skipped without hitting _sync_sheets_worker
        await cog.sync_to_sheets()
        assert calls["count"] == 1

        # Simulate cooldown expiry -> Attempt 2 -> WARNING
        cog._sync_cooldown_until = 0.0
        caplog.clear()
        await cog.sync_to_sheets()
        assert calls["count"] == 2
        assert cog._consecutive_transient_sync_failures == 2
        assert any(r.levelno == logging.WARNING for r in caplog.records)
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)

        # Simulate cooldown expiry -> Attempt 3 -> escalates to ERROR
        cog._sync_cooldown_until = 0.0
        caplog.clear()
        await cog.sync_to_sheets()
        assert calls["count"] == 3
        assert cog._consecutive_transient_sync_failures == 3
        assert any(r.levelno == logging.ERROR for r in caplog.records)
