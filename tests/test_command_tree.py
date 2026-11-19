import sys
import asyncio
import discord
from discord.ext import commands


def test_command_tree_structure_and_permissions():
    """Validates the consolidated 12-command slash command tree architecture."""
    async def _run():
        intents = discord.Intents.default()
        bot = commands.Bot(command_prefix="!", intents=intents)

        extensions = [
            "cogs.ticket_onboarding",
            "cogs.vc_audit",
            "cogs.attendance",
            "cogs.temp_voice",
            "cogs.leveling",
            "cogs.profile",
            "cogs.progress_submission",
            "cogs.guild_auction"
        ]

        saved_modules = {ext: sys.modules.get(ext) for ext in extensions}
        try:
            for ext in extensions:
                await bot.load_extension(ext)

            commands_by_name = {cmd.name: cmd for cmd in bot.tree.get_commands()}

            # 1. Assert exactly 15 root slash commands exist (Census retired, /prune added)
            assert len(commands_by_name) == 15, f"Expected 15 root commands, got {len(commands_by_name)}: {list(commands_by_name.keys())}"

            # 2. Assert specific root command names
            expected_roots = {"admin", "attendance", "auction", "help", "lineup", "move", "portal", "profile", "prune", "rank", "rmove", "roster", "setup-portal-desk", "vc", "voice"}
            assert set(commands_by_name.keys()) == expected_roots
            assert "census" not in commands_by_name
            assert "pvp5v5_team_controls" not in commands_by_name
            assert "pvp5v5_sync" not in commands_by_name

            # 3. Assert commands with runtime RBAC have default_permissions is None
            for cmd_name in ["vc", "move", "rmove", "attendance", "voice", "setup-portal-desk", "prune", "auction"]:
                cmd = commands_by_name[cmd_name]
                assert cmd.default_permissions is None, f"/{cmd_name} should have default_permissions is None for runtime channel-scoped RBAC"

            # 4. Assert Officer restricted commands and groups (manage_guild=True)
            for grp_name in ["admin", "roster", "lineup"]:
                grp = commands_by_name[grp_name]
                assert grp.default_permissions is not None and grp.default_permissions.manage_guild is True

            # 5. Assert Public member-facing commands (visible to @everyone)
            for pub_name in ["help", "portal", "profile", "rank"]:
                cmd = commands_by_name[pub_name]
                assert cmd.default_permissions is None, f"/{pub_name} should be public without default_permissions"

            # 6. Assert subcommands in groups
            admin_subs = {s.name for s in commands_by_name["admin"].commands}
            assert admin_subs == {"dashboard", "panel", "metrics", "purge_stat_check"}


            roster_subs = {s.name for s in commands_by_name["roster"].commands}
            assert roster_subs == {"unmap", "automap", "map", "sync", "attendance", "role"}

            auction_subs = {s.name for s in commands_by_name["auction"].commands}
            assert auction_subs == {"live"}
        finally:
            for ext in extensions:
                try:
                    await bot.unload_extension(ext)
                except Exception:
                    pass
                if saved_modules.get(ext) is not None:
                    sys.modules[ext] = saved_modules[ext]

    asyncio.run(_run())
