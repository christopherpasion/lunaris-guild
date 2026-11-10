"""
Unit tests for TASK-P1-09 Step 1.9A:
- B08-F01: DM OCR scan routes to database.save_member_profile & records metrics only on success
- B08-F02: ClassSelect routing to JobChangeReasonModal & revert/pending checks
- B08-F03: execute_member_job_change supports bare names, -ROW suffixes, and configured mappings
- B08-F04: JobChangeReasonModal rolls back pending DB rows if thread creation or send fails
- B08-F05: resolve_job_change_request atomic pending claim
- B08-F06: JobRevertDMView binds request_id, requires revert_reminder_sent=1, checks active class & newer requests
"""

import asyncio
from datetime import datetime, timezone
import pytest
import discord
from unittest.mock import AsyncMock, MagicMock, patch

import database
import db.job_changes as jc_db
import cogs.profile as profile_cog
from cogs.profile import (
    ClassSelect,
    JobChangeReasonModal,
    JobChangeThreadApprovalView,
    JobRevertDMView,
    execute_member_job_change,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Sets up an isolated SQLite database with fresh schema for job changes and profiles."""
    db_file = str(tmp_path / "test_p1_09_step_1_9a.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setattr("db.connection.DB_PATH", db_file)
    monkeypatch.setattr("db.members.DB_PATH", db_file)

    database.init_db()
    jc_db.init_job_change_tables()
    return db_file


# ---------------------------------------------------------------------------
# B08-F01: DM OCR Persistence & Hash/Metric Order
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f01_dm_ocr_persistence_and_metric_order(isolated_db):
    """B08-F01: DM OCR scan must call database.save_member_profile and record metrics after success."""
    bot = MagicMock()
    cog = profile_cog.ProfileCog(bot)

    mock_author = MagicMock(spec=discord.User)
    mock_author.id = 1001
    mock_author.name = "TestAuthor"

    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 9999
    bot.get_guild.return_value = mock_guild

    mock_member = MagicMock(spec=discord.Member)
    mock_member.id = 1001
    mock_member.display_name = "TestIGN"
    mock_member.roles = []
    mock_guild.get_member.return_value = mock_member

    saved_profiles = []
    recorded_metrics = []

    def fake_save(uid, gid, prof):
        saved_profiles.append((uid, gid, prof))
        return True

    def fake_metric(uid, tokens, is_duplicate, status):
        recorded_metrics.append((uid, tokens, status))

    mock_status_msg = AsyncMock()
    mock_channel = AsyncMock(spec=discord.DMChannel)
    mock_channel.send = AsyncMock(return_value=mock_status_msg)

    mock_att = MagicMock(spec=discord.Attachment)
    mock_att.url = "http://fake.png"
    mock_att.filename = "stats.png"
    mock_att.size = 100000
    mock_att.read = AsyncMock(return_value=b"fake_image_bytes")

    mock_msg = AsyncMock(spec=discord.Message)
    mock_msg.author = mock_author
    mock_msg.channel = mock_channel
    mock_msg.attachments = [mock_att]

    fake_vision_res = {
        "success": True,
        "class": "High Wizard",
        "hp": 120000,
        "base_atk": 0,
        "base_matk": 4500,
        "def": 350,
        "mdef": 400,
        "dmg_bonus": 25.5,
        "atk_matk_percent": 15.0,
        "gear_rating": 85000,
    }

    with patch.object(profile_cog.config, "GUILD_ID", 9999), \
         patch("database.get_member_ign_map", return_value={"1001": {"ign": "TestIGN", "class": "Wizard"}}), \
         patch("cogs.profile.sheets_service.get_full_sheet_member_db", return_value={"testign": {"class": "Wizard", "hp": "100000"}}), \
         patch("cogs.profile.sheets_service.get_sheet_mapping_members", return_value={"1001": {"ign": "TestIGN"}}), \
         patch("cogs.profile.sheets_service.get_sheet_roster_divisions", return_value={"success": True, "divisions": {}}), \
         patch("cogs.profile.ai_vision.analyze_character_screenshots", return_value=fake_vision_res), \
         patch("cogs.profile.ai_vision.compute_image_hash", return_value="hash123"), \
         patch("database.save_member_profile", side_effect=fake_save), \
         patch("database.record_scan_metric", side_effect=fake_metric), \
         patch("database.record_image_hash"), \
         patch("cogs.profile.sheets_service.update_sheet_member_stats", return_value=True):
        
        await cog.handle_dm_stat_upload(mock_msg, mock_msg.attachments)

    assert len(saved_profiles) == 1
    assert saved_profiles[0][0] == 1001
    assert saved_profiles[0][1] == 9999
    assert saved_profiles[0][2]["class"] == "High Wizard"
    assert len(recorded_metrics) == 1
    assert recorded_metrics[0][2] == "success"


# ---------------------------------------------------------------------------
# B08-F02: ClassSelect Non-Officer Routing & Revert Validation
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f02_class_select_non_officer_routes_to_modal():
    """B08-F02: Non-officer selecting a new class in profile must open JobChangeReasonModal."""
    mock_target = MagicMock(spec=discord.Member)
    mock_target.id = 5001
    mock_target.display_name = "PlayerOne"

    mock_view = MagicMock()
    mock_view.target_user = mock_target
    mock_view.guild_id = 9999
    mock_view.profile_data = {"class": "Lord Knight", "ign": "PlayerOne"}
    mock_view.sheet_data = {}

    class_select = ClassSelect(current_class="Lord Knight")
    class_select._view = mock_view
    class_select._values = ["High Wizard"]

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.user.id = 5001  # is_owner = True
    mock_inter.response = AsyncMock()

    with patch("cogs.profile.is_officer", return_value=False):
        await class_select.callback(mock_inter)

    mock_inter.response.send_modal.assert_awaited_once()
    modal_opened = mock_inter.response.send_modal.call_args[0][0]
    assert isinstance(modal_opened, JobChangeReasonModal)
    assert modal_opened.requested_class == "High Wizard"
    assert modal_opened.current_class == "Lord Knight"


@pytest.mark.anyio
async def test_b08_f02_modal_rejects_fake_revert_without_prior_ult(isolated_db):
    """B08-F02: Reason with 'revert' must not auto-approve without a valid prior auto_approved_ult record."""
    user_id = 5002
    modal = JobChangeReasonModal(current_class="Lord Knight", requested_class="Sniper", ign="FakeReverter")
    modal.reason_input._value = "revert back to sniper"

    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 9999
    mock_guild.name = "TestGuild"
    mock_channel = MagicMock(spec=discord.TextChannel)
    mock_guild.get_channel.return_value = mock_channel
    mock_thread = AsyncMock()
    mock_channel.create_thread = AsyncMock(return_value=mock_thread)

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.user.id = user_id
    mock_inter.guild = mock_guild
    mock_inter.response = AsyncMock()
    mock_inter.followup = AsyncMock()

    with patch("cogs.profile.revalidate_guild_member", return_value=MagicMock(ok=True, guild=mock_guild, member=mock_inter.user)), \
         patch("cogs.profile.resolve_member_current_ign", return_value="FakeReverter"), \
         patch("cogs.profile.is_ign_already_taken", return_value=False), \
         patch("services.supabase_service.create_supabase_job_change_request", return_value="mock-sb-req-id"), \
         patch("services.supabase_service.update_supabase_job_change_thread_id", return_value=True):
        await modal.on_submit(mock_inter)

    # Must NOT have auto-approved; should have created a pending request instead
    req = database.execute_query(
        "SELECT * FROM job_change_requests WHERE user_id = ?;",
        (user_id,),
        fetch_one=True
    )
    assert req is not None
    assert req["status"] == "pending"


# ---------------------------------------------------------------------------
# B08-F03: execute_member_job_change matches -ROW suffix
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f03_execute_job_change_swaps_row_suffix_role(isolated_db):
    """B08-F03: execute_member_job_change must match and swap '- ROW' roles."""
    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 9999
    mock_log_channel = AsyncMock()
    mock_guild.get_channel.return_value = mock_log_channel
    mock_guild.fetch_channel = AsyncMock(return_value=mock_log_channel)
    mock_guild.text_channels = [mock_log_channel]

    mock_member = AsyncMock(spec=discord.Member)

    old_role = MagicMock(spec=discord.Role)
    old_role.name = "Lord Knight - ROW"
    new_role = MagicMock(spec=discord.Role)
    new_role.name = "High Wizard - ROW"

    mock_guild.roles = [old_role, new_role]
    mock_member.roles = [old_role]

    mock_me = MagicMock()
    mock_me.guild_permissions.manage_roles = True
    mock_me.top_role = MagicMock()
    old_role.__lt__ = lambda s, o: True
    new_role.__lt__ = lambda s, o: True
    mock_guild.me = mock_me

    with patch("config.get_allowed_guild_ids", return_value=[9999]), \
         patch("database.save_member_profile"), \
         patch("database.update_member_class_by_ign"), \
         patch("cogs.profile.sheets_service.update_sheet_member_class"), \
         patch("cogs.profile.supabase_service.update_member_class_in_supabase"):
        success, msg = await execute_member_job_change(
            guild=mock_guild,
            member=mock_member,
            ign="TestPlayer",
            old_class="Lord Knight",
            new_class="High Wizard",
            reason="Respec",
            reviewer="OfficerBob"
        )

    assert success is True
    mock_member.remove_roles.assert_awaited_once_with(old_role, reason="LUNARIS Job Change to High Wizard")
    mock_member.add_roles.assert_awaited_once_with(new_role, reason="LUNARIS Job Change to High Wizard")


# ---------------------------------------------------------------------------
# B08-F04: Rollback pending DB row on thread creation / send failure
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f04_modal_rolls_back_db_on_thread_creation_error(isolated_db):
    """B08-F04: If create_thread fails, pending DB row must be rolled back."""
    user_id = 6001
    modal = JobChangeReasonModal(current_class="Paladin", requested_class="Creator", ign="RollbackGuy")
    modal.reason_input._value = "Switching main to creator"

    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 9999
    mock_channel = MagicMock(spec=discord.TextChannel)
    mock_guild.get_channel.return_value = mock_channel
    # Simulate Discord thread creation failure
    mock_channel.create_thread = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500), "Discord 500"))

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.user.id = user_id
    mock_inter.guild = mock_guild
    mock_inter.response = AsyncMock()
    mock_inter.followup = AsyncMock()

    with patch("cogs.profile.revalidate_guild_member", return_value=MagicMock(ok=True, guild=mock_guild, member=mock_inter.user)), \
         patch("cogs.profile.resolve_member_current_ign", return_value="RollbackGuy"), \
         patch("cogs.profile.is_ign_already_taken", return_value=False), \
         patch("services.supabase_service.create_supabase_job_change_request", return_value="mock-sb-req-id"), \
         patch("services.supabase_service.update_supabase_job_change_thread_id", return_value=True):
        await modal.on_submit(mock_inter)

    # Row must have been rolled back
    pending = database.get_active_job_request(user_id)
    assert pending is None


# ---------------------------------------------------------------------------
# B08-F05: Atomic Pending Claim on Resolve
# ---------------------------------------------------------------------------

def test_b08_f05_resolve_job_change_request_atomic(isolated_db):
    """B08-F05: resolve_job_change_request must claim only rows where status='pending'."""
    req_id = jc_db.create_job_change_request(
        user_id=7001,
        ign="ClaimTester",
        current_class="Assassin X",
        requested_class="Whitesmith",
        reason="GvG requirement",
        status="pending"
    )

    # First resolve succeeds
    claimed_first = jc_db.resolve_job_change_request(req_id, "approved", "OfficerAlice")
    assert claimed_first is True

    # Concurrent or second resolve fails
    claimed_second = jc_db.resolve_job_change_request(req_id, "approved", "OfficerBob")
    assert claimed_second is False


# ---------------------------------------------------------------------------
# B08-F06: JobRevertDMView binding & safety checks
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f06_revert_button_rejects_mismatched_active_class(isolated_db):
    """B08-F06: Revert button must reject if active class does not match the temporary class."""
    user_id = 8001
    req_id = jc_db.create_job_change_request(
        user_id=user_id,
        ign="MismatchedGuy",
        current_class="Lord Knight",
        requested_class="High Wizard",
        reason="For ult skill",
        status="auto_approved_ult"
    )
    jc_db.update_job_revert_reminder_status(req_id, 1)

    # Set user's active class in DB to something else (e.g. Snipper instead of High Wizard)
    database.save_member_profile(user_id, 9999, {"class": "Sniper", "ign": "MismatchedGuy"})

    view = JobRevertDMView(original_class="Lord Knight", current_class="High Wizard", request_id=req_id)
    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.user.id = user_id
    mock_inter.response = AsyncMock()

    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 9999
    with patch("cogs.profile.revalidate_guild_member", return_value=MagicMock(ok=True, guild=mock_guild, member=mock_inter.user)), \
         patch("cogs.profile.resolve_member_current_ign", return_value="MismatchedGuy"), \
         patch("cogs.profile.is_ign_already_taken", return_value=False):
        await view.revert_button.callback(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "does not match the temporary class" in msg


@pytest.mark.anyio
async def test_b08_f06_revert_button_rejects_when_newer_request_exists(isolated_db):
    """B08-F06: Revert button must reject if a newer job change request was recorded."""
    user_id = 8002
    req_id_1 = jc_db.create_job_change_request(
        user_id=user_id,
        ign="NewerGuy",
        current_class="Lord Knight",
        requested_class="High Wizard",
        reason="For ult",
        status="auto_approved_ult"
    )
    jc_db.update_job_revert_reminder_status(req_id_1, 1)

    # A newer request was subsequently made
    jc_db.create_job_change_request(
        user_id=user_id,
        ign="NewerGuy",
        current_class="High Wizard",
        requested_class="Paladin",
        reason="Permanent shift",
        status="pending"
    )

    database.save_member_profile(user_id, 9999, {"class": "High Wizard", "ign": "NewerGuy"})

    view = JobRevertDMView(original_class="Lord Knight", current_class="High Wizard", request_id=req_id_1)
    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.user.id = user_id
    mock_inter.response = AsyncMock()

    mock_guild = MagicMock(spec=discord.Guild)
    with patch("cogs.profile.revalidate_guild_member", return_value=MagicMock(ok=True, guild=mock_guild, member=mock_inter.user)), \
         patch("cogs.profile.resolve_member_current_ign", return_value="NewerGuy"), \
         patch("cogs.profile.is_ign_already_taken", return_value=False):
        await view.revert_button.callback(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "newer job change request" in msg
