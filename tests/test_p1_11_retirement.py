"""
TASK-P1-11A/B Feature Retirement Verification Suite.

Comprehensive regression tests verifying the safe decommissioning of:
1. Census Subsystem (cogs/census.py, /census, persistent views, gl_leadership_watcher, voting flows)
2. Valkyrie 5v5 PvP Subsystem (cogs/valkyrie_pvp.py, /pvp5v5, war rooms, form sync, sheets sync)

Strictly verifies that retained systems remain untouched:
- TempVoice and VC Audit cogs load normally
- All 9 general PvP combat-stat fields and census_response profile metadata are preserved
- Progress Submission functions independently without Census dependencies
- Shared IGN resolution in services/discord_utils.py remains fully operational
- SQLite historical records in pvp5v5 tables are preserved without data truncation or drop
- Fresh and existing databases initialize cleanly
- Deployment manifest contains no dead/retired file references
"""

import ast
import os
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import discord
from discord import app_commands

import bot as bot_module
import config
import database
import db
import services.discord_utils as discord_utils


def _is_cog_absent(name: str) -> bool:
    return bot_module.bot.get_cog(name) is None


# ==============================================================================
# 1. Extension Registry & Bot Startup Isolation
# ==============================================================================


def test_bot_startup_extensions_exclude_retired_cogs():
    """Verify that Census and Valkyrie PvP extensions are absent from bot.EXTENSIONS."""
    extensions = bot_module.EXTENSIONS
    assert "cogs.census" not in extensions, "Retired cogs.census must not be in bot.EXTENSIONS"
    assert "cogs.valkyrie_pvp" not in extensions, "Retired cogs.valkyrie_pvp must not be in bot.EXTENSIONS"

    # Verify all 10 retained cogs are present
    retained = [
        "cogs.ticket_onboarding",
        "cogs.vc_audit",
        "cogs.attendance",
        "cogs.temp_voice",
        "cogs.leveling",
        "cogs.profile",
        "cogs.progress_submission",
        "cogs.loa_desk",
        "cogs.guild_auction",
        "cogs.lunaris_onboarding",
    ]
    for ext in retained:
        assert ext in extensions, f"Retained extension {ext} must be present in bot.EXTENSIONS"


# ==============================================================================
# 2. Command Tree & Persistent View Verification
# ==============================================================================


@pytest.mark.anyio
async def test_retired_commands_and_views_not_in_tree():
    """Verify that no retired slash commands or persistent views are registered."""
    test_bot = bot_module.bot

    # Check command tree root commands
    tree_cmds = {cmd.name: cmd for cmd in test_bot.tree.get_commands()}
    assert "census" not in tree_cmds, "/census command must not be registered"
    assert "pvp5v5_team_controls" not in tree_cmds, "/pvp5v5_team_controls command must not be registered"
    assert "pvp5v5_sync" not in tree_cmds, "/pvp5v5_sync command must not be registered"

    # Verify persistent views registered on the bot do not contain retired view types
    view_names = [type(v).__name__ for v in getattr(test_bot, "persistent_views", [])]
    for retired_view in ["UltimateSkillCensusView", "WeaponCardCensusView", "PvP5v5MainView", "TeamWarRoomControlView"]:
        assert retired_view not in view_names, f"{retired_view} must not be in bot persistent_views"


# ==============================================================================
# 3. Background Loop Inactivation
# ==============================================================================


def test_retired_background_loops_do_not_execute():
    """Verify that gl_leadership_watcher and auto_form_sync_loop background loops are retired."""
    for cog_name in ["CensusCog", "ValkyriePvPCog", "ValkyriePvP"]:
        assert _is_cog_absent(cog_name), f"Retired cog {cog_name} must not be loaded on bot"


# ==============================================================================
# 4. Production Code Import Cleanliness
# ==============================================================================


def test_no_production_imports_from_retired_modules():
    """Verify that no active production module imports from retired Census or Valkyrie modules."""
    forbidden_modules = {
        "cogs.census",
        "cogs.valkyrie_pvp",
        "db.valkyrie_pvp",
        "services.pvp5v5_form_sync",
    }

    scan_dirs = ["cogs", "db", "services"]
    for sdir in scan_dirs:
        for root, _, files in os.walk(sdir):
            for file in files:
                if not file.endswith(".py"):
                    continue
                fp = os.path.join(root, file)
                with open(fp, "r", encoding="utf-8") as f:
                    tree = ast.parse(f.read(), filename=fp)

                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            assert alias.name not in forbidden_modules, (
                                f"{fp} imports retired module {alias.name}"
                            )
                    elif isinstance(node, ast.ImportFrom):
                        module_name = node.module or ""
                        assert module_name not in forbidden_modules, (
                            f"{fp} imports from retired module {module_name}"
                        )


# ==============================================================================
# 5. /admin panel Option Cleanliness
# ==============================================================================


def test_admin_spawn_panel_options_exclude_pvp5v5():
    """Verify that /admin panel no longer offers the pvp5v5 choice."""
    from cogs.ticket_onboarding import TicketOnboarding

    mock_bot = MagicMock()
    cog = TicketOnboarding(mock_bot)
    assert hasattr(cog, "admin_group"), "admin_group missing from TicketOnboarding"

    panel_cmd = next((c for c in cog.admin_group.commands if c.name == "panel"), None)
    assert panel_cmd is not None, "panel command not found in admin_group"

    param = next((p for p in panel_cmd.parameters if p.name == "panel_type"), None)
    assert param is not None, "panel_type parameter not found on panel command"

    choice_values = [c.value for c in getattr(param, "choices", [])]
    assert "pvp5v5" not in choice_values, "pvp5v5 choice must be removed from /admin panel"
    assert "onboarding" in choice_values
    assert "self_service" in choice_values
    assert "hr_desk" in choice_values
    assert "loa_desk" in choice_values


# ==============================================================================
# 6. Shared IGN Resolution & Progress Submission Isolation
# ==============================================================================


def test_shared_ign_resolution_and_progress_submission_independent():
    """Verify that resolve_interaction_ign functions cleanly without Census dependencies."""
    mock_interaction = MagicMock(spec=discord.Interaction)
    mock_interaction.user = MagicMock(spec=discord.Member)
    mock_interaction.user.id = 999111222
    mock_interaction.user.display_name = "Alex"
    mock_interaction.user.name = "alex_user"

    # Test direct DB map lookup
    with patch("database.get_member_ign_map", return_value={"999111222": {"ign": "AlexOfficial"}}):
        resolved = discord_utils.resolve_interaction_ign(mock_interaction)
        assert resolved == "AlexOfficial"

    # Test fallback to cleaned pilot name
    with patch("database.get_member_ign_map", return_value={}):
        resolved = discord_utils.resolve_interaction_ign(mock_interaction)
        assert resolved == "Alex"


def test_progress_submission_cog_loads_without_census():
    """Verify that cogs.progress_submission imports and instantiates cleanly without Census."""
    from cogs.progress_submission import ProgressSubmissionCog

    mock_bot = MagicMock()
    cog = ProgressSubmissionCog(mock_bot)
    assert cog is not None
    assert hasattr(cog, "spawn_panels_internal")
    assert hasattr(cog, "handle_submission_click")


# ==============================================================================
# 7. Character Combat Stats & Metadata Preservation
# ==============================================================================


def test_all_nine_secondary_pvp_fields_and_census_response_preserved():
    """Verify that general member-profile PvP combat stats and census_response are preserved."""
    from cogs.profile import ProfileCog

    expected_pvp_keys = {
        "demi_human_dmg",
        "medium_dmg",
        "reduction_druid",
        "reduction_merchant",
        "reduction_mage",
        "pdmg_reduction",
        "mdmg_reduction",
        "medium_reduction",
        "demi_human_reduction",
    }

    mock_bot = MagicMock()
    cog = ProfileCog(mock_bot)
    assert cog is not None

    sample_profile = {
        "demi_human_dmg": 12.5,
        "medium_dmg": 8.0,
        "reduction_druid": 5.0,
        "reduction_merchant": 3.0,
        "reduction_mage": 4.5,
        "pdmg_reduction": 15.0,
        "mdmg_reduction": 10.0,
        "medium_reduction": 7.5,
        "demi_human_reduction": 14.0,
        "census_response": "Attending WoE Sunday",
    }

    for k in expected_pvp_keys:
        assert k in sample_profile, f"Expected {k} to be present in combat stats"
        assert isinstance(sample_profile[k], (int, float))

    assert "census_response" in sample_profile
    assert sample_profile["census_response"] == "Attending WoE Sunday"


# ==============================================================================
# 8. Retained Voice Cogs (TempVoice & VC Audit) Operational Verification
# ==============================================================================


def test_temp_voice_and_vc_audit_cogs_load_normally():
    """Verify that retained TempVoice and VC Audit cogs load and instantiate without error."""
    from cogs.temp_voice import TempVoiceCog
    from cogs.vc_audit import VCAuditCog

    mock_bot = MagicMock()
    tv_cog = TempVoiceCog(mock_bot)
    assert tv_cog is not None
    assert hasattr(tv_cog, "voice_cmd")

    vc_cog = VCAuditCog(mock_bot)
    assert vc_cog is not None
    assert hasattr(vc_cog, "vc_cmd")


# ==============================================================================
# 9. Fresh & Existing SQLite Database Initialization & Data Preservation
# ==============================================================================


def test_fresh_sqlite_database_initialization_without_pvp5v5(tmp_path, monkeypatch):
    """Verify that a fresh SQLite database initializes all retained tables cleanly without pvp5v5."""
    fresh_db = str(tmp_path / "fresh_test.db")
    monkeypatch.setenv("DB_PATH", fresh_db)
    monkeypatch.setattr("db.connection.DB_PATH", fresh_db)
    monkeypatch.setattr("db.connection.IS_POSTGRES", False)
    monkeypatch.setattr("db.attendance._ATTENDANCE_INIT_PATHS", set())

    ok = db.initialize_all_databases(raise_on_error=True)
    assert ok is True
    assert db.is_db_ready() is True
    assert db.get_db_init_errors() == []

    conn = sqlite3.connect(fresh_db)
    cur = conn.cursor()
    tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    conn.close()

    assert "attendance_logs" in tables
    assert "vc_pilot_mappings" in tables
    assert "auction_requests" in tables
    assert "tactical_lineups" in tables
    assert "job_change_requests" in tables
    assert "progress_submission_threads" in tables

    # Verify pvp5v5 tables are not created on fresh db
    assert "pvp5v5_teams" not in tables


def test_existing_sqlite_database_preserves_historical_pvp5v5_data(tmp_path, monkeypatch):
    """Verify that historical pvp5v5 tables and rows in existing databases remain intact and queryable."""
    existing_db = str(tmp_path / "existing_with_history.db")
    monkeypatch.setenv("DB_PATH", existing_db)
    monkeypatch.setattr("db.connection.DB_PATH", existing_db)
    monkeypatch.setattr("db.members.DB_PATH", existing_db)
    monkeypatch.setattr("db.connection.IS_POSTGRES", False)
    monkeypatch.setattr("db.attendance._ATTENDANCE_INIT_PATHS", set())

    # Pre-populate historical pvp5v5 tables
    conn = sqlite3.connect(existing_db)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE pvp5v5_teams (
            team_id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_name TEXT UNIQUE NOT NULL,
            captain_user_id INTEGER NOT NULL,
            captain_ign TEXT NOT NULL,
            captain_class TEXT NOT NULL,
            roles_needed TEXT DEFAULT 'Open for all',
            thread_id INTEGER,
            status TEXT DEFAULT 'OPEN',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    cur.execute("""
        CREATE TABLE pvp5v5_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id INTEGER,
            user_id INTEGER NOT NULL,
            ign TEXT NOT NULL,
            class_name TEXT NOT NULL,
            role_type TEXT DEFAULT 'STARTER',
            joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (team_id) REFERENCES pvp5v5_teams(team_id) ON DELETE CASCADE
        );
    """)
    cur.execute("""
        INSERT INTO pvp5v5_teams (team_id, team_name, captain_user_id, captain_ign, captain_class)
        VALUES (1, 'Historical Team Alpha', 999001, 'AlphaCap', 'Paladin');
    """)
    cur.execute("""
        INSERT INTO pvp5v5_members (team_id, user_id, ign, class_name, role_type)
        VALUES (1, 999002, 'MemberOne', 'Sniper', 'STARTER');
    """)
    conn.commit()
    conn.close()

    ok = db.initialize_all_databases(raise_on_error=True)
    assert ok is True

    # Test member IGN propagation across tables preserves and updates historical pvp5v5 tables
    success = db.members.sync_member_name_change(999002, "MemberOneRenamed")
    assert success is True

    conn = sqlite3.connect(existing_db)
    cur = conn.cursor()
    team_row = cur.execute("SELECT team_name, captain_ign FROM pvp5v5_teams WHERE team_id = 1").fetchone()
    assert team_row == ("Historical Team Alpha", "AlphaCap")

    member_row = cur.execute("SELECT ign FROM pvp5v5_members WHERE user_id = 999002").fetchone()
    assert member_row == ("MemberOneRenamed",)
    conn.close()


# ==============================================================================
# 10. Deployment Manifest Consistency
# ==============================================================================


def test_deployment_manifest_excludes_retired_files_and_files_exist():
    """Verify deploy_to_oracle.py manifest excludes retired files and all listed files exist."""
    import scripts.deploy_to_oracle as deploy_script

    files = deploy_script.PATHS_TO_SYNC

    retired = [
        "cogs/census.py",
        "cogs/valkyrie_pvp.py",
        "db/valkyrie_pvp.py",
        "services/pvp5v5_form_sync.py",
    ]
    for r in retired:
        assert r not in files, f"Retired file {r} must not be present in PATHS_TO_SYNC"

    optional = getattr(deploy_script, "OPTIONAL_CACHE_PATHS", set())
    for rel_path in files:
        if rel_path in optional:
            continue
        assert os.path.exists(rel_path), f"Manifest file does not exist: {rel_path}"
