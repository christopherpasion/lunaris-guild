import pytest
import re
from datetime import datetime, timezone, timedelta
import database
from db.job_changes import (
    init_job_change_tables,
    create_job_change_request,
    get_active_job_request,
    get_job_change_request,
    get_job_change_request_by_thread_id,
    update_job_change_thread_id,
    resolve_job_change_request,
    get_user_job_history,
    get_pending_revert_reminders,
    update_job_revert_reminder_status,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def setup_teardown():
    init_job_change_tables()
    test_user_id = 99999901
    database.execute_query("DELETE FROM job_change_requests WHERE user_id = ?", (test_user_id,), commit=True)
    yield test_user_id
    database.execute_query("DELETE FROM job_change_requests WHERE user_id = ?", (test_user_id,), commit=True)


def test_job_change_crud_lifecycle(setup_teardown):
    user_id = setup_teardown

    # 1. Initially no active request
    assert get_active_job_request(user_id) is None

    # 2. Create pending request
    req_id = create_job_change_request(
        user_id=user_id,
        ign="TestPlayer",
        current_class="Sniper",
        requested_class="High Wizard",
        reason="Guild WoE Tactics",
        status="pending"
    )
    assert req_id > 0

    # 3. Verify active request detected
    active = get_active_job_request(user_id)
    assert active is not None
    assert active["id"] == req_id
    assert active["requested_class"] == "High Wizard"
    assert active["status"] == "pending"

    # 4. Update thread ID
    thread_id = 1556999988887777
    update_job_change_thread_id(req_id, thread_id)
    by_thread = get_job_change_request_by_thread_id(thread_id)
    assert by_thread is not None
    assert by_thread["id"] == req_id

    # 5. History should be empty for non-resolved requests
    hist = get_user_job_history(user_id, days=30)
    assert len(hist) == 0

    # 6. Resolve request as approved
    resolve_job_change_request(req_id, status="approved", reviewed_by="OfficerZoltan")
    resolved = get_job_change_request(req_id)
    assert resolved["status"] == "approved"
    assert resolved["reviewed_by"] == "OfficerZoltan"

    # 7. No active pending request anymore
    assert get_active_job_request(user_id) is None

    # 8. History now records 1 approved change
    hist_after = get_user_job_history(user_id, days=30)
    assert len(hist_after) == 1
    assert hist_after[0]["requested_class"] == "High Wizard"
    assert hist_after[0]["status"] == "approved"


def test_ult_skill_keyword_detection():
    # B22-F04: Use authoritative production regexes from cogs.profile
    from cogs.profile import RE_REVERT_KEYWORD, RE_ULT_KEYWORD

    # Positive cases (should match ult or revert bypass)
    positive_reasons = [
        ("ult skill", True, False),
        ("for ult", True, False),
        ("ultimate skill unlock", True, False),
        ("just testing ultimate", True, False),
        ("ult", True, False),
        ("switching for ult", True, False),
        ("revert to main class", False, True),
        ("revert back to sniper", False, True),
    ]
    for reason, exp_ult, exp_revert in positive_reasons:
        is_ult = bool(RE_ULT_KEYWORD.search(reason))
        is_revert = bool(RE_REVERT_KEYWORD.search(reason))
        assert is_ult == exp_ult, f"Expected is_ult={exp_ult} for '{reason}'"
        assert is_revert == exp_revert, f"Expected is_revert={exp_revert} for '{reason}'"
        assert (is_ult or is_revert), f"Expected '{reason}' to match production bypass regex"

    # Negative cases (permanent respecs - must go to thread approval)
    negative_reasons = [
        "switching main to sniper",
        "rerolling to creator for acid build",
        "need tank for woe",
        "changing build permanently",
        "i love high wizard",
        "better pvp class",
    ]
    for reason in negative_reasons:
        assert not bool(RE_ULT_KEYWORD.search(reason)), f"Expected '{reason}' NOT to match ult regex"
        assert not bool(RE_REVERT_KEYWORD.search(reason)), f"Expected '{reason}' NOT to match revert regex"


def test_frequent_job_changes_detection(setup_teardown):
    user_id = setup_teardown

    # Simulate 2 changes within the past 30 days
    req1 = create_job_change_request(user_id, "MultiPlayer", "Sniper", "High Priest", "ult", status="auto_approved_ult")
    req2 = create_job_change_request(user_id, "MultiPlayer", "High Priest", "Paladin", "WoE swap", status="approved", reviewed_by="OfficerAlice")

    history = get_user_job_history(user_id, days=30)
    assert len(history) == 2
    classes = [h["requested_class"] for h in history]
    assert "Paladin" in classes
    assert "High Priest" in classes


@pytest.mark.anyio
async def test_send_job_change_approval_dm():
    from unittest.mock import AsyncMock, MagicMock
    import discord
    from cogs.profile import send_job_change_approval_dm

    # 1. Test Ult PM
    mock_member = MagicMock()
    mock_member.send = AsyncMock()

    success = await send_job_change_approval_dm(
        member=mock_member,
        ign="UltWarrior",
        old_class="Lord Knight",
        new_class="High Priest",
        reviewer="⚡ Auto-Approved (Ult Skill)",
        guild_name="LUNARIS",
        is_ult=True
    )
    assert success is True
    mock_member.send.assert_awaited_once()
    _, kwargs = mock_member.send.call_args
    embed = kwargs.get("embed")
    assert embed is not None
    assert "Ultimate Skill" in embed.title
    assert embed.color == discord.Color.gold()
    assert "UltWarrior" in embed.description
    assert "Revert Reminder" in embed.description

    # 2. Test Officer Approval PM
    mock_member.reset_mock()
    mock_member.send = AsyncMock()

    success = await send_job_change_approval_dm(
        member=mock_member,
        ign="RegularWarrior",
        old_class="Sniper",
        new_class="Paladin",
        reviewer="OfficerZoltan",
        guild_name="LUNARIS",
        is_ult=False
    )
    assert success is True
    mock_member.send.assert_awaited_once()
    _, kwargs = mock_member.send.call_args
    embed = kwargs.get("embed")
    assert embed is not None
    assert "Approved" in embed.title
    assert embed.color == discord.Color.brand_green()
    assert "OfficerZoltan" in embed.description

    # 3. Test discord.Forbidden error handling
    mock_forbidden_member = MagicMock()
    mock_forbidden_member.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(), "Cannot send messages to this user"))
    forbidden_res = await send_job_change_approval_dm(
        member=mock_forbidden_member,
        ign="PrivateUser",
        old_class="Sniper",
        new_class="Paladin",
        reviewer="OfficerZoltan",
        guild_name="LUNARIS",
        is_ult=False
    )
    assert forbidden_res is False


@pytest.mark.anyio
async def test_execute_member_job_change_guild_management_logging():
    from unittest.mock import AsyncMock, MagicMock, patch
    import discord
    import config
    from cogs.profile import execute_member_job_change

    # Mock Guild & Channel
    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 1313387745241989181
    mock_guild.roles = []
    mock_channel = MagicMock(spec=discord.TextChannel)
    mock_channel.send = AsyncMock()
    mock_guild.get_channel = MagicMock(return_value=mock_channel)

    with patch("services.sheets.update_sheet_member_class", return_value=True), \
         patch("services.sheets.update_sheet_member_ultimate_skill", return_value=True):
        # 1. Test Ult execution
        success, _ = await execute_member_job_change(
            guild=mock_guild,
            member=None,
            ign="TestUltIgn",
            old_class="Sniper",
            new_class="Professor",
            reason="ult skill casting",
            reviewer="⚡ Auto-Approved (Ult Skill)",
            is_ult=True
        )
        assert success is True
        mock_guild.get_channel.assert_called_with(config.GUILD_MANAGEMENT_CHANNEL_ID)
        mock_channel.send.assert_awaited_once()
        _, kwargs = mock_channel.send.call_args
        audit_embed = kwargs.get("embed")
        assert audit_embed is not None
        assert "Ult Skill Job Change" in audit_embed.title
        assert audit_embed.color == discord.Color.gold()

        # 2. Test Officer approved execution
        mock_channel.reset_mock()
        success2, _ = await execute_member_job_change(
            guild=mock_guild,
            member=None,
            ign="TestApprovedIgn",
            old_class="Sniper",
            new_class="Paladin",
            reason="Guild WoE Frontline",
            reviewer="OfficerAlice",
            is_ult=False
        )
        assert success2 is True
        mock_channel.send.assert_awaited_once()
        _, kwargs2 = mock_channel.send.call_args
        audit_embed2 = kwargs2.get("embed")
        assert audit_embed2 is not None
        assert "Job Change Approved" in audit_embed2.title
        assert audit_embed2.color == discord.Color.brand_green()


def test_job_revert_reminder_lifecycle(setup_teardown):
    user_id = setup_teardown

    # 1. Create Ult request
    req_id = create_job_change_request(
        user_id=user_id,
        ign="TestUltReminder",
        current_class="Lord Knight",
        requested_class="Paladin",
        reason="ult skill casting",
        status="auto_approved_ult"
    )
    assert req_id > 0

    req = get_job_change_request(req_id)
    assert req["status"] == "auto_approved_ult"
    assert req["revert_reminder_sent"] == 0
    assert req["revert_remind_at"] != ""

    # Future date: should NOT be in pending reminders yet
    pending = get_pending_revert_reminders()
    pending_ids = [p["id"] for p in pending]
    assert req_id not in pending_ids

    # Simulate 3 days passing by backdating revert_remind_at
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    database.execute_query(
        "UPDATE job_change_requests SET revert_remind_at = ? WHERE id = ?;",
        (past_iso, req_id),
        commit=True
    )

    # Now it MUST appear in pending reminders
    pending_now = get_pending_revert_reminders()
    assert any(p["id"] == req_id for p in pending_now)

    # Mark status as sent (1)
    update_job_revert_reminder_status(req_id, 1)
    req_updated = get_job_change_request(req_id)
    assert req_updated["revert_reminder_sent"] == 1

    # Should no longer be pending
    pending_resolved = get_pending_revert_reminders()
    assert not any(p["id"] == req_id for p in pending_resolved)


@pytest.mark.anyio
async def test_execute_member_job_change_falls_back_to_full_supabase_sync_for_adventurer():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock, patch
    import discord
    from cogs.profile import execute_member_job_change

    mock_guild = MagicMock(spec=discord.Guild)
    mock_guild.id = 1313387745241989181
    mock_guild.roles = []
    mock_channel = MagicMock(spec=discord.TextChannel)
    mock_channel.send = AsyncMock()
    mock_guild.get_channel = MagicMock(return_value=mock_channel)

    mock_member = MagicMock(spec=discord.Member)
    mock_member.id = 1531662847044489227
    mock_member.name = "siberianhusky_user"
    mock_member.roles = []
    mock_guild.me.guild_permissions.manage_roles = False

    with patch("services.sheets.update_sheet_member_class", return_value=False), \
         patch("services.supabase_service.update_member_class_in_supabase", return_value=False) as mock_upd, \
         patch("services.supabase_service.sync_member_profile_to_supabase", return_value=True) as mock_sync, \
         patch("database.get_member_by_user_id", return_value={"user_id": 1531662847044489227, "ign": "SiberianHusky", "hp": 170000, "gear_rating": 72415}):
        success, _ = await execute_member_job_change(
            guild=mock_guild,
            member=mock_member,
            ign="SiberianHusky",
            old_class="Adventurer",
            new_class="Creator",
            reason="pve",
            reviewer="- Joshii",
            is_ult=False,
        )
        assert success is True
        await asyncio.sleep(0.05)
        mock_upd.assert_called_once_with("SiberianHusky", "Creator")
        mock_sync.assert_called_once()
        args, kwargs = mock_sync.call_args
        assert args[0] == "SiberianHusky"
        assert args[1]["class"] == "Creator"
        assert args[1]["gear_rating"] == 72415
        assert kwargs["discord_id"] == "1531662847044489227"
        assert kwargs["discord_name"] == "siberianhusky_user"

