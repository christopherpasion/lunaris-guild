import unittest
from unittest.mock import MagicMock, patch, AsyncMock
import services.sheets as sheets_service
import cogs.lunaris_onboarding as lo

class TestOnboardingReplacement(unittest.TestCase):

    def test_roster_occupancy_under_150(self):
        # 10 members, row 12 is first empty row
        mock_raw_rows = [["Member" + str(i), "High Wizard", "", ""] for i in range(10)]
        while len(mock_raw_rows) < 150:
            mock_raw_rows.append(["", "", "", ""])

        mock_sh = MagicMock()
        mock_ws = MagicMock()
        mock_ws.get_values.return_value = mock_raw_rows
        mock_sh.worksheet.return_value = mock_ws

        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_sh

        with patch("services.sheets.get_gspread_client", return_value=mock_client), \
             patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 10, "vacant_count": 140, "is_full": False}), \
             patch("services.supabase_service.get_all_active_members_sql", return_value=[{"ign": f"Member{i}"} for i in range(10)]):
            res = sheets_service.get_roster_occupancy("dummy_sheet_id")
            self.assertTrue(res["success"])
            self.assertEqual(res["occupied_count"], 10)
            self.assertEqual(res["vacant_count"], 140)
            self.assertFalse(res["is_full"])
            self.assertEqual(res["first_empty_row"], 12)

    def test_roster_occupancy_full_150(self):
        # Exactly 150 members
        mock_raw_rows = [["Member" + str(i), "Lord Knight", "", ""] for i in range(150)]

        mock_sh = MagicMock()
        mock_ws = MagicMock()
        mock_ws.get_values.return_value = mock_raw_rows
        mock_sh.worksheet.return_value = mock_ws

        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_sh

        with patch("services.sheets.get_gspread_client", return_value=mock_client), \
             patch("services.supabase_service.get_sql_roster_capacity", return_value={"success": True, "active_count": 150, "vacant_count": 0, "is_full": True}), \
             patch("services.supabase_service.get_all_active_members_sql", return_value=[{"ign": f"Member{i}"} for i in range(150)]):
            res = sheets_service.get_roster_occupancy("dummy_sheet_id")
            self.assertTrue(res["success"])
            self.assertEqual(res["occupied_count"], 150)
            self.assertEqual(res["vacant_count"], 0)
            self.assertTrue(res["is_full"])
            self.assertIsNone(res["first_empty_row"])

    def test_fuzzy_match_roster_member(self):
        mock_occupancy = {
            "success": True,
            "members": [
                {"row": 42, "ign": "Koreanimport", "class": "Paladin"},
                {"row": 88, "ign": "†Zero†", "class": "High Wizard"},
                {"row": 95, "ign": "ShadowHunter", "class": "Sniper"},
                {"row": 110, "ign": "Zerox", "class": "Lord Knight"}
            ]
        }

        with patch("services.sheets.get_roster_occupancy", return_value=mock_occupancy):
            # Test typo
            matches = sheets_service.fuzzy_match_roster_member("koreanimpot")
            self.assertGreaterEqual(len(matches), 1)
            self.assertEqual(matches[0]["ign"], "Koreanimport")
            self.assertEqual(matches[0]["row"], 42)

            # Test symbol stripping & matching
            matches_zero = sheets_service.fuzzy_match_roster_member("zero")
            self.assertGreaterEqual(len(matches_zero), 1)
            igns = [m["ign"] for m in matches_zero]
            self.assertIn("†Zero†", igns)

    def test_replace_roster_member_payload_and_ghost_stats_wipe(self):
        mock_sh = MagicMock()
        mock_db_ws = MagicMock()
        mock_archive_ws = MagicMock()
        mock_gl_ws = MagicMock()
        mock_auc_ws = MagicMock()

        # Existing row 45 data has stats (Col A=IGN, Col B=CLASS, Col C=GEAR RATING, Col D=BUILD, Col E=TITLE, Col F=PILOT, Col G=ROLE)
        mock_db_ws.get_values.return_value = [[
            "OldVeteran", "Paladin", "95000", "Tank Build", "Pathfinder IV", "OldPilot", "UTILITY",
            "500000", "12000", "5000", "8000", "6000", "50%", "20%", "45%", "15%",
            "", "", "", "", "", "", "", "", "", "62", "60", "58"
        ]]

        mock_db_ws.title = "DB"
        mock_archive_ws.title = "ARCHIVE"
        mock_gl_ws.title = "GL"
        mock_gl_ws.get_all_values.return_value = [["OldVeteran", "OtherPlayer"]]
        mock_auc_ws.title = "Guild Auction"
        mock_auc_ws.get_all_values.return_value = [["Item", "Bidder", "Price"], ["Item 1", "OldVeteran", "100"]]

        def mock_worksheet(name):
            n = name.lower()
            if n == "db":
                return mock_db_ws
            elif n == "archive":
                return mock_archive_ws
            elif n in ("gl", "lineup"):
                return mock_gl_ws
            elif n == "guild auction":
                return mock_auc_ws
            return MagicMock()

        mock_sh.worksheet.side_effect = mock_worksheet
        mock_sh.worksheets.return_value = [mock_db_ws, mock_archive_ws, mock_gl_ws, mock_auc_ws]

        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_sh

        new_data = {
            "ign": "NewRecruit",
            "class": "High Wizard"
        }

        with patch("services.sheets.get_gspread_client", return_value=mock_client), \
             patch("services.sheets.clear_sheet_mapping_cache"):
            res = sheets_service.replace_roster_member("OldVeteran", 45, new_data, officer_name="LeadRecruiter")

            self.assertTrue(res["success"])
            self.assertEqual(res["old_ign"], "OldVeteran")
            self.assertEqual(res["new_ign"], "NewRecruit")

            # Verify batch_update was called on db_ws to write new data and blank out stats
            self.assertTrue(mock_db_ws.batch_update.called)
            updates = mock_db_ws.batch_update.call_args[0][0]
            # Check range A45:G45 has new IGN and Class in Col B, and empty gear, build, title, pilot, role
            a_g_update = next(u for u in updates if u["range"] == "A45:G45")
            self.assertEqual(a_g_update["values"][0][0], "NewRecruit")
            self.assertEqual(a_g_update["values"][0][1], "High Wizard") # New Class in Col B
            self.assertEqual(a_g_update["values"][0][2], "") # Gear Rating wiped
            self.assertEqual(a_g_update["values"][0][3], "") # Build wiped
            self.assertEqual(a_g_update["values"][0][4], "") # Title wiped

            # Check range H45:P45 (combat stats) is blanked
            stats_update = next(u for u in updates if u["range"] == "H45:P45")
            self.assertEqual(stats_update["values"][0], ["", "", "", "", "", "", "", "", ""])

            # Check range Z45:AB45 (enhancements) is blanked
            enh_update = next(u for u in updates if u["range"] == "Z45:AB45")
            self.assertEqual(enh_update["values"][0], ["", "", ""])

            # Verify archive tab was appended to
            self.assertTrue(mock_archive_ws.append_row.called)

            # Verify GL party boxes and Auction bids were cleaned
            self.assertTrue(mock_gl_ws.batch_update.called)
            self.assertTrue(mock_auc_ws.batch_update.called)

    def test_recruiter_permission_check(self):
        # Admin member
        admin_member = MagicMock()
        admin_member.guild_permissions.administrator = True
        self.assertTrue(lo.is_recruiter_or_officer(admin_member))

        # Member with recruiter role
        recruiter_role = MagicMock()
        recruiter_role.id = 1559808903665946634
        recruiter_role.name = "RONW - Recruiter"
        recruiter_member = MagicMock()
        recruiter_member.guild_permissions.administrator = False
        recruiter_member.roles = [recruiter_role]
        self.assertTrue(lo.is_recruiter_or_officer(recruiter_member))

        # Normal member
        normal_role = MagicMock()
        normal_role.id = 999999
        normal_role.name = "Visitor"
        normal_member = MagicMock()
        normal_member.guild_permissions.administrator = False
        normal_member.roles = [normal_role]
        self.assertFalse(lo.is_recruiter_or_officer(normal_member))

    async def async_test_role_assignment_romc_vs_ronw(self):
        guild = MagicMock()
        member = MagicMock()
        member.roles = []
        member.add_roles = AsyncMock()
        member.edit = AsyncMock()

        romc_role = MagicMock()
        romc_role.id = 1340143822113476650
        romc_role.name = "Member - ROMC"

        ronw_role = MagicMock()
        ronw_role.id = 1526892371487227924
        ronw_role.name = "Member - RONW"

        hw_role = MagicMock()
        hw_role.id = 55555
        hw_role.name = "High Wizard"

        def get_role_mock(rid):
            if rid == 1340143822113476650:
                return romc_role
            elif rid == 1526892371487227924:
                return ronw_role
            return None

        guild.get_role.side_effect = get_role_mock
        guild.roles = [romc_role, ronw_role, hw_role]

        # 1. ROMC assignment
        res_romc = await lo.assign_applicant_roles(guild, member, game="ROMC", class_name="High Wizard", ign="RomcHero")
        self.assertIn("Member - ROMC", res_romc)
        self.assertIn("High Wizard", res_romc)
        member.edit.assert_called_with(nick="RomcHero", reason="LUNARIS Onboarding IGN Sync")

        # 2. RONW assignment
        member.edit.reset_mock()
        res_ronw = await lo.assign_applicant_roles(guild, member, game="RONW", class_name="High Wizard", ign="RonwHero")
        self.assertIn("Member - RONW", res_ronw)
        self.assertIn("High Wizard", res_ronw)
        member.edit.assert_called_with(nick="RonwHero", reason="LUNARIS Onboarding IGN Sync")

    def test_role_assignment_romc_vs_ronw(self):
        import asyncio
        asyncio.run(self.async_test_role_assignment_romc_vs_ronw())

    def test_class_custom_emoji_resolution(self):
        # Verify core classes resolve to official custom guild emojis
        expected_mappings = {
            "Lord Knight": (1556167006279962695, "knight"),
            "Paladin": (1556167007815204935, "crusader"),
            "High Wizard": (1556167010222739477, "wizard"),
            "Professor": (1558548705374634045, "prof"),
            "Druid": (1556167012097589340, "kanos"),
            "High Priest": (1556167014488346634, "priest"),
            "Champion": (1556167016803733525, "monk"),
            "Whitesmith": (1556167020431675403, "blacksmith"),
            "Creator": (1556167022558187522, "alchemist"),
            "Sniper": (1556167024848412672, "hunter"),
            "Bard": (1556167026752618496, "bard"),
            "Clown": (1556167026752618496, "bard"),
            "Gypsy": (1556167029814202388, "dancer"),
            "Assassin Cross": (1556167031756165152, "assassin"),
            "Stalker": (1558548709657022575, "stalker"),
            "Rebel": (1556167033706774641, "rebel"),
        }

        for c_name, (expected_id, expected_emoji_name) in expected_mappings.items():
            pe = lo.get_class_partial_emoji(c_name)
            self.assertIsNotNone(pe, f"Missing emoji mapping for {c_name}")
            self.assertEqual(pe.id, expected_id, f"ID mismatch for {c_name}")
            self.assertEqual(pe.name, expected_emoji_name, f"Name mismatch for {c_name}")

            # Verify markdown string
            m_str = lo.get_class_emoji_str(c_name)
            self.assertEqual(m_str, f"<:{expected_emoji_name}:{expected_id}>")

    def test_class_select_options_have_custom_emojis(self):
        select = lo.ClassSelect(game="RONW", classes_list=lo.RONW_CLASSES)
        self.assertEqual(len(select.options), len(lo.RONW_CLASSES))
        for opt in select.options:
            self.assertIsNotNone(opt.emoji)
            self.assertIsInstance(opt.emoji, lo.discord.PartialEmoji)
            self.assertIsNotNone(opt.emoji.id)

    def test_recruiter_review_view_stateless_extraction(self):
        # Verify that LunarisRecruiterReviewView does not leak applicant state across sequential interactions
        import asyncio

        async def _test():
            view = lo.LunarisRecruiterReviewView()

            # Mock interaction 1 (Timocci, App ID 300)
            mock_inter_1 = MagicMock()
            mock_emb_1 = MagicMock()
            mock_emb_1.footer.text = "Application ID: 300 • Game: RONW"
            mock_inter_1.message.embeds = [mock_emb_1]

            # Mock interaction 2 (Rembert, App ID 299)
            mock_inter_2 = MagicMock()
            mock_emb_2 = MagicMock()
            mock_emb_2.footer.text = "Application ID: 299 • Game: RONW"
            mock_inter_2.message.embeds = [mock_emb_2]

            def mock_query(sql, params, fetch_one=False):
                app_id = params[0]
                if app_id == 300:
                    return {"user_id": 614394082340634624, "ign": "Timocci", "current_class": "High Wizard", "game_profile_name": "RONW"}
                elif app_id == 299:
                    return {"user_id": 1107544010303737936, "ign": "Rembert", "current_class": "High Priest", "game_profile_name": "RONW"}
                return None

            with patch("cogs.lunaris_onboarding.database.execute_query", side_effect=mock_query):
                res1 = view._extract_application(mock_inter_1)
                self.assertIsNotNone(res1)
                self.assertEqual(res1["ign"], "Timocci")
                self.assertEqual(res1["app_id"], 300)

                # View internal state must NOT bleed into interaction 2
                res2 = view._extract_application(mock_inter_2)
                self.assertIsNotNone(res2)
                self.assertEqual(res2["ign"], "Rembert")
                self.assertEqual(res2["app_id"], 299)
                self.assertEqual(res2["class_name"], "High Priest")

        asyncio.run(_test())

    def test_resolve_displaced_member_authoritative_profile(self):
        # User profile maps Discord ID directly to IGN
        mock_user = MagicMock(spec=lo.discord.Member)
        mock_user.id = 549440672382582784
        mock_user.name = "dephota"
        mock_user.display_name = "FishTea吉"

        occupancy = [
            {"row": 92, "ign": "FishTea吉", "class": "Creator"},
            {"row": 149, "ign": "BossDavid", "class": "Bard"}
        ]

        with patch("cogs.lunaris_onboarding.database.get_member_profile", return_value={"ign": "FishTea吉"}):
            match, err = lo.resolve_displaced_member_from_user(mock_user, occupancy)
            self.assertIsNotNone(match)
            self.assertIsNone(err)
            self.assertEqual(match["ign"], "FishTea吉")
            self.assertEqual(match["row"], 92)

    def test_resolve_displaced_member_cross_identity_conflict_rejected(self):
        # Selected Discord user is BossDavid (319714109979492352).
        # Suppose their display_name happens to match or they type an IGN registered to FishTea吉.
        mock_user = MagicMock(spec=lo.discord.Member)
        mock_user.id = 319714109979492352
        mock_user.name = "flysh1t_18"
        mock_user.display_name = "FishTea吉"
        mock_user.mention = "<@319714109979492352>"

        occupancy = [
            {"row": 92, "ign": "FishTea吉", "class": "Creator"},
            {"row": 149, "ign": "BossDavid", "class": "Bard"}
        ]

        with patch("cogs.lunaris_onboarding.database.get_member_profile", return_value=None), \
             patch("cogs.lunaris_onboarding.database.execute_query") as mock_exec, \
             patch("cogs.lunaris_onboarding.get_pg_connection", side_effect=Exception("no supabase")):
            def mock_query(sql, params, fetch_one=False):
                if "applications" in sql and params[0] == "FishTea吉":
                    return {"user_id": 549440672382582784}
                return None
            mock_exec.side_effect = mock_query

            match, err = lo.resolve_displaced_member_from_user(mock_user, occupancy)
            self.assertIsNone(match)
            self.assertIsNotNone(err)
            self.assertIn("Identity Conflict", err)
            self.assertIn("549440672382582784", err)

    def test_resolve_displaced_member_no_fuzzy_or_substring_bleed(self):
        # Loose substring or fuzzy matching must never bind unrelated users
        mock_user = MagicMock(spec=lo.discord.Member)
        mock_user.id = 319714109979492352
        mock_user.name = "flysh1t_18"
        mock_user.display_name = "David [LNRS]"
        mock_user.mention = "<@319714109979492352>"

        occupancy = [
            {"row": 92, "ign": "FishTea吉", "class": "Creator"},
            {"row": 149, "ign": "BossDavid", "class": "Bard"}
        ]

        with patch("cogs.lunaris_onboarding.database.get_member_profile", return_value=None), \
             patch("cogs.lunaris_onboarding.database.execute_query", return_value=None), \
             patch("cogs.lunaris_onboarding.get_pg_connection", side_effect=Exception("no supabase")):
            match, err = lo.resolve_displaced_member_from_user(mock_user, occupancy)
            self.assertIsNone(match)
            self.assertIsNotNone(err)
            self.assertIn("Could not find an active roster entry verified for", err)

    def test_add_new_roster_member_at_row_retries_429_read_quota_via_pacer(self):
        """Regression test for LUNARIS-BOT-B: open_by_key / get_values 429 Read quota retries and succeeds."""
        from services.sheets_queue import SheetsTransientError

        mock_sh = MagicMock()
        mock_db_ws = MagicMock()
        mock_db_ws.title = "DB"
        mock_db_ws.get_values.return_value = [[""]]
        mock_sh.worksheet.return_value = mock_db_ws

        open_attempts = {"count": 0}
        def flaky_open(_sheet_id):
            open_attempts["count"] += 1
            if open_attempts["count"] < 3:
                raise SheetsTransientError(
                    "APIError: [429]: Quota exceeded for quota metric 'Read requests'",
                    status_code=429,
                    retry_after=0.01,
                )
            return mock_sh

        mock_client = MagicMock()
        mock_client.open_by_key.side_effect = flaky_open

        with patch("services.sheets.get_gspread_client", return_value=mock_client), \
             patch("services.sheets._guard_sheets_mutation"), \
             patch("services.sheets.clear_sheet_mapping_cache"), \
             patch("services.supabase_service.sync_member_profile_to_supabase", return_value=True), \
             patch("time.sleep"):
            res = sheets_service.add_new_roster_member_at_row(
                target_row=3,
                new_member_data={"ign": "Reed", "class": "High Priest"},
                officer_name="joshii6593",
                custom_sheet_id="disposable_test_sheet_id",
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["new_ign"], "Reed")
            self.assertEqual(open_attempts["count"], 3)
            self.assertTrue(mock_db_ws.batch_update.called)



if __name__ == "__main__":
    import tests.conftest
    unittest.main()
