import pytest
import sqlite3
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import discord

import database
import cogs.lunaris_onboarding as lo
import cogs.ticket_onboarding as to
from db.connection import transaction, get_sqlite_connection


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """Provisions a clean in-memory or temp SQLite database for each test."""
    db_file = str(tmp_path / "test_onboarding.db")
    monkeypatch.setattr("db.connection.DB_PATH", db_file)
    monkeypatch.setattr("db.connection.IS_POSTGRES", False)
    database.init_sqlite_db()

    # Pre-seed game profiles
    with transaction() as cur:
        cur.execute("DELETE FROM game_profiles")
        cur.execute("DELETE FROM applications")
        cur.execute("DELETE FROM profile_fields")
        cur.execute("DELETE FROM game_class_roles")

        cur.execute("""
            INSERT INTO game_profiles (id, name, panel_title, instructions, enable_picture, enable_role, assigned_role_id, sheet_tab_name, is_active)
            VALUES (1, 'Ragnarok: The New World', '⚔️ Lunaris Onboarding', 'Complete form', 1, 1, 1001, 'RONW_Roster', 1)
        """)
        cur.execute("""
            INSERT INTO game_profiles (id, name, panel_title, instructions, enable_picture, enable_role, assigned_role_id, sheet_tab_name, is_active)
            VALUES (2, 'RO Classic', '🛡️ ROMC Onboarding', 'Classic form', 0, 1, 1002, 'ROMC_Roster', 0)
        """)

        # Fields for profile 1
        cur.execute("""
            INSERT INTO profile_fields (profile_id, field_key, field_label, is_required)
            VALUES (1, 'ign', 'In-Game Name', 1), (1, 'current_class', 'Current Class', 1)
        """)
        # Fields for profile 2
        cur.execute("""
            INSERT INTO profile_fields (profile_id, field_key, field_label, is_required)
            VALUES (2, 'ign', 'IGN Classic', 1), (2, 'current_class', 'Classic Job', 1)
        """)

        # Class mappings for profile 1
        cur.execute("""
            INSERT INTO game_class_roles (profile_id, class_name, role_id, created_at)
            VALUES (1, 'high wizard', 2001, '2026-10-30 00:00:00')
        """)
        # Class mappings for profile 2
        cur.execute("""
            INSERT INTO game_class_roles (profile_id, class_name, role_id, created_at)
            VALUES (2, 'high wizard', 3001, '2026-10-30 00:00:00')
        """)
    yield


# ==============================================================================
# 1. B09-F05: INTAKE DELIVERY RELIABILITY & RECOVERY
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f05_intake_delivery_fetch_fallback():
    """Modal on_submit defers immediately and falls back to fetch_channel when get_channel is None."""
    interaction = MagicMock()
    interaction.user.id = 12345
    interaction.user.name = "recruit_user"
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    mgmt_channel = MagicMock()
    mgmt_channel.send = AsyncMock()

    guild = MagicMock()
    guild.get_channel.return_value = None
    guild.fetch_channel = AsyncMock(return_value=mgmt_channel)
    interaction.guild = guild

    modal = lo.LunarisIgnModal(game="RONW", selected_class="Lord Knight")
    modal.ign_input._value = "Lancelot"

    await modal.on_submit(interaction)

    # Defer called first
    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    # Fallback to fetch_channel invoked
    guild.fetch_channel.assert_awaited_once()
    # Recruiter review card dispatched
    mgmt_channel.send.assert_awaited_once()
    # Success followup to applicant
    interaction.followup.send.assert_awaited_once()
    assert "Application Submitted" in interaction.followup.send.call_args[0][0]

    # Application persisted in SQLite
    app = database.execute_query("SELECT * FROM applications WHERE user_id = ?", (12345,), fetch_one=True)
    assert app is not None
    assert app["ign"] == "Lancelot"
    assert app["status"] == "pending"


@pytest.mark.anyio
async def test_b09_f05_intake_delivery_failure_preserves_application_and_alerts_user():
    """When recruiter channel delivery fails, application is preserved and user is accurately notified."""
    interaction = MagicMock()
    interaction.user.id = 54321
    interaction.user.name = "stranded_recruit"
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock()
    guild.get_channel.return_value = None
    guild.fetch_channel = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "Missing Permissions"))
    interaction.guild = guild

    modal = lo.LunarisIgnModal(game="RONW", selected_class="High Priest")
    modal.ign_input._value = "HolyHealer"

    await modal.on_submit(interaction)

    # Application strictly preserved in SQLite
    app = database.execute_query("SELECT * FROM applications WHERE user_id = ?", (54321,), fetch_one=True)
    assert app is not None
    assert app["status"] == "pending"

    # User received actionable failure notification with Application ID
    interaction.followup.send.assert_awaited_once()
    alert_msg = interaction.followup.send.call_args[0][0]
    assert "Application Saved" in alert_msg
    assert f"#{app['id']}" in alert_msg
    assert "automated delivery to our recruiter review channel failed" in alert_msg


# ==============================================================================
# 2. B09-F06: ATOMIC APPROVAL STATUS CLAIM & RESOLUTION
# ==============================================================================

def test_b09_f06_concurrent_officer_claims():
    """Two officers claiming the same application concurrently: only one succeeds with cryptographic token."""
    app_id = database.save_application(
        user_id=111,
        username="applicant1",
        ign="AppOne",
        current_class="Paladin",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=901,
        game_profile_name="Ragnarok: The New World"
    )

    claim1 = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim1 is not None
    assert claim1["status"] == "reviewing"
    assert claim1["approved_by"] == "OfficerAlice"
    assert claim1["reviewer_id"] == 101
    assert bool(claim1.get("claim_token")) is True

    # Concurrent attempt by second officer fails
    claim2 = database.claim_application_for_review(app_id, reviewer_id=102, officer_name="OfficerBob")
    assert claim2 is None


def test_b09_f06_approval_and_rejection_race():
    """Approval and rejection racing: whichever claims first prevents the second."""
    app_id = database.save_application(
        user_id=222,
        username="applicant2",
        ign="AppTwo",
        current_class="Sniper",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=902,
        game_profile_name="Ragnarok: The New World"
    )

    # Officer 1 rejects from pending
    rej = database.reject_application_by_id(app_id, reviewer_id=102, rejected_by="OfficerBob")
    assert rej is not None
    assert rej["status"] == "rejected"

    # Officer 2 attempts to claim for approval
    claim = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim is None


def test_b09_f06_failure_reverts_claim_and_allows_retry():
    """When an error occurs during onboarding, claim is released back to pending and can be retried."""
    app_id = database.save_application(
        user_id=333,
        username="applicant3",
        ign="AppThree",
        current_class="Lord Knight",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=903,
        game_profile_name="Ragnarok: The New World"
    )

    # Claimed by Officer Alice
    claim = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim is not None
    assert claim["status"] == "reviewing"
    claim_token = claim["claim_token"]

    # Simulating side-effect failure (e.g. role hierarchy error) -> claim released
    released = database.release_application_claim(app_id, reviewer_id=101, claim_token=claim_token)
    assert released is True

    # Application is back in pending state
    app = database.get_application_by_id(app_id)
    assert app["status"] == "pending"

    # Officer Bob retries and succeeds
    claim2 = database.claim_application_for_review(app_id, reviewer_id=102, officer_name="OfficerBob")
    assert claim2 is not None
    finalized = database.finalize_application_approval(app_id, reviewer_id=102, claim_token=claim2["claim_token"], officer_name="OfficerBob")
    assert finalized is not None
    assert finalized["status"] == "approved"


def test_b09_f06_two_applications_in_one_ticket_channel():
    """Two applications in the same ticket channel: approving one leaves the other untouched."""
    app1 = database.save_application(
        user_id=444, username="app1", ign="FirstApp", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=999
    )
    app2 = database.save_application(
        user_id=444, username="app1", ign="SecondApp", current_class="Lord Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=999
    )

    # Explicit approval of app1 via claim workflow
    claim1 = database.claim_application_for_review(app1, reviewer_id=101, officer_name="OfficerAlice")
    res = database.finalize_application_approval(app1, reviewer_id=101, claim_token=claim1["claim_token"], officer_name="OfficerAlice")
    assert res["id"] == app1
    assert res["status"] == "approved"

    # app2 remains pending
    app2_row = database.get_application_by_id(app2)
    assert app2_row["status"] == "pending"


# ==============================================================================
# 3. B09-F07: PROFILE IDENTITY BINDING
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f07_profile_binding_survives_global_active_change():
    """Ticket created under Profile 2 (ROMC) uses Profile 2 roles/sheets even if global profile is Profile 1."""
    # Ensure Profile 1 is globally active
    database.set_active_game_profile(1)

    # Application bound to Profile 2
    app_id = database.save_application(
        user_id=555,
        username="romc_member",
        ign="RomcWizard",
        current_class="High Wizard",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=888,
        game_profile_name="RO Classic",
        profile_id=2
    )

    # Verify Profile 2 class role mapping (3001) is used, NOT Profile 1 (2001)
    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=2)

    interaction = MagicMock()
    interaction.channel_id = 888
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.message.edit = AsyncMock()
    interaction.user = "OfficerDave"

    # Configure officer permission mock
    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True), \
         patch("cogs.ticket_onboarding.sync_to_google_sheets_async", new_callable=AsyncMock) as mock_sheet_sync:

        guild = MagicMock()
        bot_member = MagicMock()
        bot_member.guild_permissions.manage_roles = True
        bot_top = MagicMock()
        bot_top.position = 9999
        bot_member.top_role = bot_top
        guild.me = bot_member

        applicant = MagicMock()
        applicant.id = 555
        applicant.roles = []
        applicant.add_roles = AsyncMock()
        guild.get_member.return_value = applicant

        romc_role = MagicMock()
        romc_role.id = 1002
        romc_role.name = "ROMC Member"
        romc_role.position = 10

        hw_role_profile2 = MagicMock()
        hw_role_profile2.id = 3001
        hw_role_profile2.name = "High Wizard (Classic)"
        hw_role_profile2.position = 20

        def get_role(rid):
            if rid == 1002:
                return romc_role
            if rid == 3001:
                return hw_role_profile2
            return None

        guild.get_role.side_effect = get_role
        interaction.guild = guild

        await view.approve_button.callback(interaction)

        # Assert applicant received Profile 2's assigned role and class mapping (3001) via granular assignment
        role_ids_added = [call.args[0].id for call in applicant.add_roles.call_args_list]
        assert 1002 in role_ids_added
        assert 3001 in role_ids_added
        assert 2001 not in role_ids_added

        # Assert Sheets synced to Profile 2's sheet tab ('ROMC_Roster')
        mock_sheet_sync.assert_awaited_once()
        synced_payload = mock_sheet_sync.call_args[0][0]
        assert synced_payload["sheet_tab_name"] == "ROMC_Roster"
        assert synced_payload["profile_id"] == 2


@pytest.mark.anyio
async def test_b09_f07_missing_bound_profile_fails_safely():
    """If bound profile is missing/deleted, approval is blocked without silently defaulting to profile 1."""
    app_id = database.save_application(
        user_id=666,
        username="orphan_applicant",
        ign="NoProfileUser",
        current_class="Monk",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=777,
        game_profile_name="NonExistentGame",
        profile_id=9999  # Non-existent profile
    )

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=9999)
    interaction = MagicMock()
    interaction.channel_id = 777
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True):
        await view.approve_button.callback(interaction)

    interaction.followup.send.assert_awaited_once()
    msg = interaction.followup.send.call_args[0][0]
    assert "Approval Blocked" in msg
    assert "Bound game profile (ID: 9999) could not be resolved" in msg

    # Application remains pending, not approved under profile 1
    app = database.get_application_by_id(app_id)
    assert app["status"] == "pending"


# ==============================================================================
# 4. B09-F08: GAME-SCOPED CLASS ROLE MAPPING & HIERARCHY
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f08_game_scoped_class_matching():
    """Guild has 'Monk - RONW', 'Monk - ROMC', and 'Server Champion Monk'. Scoped selection must pick exact game."""
    guild = MagicMock()
    bot_member = MagicMock()
    bot_member.guild_permissions.manage_roles = True
    bot_top = MagicMock()
    bot_top.position = 100
    bot_member.top_role = bot_top
    guild.me = bot_member

    member = MagicMock()
    member.roles = []
    member.add_roles = AsyncMock()
    member.edit = AsyncMock()

    # Roles in guild
    ronw_monk = MagicMock()
    ronw_monk.name = "Monk - RONW"
    ronw_monk.id = 501
    ronw_monk.position = 50
    ronw_monk.managed = False

    romc_monk = MagicMock()
    romc_monk.name = "Monk - ROMC"
    romc_monk.id = 502
    romc_monk.position = 51
    romc_monk.managed = False

    colliding_monk = MagicMock()
    colliding_monk.name = "Server Champion Monk"
    colliding_monk.id = 503
    colliding_monk.position = 52
    colliding_monk.managed = False

    ronw_member_role = MagicMock()
    ronw_member_role.id = 1526892371487227924
    ronw_member_role.name = "Member - RONW"
    ronw_member_role.position = 10
    ronw_member_role.managed = False

    romc_member_role = MagicMock()
    romc_member_role.id = 1340143822113476650
    romc_member_role.name = "Member - ROMC"
    romc_member_role.position = 11
    romc_member_role.managed = False

    def get_role(rid):
        if rid == 1526892371487227924:
            return ronw_member_role
        if rid == 1340143822113476650:
            return romc_member_role
        return None

    guild.get_role.side_effect = get_role
    guild.roles = [ronw_member_role, romc_member_role, colliding_monk, romc_monk, ronw_monk]

    # Test RONW onboarding
    res_ronw = await lo.assign_applicant_roles(guild, member, game="RONW", class_name="Monk", ign="RonwMonk")
    assert "Member - RONW" in res_ronw
    assert "Monk - RONW" in res_ronw
    assert "Monk - ROMC" not in res_ronw
    assert "Server Champion Monk" not in res_ronw

    # Test ROMC onboarding
    member.roles = []
    member.add_roles.reset_mock()
    res_romc = await lo.assign_applicant_roles(guild, member, game="ROMC", class_name="Monk", ign="RomcMonk")
    assert "Member - ROMC" in res_romc
    assert "Monk - ROMC" in res_romc
    assert "Monk - RONW" not in res_romc
    assert "Server Champion Monk" not in res_romc


@pytest.mark.anyio
async def test_b09_f08_role_hierarchy_prevents_assignment():
    """Bot cannot assign roles higher or equal to its own top role."""
    guild = MagicMock()
    bot_member = MagicMock()
    bot_member.guild_permissions.manage_roles = True
    bot_top = MagicMock()
    bot_top.position = 40  # Bot position 40
    bot_member.top_role = bot_top
    guild.me = bot_member

    member = MagicMock()
    member.roles = []
    member.add_roles = AsyncMock()
    member.edit = AsyncMock()

    high_role = MagicMock()
    high_role.name = "Lord Knight - RONW"
    high_role.id = 999
    high_role.position = 50  # Role position 50 > 40
    high_role.managed = False

    guild.roles = [high_role]
    guild.get_role.return_value = None

    assigned = await lo.assign_applicant_roles(guild, member, game="RONW", class_name="Lord Knight", ign="Hero")
    assert "Lord Knight - RONW" not in assigned
    member.add_roles.assert_not_called()


# ==============================================================================
# 5. B09-F09: GEAR SCREENSHOT EVIDENCE VERIFICATION
# ==============================================================================

@pytest.mark.anyio
async def test_b09_f09_approval_blocked_when_screenshot_missing():
    """Profile 1 requires picture: approval is blocked until screenshot is attached."""
    app_id = database.save_application(
        user_id=777,
        username="applicant_noscreenshot",
        ign="NoGearPic",
        current_class="Paladin",
        alt_class="N/A",
        title="N/A",
        gears="See Screenshot",
        ticket_channel_id=601,
        game_profile_name="Ragnarok: The New World",
        profile_id=1
    )

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=1)
    interaction = MagicMock()
    interaction.channel_id = 601
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True):
        await view.approve_button.callback(interaction)

    interaction.followup.send.assert_awaited_once()
    msg = interaction.followup.send.call_args[0][0]
    assert "Approval Blocked" in msg
    assert "requires a gear rating screenshot" in msg

    # Still pending
    assert database.get_application_by_id(app_id)["status"] == "pending"


@pytest.mark.anyio
async def test_b09_f09_screenshot_upload_listener_attaches_evidence():
    """Applicant uploads image in ticket thread: listener attaches screenshot_url to the pending application."""
    app_id = database.save_application(
        user_id=888,
        username="legit_applicant",
        ign="ProofUser",
        current_class="High Wizard",
        alt_class="N/A",
        title="N/A",
        gears="See Screenshot",
        ticket_channel_id=602,
        game_profile_name="Ragnarok: The New World",
        profile_id=1
    )

    cog = to.TicketOnboarding(bot=MagicMock())

    # 1. Message from unrelated user: ignored
    fake_msg = MagicMock()
    fake_msg.author.bot = False
    fake_msg.author.id = 99999  # Unrelated user
    fake_msg.channel.id = 602
    fake_att = MagicMock()
    fake_att.filename = "my_gear.png"
    fake_att.url = "https://cdn.discordapp.com/attachments/fake.png"
    fake_msg.attachments = [fake_att]

    with patch("cogs.ticket_onboarding.is_officer", return_value=False):
        await cog.on_message(fake_msg)

    app = database.get_application_by_id(app_id)
    assert app["screenshot_url"] == ""

    # 2. Message from legitimate applicant: attached
    real_msg = MagicMock()
    real_msg.author.bot = False
    real_msg.author.id = 888  # Applicant ID
    real_msg.channel.id = 602
    real_att = MagicMock()
    real_att.filename = "gear_proof.png"
    real_att.url = "https://cdn.discordapp.com/attachments/real_proof.png"
    real_msg.attachments = [real_att]
    real_msg.reply = AsyncMock()

    await cog.on_message(real_msg)

    app = database.get_application_by_id(app_id)
    assert app["screenshot_url"] == "https://cdn.discordapp.com/attachments/real_proof.png"
    real_msg.reply.assert_awaited_once()


@pytest.mark.anyio
async def test_b09_f09_approval_succeeds_after_screenshot_attached():
    """Once screenshot is attached, officer approval proceeds to completion."""
    app_id = database.save_application(
        user_id=888,
        username="legit_applicant",
        ign="ProofUser",
        current_class="High Wizard",
        alt_class="N/A",
        title="N/A",
        gears="See Screenshot",
        ticket_channel_id=603,
        game_profile_name="Ragnarok: The New World",
        profile_id=1
    )
    database.update_screenshot(603, "https://cdn.discordapp.com/attachments/real_proof.png", app_id=app_id)

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=1)
    interaction = MagicMock()
    interaction.channel_id = 603
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.message.edit = AsyncMock()
    interaction.user = "OfficerSarah"

    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True), \
         patch("cogs.ticket_onboarding.sync_to_google_sheets_async", new_callable=AsyncMock):

        guild = MagicMock()
        bot_member = MagicMock()
        bot_member.guild_permissions.manage_roles = True
        bot_top = MagicMock()
        bot_top.position = 9999
        bot_member.top_role = bot_top
        guild.me = bot_member

        applicant = MagicMock()
        applicant.id = 888
        applicant.roles = []
        applicant.add_roles = AsyncMock()
        guild.get_member.return_value = applicant

        guild_role = MagicMock()
        guild_role.id = 1001
        guild_role.name = "Member - RONW"
        guild_role.position = 10

        class_role = MagicMock()
        class_role.id = 2001
        class_role.name = "High Wizard"
        class_role.position = 11

        def get_role(rid):
            if rid == 1001:
                return guild_role
            if rid == 2001:
                return class_role
            return None

        guild.get_role.side_effect = get_role
        interaction.guild = guild

        await view.approve_button.callback(interaction)

    app = database.get_application_by_id(app_id)
    assert app["status"] == "approved"
    assert app["approved_by"] == "OfficerSarah"
    assert "Application Approved" in interaction.followup.send.call_args.kwargs["embed"].title


# ==============================================================================
# 6. PERSISTENT VIEW RESTORATION, MEMBER DRIFT & STALE SCREENSHOT ISOLATION
# ==============================================================================

@pytest.mark.anyio
async def test_persistent_view_restoration_after_bot_restart():
    """Persistent view with no in-memory IDs extracts state dynamically from embed footer after bot restart."""
    app_id = database.save_application(
        user_id=1212,
        username="restarted_applicant",
        ign="PostRestartIGN",
        current_class="High Wizard",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=404,
        game_profile_name="RO Classic",
        profile_id=2
    )

    # Empty view instance as registered by bot.add_view(TicketOfficerApprovalView()) on startup
    fresh_view = to.TicketOfficerApprovalView()
    assert fresh_view.app_id is None
    assert fresh_view.profile_id is None

    interaction = MagicMock()
    interaction.channel_id = 404
    mock_emb = MagicMock()
    mock_emb.footer.text = f"Application ID: {app_id} • Profile ID: 2"
    interaction.message.embeds = [mock_emb]

    extracted_app, extracted_prof = fresh_view._extract_ids(interaction)
    assert extracted_app == app_id
    assert extracted_prof == 2


@pytest.mark.anyio
async def test_applicant_left_server_returns_application_to_pending():
    """If applicant has departed from the guild, approval fails safely and claim is released back to pending."""
    app_id = database.save_application(
        user_id=9876,
        username="departed_member",
        ign="GoneGuy",
        current_class="Monk",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=505,
        game_profile_name="RO Classic",
        profile_id=2
    )

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=2)
    interaction = MagicMock()
    interaction.channel_id = 505
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.user = "OfficerSarah"

    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True):
        guild = MagicMock()
        bot_member = MagicMock()
        bot_member.guild_permissions.manage_roles = True
        guild.me = bot_member
        guild.get_member.return_value = None  # Member left Discord
        interaction.guild = guild

        await view.approve_button.callback(interaction)

    interaction.followup.send.assert_awaited_once()
    msg = interaction.followup.send.call_args[0][0]
    assert "The applicant is no longer in this Discord server" in msg
    assert "returned to pending" in msg

    # Verify database state was released back to pending (not stuck in reviewing)
    app = database.get_application_by_id(app_id)
    assert app["status"] == "pending"


@pytest.mark.anyio
async def test_screenshot_isolation_does_not_attach_to_historical_applications():
    """Screenshot upload only attaches to the current active pending application, never historical resolved ones."""
    # Historical approved app in same channel
    old_app_id = database.save_application(
        user_id=5555,
        username="multi_app_user",
        ign="OldIGN",
        current_class="Acolyte",
        alt_class="N/A",
        title="N/A",
        gears="N/A",
        ticket_channel_id=606
    )
    claim_old = database.claim_application_for_review(old_app_id, reviewer_id=999, officer_name="OldOfficer")
    database.finalize_application_approval(old_app_id, reviewer_id=999, claim_token=claim_old["claim_token"], officer_name="OldOfficer")

    # Active pending app in same channel
    new_app_id = database.save_application(
        user_id=5555,
        username="multi_app_user",
        ign="NewIGN",
        current_class="High Priest",
        alt_class="N/A",
        title="N/A",
        gears="See Screenshot",
        ticket_channel_id=606
    )

    cog = to.TicketOnboarding(bot=MagicMock())
    msg = MagicMock()
    msg.author.bot = False
    msg.author.id = 5555
    msg.channel.id = 606
    att = MagicMock()
    att.filename = "new_gear.png"
    att.url = "https://cdn.discordapp.com/attachments/new_gear.png"
    msg.attachments = [att]
    msg.reply = AsyncMock()

    await cog.on_message(msg)

    # Historical app untouched
    old_app = database.get_application_by_id(old_app_id)
    assert old_app["screenshot_url"] == ""

    # Current pending app received screenshot
    new_app = database.get_application_by_id(new_app_id)
    assert new_app["screenshot_url"] == "https://cdn.discordapp.com/attachments/new_gear.png"


# ==============================================================================
# 7. PASS 1 REVIEW STATE MACHINE, AUTHORIZATION & RECOVERY GATES
# ==============================================================================

def test_officer_b_cannot_reject_active_review():
    """Risk A: Officer B cannot transition an actively reviewed application to rejected."""
    app_id = database.save_application(
        user_id=1001, username="rec1", ign="AliceRecruit", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=701
    )
    # Officer A claims review
    claim_a = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim_a is not None
    assert claim_a["status"] == "reviewing"
    assert claim_a["reviewer_id"] == 101

    # Officer B attempts rejection while reviewing
    rejected = database.reject_application_by_id(app_id, reviewer_id=102, rejected_by="OfficerBob")
    assert rejected is None

    # Application strictly remains in reviewing state under Officer A
    app = database.get_application_by_id(app_id)
    assert app["status"] == "reviewing"
    assert app["reviewer_id"] == 101
    assert app["claim_token"] == claim_a["claim_token"]


def test_officer_b_cannot_release_claim():
    """Risk B: Officer B cannot release another officer's review claim."""
    app_id = database.save_application(
        user_id=1002, username="rec2", ign="BobRecruit", current_class="Wizard",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=702
    )
    claim_a = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim_a is not None

    # Officer B tries with wrong token
    res1 = database.release_application_claim(app_id, reviewer_id=102, claim_token="wrong_token")
    assert res1 is False

    # Officer B tries with Officer A's token but wrong reviewer_id
    res2 = database.release_application_claim(app_id, reviewer_id=102, claim_token=claim_a["claim_token"])
    assert res2 is False

    # Status remains reviewing
    assert database.get_application_by_id(app_id)["status"] == "reviewing"

    # Officer A releases with matching token and id -> succeeds
    res3 = database.release_application_claim(app_id, reviewer_id=101, claim_token=claim_a["claim_token"])
    assert res3 is True
    assert database.get_application_by_id(app_id)["status"] == "pending"


def test_officer_b_cannot_finalize_approval():
    """Risk D: Officer B cannot finalize an approval claimed by Officer A."""
    app_id = database.save_application(
        user_id=1003, username="rec3", ign="CharlieRecruit", current_class="Priest",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=703
    )
    claim_a = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim_a is not None

    # Officer B attempts finalization
    fin_b = database.finalize_application_approval(app_id, reviewer_id=102, claim_token=claim_a["claim_token"], officer_name="OfficerBob")
    assert fin_b is None

    # Application remains reviewing
    assert database.get_application_by_id(app_id)["status"] == "reviewing"

    # Officer A finalizes -> succeeds
    fin_a = database.finalize_application_approval(app_id, reviewer_id=101, claim_token=claim_a["claim_token"], officer_name="OfficerAlice")
    assert fin_a is not None
    assert fin_a["status"] == "approved"
    assert fin_a["approved_by"] == "OfficerAlice"


def test_stale_claim_token_rejected():
    """Old claim token cannot be reused after claim was released and re-claimed."""
    app_id = database.save_application(
        user_id=1004, username="rec4", ign="StaleRecruit", current_class="Blacksmith",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=704
    )
    claim1 = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    token1 = claim1["claim_token"]

    # Alice releases claim
    assert database.release_application_claim(app_id, reviewer_id=101, claim_token=token1) is True

    # Alice re-claims (new token generated)
    claim2 = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    token2 = claim2["claim_token"]
    assert token1 != token2

    # Attempt to finalize using stale token1 -> rejected
    fin_stale = database.finalize_application_approval(app_id, reviewer_id=101, claim_token=token1, officer_name="OfficerAlice")
    assert fin_stale is None

    # Finalize with active token2 -> succeeds
    fin_active = database.finalize_application_approval(app_id, reviewer_id=101, claim_token=token2, officer_name="OfficerAlice")
    assert fin_active is not None
    assert fin_active["status"] == "approved"


def test_direct_legacy_approval_bypass_rejected():
    """Direct database approval of a pending application raises ValueError to prevent workflow bypass."""
    app_id = database.save_application(
        user_id=1005, username="rec5", ign="BypassRecruit", current_class="Hunter",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=705
    )
    with pytest.raises(ValueError, match="Direct approval bypass prohibited"):
        database.approve_application_by_id(app_id, "RogueCaller")

    with pytest.raises(ValueError, match="Direct approval bypass prohibited"):
        database.approve_application(705, "RogueCaller", app_id=app_id)

    # Status remains strictly pending
    assert database.get_application_by_id(app_id)["status"] == "pending"


@pytest.mark.anyio
async def test_partial_role_failure_rolls_back_newly_added_roles_only():
    """Risk C: Role assignment failure removes newly granted roles while preserving pre-existing roles."""
    app_id = database.save_application(
        user_id=1006, username="rec6", ign="RollbackRecruit", current_class="High Wizard",
        alt_class="N/A", title="N/A", gears="See Screenshot", ticket_channel_id=706,
        game_profile_name="RO Classic", profile_id=2
    )
    database.update_screenshot(706, "https://cdn.discord.com/fake.png", app_id=app_id)

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=2)
    interaction = MagicMock()
    interaction.channel_id = 706
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.user.id = 101
    interaction.user.name = "OfficerAlice"

    # Pre-existing role that recruit had before onboarding (e.g. VIP / Booster)
    pre_role = MagicMock()
    pre_role.id = 8888
    pre_role.name = "Server Booster"
    pre_role.position = 5

    member_role = MagicMock()
    member_role.id = 1002
    member_role.name = "ROMC Member"
    member_role.position = 10

    class_role = MagicMock()
    class_role.id = 3001
    class_role.name = "High Wizard (Classic)"
    class_role.position = 15

    applicant = MagicMock()
    applicant.id = 1006
    applicant.roles = [pre_role]

    async def mock_add_roles(r, reason=""):
        if r.id == 3001:
            raise discord.DiscordException("Simulated role assignment failure on 2nd role")
        applicant.roles.append(r)

    applicant.add_roles = AsyncMock(side_effect=mock_add_roles)
    applicant.remove_roles = AsyncMock()

    guild = MagicMock()
    bot_member = MagicMock()
    bot_member.guild_permissions.manage_roles = True
    bot_top = MagicMock()
    bot_top.position = 9999
    bot_member.top_role = bot_top
    guild.me = bot_member
    guild.get_member.return_value = applicant

    def get_role(rid):
        if rid == 1002:
            return member_role
        if rid == 3001:
            return class_role
        return None

    guild.get_role.side_effect = get_role
    interaction.guild = guild

    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True):
        await view.approve_button.callback(interaction)

    # 1. remove_roles was called for member_role (the newly added role)
    assert applicant.remove_roles.await_count == 1
    assert applicant.remove_roles.call_args[0][0].id == 1002

    # 2. Pre-existing role (8888) was NEVER revoked
    revoked_role_ids = [call.args[0].id for call in applicant.remove_roles.call_args_list]
    assert 8888 not in revoked_role_ids

    # 3. Application claim was released back to pending
    app = database.get_application_by_id(app_id)
    assert app["status"] == "pending"


@pytest.mark.anyio
async def test_uncertain_role_rollback_retains_review_state():
    """If compensating rollback fails, application remains in reviewing state for officer investigation."""
    app_id = database.save_application(
        user_id=1007, username="rec7", ign="UncertainRecruit", current_class="High Wizard",
        alt_class="N/A", title="N/A", gears="See Screenshot", ticket_channel_id=707,
        game_profile_name="RO Classic", profile_id=2
    )
    database.update_screenshot(707, "https://cdn.discord.com/fake.png", app_id=app_id)

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=2)
    interaction = MagicMock()
    interaction.channel_id = 707
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.user.id = 101

    member_role = MagicMock()
    member_role.id = 1002
    member_role.name = "ROMC Member"
    member_role.position = 10

    class_role = MagicMock()
    class_role.id = 3001
    class_role.name = "High Wizard (Classic)"
    class_role.position = 15

    applicant = MagicMock()
    applicant.id = 1007
    applicant.roles = []

    async def mock_add_roles(r, reason=""):
        if r.id == 3001:
            raise discord.DiscordException("Role 2 failed")
        applicant.roles.append(r)

    applicant.add_roles = AsyncMock(side_effect=mock_add_roles)
    applicant.remove_roles = AsyncMock(side_effect=discord.DiscordException("Network timeout revoking role"))

    guild = MagicMock()
    bot_member = MagicMock()
    bot_member.guild_permissions.manage_roles = True
    bot_top = MagicMock()
    bot_top.position = 9999
    bot_member.top_role = bot_top
    guild.me = bot_member
    guild.get_member.return_value = applicant

    def get_role(rid):
        if rid == 1002:
            return member_role
        if rid == 3001:
            return class_role
        return None

    guild.get_role.side_effect = get_role
    interaction.guild = guild

    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True):
        await view.approve_button.callback(interaction)

    # Rollback failed: application must NOT be released back to pending
    app = database.get_application_by_id(app_id)
    assert app["status"] == "reviewing"
    assert "Rollback outcome uncertain" in interaction.followup.send.call_args[0][0]


def test_admin_force_release_claim_requires_admin_and_reconciliation():
    """Emergency admin force release requires verified admin_member, role reconciliation, and writes audit log."""
    app_id = database.save_application(
        user_id=1008, username="rec8", ign="StuckRecruit", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=708
    )
    claim = database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")
    assert claim["status"] == "reviewing"

    guild = MagicMock()
    guild.id = 555
    guild.get_member.return_value = None

    non_admin_member = MagicMock()
    non_admin_member.id = 102
    non_admin_member.guild = guild
    non_admin_member.guild_permissions.administrator = False

    admin_member = MagicMock()
    admin_member.id = 999
    admin_member.guild = guild
    admin_member.guild_permissions.administrator = True

    # 1. Non-admin caller rejected
    ok1, msg1 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=102,
        admin_username="OfficerBob",
        reason="Unstick application",
        admin_member=non_admin_member,
        guild=guild,
        reconciled_roles_revoked=True
    )
    assert ok1 is False
    assert "Administrator permissions" in msg1

    # 2. Admin caller without reconciled_roles_revoked rejected
    ok2, msg2 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        admin_username="GuildMaster",
        reason="Unstick application",
        admin_member=admin_member,
        guild=guild,
        applicant_confirmed_left=True,
        reconciled_roles_revoked=False
    )
    assert ok2 is False
    assert "Reconciliation required" in msg2

    # 3. Legitimate admin force release succeeds
    ok3, msg3 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        admin_username="GuildMaster",
        reason="Officer Alice went AFK mid-review",
        admin_member=admin_member,
        guild=guild,
        applicant_confirmed_left=True,
        reconciled_roles_revoked=True
    )
    assert ok3 is True
    assert "successfully force-released" in msg3

    # 4. State reset to pending and claim cleared
    app = database.get_application_by_id(app_id)
    assert app["status"] == "pending"
    assert app["reviewer_id"] == 0
    assert app["claim_token"] == ""

    # 5. Security audit log entry created
    audit = database.execute_query(
        "SELECT * FROM security_audit_logs WHERE event_type = 'ADMIN_CLAIM_FORCE_RELEASE' AND user_id = ?",
        (999,),
        fetch_one=True
    )
    assert audit is not None
    assert audit["user_id"] == 999
    assert "Officer Alice went AFK" in audit["details"]


@pytest.mark.anyio
async def test_sheets_sync_divergence_is_nonblocking():
    """Temporary Google Sheets sync failures do not crash or abort ticket onboarding."""
    app_id = database.save_application(
        user_id=1009, username="rec9", ign="SheetFailRecruit", current_class="High Wizard",
        alt_class="N/A", title="N/A", gears="See Screenshot", ticket_channel_id=709,
        game_profile_name="RO Classic", profile_id=2
    )
    database.update_screenshot(709, "https://cdn.discord.com/fake.png", app_id=app_id)

    view = to.TicketOfficerApprovalView(app_id=app_id, profile_id=2)
    interaction = MagicMock()
    interaction.channel_id = 709
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    interaction.message.edit = AsyncMock()
    interaction.user.id = 101

    guild = MagicMock()
    bot_member = MagicMock()
    bot_member.guild_permissions.manage_roles = True
    bot_top = MagicMock()
    bot_top.position = 9999
    bot_member.top_role = bot_top
    guild.me = bot_member

    applicant = MagicMock()
    applicant.id = 1009
    applicant.roles = []
    applicant.add_roles = AsyncMock()
    guild.get_member.return_value = applicant
    interaction.guild = guild

    # Sheets sync raises network timeout
    with patch("cogs.ticket_onboarding.is_ticket_officer_or_admin", return_value=True),          patch("cogs.ticket_onboarding.sync_to_google_sheets_async", side_effect=TimeoutError("Sheets API timeout")):
        await view.approve_button.callback(interaction)

    # Approval still succeeded in SQLite
    app = database.get_application_by_id(app_id)
    assert app["status"] == "approved"
    assert "Application Approved" in interaction.followup.send.call_args.kwargs["embed"].title


# ==============================================================================
# 8. PREFLIGHT HARDENING: INDEPENDENT ADMIN VERIFICATION & REPLACEMENT RECOVERY
# ==============================================================================

def test_admin_force_release_independent_admin_member_verification():
    """Preflight A: Caller cannot bypass admin check by spoofing is_administrator=True with non-admin Member."""
    app_id = database.save_application(
        user_id=2001, username="spoof_user", ign="SpoofIgn", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=801
    )
    database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")

    # Member mock has administrator = False
    fake_admin_member = MagicMock()
    fake_admin_member.id = 102
    fake_admin_member.guild_permissions.administrator = False

    ok, msg = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=102,
        admin_name="RogueOfficer",
        reason="Attempting unverified claim release",
        admin_member=fake_admin_member,
        is_administrator=True,  # Spoofed flag
        reconciled_roles_revoked=True
    )
    assert ok is False
    assert "Unauthorized: Discord member does not possess verified Administrator permissions" in msg

    # State remains reviewing
    assert database.get_application_by_id(app_id)["status"] == "reviewing"


def test_admin_force_release_checks_guild_unresolved_privileged_roles():
    """Preflight A: Cannot force-release claim while applicant still holds privileged member roles."""
    import config
    app_id = database.save_application(
        user_id=2002, username="priv_user", ign="PrivIgn", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=802
    )
    database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")

    guild = MagicMock()
    applicant_member = MagicMock()
    applicant_member.id = 2002
    ronw_role = MagicMock()
    ronw_role.id = getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924)
    applicant_member.roles = [ronw_role]
    guild.get_member.return_value = applicant_member

    admin_member = MagicMock()
    admin_member.id = 999
    admin_member.guild = guild
    admin_member.guild_permissions.administrator = True

    # Attempt release while applicant still holds RONW member role
    ok, msg = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        admin_name="GuildMaster",
        reason="Reset app",
        admin_member=admin_member,
        guild=guild,
        is_administrator=True,
        reconciled_roles_revoked=True
    )
    assert ok is False
    assert "Unresolved privileged roles" in msg

    # State remains reviewing
    assert database.get_application_by_id(app_id)["status"] == "reviewing"


@pytest.mark.anyio
async def test_full_roster_replacement_failure_protects_both_members_and_retains_review_state():
    """Preflight B: Failure during replacement rolls back recruit, restores displaced member, and retains reviewing state."""
    import config
    app_id = database.save_application(
        user_id=2003, username="recruit_rep", ign="NewHero", current_class="Lord Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=803,
        game_profile_name="Ragnarok: The New World", profile_id=1
    )

    interaction = MagicMock()
    interaction.user.id = 101
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock()
    ronw_role = MagicMock()
    ronw_role.id = getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924)
    ronw_role.name = "Member - RONW"
    ronw_role.position = 10
    ronw_role.managed = False

    visitor_role = MagicMock()
    visitor_role.id = getattr(config, "VISITOR_ROLE_ID", 1556069573168726096)
    visitor_role.name = "Visitor"
    visitor_role.position = 5
    visitor_role.managed = False

    def get_role(rid):
        if rid == getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924):
            return ronw_role
        if rid == getattr(config, "VISITOR_ROLE_ID", 1556069573168726096):
            return visitor_role
        return None

    guild.get_role.side_effect = get_role
    bot_member = MagicMock()
    bot_member.guild_permissions.manage_roles = True
    bot_top = MagicMock()
    bot_top.position = 9999
    bot_member.top_role = bot_top
    guild.me = bot_member
    interaction.guild = guild

    # Displaced member: initially had ronw_role, did not have visitor_role
    displaced_member = MagicMock()
    displaced_member.roles = [ronw_role]
    displaced_member.remove_roles = AsyncMock()
    displaced_member.add_roles = AsyncMock()

    # Incoming recruit member
    applicant_member = MagicMock()
    applicant_member.id = 2003
    applicant_member.roles = []
    applicant_member.add_roles = AsyncMock()
    applicant_member.remove_roles = AsyncMock()

    view = lo.AntiMisclickConfirmationView(
        parent_review_msg=MagicMock(),
        app_id=app_id,
        applicant_member=applicant_member,
        game="RONW",
        new_ign="NewHero",
        new_class="Lord Knight",
        displaced_ign="OldHero",
        displaced_row=45,
        displaced_class="Knight",
        displaced_member_obj=displaced_member,
        selector_view=MagicMock()
    )

    with patch("services.sheets.replace_roster_member_async", new_callable=AsyncMock) as mock_replace,          patch("cogs.lunaris_onboarding.assign_applicant_roles", side_effect=Exception("Discord API error during role assignment")):
        mock_replace.return_value = {"success": True}

        await view.confirm_btn.callback(interaction)

    # 1. Displaced member demotion was attempted, then compensating restoration was executed
    # Displaced member should have ronw_role restored and visitor_role removed
    assert displaced_member.add_roles.await_count >= 1
    restored_roles = [call.args[0] for call in displaced_member.add_roles.call_args_list]
    assert ronw_role in restored_roles

    # 2. Crucially, the application was NOT marked pending because Google Sheets was modified!
    app = database.get_application_by_id(app_id)
    assert app["status"] == "reviewing"
    assert "Master Roster was already modified" in interaction.followup.send.call_args[0][0]
