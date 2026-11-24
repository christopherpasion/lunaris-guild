import pytest
from unittest.mock import MagicMock, AsyncMock, patch
import discord

import config
import cogs.lunaris_onboarding as lo


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def mock_discord_setup():
    guild = MagicMock(spec=discord.Guild)
    guild.id = 1313387745241989181

    stats_channel_id = getattr(config, "STATS_CHECK_CHANNEL_ID", 1562141810204082348)
    welcome_channel_id = getattr(config, "WELCOME_CHANNEL_ID", 1340005803934875648)
    mgmt_channel_id = getattr(config, "GUILD_MANAGEMENT_CHANNEL_ID", 1556057601622544415)

    stats_channel = MagicMock(spec=discord.TextChannel)
    stats_channel.id = stats_channel_id
    stats_channel.name = "stats-check"
    stats_channel.send = AsyncMock()

    welcome_channel = MagicMock(spec=discord.TextChannel)
    welcome_channel.id = welcome_channel_id
    welcome_channel.name = "welcome"
    welcome_channel.send = AsyncMock()

    mgmt_channel = MagicMock(spec=discord.TextChannel)
    mgmt_channel.id = mgmt_channel_id
    mgmt_channel.name = "guild-management"
    mgmt_channel.send = AsyncMock()

    channel_map = {
        stats_channel_id: stats_channel,
        welcome_channel_id: welcome_channel,
        mgmt_channel_id: mgmt_channel
    }
    guild.get_channel = MagicMock(side_effect=lambda cid: channel_map.get(cid))
    guild.get_thread = MagicMock(return_value=None)
    guild.fetch_channel = AsyncMock(side_effect=lambda cid: channel_map.get(cid))

    member = MagicMock(spec=discord.Member)
    member.id = 396679433156558860
    member.name = "Zidane"
    member.mention = "<@396679433156558860>"
    member.send = AsyncMock()

    guild.get_member = MagicMock(return_value=member)

    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.id = 111222333
    interaction.user.mention = "<@111222333>"
    interaction.guild = guild
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    interaction.response = MagicMock()
    interaction.response.is_done.return_value = True

    return {
        "guild": guild,
        "member": member,
        "interaction": interaction,
        "stats_channel": stats_channel,
        "welcome_channel": welcome_channel,
        "mgmt_channel": mgmt_channel,
        "stats_channel_id": stats_channel_id,
        "welcome_channel_id": welcome_channel_id
    }


@pytest.mark.anyio
async def test_case_a_dms_enabled_success(mock_discord_setup):
    """
    Case A: Recipient Has DMs Enabled
    - Send approval confirmation privately to member via DM.
    - DM directs member to upload screenshots in #stats-check.
    - Bot MUST NOT post any approval notification in #stats-check or #welcome.
    """
    ctx = mock_discord_setup
    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Zidane",
        class_name="Bard",
        interaction=ctx["interaction"]
    )

    assert res["success"] is True
    assert res["dm_sent"] is True
    assert res["contact_status"] == "dm_sent"

    # Member received DM
    ctx["member"].send.assert_awaited_once()
    sent_embed = ctx["member"].send.await_args[1]["embed"]
    assert "Mandatory Next Step: Stat Registration" in sent_embed.description
    assert f"<#{ctx['stats_channel_id']}>" in sent_embed.description

    # Public channels MUST NOT receive any message
    ctx["stats_channel"].send.assert_not_called()
    ctx["welcome_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_case_b_dms_disabled_stats_check_never_called(mock_discord_setup):
    """
    Case B: Recipient Has DMs Disabled
    - DMs throw 403 Forbidden.
    - Bot MUST NOT post in #stats-check or #welcome.
    """
    ctx = mock_discord_setup
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    ctx["member"].send.side_effect = discord.Forbidden(mock_resp, "Cannot send messages to this user")

    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Zidane",
        class_name="Bard",
        interaction=ctx["interaction"]
    )

    assert res["dm_sent"] is False
    assert ctx["stats_channel"].send.called is False
    assert ctx["welcome_channel"].send.called is False


@pytest.mark.anyio
async def test_case_b_fallback_ticket_channel(mock_discord_setup):
    """
    Case B Fallback 1: Private Ticket/Thread Available
    - Member's DMs are closed.
    - An accessible private onboarding ticket exists.
    - Notification is delivered to ticket channel.
    - Bot MUST NOT post in #stats-check.
    """
    ctx = mock_discord_setup
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    ctx["member"].send.side_effect = discord.Forbidden(mock_resp, "Cannot send messages to this user")

    ticket_ch = MagicMock(spec=discord.TextChannel)
    ticket_ch.id = 99887766
    ticket_ch.name = "ticket-zidane"
    ticket_ch.send = AsyncMock()
    perms = MagicMock()
    perms.view_channel = True
    ticket_ch.permissions_for.return_value = perms

    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Zidane",
        class_name="Bard",
        ticket_channel=ticket_ch,
        interaction=ctx["interaction"]
    )

    assert res["success"] is True
    assert res["ticket_notified"] is True
    assert res["contact_status"] == "ticket_notified"

    # Ticket received the notice
    ticket_ch.send.assert_awaited_once()
    sent_text = ticket_ch.send.await_args[0][0]
    assert "Your application for **LUNARIS (RONW)** has been approved!" in sent_text
    assert f"<#{ctx['stats_channel_id']}>" in sent_text

    # #stats-check MUST NOT be touched
    ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_case_b_fallback_ticket_resolved_from_database(mock_discord_setup):
    """
    Case B Fallback 1 (from SQLite application record):
    - App has ticket_channel_id in SQLite.
    - Resolves channel via guild.get_channel.
    - Posts notice there; #stats-check untouched.
    """
    ctx = mock_discord_setup
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    ctx["member"].send.side_effect = discord.Forbidden(mock_resp, "Forbidden")

    ticket_ch = MagicMock(spec=discord.TextChannel)
    ticket_ch.id = 77665544
    ticket_ch.send = AsyncMock()
    perms = MagicMock()
    perms.view_channel = True
    ticket_ch.permissions_for.return_value = perms

    ctx["guild"].get_channel = MagicMock(side_effect=lambda cid: ticket_ch if cid == 77665544 else None)

    with patch("database.get_application_by_id", return_value={"id": 42, "ticket_channel_id": 77665544}):
        res = await lo.notify_recruit_via_dm_or_channel(
            guild=ctx["guild"],
            member=ctx["member"],
            game="RONW",
            ign="Zidane",
            class_name="Bard",
            interaction=ctx["interaction"],
            app_id=42
        )

    assert res["ticket_notified"] is True
    ticket_ch.send.assert_awaited_once()
    ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_case_b_fallback_admin_private_interaction(mock_discord_setup):
    """
    Case B Fallback 2: No Private Ticket Channel -> Notify Admin Privately
    - Recipient DMs are disabled.
    - No private ticket channel exists.
    - Approving administrator is notified privately via ephemeral followup.
    - Bot MUST NOT post in #stats-check.
    - Does NOT falsely claim recruit was contacted.
    """
    ctx = mock_discord_setup
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    ctx["member"].send.side_effect = discord.Forbidden(mock_resp, "Cannot send messages to this user")

    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Zidane",
        class_name="Bard",
        interaction=ctx["interaction"]
    )

    assert res["dm_sent"] is False
    assert res["ticket_notified"] is False
    assert res["admin_notified"] is True
    assert res["contact_status"] == "dms_closed"

    # Admin was notified privately via ephemeral followup
    ctx["interaction"].followup.send.assert_awaited_once()
    call_args = ctx["interaction"].followup.send.await_args
    assert call_args[1].get("ephemeral") is True
    admin_msg = call_args[0][0]
    assert "DM Delivery Notice" in admin_msg
    assert "closed" in admin_msg

    # #stats-check and #welcome MUST NOT receive anything
    ctx["stats_channel"].send.assert_not_called()
    ctx["welcome_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_case_b_no_interaction_no_unsolicited_ephemeral(mock_discord_setup):
    """
    Case B: DMs closed and no interaction available:
    - Never attempt unsolicited ephemeral message when interaction is None.
    - #stats-check MUST NOT be touched.
    """
    ctx = mock_discord_setup
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    ctx["member"].send.side_effect = discord.Forbidden(mock_resp, "Forbidden")

    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Zidane",
        class_name="Bard",
        interaction=None
    )

    assert res["dm_sent"] is False
    assert res["admin_notified"] is False
    assert res["contact_status"] == "dms_closed"
    ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_http_exception_handled_safely(mock_discord_setup):
    """
    Verifies discord.HTTPException (e.g. 500 error / rate limit) is handled cleanly without crashing.
    """
    ctx = mock_discord_setup
    mock_resp = MagicMock()
    mock_resp.status = 500
    mock_resp.reason = "Internal Server Error"
    ctx["member"].send.side_effect = discord.HTTPException(mock_resp, "Server Error")

    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Zidane",
        class_name="Bard",
        interaction=ctx["interaction"]
    )

    assert res["dm_sent"] is False
    assert res["admin_notified"] is True
    ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_missing_member_handles_gracefully(mock_discord_setup):
    """
    Verifies handling when applicant left Discord before approval.
    """
    ctx = mock_discord_setup
    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=None,
        game="RONW",
        ign="GhostRecruit",
        class_name="Bard",
        interaction=ctx["interaction"]
    )

    assert res["success"] is False
    assert res["contact_status"] == "member_missing"
    ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_duplicate_approval_prevention(mock_discord_setup):
    """
    Verifies that already-claimed or already-approved applications cannot trigger
    duplicate approvals or notifications.
    """
    ctx = mock_discord_setup

    view = lo.LunarisRecruiterReviewView(
        app_id=999,
        applicant_id=ctx["member"].id,
        game="RONW",
        ign="Zidane",
        class_name="Bard"
    )

    # Mock database claim returning None (already approved)
    with patch("database.claim_application_for_review", return_value=None), \
         patch("database.get_application_by_id", return_value={"id": 999, "status": "approved"}), \
         patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel") as mock_notify:

        interaction = MagicMock(spec=discord.Interaction)
        interaction.user = MagicMock()
        interaction.user.id = 111
        interaction.guild = ctx["guild"]
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        interaction.response.edit_message = AsyncMock()

        btn = [item for item in view.children if getattr(item, "custom_id", None) == "lunaris_btn_approve"][0]

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True):
            await btn.callback(interaction)

        # Bot rejects duplicate attempt
        interaction.response.send_message.assert_awaited_once()
        msg = interaction.response.send_message.await_args[0][0]
        assert "already been approved" in msg

        # Notification MUST NOT be sent
        mock_notify.assert_not_called()
        ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_review_card_records_accurate_contact_status(mock_discord_setup):
    """
    Verifies that the staff review embed in #guild-management reflects accurate contact status:
    - DM Sent
    - Ticket Sent
    - DMs Closed (Notify manually)
    """
    ctx = mock_discord_setup

    view = lo.LunarisRecruiterReviewView(
        app_id=101,
        applicant_id=ctx["member"].id,
        game="ROMC",
        ign="Zidane",
        class_name="Bard"
    )

    # Simulate DM closed
    mock_resp = MagicMock()
    mock_resp.status = 403
    mock_resp.reason = "Forbidden"
    ctx["member"].send.side_effect = discord.Forbidden(mock_resp, "Forbidden")

    review_msg = MagicMock()
    base_embed = discord.Embed(title="Review")
    review_msg.embeds = [base_embed]
    review_msg.edit = AsyncMock()

    ctx["interaction"].message = review_msg

    btn = [item for item in view.children if getattr(item, "custom_id", None) == "lunaris_btn_approve"][0]

    with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
         patch("database.claim_application_for_review", return_value={"claim_token": "tok123"}), \
         patch("database.finalize_application_approval", return_value={"id": 101, "status": "approved"}), \
         patch("cogs.lunaris_onboarding.assign_applicant_roles", return_value=["@Member - ROMC"]):

        await btn.callback(ctx["interaction"])

    # Review message was edited with updated embed
    review_msg.edit.assert_awaited_once()
    edited_embed = review_msg.edit.await_args[1]["embed"]
    summary_field = [f for f in edited_embed.fields if f.name == "📋 Approval Summary"][0]
    assert "Member Contact: ⚠️ DMs closed (Notify manually)" in summary_field.value

    # #stats-check is 100% clean
    ctx["stats_channel"].send.assert_not_called()


@pytest.mark.anyio
async def test_ronw_welcome_dm_and_portal_desk_include_website_tutorial_and_link_button(mock_discord_setup):
    """
    Verifies RONW Approval Welcome PM and #member-portal sticky desk include:
    1. Step-by-step Website Login & Registration tutorial (#member-portal + Login with Discord)
    2. Stat upload + Ultimate / Hydra / Skel Worker toggles tutorial
    3. Direct 'Open LUNARIS Website' link button
    """
    import cogs.profile as profile_mod

    ctx = mock_discord_setup
    res = await lo.notify_recruit_via_dm_or_channel(
        guild=ctx["guild"],
        member=ctx["member"],
        game="RONW",
        ign="Soraka",
        class_name="High Priest",
        interaction=ctx["interaction"],
    )
    assert res["dm_sent"] is True
    sent_kwargs = ctx["member"].send.await_args[1]
    sent_embed = sent_kwargs["embed"]
    sent_view = sent_kwargs.get("view")

    assert "Step 1: Register & Sign In on the LUNARIS Website" in sent_embed.description
    assert "1-Click Login / PIN" in sent_embed.description
    assert "Ultimate Skill / Hydra Card / Skel Worker Card" in sent_embed.description
    assert "Step 3: Guild Tools & Essential Channels" in sent_embed.description
    assert sent_view is not None
    link_buttons = [
        item for item in sent_view.children
        if getattr(item, "style", None) == discord.ButtonStyle.link
    ]
    assert len(link_buttons) == 1
    assert link_buttons[0].label == "Open LUNARIS Website"

    desk_embed = profile_mod.build_portal_desk_embed()
    assert "Step 1: How to Register & Sign In" in desk_embed.description
    assert "Step 2: Add Your Character Stats & Toggles" in desk_embed.description
    assert "Step 3: Guild Tools on the Website" in desk_embed.description

    desk_view = profile_mod.MemberPortalDeskView()
    assert desk_view.is_persistent() is True
    desk_links = [
        item for item in desk_view.children
        if getattr(item, "style", None) == discord.ButtonStyle.link
    ]
    assert len(desk_links) == 1
    assert desk_links[0].label == "Open LUNARIS Website"


@pytest.mark.anyio
async def test_purge_bot_dms_for_user_deletes_bot_messages_and_protects_active_roles():
    """
    Verifies purge_bot_dms_for_user:
    1. Deletes bot-authored messages in a departed user's DM channel while leaving user messages untouched.
    2. Skips deletion and returns 0 if the user still holds @Member - RONW, @ROMC Member, or an Officer role.
    """
    bot = MagicMock()
    bot.user = MagicMock()
    bot.user.id = 1556140913510711296

    bot_msg_1 = MagicMock()
    bot_msg_1.id = 1001
    bot_msg_1.author = MagicMock(id=1556140913510711296, bot=True)
    bot_msg_1.delete = AsyncMock()

    user_msg = MagicMock()
    user_msg.id = 1002
    user_msg.author = MagicMock(id=777888999, bot=False)
    user_msg.delete = AsyncMock()

    bot_msg_2 = MagicMock()
    bot_msg_2.id = 1003
    bot_msg_2.author = MagicMock(id=1556140913510711296, bot=True)
    bot_msg_2.delete = AsyncMock()

    async def _fake_history(limit=50):
        for m in (bot_msg_1, user_msg, bot_msg_2):
            yield m

    dm_ch = MagicMock()
    dm_ch.history = _fake_history

    target_user = MagicMock()
    target_user.dm_channel = dm_ch
    bot.get_user = MagicMock(return_value=target_user)

    guild = MagicMock(spec=discord.Guild)

    # Case 1: Protected user (still holds @ROMC Member) -> must NOT delete any DM
    romc_role = MagicMock()
    romc_role.id = 1340143822113476650
    protected_member = MagicMock()
    protected_member.roles = [romc_role]
    guild.get_member = MagicMock(return_value=protected_member)

    skipped_count = await lo.purge_bot_dms_for_user(bot, 777888999, guild=guild, reason="test_protected")
    assert skipped_count == 0
    bot_msg_1.delete.assert_not_called()
    bot_msg_2.delete.assert_not_called()

    # Case 2: Departed user (not in guild / no protected roles) -> deletes bot messages only
    guild.get_member = MagicMock(return_value=None)
    with patch("asyncio.sleep", new=AsyncMock()):
        deleted_count = await lo.purge_bot_dms_for_user(bot, 777888999, guild=guild, reason="left_discord_server")

    assert deleted_count == 2
    bot_msg_1.delete.assert_awaited_once()
    bot_msg_2.delete.assert_awaited_once()
    user_msg.delete.assert_not_called()


