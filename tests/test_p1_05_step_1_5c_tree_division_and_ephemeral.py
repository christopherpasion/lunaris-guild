"""
Focused regression tests for TASK-P1-05 Step 1.5C:
- B04-F02: Discord command tree synchronization latch (`_commands_synced_once`), extension-load gate, and retry backoff in `bot.py`
- B04-F04: Returning-member division producer/consumer contract across `db/members.py` and `bot.py:on_member_join`
- B04-F07: Explicit event precedence over weekday schedule inference in `services/discord_utils.py:format_attendance_event_summary`
- B04-F08: Ephemeral panel session ownership & timeout identity in `services/discord_utils.py:UserEphemeralManager` / `EphemeralAutoCloseView`
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

import bot as bot_module
import config
import database
from services.discord_utils import (
    EphemeralAutoCloseView,
    UserEphemeralManager,
    format_attendance_event_summary,
)


@pytest.fixture(autouse=True)
def _isolated_env_and_state(monkeypatch):
    monkeypatch.setattr(config, "GUILD_ID", 111111111111111111)
    monkeypatch.setattr(config, "get_allowed_guild_ids", lambda: {111111111111111111})
    monkeypatch.setattr(bot_module, "_commands_synced_once", False)
    monkeypatch.setattr(bot_module, "_tree_sync_failures", 0)
    monkeypatch.setattr(bot_module, "_tree_sync_last_backoff", 0.0)
    monkeypatch.setattr(bot_module, "_tree_sync_next_retry_at", 0.0)
    monkeypatch.setattr(bot_module, "_TREE_SYNC_MIN_RETRY_SECONDS", 0.0)
    UserEphemeralManager._sessions.clear()
    yield
    UserEphemeralManager._sessions.clear()


# ==============================================================================
# 1. B04-F02 — Command Synchronization Latch & Extension Load Gate
# ==============================================================================


def test_on_ready_does_not_latch_when_tree_sync_fails_and_retries_next_ready(monkeypatch):
    """If bot.tree.sync() fails transiently, _commands_synced_once must remain False so subsequent on_ready retries."""
    async def _run():
        fake_user = MagicMock()
        fake_user.id = 999999
        monkeypatch.setattr(bot_module.bot, "_connection", MagicMock(user=fake_user))
        monkeypatch.setattr(bot_module.gateway_watchdog, "is_running", lambda: True)
        monkeypatch.setattr(bot_module, "EXTENSIONS", ["cogs.profile"])

        loaded = {"cogs.profile": MagicMock()}
        monkeypatch.setattr(type(bot_module.bot), "extensions", property(lambda self: loaded))
        monkeypatch.setattr(type(bot_module.bot), "guilds", property(lambda self: []))

        sync_mock = AsyncMock(side_effect=[RuntimeError("Discord 503 transient failure"), [MagicMock(name="cmd1")]])
        monkeypatch.setattr(bot_module.bot.tree, "sync", sync_mock)

        await bot_module.on_ready()
        assert bot_module._commands_synced_once is False
        assert bot_module._tree_sync_failures == 1
        assert sync_mock.await_count == 1

        await bot_module.on_ready()
        assert bot_module._commands_synced_once is True
        assert bot_module._tree_sync_failures == 0
        assert sync_mock.await_count == 2

        # Third on_ready must not re-sync after success latch is set
        await bot_module.on_ready()
        assert sync_mock.await_count == 2

    asyncio.run(_run())


def test_on_ready_defers_tree_sync_when_extension_fails_to_load(monkeypatch):
    """If any required extension fails to load, tree.sync() is deferred and _commands_synced_once stays False."""
    async def _run():
        fake_user = MagicMock()
        fake_user.id = 999999
        monkeypatch.setattr(bot_module.bot, "_connection", MagicMock(user=fake_user))
        monkeypatch.setattr(bot_module.gateway_watchdog, "is_running", lambda: True)
        monkeypatch.setattr(bot_module, "EXTENSIONS", ["cogs.profile", "cogs.attendance"])

        loaded_exts = {}
        monkeypatch.setattr(type(bot_module.bot), "extensions", property(lambda self: loaded_exts))
        monkeypatch.setattr(type(bot_module.bot), "guilds", property(lambda self: []))

        attempt = {"count": 0}

        async def fake_load_extension(name: str):
            if name == "cogs.attendance" and attempt["count"] == 0:
                attempt["count"] += 1
                raise RuntimeError("Transient import error")
            loaded_exts[name] = MagicMock()

        monkeypatch.setattr(bot_module.bot, "load_extension", fake_load_extension)
        sync_mock = AsyncMock(return_value=[])
        monkeypatch.setattr(bot_module.bot.tree, "sync", sync_mock)

        # First on_ready: cogs.attendance fails -> tree.sync() not called, _commands_synced_once remains False
        await bot_module.on_ready()
        assert bot_module._commands_synced_once is False
        assert sync_mock.await_count == 0

        # Second on_ready: cogs.attendance loads -> tree.sync() runs and latches _commands_synced_once = True
        await bot_module.on_ready()
        assert bot_module._commands_synced_once is True
        assert sync_mock.await_count == 1

    asyncio.run(_run())


def test_on_ready_respects_backoff_window_and_concurrent_lock(monkeypatch):
    """Concurrent on_ready calls do not double-sync, and backoff window skips premature retries when configured."""
    async def _run():
        fake_user = MagicMock()
        fake_user.id = 999999
        monkeypatch.setattr(bot_module.bot, "_connection", MagicMock(user=fake_user))
        monkeypatch.setattr(bot_module.gateway_watchdog, "is_running", lambda: True)
        monkeypatch.setattr(bot_module, "EXTENSIONS", [])
        monkeypatch.setattr(type(bot_module.bot), "guilds", property(lambda self: []))
        monkeypatch.setattr(bot_module, "_TREE_SYNC_MIN_RETRY_SECONDS", 30.0)

        sync_mock = AsyncMock(side_effect=[RuntimeError("Rate limited"), []])
        monkeypatch.setattr(bot_module.bot.tree, "sync", sync_mock)

        await bot_module.on_ready()
        assert bot_module._commands_synced_once is False
        assert bot_module._tree_sync_next_retry_at > 0.0
        assert sync_mock.await_count == 1

        # Immediate call within 30s backoff window should skip tree.sync()
        await bot_module.on_ready()
        assert bot_module._commands_synced_once is False
        assert sync_mock.await_count == 1

        # Expire backoff window and verify concurrent on_ready calls only sync once
        monkeypatch.setattr(bot_module, "_tree_sync_next_retry_at", 0.0)
        await asyncio.gather(bot_module.on_ready(), bot_module.on_ready())
        assert bot_module._commands_synced_once is True
        assert sync_mock.await_count == 2

    asyncio.run(_run())


# ==============================================================================
# 2. B04-F04 — Returning-Member Division Producer/Consumer Contract
# ==============================================================================


def test_member_division_normalization_and_extraction():
    """normalize_division and extract_member_division handle Elite, Sub, unknown, and conflicting tags."""
    assert database.normalize_division("Elite") == "Elite"
    assert database.normalize_division("  ahc elite division ") == "Elite"
    assert database.normalize_division("Sub") == "Sub"
    assert database.normalize_division("SUB GUILD") == "Sub"
    assert database.normalize_division("Visitor") == ""
    assert database.normalize_division("N/A") == ""
    assert database.normalize_division("Elite / Sub") == ""

    assert database.extract_member_division({"division": "Elite"}) == "Elite"
    assert database.extract_member_division({"notes": "Division: Sub | Good tank"}) == "Sub"
    assert database.extract_member_division({"field_data": '{"division": "Elite"}'}) == "Elite"
    assert database.extract_member_division({"notes": "Division: Elite | Division: Sub"}) == ""
    assert database.extract_member_division({"notes": "Division: Trial"}) == ""


def test_db_member_division_roundtrip_in_mapping_and_user_lookup(tmp_path, monkeypatch):
    """update_member_division persists division so both get_member_mapping and get_member_by_user_id return it."""
    db_file = tmp_path / "division_roundtrip.db"
    monkeypatch.setattr(database, "DB_PATH", str(db_file))
    import db.connection as db_conn

    monkeypatch.setattr(db_conn, "DB_PATH", str(db_file))
    if hasattr(db_conn, "_local") and hasattr(db_conn._local, "conn"):
        db_conn._local.conn = None

    database.init_sqlite_db()
    app_id = database.save_application(
        user_id=555001,
        username="returning_elite",
        ign="Valiant",
        current_class="Lord Knight",
        alt_class="Paladin",
        title="Vanguard",
        gears="Mythic",
        ticket_channel_id=987654,
    )
    claim = database.claim_application_for_review(app_id, 1, "OfficerOne")
    database.finalize_application_approval(app_id, 1, claim["claim_token"], "OfficerOne")
    assert database.update_member_division(555001, "Elite") is True

    by_uid = database.get_member_by_user_id(555001)
    assert by_uid["ign"] == "Valiant"
    assert by_uid["division"] == "Elite"

    mapping = database.get_member_mapping(555001)
    assert mapping["ign"] == "Valiant"
    assert mapping["division"] == "Elite"

    # Switch to Sub and verify update
    assert database.update_member_division(555001, "Sub") is True
    assert database.get_member_mapping(555001)["division"] == "Sub"
    assert database.get_member_by_user_id(555001)["division"] == "Sub"

    # Reject invalid/conflicting division update
    assert database.update_member_division(555001, "Elite/Sub") is False
    assert database.get_member_mapping(555001)["division"] == "Sub"


def test_on_member_join_assigns_elite_or_sub_and_rejects_conflicting_or_unmapped(monkeypatch):
    """on_member_join assigns Elite/Sub role when mapped and skips division role for conflicting or unmapped records."""
    async def _run():
        monkeypatch.setattr(config, "ELITE_ROLE_ID", 7001)
        monkeypatch.setattr(config, "SUB_ROLE_ID", 7002)

        elite_role = MagicMock()
        elite_role.id = 7001
        elite_role.name = "AHC Elite"

        sub_role = MagicMock()
        sub_role.id = 7002
        sub_role.name = "AHC Sub"

        class_role = MagicMock()
        class_role.id = 7003
        class_role.name = "High Wizard"

        guild = MagicMock()
        guild.name = "LUNARIS"
        guild.roles = [elite_role, sub_role, class_role]
        guild.get_role = lambda rid: {7001: elite_role, 7002: sub_role}.get(rid)

        def _make_member(uid: int):
            m = MagicMock()
            m.id = uid
            m.bot = False
            m.guild = guild
            m.roles = []
            m.add_roles = AsyncMock()
            m.edit = AsyncMock()
            return m

        # Case 1: Returning Elite member (division comes from get_member_by_user_id fallback enrichment)
        m_elite = _make_member(1001)
        with patch.object(database, "get_member_mapping", return_value={"ign": "Arcane", "class": "High Wizard"}), \
             patch.object(database, "get_member_by_user_id", return_value={"ign": "Arcane", "notes": "Division: Elite"}):
            await bot_module.on_member_join(m_elite)
        m_elite.add_roles.assert_awaited_once()
        added_roles_elite = m_elite.add_roles.call_args.args
        assert class_role in added_roles_elite
        assert elite_role in added_roles_elite
        assert sub_role not in added_roles_elite
        m_elite.edit.assert_awaited_once_with(nick="Arcane", reason="Auto-synced nickname to registered IGN")

        # Case 2: Returning Sub member
        m_sub = _make_member(1002)
        with patch.object(database, "get_member_mapping", return_value={"ign": "Shield", "class": "Paladin", "division": "Sub"}), \
             patch.object(database, "get_member_by_user_id", return_value={}):
            await bot_module.on_member_join(m_sub)
        m_sub.add_roles.assert_awaited_once()
        added_roles_sub = m_sub.add_roles.call_args.args
        assert sub_role in added_roles_sub
        assert elite_role not in added_roles_sub

        # Case 3: Conflicting division string -> neither Elite nor Sub role assigned
        m_conflict = _make_member(1003)
        with patch.object(database, "get_member_mapping", return_value={"ign": "ConflictUser", "class": "N/A", "division": "Elite / Sub"}), \
             patch.object(database, "get_member_by_user_id", return_value={}):
            await bot_module.on_member_join(m_conflict)
        m_conflict.add_roles.assert_not_awaited()

        # Case 4: Unmapped visitor -> no roles or nickname changes
        m_visitor = _make_member(1004)
        with patch.object(database, "get_member_mapping", return_value={}), \
             patch.object(database, "get_member_by_user_id", return_value={}):
            await bot_module.on_member_join(m_visitor)
        m_visitor.add_roles.assert_not_awaited()
        m_visitor.edit.assert_not_awaited()

    asyncio.run(_run())


# ==============================================================================
# 3. B04-F07 — Attendance Event Summary Explicit Precedence
# ==============================================================================


def test_format_attendance_event_summary_prioritizes_explicit_events_over_weekday():
    """Explicit event tokens in date_events_map must take precedence over weekday schedule inference."""
    # Off-schedule Guild League on a Sunday (2026-03-29 is a Sunday)
    assert (
        format_attendance_event_summary({"2026-03-29": ["GUILD_LEAGUE"]})
        == "GL Sunday 03/29/2026"
    )
    assert (
        format_attendance_event_summary({"2026-03-29": ["GUILD_LEAGUE", "Match 1"]})
        == "GL Sunday 03/29/2026 (Match 1)"
    )

    # Off-schedule Siege on a Tuesday (2026-03-24 is a Tuesday) or Thursday (2026-03-26)
    assert (
        format_attendance_event_summary({"2026-03-24": ["SIEGE"]})
        == "Siege Tuesday 03/24/2026"
    )
    assert (
        format_attendance_event_summary({"2026-03-26": ["WOE"]})
        == "Siege Thursday 03/26/2026"
    )

    # Standard scheduled events with generic ["ALL"] fallback to weekday inference
    assert (
        format_attendance_event_summary({"2026-03-24": ["ALL"]})
        == "GL Tuesday 03/24/2026 (Match 1, Match 2)"
    )
    assert (
        format_attendance_event_summary({"2026-03-24": ["Match 2"]})
        == "GL Tuesday 03/24/2026 (Match 2)"
    )
    assert (
        format_attendance_event_summary({"2026-03-26": ["ALL"]})
        == "GL Thursday 03/26/2026"
    )
    assert (
        format_attendance_event_summary({"2026-03-29": ["ALL"]})
        == "Siege Sunday 03/29/2026"
    )


# ==============================================================================
# 4. B04-F08 — Ephemeral Panel Ownership & Timeout Identity
# ==============================================================================


def _make_interaction(interaction_id: int, user_id: int = 42, channel_id: int = 99, guild_id: int = 111111111111111111):
    inter = MagicMock()
    inter.id = interaction_id
    inter.guild_id = guild_id
    inter.channel_id = channel_id
    inter.user = MagicMock()
    inter.user.id = user_id
    inter.response = MagicMock()
    inter.response.is_done = MagicMock(return_value=False)
    inter.response.send_message = AsyncMock()
    inter.delete_original_response = AsyncMock()
    return inter


def test_old_view_timeout_does_not_unregister_replacement_ephemeral_panel():
    """An old view's on_timeout resuming after a new panel is registered must NOT evict the new session."""
    async def _run():
        user_id, channel_id = 42, 99
        inter_old = _make_interaction(1001, user_id=user_id, channel_id=channel_id)
        inter_new = _make_interaction(1002, user_id=user_id, channel_id=channel_id)

        view_old = EphemeralAutoCloseView(timeout=60.0, interaction=inter_old)
        view_new = EphemeralAutoCloseView(timeout=60.0, interaction=inter_new)

        await UserEphemeralManager.register(user_id, channel_id, inter_old, view_old)
        assert UserEphemeralManager._sessions[(user_id, channel_id)] == (inter_old, view_old)

        # Simulate view_old.on_timeout suspending inside delete_original_response while view_new is registered
        delete_started = asyncio.Event()
        allow_delete_finish = asyncio.Event()

        async def slow_delete():
            delete_started.set()
            await allow_delete_finish.wait()

        inter_old.delete_original_response.side_effect = slow_delete

        timeout_task = asyncio.create_task(view_old.on_timeout())
        await delete_started.wait()

        # Register replacement panel while old timeout is still awaiting delete_original_response
        inter_old.delete_original_response.side_effect = None
        await UserEphemeralManager.register(user_id, channel_id, inter_new, view_new)
        assert UserEphemeralManager._sessions[(user_id, channel_id)] == (inter_new, view_new)

        # Let old timeout finish; it must NOT pop (inter_new, view_new)
        allow_delete_finish.set()
        await timeout_task

        assert UserEphemeralManager._sessions.get((user_id, channel_id)) == (inter_new, view_new)

    asyncio.run(_run())


def test_ephemeral_view_enforces_owner_user_id_and_prevents_stale_hijack():
    """EphemeralAutoCloseView rejects clicks from non-owners and prevents stale views from overwriting newer sessions."""
    async def _run():
        owner_id, other_id, channel_id = 42, 777, 99
        inter_owner = _make_interaction(2001, user_id=owner_id, channel_id=channel_id)
        inter_other = _make_interaction(2002, user_id=other_id, channel_id=channel_id)
        inter_replacement = _make_interaction(2003, user_id=owner_id, channel_id=channel_id)

        view_1 = EphemeralAutoCloseView(timeout=60.0, interaction=inter_owner)
        view_2 = EphemeralAutoCloseView(timeout=60.0, interaction=inter_replacement)
        await UserEphemeralManager.register(owner_id, channel_id, inter_owner, view_1)

        # Non-owner click must be rejected
        allowed_other = await view_1.interaction_check(inter_other)
        assert allowed_other is False
        inter_other.response.send_message.assert_awaited_once()

        # Replace active session with view_2
        await UserEphemeralManager.register(owner_id, channel_id, inter_replacement, view_2)
        assert UserEphemeralManager._sessions[(owner_id, channel_id)] == (inter_replacement, view_2)

        # Even if view_1 receives an interaction_check with a stale interaction, it must not overwrite view_2 in _sessions
        inter_stale_click = _make_interaction(2004, user_id=owner_id, channel_id=channel_id)
        await view_1.interaction_check(inter_stale_click)
        assert UserEphemeralManager._sessions[(owner_id, channel_id)] == (inter_replacement, view_2)

    asyncio.run(_run())
