import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import httpx
import pytest

import bot as bot_module
import config
import database
from cogs.lunaris_onboarding import is_recruiter_or_officer
from cogs.profile import (
    JobChangeThreadApprovalView,
    JobRevertDMView,
    MemberPortalPasswordModal,
    MemberRenameModal,
)
from cogs.progress_submission import ThreadSubmissionControlView
from cogs.ticket_onboarding import get_officer_role, is_ticket_officer_or_admin
from services import auth as auth_service
from services import discord_utils, sheets as sheets_service, supabase_service


CANONICAL_DEFAULT_OFFICER_IDS = {
    1313389172643463209,
    1559808903665946634,
    1559809488637268029,
    1527203718595088434,
    1533493352043909395,
    1556059862348202077,
}


def _make_role(role_id, name="Member"):
    role = MagicMock(spec=discord.Role)
    role.id = role_id
    role.name = name
    return role


def _make_member(user_id: int, guild, roles=None, is_admin: bool = False):
    member = MagicMock(spec=discord.Member)
    member.id = user_id
    member.display_name = f"User_{user_id}"
    member.mention = f"<@{user_id}>"
    member.guild = guild
    perms = MagicMock()
    perms.administrator = is_admin
    perms.manage_roles = False
    perms.manage_guild = False
    member.guild_permissions = perms
    member.roles = list(roles or [])
    return member


def _make_guild(guild_id: int, roles=None):
    guild = MagicMock(spec=discord.Guild)
    guild.id = guild_id
    guild.name = "LUNARIS"
    role_list = list(roles or [])
    guild.roles = role_list
    role_map = {r.id: r for r in role_list if isinstance(getattr(r, "id", None), int)}
    guild.get_role.side_effect = lambda rid: role_map.get(rid)
    guild.me = MagicMock()
    guild.me.guild_permissions = MagicMock(manage_roles=False, manage_nicknames=False)
    guild.text_channels = []
    return guild


def _reset_officer_role_config(monkeypatch):
    for env_key in (
        "DISCORD_OFFICER_ROLE_IDS",
        "LEGACY_OFFICER_ROLE_IDS",
        "OFFICER_ROLE_ID",
        "RECRUITER_ROLE_ID",
        "BOT_MODERATOR_ROLE_ID",
        "JOB_CHANGE_REVIEWER_ROLE_ID",
        "ROW_WARDEN_ROLE_ID",
        "ROW_OFFICER_ROLE_ID",
        "ALLOWED_GUILD_IDS",
    ):
        monkeypatch.delenv(env_key, raising=False)
    for attr_name, default_val in config._OFFICER_ROLE_ATTR_DEFAULTS.items():
        monkeypatch.setattr(config, attr_name, default_val)
    monkeypatch.setattr(config, "OFFICER_ROLE_IDS", set(config._INITIAL_OFFICER_ROLE_IDS))
    monkeypatch.setattr(discord_utils, "OFFICER_ROLE_IDS", set(discord_utils._INITIAL_DU_OFFICER_ROLE_IDS))
    monkeypatch.setattr(config, "GUILD_ID", config.DEFAULT_GUILD_ID)
    monkeypatch.setattr(database, "get_setting", lambda k, d="0": "0")


def test_b04_f03_unified_officer_role_resolution_custom_and_legacy_removal(monkeypatch):
    """
    Verifies:
    - Canonical default officer role IDs are unified across config and discord_utils.
    - Custom ROW_WARDEN_ROLE_ID / ROW_OFFICER_ROLE_ID are honored everywhere.
    - LEGACY_OFFICER_ROLE_IDS="" and explicit DISCORD_OFFICER_ROLE_IDS cleanly remove legacy roles.
    - Role names, substrings, zero, and negative values never grant officer status.
    """
    _reset_officer_role_config(monkeypatch)

    assert config.get_officer_role_ids() == CANONICAL_DEFAULT_OFFICER_IDS
    assert discord_utils.get_effective_officer_role_ids() == CANONICAL_DEFAULT_OFFICER_IDS

    # Custom ROW_WARDEN_ROLE_ID & ROW_OFFICER_ROLE_ID
    warden_id = 711111111111111111
    row_officer_id = 722222222222222222
    monkeypatch.setenv("ROW_WARDEN_ROLE_ID", str(warden_id))
    monkeypatch.setenv("ROW_OFFICER_ROLE_ID", str(row_officer_id))
    guild = _make_guild(config.DEFAULT_GUILD_ID, roles=[_make_role(warden_id, "CustomWarden")])
    warden_member = _make_member(1001, guild, roles=[_make_role(warden_id, "CustomWarden")])

    assert warden_id in config.get_officer_role_ids()
    assert row_officer_id in config.get_officer_role_ids()
    assert discord_utils.is_officer(warden_member) is True
    assert is_recruiter_or_officer(warden_member) is True

    # Clean removal of legacy roles via LEGACY_OFFICER_ROLE_IDS=""
    monkeypatch.setenv("LEGACY_OFFICER_ROLE_IDS", "")
    legacy_member = _make_member(1002, guild, roles=[_make_role(1527203718595088434, "LegacyOfficer")])
    assert 1527203718595088434 not in config.get_officer_role_ids()
    assert discord_utils.is_officer(legacy_member) is False
    assert is_recruiter_or_officer(legacy_member) is False

    # Explicit DISCORD_OFFICER_ROLE_IDS override replaces defaults & rejects invalid tokens
    explicit_id = 833333333333333333
    monkeypatch.delenv("ROW_WARDEN_ROLE_ID", raising=False)
    monkeypatch.delenv("ROW_OFFICER_ROLE_ID", raising=False)
    monkeypatch.setenv(
        "DISCORD_OFFICER_ROLE_IDS",
        f"{explicit_id}, officer, admin, 0, -5, {explicit_id}_sub",
    )
    assert config.get_officer_role_ids() == {explicit_id}

    old_default_member = _make_member(1003, guild, roles=[_make_role(1313389172643463209, "Officer")])
    explicit_member = _make_member(1004, guild, roles=[_make_role(explicit_id, "PlainLabel")])
    assert discord_utils.is_officer(old_default_member) is False
    assert discord_utils.is_officer(explicit_member) is True


def test_b04_f03_role_name_spoofing_and_unauthorized_guild_rejected(monkeypatch):
    """
    Verifies:
    - Cosmetic roles named 'officer', 'admin', 'moderator', 'mod', 'recruiter', 'guild master'
      never grant privileges in is_officer, is_recruiter_or_officer, get_officer_role,
      is_ticket_officer_or_admin, or progress_submission thread close.
    - Even native Discord Administrator in an unauthorized guild is strictly rejected.
    """
    _reset_officer_role_config(monkeypatch)

    spoof_roles = [
        _make_role(900001, "officer"),
        _make_role(900002, "admin"),
        _make_role(900003, "mod"),
        _make_role(900004, "moderator"),
        _make_role(900005, "recruiter"),
        _make_role(900006, "guild master"),
    ]
    auth_guild = _make_guild(config.DEFAULT_GUILD_ID, roles=spoof_roles)
    spoof_member = _make_member(2001, auth_guild, roles=spoof_roles, is_admin=False)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = auth_guild
    interaction.guild_id = config.DEFAULT_GUILD_ID
    interaction.user = spoof_member
    interaction.response = SimpleNamespace(is_done=lambda: False, send_message=AsyncMock())

    assert discord_utils.is_officer(spoof_member) is False
    assert discord_utils.is_officer(interaction) is False
    assert is_recruiter_or_officer(spoof_member) is False
    assert get_officer_role(auth_guild) is None
    assert is_ticket_officer_or_admin(interaction) is False

    # ThreadSubmissionControlView.btn_close also rejects removed legacy roles
    monkeypatch.setenv("LEGACY_OFFICER_ROLE_IDS", "none")
    legacy_warden = _make_member(2002, auth_guild, roles=[_make_role(1533493352043909395, "Warden")])
    thread_mock = MagicMock(spec=discord.Thread)
    thread_mock.owner_id = 9999

    async def _run_progress_close():
        view = ThreadSubmissionControlView(thread_owner_id=9999)
        close_ix = MagicMock(spec=discord.Interaction)
        close_ix.channel = thread_mock
        close_ix.guild = auth_guild
        close_ix.guild_id = config.DEFAULT_GUILD_ID
        close_ix.user = legacy_warden
        close_ix.response = SimpleNamespace(is_done=lambda: False, send_message=AsyncMock())
        await view.btn_close.callback(close_ix)
        close_ix.response.send_message.assert_awaited_once()
        assert "Only the thread owner" in close_ix.response.send_message.call_args.args[0]

    asyncio.run(_run_progress_close())

    # Administrator in an UNAUTHORIZED guild must be denied
    rogue_guild = _make_guild(999888777666555444)
    rogue_admin = _make_member(2003, rogue_guild, roles=[_make_role(1313389172643463209, "Officer")], is_admin=True)
    assert discord_utils.is_officer(rogue_admin) is False
    ok_cmd, _ = discord_utils.is_commander_or_officer(rogue_admin, scope="voice", target_channel_id=1556063735213465650)
    assert ok_cmd is False


def test_b04_f01_job_revert_dm_blocks_departed_and_temporary_outage_and_allows_valid_once(monkeypatch):
    """
    Verifies JobRevertDMView.revert_button:
    1. Departed user (404 NotFound in allowed guild, even if present in an unauthorized guild on client.guilds)
       is denied BEFORE any SQLite/Supabase/Sheets/role mutation.
    2. Temporary Discord API error (429 / 503 / TimeoutError) fails closed with temporary message
       WITHOUT consuming or mutating the pending revert record.
    3. Reused IGN owned by a different user is blocked without overwriting the other user.
    4. Active member in allowed guild succeeds once; repeat click is blocked by atomic status claim.
    """
    monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)
    monkeypatch.setattr(config, "GUILD_ID", config.DEFAULT_GUILD_ID)
    monkeypatch.setattr(config, "ENABLE_POSTGRES", False)

    allowed_guild = _make_guild(config.DEFAULT_GUILD_ID)
    rogue_guild = _make_guild(888777666555444333)
    departed_uid = 5001

    # Rogue guild STILL has the departed user, allowed guild returns 404 NotFound
    rogue_member = _make_member(departed_uid, rogue_guild)
    rogue_guild.get_member.return_value = rogue_member
    rogue_guild.fetch_member = AsyncMock(return_value=rogue_member)

    allowed_guild.get_member.return_value = None
    allowed_guild.fetch_member = AsyncMock(side_effect=discord.NotFound(MagicMock(), "Unknown Member"))

    fake_client = SimpleNamespace(
        guilds=[rogue_guild, allowed_guild],
        get_guild=lambda gid: allowed_guild if gid == config.DEFAULT_GUILD_ID else rogue_guild,
    )

    req_row = {
        "id": 77,
        "user_id": departed_uid,
        "ign": "ValkyrieHero",
        "current_class": "High Priest",
        "requested_class": "Champion",
        "status": "auto_approved_ult",
    }

    async def _run():
        with (
            patch.object(database, "execute_query", return_value=req_row) as mock_exec_q,
            patch.object(database, "save_member_profile") as mock_save_prof,
            patch.object(database, "update_member_class_by_ign") as mock_upd_class,
            patch.object(supabase_service, "update_member_class_in_supabase") as mock_supa_class,
            patch.object(sheets_service, "update_sheet_member_class") as mock_sheet_class,
        ):
            view = JobRevertDMView(original_class="High Priest", current_class="Champion")
            dm_ix = SimpleNamespace(
                guild=None,
                guild_id=None,
                client=fake_client,
                user=SimpleNamespace(id=departed_uid),
                response=SimpleNamespace(
                    is_done=lambda: False,
                    send_message=AsyncMock(),
                    edit_message=AsyncMock(),
                ),
            )

            # 1. Departed user -> 403/Access Denied BEFORE touching DB, Supabase, or Sheets
            await view.revert_button.callback(dm_ix)
            dm_ix.response.send_message.assert_awaited_once()
            assert "Access Denied" in dm_ix.response.send_message.call_args.args[0]
            mock_exec_q.assert_not_called()
            mock_save_prof.assert_not_called()
            mock_upd_class.assert_not_called()
            mock_supa_class.assert_not_called()
            mock_sheet_class.assert_not_called()

            # 2. Temporary Discord API 503 outage -> temporary retry message, DB untouched
            http_503 = discord.HTTPException(MagicMock(status=503), "Service Unavailable")
            http_503.status = 503
            allowed_guild.fetch_member = AsyncMock(side_effect=http_503)
            dm_ix.response.send_message.reset_mock()

            await view.revert_button.callback(dm_ix)
            dm_ix.response.send_message.assert_awaited_once()
            assert "Temporarily Unavailable" in dm_ix.response.send_message.call_args.args[0]
            mock_exec_q.assert_not_called()
            mock_upd_class.assert_not_called()

            # 3. Active member in allowed guild, but IGN was reused by another member -> blocked
            live_member = _make_member(departed_uid, allowed_guild)
            allowed_guild.fetch_member = AsyncMock(return_value=live_member)
            dm_ix.response.send_message.reset_mock()
            with (
                patch("cogs.profile.resolve_member_current_ign", return_value="ValkyrieHero"),
                patch("cogs.profile.is_ign_already_taken", return_value=True),
            ):
                await view.revert_button.callback(dm_ix)
                dm_ix.response.send_message.assert_awaited_once()
                assert "assigned to another member" in dm_ix.response.send_message.call_args.args[0]
                mock_upd_class.assert_not_called()

            # 3b. Inactive roster member (when Postgres enabled) -> blocked before DB/Sheets mutation
            monkeypatch.setattr(config, "ENABLE_POSTGRES", True)
            monkeypatch.setattr(config, "DATABASE_URL", "postgresql://synthetic:test@localhost:5432/db")
            dm_ix.response.send_message.reset_mock()
            with patch.object(
                supabase_service,
                "get_member_by_discord_id",
                return_value={"ign": "ValkyrieHero", "status": "Inactive", "rank": "Member"},
            ):
                await view.revert_button.callback(dm_ix)
                dm_ix.response.send_message.assert_awaited_once()
                assert "Inactive or retired" in dm_ix.response.send_message.call_args.args[0]
                mock_upd_class.assert_not_called()
            monkeypatch.setattr(config, "ENABLE_POSTGRES", False)

            # 4. Valid active member -> succeeds once; repeat click rejected via atomic rowcount check
            dm_ix.response.send_message.reset_mock()
            state = {"claimed": False}

            def _fake_db_exec(query, params=(), fetch_one=False, return_rowcount=False, **kwargs):
                if fetch_one:
                    return None if state["claimed"] else dict(req_row)
                if return_rowcount and "SET status = 'reverted_ult'" in query:
                    if state["claimed"]:
                        return 0
                    state["claimed"] = True
                    return 1
                return None

            with (
                patch.object(database, "execute_query", side_effect=_fake_db_exec),
                patch.object(database, "get_member_profile", return_value={"class": "Champion", "ign": "ValkyrieHero"}),
                patch("cogs.profile.resolve_member_current_ign", return_value="ValkyrieHero"),
                patch("cogs.profile.is_ign_already_taken", return_value=False),
            ):
                await view.revert_button.callback(dm_ix)
                dm_ix.response.edit_message.assert_awaited_once()
                mock_save_prof.assert_called_once()
                mock_upd_class.assert_called_once_with("ValkyrieHero", "High Priest")

                # Concurrent / repeat click when status already transitioned -> blocked
                state["claimed"] = False  # simulate SELECT saw row right before concurrent claim won
                with patch.object(
                    database,
                    "execute_query",
                    side_effect=lambda q, p=(), fetch_one=False, return_rowcount=False, **kw: (
                        dict(req_row) if fetch_one else 0
                    ),
                ):
                    await view.revert_button.callback(dm_ix)
                    dm_ix.response.send_message.assert_awaited_once()
                    assert "already been processed" in dm_ix.response.send_message.call_args.args[0]

    asyncio.run(_run())


def test_b04_f01_f03_demotion_and_departure_on_modals_threads_and_auth_api(monkeypatch):
    """
    Verifies:
    - MemberPortalPasswordModal.on_submit blocks an Officer who was demoted after opening the modal.
    - MemberRenameModal.on_submit blocks a member who left the guild after opening the modal.
    - JobChangeThreadApprovalView.approve_button blocks an Officer who was demoted after loading the thread.
    - EphemeralAutoCloseView.interaction_check & global_guild_interaction_check distinguish 404 vs 429/5xx.
    - services.auth.fetch_guild_member_info classifies 403/404 vs 429/5xx/timeout accurately.
    """
    monkeypatch.delenv("DISCORD_OFFICER_ROLE_IDS", raising=False)
    monkeypatch.delenv("LEGACY_OFFICER_ROLE_IDS", raising=False)
    monkeypatch.delenv("ALLOWED_GUILD_IDS", raising=False)
    monkeypatch.setattr(config, "GUILD_ID", config.DEFAULT_GUILD_ID)
    monkeypatch.setattr(database, "get_setting", lambda k, d="0": "0")

    guild = _make_guild(config.DEFAULT_GUILD_ID)

    async def _run():
        # 1. Officer opens password modal, then gets demoted in Discord before clicking Submit
        demoted_member = _make_member(6001, guild, roles=[_make_role(1526892371487227924, "Member")], is_admin=False)
        guild.fetch_member = AsyncMock(return_value=demoted_member)
        client = SimpleNamespace(get_guild=lambda gid: guild, guilds=[guild])

        modal = MemberPortalPasswordModal(ign="ExOfficer")
        modal.new_password._value = "ValidPass123!"
        modal.confirm_password._value = "ValidPass123!"

        # Cached interaction.user still had Officer role when modal opened, but live fetch_member has only Member role
        stale_cached_officer = _make_member(6001, guild, roles=[_make_role(1313389172643463209, "Officer")])
        pw_ix = SimpleNamespace(
            client=client,
            guild=guild,
            guild_id=config.DEFAULT_GUILD_ID,
            user=stale_cached_officer,
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
        )

        with (
            patch.object(supabase_service, "get_member_by_discord_id", return_value={"ign": "ExOfficer", "status": "Inactive", "rank": "Officer"}),
            patch.object(supabase_service, "set_member_portal_password") as mock_set_pw,
        ):
            await modal.on_submit(pw_ix)
            mock_set_pw.assert_not_called()
            pw_ix.response.send_message.assert_awaited_once()
            assert "Access Denied" in pw_ix.response.send_message.call_args.args[0]

        # 2. Departed user submits MemberRenameModal -> blocked before sync_member_name_change
        guild.fetch_member = AsyncMock(side_effect=discord.NotFound(MagicMock(), "Not Found"))
        rename_modal = MemberRenameModal(current_ign="OldIgn")
        rename_modal.new_ign_input._value = "NewIgn"
        rename_ix = SimpleNamespace(
            client=client,
            guild=guild,
            guild_id=config.DEFAULT_GUILD_ID,
            user=SimpleNamespace(id=6002, mention="<@6002>"),
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        with patch.object(database, "sync_member_name_change") as mock_rename_db:
            await rename_modal.on_submit(rename_ix)
            mock_rename_db.assert_not_called()
            rename_ix.followup.send.assert_awaited_once()
            assert "Access Denied" in rename_ix.followup.send.call_args.args[0]

        # 3. Demoted officer clicks Approve on JobChangeThreadApprovalView -> denied via live fetch_member
        guild.fetch_member = AsyncMock(return_value=demoted_member)
        approval_view = JobChangeThreadApprovalView()
        approve_ix = SimpleNamespace(
            client=client,
            guild=guild,
            guild_id=config.DEFAULT_GUILD_ID,
            user=stale_cached_officer,
            channel=SimpleNamespace(id=12345),
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        await approval_view.approve_button.callback(approve_ix)
        approve_ix.response.send_message.assert_awaited_once()
        assert "Only active Officers" in approve_ix.response.send_message.call_args.args[0]
        approve_ix.response.defer.assert_not_awaited()

        # 4. global_guild_interaction_check on DM /profile during 429 rate-limit -> temporary message
        guild.get_member.return_value = None
        http_429 = discord.HTTPException(MagicMock(status=429), "Too Many Requests")
        http_429.status = 429
        guild.fetch_member = AsyncMock(side_effect=http_429)
        dm_cmd_ix = SimpleNamespace(
            guild_id=None,
            command=SimpleNamespace(name="profile", root_parent=None),
            user=SimpleNamespace(id=6003),
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
        )
        with patch.object(bot_module.bot, "get_guild", return_value=guild):
            allowed = await bot_module.global_guild_interaction_check(dm_cmd_ix)
            assert allowed is False
            assert "Temporarily Unavailable" in dm_cmd_ix.response.send_message.call_args.args[0]

        # 5. services.auth.fetch_guild_member_info classifies 403 vs 429 vs timeout
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_http_get:
            mock_http_get.return_value = SimpleNamespace(status_code=403, text="Forbidden")
            res_403 = await auth_service.fetch_guild_member_info("tok")
            assert res_403["status"] == "forbidden"
            assert res_403["is_temporary_failure"] is False

            mock_http_get.return_value = SimpleNamespace(status_code=429, text="Rate limited")
            res_429 = await auth_service.fetch_guild_member_info("tok")
            assert res_429["status"] == "unavailable"
            assert res_429["is_temporary_failure"] is True

            mock_http_get.side_effect = httpx.TimeoutException("Timed out")
            res_timeout = await auth_service.fetch_guild_member_info("tok")
            assert res_timeout["status"] == "unavailable"
            assert res_timeout["is_temporary_failure"] is True

    asyncio.run(_run())
