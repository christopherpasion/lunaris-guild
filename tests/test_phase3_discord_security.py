from unittest.mock import MagicMock
import pytest
from services.discord_utils import is_officer, sanitize_input_string, OFFICER_ROLE_IDS


def test_sanitize_input_string_strips_mentions():
    """Discord broadcast mentions must be neutralized with zero-width spaces."""
    malicious = "Hello @everyone and @here check this out"
    sanitized = sanitize_input_string(malicious)
    assert "@everyone" not in sanitized
    assert "@here" not in sanitized
    assert "@\u200beveryone" in sanitized or "@\u200bhere" in sanitized


def test_sanitize_input_string_strips_control_characters():
    """Non-printable control characters must be stripped."""
    malicious = "User\x00\x07Name\x1b[31m"
    sanitized = sanitize_input_string(malicious)
    assert "\x00" not in sanitized
    assert "\x07" not in sanitized
    assert "\x1b" not in sanitized
    assert "UserName" in sanitized


def test_sanitize_input_string_truncates_length():
    """Inputs exceeding max_len must be truncated."""
    long_input = "A" * 200
    sanitized = sanitize_input_string(long_input, max_len=64)
    assert len(sanitized) == 64


import discord


def test_is_officer_admin_permission():
    """Users with native Discord administrator or manage_roles permissions must be authorized."""
    mock_member = MagicMock(spec=discord.Member)
    mock_member.guild = MagicMock(spec=discord.Guild)
    mock_member.guild_permissions = MagicMock()
    mock_member.guild_permissions.administrator = True
    mock_member.guild_permissions.manage_roles = False
    mock_member.guild_permissions.manage_guild = False
    mock_member.roles = []

    assert is_officer(mock_member) is True


def test_is_officer_designated_role_id():
    """Users with hardcoded verified officer role IDs must be authorized."""
    mock_member = MagicMock(spec=discord.Member)
    mock_member.guild = MagicMock(spec=discord.Guild)
    mock_member.guild_permissions = MagicMock()
    mock_member.guild_permissions.administrator = False
    mock_member.guild_permissions.manage_roles = False
    mock_member.guild_permissions.manage_guild = False

    role = MagicMock(spec=discord.Role)
    role.id = next(iter(OFFICER_ROLE_IDS))
    mock_member.roles = [role]

    assert is_officer(mock_member) is True


def test_is_officer_generic_role_name_rejected():
    """
    CRITICAL SECURITY TEST:
    A user with a role casually named 'admin' or 'mod' without the configured Role ID
    or native permissions MUST BE REJECTED.
    """
    mock_member = MagicMock(spec=discord.Member)
    mock_member.guild = MagicMock(spec=discord.Guild)
    mock_member.guild_permissions = MagicMock()
    mock_member.guild_permissions.administrator = False
    mock_member.guild_permissions.manage_roles = False
    mock_member.guild_permissions.manage_guild = False

    role = MagicMock(spec=discord.Role)
    role.id = 999999999999999
    role.name = "admin"  # String name that previously allowed bypass in temp_voice.py
    mock_member.roles = [role]

    assert is_officer(mock_member) is False


def test_is_commander_or_officer_voice_scoping():
    from services.discord_utils import (
        is_commander_or_officer,
        COMMANDER_ROLE_ID,
        COMMANDER_VOICE_CHANNEL_IDS,
    )

    mock_commander = MagicMock(spec=discord.Member)
    mock_commander.guild = MagicMock(spec=discord.Guild)
    mock_commander.guild_permissions = MagicMock()
    mock_commander.guild_permissions.administrator = False
    mock_commander.guild_permissions.manage_roles = False
    mock_commander.guild_permissions.manage_guild = False
    cmd_role = MagicMock(spec=discord.Role)
    cmd_role.id = COMMANDER_ROLE_ID
    mock_commander.roles = [cmd_role]

    # Authorized in all 3 raid VCs
    for v_cid in COMMANDER_VOICE_CHANNEL_IDS:
        auth, reason = is_commander_or_officer(mock_commander, scope="voice", target_channel_id=v_cid)
        assert auth is True
        assert reason == ""

    # Denied in unauthorized voice channel
    auth, reason = is_commander_or_officer(mock_commander, scope="voice", target_channel_id=999999)
    assert auth is False
    assert "Channel Restricted" in reason


def test_is_commander_or_officer_attendance_scoping():
    from services.discord_utils import (
        is_commander_or_officer,
        is_officer,
        COMMANDER_ROLE_ID,
        ATTENDANCE_CHANNEL_IDS,
    )

    mock_commander = MagicMock(spec=discord.Member)
    mock_commander.guild = MagicMock(spec=discord.Guild)
    mock_commander.guild_permissions = MagicMock()
    mock_commander.guild_permissions.administrator = False
    mock_commander.guild_permissions.manage_roles = False
    mock_commander.guild_permissions.manage_guild = False
    cmd_role = MagicMock(spec=discord.Role)
    cmd_role.id = COMMANDER_ROLE_ID
    mock_commander.roles = [cmd_role]

    # Commanders are STRICTLY DENIED from attendance (even in #attendance)
    for att_cid in ATTENDANCE_CHANNEL_IDS:
        auth, reason = is_commander_or_officer(mock_commander, scope="attendance", target_channel_id=att_cid)
        assert auth is False
        assert "Only officers and bot moderators" in reason

    # BOT Moderator (1559809488637268029) is authorized for attendance everywhere
    mock_mod = MagicMock(spec=discord.Member)
    mock_mod.guild = MagicMock(spec=discord.Guild)
    mock_mod.guild_permissions = MagicMock()
    mock_mod.guild_permissions.administrator = False
    mock_mod.guild_permissions.manage_roles = False
    mock_mod.guild_permissions.manage_guild = False
    mod_role = MagicMock(spec=discord.Role)
    mod_role.id = 1559809488637268029
    mock_mod.roles = [mod_role]

    assert is_officer(mock_mod) is True
    for att_cid in ATTENDANCE_CHANNEL_IDS:
        auth, reason = is_commander_or_officer(mock_mod, scope="attendance", target_channel_id=att_cid)
        assert auth is True
        assert reason == ""


def test_is_commander_or_officer_regular_member_denied():
    from services.discord_utils import is_commander_or_officer

    mock_member = MagicMock(spec=discord.Member)
    mock_member.guild = MagicMock(spec=discord.Guild)
    mock_member.guild_permissions = MagicMock()
    mock_member.guild_permissions.administrator = False
    mock_member.guild_permissions.manage_roles = False
    mock_member.guild_permissions.manage_guild = False
    mock_member.roles = []

    auth, reason = is_commander_or_officer(mock_member, scope="voice", target_channel_id=1556063735213465650)
    assert auth is False
    assert "Only officers and bot moderators" in reason

    auth, reason = is_commander_or_officer(mock_member, scope="attendance", target_channel_id=1556059568113717291)
    assert auth is False
    assert "Only officers and bot moderators" in reason


def test_ticket_officer_approval_view_rejects_unauthorized_user():
    import asyncio
    from unittest.mock import AsyncMock, patch
    from cogs.ticket_onboarding import TicketOfficerApprovalView

    async def _test():
        view = TicketOfficerApprovalView()

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = MagicMock(spec=discord.Guild)
        mock_interaction.guild.roles = []
        mock_interaction.user = MagicMock(spec=discord.Member)
        mock_interaction.user.roles = []
        mock_interaction.user.guild_permissions = MagicMock()
        mock_interaction.user.guild_permissions.administrator = False
        mock_interaction.user.guild_permissions.manage_roles = False
        mock_interaction.user.guild_permissions.manage_guild = False
        mock_interaction.response = MagicMock()
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.send_message = AsyncMock()
        mock_interaction.followup = MagicMock()
        mock_interaction.followup.send = AsyncMock()

        # 1. Test approve_button denies unauthorized
        with patch("cogs.ticket_onboarding.database") as mock_db:
            await view.approve_button.callback(mock_interaction)
            assert mock_interaction.followup.send.called
            assert "Access Denied" in mock_interaction.followup.send.call_args[0][0]
            assert not mock_db.approve_application.called

        # 2. Test reject_button denies unauthorized
        with patch("cogs.ticket_onboarding.database") as mock_db:
            await view.reject_button.callback(mock_interaction)
            assert mock_interaction.response.send_message.called
            assert "Access Denied" in mock_interaction.response.send_message.call_args[0][0]
            assert not mock_db.reject_application.called

        # 3. Test close_ticket_button denies unauthorized
        await view.close_ticket_button.callback(mock_interaction)
        assert "Access Denied" in mock_interaction.response.send_message.call_args[0][0]

    asyncio.run(_test())




def test_ticket_officer_approval_view_allows_authorized_officer():
    import asyncio
    from unittest.mock import AsyncMock, patch, MagicMock
    from cogs.ticket_onboarding import TicketOfficerApprovalView

    async def _test():
        view = TicketOfficerApprovalView()

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = MagicMock(spec=discord.Guild)
        mock_interaction.guild.roles = []
        mock_interaction.guild.get_role = MagicMock(return_value=None)
        mock_interaction.guild.get_member = MagicMock(return_value=None)
        mock_interaction.user = MagicMock(spec=discord.Member)
        mock_interaction.user.roles = []
        mock_interaction.user.guild_permissions = MagicMock()
        mock_interaction.user.guild_permissions.administrator = True
        mock_interaction.channel_id = 12345
        mock_interaction.message = MagicMock()
        mock_interaction.message.edit = AsyncMock()
        mock_interaction.response = MagicMock()
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.send_message = AsyncMock()
        mock_interaction.followup = MagicMock()
        mock_interaction.followup.send = AsyncMock()

        # 1. Test approve_button permits admin
        with patch("cogs.ticket_onboarding.database") as mock_db, \
             patch("cogs.ticket_onboarding.sync_to_google_sheets_async", new=AsyncMock()):
            mock_db.approve_application.return_value = {"ign": "Hero", "user_id": "123"}
            mock_db.get_active_game_profile.return_value = {"id": 1, "name": "RONW"}
            await view.approve_button.callback(mock_interaction)
            assert mock_db.approve_application.called
            assert "Approved" in mock_interaction.followup.send.call_args[1]["embed"].title

        # 2. Test reject_button permits admin
        with patch("cogs.ticket_onboarding.database") as mock_db:
            await view.reject_button.callback(mock_interaction)
            assert mock_db.reject_application.called
            assert "Declined" in mock_interaction.response.send_message.call_args[1]["embed"].title

    asyncio.run(_test())


def test_bot_sentry_scrub_removes_sensitive_data():
    from bot import _scrub_sentry_data

    sample = {
        "message": "postgres://user:super_secret_pw@db.supabase.com:5432/postgres",
        "password": "plain_password_123",
        "authorization": "Bearer secret_jwt",
        "extra": {
            "conn_str": "password=my_raw_password host=localhost",
            "safe_key": "safe_value",
        },
    }
    scrubbed = _scrub_sentry_data(sample)
    assert scrubbed["password"] == "[REDACTED]"
    assert scrubbed["authorization"] == "[REDACTED]"
    assert "super_secret_pw" not in str(scrubbed)
    assert "[REDACTED]" in scrubbed["message"]
    assert "my_raw_password" not in str(scrubbed)
    assert scrubbed["extra"]["safe_key"] == "safe_value"


def test_bot_acquire_single_instance_lock():
    from bot import _acquire_single_instance_lock
    lock_result = _acquire_single_instance_lock()
    assert isinstance(lock_result, bool)







def test_gateway_watchdog_resets_timer_when_connected_even_if_not_ready():
    import asyncio
    import bot
    from unittest.mock import patch

    async def _run():
        bot.is_connected_to_gateway = True
        bot.disconnected_timestamp = 1000.0

        with patch.object(bot.bot, "is_ready", return_value=False), patch("os._exit") as mock_exit:
            await bot.gateway_watchdog.coro()
            assert bot.disconnected_timestamp is None
            assert not mock_exit.called

    asyncio.run(_run())


def test_gateway_watchdog_exits_when_disconnected_over_45s():
    import asyncio
    import bot
    from unittest.mock import patch

    async def _run():
        bot.is_connected_to_gateway = False
        bot.disconnected_timestamp = 100.0

        with patch("time.time", return_value=150.0), patch("os._exit") as mock_exit:
            await bot.gateway_watchdog.coro()
            mock_exit.assert_called_once_with(1)

    asyncio.run(_run())


def test_cleanup_room_state_evicts_dead_locks():
    from cogs.temp_voice import (
        cleanup_room_state,
        ROOM_MUTATION_LOCKS,
        RENAME_COOLDOWNS,
        VOICE_CREATE_LOCKS,
        get_room_lock,
        record_rename,
    )
    import asyncio

    ch_id = 888777666
    get_room_lock(ch_id)
    record_rename(ch_id)
    VOICE_CREATE_LOCKS[ch_id] = asyncio.Lock()

    assert ch_id in ROOM_MUTATION_LOCKS
    assert ch_id in RENAME_COOLDOWNS
    assert ch_id in VOICE_CREATE_LOCKS

    cleanup_room_state(ch_id)

    assert ch_id not in ROOM_MUTATION_LOCKS
    assert ch_id not in RENAME_COOLDOWNS
    assert ch_id not in VOICE_CREATE_LOCKS


def test_get_user_spawn_lock_prunes_when_unbounded():
    from cogs.temp_voice import get_user_spawn_lock, USER_SPAWN_LOCKS
    import asyncio

    # Seed 550 dummy unlocked locks
    USER_SPAWN_LOCKS.clear()
    for i in range(550):
        USER_SPAWN_LOCKS[(12345, i)] = asyncio.Lock()

    assert len(USER_SPAWN_LOCKS) == 550

    # Requesting a new lock should trigger pruning
    new_lock = get_user_spawn_lock(12345, 999999)
    assert isinstance(new_lock, asyncio.Lock)
    assert len(USER_SPAWN_LOCKS) <= 300
