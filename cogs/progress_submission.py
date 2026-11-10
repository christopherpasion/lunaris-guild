import asyncio
import logging
import time
from collections import defaultdict
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import database
import services.sheets as sheets_service
from services.discord_utils import is_officer, get_effective_officer_role_ids, resolve_interaction_ign

logger = logging.getLogger("ProgressSubmissionCog")

# Target Channels in Category "ROW: Member Progress"
DPS_CHANNEL_ID = 1549759188325113897
UTIL_CHANNEL_ID = 1549759285418917968

# Reviewer Roles Authorized to View & Manage Private Threads
OFFICER_ROLE_ID = 1527203718595088434
WARDEN_ROLE_ID = 1533493352043909395


async def ensure_submission_channel_permissions(channel: discord.TextChannel):
    """
    Configures non-destructive permission overwrites for configured Officer and Warden roles.
    Merges required private thread access without replacing existing custom permissions (B09-F14).
    """
    if not isinstance(channel, discord.TextChannel):
        return

    guild = channel.guild
    reviewer_roles = []
    for role_id in sorted(get_effective_officer_role_ids()):
        role = guild.get_role(role_id)
        if role:
            reviewer_roles.append(role)

    try:
        for role in reviewer_roles:
            # B09-F14: Preserve existing permissions and merge only necessary flags
            existing = channel.overwrites_for(role)
            existing.view_channel = True
            existing.read_message_history = True
            existing.send_messages_in_threads = True
            existing.attach_files = True
            existing.manage_threads = True
            await channel.set_permissions(
                role,
                overwrite=existing,
                reason="Officer/Warden private thread access"
            )
        logger.info(f"✅ Configured merged Officer & Warden thread permissions on #{channel.name}")
    except Exception as e:
        logger.error(f"Failed to set reviewer permissions on #{channel.name}: {e}")


def build_thread_welcome_text(
    ign: str,
    mode: str,
) -> str:
    """Builds the comprehensive in-thread raw stat screenshot guide without Census readiness dependencies."""
    if mode.lower() == "dps":
        role_title = "DPS Classes"
        stats_guide = (
            "1️⃣ **Base Stats**: HP, SP, ATK, DEF, M.ATK, M.DEF, HIT, ASPD, CRIT\n"
            "2️⃣ **Other Attributes**: Cast Times, DMG Bonus, MDMG Bonus, Ignore DEF/MDEF\n"
            "3️⃣ **Specials**: ATK% / M.ATK%\n"
            "4️⃣ **Enhancements**: Weapon, Accessories, Armor (Enhance tab)"
        )
    else:
        role_title = "Utility / Support Classes"
        stats_guide = (
            "1️⃣ **Base Stats**: Max HP, Max SP, DEF, M.DEF, FLEE, ASPD / Frequency\n"
            "2️⃣ **Other Attributes**: Cast Times, Damage Reduction, Magic / Physical Reductions\n"
            "3️⃣ **Specials**: Healing% / Received Healing%, ATK% / M.ATK%\n"
            "4️⃣ **Enhancements**: Weapon, Accessories, Armor (Enhance tab)"
        )

    return (
        f"👋 Welcome **{ign}**,\n\n"
        f"📸 **Raw Stats Screenshot Submission Guide ({role_title})**:\n"
        "Please provide screenshots of the following:\n\n"
        f"{stats_guide}\n\n"
        "⚠️ **CRITICAL**: Please ensure these are **raw stats without buffs or food**.\n"
        "────────────────────────────────────────\n"
        "💬 *Drop your screenshot(s) directly into this thread when ready. An officer or warden will review your raw stats shortly.*"
    )


class ThreadSubmissionControlView(discord.ui.View):
    """
    Persistent View inside the private submission thread.
    Allows closing the thread with authoritative applicant identity resolution
    and serialized lifecycle states. Census Ult and PvP Card buttons are retired.
    """

    def __init__(
        self,
        applicant_id: Optional[int] = None,
        *,
        thread_owner_id: Optional[int] = None,
        mode: str = "dps"
    ):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id or thread_owner_id
        self.thread_owner_id = self.applicant_id
        self.mode = mode

    @discord.ui.button(
        label="Close Thread",
        style=discord.ButtonStyle.secondary,
        emoji="🔒",
        custom_id="thread_ctrl_close"
    )
    async def btn_close(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        if not isinstance(channel, discord.Thread):
            await interaction.response.send_message("This action can only be run in a thread.", ephemeral=True)
            return

        guild_id = interaction.guild_id or (channel.guild.id if channel.guild else 0)

        # 1. Authoritative SQLite applicant resolution (B09-F11, B09-F13)
        applicant_id = self.applicant_id
        thread_record = database.get_submission_thread(guild_id, channel.id)
        if thread_record:
            applicant_id = thread_record.get("applicant_id")

        is_applicant = (interaction.user.id == applicant_id) if applicant_id else False
        is_authorized = is_applicant or is_officer(interaction)

        if not is_authorized:
            await interaction.response.send_message(
                "❌ **Access Denied**: Only the thread owner / applicant, an officer, or a warden can close this thread.",
                ephemeral=True
            )
            return

        # 2. Serialize closing lifecycle state (Section 7)
        can_close, status_msg = database.begin_close_submission_thread(guild_id, channel.id)
        if not can_close:
            await interaction.response.send_message(f"ℹ️ {status_msg}", ephemeral=True)
            return

        await interaction.response.send_message(
            f"🔒 Thread closed by {interaction.user.mention}. Archiving...",
            ephemeral=False
        )

        # 3. Archive & Lock Discord Thread
        edit_succeeded = False
        try:
            await channel.edit(archived=True, locked=True)
            edit_succeeded = True
        except discord.NotFound:
            # Already deleted from Discord
            edit_succeeded = True
        except discord.HTTPException as e:
            if getattr(channel, "archived", False):
                edit_succeeded = True
            else:
                logger.warning(f"Failed to archive thread {channel.id}: {e}")

        # 4. Finalize SQLite record
        if edit_succeeded:
            database.complete_close_submission_thread(guild_id, channel.id, closed_by=str(interaction.user.id))
        else:
            # Revert to active so officer can retry closing
            database.revert_close_submission_thread(guild_id, channel.id)
            await interaction.followup.send(
                "⚠️ Discord API error archiving thread. Thread state reverted to active for retry.",
                ephemeral=True
            )


class DPSSubmissionLaunchView(discord.ui.View):
    """Permanent Launch Button in #dps-submissions."""

    def __init__(self, cog: "ProgressSubmissionCog" = None):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Submit DPS",
        style=discord.ButtonStyle.success,
        emoji="⚔️",
        custom_id="progress_launch_dps"
    )
    async def btn_submit_dps(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.cog:
            await self.cog.handle_submission_click(interaction, mode="dps")
        else:
            cog = interaction.client.get_cog("ProgressSubmissionCog")
            if cog:
                await cog.handle_submission_click(interaction, mode="dps")
            else:
                await interaction.response.send_message("Submission engine initializing. Please try again in a moment.", ephemeral=True)


class UtilSubmissionLaunchView(discord.ui.View):
    """Permanent Launch Button in #util-submissions."""

    def __init__(self, cog: "ProgressSubmissionCog" = None):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Submit Utility",
        style=discord.ButtonStyle.primary,
        emoji="🛡️",
        custom_id="progress_launch_util"
    )
    async def btn_submit_util(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.cog:
            await self.cog.handle_submission_click(interaction, mode="util")
        else:
            cog = interaction.client.get_cog("ProgressSubmissionCog")
            if cog:
                await cog.handle_submission_click(interaction, mode="util")
            else:
                await interaction.response.send_message("Submission engine initializing. Please try again in a moment.", ephemeral=True)


class ProgressSubmissionCog(commands.Cog):
    """Cog managing confidential private progress submission threads and in-thread guides."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Concurrency controls
        self._user_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._creation_semaphore = asyncio.Semaphore(2)

    async def cog_load(self):
        """Ensures reviewer permissions are configured upon cog load."""
        asyncio.create_task(self.ensure_all_channel_permissions())

    async def ensure_all_channel_permissions(self):
        """Iterates submission channels and configures Officer & Warden overwrites."""
        await self.bot.wait_until_ready()
        for cid in (DPS_CHANNEL_ID, UTIL_CHANNEL_ID):
            ch = self.bot.get_channel(cid)
            if ch and isinstance(ch, discord.TextChannel):
                await ensure_submission_channel_permissions(ch)

    async def handle_submission_click(self, interaction: discord.Interaction, mode: str):
        """
        Concurrency-safe private thread submission handler.
        1. Immediate ephemeral deferral (<50ms)
        2. Per-user mutex lock
        3. Authoritative SQLite deduplication & state reconciliation
        4. Private thread creation with invitable=False (B09-F10)
        5. Atomic SQLite reservation and rollback cleanup
        """
        user_id = interaction.user.id

        # 1. Immediate Ephemeral Deferral (<50ms)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.followup.send("This button can only be used in a text channel.", ephemeral=True)
            return

        guild = interaction.guild
        if not guild:
            await interaction.followup.send("Guild context could not be resolved.", ephemeral=True)
            return

        # Preflight bot permissions (Section 4)
        bot_member = guild.me
        if bot_member:
            perms = channel.permissions_for(bot_member)
            if not getattr(perms, "create_private_threads", False) or not getattr(perms, "send_messages_in_threads", False):
                await interaction.followup.send(
                    "⚠️ Bot lacks permissions to create private threads in this channel. Please notify an officer.",
                    ephemeral=True
                )
                return

        ign = resolve_interaction_ign(interaction) or interaction.user.display_name
        clean_ign = sheets_service.clean_pilot_name(ign).strip()

        # 2. Per-User Mutex Lock
        async with self._user_locks[user_id]:
            # 3. Check existing active, reserved, or closing submission thread in DB (B09-F12, Preflight B)
            existing_rec = database.get_current_submission_thread_record(guild.id, channel.id, user_id)
            if existing_rec:
                status = existing_rec.get("status")
                th_id = existing_rec.get("thread_id", 0)

                if status == "closing":
                    await interaction.followup.send(
                        "⚠️ Your previous submission thread is currently closing. Please retry shortly.",
                        ephemeral=True
                    )
                    return

                if status == "active" and th_id:
                    existing_thread = channel.get_thread(th_id)
                    if existing_thread is None and th_id > 0:
                        try:
                            fetched = await guild.fetch_channel(th_id)
                            if isinstance(fetched, discord.Thread):
                                existing_thread = fetched
                        except discord.NotFound:
                            # Confirmed deleted on Discord: mark closed in SQLite
                            database.complete_close_submission_thread(guild.id, th_id, closed_by="discord_deleted")
                            existing_rec = None
                        except discord.Forbidden:
                            logger.warning(f"Bot lacks access to fetch thread {th_id}")
                            await interaction.followup.send(
                                "⚠️ An active submission thread exists, but the bot lacks permission to access it. Please contact an officer.",
                                ephemeral=True
                            )
                            return
                        except discord.HTTPException as e:
                            logger.warning(f"Transient error fetching thread {th_id}: {e}")
                            await interaction.followup.send(
                                "⚠️ Network error validating existing submission thread. Please retry in a few moments.",
                                ephemeral=True
                            )
                            return

                    if existing_thread:
                        if not getattr(existing_thread, "archived", False):
                            await interaction.followup.send(
                                f"You already have an active submission thread: {existing_thread.mention}. Click to open!",
                                ephemeral=True
                            )
                            return
                        else:
                            database.complete_close_submission_thread(guild.id, th_id, closed_by="discord_archived")
                            existing_rec = None

                elif status == "reserved":
                    # Unfinalized reservation detected (crash between creation & activation, or concurrent attempt)
                    res_token = existing_rec.get("reservation_token", "")
                    corr_marker = res_token[:8] if res_token else ""

                    if not corr_marker:
                        await interaction.followup.send(
                            "⚠️ An existing reservation is in an uncertain state. Please contact an officer to reconcile.",
                            ephemeral=True
                        )
                        return

                    # Inspect accessible Discord state using supported APIs (cache + archived threads)
                    candidate_thread = None
                    try:
                        # Search cached active threads first
                        for t in getattr(channel, "threads", []):
                            if getattr(t, "name", "").endswith(f"-{corr_marker}"):
                                candidate_thread = t
                                break

                        # If not found in cache, check private archived threads via Discord API
                        if not candidate_thread and hasattr(channel, "archived_threads"):
                            async for t in channel.archived_threads(private=True, limit=50):
                                if getattr(t, "name", "").endswith(f"-{corr_marker}"):
                                    candidate_thread = t
                                    break
                    except discord.Forbidden:
                        logger.warning("Bot lacks permission to inspect channel threads for recovery")
                        await interaction.followup.send(
                            "⚠️ Bot lacks permissions to verify thread recovery state. Please notify an officer.",
                            ephemeral=True
                        )
                        return
                    except discord.HTTPException as e:
                        logger.warning(f"Discord API error checking threads for recovery: {e}")
                        await interaction.followup.send(
                            "⚠️ Temporary Discord API error verifying submission thread state. Please retry in a few moments.",
                            ephemeral=True
                        )
                        return

                    if candidate_thread:
                        # Found matching thread by exact correlation marker; validate privacy and ownership
                        bot_id = self.bot.user.id if self.bot.user else 0
                        if getattr(candidate_thread, "owner_id", 0) != bot_id:
                            await interaction.followup.send(
                                "⚠️ Correlation security mismatch: Candidate thread not owned by bot. Please contact an officer.",
                                ephemeral=True
                            )
                            return

                        if getattr(candidate_thread, "archived", False):
                            try:
                                await candidate_thread.edit(archived=False)
                            except Exception as e_unarch:
                                logger.warning(f"Could not unarchive candidate thread {candidate_thread.id}: {e_unarch}")

                        # Reconcile and activate the discovered thread
                        database.activate_submission_thread(
                            guild_id=guild.id,
                            thread_id=candidate_thread.id,
                            reservation_token=res_token,
                            applicant_ign=clean_ign
                        )
                        try:
                            await candidate_thread.add_user(interaction.user)
                        except Exception:
                            pass

                        await interaction.followup.send(
                            f"✅ Recovered your private submission thread: {candidate_thread.mention}. Click to open!",
                            ephemeral=True
                        )
                        return
                    else:
                        # Confirmed by complete Discord queries that thread creation never finished or was deleted
                        database.cancel_submission_thread_reservation(guild.id, res_token)
                        existing_rec = None

            # 4. Atomic Concurrency-Safe Reservation with Correlation Identifier (Preflight B)
            res_token, active_conflict = database.reserve_submission_thread(
                guild_id=guild.id,
                channel_id=channel.id,
                applicant_id=user_id,
                applicant_ign=clean_ign,
                submission_mode=mode
            )
            if not res_token:
                conflict_th_id = active_conflict.get("thread_id") if active_conflict else 0
                mention_str = f"<#{conflict_th_id}>" if conflict_th_id else "an active thread"
                await interaction.followup.send(
                    f"A submission thread is already reserved or active for you: {mention_str}. Please retry in a few moments.",
                    ephemeral=True
                )
                return

            corr_marker = res_token[:8]
            thread_name = f"{mode}-{clean_ign[:20].lower()}-{corr_marker}"

            # 5. Private Thread Creation with invitable=False and correlation marker (B09-F10)
            async with self._creation_semaphore:
                await asyncio.sleep(0.3)
                thread = None
                try:
                    thread = await channel.create_thread(
                        name=thread_name,
                        auto_archive_duration=1440,
                        type=discord.ChannelType.private_thread,
                        invitable=False,
                        reason=f"{mode.upper()} progress submission for {clean_ign} [{corr_marker}]"
                    )
                except Exception as e_create:
                    logger.error(f"Failed to create private thread for {clean_ign}: {e_create}")
                    database.cancel_submission_thread_reservation(guild.id, res_token)
                    await interaction.followup.send(
                        "⚠️ Unable to create private thread right now. Please notify an officer.",
                        ephemeral=True
                    )
                    return

                # 6. Activate SQLite Record & Setup Thread with Cleanup on Failure
                try:
                    activated = database.activate_submission_thread(
                        guild_id=guild.id,
                        thread_id=thread.id,
                        reservation_token=res_token,
                        applicant_ign=clean_ign
                    )
                    if not activated:
                        raise database.DatabaseError("Failed to activate thread in database.")

                    # Add applicant to thread
                    await thread.add_user(interaction.user)

                    # Send welcome guide (Tag ONLY Warden role: 1533493352043909395)
                    welcome_content = f"<@&{WARDEN_ROLE_ID}>\n" + build_thread_welcome_text(
                        clean_ign, mode
                    )
                    view = ThreadSubmissionControlView(applicant_id=user_id)
                    await thread.send(content=welcome_content, view=view)
                except Exception as e_setup:
                    logger.error(f"Error during thread post-creation setup: {e_setup}")
                    # Cleanup orphaned thread so it does not linger; if delete fails, keep reservation for crash recovery
                    try:
                        await thread.delete()
                        database.cancel_submission_thread_reservation(guild.id, res_token)
                    except Exception as e_del:
                        logger.warning(f"Could not delete thread {thread.id} during setup rollback: {e_del}")
                    await interaction.followup.send(
                        "⚠️ Error setting up submission thread. Please retry in a few moments.",
                        ephemeral=True
                    )
                    return

                # Success notification with direct link
                await interaction.followup.send(
                    f"✅ Your private thread has been created: {thread.mention}. Click to open!",
                    ephemeral=True
                )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Acknowledges member screenshot uploads inside submission threads."""
        if message.author.bot:
            return

        if isinstance(message.channel, discord.Thread):
            parent_id = message.channel.parent_id
            if parent_id in (DPS_CHANNEL_ID, UTIL_CHANNEL_ID):
                # Count image attachments
                img_attachments = [
                    a for a in message.attachments
                    if any(a.filename.lower().endswith(ext) for ext in [".png", ".jpg", ".jpeg", ".webp"])
                ]
                if img_attachments:
                    ign = sheets_service.clean_pilot_name(message.author.display_name).strip()
                    count = len(img_attachments)
                    plural = "s" if count > 1 else ""
                    try:
                        await message.reply(
                            f"✅ Received **{count}** screenshot{plural} from **{ign}**. An officer will review your raw stats shortly.",
                            mention_author=False
                        )
                    except Exception as e:
                        logger.debug(f"Failed to reply to screenshot attachment: {e}")

    async def spawn_panels_internal(self, interaction: discord.Interaction, target_type: str = "both_submissions"):
        if not is_officer(interaction):
            await interaction.response.send_message("Only officers can spawn submission panels.", ephemeral=True)
            return

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        dps_channel = self.bot.get_channel(DPS_CHANNEL_ID)
        util_channel = self.bot.get_channel(UTIL_CHANNEL_ID)

        errors = []
        spawned = []

        # DPS Panel
        if target_type in ("dps", "both_submissions"):
            if dps_channel and isinstance(dps_channel, discord.TextChannel):
                await ensure_submission_channel_permissions(dps_channel)
                dps_text = (
                    "**LUNARIS Guild Progress Submissions — DPS**\n"
                    "Submit your character raw stats screenshots for raid and WoE lineups.\n\n"
                    "Click the button below to create your private submission thread:\n"
                    "*(Visible to you, guild officers, wardens and server administrators.)*"
                )
                dps_view = DPSSubmissionLaunchView(cog=self)
                try:
                    await dps_channel.send(content=dps_text, embed=None, view=dps_view)
                    spawned.append(f"DPS in {dps_channel.mention}")
                except Exception as e:
                    errors.append(f"DPS Channel error: {e}")
            else:
                errors.append(f"DPS Channel ({DPS_CHANNEL_ID}) not found or not a text channel.")

        # Utility Panel
        if target_type in ("util", "both_submissions"):
            if util_channel and isinstance(util_channel, discord.TextChannel):
                await ensure_submission_channel_permissions(util_channel)
                util_text = (
                    "**LUNARIS Guild Progress Submissions — Utility & Support**\n"
                    "Submit your character raw stats screenshots for raid and WoE lineups.\n\n"
                    "Click the button below to create your private submission thread:\n"
                    "*(Visible to you, guild officers, wardens and server administrators.)*"
                )
                util_view = UtilSubmissionLaunchView(cog=self)
                try:
                    await util_channel.send(content=util_text, embed=None, view=util_view)
                    spawned.append(f"Utility in {util_channel.mention}")
                except Exception as e:
                    errors.append(f"Utility Channel error: {e}")
            else:
                errors.append(f"Utility Channel ({UTIL_CHANNEL_ID}) not found or not a text channel.")

        res = []
        if spawned:
            res.append(f"✅ Spawned submission panels: {', '.join(spawned)}.")
        if errors:
            res.append(f"⚠️ Issues: {'; '.join(errors)}")

        await interaction.followup.send("\n".join(res), ephemeral=True)


async def setup(bot: commands.Bot):
    cog = ProgressSubmissionCog(bot)
    await bot.add_cog(cog)
    bot.add_view(DPSSubmissionLaunchView(cog=cog))
    bot.add_view(UtilSubmissionLaunchView(cog=cog))
    bot.add_view(ThreadSubmissionControlView())
    logger.info("Loaded extension: cogs.progress_submission with persistent launch and thread views")
