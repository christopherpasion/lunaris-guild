import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord
from cogs.profile import ProfileCog
import config


@pytest.fixture(autouse=True)
def isolate_user_ephemeral_manager_state():
    """B23-F02: Snapshot and guarantee full restoration of UserEphemeralManager state across test executions."""
    from services.discord_utils import UserEphemeralManager
    orig_sessions = dict(getattr(UserEphemeralManager, "_sessions", {}))
    orig_active = dict(getattr(UserEphemeralManager, "_active_views", {})) if hasattr(UserEphemeralManager, "_active_views") else None
    try:
        yield
    finally:
        if hasattr(UserEphemeralManager, "_sessions"):
            UserEphemeralManager._sessions.clear()
            UserEphemeralManager._sessions.update(orig_sessions)
        if hasattr(UserEphemeralManager, "_active_views") and orig_active is not None:
            UserEphemeralManager._active_views.clear()
            UserEphemeralManager._active_views.update(orig_active)


def test_purge_stat_check_channel_bulk_and_preserve():
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        mock_channel = MagicMock(spec=discord.TextChannel)
        mock_channel.id = 1556067940695019601
        mock_channel.name = "stat-check"

        # Mock bulk purge
        msg1 = MagicMock()
        msg1.id = 101
        msg2 = MagicMock()
        msg2.id = 102
        mock_channel.purge = AsyncMock(return_value=[msg1, msg2])

        # Mock history (empty for legacy)
        async def mock_history(*args, **kwargs):
            if False:
                yield None

        mock_channel.history = mock_history

        deleted = await cog.purge_stat_check_channel(mock_channel, preserve_msg_id=999)
        assert deleted == 2
        mock_channel.purge.assert_awaited_once()

    asyncio.run(_run())


def test_anti_spy_profile_access_control():
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        # 1. Non-officer trying to spy on another member
        interaction_spy = MagicMock(spec=discord.Interaction)
        interaction_spy.user = MagicMock(spec=discord.Member)
        interaction_spy.user.id = 1111
        interaction_spy.guild_id = 9999
        interaction_spy.guild = MagicMock()
        interaction_spy.response = MagicMock()
        interaction_spy.response.send_message = AsyncMock()

        target_other = MagicMock(spec=discord.Member)
        target_other.id = 2222  # Different player

        # Run profile_command with non-officer inspecting target_other
        with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
             patch("cogs.profile.is_officer", return_value=False):
            await cog.profile_command.callback(
                cog,
                interaction=interaction_spy,
                member=target_other
            )

        interaction_spy.response.send_message.assert_awaited_once()
        args, kwargs = interaction_spy.response.send_message.call_args
        assert "Profile Privacy" in args[0]
        assert kwargs.get("ephemeral") is True

    asyncio.run(_run())


def test_officer_can_view_other_members():
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        # Mock officer
        interaction_officer = MagicMock(spec=discord.Interaction)
        interaction_officer.user = MagicMock(spec=discord.Member)
        interaction_officer.user.id = 7777
        interaction_officer.guild_id = 9999
        interaction_officer.guild = MagicMock()
        interaction_officer.response = MagicMock()
        interaction_officer.response.is_done.return_value = False
        interaction_officer.response.defer = AsyncMock()

        target_member = MagicMock(spec=discord.Member)
        target_member.id = 2222

        # Mock display_member_profile to avoid real DB and sheet lookups
        cog.display_member_profile = AsyncMock()

        with patch("cogs.profile.enforce_bot_channel", AsyncMock(return_value=True)), \
             patch("cogs.profile.is_officer", return_value=True):
            await cog.profile_command.callback(
                cog,
                interaction=interaction_officer,
                member=target_member
            )

        cog.display_member_profile.assert_awaited_once_with(interaction_officer, target_member)

    asyncio.run(_run())


def test_stat_check_on_message_handles_upload_without_anti_spy_dm():
    """Verify that uploading screenshots deletes the message, initiates scan, and sends NO DM."""
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        mock_channel = MagicMock(spec=discord.TextChannel)
        mock_channel.id = 1562141810204082348
        mock_channel.name = "stat-check"
        mock_channel.send = AsyncMock()

        mock_author = MagicMock(spec=discord.Member)
        mock_author.id = 12345
        mock_author.bot = False
        mock_author.send = AsyncMock()

        mock_att = MagicMock(spec=discord.Attachment)
        mock_att.filename = "stats.png"
        mock_att.content_type = "image/png"
        mock_att.read = AsyncMock(return_value=b"fake_image_bytes")

        mock_msg = MagicMock(spec=discord.Message)
        mock_msg.author = mock_author
        mock_msg.channel = mock_channel
        mock_msg.guild = MagicMock()
        mock_msg.guild.id = 9999
        mock_msg.attachments = [mock_att]
        mock_msg.delete = AsyncMock()

        with patch.object(cog, "handle_stat_check_upload", AsyncMock()) as mock_handle_upload, \
             patch.object(cog, "handle_stat_check_chat", AsyncMock()) as mock_handle_chat:
            await cog.on_message(mock_msg)
            mock_handle_upload.assert_awaited_once_with(mock_msg, [mock_att])
            mock_handle_chat.assert_not_called()

        # Verify author NEVER received an anti-spy DM
        mock_author.send.assert_not_called()

    asyncio.run(_run())


def test_display_member_profile_defers_ephemeral_and_thinking():
    """Verify that display_member_profile defers with ephemeral=True and thinking=True to prevent message overwrite."""
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.response = MagicMock()
        mock_interaction.response.is_done.side_effect = [False, True, True]
        mock_interaction.response.send_message = AsyncMock()
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.guild_id = 9999
        mock_target = MagicMock(spec=discord.Member)
        mock_target.id = 12345
        mock_target.display_name = "TestHero"
        mock_target.name = "testhero"

        with patch("database.get_member_profile", return_value={"ign": "TestHero", "class": "High Wizard"}), \
             patch("database.get_member_by_user_id", return_value={}), \
             patch("database.get_member_ign_map", return_value={}), \
             patch("services.sheets.get_full_sheet_member_db", return_value={}), \
             patch("services.sheets.get_sheet_mapping_members", return_value={}), \
             patch("services.sheets.get_sheet_roster_divisions", return_value={}):
            await cog.display_member_profile(mock_interaction, mock_target)

        mock_interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        mock_interaction.edit_original_response.assert_awaited_once()

    asyncio.run(_run())


def test_user_ephemeral_manager_single_instance():
    """Verify that UserEphemeralManager dismisses/deletes previous ephemeral message when a new one opens."""
    async def _run():
        from services.discord_utils import UserEphemeralManager

        user_id = 99901
        channel_id = 88801

        # Interaction 1
        interaction_1 = MagicMock(spec=discord.Interaction)
        interaction_1.id = 111
        interaction_1.delete_original_response = AsyncMock()
        view_1 = MagicMock()
        view_1.stop = MagicMock()

        # Interaction 2
        interaction_2 = MagicMock(spec=discord.Interaction)
        interaction_2.id = 222
        interaction_2.delete_original_response = AsyncMock()
        view_2 = MagicMock()

        try:
            # Register first panel
            await UserEphemeralManager.register(user_id, channel_id, interaction_1, view_1)
            interaction_1.delete_original_response.assert_not_called()
            view_1.stop.assert_not_called()

            # Register second panel for the same user in same channel
            await UserEphemeralManager.register(user_id, channel_id, interaction_2, view_2)

            # First panel should be stopped and deleted
            view_1.stop.assert_called_once()
            interaction_1.delete_original_response.assert_awaited_once()
            interaction_2.delete_original_response.assert_not_called()
        finally:
            # Cleanup
            UserEphemeralManager.unregister(user_id, channel_id)

    asyncio.run(_run())


def test_user_ephemeral_manager_cleanup_on_failure():
    """B23-F02: Verify that failed test execution leaves zero residual ephemeral view registrations."""
    async def _run():
        from services.discord_utils import UserEphemeralManager

        user_id = 99999
        channel_id = 88888
        mock_inter = MagicMock(spec=discord.Interaction)
        mock_inter.id = 555
        mock_inter.delete_original_response = AsyncMock()
        mock_view = MagicMock()

        try:
            await UserEphemeralManager.register(user_id, channel_id, mock_inter, mock_view)
            assert (user_id, channel_id) in UserEphemeralManager._sessions
            # Simulate unexpected failure
            raise RuntimeError("Simulated failure mid-test")
        except RuntimeError:
            pass
        finally:
            UserEphemeralManager.unregister(user_id, channel_id)

        assert (user_id, channel_id) not in UserEphemeralManager._sessions

    asyncio.run(_run())


def test_is_stat_check_channel_aliases():
    """Verify that is_stat_check_channel matches #stats, #stat, #📊┆stats-check, and configured ID."""
    cog = ProfileCog(MagicMock())

    chan_id = MagicMock(spec=discord.TextChannel)
    chan_id.id = 1562141810204082348
    chan_id.name = "random-channel-name"
    assert cog.is_stat_check_channel(chan_id) is True

    chan_stats = MagicMock(spec=discord.TextChannel)
    chan_stats.id = 999111
    chan_stats.name = "stats"
    assert cog.is_stat_check_channel(chan_stats) is True

    chan_emoji = MagicMock(spec=discord.TextChannel)
    chan_emoji.id = 999222
    chan_emoji.name = "📊┆stats-check"
    assert cog.is_stat_check_channel(chan_emoji) is True

    chan_other = MagicMock(spec=discord.TextChannel)
    chan_other.id = 999333
    chan_other.name = "general-chat"
    assert cog.is_stat_check_channel(chan_other) is False


def test_purge_preserves_sticky_tutorial_id():
    """Verify that purge_stat_check_channel preserves the active sticky tutorial message ID."""
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        mock_channel = MagicMock(spec=discord.TextChannel)
        mock_channel.id = 1556067940695019601
        mock_channel.name = "stats"

        # Active sticky ID stored in settings
        with patch("database.get_setting", return_value="888"):
            # Set up purge check verification
            captured_check = None

            async def mock_purge(limit=200, check=None, bulk=True):
                nonlocal captured_check
                captured_check = check
                return []

            mock_channel.purge = mock_purge

            async def mock_history(*args, **kwargs):
                if False:
                    yield None

            mock_channel.history = mock_history

            await cog.purge_stat_check_channel(mock_channel, preserve_msg_id=777)

            assert captured_check is not None
            # Message with sticky ID (888) should NOT be purged (returns False)
            msg_sticky = MagicMock(spec=discord.Message)
            msg_sticky.id = 888
            msg_sticky.created_at = None
            assert captured_check(msg_sticky) is False

            # Message with preserve_msg_id (777) should NOT be purged (returns False)
            msg_preserved = MagicMock(spec=discord.Message)
            msg_preserved.id = 777
            msg_preserved.created_at = None
            assert captured_check(msg_preserved) is False

    asyncio.run(_run())


def test_profile_view_auto_close_lifecycle():
    """Verify that ProfileView initializes with 60s timeout and deletes original response on timeout."""
    async def _run():
        from cogs.profile import ProfileView
        from services.discord_utils import UserEphemeralManager

        mock_user = MagicMock(spec=discord.User)
        mock_user.id = 77701
        channel_id = 66601

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.id = 333
        mock_interaction.user = mock_user
        mock_interaction.channel_id = channel_id
        mock_interaction.delete_original_response = AsyncMock()

        try:
            view = ProfileView(
                target_user=mock_user,
                guild_id=1234,
                profile_data={"class": "High Wizard"},
                sheet_data={},
                interaction=mock_interaction,
                timeout=60.0
            )

            assert view.timeout == 60.0
            assert view.base_timeout == 60.0

            # Simulate timeout event
            await view.on_timeout()
            mock_interaction.delete_original_response.assert_awaited_once()
        finally:
            UserEphemeralManager.unregister(mock_user.id, channel_id)

    asyncio.run(_run())


def test_stat_check_on_message_handles_chat_prompt_without_anti_spy_dm():
    """Verify that plain text chatter in stat-check is silently deleted without public prompts or anti-spy DMs, and officers are bypassed."""
    async def _run():
        bot = MagicMock()
        cog = ProfileCog(bot)

        mock_channel = MagicMock(spec=discord.TextChannel)
        mock_channel.id = 1562141810204082348
        mock_channel.name = "stat-check"
        mock_channel.send = AsyncMock()

        # Permissions check mock
        mock_perms = MagicMock()
        mock_perms.manage_messages = True
        mock_channel.permissions_for.return_value = mock_perms

        mock_author = MagicMock(spec=discord.Member)
        mock_author.id = 54321
        mock_author.bot = False
        mock_author.send = AsyncMock()

        mock_msg = MagicMock(spec=discord.Message)
        mock_msg.author = mock_author
        mock_msg.channel = mock_channel
        mock_msg.guild = MagicMock()
        mock_msg.guild.id = 9999
        mock_msg.guild.me = MagicMock()
        mock_msg.attachments = []
        mock_msg.delete = AsyncMock()

        # 1. Non-officer message should be silently deleted with sticky repost, NO public prompt
        with patch("cogs.profile.is_officer", return_value=False), \
             patch.object(cog, "schedule_sticky_repost") as mock_sched:
            await cog.handle_stat_check_chat(mock_msg)
            mock_msg.delete.assert_awaited_once()
            mock_channel.send.assert_not_called()
            mock_sched.assert_called_once_with(mock_channel, delay=2.0)

        # Verify author NEVER received an anti-spy DM
        mock_author.send.assert_not_called()

        # 2. Officer message should NOT be deleted
        mock_msg.delete.reset_mock()
        with patch("cogs.profile.is_officer", return_value=True), \
             patch.object(cog, "schedule_sticky_repost") as mock_sched_off:
            await cog.handle_stat_check_chat(mock_msg)
            mock_msg.delete.assert_not_called()
            mock_channel.send.assert_not_called()
            mock_sched_off.assert_not_called()

    asyncio.run(_run())
