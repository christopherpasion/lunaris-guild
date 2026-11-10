import time
import asyncio
import random
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import database
from services.discord_utils import enforce_bot_channel, sanitize_input_string

logger = logging.getLogger("LevelingCog")


def make_progress_bar(percent: float, length: int = 12) -> str:
    """Generates a visual text progress bar like [██████░░░░░░]."""
    filled_len = int(round(length * percent / 100))
    filled_len = max(0, min(length, filled_len))
    empty_len = length - filled_len
    return "█" * filled_len + "░" * empty_len


async def build_rank_embed(target: discord.Member | discord.User, guild_id: int) -> discord.Embed:
    stats = await asyncio.to_thread(database.get_member_activity, target.id, guild_id)
    progress = stats.get("progress", {})
    percent = progress.get("percent", 0.0)
    p_bar = make_progress_bar(percent, length=12)
    voice_hours = round(stats.get("voice_minutes", 0) / 60.0, 1)

    embed = discord.Embed(
        title=f"📊 Activity Card • {target.display_name}",
        color=discord.Color.from_rgb(245, 158, 11)
    )
    if target.avatar:
        embed.set_thumbnail(url=target.avatar.url)

    embed.add_field(
        name="🎖️ Level & Server Rank",
        value=f"**Level {stats.get('level', 1)}**  •  Rank **#{stats.get('rank', '-')}**",
        inline=True
    )
    embed.add_field(
        name="⚡ Total Experience",
        value=f"**{stats.get('xp', 0):,}** XP",
        inline=True
    )
    ign_display = stats.get("ign", "N/A")
    if not ign_display or ign_display.startswith("User #"):
        mapped = await asyncio.to_thread(database.get_setting, f"user_ign_map_{target.id}")
        ign_display = mapped if mapped else target.display_name

    embed.add_field(
        name="⚔️ In-Game Profile",
        value=f"**{ign_display}** ({stats.get('class', 'N/A')})",
        inline=True
    )

    next_needed = progress.get("needed_for_next", 0)
    curr_prog = progress.get("current_progress", 0)
    embed.add_field(
        name="📈 Level Progress",
        value=f"`[{p_bar}]` **{percent}%**\n`{curr_prog:,} / {next_needed:,} XP` to Level {stats.get('level', 1) + 1}",
        inline=False
    )

    embed.add_field(
        name="💬 Messages credited for XP",
        value=f"**{stats.get('messages_count', 0):,}** messages",
        inline=True
    )
    embed.add_field(
        name="🎙️ Estimated voice time",
        value=f"**{voice_hours}** hrs (`{stats.get('voice_minutes', 0):,} mins`)",
        inline=True
    )

    embed.set_footer(text="Lunaris Guild Activity System • Click below to view Leaderboard")
    return embed


async def build_leaderboard_embed(bot: commands.Bot, guild: Optional[discord.Guild], guild_id: int) -> discord.Embed:
    top_members = await asyncio.to_thread(database.get_guild_leaderboard, guild_id, limit=10)
    if not top_members:
        embed = discord.Embed(
            title="🏆 Guild Activity & EXP Leaderboard",
            description="ℹ️ No activity recorded yet. Start chatting and hanging out in VC!",
            color=discord.Color.from_rgb(245, 158, 11)
        )
        return embed

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = []

    for m in top_members:
        rank = m.get("rank", 1)
        medal = medals.get(rank, f"`#{rank}`")
        u_id = m.get("user_id", 0)
        ign = m.get("ign", "Unknown")

        if not ign or ign.startswith("User #"):
            mapped = await asyncio.to_thread(database.get_setting, f"user_ign_map_{u_id}")
            if mapped:
                ign = mapped
            else:
                discord_member = guild.get_member(u_id) if guild else None
                if not discord_member:
                    try:
                        discord_member = await bot.fetch_user(u_id)
                    except Exception:
                        discord_member = None
                if discord_member:
                    ign = getattr(discord_member, "display_name", str(discord_member))

        lvl = m.get("level", 1)
        xp = m.get("xp", 0)
        vc_hrs = m.get("voice_hours", 0.0)
        msgs = m.get("messages_count", 0)

        lines.append(
            f"{medal} **{ign}** • **Lvl {lvl}** (`{xp:,} XP`)\n"
            f"   └ 🎙️ `{vc_hrs} hrs` VC • 💬 `{msgs:,}` msgs"
        )

    embed = discord.Embed(
        title="🏆 Guild Activity & EXP Leaderboard",
        description="\n\n".join(lines),
        color=discord.Color.from_rgb(245, 158, 11)
    )
    embed.set_footer(text="Lunaris Guild Activity • Top 10 Active Members")
    return embed


class RankView(discord.ui.View):
    def __init__(self, bot: commands.Bot, target: discord.Member | discord.User, guild: Optional[discord.Guild], guild_id: int):
        super().__init__(timeout=300)
        self.bot = bot
        self.target = target
        self.guild = guild
        self.guild_id = guild_id
        self.showing_leaderboard = False

    @discord.ui.button(label="🏆 Guild Leaderboard", style=discord.ButtonStyle.primary, emoji="🏆")
    async def toggle_leaderboard(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.showing_leaderboard:
            self.showing_leaderboard = False
            button.label = "🏆 Guild Leaderboard"
            button.style = discord.ButtonStyle.primary
            embed = await build_rank_embed(self.target, self.guild_id)
        else:
            self.showing_leaderboard = True
            button.label = "👤 My Rank Card"
            button.style = discord.ButtonStyle.secondary
            embed = await build_leaderboard_embed(self.bot, self.guild, self.guild_id)

        await interaction.response.edit_message(embed=embed, view=self)


class LevelingCog(commands.Cog):
    """Passive Background Activity & EXP Tracker."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.message_cooldowns: dict[int, float] = {}  # {user_id: last_timestamp}
        self.voice_tracker.start()

    def cog_unload(self):
        self.voice_tracker.cancel()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # 1. Ignore bots, system messages, and direct messages
        if message.author.bot or not message.guild or message.is_system():
            return

        # 2. 60-second cooldown per user
        user_id = message.author.id
        now = time.time()
        last_time = self.message_cooldowns.get(user_id, 0.0)

        if now - last_time < 60.0:
            return

        if len(self.message_cooldowns) > 256:
            cutoff = now - 60.0
            self.message_cooldowns = {k: v for k, v in self.message_cooldowns.items() if v >= cutoff}
        self.message_cooldowns[user_id] = now

        # 3. Add random EXP (15 to 25)
        xp_to_add = random.randint(15, 25)
        guild_id = message.guild.id
        display_name = message.author.display_name

        try:
            leveled_up, new_level = await asyncio.to_thread(
                database.add_member_xp,
                user_id=user_id,
                guild_id=guild_id,
                xp=xp_to_add,
                is_message=True,
                display_name=display_name
            )

            if leveled_up:
                # Optional: Send a clean level up notice
                try:
                    await message.channel.send(
                        f"🎉 **Level Up!** Congratulations {message.author.mention}, you've reached **Level {new_level}** in the guild!",
                        delete_after=10.0
                    )
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Error adding text message XP for user {user_id}: {e}")

    # =========================================================================
    # 🎙️ Voice Time Loop (Every 60 seconds)
    # =========================================================================

    @tasks.loop(minutes=1.0)
    async def voice_tracker(self):
        records_to_update = []

        for guild in self.bot.guilds:
            for vc in guild.voice_channels:
                # Ignore AFK channels if designated
                if guild.afk_channel and vc.id == guild.afk_channel.id:
                    continue

                # Filter valid active members
                valid_members = [m for m in vc.members if not m.bot and not m.voice.self_deaf and not m.voice.deaf]

                # Require at least 2 unmuted/undeafened people to earn voice EXP (anti-exploit)
                if len(valid_members) < 2:
                    continue

                for m in valid_members:
                    records_to_update.append((m.id, guild.id, 10, 1))

        if records_to_update:
            try:
                await asyncio.to_thread(database.add_voice_xp_batch, records_to_update)
            except Exception as e:
                logger.error(f"Error updating voice XP batch: {e}")

    @voice_tracker.before_loop
    async def before_voice_tracker(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # 📊 Slash Commands (/rank)
    # =========================================================================

    @app_commands.command(name="rank", description="Check personal guild level, EXP progress, voice hours, and leaderboard")
    @app_commands.describe(member="Select a member to view their activity rank (defaults to yourself)")
    async def rank(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        if not await enforce_bot_channel(interaction):
            return

        target = member or interaction.user
        guild_id = interaction.guild_id or 0

        embed = await build_rank_embed(target, guild_id)
        view = RankView(self.bot, target, interaction.guild, guild_id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(LevelingCog(bot))
