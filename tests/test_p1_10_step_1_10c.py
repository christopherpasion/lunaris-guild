import pytest
import sqlite3
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import discord

import database
import cogs.progress_submission as ps
from services.discord_utils import resolve_interaction_ign


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """Provisions a clean in-memory or temp SQLite database for each test."""
    db_file = str(tmp_path / "test_progress_threads.db")
    monkeypatch.setattr("db.connection.DB_PATH", db_file)
    monkeypatch.setattr("db.connection.IS_POSTGRES", False)
    database.init_sqlite_db()
    database.init_submission_threads_table()
    yield


# ==============================================================================
# 1. B09-F10: PRIVATE THREAD CREATION & INVITABLE=FALSE
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f10_private_thread_invitable_false():
    """Private submission threads must be created with type=private_thread and invitable=False."""
    cog = ps.ProgressSubmissionCog(bot=MagicMock())

    interaction = MagicMock()
    interaction.user.id = 1111
    interaction.user.display_name = "SuperDPS"
    interaction.guild_id = 999
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock()
    guild.id = 999
    bot_member = MagicMock()
    perms = MagicMock()
    perms.create_private_threads = True
    perms.send_messages_in_threads = True
    bot_member.guild_permissions = perms
    guild.me = bot_member

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = ps.DPS_CHANNEL_ID
    channel.permissions_for.return_value = perms
    channel.get_thread.return_value = None

    created_thread = MagicMock(spec=discord.Thread)
    created_thread.id = 77777
    created_thread.mention = "<#77777>"
    created_thread.add_user = AsyncMock()
    created_thread.send = AsyncMock()

    channel.create_thread = AsyncMock(return_value=created_thread)
    interaction.channel = channel
    interaction.guild = guild

    await cog.handle_submission_click(interaction, mode="dps")

    # Assert create_thread called with invitable=False and private_thread
    channel.create_thread.assert_awaited_once()
    kwargs = channel.create_thread.call_args[1]
    assert kwargs.get("type") == discord.ChannelType.private_thread
    assert kwargs.get("invitable") is False
    assert "dps" in kwargs.get("name", "").lower()

    # User added and welcome guide sent
    created_thread.add_user.assert_awaited_once_with(interaction.user)
    created_thread.send.assert_awaited_once()

    # Verified stored in SQLite
    rec = database.get_submission_thread(999, 77777)
    assert rec is not None
    assert rec["applicant_id"] == 1111
    assert rec["status"] == "active"


# ==============================================================================
# 2. B09-F11 & B09-F13: AUTHORITATIVE APPLICANT IDENTITY & RESTORED VIEWS
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f11_and_f13_close_thread_authoritative_applicant_resolution():
    """Close Thread resolves applicant from SQLite rather than transient in-memory view or bot owner_id."""
    guild_id = 999
    thread_id = 88888
    applicant_id = 12345

    # Seed thread in SQLite
    res_tok, _ = database.reserve_submission_thread(guild_id, 100, applicant_id, "TestHero", "dps")
    database.activate_submission_thread(guild_id, thread_id, res_tok, "TestHero")

    # View restored after bot restart (applicant_id is None)
    restored_view = ps.ThreadSubmissionControlView(applicant_id=None)
    assert restored_view.applicant_id is None

    thread_channel = MagicMock(spec=discord.Thread)
    thread_channel.id = thread_id
    thread_channel.guild.id = guild_id
    thread_channel.owner_id = 999999999  # Bot's user ID as creator
    thread_channel.edit = AsyncMock()

    # 1. Unauthorized non-applicant / non-officer click rejected
    interaction_unauth = MagicMock()
    interaction_unauth.channel = thread_channel
    interaction_unauth.guild_id = guild_id
    interaction_unauth.user.id = 98765  # Unrelated user
    interaction_unauth.response.send_message = AsyncMock()

    with patch("cogs.progress_submission.is_officer", return_value=False):
        await restored_view.btn_close.callback(interaction_unauth)

    interaction_unauth.response.send_message.assert_awaited_once()
    msg = interaction_unauth.response.send_message.call_args[0][0]
    assert "Access Denied" in msg
    thread_channel.edit.assert_not_called()
    assert database.get_submission_thread(guild_id, thread_id)["status"] == "active"

    # 2. Authorized applicant click succeeds
    interaction_auth = MagicMock()
    interaction_auth.channel = thread_channel
    interaction_auth.guild_id = guild_id
    interaction_auth.user.id = applicant_id  # Legitimate applicant
    interaction_auth.user.mention = "<@12345>"
    interaction_auth.response.send_message = AsyncMock()

    with patch("cogs.progress_submission.is_officer", return_value=False):
        await restored_view.btn_close.callback(interaction_auth)

    thread_channel.edit.assert_awaited_once_with(archived=True, locked=True)
    assert database.get_submission_thread(guild_id, thread_id)["status"] == "closed"


# ==============================================================================
# 3. B09-F12: FETCH_CHANNEL FALLBACK ON CACHE MISS & DISCORD ERROR HANDLING
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f12_fetch_channel_fallback_detects_deleted_thread():
    """When channel.get_thread is None and fetch_channel raises NotFound, mark closed in SQLite and allow new thread."""
    guild_id = 999
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 2222
    stale_th_id = 66666

    # Seed stale active thread in SQLite
    res_tok, _ = database.reserve_submission_thread(guild_id, channel_id, applicant_id, "DeletedHero", "dps")
    database.activate_submission_thread(guild_id, stale_th_id, res_tok, "DeletedHero")

    cog = ps.ProgressSubmissionCog(bot=MagicMock())
    interaction = MagicMock()
    interaction.user.id = applicant_id
    interaction.user.display_name = "DeletedHero"
    interaction.guild_id = guild_id
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock()
    guild.id = guild_id
    bot_member = MagicMock()
    perms = MagicMock()
    perms.create_private_threads = True
    perms.send_messages_in_threads = True
    bot_member.guild_permissions = perms
    guild.me = bot_member

    # get_thread is None; fetch_channel raises NotFound
    guild.fetch_channel = AsyncMock(side_effect=discord.NotFound(MagicMock(), "Thread deleted"))

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.permissions_for.return_value = perms
    channel.get_thread.return_value = None

    new_th = MagicMock(spec=discord.Thread)
    new_th.id = 77778
    new_th.mention = "<#77778>"
    new_th.add_user = AsyncMock()
    new_th.send = AsyncMock()
    channel.create_thread = AsyncMock(return_value=new_th)

    interaction.channel = channel
    interaction.guild = guild

    await cog.handle_submission_click(interaction, mode="dps")

    # Stale thread marked closed in SQLite with reason discord_deleted
    stale_rec = database.get_submission_thread(guild_id, stale_th_id)
    assert stale_rec["status"] == "closed"
    assert stale_rec["closed_by"] == "discord_deleted"

    # New thread creation was permitted and succeeded
    channel.create_thread.assert_awaited_once()
    new_rec = database.get_submission_thread(guild_id, 77778)
    assert new_rec is not None
    assert new_rec["status"] == "active"


@pytest.mark.anyio
async def test_b09_f12_fetch_channel_forbidden_preserves_thread_record():
    """When fetch_channel raises Forbidden, bot does not falsely assume deleted and preserves record."""
    guild_id = 999
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 3333
    th_id = 66667

    res_tok, _ = database.reserve_submission_thread(guild_id, channel_id, applicant_id, "NoAccessHero", "dps")
    database.activate_submission_thread(guild_id, th_id, res_tok, "NoAccessHero")

    cog = ps.ProgressSubmissionCog(bot=MagicMock())
    interaction = MagicMock()
    interaction.user.id = applicant_id
    interaction.user.display_name = "NoAccessHero"
    interaction.guild_id = guild_id
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock()
    guild.id = guild_id
    bot_member = MagicMock()
    perms = MagicMock()
    perms.create_private_threads = True
    perms.send_messages_in_threads = True
    bot_member.guild_permissions = perms
    guild.me = bot_member

    guild.fetch_channel = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "Missing Permissions"))

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.permissions_for.return_value = perms
    channel.get_thread.return_value = None
    channel.create_thread = AsyncMock()

    interaction.channel = channel
    interaction.guild = guild

    await cog.handle_submission_click(interaction, mode="dps")

    # Thread record strictly preserved as active
    rec = database.get_submission_thread(guild_id, th_id)
    assert rec["status"] == "active"
    # No new thread created
    channel.create_thread.assert_not_called()
    assert "bot lacks permission to access it" in interaction.followup.send.call_args[0][0]


# ==============================================================================
# 4. B09-F14: NON-DESTRUCTIVE CHANNEL PERMISSION MERGING
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f14_ensure_submission_channel_permissions_preserves_custom_flags():
    """Overwrites are merged with existing role permissions without resetting unrelated flags."""
    channel = MagicMock(spec=discord.TextChannel)
    channel.name = "dps-submissions"
    guild = MagicMock()

    role1 = MagicMock(spec=discord.Role)
    role1.id = ps.OFFICER_ROLE_ID

    role2 = MagicMock(spec=discord.Role)
    role2.id = ps.WARDEN_ROLE_ID

    def get_role(rid):
        if rid == ps.OFFICER_ROLE_ID:
            return role1
        if rid == ps.WARDEN_ROLE_ID:
            return role2
        return None

    guild.get_role.side_effect = get_role
    channel.guild = guild

    # Pre-existing custom permissions on channel for role1
    existing_ov1 = discord.PermissionOverwrite()
    existing_ov1.embed_links = True
    existing_ov1.add_reactions = False
    existing_ov1.mention_everyone = False

    # Pre-existing custom permissions on channel for role2
    existing_ov2 = discord.PermissionOverwrite()
    existing_ov2.speak = True
    existing_ov2.view_audit_log = True

    def overwrites_for(r):
        return existing_ov1 if r == role1 else existing_ov2

    channel.overwrites_for.side_effect = overwrites_for
    channel.set_permissions = AsyncMock()

    with patch("cogs.progress_submission.get_effective_officer_role_ids", return_value=[ps.OFFICER_ROLE_ID, ps.WARDEN_ROLE_ID]):
        await ps.ensure_submission_channel_permissions(channel)

    assert channel.set_permissions.await_count == 2

    # Check role1 merged overwrite: custom flags preserved, required thread flags enabled
    call1_args = [c for c in channel.set_permissions.call_args_list if c.args[0] == role1][0]
    ov1 = call1_args.kwargs["overwrite"]
    assert ov1.embed_links is True
    assert ov1.add_reactions is False
    assert ov1.mention_everyone is False
    assert ov1.view_channel is True
    assert ov1.read_message_history is True
    assert ov1.send_messages_in_threads is True
    assert ov1.attach_files is True
    assert ov1.manage_threads is True

    # Check role2 merged overwrite
    call2_args = [c for c in channel.set_permissions.call_args_list if c.args[0] == role2][0]
    ov2 = call2_args.kwargs["overwrite"]
    assert ov2.speak is True
    assert ov2.view_audit_log is True
    assert ov2.view_channel is True
    assert ov2.read_message_history is True


# ==============================================================================
# 5. CONCURRENCY, RESERVATION RECOVERY & SAFE CLOSING GATES
# ==============================================================================

def test_simultaneous_submission_clicks_deduplication():
    """Two simultaneous reservation calls: exactly one succeeds; the second receives conflict dict."""
    guild_id = 999
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 4444

    tok1, conf1 = database.reserve_submission_thread(guild_id, channel_id, applicant_id, "Speedy", "dps")
    assert tok1 is not None
    assert conf1 is None

    # Immediate second click caught by partial unique index
    tok2, conf2 = database.reserve_submission_thread(guild_id, channel_id, applicant_id, "Speedy", "dps")
    assert tok2 is None
    assert conf2 is not None
    assert conf2["status"] == "reserved"


def test_stale_or_orphaned_reservation_cleanup():
    """Reservations left in 'reserved' state longer than 60s are automatically cleaned up."""
    guild_id = 999
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 5555

    # Insert reservation with timestamp 2 minutes ago
    with database.transaction() as cur:
        cur.execute("""
            INSERT INTO progress_submission_threads (
                thread_id, guild_id, channel_id, applicant_id, applicant_ign,
                submission_mode, status, reservation_token, created_at, updated_at
            ) VALUES (0, ?, ?, ?, 'OldCrash', 'dps', 'reserved', 'stale_tok', '2026-10-30 00:00:00', '2026-10-30 00:00:00')
        """, (guild_id, channel_id, applicant_id))

    # Explicit administrative cleanup reclaims verified stale reservation
    reclaimed = database.cleanup_stale_reservations(timeout_seconds=60)
    assert reclaimed == 1

    # New reservation can now proceed safely
    tok, conf = database.reserve_submission_thread(guild_id, channel_id, applicant_id, "RecoveredHero", "dps")
    assert tok is not None
    assert conf is None
    assert tok != "stale_tok"


@pytest.mark.anyio
async def test_thread_creation_success_followed_by_persistence_failure_cleans_up_orphaned_thread():
    """If thread creation succeeds on Discord but database activation throws an exception, thread is deleted and reservation cancelled."""
    guild_id = 999
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 6666

    cog = ps.ProgressSubmissionCog(bot=MagicMock())
    interaction = MagicMock()
    interaction.user.id = applicant_id
    interaction.user.display_name = "CrashHero"
    interaction.guild_id = guild_id
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock()
    guild.id = guild_id
    bot_member = MagicMock()
    perms = MagicMock()
    perms.create_private_threads = True
    perms.send_messages_in_threads = True
    bot_member.guild_permissions = perms
    guild.me = bot_member

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.permissions_for.return_value = perms
    channel.get_thread.return_value = None

    orphaned_th = MagicMock(spec=discord.Thread)
    orphaned_th.id = 99001
    orphaned_th.delete = AsyncMock()
    channel.create_thread = AsyncMock(return_value=orphaned_th)

    interaction.channel = channel
    interaction.guild = guild

    # Inject failure on activate_submission_thread
    with patch("database.activate_submission_thread", side_effect=database.DatabaseError("DB connection dead")):
        await cog.handle_submission_click(interaction, mode="dps")

    # Orphaned Discord thread was deleted
    orphaned_th.delete.assert_awaited_once()

    # SQLite reservation was cancelled
    assert database.get_active_submission_thread(guild_id, channel_id, applicant_id) is None


@pytest.mark.anyio
async def test_close_thread_failure_reverts_to_active():
    """When Discord thread edit fails, SQLite record reverts from 'closing' back to 'active'."""
    guild_id = 999
    thread_id = 99002
    applicant_id = 7777

    res_tok, _ = database.reserve_submission_thread(guild_id, 100, applicant_id, "EditFailHero", "dps")
    database.activate_submission_thread(guild_id, thread_id, res_tok, "EditFailHero")

    view = ps.ThreadSubmissionControlView(applicant_id=applicant_id)

    thread_channel = MagicMock(spec=discord.Thread)
    thread_channel.id = thread_id
    thread_channel.guild.id = guild_id
    thread_channel.archived = False
    thread_channel.edit = AsyncMock(side_effect=discord.HTTPException(MagicMock(), "Discord 500 error"))

    interaction = MagicMock()
    interaction.channel = thread_channel
    interaction.guild_id = guild_id
    interaction.user.id = applicant_id
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()

    await view.btn_close.callback(interaction)

    # State was safely reverted to active
    rec = database.get_submission_thread(guild_id, thread_id)
    assert rec["status"] == "active"
    assert "reverted to active" in interaction.followup.send.call_args[0][0]


# ==============================================================================
# 6. CENSUS RETIREMENT INTEGRATION & RETAINED SUBMISSION BEHAVIOR
# ==============================================================================

@pytest.mark.anyio
async def test_census_buttons_and_imports_completely_removed():
    """Verifies that progress_submission no longer imports Census or contains Ult/Card buttons."""
    import sys
    # Verify module has no Census import references
    assert not hasattr(ps, "update_member_ult_from_thread")
    assert not hasattr(ps, "update_member_card_from_thread")
    assert not hasattr(ps, "get_member_readiness_status")

    # Verify ThreadSubmissionControlView only has Close Thread button
    view = ps.ThreadSubmissionControlView()
    button_custom_ids = [child.custom_id for child in view.children if isinstance(child, discord.ui.Button)]
    assert button_custom_ids == ["thread_ctrl_close"]
    assert "thread_ult_yes" not in button_custom_ids
    assert "thread_ult_no" not in button_custom_ids
    assert "thread_card_hydra" not in button_custom_ids
    assert "thread_card_both" not in button_custom_ids


@pytest.mark.anyio
async def test_retained_progress_submission_screenshot_listener():
    """Progress submission on_message listener continues to acknowledge raw stats screenshots."""
    cog = ps.ProgressSubmissionCog(bot=MagicMock())

    msg = MagicMock()
    msg.author.bot = False
    msg.author.display_name = "Archer (Pilot)"
    msg.channel = MagicMock(spec=discord.Thread)
    msg.channel.parent_id = ps.DPS_CHANNEL_ID
    msg.reply = AsyncMock()

    att1 = MagicMock()
    att1.filename = "stats_raw.png"
    att2 = MagicMock()
    att2.filename = "enhancements.jpg"
    msg.attachments = [att1, att2]

    await cog.on_message(msg)

    msg.reply.assert_awaited_once()
    reply_text = msg.reply.call_args[0][0]
    assert "Received **2** screenshots from **Archer**" in reply_text
