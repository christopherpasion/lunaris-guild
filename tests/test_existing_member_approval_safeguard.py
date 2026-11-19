import os
os.environ["LUNARIS_TEST_MODE"] = "true"
os.environ["ENVIRONMENT"] = "test"

import unittest
from unittest.mock import MagicMock, patch, AsyncMock
import discord

import cogs.lunaris_onboarding as lo
import services.supabase_service as supabase_service
import database

class TestExistingMemberApprovalSafeguard(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.mock_guild = MagicMock(spec=discord.Guild)
        self.mock_guild.id = 1313387745241989181
        self.mock_guild.members = []

        self.ronw_role = MagicMock(spec=discord.Role)
        self.ronw_role.id = 1526892371487227924
        self.ronw_role.name = "Member - RONW"
        self.mock_guild.get_role.return_value = self.ronw_role

        # Applicant: @Leaf (tipsyyyyyyyyyyyyyyyy) applying with IGN Floor, Discord ID 541219461890572288
        self.applicant = MagicMock(spec=discord.Member)
        self.applicant.id = 541219461890572288
        self.applicant.name = "tipsyyyyyyyyyyyyyyyy"
        self.applicant.display_name = "Leaf"
        self.applicant.mention = "<@541219461890572288>"
        self.applicant.roles = []
        self.applicant.send = AsyncMock()
        self.applicant.remove_roles = AsyncMock()
        self.applicant.add_roles = AsyncMock()

        self.mock_guild.get_member.return_value = self.applicant

        # Officer
        self.officer = MagicMock(spec=discord.Member)
        self.officer.id = 123456789012345678
        self.officer.name = "OfficerDan"
        self.officer.mention = "<@123456789012345678>"
        self.officer.guild_permissions = discord.Permissions(administrator=True)

        # Parent review message
        self.parent_msg = MagicMock(spec=discord.Message)
        self.parent_msg.id = 99887766
        parent_embed = discord.Embed(title="Application #317 — LUNARIS (RONW)")
        self.parent_msg.embeds = [parent_embed]
        self.parent_msg.edit = AsyncMock()

        # Floor's exact existing SQL record: Slot 39, DB Row 40, OCCUPIED
        self.existing_floor_member = {
            "id": "1833915b-3cbb-4d31-867b-5d87151c9a90",
            "ign": "Floor",
            "discord_id": None,
            "discord_name": None,
            "class": "High Priest",
            "role": "Healer",
            "status": "Active",
            "rank": "Member",
            "slot_number": 39,
            "db_row": 40,
            "slot_state": "OCCUPIED",
            "previous_igns": [],
            "guild_id": "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
        }

    # =========================================================================
    # 1. Authoritative SQL Lookup Tests (find_existing_member_by_ign)
    # =========================================================================

    def test_find_existing_member_exact_match(self):
        """Verifies exact case-insensitive match locates Floor UUID 1833915b-3cbb-4d31-867b-5d87151c9a90 with Slot 39 / Row 40."""
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [
            (
                "1833915b-3cbb-4d31-867b-5d87151c9a90", "Floor", None, None,
                "High Priest", "Healer", "Active", "Member", 100.0, 0.0, 85.0,
                [], "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0", 39, "OCCUPIED"
            )
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"):
            res = supabase_service.find_existing_member_by_ign("floor")
            self.assertTrue(res["found"])
            self.assertFalse(res["is_ambiguous"])
            self.assertIsNotNone(res["member"])
            self.assertEqual(res["member"]["id"], "1833915b-3cbb-4d31-867b-5d87151c9a90")
            self.assertEqual(res["member"]["ign"], "Floor")
            self.assertEqual(res["member"]["class"], "High Priest")
            self.assertEqual(res["member"]["slot_number"], 39)
            self.assertEqual(res["member"]["db_row"], 40)
            self.assertEqual(res["member"]["slot_state"], "OCCUPIED")

    def test_find_existing_member_alias_match(self):
        """Verifies that an applicant using a previous IGN is resolved to their current member record."""
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [
            (
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "Hambog", "12345", "Hambog#0001",
                "Assassin X", "DPS", "Active", "Member", 95.0, 10.0, 90.0,
                ["KiminoYAWA"], "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0", 50, "OCCUPIED"
            )
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"):
            res = supabase_service.find_existing_member_by_ign("KiminoYAWA")
            self.assertTrue(res["found"])
            self.assertFalse(res["is_ambiguous"])
            self.assertEqual(res["member"]["ign"], "Hambog")
            self.assertIn("KiminoYAWA", res["member"]["previous_igns"])

    def test_find_existing_member_ambiguity_fails_closed(self):
        """Verifies fail-closed behavior when multiple distinct records match without an exact IGN match."""
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [
            ("id-1", "PlayerOne", None, None, "Paladin", "All-Rounder", "Active", "Member", 100.0, 0.0, 0.0, ["SharedAlias"], "g-1", 10, "OCCUPIED"),
            ("id-2", "PlayerTwo", None, None, "Sniper", "DPS", "Active", "Member", 100.0, 0.0, 0.0, ["SharedAlias"], "g-1", 20, "OCCUPIED")
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="g-1"):
            res = supabase_service.find_existing_member_by_ign("SharedAlias")
            self.assertTrue(res["found"])
            self.assertTrue(res["is_ambiguous"])
            self.assertIsNone(res["member"])

    def test_find_existing_member_not_found(self):
        """Verifies that an unknown recruit IGN returns found=False with zero errors."""
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="g-1"):
            res = supabase_service.find_existing_member_by_ign("BrandNewPlayer")
            self.assertFalse(res["found"])
            self.assertFalse(res["is_ambiguous"])
            self.assertIsNone(res["member"])

    # =========================================================================
    # 2. Atomic Database Linking Tests (link_existing_member_discord_id_sql)
    # =========================================================================

    def test_link_unlinked_member_success(self):
        """Verifies unlinked member (Floor) successfully receives exact applicant Discord ID."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [
            None,  # Conflict check: no other member holds this discord_id
            ("1833915b-3cbb-4d31-867b-5d87151c9a90", "Floor", "541219461890572288", "tipsyyyyyyyyyyyyyyyy", "High Priest", "Healer")
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="g-1"):
            res = supabase_service.link_existing_member_discord_id_sql(
                member_id="1833915b-3cbb-4d31-867b-5d87151c9a90",
                discord_id="541219461890572288",
                discord_name="tipsyyyyyyyyyyyyyyyy"
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["member_id"], "1833915b-3cbb-4d31-867b-5d87151c9a90")
            self.assertEqual(res["discord_id"], "541219461890572288")
            mock_conn.commit.assert_called_once()

    def test_link_member_conflicting_discord_link_fails_closed(self):
        """Verifies member already linked to a different Discord account cannot be overwritten."""
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [
            None,  # No other member has this discord_id
            None,  # UPDATE returned 0 rows because discord_id already set to something else
            ("1833915b-3cbb-4d31-867b-5d87151c9a90", "Floor", "999999999999999999")  # Current state query
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="g-1"):
            res = supabase_service.link_existing_member_discord_id_sql(
                member_id="1833915b-3cbb-4d31-867b-5d87151c9a90",
                discord_id="541219461890572288",
                discord_name="tipsyyyyyyyyyyyyyyyy"
            )
            self.assertFalse(res["success"])
            self.assertIn("already linked to Discord ID", res["error"])

    def test_link_member_applicant_discord_id_already_taken_fails_closed(self):
        """Verifies that if applicant's Discord ID is already linked to another member, it fails closed."""
        mock_cur = MagicMock()
        mock_cur.fetchone.return_value = ("other-uuid", "Ganzo")  # Conflict check finds Ganzo already has this ID
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="g-1"):
            res = supabase_service.link_existing_member_discord_id_sql(
                member_id="1833915b-3cbb-4d31-867b-5d87151c9a90",
                discord_id="541219461890572288",
                discord_name="tipsyyyyyyyyyyyyyyyy"
            )
            self.assertFalse(res["success"])
            self.assertIn("already linked to member 'Ganzo'", res["error"])

    def test_link_member_allow_rebind_and_reactivate_success(self):
        """
        Explicit officer rebind (allow_rebind=True, reactivate_status='Active') migrates an
        Inactive member (Heiz666) from their old Discord ID to their new Discord ID,
        reactivates status, and cascades to active auction_requests & calamity_zone_queue.
        """
        mock_cur = MagicMock()
        mock_cur.fetchone.side_effect = [
            None,  # Conflict check: no other member holds new discord_id
            ("287faf97-6b76-437d-8725-6249962f16dd", "Heiz666", "1082889557600632913", "Inactive"),
            ("287faf97-6b76-437d-8725-6249962f16dd", "Heiz666", "1552618751713878090", "rzieh", "High Wizard", "DPS"),
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with patch("services.supabase_service.get_pg_connection", return_value=mock_conn), \
             patch("services.supabase_service.get_guild_id", return_value="g-1"):
            res = supabase_service.link_existing_member_discord_id_sql(
                member_id="287faf97-6b76-437d-8725-6249962f16dd",
                discord_id="1552618751713878090",
                discord_name="rzieh",
                allow_rebind=True,
                reactivate_status="Active",
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["discord_id"], "1552618751713878090")
            self.assertEqual(res["previous_discord_id"], "1082889557600632913")
            self.assertTrue(res["reactivated"])
            sql_calls = [call[0][0] for call in mock_cur.execute.call_args_list]
            self.assertTrue(any("UPDATE public.auction_requests" in sql for sql in sql_calls))
            self.assertTrue(any("UPDATE public.calamity_zone_queue" in sql for sql in sql_calls))
            mock_conn.commit.assert_called_once()

    # =========================================================================
    # 3. Discord Approve Application Handler Interception
    # =========================================================================

    async def test_approve_btn_intercepts_existing_member_and_retains_claim(self):
        """
        When recruit IGN matches existing member Floor (Application #317),
        approve_btn MUST:
        - Present ExistingMemberConfirmationView
        - Display Slot #39 (DB Row 40)
        - Retain the review claim (does NOT release it)
        - MUST NOT call sheets_service.add_new_roster_member_at_row_async
        """
        review_view = lo.LunarisRecruiterReviewView(
            app_id=317,
            applicant_id=541219461890572288,
            ign="Floor",
            class_name="High Priest",
            game="RONW"
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.guild = self.mock_guild
        mock_interaction.message = self.parent_msg
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.followup.send = AsyncMock()

        mock_claim = {"claim_token": "token-123"}

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.claim_application_for_review", return_value=mock_claim), \
             patch("database.release_application_claim") as mock_release, \
             patch("cogs.lunaris_onboarding.find_existing_member_by_ign", return_value={"found": True, "member": self.existing_floor_member, "is_ambiguous": False}), \
             patch("services.sheets.add_new_roster_member_at_row_async") as mock_sheets_add:

            await review_view.approve_btn.callback(mock_interaction)

            # 1. Sheets add MUST NOT be called!
            mock_sheets_add.assert_not_called()

            # 2. Claim MUST NOT be released (retained for concurrency safety)
            mock_release.assert_not_called()

            # 3. Followup send must be called with ExistingMemberConfirmationView
            mock_interaction.followup.send.assert_called_once()
            call_kwargs = mock_interaction.followup.send.call_args[1]
            self.assertIn("view", call_kwargs)
            self.assertIsInstance(call_kwargs["view"], lo.ExistingMemberConfirmationView)
            self.assertTrue(call_kwargs.get("ephemeral"))

            # 4. Confirm view retains claim ownership
            view = call_kwargs["view"]
            self.assertEqual(view.claim_token, "token-123")
            self.assertEqual(view.officer_id, self.officer.id)

            # 5. Embed mentions Floor, UUID, and exact Slot #39 (DB Row 40)
            embed = call_kwargs["embed"]
            self.assertIn("1833915b-3cbb-4d31-867b-5d87151c9a90", embed.description)
            self.assertIn("Floor", embed.description)
            self.assertIn("Slot #39 (DB Row 40)", embed.description)

    async def test_approve_btn_fails_closed_on_ambiguous_ign(self):
        """When an applicant IGN matches ambiguously, approval blocks and releases claim back to pending."""
        review_view = lo.LunarisRecruiterReviewView(
            app_id=318,
            applicant_id=541219461890572288,
            ign="AmbiguousPlayer",
            class_name="High Priest",
            game="RONW"
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.guild = self.mock_guild
        mock_interaction.message = self.parent_msg
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.followup.send = AsyncMock()

        mock_claim = {"claim_token": "token-123"}

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.claim_application_for_review", return_value=mock_claim), \
             patch("database.release_application_claim") as mock_release, \
             patch("cogs.lunaris_onboarding.find_existing_member_by_ign", return_value={"found": True, "member": None, "is_ambiguous": True}), \
             patch("services.sheets.add_new_roster_member_at_row_async") as mock_sheets_add:

            await review_view.approve_btn.callback(mock_interaction)

            mock_sheets_add.assert_not_called()
            mock_release.assert_called_once_with(318, reviewer_id=self.officer.id, claim_token="token-123")
            call_args = mock_interaction.followup.send.call_args
            self.assertIn("Ambiguous Identity", call_args[0][0])

    # =========================================================================
    # 4. ExistingMemberConfirmationView Callback Tests
    # =========================================================================

    async def test_confirmation_view_yes_same_player_links_and_approves(self):
        """
        Clicking 'YES — Same Player':
        - Validates claim ownership and applicant ID binding at write boundary.
        - Links Discord ID 541219461890572288 to existing Floor record atomically.
        - Preserves UUID 1833915b-3cbb-4d31-867b-5d87151c9a90, Slot 39 / DB Row 40.
        - Does NOT add Google Sheets row.
        - Assigns roles and finalizes approval.
        """
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-same-456",
            officer_id=self.officer.id
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.guild = self.mock_guild
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        app_in_db = {
            "id": 317,
            "user_id": 541219461890572288,
            "status": "reviewing",
            "claim_token": "token-same-456",
            "reviewer_id": self.officer.id
        }

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.get_application_by_id", return_value=app_in_db), \
             patch("services.supabase_service.get_member_by_discord_id", return_value=None), \
             patch("cogs.lunaris_onboarding.link_existing_member_discord_id_sql", return_value={"success": True, "member_id": "1833915b-3cbb-4d31-867b-5d87151c9a90"}) as mock_link, \
             patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock, return_value=["Member - RONW", "High Priest"]), \
             patch("database.finalize_application_approval", return_value=True) as mock_finalize, \
             patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock, return_value={"dm_sent": True}), \
             patch("services.sheets.add_new_roster_member_at_row_async") as mock_sheets_add:

            await confirm_view.confirm_same_btn.callback(mock_interaction)

            # 1. Zero Sheets touch
            mock_sheets_add.assert_not_called()

            # 2. Database linking called with Floor's UUID and Leaf's exact Discord ID
            mock_link.assert_called_once_with(
                member_id="1833915b-3cbb-4d31-867b-5d87151c9a90",
                discord_id="541219461890572288",
                discord_name="tipsyyyyyyyyyyyyyyyy",
                guild_id="0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
            )

            # 3. Finalized in application database
            mock_finalize.assert_called_once_with(
                317,
                reviewer_id=self.officer.id,
                claim_token="token-same-456",
                officer_name=str(self.officer)
            )

            # 4. Parent message edited with confirmation and Slot #39 (DB Row 40)
            self.parent_msg.edit.assert_called_once()
            parent_call_kwargs = self.parent_msg.edit.call_args[1]
            updated_embed = parent_call_kwargs["embed"]
            self.assertIn("EXISTING MEMBER LINKED", updated_embed.title)
            self.assertIn("1833915b-3cbb-4d31-867b-5d87151c9a90", updated_embed.fields[0].value)
            self.assertIn("Slot #39 (DB Row 40)", updated_embed.fields[0].value)

            # 5. Officer notified
            mock_interaction.followup.send.assert_called_once()
            self.assertIn("Identity Confirmed & Linked", mock_interaction.followup.send.call_args[0][0])

    async def test_confirmation_view_applicant_id_mismatch_fails_closed(self):
        """Verifies that an applicant ID mismatch against application database fails closed."""
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-same-456",
            officer_id=self.officer.id
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.followup.send = AsyncMock()

        # Database stored user_id is DIFFERENT from applicant.id (541219461890572288)
        app_in_db = {
            "id": 317,
            "user_id": 999999999999999999,
            "status": "reviewing",
            "claim_token": "token-same-456",
            "reviewer_id": self.officer.id
        }

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.get_application_by_id", return_value=app_in_db), \
             patch("database.release_application_claim") as mock_release, \
             patch("cogs.lunaris_onboarding.link_existing_member_discord_id_sql") as mock_link:

            await confirm_view.confirm_same_btn.callback(mock_interaction)

            mock_link.assert_not_called()
            mock_release.assert_called_once_with(317, reviewer_id=self.officer.id, claim_token="token-same-456")
            call_msg = mock_interaction.followup.send.call_args[0][0]
            self.assertIn("Applicant Verification Mismatch", call_msg)

    async def test_confirmation_view_claim_lost_at_write_boundary(self):
        """Verifies that if another officer intervened or claim was lost, action is aborted."""
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-stale",
            officer_id=self.officer.id
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        # Application in DB is no longer reviewing under token-stale
        app_in_db = {
            "id": 317,
            "user_id": 541219461890572288,
            "status": "pending",
            "claim_token": "",
            "reviewer_id": 0
        }

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.get_application_by_id", return_value=app_in_db), \
             patch("cogs.lunaris_onboarding.link_existing_member_discord_id_sql") as mock_link:

            await confirm_view.confirm_same_btn.callback(mock_interaction)

            mock_link.assert_not_called()
            call_msg = mock_interaction.followup.send.call_args[0][0]
            self.assertIn("no longer locked under your review", call_msg)

    async def test_confirmation_view_role_failure_preserves_sql_link(self):
        """
        When Discord role assignment fails after database link:
        - SQL link is PRESERVED (not rolled back).
        - Pre-existing roles are NOT revoked.
        - Officer notes record partial onboarding completion.
        - Application claim is released back to pending for safe idempotent retry.
        - Application approval is NOT marked completed.
        """
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-same-456",
            officer_id=self.officer.id
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.guild = self.mock_guild
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.followup.send = AsyncMock()

        app_in_db = {
            "id": 317,
            "user_id": 541219461890572288,
            "status": "reviewing",
            "claim_token": "token-same-456",
            "reviewer_id": self.officer.id
        }

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.get_application_by_id", return_value=app_in_db), \
             patch("services.supabase_service.get_member_by_discord_id", return_value=None), \
             patch("cogs.lunaris_onboarding.link_existing_member_discord_id_sql", return_value={"success": True, "member_id": "1833915b-3cbb-4d31-867b-5d87151c9a90"}) as mock_link, \
             patch("cogs.lunaris_onboarding.assign_applicant_roles", new_callable=AsyncMock, side_effect=discord.Forbidden(MagicMock(), "Missing Permissions")), \
             patch("database.update_officer_notes") as mock_notes, \
             patch("database.release_application_claim") as mock_release, \
             patch("database.finalize_application_approval") as mock_finalize:

            await confirm_view.confirm_same_btn.callback(mock_interaction)

            # 1. SQL link WAS called and preserved
            mock_link.assert_called_once()

            # 2. Final approval WAS NOT called
            mock_finalize.assert_not_called()

            # 3. Officer notes recorded partial completion
            mock_notes.assert_called_once()
            self.assertIn("PARTIAL ONBOARDING", mock_notes.call_args[0][1])

            # 4. Claim was released back to pending for safe idempotent retry
            mock_release.assert_called_once_with(317, reviewer_id=self.officer.id, claim_token="token-same-456")

            # 5. Followup alerts officer of partial completion
            call_msg = mock_interaction.followup.send.call_args[0][0]
            self.assertIn("Partial Onboarding Completion", call_msg)
            self.assertIn("preserved", call_msg)

    async def test_confirmation_view_no_different_player_blocks_duplicate_and_releases_claim(self):
        """
        Clicking 'NO — Different Player':
        - Releases claim back to pending.
        - Blocks duplicate creation.
        - Application remains in pending status.
        - Leaves Sheets and SQL completely untouched.
        """
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-diff-789",
            officer_id=self.officer.id
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.response.edit_message = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.release_application_claim") as mock_release, \
             patch("services.sheets.add_new_roster_member_at_row_async") as mock_sheets_add, \
             patch("services.supabase_service.link_existing_member_discord_id_sql") as mock_link, \
             patch("database.finalize_application_approval") as mock_finalize:

            await confirm_view.confirm_diff_btn.callback(mock_interaction)

            # Claim released back to pending
            mock_release.assert_called_once_with(317, reviewer_id=self.officer.id, claim_token="token-diff-789")

            mock_sheets_add.assert_not_called()
            mock_link.assert_not_called()
            mock_finalize.assert_not_called()

            # Followup notifies that duplicate creation was blocked
            mock_interaction.followup.send.assert_called_once()
            call_msg = mock_interaction.followup.send.call_args[0][0]
            self.assertIn("Duplicate Creation Blocked", call_msg)
            self.assertIn("Pending", call_msg)

    async def test_confirmation_view_cancel_releases_claim_and_makes_zero_changes(self):
        """
        Clicking 'Cancel':
        - Releases claim back to pending.
        - Makes zero changes to any database or sheet.
        """
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-cancel-111",
            officer_id=self.officer.id
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.response.edit_message = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.release_application_claim") as mock_release, \
             patch("services.sheets.add_new_roster_member_at_row_async") as mock_sheets_add, \
             patch("services.supabase_service.link_existing_member_discord_id_sql") as mock_link, \
             patch("database.finalize_application_approval") as mock_finalize:

            await confirm_view.cancel_btn.callback(mock_interaction)

            # Claim released back to pending
            mock_release.assert_called_once_with(317, reviewer_id=self.officer.id, claim_token="token-cancel-111")

            mock_sheets_add.assert_not_called()
            mock_link.assert_not_called()
            mock_finalize.assert_not_called()

            mock_interaction.followup.send.assert_called_once()
            self.assertIn("cancelled", mock_interaction.followup.send.call_args[0][0])

    async def test_confirmation_view_timeout_releases_claim(self):
        """Timing out releases the claim back to pending, and suppresses release log when already finalized."""
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-timeout-222",
            officer_id=self.officer.id
        )

        with patch("database.release_application_claim", return_value=True) as mock_release:
            await confirm_view.on_timeout()
            mock_release.assert_called_once_with(317, reviewer_id=self.officer.id, claim_token="token-timeout-222")

        with patch("database.release_application_claim", return_value=False) as mock_release_noop, \
             patch.object(lo.logger, "info") as mock_info:
            await confirm_view.on_timeout()
            mock_release_noop.assert_called_once_with(317, reviewer_id=self.officer.id, claim_token="token-timeout-222")
            mock_info.assert_not_called()

    async def test_confirmation_view_access_denied_for_non_officer(self):
        """Verifies unauthorized non-officer cannot interact with confirmation view."""
        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=317,
            applicant_member=self.applicant,
            game="RONW",
            ign="Floor",
            class_name="High Priest",
            existing_member=self.existing_floor_member,
            officer=self.officer,
            claim_token="token-123",
            officer_id=self.officer.id
        )

        unauthorized_user = MagicMock(spec=discord.Member)
        unauthorized_user.id = 999
        unauthorized_user.guild_permissions = discord.Permissions(send_messages=True)

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = unauthorized_user
        mock_interaction.response.send_message = AsyncMock()

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=False):
            allowed = await confirm_view.interaction_check(mock_interaction)
            self.assertFalse(allowed)
            mock_interaction.response.send_message.assert_called_once()
            self.assertIn("Access Denied", mock_interaction.response.send_message.call_args[0][0])

    async def test_confirmation_view_yes_same_player_rebinds_existing_discord_id_and_reactivates(self):
        """
        When existing member (e.g. Heiz666) is Inactive and linked to a lost old Discord account,
        clicking 'YES — Same Player' rebinds to the applicant's new Discord ID, reactivates Active
        status, migrates SQLite cache, and approves Application #3 cleanly.
        """
        existing_heiz = {
            "id": "287faf97-6b76-437d-8725-6249962f16dd",
            "ign": "Heiz666",
            "discord_id": "1082889557600632913",
            "discord_name": "heiz5800",
            "class": "High Wizard",
            "role": "DPS",
            "status": "Inactive",
            "rank": "Member",
            "slot_number": 77,
            "db_row": 78,
            "guild_id": "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
        }
        new_applicant = MagicMock(spec=discord.Member)
        new_applicant.id = 1552618751713878090
        new_applicant.name = "rzieh"
        new_applicant.display_name = "Heiz666"
        new_applicant.mention = "<@1552618751713878090>"
        new_applicant.roles = []

        confirm_view = lo.ExistingMemberConfirmationView(
            parent_review_msg=self.parent_msg,
            app_id=3,
            applicant_member=new_applicant,
            game="RONW",
            ign="Heiz666",
            class_name="High Wizard",
            existing_member=existing_heiz,
            officer=self.officer,
            claim_token="token-rebind-3",
            officer_id=self.officer.id,
        )

        mock_interaction = MagicMock(spec=discord.Interaction)
        mock_interaction.user = self.officer
        mock_interaction.guild = self.mock_guild
        self.mock_guild.get_member.return_value = None
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.response.is_done.return_value = False
        mock_interaction.edit_original_response = AsyncMock()
        mock_interaction.followup.send = AsyncMock()

        app_in_db = {
            "id": 3,
            "user_id": 1552618751713878090,
            "status": "reviewing",
            "claim_token": "token-rebind-3",
            "reviewer_id": self.officer.id,
        }

        call_sequence = []

        def record_set_setting(key, val):
            call_sequence.append(("set_setting", key, val))

        async def record_assign_roles(**kwargs):
            call_sequence.append(("assign_applicant_roles", kwargs.get("ign")))
            return ["Member - RONW", "High Wizard"]

        with patch("cogs.lunaris_onboarding.is_recruiter_or_officer", return_value=True), \
             patch("database.get_application_by_id", return_value=app_in_db), \
             patch("services.supabase_service.get_member_by_discord_id", return_value=None), \
             patch("cogs.lunaris_onboarding.link_existing_member_discord_id_sql", return_value={"success": True, "member_id": "287faf97-6b76-437d-8725-6249962f16dd", "previous_discord_id": "1082889557600632913", "reactivated": True}) as mock_link, \
             patch("database.set_setting", side_effect=record_set_setting) as mock_set_setting, \
             patch("services.supabase_service.assign_roster_slot_sql", return_value={"success": True, "slot_number": 77, "sheet_row": 78}) as mock_assign_slot, \
             patch("services.roster_reconciliation.trigger_roster_sync_event", new_callable=AsyncMock) as mock_sync_event, \
             patch("database.execute_query"), \
             patch("cogs.lunaris_onboarding.assign_applicant_roles", side_effect=record_assign_roles), \
             patch("database.finalize_application_approval", return_value=True) as mock_finalize, \
             patch("cogs.lunaris_onboarding.notify_recruit_via_dm_or_channel", new_callable=AsyncMock, return_value={"dm_sent": True}):

            await confirm_view.confirm_same_btn.callback(mock_interaction)

            mock_link.assert_called_once_with(
                member_id="287faf97-6b76-437d-8725-6249962f16dd",
                discord_id="1552618751713878090",
                discord_name="rzieh",
                guild_id="0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
                allow_rebind=True,
                reactivate_status="Active",
            )
            mock_set_setting.assert_called_once_with("user_ign_map_1552618751713878090", "Heiz666")
            mock_assign_slot.assert_called_once_with(
                "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
                "287faf97-6b76-437d-8725-6249962f16dd",
            )
            self.assertEqual(
                call_sequence,
                [
                    ("set_setting", "user_ign_map_1552618751713878090", "Heiz666"),
                    ("assign_applicant_roles", "Heiz666"),
                ],
            )
            mock_finalize.assert_called_once()
            mock_sync_event.assert_called_once_with(
                "existing_member_linked",
                {"ign": "Heiz666", "member_id": "287faf97-6b76-437d-8725-6249962f16dd"},
            )
            self.assertTrue(confirm_view.is_finished())
            self.assertIn("Identity Confirmed & Linked", mock_interaction.followup.send.call_args[0][0])

if __name__ == "__main__":
    unittest.main()
