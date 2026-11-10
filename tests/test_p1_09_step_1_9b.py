"""
Unit tests for TASK-P1-09 Step 1.9B:
- B08-F07: MemberPortalPasswordModal strips whitespace and validates length >= 6 and <= 64.
- B08-F08: Portal password setup synchronizes web_accounts.username on conflict and advertises canonical username.
- B08-F21: Legacy button forwarding invokes shared async handler methods rather than calling decorated Button objects.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import discord

import config
import services.supabase_service as sb_service
from cogs.profile import (
    MemberPortalPasswordModal,
    JobChangeThreadApprovalView,
    LegacyJobChangeThreadApprovalView,
    MemberPortalDeskView,
    LegacyMemberPortalDeskView,
)
from cogs.attendance import MassRoleSyncDashboardView
import cogs.ticket_onboarding as ticket_cog


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---------------------------------------------------------------------------
# B08-F07: MemberPortalPasswordModal whitespace stripping & length validation
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f07_modal_rejects_whitespace_only_password():
    """B08-F07: Modal must reject whitespace-only passwords even if raw string has >= 6 spaces."""
    modal = MemberPortalPasswordModal(ign="TestPlayer")
    modal.new_password._value = "      "  # 6 spaces
    modal.confirm_password._value = "      "

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()

    await modal.on_submit(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "at least 6 characters long" in msg


@pytest.mark.anyio
async def test_b08_f07_modal_rejects_short_stripped_password():
    """B08-F07: Modal must reject passwords that are < 6 characters after stripping."""
    modal = MemberPortalPasswordModal(ign="TestPlayer")
    modal.new_password._value = "  abc  "  # length 7 raw, but 3 after strip
    modal.confirm_password._value = "  abc  "

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()

    await modal.on_submit(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "at least 6 characters long" in msg


@pytest.mark.anyio
async def test_b08_f07_modal_rejects_overlong_password():
    """B08-F07: Modal must reject passwords exceeding 64 characters."""
    modal = MemberPortalPasswordModal(ign="TestPlayer")
    modal.new_password._value = "A" * 65
    modal.confirm_password._value = "A" * 65

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()

    await modal.on_submit(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "cannot exceed 64 characters" in msg


@pytest.mark.anyio
async def test_b08_f07_modal_rejects_mismatched_password():
    """B08-F07: Modal must reject mismatched confirm password."""
    modal = MemberPortalPasswordModal(ign="TestPlayer")
    modal.new_password._value = "SecretPass123"
    modal.confirm_password._value = "SecretPass456"

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.response = AsyncMock()

    await modal.on_submit(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "Passwords do not match" in msg


# ---------------------------------------------------------------------------
# B08-F08: Portal Password Setup & Username Sync
# ---------------------------------------------------------------------------

def test_b08_f08_set_member_portal_password_updates_existing_username():
    """B08-F08: Updating password for existing account synchronizes username to candidate IGN."""
    executed_queries = []

    class FakeCursor:
        def execute(self, sql, params=()):
            executed_queries.append((sql.strip(), params))

        def fetchone(self):
            # First query: SELECT id, username, ign FROM public.web_accounts WHERE discord_id = %s
            if len(executed_queries) == 1:
                return ("uuid-101", "old_username", "OldIgn")
            # Second query: SELECT id FROM public.web_accounts WHERE lower(username) = lower(%s) AND id != %s
            if len(executed_queries) == 2:
                return None  # No conflict with another account
            return None

    class FakeConn:
        def __init__(self):
            self.autocommit = False
            self.commits = 0

        def cursor(self):
            return FakeCursor()

        def commit(self):
            self.commits += 1

        def close(self):
            pass

    fake_conn = FakeConn()
    with patch.object(sb_service, "get_pg_connection", return_value=fake_conn):
        ok = sb_service.set_member_portal_password(
            discord_id="999111222",
            ign="NewHeroIGN",
            password_hash="$2b$10$hashvalue",
        )

    assert ok is True
    assert fake_conn.commits == 1
    # Check UPDATE statement
    update_calls = [q for q, p in executed_queries if q.startswith("UPDATE public.web_accounts")]
    assert len(update_calls) == 1
    # Verify params passed to UPDATE: (clean_hash, clean_ign, target_username, account_id)
    _, update_params = [(q, p) for q, p in executed_queries if q.startswith("UPDATE public.web_accounts")][0]
    assert update_params[1] == "NewHeroIGN"
    assert update_params[2] == "newheroign"
    assert update_params[3] == "uuid-101"


def test_b08_f08_set_member_portal_password_preserves_username_on_conflict():
    """B08-F08: If candidate username is taken by another account, keep existing username safely."""
    executed_queries = []

    class FakeCursor:
        def execute(self, sql, params=()):
            executed_queries.append((sql.strip(), params))

        def fetchone(self):
            if len(executed_queries) == 1:
                return ("uuid-202", "retained_username", "OldIgn")
            if len(executed_queries) == 2:
                return ("uuid-999",)  # Another account already has this username!
            return None

    class FakeConn:
        def __init__(self):
            self.autocommit = False
            self.commits = 0

        def cursor(self):
            return FakeCursor()

        def commit(self):
            self.commits += 1

        def close(self):
            pass

    fake_conn = FakeConn()
    with patch.object(sb_service, "get_pg_connection", return_value=fake_conn):
        ok = sb_service.set_member_portal_password(
            discord_id="888333444",
            ign="TakenIGN",
            password_hash="$2b$10$hashvalue",
        )

    assert ok is True
    _, update_params = [(q, p) for q, p in executed_queries if q.startswith("UPDATE public.web_accounts")][0]
    assert update_params[2] == "retained_username"  # Kept current username safely


@pytest.mark.anyio
async def test_b08_f08_modal_advertises_canonical_stored_username():
    """B08-F08: On success, modal must display the stored canonical username from web_accounts."""
    modal = MemberPortalPasswordModal(ign="RenamedPlayer")
    modal.new_password._value = "ValidSecret123"
    modal.confirm_password._value = "ValidSecret123"

    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.user.id = 555666777
    mock_inter.guild = MagicMock(spec=discord.Guild)
    mock_inter.response = AsyncMock()

    mock_check = MagicMock(ok=True, is_officer=True, guild=mock_inter.guild)

    with patch("cogs.profile.revalidate_guild_member", return_value=mock_check), \
         patch("services.supabase_service.get_member_by_discord_id", return_value={"ign": "RenamedPlayer", "status": "Active"}), \
         patch("services.supabase_service.set_member_portal_password", return_value=True), \
         patch("services.supabase_service.get_web_account_by_discord_id", return_value={"username": "renamed_player_123456", "ign": "RenamedPlayer"}):
        await modal.on_submit(mock_inter)

    mock_inter.response.send_message.assert_awaited_once()
    msg = mock_inter.response.send_message.call_args[0][0]
    assert "• Username: `renamed_player_123456`" in msg


# ---------------------------------------------------------------------------
# B08-F21: Legacy button forwarding delegates to shared async handler methods
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_b08_f21_legacy_job_change_approval_invokes_shared_handlers():
    """B08-F21: LegacyJobChangeThreadApprovalView buttons must call handler methods without TypeError."""
    legacy_view = LegacyJobChangeThreadApprovalView()
    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_button = MagicMock(spec=discord.ui.Button)

    with patch.object(JobChangeThreadApprovalView, "handle_approval", new_callable=AsyncMock) as mock_handle_app, \
         patch.object(JobChangeThreadApprovalView, "handle_closure", new_callable=AsyncMock) as mock_handle_close:
        
        # Calling approve_button must not raise TypeError: 'Button' object is not callable
        await legacy_view.approve_button.callback(mock_inter)
        mock_handle_app.assert_awaited_once_with(mock_inter)

        # Calling close_button must not raise TypeError: 'Button' object is not callable
        await legacy_view.close_button.callback(mock_inter)
        mock_handle_close.assert_awaited_once_with(mock_inter)


@pytest.mark.anyio
async def test_b08_f21_legacy_portal_desk_invokes_shared_handlers():
    """B08-F21: LegacyMemberPortalDeskView buttons must call handler methods without TypeError."""
    legacy_view = LegacyMemberPortalDeskView()
    mock_inter = AsyncMock(spec=discord.Interaction)

    with patch.object(MemberPortalDeskView, "handle_portal_login", new_callable=AsyncMock) as mock_handle_login, \
         patch.object(MemberPortalDeskView, "handle_set_password", new_callable=AsyncMock) as mock_handle_pw:
        
        await legacy_view.portal_login_button.callback(mock_inter)
        mock_handle_login.assert_awaited_once_with(mock_inter)

        await legacy_view.set_password_button.callback(mock_inter)
        mock_handle_pw.assert_awaited_once_with(mock_inter)


@pytest.mark.anyio
async def test_b08_f21_ticket_onboarding_mass_sync_callback_calls_handle_mass_sync():
    """B08-F21: ticket_onboarding mass_sync_callback must call handle_mass_sync without TypeError."""
    mock_inter = AsyncMock(spec=discord.Interaction)
    mock_inter.guild = MagicMock(spec=discord.Guild)

    mock_view = MagicMock()

    with patch.object(MassRoleSyncDashboardView, "handle_mass_sync", new_callable=AsyncMock) as mock_sync_handler:
        await ticket_cog.AdminDashboardView.mass_sync_callback(mock_view, mock_inter)
        mock_sync_handler.assert_awaited_once_with(mock_inter)
