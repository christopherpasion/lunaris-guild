"""
tests/test_p1_09_step_1_9c.py
Unit tests for TASK-P1-09 Step 1.9C:
Upload Quotas, Scan Locking & Channel Repost Safety
Findings: B08-F09, B08-F10, B08-F11, B08-F12.
"""

import asyncio
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord
from cogs.profile import ProfileCog
import config
import database


# ---------------------------------------------------------------------------
# B08-F09: Centralized quota & cooldown enforcement across DM, stat-check, /profile
# ---------------------------------------------------------------------------

def test_b08_f09_quota_and_cooldown_helper_enforcement():
    """B08-F09: check_scan_quota_and_cooldown enforces 30s cooldown and 5/24h quota for non-officers."""
    cog = ProfileCog(MagicMock())
    user_id = 123456789

    # 1. First scan for clean user -> Allowed
    with patch("database.execute_query", return_value={"cnt": 0}):
        allowed, err = cog.check_scan_quota_and_cooldown(user_id, is_officer=False, cooldown_seconds=30)
        assert allowed is True
        assert err is None

    # 2. Cooldown active -> Denied
    cog._scan_cooldowns[user_id] = time.time()
    allowed, err = cog.check_scan_quota_and_cooldown(user_id, is_officer=False, cooldown_seconds=30)
    assert allowed is False
    assert "Scanner Cooling Down" in err

    # 3. Officer exempt from cooldown
    allowed, err = cog.check_scan_quota_and_cooldown(user_id, is_officer=True, cooldown_seconds=30)
    assert allowed is True
    assert err is None

    # 4. Cooldown expired, but daily quota reached (>= 5 scans) -> Denied for non-officer
    cog._scan_cooldowns[user_id] = time.time() - 35
    with patch("database.execute_query", return_value={"cnt": 5}):
        allowed, err = cog.check_scan_quota_and_cooldown(user_id, is_officer=False, cooldown_seconds=30)
        assert allowed is False
        assert "Daily Scan Limit Reached" in err

        # Officer exempt from daily quota
        allowed_off, err_off = cog.check_scan_quota_and_cooldown(user_id, is_officer=True, cooldown_seconds=30)
        assert allowed_off is True
        assert err_off is None


@pytest.mark.anyio
async def test_b08_f09_profile_command_enforces_quota_under_lock():
    """B08-F09: /profile command denies scan when daily quota is reached and cleans up lock."""
    bot = MagicMock()
    cog = ProfileCog(bot)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.id = 555111222
    interaction.guild_id = 9999
    interaction.guild = MagicMock()
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()

    mock_att = MagicMock(spec=discord.Attachment)
    mock_att.content_type = "image/png"

    with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
         patch("cogs.profile.is_officer", return_value=False), \
         patch.object(cog, "check_scan_quota_and_cooldown", return_value=(False, "⚠️ Daily Scan Limit Reached")):

        await cog.profile_command.callback(
            cog,
            interaction=interaction,
            member=None,
            image1=mock_att
        )

        interaction.response.send_message.assert_awaited_once()
        msg = interaction.response.send_message.call_args[0][0]
        assert "Daily Scan Limit Reached" in msg
        # Must release active_scans lock even when quota rejects
        assert 555111222 not in cog._active_scans


# ---------------------------------------------------------------------------
# B08-F10: Immediate scan lock acquisition and guaranteed try/finally release
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f10_dm_scan_lock_acquired_before_yield_and_released_on_send_failure():
    """B08-F10: handle_dm_stat_upload acquires lock immediately and cleans up if status send fails."""
    bot = MagicMock()
    cog = ProfileCog(bot)

    mock_msg = MagicMock(spec=discord.Message)
    mock_msg.author.id = 444333222
    mock_msg.channel = MagicMock()
    # channel.send fails (e.g. DMs closed by user or HTTP 403)
    mock_msg.channel.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "Cannot send to user"))

    mock_guild = MagicMock()
    mock_member = MagicMock(spec=discord.Member)
    mock_guild.get_member.return_value = mock_member
    bot.get_guild.return_value = mock_guild

    mock_att = MagicMock(spec=discord.Attachment)
    mock_att.size = 100000
    mock_att.read = AsyncMock(return_value=b"valid_image_bytes")

    with patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)):
        await cog.handle_dm_stat_upload(mock_msg, [mock_att])

    # Verified: lock must NOT be stranded in _active_scans despite channel.send failure
    assert 444333222 not in cog._active_scans


@pytest.mark.anyio
async def test_b08_f10_concurrent_scans_rejected():
    """B08-F10: Concurrent scan from the same user is rejected immediately while active."""
    cog = ProfileCog(MagicMock())
    user_id = 777888999
    cog._active_scans.add(user_id)

    mock_msg = MagicMock(spec=discord.Message)
    mock_msg.author.id = user_id
    mock_msg.channel.send = AsyncMock()

    mock_guild = MagicMock()
    mock_guild.get_member.return_value = MagicMock()
    cog.bot.get_guild.return_value = mock_guild

    await cog.handle_dm_stat_upload(mock_msg, [MagicMock()])
    mock_msg.channel.send.assert_awaited_once()
    assert "Scan In Progress" in mock_msg.channel.send.call_args[0][0]


# ---------------------------------------------------------------------------
# B08-F11: Public stat-check deletes message before reading; aborts on delete fail
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f11_stat_check_aborts_ocr_without_reading_attachments_when_delete_fails():
    """B08-F11: If public message delete fails, OCR must abort immediately without reading attachments."""
    bot = MagicMock()
    cog = ProfileCog(bot)

    mock_msg = MagicMock(spec=discord.Message)
    mock_msg.id = 888111222
    mock_msg.author.id = 111999888
    mock_msg.guild = MagicMock()
    mock_msg.channel = MagicMock(spec=discord.TextChannel)
    mock_msg.channel.id = 1562141810204082348
    mock_msg.channel.send = AsyncMock()

    # Deletion fails (bot missing manage_messages permission in stat-check)
    mock_msg.delete = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "Missing Permissions"))

    mock_att = MagicMock(spec=discord.Attachment)
    mock_att.read = AsyncMock()

    with patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch.object(cog, "schedule_sticky_repost"):

        await cog.handle_stat_check_upload(mock_msg, [mock_att])

    # Deletion was attempted
    mock_msg.delete.assert_awaited_once()
    # Attachments were NOT read / downloaded (privacy preserved)
    mock_att.read.assert_not_called()
    # User was notified of privacy abort
    mock_msg.channel.send.assert_awaited_once()
    alert_text = mock_msg.channel.send.call_args[0][0]
    assert "Privacy Alert" in alert_text
    # Lock was cleaned up
    assert 111999888 not in cog._active_scans


@pytest.mark.anyio
async def test_b08_f11_stat_check_deletes_message_before_reading_attachments_on_success():
    """B08-F11: On successful deletion, attachments are downloaded and scan proceeds."""
    bot = MagicMock()
    cog = ProfileCog(bot)

    call_order = []

    mock_msg = MagicMock(spec=discord.Message)
    mock_msg.id = 999222333
    mock_msg.author.id = 222333444
    mock_msg.guild = MagicMock()
    mock_msg.channel = MagicMock(spec=discord.TextChannel)
    mock_msg.channel.id = 1562141810204082348

    async def track_delete():
        call_order.append("delete_message")

    mock_msg.delete = AsyncMock(side_effect=track_delete)

    mock_att = MagicMock(spec=discord.Attachment)

    async def track_read():
        call_order.append("read_attachment")
        return b""  # Empty bytes aborts scan cleanly after download

    mock_att.read = AsyncMock(side_effect=track_read)

    with patch.object(cog, "check_scan_quota_and_cooldown", return_value=(True, None)), \
         patch.object(cog, "schedule_sticky_repost"):

        await cog.handle_stat_check_upload(mock_msg, [mock_att])

    assert call_order == ["delete_message", "read_attachment"]
    assert 222333444 not in cog._active_scans


# ---------------------------------------------------------------------------
# B08-F12: Repost and purge safety, exact channel matching & pinned/officer preservation
# ---------------------------------------------------------------------------

def test_b08_f12_is_stat_check_channel_exact_matching():
    """B08-F12: is_stat_check_channel matches canonical names/IDs and rejects loose substrings."""
    cog = ProfileCog(MagicMock())

    # 1. Configured channel ID matches
    chan_id = MagicMock(spec=discord.TextChannel)
    chan_id.id = getattr(config, "BOT_CHANNEL_ID", 1562141810204082348)
    chan_id.name = "unrelated-name"
    assert cog.is_stat_check_channel(chan_id) is True

    # 2. Canonical aliases match
    for name in ["stats", "stat", "stats-check", "stat-check", "📊┆stats-check"]:
        chan_ok = MagicMock(spec=discord.TextChannel)
        chan_ok.id = 999001
        chan_ok.name = name
        assert cog.is_stat_check_channel(chan_ok) is True, f"Failed for {name}"

    # 3. Loose substrings must be rejected (B08-F12)
    for loose_name in ["battle-stats", "pvp-stat-check", "officer-stat-review", "general-stats"]:
        chan_bad = MagicMock(spec=discord.TextChannel)
        chan_bad.id = 999002
        chan_bad.name = loose_name
        assert cog.is_stat_check_channel(chan_bad) is False, f"Loose match was erroneously accepted for {loose_name}"


@pytest.mark.anyio
async def test_b08_f12_purge_stat_check_preserves_pinned_and_officer_messages():
    """B08-F12: purge_stat_check_channel preserves pinned messages, active sticky, and officer posts."""
    cog = ProfileCog(MagicMock())

    mock_channel = MagicMock(spec=discord.TextChannel)
    mock_channel.id = 1562141810204082348
    mock_channel.name = "stat-check"

    now = datetime.now(timezone.utc)

    # Message 1: Regular member chat message (should be purged)
    msg_member = MagicMock(spec=discord.Message)
    msg_member.id = 101
    msg_member.pinned = False
    msg_member.author = MagicMock(spec=discord.Member)
    msg_member.created_at = now

    # Message 2: Pinned rules message (must be preserved)
    msg_pinned = MagicMock(spec=discord.Message)
    msg_pinned.id = 102
    msg_pinned.pinned = True
    msg_pinned.author = MagicMock(spec=discord.Member)
    msg_pinned.created_at = now

    # Message 3: Officer announcement message (must be preserved)
    msg_officer = MagicMock(spec=discord.Message)
    msg_officer.id = 103
    msg_officer.pinned = False
    msg_officer.author = MagicMock(spec=discord.Member)
    msg_officer.created_at = now

    # Message 4: Active sticky tutorial message (must be preserved)
    msg_sticky = MagicMock(spec=discord.Message)
    msg_sticky.id = 8888
    msg_sticky.pinned = False
    msg_sticky.author = MagicMock()
    msg_sticky.created_at = now

    deleted_msgs = []

    async def mock_purge(limit=200, check=None, bulk=True):
        for m in [msg_member, msg_pinned, msg_officer, msg_sticky]:
            if check and check(m):
                deleted_msgs.append(m)
        return deleted_msgs

    mock_channel.purge = AsyncMock(side_effect=mock_purge)

    async def mock_history(*args, **kwargs):
        if False:
            yield None

    mock_channel.history = mock_history

    def fake_is_officer(target):
        return target == msg_officer.author

    with patch("database.get_setting", return_value="8888"), \
         patch("cogs.profile.is_officer", side_effect=fake_is_officer):

        total_deleted = await cog.purge_stat_check_channel(mock_channel, preserve_msg_id=None)

    assert total_deleted == 1
    assert deleted_msgs == [msg_member]
    # msg_pinned, msg_officer, and msg_sticky were protected
    assert msg_pinned not in deleted_msgs
    assert msg_officer not in deleted_msgs
    assert msg_sticky not in deleted_msgs
