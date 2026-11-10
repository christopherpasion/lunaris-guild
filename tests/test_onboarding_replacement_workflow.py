import unittest
from unittest.mock import MagicMock, patch, AsyncMock
import discord
import cogs.lunaris_onboarding as lo
import database
import config

class TestOnboardingReplacementWorkflow(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.mock_guild = MagicMock(spec=discord.Guild)
        self.mock_guild.id = 1313387745241989181
        self.mock_guild.members = []

        self.ronw_role = MagicMock(spec=discord.Role)
        self.ronw_role.id = 1526892371487227924
        self.ronw_role.name = "Member - RONW"

        # Production guild verified Visitor role ID
        self.visitor_role = MagicMock(spec=discord.Role)
        self.visitor_role.id = 1356638905910296749
        self.visitor_role.name = "Visitor"

        def get_role_side_effect(role_id):
            if role_id == 1526892371487227924:
                return self.ronw_role
            elif role_id == 1356638905910296749:
                return self.visitor_role
            return None

        self.mock_guild.get_role.side_effect = get_role_side_effect

        self.applicant = MagicMock(spec=discord.Member)
        self.applicant.id = 1383795259762278430
        self.applicant.name = "shoebill012"
        self.applicant.mention = "<@1383795259762278430>"
        self.applicant.roles = []
        self.applicant.send = AsyncMock()
        self.applicant.remove_roles = AsyncMock()
        self.applicant.add_roles = AsyncMock()

        self.displaced = MagicMock(spec=discord.Member)
        self.displaced.id = 549440672382582784
        self.displaced.name = "dephota"
        self.displaced.display_name = "FishTea吉"
        self.displaced.mention = "<@549440672382582784>"
        self.displaced.roles = [self.ronw_role]
        self.displaced.remove_roles = AsyncMock()
        self.displaced.add_roles = AsyncMock()

        self.parent_msg = MagicMock(spec=discord.Message)
        self.parent_msg.id = 99887766
        parent_embed = discord.Embed(title="Incoming Application #312")
        self.parent_msg.embeds = [parent_embed]
        self.parent_msg.edit = AsyncMock()

    def test_visitor_role_id_in_production_config(self):
        """Verify that VISITOR_ROLE_ID defaults to the authoritative production guild role ID."""
        self.assertEqual(config.VISITOR_ROLE_ID, 1356638905910296749)

    def test_alias_confirm_replacement_view(self):
        """Confirm ConfirmReplacementView is an alias for AntiMisclickConfirmationView."""
        self.assertIs(lo.ConfirmReplacementView, lo.AntiMisclickConfirmationView)

    async def test_candidate_selection_does_not_finalize_application(self):
        """Candidate selection must NOT prematurely finalize application or modify roster."""
        selector_view = lo.RosterReplacementSelectorView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            occupancy={"occupied_count": 150, "vacant_count": 0, "is_full": True, "members": []}
        )
        confirm_view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )
        embed = confirm_view.build_confirmation_embed()
        self.assertIn("FishTea吉", embed.description)
        self.assertIn("Bellingham", embed.description)
        self.assertIn("Creator", embed.description)
        self.assertIn("High Priest", embed.description)
        self.assertEqual(len(confirm_view.children), 2)
        for b in confirm_view.children:
            self.assertFalse(b.disabled)

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    @patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.get_pg_connection")
    async def test_confirm_replacement_success_workflow(
        self, mock_get_pg, mock_notify, mock_assign_roles, mock_sheets, mock_db
    ):
        """Full replacement workflow executes atomically, edits ephemeral response, and updates parent card."""
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_abc"}
        mock_db.finalize_application_approval.return_value = {"id": 312, "status": "approved"}
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": True})
        mock_assign_roles.return_value = ["@Member - RONW", "@High Priest"]
        mock_notify.return_value = {"success": True, "dm_sent": True, "contact_status": "dm_sent"}

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768  # meowi Discord ID
        mock_interaction.user.mention = "<@233825012019232768>"
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        await confirm_btn.callback(mock_interaction)

        # 1. Sheets replacement called with correct arguments
        mock_sheets.replace_roster_member_async.assert_awaited_once_with(
            old_ign="FishTea吉",
            target_row=92,
            new_member_data={"ign": "Bellingham", "class": "High Priest"},
            officer_name=str(mock_interaction.user)
        )

        # 2. Displaced member demoted to verified Visitor role
        self.displaced.remove_roles.assert_awaited_once_with(self.ronw_role, reason="Replaced in LUNARIS Roster by Bellingham")
        self.displaced.add_roles.assert_awaited_once_with(self.visitor_role, reason="Demoted to Visitor after replacement by Bellingham")

        # 3. New recruit roles assigned and DB finalized with correct reviewer_id
        mock_assign_roles.assert_awaited_once()
        mock_db.finalize_application_approval.assert_called_once_with(
            312, reviewer_id=233825012019232768, claim_token="token_abc", officer_name=str(mock_interaction.user)
        )

        # 4. Ephemeral confirmation view edited safely (NO interaction.message.edit crash)
        mock_interaction.edit_original_response.assert_awaited_once()
        _, edit_kwargs = mock_interaction.edit_original_response.call_args
        self.assertIn("embed", edit_kwargs)
        self.assertEqual(edit_kwargs["embed"].title, "✅ MEMBER REPLACEMENT & ONBOARDING COMPLETE")
        self.assertIn("Demoted to @Visitor", edit_kwargs["embed"].description)
        for b in view.children:
            self.assertTrue(b.disabled)

        # 5. Parent review card updated in #guild-management
        self.parent_msg.edit.assert_awaited_once()
        _, parent_kwargs = self.parent_msg.edit.call_args
        self.assertIn("🎉 APPLICATION APPROVED — LUNARIS (RONW REPLACEMENT)", parent_kwargs["embed"].title)
        self.assertIsNone(parent_kwargs["view"])

        # 6. Success followup sent to officer
        mock_interaction.followup.send.assert_awaited_once()
        self.assertIn("Successfully replaced `FishTea吉` with **Bellingham**", mock_interaction.followup.send.call_args[0][0])

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    async def test_duplicate_confirmation_click_already_approved(self, mock_sheets, mock_db):
        """Duplicate click on already-approved application disables buttons and shows descriptive message."""
        mock_db.claim_application_for_review.return_value = None
        mock_db.get_application_by_id.return_value = {
            "id": 312,
            "status": "approved",
            "ign": "Bellingham",
            "class": "High Priest"
        }

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        await confirm_btn.callback(mock_interaction)

        # Buttons disabled
        for b in view.children:
            self.assertTrue(b.disabled)

        # Original response updated to disable buttons
        mock_interaction.edit_original_response.assert_awaited_once_with(view=view)

        # Sheets replacement was NEVER called
        mock_sheets.replace_roster_member_async.assert_not_called()

        # Followup message sent with accurate text
        mock_interaction.followup.send.assert_awaited_once()
        msg = mock_interaction.followup.send.call_args[0][0]
        self.assertIn("Replacement Already Completed", msg)
        self.assertIn("Application #312", msg)
        self.assertIn("Bellingham", msg)
        self.assertIn("Slot #92", msg)
        self.assertIn("No duplicate replacement was executed", msg)

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    @patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.get_pg_connection")
    async def test_displaced_member_lookup_when_none(
        self, mock_get_pg, mock_notify, mock_assign_roles, mock_sheets, mock_db
    ):
        """When displaced_member_obj is None, looks up user via verified user_id in database and demotes."""
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_xyz"}
        mock_db.finalize_application_approval.return_value = {"id": 312, "status": "approved"}
        mock_db.execute_query.side_effect = [
            {"user_id": 549440672382582784},  # member_profiles
        ]
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": True})
        mock_assign_roles.return_value = ["@Member - RONW"]
        mock_notify.return_value = {"success": True, "dm_sent": True}

        self.mock_guild.get_member.return_value = self.displaced

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=None,  # None from manual text entry
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        await confirm_btn.callback(mock_interaction)

        # Displaced member resolved via verified SQLite user_id and demoted
        self.displaced.remove_roles.assert_awaited_once_with(self.ronw_role, reason="Replaced in LUNARIS Roster by Bellingham")
        self.displaced.add_roles.assert_awaited_once_with(self.visitor_role, reason="Demoted to Visitor after replacement by Bellingham")

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    @patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.get_pg_connection")
    async def test_displaced_member_resolution_rejects_ambiguous_name_matches(
        self, mock_get_pg, mock_notify, mock_assign_roles, mock_sheets, mock_db
    ):
        """Never demote a different guild member who happens to have a matching nickname/display name without a verified ID."""
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_safe"}
        mock_db.finalize_application_approval.return_value = {"id": 312, "status": "approved"}
        # Return None from SQLite and Supabase
        mock_db.execute_query.return_value = None
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": True})
        mock_assign_roles.return_value = ["@Member - RONW"]
        mock_notify.return_value = {"success": True, "dm_sent": True}

        # A random unrelated user with matching nickname in guild
        unrelated_member = MagicMock(spec=discord.Member)
        unrelated_member.id = 999111222
        unrelated_member.display_name = "FishTea吉"
        unrelated_member.remove_roles = AsyncMock()
        unrelated_member.add_roles = AsyncMock()
        self.mock_guild.members = [unrelated_member]

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=None,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        await confirm_btn.callback(mock_interaction)

        # Unrelated member MUST NOT be demoted!
        unrelated_member.remove_roles.assert_not_called()
        unrelated_member.add_roles.assert_not_called()

        # Confirmation embed should note that member was archived without bound Discord ID
        _, edit_kwargs = mock_interaction.edit_original_response.call_args
        self.assertIn("No verified Discord ID", edit_kwargs["embed"].description)

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    @patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.get_pg_connection")
    async def test_displaced_member_safe_when_member_left_discord(
        self, mock_get_pg, mock_notify, mock_assign_roles, mock_sheets, mock_db
    ):
        """Preserves safe behavior when the displaced member has left Discord (NotFound on fetch_member)."""
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_left"}
        mock_db.finalize_application_approval.return_value = {"id": 312, "status": "approved"}
        mock_db.execute_query.side_effect = [{"user_id": 549440672382582784}]
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": True})
        mock_assign_roles.return_value = ["@Member - RONW"]
        mock_notify.return_value = {"success": True, "dm_sent": True}

        # get_member returns None, fetch_member raises NotFound
        self.mock_guild.get_member.return_value = None
        mock_response = MagicMock()
        mock_response.status = 404
        mock_response.reason = "Not Found"
        self.mock_guild.fetch_member = AsyncMock(side_effect=discord.NotFound(mock_response, "Unknown Member"))

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=None,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        # Should not raise exception
        await confirm_btn.callback(mock_interaction)

        # Replacement still completed
        mock_sheets.replace_roster_member_async.assert_awaited_once()
        mock_db.finalize_application_approval.assert_called_once()

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    @patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock)
    @patch("cogs.lunaris_onboarding.get_pg_connection")
    async def test_unsuccessful_discord_message_edit_does_not_undo_completed_replacement(
        self, mock_get_pg, mock_notify, mock_assign_roles, mock_sheets, mock_db
    ):
        """An unsuccessful Discord message edit (e.g. 404, 500) cannot undo or roll back a completed replacement."""
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_edit_err"}
        mock_db.finalize_application_approval.return_value = {"id": 312, "status": "approved"}
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": True})
        mock_assign_roles.return_value = ["@Member - RONW"]
        mock_notify.return_value = {"success": True, "dm_sent": True}

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        # Simulate Discord interaction edit failure
        mock_interaction.edit_original_response = AsyncMock(side_effect=discord.HTTPException(MagicMock(), "Discord Gateway Error"))
        mock_interaction.message = MagicMock()
        mock_interaction.message.edit = AsyncMock(side_effect=discord.NotFound(MagicMock(), "Unknown Message"))
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        # Should not raise exception or rollback
        await confirm_btn.callback(mock_interaction)

        # Roster replacement and database finalization remain 100% completed!
        mock_sheets.replace_roster_member_async.assert_awaited_once()
        mock_db.finalize_application_approval.assert_called_once()
        # No rollback was executed on applicant or displaced member
        self.applicant.remove_roles.assert_not_called()

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    async def test_sheets_failure_releases_claim_to_pending(self, mock_sheets, mock_db):
        """When Sheets update fails, claim is released back to pending and no roles modified."""
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_err"}
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": False, "error": "API quota exceeded"})

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        await confirm_btn.callback(mock_interaction)

        mock_db.release_application_claim.assert_called_once_with(312, reviewer_id=233825012019232768, claim_token="token_err")
        self.displaced.remove_roles.assert_not_called()
        mock_interaction.followup.send.assert_awaited_once()
        self.assertIn("API quota exceeded", mock_interaction.followup.send.call_args[0][0])
        self.assertIn("returned to pending", mock_interaction.followup.send.call_args[0][0])

    @patch("cogs.lunaris_onboarding.database")
    @patch("cogs.lunaris_onboarding.sheets_service")
    @patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock)
    async def test_database_finalization_failure_compensating_rollback(
        self, mock_assign_roles, mock_sheets, mock_db
    ):
        """When database finalization fails after sheets replacement, roles are rolled back and app stays in reviewing."""
        mock_db.DatabaseError = type("DatabaseError", (Exception,), {})
        mock_db.claim_application_for_review.return_value = {"claim_token": "token_fail"}
        mock_sheets.replace_roster_member_async = AsyncMock(return_value={"success": True})

        new_role = MagicMock(spec=discord.Role)
        new_role.id = 999999

        async def mock_assign(*args, **kwargs):
            self.applicant.roles.append(new_role)
            return ["@Member - RONW"]

        mock_assign_roles.side_effect = mock_assign
        mock_db.finalize_application_approval.return_value = None

        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.guild = self.mock_guild
        mock_interaction.user = MagicMock()
        mock_interaction.user.id = 233825012019232768
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        confirm_btn = [c for c in view.children if "Confirm" in getattr(c, "label", "")][0]
        await confirm_btn.callback(mock_interaction)

        self.applicant.remove_roles.assert_awaited_once_with(new_role, reason="Rollback failed onboarding approval")
        self.displaced.add_roles.assert_awaited_with(self.ronw_role, reason="Rollback unfinalized member replacement")
        mock_db.release_application_claim.assert_not_called()
        self.assertIn("remains in 'reviewing' state", mock_interaction.followup.send.call_args[0][0])

    async def test_cancel_button_returns_to_selector_safely(self):
        """Cancel button returns to RosterReplacementSelectorView without touching DB or Sheets."""
        selector_view = MagicMock(spec=lo.RosterReplacementSelectorView)
        view = lo.AntiMisclickConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=312,
            applicant_member=self.applicant,
            game="RONW",
            new_ign="Bellingham",
            new_class="High Priest",
            displaced_ign="FishTea吉",
            displaced_row=92,
            displaced_class="Creator",
            displaced_member_obj=self.displaced,
            selector_view=selector_view
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.response.edit_message = AsyncMock()

        cancel_btn = [c for c in view.children if "Choose a Different" in getattr(c, "label", "")][0]
        await cancel_btn.callback(mock_interaction)

        mock_interaction.response.edit_message.assert_awaited_once()
        _, kwargs = mock_interaction.response.edit_message.call_args
        self.assertIn("Master Roster Maximum Capacity Reached", kwargs["embed"].title)
        self.assertIs(kwargs["view"], selector_view)
