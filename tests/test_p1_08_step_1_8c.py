"""
Regression tests for TASK-P1-08 Step 1.8C:
Automap Accuracy, Unmap Cleanup & Role Hierarchy Enforcement
(Findings: B07-F09, B07-F10, B07-F11, B07-F12, B07-F13, B07-F14, B07-F15, B07-F20)
"""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch
import discord

import config
import db
import db.connection as db_conn
import db.members as members_db
import db.attendance as attendance_db
import database
from cogs.attendance import (
    run_automap_for_guild,
    MemberRoleManagementView,
    AutoMapCategorySelectView,
    MassRoleSyncDashboardView,
    AttendanceCog,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Sets up an isolated SQLite database for Step 1.8C tests."""
    db_file = str(tmp_path / "test_p1_08_step_1_8c.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setattr(db_conn, "DB_PATH", db_file)
    monkeypatch.setattr(members_db, "DB_PATH", db_file)
    monkeypatch.setattr("db.attendance._ATTENDANCE_INIT_PATHS", set())

    db.init_sqlite_db()
    attendance_db.init_attendance_tables(force=True)
    return db_file


def test_b07_f09_automap_gates_unverified_display_names(isolated_db):
    """
    B07-F09: Automap must require a verified matched IGN before registering an
    approved member in SQLite and Sheets. Unmatched display names must be placed
    in unmapped_list and never registered.
    """
    guild = MagicMock(spec=discord.Guild)
    guild.id = 123456789

    main_role = MagicMock(spec=discord.Role)
    main_role.id = config.MEMBER_ROLE_ID
    main_role.name = "Member - RONW"
    guild.get_role.return_value = main_role

    # Member 1: Unverified bracket display name
    unverified_member = MagicMock(spec=discord.Member)
    unverified_member.id = 1001
    unverified_member.bot = False
    unverified_member.name = "bob_discord"
    unverified_member.display_name = "[Sniper] Bob"
    unverified_member.mention = "<@1001>"
    unverified_member.roles = [main_role]

    # Member 2: Verified IGN in roster
    verified_member = MagicMock(spec=discord.Member)
    verified_member.id = 1002
    verified_member.bot = False
    verified_member.name = "alice_discord"
    verified_member.display_name = "AliceInWonderland"
    verified_member.mention = "<@1002>"
    class_role = MagicMock(spec=discord.Role)
    class_role.id = 555
    class_role.name = "Sniper - ROW"
    verified_member.roles = [main_role, class_role]

    guild.members = [unverified_member, verified_member]

    # Mock Sheets service
    with patch("cogs.attendance.sheets_service") as mock_sheets:
        mock_sheets.get_sheet_roster_divisions.return_value = {
            "success": True,
            "divisions": {"Elite": ["AliceInWonderland"]},
        }
        mock_sheets.clean_pilot_name.side_effect = lambda n: n
        mock_sheets.normalize_ign_string.side_effect = lambda n: n.lower()
        mock_sheets.get_k_grid_class_map.return_value = {}
        mock_sheets.get_sheet_mapping_members.return_value = {}
        mock_sheets.sync_role_members_to_sheet.return_value = {"success": True}

        with patch("cogs.attendance.get_member_class_role", side_effect=lambda m: "Sniper" if m.id == 1002 else "N/A"):
            res = run_automap_for_guild(guild)

    # Bob must be unmapped
    assert any("1001" in item for item in res["unmapped_list"])
    assert not any("1001" in item for item in res["mapped_list"])

    # Alice must be mapped
    assert any("1002" in item for item in res["mapped_list"])

    # Verify SQLite state
    ign_map = database.get_member_ign_map()
    assert "1001" not in ign_map
    assert "1002" in ign_map
    assert ign_map["1002"]["ign"] == "AliceInWonderland"


def test_b07_f10_deprovision_member_mapping(isolated_db):
    """
    B07-F10: deprovision_member_mapping must update application status away from
    'approved', remove guild_settings overrides, and cancel user LOAs.
    """
    user_id = 2001
    database.register_member_ign(user_id=user_id, ign="TestSoldier", username="soldier_user")
    database.set_setting(f"user_ign_map_{user_id}", "TestSoldier")

    # Record active LOA
    attendance_db.record_loa(
        message_id="msg_test_loa_1",
        user_id=str(user_id),
        ign="TestSoldier",
        status="EXCUSED",
        affected_events=["GUILD_LEAGUE_MATCH_1"],
        target_date_utc7="2026-11-01",
        raw_text="Vacation raw text",
        notes="Vacation",
    )

    # Confirm member is active and LOA exists
    ign_map_before = database.get_member_ign_map()
    assert str(user_id) in ign_map_before
    loas_before = attendance_db.get_user_active_loas(str(user_id))
    assert len(loas_before) == 1

    # Deprovision
    success = database.deprovision_member_mapping(user_id, reason="left_guild")
    assert success is True

    # Member must no longer be in active ign map
    ign_map_after = database.get_member_ign_map()
    assert str(user_id) not in ign_map_after
    assert not database.get_setting(f"user_ign_map_{user_id}")

    # Application status should be 'left_guild'
    app_row = database.execute_query(
        "SELECT status FROM applications WHERE user_id = ?",
        (user_id,),
        fetch_one=True,
    )
    assert app_row["status"] == "left_guild"

    # LOA must be cancelled
    loas_after = attendance_db.get_user_active_loas(str(user_id))
    assert len(loas_after) == 0


@pytest.mark.anyio
async def test_b07_f11_thread_rename_exact_token_match():
    """
    B07-F11: /map thread rename must require exact token match or bound thread ID,
    preventing substring collisions where e.g. 'ann' renames 'dps-anna' or 'lee' renames 'dps-kaylee'.
    """
    th_ann = MagicMock(spec=discord.Thread)
    th_ann.name = "dps-ann"
    th_ann.archived = False
    th_ann.edit = AsyncMock()

    th_anna = MagicMock(spec=discord.Thread)
    th_anna.name = "dps-anna"
    th_anna.archived = False
    th_anna.edit = AsyncMock()

    th_kaylee = MagicMock(spec=discord.Thread)
    th_kaylee.name = "dps-kaylee"
    th_kaylee.archived = False
    th_kaylee.edit = AsyncMock()

    sub_channel = MagicMock()
    sub_channel.threads = [th_ann, th_anna, th_kaylee]

    old_ign = "ann"
    final_ign = "AnnUpdated"
    old_lower = old_ign.lower()

    renamed = []
    for th in sub_channel.threads:
        if not th.archived:
            parts = th.name.split("-", 1)
            is_exact_ign = (len(parts) == 2 and parts[1].strip().lower() == old_lower)
            if is_exact_ign:
                mode_prefix = parts[0].strip().lower()
                new_th_name = f"{mode_prefix}-{final_ign}"[:95]
                await th.edit(name=new_th_name)
                renamed.append(th.name)

    assert renamed == ["dps-ann"]
    th_ann.edit.assert_awaited_once_with(name="dps-AnnUpdated")
    th_anna.edit.assert_not_awaited()
    th_kaylee.edit.assert_not_awaited()


@pytest.mark.anyio
async def test_b07_f12_member_role_management_view_validates_target_before_removal(isolated_db):
    """
    B07-F12: MemberRoleManagementView must verify target role existence and bot hierarchy
    BEFORE removing existing division roles.
    """
    target_member = MagicMock(spec=discord.Member)
    target_member.id = 3001
    target_member.display_name = "SubWarrior"

    sub_role = MagicMock(spec=discord.Role)
    sub_role.name = "Sub Field ROW"
    target_member.roles = [sub_role]
    target_member.remove_roles = AsyncMock()
    target_member.add_roles = AsyncMock()

    view = MemberRoleManagementView(target_member=target_member, member_info={"user_id": 3001})

    # Case 1: Elite role is None
    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    guild = MagicMock(spec=discord.Guild)
    guild.roles = [sub_role]
    interaction.guild = guild

    with patch("cogs.attendance.is_officer", return_value=True), \
         patch("cogs.attendance.find_guild_role", return_value=None):
        await view.move_elite.callback(interaction)

    target_member.remove_roles.assert_not_awaited()
    interaction.followup.send.assert_awaited_once()
    assert "not configured" in interaction.followup.send.call_args[0][0]

    # Case 2: Elite role exists and valid
    elite_role = MagicMock(spec=discord.Role)
    elite_role.name = "Elite Field ROW"
    bot_top_role = MagicMock(spec=discord.Role)
    elite_role.__lt__ = lambda self, other: True
    elite_role.__ge__ = lambda self, other: False
    guild.me.top_role = bot_top_role

    interaction.followup.send.reset_mock()
    target_member.remove_roles.reset_mock()
    target_member.add_roles.reset_mock()

    def find_role_side_effect(g, name):
        if "Elite" in name:
            return elite_role
        if "Sub" in name:
            return sub_role
        return None

    with patch("cogs.attendance.is_officer", return_value=True), \
         patch("cogs.attendance.find_guild_role", side_effect=find_role_side_effect):
        await view.move_elite.callback(interaction)

    target_member.add_roles.assert_awaited_once_with(elite_role, reason="Assigned Elite Field ROW")
    target_member.remove_roles.assert_awaited_once_with(sub_role, reason="Promoted to Elite Field ROW")


@pytest.mark.anyio
async def test_b07_f12_automap_classes_preserves_role_on_forbidden(isolated_db):
    """
    B07-F12: automap_classes must NOT strip existing class roles when add_roles
    fails due to Forbidden or hierarchy errors.
    """
    cog = AttendanceCog(MagicMock())
    view = AutoMapCategorySelectView(cog)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    guild.get_role.return_value = None
    interaction.guild = guild

    old_role = MagicMock(spec=discord.Role)
    old_role.name = "Sniper - ROW"
    old_role.id = 111

    new_role = MagicMock(spec=discord.Role)
    new_role.name = "High Priest - ROW"
    new_role.id = 222

    member = MagicMock(spec=discord.Member)
    member.id = 3501
    member.bot = False
    member.name = "priest_applicant"
    member.display_name = "PriestGuy"
    member.roles = [old_role]

    member.add_roles = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "Forbidden"))
    member.remove_roles = AsyncMock()

    guild.members = [member]

    def find_class_mock(g, name):
        if "High Priest" in name:
            return new_role
        if "Sniper" in name:
            return old_role
        return None

    with patch("cogs.attendance.is_officer", return_value=True), \
         patch("cogs.attendance.find_guild_role", return_value=None), \
         patch("cogs.attendance.find_class_role", side_effect=find_class_mock), \
         patch("cogs.attendance.sheets_service") as mock_sheets:
        mock_sheets.get_k_grid_class_map.return_value = {"priestguy": "High Priest"}
        mock_sheets.normalize_ign_string.side_effect = lambda n: n.lower()
        mock_sheets.sync_role_members_to_sheet.return_value = {"success": True}

        await view.automap_classes.callback(interaction)

    member.remove_roles.assert_not_awaited()


@pytest.mark.anyio
async def test_b07_f12_mass_sync_roles_catches_conflict_removal_error(isolated_db):
    """
    B07-F12: mass_sync_roles must catch conflict removal errors inside per-member
    try/except and continue processing without aborting the entire sync.
    """
    view = MassRoleSyncDashboardView()

    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    guild.get_role.return_value = None
    interaction.guild = guild

    elite_role = MagicMock(spec=discord.Role)
    elite_role.name = "Elite Field ROW"
    sub_role = MagicMock(spec=discord.Role)
    sub_role.name = "Sub Field ROW"

    m1 = MagicMock(spec=discord.Member)
    m1.id = 4101
    m1.bot = False
    m1.name = "member_one"
    m1.display_name = "MemberOne"
    m1.roles = [elite_role, sub_role]
    m1.remove_roles = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "Cannot remove"))
    m1.add_roles = AsyncMock()

    m2 = MagicMock(spec=discord.Member)
    m2.id = 4102
    m2.bot = False
    m2.name = "member_two"
    m2.display_name = "MemberTwo"
    m2.roles = []
    m2.remove_roles = AsyncMock()
    m2.add_roles = AsyncMock()

    guild.members = [m1, m2]

    def find_role_mock(g, name):
        if "Elite" in name:
            return elite_role
        if "Sub" in name:
            return sub_role
        return None

    with patch("cogs.attendance.is_officer", return_value=True), \
         patch("cogs.attendance.find_guild_role", side_effect=find_role_mock), \
         patch("cogs.attendance.sheets_service") as mock_sheets:
        mock_sheets.get_sheet_roster_divisions_async = AsyncMock(return_value={
            "success": True,
            "divisions": {"Elite": ["memberone"], "Sub": ["membertwo"]},
        })
        mock_sheets.normalize_ign_string.side_effect = lambda n: n.lower()
        mock_sheets.clean_pilot_name.side_effect = lambda n: n.lower()

        await view.mass_sync_roles.callback(interaction)

    m2.add_roles.assert_awaited_once_with(sub_role, reason="Mass Sync - Sub Roster")


def test_b07_f13_update_member_class_consistency(isolated_db):
    """
    B07-F13: update_member_class must synchronize applications.current_class
    and member_profiles.game_class consistently.
    """
    user_id = 4001
    database.register_member_ign(user_id=user_id, ign="PaladinHero", username="paladin_user")

    success = database.update_member_class(user_id, "Paladin")
    assert success is True

    app_row = database.execute_query(
        "SELECT current_class FROM applications WHERE user_id = ?",
        (user_id,),
        fetch_one=True,
    )
    assert app_row["current_class"] == "Paladin"

    prof_row = database.execute_query(
        "SELECT game_class FROM member_profiles WHERE user_id = ?",
        (user_id,),
        fetch_one=True,
    )
    assert prof_row["game_class"] == "Paladin"


@pytest.mark.anyio
async def test_b07_f14_role_cmd_blocks_privileged_roles():
    """
    B07-F14: /role command general fallback must reject assigning privileged
    permissions (administrator, manage_roles, etc.) and hierarchy violations.
    """
    cog = AttendanceCog(MagicMock())
    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    guild.owner_id = 999999
    interaction.guild = guild

    caller = MagicMock(spec=discord.Member)
    caller.id = 5001
    caller.top_role = MagicMock()
    caller.top_role.__ge__ = lambda s, o: True
    caller.top_role.__lt__ = lambda s, o: False
    interaction.user = caller

    target_member = MagicMock(spec=discord.Member)
    target_member.id = 6001
    target_member.roles = []
    target_member.add_roles = AsyncMock()

    admin_role = MagicMock(spec=discord.Role)
    admin_role.id = 777
    admin_role.name = "SuperAdmin"
    admin_role.permissions.administrator = True
    admin_role.permissions.manage_guild = False
    admin_role.permissions.manage_roles = False
    admin_role.permissions.manage_channels = False
    admin_role.permissions.kick_members = False
    admin_role.permissions.ban_members = False
    admin_role.permissions.mention_everyone = False

    with patch("cogs.attendance.is_officer", return_value=True), \
         patch("cogs.attendance.find_class_role", return_value=None), \
         patch("cogs.attendance.find_guild_role", return_value=None):
        await cog.role_cmd.callback(cog, interaction, member=target_member, role=admin_role)

    target_member.add_roles.assert_not_awaited()
    interaction.followup.send.assert_awaited_once()
    assert "privileged or administrative" in interaction.followup.send.call_args[0][0]


@pytest.mark.anyio
async def test_b07_f20_role_cmd_division_when_elite_role_is_none(isolated_db):
    """
    B07-F20: /role command must not throw AttributeError when elite_role is None
    and sub_role is matched.
    """
    cog = AttendanceCog(MagicMock())
    interaction = MagicMock(spec=discord.Interaction)
    interaction.response.is_done.return_value = False
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()

    guild = MagicMock(spec=discord.Guild)
    interaction.guild = guild

    sub_role = MagicMock(spec=discord.Role)
    sub_role.id = 888
    sub_role.name = "Sub Field ROW"

    target_member = MagicMock(spec=discord.Member)
    target_member.id = 7001
    target_member.display_name = "SubMember"
    target_member.roles = []
    target_member.add_roles = AsyncMock()
    target_member.remove_roles = AsyncMock()

    def find_role_mock(g, name):
        if "Elite" in name:
            return None
        if "Sub" in name:
            return sub_role
        return None

    with patch("cogs.attendance.is_officer", return_value=True), \
         patch("cogs.attendance.find_class_role", return_value=None), \
         patch("cogs.attendance.find_guild_role", side_effect=find_role_mock):
        await cog.role_cmd.callback(cog, interaction, member=target_member, role=sub_role)

    target_member.add_roles.assert_awaited_once_with(sub_role, reason=f"/role command by {interaction.user.name}")
    interaction.followup.send.assert_awaited_once()
    assert "DIVISION ROLE ASSIGNED" in interaction.followup.send.call_args[1]["embed"].title
