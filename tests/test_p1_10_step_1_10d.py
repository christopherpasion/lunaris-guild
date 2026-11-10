"""
Comprehensive Test Suite for TASK-P1-10 Step 1.10D
Ticket Onboarding History Queries, Config Import & Panel Selectors
Covering Preflights A & B, and Findings B09-F15 through B09-F18.
"""

import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import pytest
import discord

import database
import config
from cogs.ticket_onboarding import (
    TicketOnboarding,
    CreateTicketView,
    TicketFormLauncher,
    SendPanelSelectView,
    AdminDashboardView,
)
import cogs.progress_submission as ps


ALLOWED_GUILD_ID = 1313387745241989181


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """Provisions a clean isolated SQLite database for each test."""
    db_file = str(tmp_path / "test_p1_10d.db")
    monkeypatch.setattr("db.connection.DB_PATH", db_file)
    monkeypatch.setattr("db.connection.IS_POSTGRES", False)
    database.init_sqlite_db()
    database.init_submission_threads_table()
    yield


# ==============================================================================
# 1. PREFLIGHT A: FAIL-CLOSED ADMINISTRATIVE CLAIM RECOVERY AUTHORIZATION
# ==============================================================================

def test_admin_force_release_claim_fails_closed_without_admin_member():
    """Preflight A: Rejects release when admin_member authorization context is missing."""
    app_id = database.save_application(
        user_id=3001, username="test_u1", ign="TestIgn1", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=901
    )
    database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")

    # Bare boolean or missing admin_member must fail closed
    ok, msg = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        reason="Emergency reset",
        admin_member=None,
        is_administrator=True,
        reconciled_roles_revoked=True
    )
    assert ok is False
    assert "Missing administrative authorization context" in msg
    assert database.get_application_by_id(app_id)["status"] == "reviewing"


def test_admin_force_release_claim_identity_and_perm_validation():
    """Preflight A: Validates admin_member identity and administrator permissions."""
    app_id = database.save_application(
        user_id=3002, username="test_u2", ign="TestIgn2", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=902
    )
    database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")

    guild = MagicMock()
    guild.id = 777

    # 1. Identity mismatch
    mismatched_admin = MagicMock()
    mismatched_admin.id = 888  # does not match admin_user_id 999
    mismatched_admin.guild = guild
    mismatched_admin.guild_permissions.administrator = True

    ok1, msg1 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        reason="Reset",
        admin_member=mismatched_admin,
        guild=guild,
        reconciled_roles_revoked=True
    )
    assert ok1 is False
    assert "Administrator identity mismatch" in msg1

    # 2. Member without administrator permission
    non_admin = MagicMock()
    non_admin.id = 999
    non_admin.guild = guild
    non_admin.guild_permissions.administrator = False

    ok2, msg2 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        reason="Reset",
        admin_member=non_admin,
        guild=guild,
        reconciled_roles_revoked=True
    )
    assert ok2 is False
    assert "Administrator permissions" in msg2


def test_admin_force_release_claim_applicant_state_reconciliation():
    """Preflight A: Rejects release if applicant membership state cannot be verified or roles remain."""
    app_id = database.save_application(
        user_id=3003, username="test_u3", ign="TestIgn3", current_class="Knight",
        alt_class="N/A", title="N/A", gears="N/A", ticket_channel_id=903
    )
    database.claim_application_for_review(app_id, reviewer_id=101, officer_name="OfficerAlice")

    guild = MagicMock()
    guild.id = 777
    guild.get_member.return_value = None  # Applicant not found in cache

    admin_member = MagicMock()
    admin_member.id = 999
    admin_member.guild = guild
    admin_member.guild_permissions.administrator = True

    # Cannot verify applicant and left confirmation not supplied -> fail closed
    ok1, msg1 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        reason="Reset",
        admin_member=admin_member,
        guild=guild,
        applicant_confirmed_left=False,
        reconciled_roles_revoked=True
    )
    assert ok1 is False
    assert "Unable to verify applicant member state" in msg1

    # Applicant holds privileged role
    applicant = MagicMock()
    applicant.id = 3003
    ronw_role = MagicMock()
    ronw_role.id = getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924)
    applicant.roles = [ronw_role]
    guild.get_member.return_value = applicant

    ok2, msg2 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        reason="Reset",
        admin_member=admin_member,
        guild=guild,
        reconciled_roles_revoked=True
    )
    assert ok2 is False
    assert "Unresolved privileged roles" in msg2

    # Verified clean applicant + valid admin succeeds
    applicant.roles = []
    ok3, msg3 = database.admin_force_release_claim(
        app_id=app_id,
        admin_user_id=999,
        reason="Legitimate emergency unstick",
        admin_member=admin_member,
        guild=guild,
        reconciled_roles_revoked=True
    )
    assert ok3 is True
    assert "successfully force-released" in msg3
    assert database.get_application_by_id(app_id)["status"] == "pending"


# ==============================================================================
# 2. PREFLIGHT B: PRIVATE THREAD CRASH RECOVERY & CORRELATION MARKER
# ==============================================================================

@pytest.mark.anyio
async def test_private_thread_recovery_matches_correlation_marker_only():
    """Preflight B: Recovery adopts only threads matching exact correlation marker, ignoring unrelated same-name threads."""
    guild_id = ALLOWED_GUILD_ID
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 4001

    bot = MagicMock()
    bot.user.id = 555
    cog = ps.ProgressSubmissionCog(bot=bot)

    interaction = MagicMock()
    interaction.user.id = applicant_id
    interaction.user.display_name = "Artemis"
    interaction.user.roles = []
    interaction.guild.id = guild_id
    interaction.guild.get_thread.return_value = None

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.permissions_for.return_value.create_private_threads = True
    channel.permissions_for.return_value.send_messages_in_threads = True
    interaction.channel_id = channel_id
    interaction.channel = channel

    interaction.response.is_done.return_value = True
    interaction.followup.send = AsyncMock()

    # Setup an unfinalized reservation
    res_token = "a1b2c3d4-1111-2222-3333-444455556666"
    corr_marker = res_token[:8]
    now = "2026-10-30 12:00:00"

    with database.transaction() as cur:
        cur.execute("""
            INSERT INTO progress_submission_threads (
                thread_id, guild_id, channel_id, applicant_id, applicant_ign,
                submission_mode, status, reservation_token, created_at, updated_at
            ) VALUES (0, ?, ?, ?, 'Artemis', 'dps', 'reserved', ?, ?, ?)
        """, (guild_id, channel_id, applicant_id, res_token, now, now))

    # Channel contains an unrelated thread with matching ign/mode but WRONG correlation token
    unrelated_thread = MagicMock(spec=discord.Thread)
    unrelated_thread.id = 7001
    unrelated_thread.name = "dps-artemis-wrongtok"
    unrelated_thread.owner_id = 555
    unrelated_thread.archived = False

    # Channel also contains the legitimate recovered thread matching exact correlation token
    matched_thread = MagicMock(spec=discord.Thread)
    matched_thread.id = 7002
    matched_thread.name = f"dps-artemis-{corr_marker}"
    matched_thread.owner_id = 555
    matched_thread.archived = False
    matched_thread.mention = "<#7002>"
    matched_thread.add_user = AsyncMock()

    interaction.channel.threads = [unrelated_thread, matched_thread]

    # Invoke handle_submission_click
    await cog.handle_submission_click(interaction, mode="dps")

    # Matched thread must be adopted and activated in SQLite
    rec = database.get_current_submission_thread_record(guild_id, channel_id, applicant_id)
    assert rec is not None
    assert rec["status"] == "active"
    assert rec["thread_id"] == 7002
    matched_thread.add_user.assert_awaited_once_with(interaction.user)
    assert "Recovered your private submission thread" in interaction.followup.send.call_args[0][0]


@pytest.mark.anyio
async def test_private_thread_recovery_handles_archived_thread_via_api():
    """Preflight B: When thread is not in cache, searches archived threads via API and recovers."""
    guild_id = ALLOWED_GUILD_ID
    channel_id = ps.DPS_CHANNEL_ID
    applicant_id = 4002

    bot = MagicMock()
    bot.user.id = 555
    cog = ps.ProgressSubmissionCog(bot=bot)

    interaction = MagicMock()
    interaction.user.id = applicant_id
    interaction.user.display_name = "Solaris"
    interaction.user.roles = []
    interaction.guild.id = guild_id
    interaction.guild.get_thread.return_value = None

    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.permissions_for.return_value.create_private_threads = True
    channel.permissions_for.return_value.send_messages_in_threads = True
    interaction.channel_id = channel_id
    interaction.channel = channel

    interaction.response.is_done.return_value = True
    interaction.followup.send = AsyncMock()

    res_token = "b2c3d4e5-9999-8888-7777-666655554444"
    corr_marker = res_token[:8]
    now = "2026-10-30 12:00:00"

    with database.transaction() as cur:
        cur.execute("""
            INSERT INTO progress_submission_threads (
                thread_id, guild_id, channel_id, applicant_id, applicant_ign,
                submission_mode, status, reservation_token, created_at, updated_at
            ) VALUES (0, ?, ?, ?, 'Solaris', 'dps', 'reserved', ?, ?, ?)
        """, (guild_id, channel_id, applicant_id, res_token, now, now))

    # Cache is empty
    interaction.channel.threads = []

    # API returns archived thread
    archived_thread = MagicMock(spec=discord.Thread)
    archived_thread.id = 7003
    archived_thread.name = f"dps-solaris-{corr_marker}"
    archived_thread.owner_id = 555
    archived_thread.archived = True
    archived_thread.mention = "<#7003>"
    archived_thread.edit = AsyncMock()
    archived_thread.add_user = AsyncMock()

    async def mock_archived_threads(private=True, limit=50):
        yield archived_thread

    interaction.channel.archived_threads = mock_archived_threads

    await cog.handle_submission_click(interaction, mode="dps")

    archived_thread.edit.assert_awaited_once_with(archived=False)
    rec = database.get_current_submission_thread_record(guild_id, channel_id, applicant_id)
    assert rec["status"] == "active"
    assert rec["thread_id"] == 7003


# ==============================================================================
# 3. B09-F15: AUTHORITATIVE ATTENDANCE HISTORY QUERIES
# ==============================================================================

@pytest.mark.anyio
async def test_attendance_history_query_executes_joined_tables():
    """B09-F15: events_callback executes valid query on attendance_events joined with attendance_logs."""
    cog = TicketOnboarding(bot=MagicMock())
    interaction = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    interaction.channel_id = 111

    view = AdminDashboardView(guild=MagicMock(), current_module="attendance")

    # 1. Test empty database
    with database.transaction() as cur:
        cur.execute("DELETE FROM attendance_logs")
        cur.execute("DELETE FROM attendance_events")

    await view.events_callback(interaction)
    interaction.edit_original_response.assert_awaited()
    call_kwargs = interaction.edit_original_response.call_args[1]
    embed = call_kwargs["embed"]
    assert "No past attendance event logs found" in embed.description

    # 2. Test populated database with multiple events and logs
    with database.transaction() as cur:
        cur.execute("""
            INSERT INTO attendance_events (event_title, event_type, event_date, event_time, host, message_id, created_at)
            VALUES ('GL Match 1', 'Guild League', '2026-10-30', '21:00', 'OfficerBob', 12345, '2026-10-30 20:00:00')
        """)
        ev_id = cur.lastrowid
        cur.execute("""
            INSERT INTO attendance_logs (event_id, user_id, discord_name, ign, status, created_at)
            VALUES (?, 1001, 'User1', 'Hero1', 'ATTENDING', '2026-10-30 20:55:00')
        """, (ev_id,))
        cur.execute("""
            INSERT INTO attendance_logs (event_id, user_id, discord_name, ign, status, created_at)
            VALUES (?, 1002, 'User2', 'Hero2', 'LATE', '2026-10-30 20:56:00')
        """, (ev_id,))

    await view.events_callback(interaction)
    call_kwargs2 = interaction.edit_original_response.call_args[1]
    embed2 = call_kwargs2["embed"]
    assert len(embed2.fields) == 1
    assert "GL Match 1" in embed2.fields[0].name
    assert "Members Logged**: `2`" in embed2.fields[0].value


# ==============================================================================
# 4. B09-F16: CONFIG IMPORT & PERSISTENT VIEWS RESOLUTION
# ==============================================================================

@pytest.mark.anyio
async def test_ticket_onboarding_config_and_view_definitions():
    """B09-F16: Config is imported and CreateTicketView/TicketFormLauncher instantiate cleanly."""
    import cogs.ticket_onboarding as tob

    # Ensure config module is bound
    assert hasattr(tob, "config")
    assert getattr(tob.config, "OFFICER_ROLE_ID", None) is not None

    # Test persistent view instantiation
    v1 = CreateTicketView()
    v2 = TicketFormLauncher()
    assert v1.timeout is None
    assert v2.timeout is None

    # Test explicit profile_id binding preservation
    v1_bound = CreateTicketView(profile_id=42)
    assert v1_bound.profile_id == 42
    v2_bound = TicketFormLauncher(profile_id=42)
    assert v2_bound.profile_id == 42


# ==============================================================================
# 5. B09-F17: EXPLICIT PANEL ROUTING
# ==============================================================================

@pytest.mark.anyio
async def test_spawn_panel_routes_correctly():
    """B09-F17: /admin panel routes self_service, hr_desk, and loa_desk to specific handlers without generic fallback."""
    bot = MagicMock()
    cog = TicketOnboarding(bot=bot)

    interaction = MagicMock()
    interaction.guild.id = ALLOWED_GUILD_ID
    interaction.user.guild_permissions.administrator = True
    interaction.user.roles = []
    interaction.guild.get_role.return_value = None
    interaction.response.send_message = AsyncMock()
    channel = MagicMock()
    interaction.channel = channel
    channel.mention = "#test-channel"

    # 1. Self Service routing
    profile_cog = MagicMock()
    profile_cog.repost_self_service_desk = AsyncMock()
    bot.get_cog.side_effect = lambda name: profile_cog if name == "ProfileCog" else None

    choice_self = MagicMock()
    choice_self.value = "self_service"
    await cog.spawn_panel.callback(cog, interaction, panel_type=choice_self)
    profile_cog.repost_self_service_desk.assert_awaited_once_with(channel)
    assert "Character Self-Service Desk" in interaction.response.send_message.call_args[0][0]

    # 2. HR Desk routing
    loa_cog = MagicMock()
    loa_cog.repost_loa_desk = AsyncMock()
    bot.get_cog.side_effect = lambda name: loa_cog if name == "LOADeskCog" else None

    choice_hr = MagicMock()
    choice_hr.value = "hr_desk"
    await cog.spawn_panel.callback(cog, interaction, panel_type=choice_hr)
    loa_cog.repost_loa_desk.assert_awaited_once_with(channel, panel_type="hr_desk")
    assert "Human Resources Desk" in interaction.response.send_message.call_args[0][0]

    # 3. LOA Desk routing
    choice_loa = MagicMock()
    choice_loa.value = "loa_desk"
    await cog.spawn_panel.callback(cog, interaction, panel_type=choice_loa)
    loa_cog.repost_loa_desk.assert_awaited_with(channel, panel_type="loa_desk")
    assert "Leave of Absence" in interaction.response.send_message.call_args[0][0]

    # 4. Missing responsible cog fails closed with actionable message
    bot.get_cog.side_effect = lambda name: None
    await cog.spawn_panel.callback(cog, interaction, panel_type=choice_self)
    assert "ProfileCog is not loaded" in interaction.response.send_message.call_args[0][0]


# ==============================================================================
# 6. B09-F18: SELECT MENU PAGINATION & DISCORD 25-OPTION LIMIT
# ==============================================================================

@pytest.mark.anyio
async def test_select_menu_boundaries_and_pagination():
    """B09-F18: SendPanelSelectView handles 0, 1, 25, 26, 50, and 51 profiles obeying <= 25 select limit."""
    # Boundary 0: Empty list
    v0 = SendPanelSelectView(profiles_list=[])
    assert len(v0.children) == 1
    select0 = v0.children[0]
    assert isinstance(select0, discord.ui.Select)
    assert select0.disabled is True
    assert len(select0.options) == 1

    # Boundary 1: Single profile
    p1 = [{"id": 1, "name": "Profile 1", "is_active": True}]
    v1 = SendPanelSelectView(profiles_list=p1)
    select1 = [c for c in v1.children if isinstance(c, discord.ui.Select)][0]
    assert len(select1.options) == 1
    assert len([c for c in v1.children if isinstance(c, discord.ui.Button)]) == 1

    # Boundary 25: Exactly 25 profiles (1 full page)
    p25 = [{"id": i, "name": f"Profile {i}", "is_active": (i == 1)} for i in range(1, 26)]
    v25 = SendPanelSelectView(profiles_list=p25)
    select25 = [c for c in v25.children if isinstance(c, discord.ui.Select)][0]
    assert len(select25.options) == 25
    assert len([c for c in v25.children if isinstance(c, discord.ui.Button)]) == 1

    # Boundary 26: 26 profiles (page 1: 25, page 2: 1)
    p26 = [{"id": i, "name": f"Profile {i}", "is_active": (i == 1)} for i in range(1, 27)]
    v26 = SendPanelSelectView(profiles_list=p26)
    select26 = [c for c in v26.children if isinstance(c, discord.ui.Select)][0]
    assert len(select26.options) == 25
    buttons26 = [c for c in v26.children if isinstance(c, discord.ui.Button)]
    assert len(buttons26) == 4
    prev_btn = [b for b in buttons26 if "Previous" in b.label][0]
    next_btn = [b for b in buttons26 if "Next" in b.label][0]
    assert prev_btn.disabled is True
    assert next_btn.disabled is False

    # Boundary 50: Exactly 2 pages of 25
    p50 = [{"id": i, "name": f"Profile {i}", "is_active": (i == 1)} for i in range(1, 51)]
    v50 = SendPanelSelectView(profiles_list=p50)
    select50 = [c for c in v50.children if isinstance(c, discord.ui.Select)][0]
    assert len(select50.options) == 25

    # Boundary 51: 3 pages (25, 25, 1)
    p51 = [{"id": i, "name": f"Profile {i}", "is_active": (i == 1)} for i in range(1, 52)]
    v51 = SendPanelSelectView(profiles_list=p51)
    select51 = [c for c in v51.children if isinstance(c, discord.ui.Select)][0]
    assert len(select51.options) == 25


@pytest.mark.anyio
async def test_select_menu_preserves_selected_id_across_pages():
    """B09-F18: Selected profile ID is preserved across page flips and validated against database."""
    # Create 30 profiles in database with unique names
    for i in range(1, 31):
        database.create_game_profile(
            name=f"GameP_{i}",
            panel_title=f"Panel {i}",
            instructions="Test",
            sheet_tab_name=f"Tab {i}"
        )
    profiles = database.get_all_game_profiles()

    view = SendPanelSelectView(profiles_list=profiles)
    interaction = MagicMock(spec=discord.Interaction)
    guild = MagicMock()
    guild.id = ALLOWED_GUILD_ID
    interaction.guild = guild
    user = MagicMock()
    user.guild_permissions.administrator = True
    user.roles = []
    interaction.user = user
    guild.get_role.return_value = None
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()

    # Select profile on page 0
    selected_target = profiles[4]["id"]
    interaction.data = {"values": [str(selected_target)]}
    await view.on_select_change(interaction)
    assert view.selected_profile_id == selected_target

    # Navigate to page 1
    await view.on_next_page(interaction)
    assert view.page == 1
    # Profile ID is preserved
    assert view.selected_profile_id == selected_target

    # Navigate back to page 0
    await view.on_prev_page(interaction)
    assert view.page == 0
    assert view.selected_profile_id == selected_target

    # Selecting invalid/deleted profile fails safely
    interaction.data = {"values": ["99999"]}
    await view.on_select_change(interaction)
    assert "Selected game profile is invalid" in interaction.response.send_message.call_args[0][0]
    # Selected profile unchanged
    assert view.selected_profile_id == selected_target
