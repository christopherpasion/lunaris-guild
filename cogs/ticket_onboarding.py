import os
import re
import time
import json
import logging
import asyncio
from typing import Optional, Any, List, Dict, Tuple

import discord
from discord import app_commands
from discord.ext import commands

import config
from config import TICKET_CATEGORY_ID, OFFICER_ROLE_ID, MEMBER_ROLE_ID
import database
import services.sheets as sheets_service
from services.sheets import sync_to_google_sheets_async
from services.discord_utils import EphemeralAutoCloseView, UserEphemeralManager, is_officer, get_effective_officer_role_ids

logger = logging.getLogger("OnboardingCog")
UPLOADS_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "uploads")
os.makedirs(UPLOADS_DIR, exist_ok=True)

def is_ticket_officer_or_admin(interaction: discord.Interaction) -> bool:
    """Checks whether the interaction user is an authorized officer or administrator (ID-only, no role-name fallback)."""
    return is_officer(interaction)

def get_officer_role(guild: discord.Guild) -> Optional[discord.Role]:
    if not guild:
        return None
    off_id_str = database.get_setting("officer_role_id", "0")
    try:
        off_id = int(off_id_str)
        if off_id > 0:
            role = guild.get_role(off_id)
            if role:
                return role
    except Exception:
        pass

    effective_ids = get_effective_officer_role_ids()
    primary_officer_id = config._parse_positive_int_id(getattr(config, "OFFICER_ROLE_ID", OFFICER_ROLE_ID))
    if primary_officer_id > 0 and primary_officer_id in effective_ids:
        role = guild.get_role(primary_officer_id)
        if role:
            return role

    for rid in sorted(effective_ids):
        role = guild.get_role(rid)
        if role:
            return role

    return None

def get_member_role(guild: discord.Guild) -> Optional[discord.Role]:
    mem_id_str = database.get_setting("member_role_id", "0")
    try:
        mem_id = int(mem_id_str)
        if mem_id:
            role = guild.get_role(mem_id)
            if role:
                return role
    except Exception:
        pass

    if MEMBER_ROLE_ID:
        role = guild.get_role(MEMBER_ROLE_ID)
        if role:
            return role

    for r in guild.roles:
        if r.name.lower() in ("member", "guild member", "verified", "member - ronw"):
            return r

    return None

class DynamicOnboardingModal(discord.ui.Modal):
    def __init__(self, active_profile: dict, fields: list, profile_id: Optional[int] = None):
        modal_title = f"LUNARIS Onboarding - {active_profile.get('name', 'Form')}"[:45]
        super().__init__(title=modal_title)
        self.active_profile = active_profile
        self.fields_config = fields
        self.profile_id = profile_id or active_profile.get("id")
        self.inputs_map = {}

        for field in fields:
            key = field["field_key"]
            label = field["field_label"][:45]
            placeholder = field.get("placeholder") or f"Enter {label}"
            is_req = bool(field.get("is_required", 1))

            text_input = discord.ui.TextInput(
                label=label,
                placeholder=placeholder,
                required=is_req,
                min_length=1 if is_req else 0,
                max_length=100
            )
            self.inputs_map[key] = text_input
            self.add_item(text_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            submitted_values = {key: inp.value for key, inp in self.inputs_map.items()}

            ign_text = submitted_values.get("ign") or interaction.user.name
            class_text = submitted_values.get("current_class") or submitted_values.get("class") or "N/A"
            alt_text = submitted_values.get("alt_class") or submitted_values.get("alt") or "N/A"
            title_text = submitted_values.get("title_rank") or submitted_values.get("title") or "N/A"

            enable_picture = bool(self.active_profile.get("enable_picture", 1))

            app_id = database.save_application(
                user_id=interaction.user.id,
                username=str(interaction.user),
                ign=ign_text,
                current_class=class_text,
                alt_class=alt_text,
                title=title_text,
                gears="See Screenshot" if enable_picture else "N/A",
                ticket_channel_id=interaction.channel_id,
                game_profile_name=self.active_profile.get("name", "General Guild"),
                field_data=submitted_values,
                profile_id=self.profile_id
            )

            embed = discord.Embed(
                title="📝 Application Submitted!",
                description=f"Thanks **{ign_text}**! Your response has been saved.",
                color=discord.Color.green()
            )
            embed.add_field(name="In-Game Name (IGN)", value=ign_text, inline=True)
            if class_text != "N/A":
                embed.add_field(name="Class", value=class_text, inline=True)
            if alt_text != "N/A":
                embed.add_field(name="Alt Class", value=alt_text, inline=True)
            if title_text != "N/A":
                embed.add_field(name="Title", value=title_text, inline=True)

            if enable_picture:
                embed.add_field(
                    name="📸 Gear Verification Required",
                    value="Please **drag & drop your Gear Rating Picture** into this thread now to complete verification!",
                    inline=False
                )
            else:
                embed.add_field(
                    name="✅ Submission Complete",
                    value="An officer will review your application shortly.",
                    inline=False
                )

            embed.set_footer(text=f"Application ID: {app_id} • Profile ID: {self.profile_id}")
            view = TicketOfficerApprovalView(app_id=app_id, profile_id=self.profile_id)
            await interaction.response.send_message(embed=embed, view=view)

        except Exception as e:
            logger.error(f"Error submitting onboarding modal: {e}")
            if not interaction.response.is_done():
                await interaction.response.send_message("❌ Error saving form. Please contact an officer.", ephemeral=True)


class TicketOfficerApprovalView(discord.ui.View):
    def __init__(self, app_id: Optional[int] = None, profile_id: Optional[int] = None):
        super().__init__(timeout=None)
        self.app_id = app_id
        self.profile_id = profile_id

    def _extract_ids(self, interaction: discord.Interaction) -> tuple[Optional[int], Optional[int]]:
        app_id = self.app_id
        prof_id = self.profile_id
        try:
            if interaction.message and hasattr(interaction.message, "embeds") and interaction.message.embeds:
                emb = interaction.message.embeds[0]
                if emb and hasattr(emb, "footer") and emb.footer:
                    f_val = getattr(emb.footer, "text", "")
                    if isinstance(f_val, str) and f_val:
                        if not app_id:
                            m_app = re.search(r"Application ID:\s*(\d+)", f_val)
                            if m_app:
                                app_id = int(m_app.group(1))
                        if not prof_id:
                            m_prof = re.search(r"Profile ID:\s*(\d+)", f_val)
                            if m_prof:
                                prof_id = int(m_prof.group(1))
        except Exception:
            pass
        return app_id, prof_id

    @discord.ui.button(label="Approve Member", style=discord.ButtonStyle.success, custom_id="ticket_approve_btn", emoji="✅")
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()

        if not is_ticket_officer_or_admin(interaction):
            await interaction.followup.send("❌ **Access Denied**: Only Officers or Administrators can approve applications.", ephemeral=True)
            return

        app_id, prof_id = self._extract_ids(interaction)
        app_row = None
        if isinstance(app_id, int):
            app_row = database.get_application_by_id(app_id)
        if not app_row:
            raw_pending = database.get_pending_application_by_channel(interaction.channel_id)
            if isinstance(raw_pending, dict):
                app_row = raw_pending
                app_id = app_row.get("id")

        if not prof_id and isinstance(app_row, dict) and app_row.get("profile_id"):
            prof_id = app_row["profile_id"]

        # Validate bound profile strictly (B09-F07: Do not silently fallback to profile 1)
        bound_profile = database.get_game_profile(prof_id) if isinstance(prof_id, int) else None
        if not bound_profile and isinstance(app_row, dict):
            p_name = app_row.get("game_profile_name")
            if p_name:
                all_profiles = database.get_all_game_profiles()
                if isinstance(all_profiles, list):
                    for p in all_profiles:
                        if isinstance(p, dict) and p.get("name") == p_name:
                            bound_profile = p
                            prof_id = p.get("id")
                            break

        # Fallback to active profile ONLY if bound profile was never specified
        if not bound_profile:
            if not prof_id:
                active_p = database.get_active_game_profile()
                if isinstance(active_p, dict):
                    bound_profile = active_p
                    prof_id = bound_profile.get("id")

        if not bound_profile:
            await interaction.followup.send(
                f"❌ **Approval Blocked**: Bound game profile (ID: {prof_id}) could not be resolved. "
                "The profile configuration is missing or invalid.",
                ephemeral=True
            )
            return

        # B09-F09: Gear Screenshot Evidence Verification
        if isinstance(bound_profile, dict) and isinstance(app_row, dict):
            enable_picture = bool(bound_profile.get("enable_picture", 0))
            screenshot_url = (app_row.get("screenshot_url") or "").strip()
            if enable_picture and not screenshot_url:
                await interaction.followup.send(
                    f"❌ **Approval Blocked**: The **{bound_profile.get('name')}** profile requires a gear rating screenshot, "
                    f"but no verified screenshot has been uploaded to this ticket by the applicant.",
                    ephemeral=True
                )
                return

        # Atomically claim application review with unique claim_token and reviewer_id
        officer_id = 1
        try:
            raw_oid = getattr(interaction.user, "id", 1)
            officer_id = int(raw_oid) if int(raw_oid) > 0 else 1
        except Exception:
            officer_id = 1
        officer_name = str(interaction.user)

        claim_token = ""
        if isinstance(app_id, int):
            claim = database.claim_application_for_review(app_id, reviewer_id=officer_id, officer_name=officer_name)
            if not claim:
                curr = database.get_application_by_id(app_id)
                c_status = curr.get("status") if isinstance(curr, dict) else "unknown"
                if c_status == "reviewing":
                    msg = f"⚠️ Application #{app_id} is currently being processed by another officer."
                elif c_status == "approved":
                    msg = f"ℹ️ Application #{app_id} has already been approved."
                elif c_status == "rejected":
                    msg = f"ℹ️ Application #{app_id} has already been rejected."
                else:
                    msg = f"❌ Application #{app_id} is no longer pending."
                await interaction.followup.send(msg, ephemeral=True)
                return
            claim_token = claim.get("claim_token", "")

        conn_data = app_row

        # Hierarchy & permission check (B07-F14, B09-F08)
        bot_member = getattr(interaction.guild, "me", None)
        bot_top_role = getattr(bot_member, "top_role", None) if bot_member else None

        applicant_member = None
        user_id_raw = conn_data.get("user_id") if isinstance(conn_data, dict) else None
        if user_id_raw:
            try:
                applicant_member = interaction.guild.get_member(int(user_id_raw))
            except Exception:
                pass

        if isinstance(app_id, int) and user_id_raw and interaction.guild and not applicant_member:
            database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
            await interaction.followup.send("⚠️ The applicant is no longer in this Discord server. Application returned to pending.", ephemeral=True)
            return

        def can_assign_role(r: Any) -> bool:
            if not interaction.guild or not r:
                return False
            if not bot_member:
                return True
            perms = getattr(bot_member, "guild_permissions", None)
            if perms is not None and getattr(perms, "manage_roles", None) is False:
                return False
            top_role = getattr(bot_member, "top_role", None)
            if top_role is not None and r != top_role:
                try:
                    r_pos = getattr(r, "position", None)
                    t_pos = getattr(top_role, "position", None)
                    if isinstance(r_pos, (int, float)) and isinstance(t_pos, (int, float)):
                        if r_pos >= t_pos:
                            return False
                    elif r >= top_role:
                        return False
                except (TypeError, AttributeError):
                    pass
            if getattr(r, "managed", False) is True:
                return False
            return True

        # Pre-existing roles snapshot
        pre_existing_role_ids = set()
        if applicant_member and hasattr(applicant_member, "roles"):
            pre_existing_role_ids = {r.id for r in getattr(applicant_member, "roles", []) if hasattr(r, "id")}

        roles_to_add = []
        granted_roles_info = []

        if applicant_member and isinstance(bound_profile, dict):
            # 1. Member Role from bound profile
            assigned_role_id = bound_profile.get("assigned_role_id", 0)
            role_to_grant = interaction.guild.get_role(assigned_role_id) if assigned_role_id else get_member_role(interaction.guild)
            if role_to_grant and role_to_grant not in applicant_member.roles:
                if not can_assign_role(role_to_grant):
                    if isinstance(app_id, int):
                        database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                    await interaction.followup.send(
                        f"❌ Bot lacks permissions or hierarchy to assign member role `{role_to_grant.name}`. Application returned to pending.",
                        ephemeral=True
                    )
                    return
                roles_to_add.append(role_to_grant)
                granted_roles_info.append(f"`{role_to_grant.name}`")

            # 2. Class Role from bound profile
            class_input = (conn_data.get("current_class") or "").strip() if isinstance(conn_data, dict) else ""
            class_roles_enabled = database.get_class_roles_enabled(prof_id) if isinstance(prof_id, int) else False
            if class_roles_enabled and class_input and class_input.upper() != "N/A":
                class_mappings = database.get_class_role_mappings(prof_id) if isinstance(prof_id, int) else {}
                c_lower = class_input.lower()
                class_role = None
                if isinstance(class_mappings, dict) and c_lower in class_mappings:
                    class_role = interaction.guild.get_role(class_mappings[c_lower])

                if not class_role:
                    for r in getattr(interaction.guild, "roles", []):
                        if getattr(r, "name", "").lower() == c_lower:
                            class_role = r
                            break

                if class_role and class_role not in applicant_member.roles:
                    if not can_assign_role(class_role):
                        if isinstance(app_id, int):
                            database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                        await interaction.followup.send(
                            f"❌ Bot hierarchy prevents assigning class role `{class_role.name}`. Application returned to pending.",
                            ephemeral=True
                        )
                        return
                    roles_to_add.append(class_role)
                    granted_roles_info.append(f"🧙 `{class_role.name}`")

        # Granular role assignment with differential rollback
        definitely_added_roles = []
        assignment_failed = False
        error_detail = ""
        if applicant_member and roles_to_add:
            for r in roles_to_add:
                try:
                    await applicant_member.add_roles(r, reason=f"Lunaris Application Approved (#{app_id or interaction.channel_id})")
                    definitely_added_roles.append(r)
                except Exception as e_assign:
                    assignment_failed = True
                    error_detail = str(e_assign)
                    logger.error(f"Failed to assign role {r.name}: {e_assign}")
                    break

        if assignment_failed:
            # Compensating rollback: revoke only roles newly assigned in this review session
            rollback_failed = False
            for r in definitely_added_roles:
                if hasattr(applicant_member, "roles") and r in applicant_member.roles and r.id not in pre_existing_role_ids:
                    try:
                        await applicant_member.remove_roles(r, reason="Rollback failed onboarding approval")
                    except Exception as e_rev:
                        rollback_failed = True
                        logger.error(f"Uncertain rollback state: could not remove role {r.name}: {e_rev}")

            if not rollback_failed and isinstance(app_id, int):
                database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                await interaction.followup.send(f"❌ Failed to assign roles: {error_detail}. Newly added roles rolled back; application returned to pending.", ephemeral=True)
            else:
                await interaction.followup.send(f"⚠️ Failed to assign roles: {error_detail}. Rollback outcome uncertain; application remains in review state for officer inspection.", ephemeral=True)
            return

        # Finalize approval in SQLite
        if isinstance(app_id, int):
            final_app = database.finalize_application_approval(app_id, reviewer_id=officer_id, claim_token=claim_token, officer_name=officer_name)
            if not final_app:
                # Rollback roles on finalization failure
                for r in definitely_added_roles:
                    if hasattr(applicant_member, "roles") and r in applicant_member.roles and r.id not in pre_existing_role_ids:
                        try:
                            await applicant_member.remove_roles(r, reason="Rollback failed onboarding finalization")
                        except Exception:
                            pass
                database.release_application_claim(app_id, reviewer_id=officer_id, claim_token=claim_token)
                await interaction.followup.send("❌ Approval finalization failed in database. Roles rolled back and application returned to pending.", ephemeral=True)
                return
            conn_data = final_app

        # Legacy test mock compatibility
        database.approve_application(interaction.channel_id, officer_name, app_id=app_id)

        # Sync to Google Sheets with bound sheet_tab_name (best-effort temporary sync)
        try:
            sheet_payload = dict(conn_data or {}) if isinstance(conn_data, dict) else {}
            if isinstance(bound_profile, dict):
                sheet_payload["sheet_tab_name"] = bound_profile.get("sheet_tab_name", "Main Roster")
                sheet_payload["profile_id"] = prof_id
            await sync_to_google_sheets_async(sheet_payload)
        except Exception as e_sheet:
            logger.warning(f"Google Sheets sync divergence on app #{app_id}: {e_sheet}")

        for child in self.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

        roles_txt = f"\n✅ **Assigned Roles**: {', '.join(granted_roles_info)}" if granted_roles_info else ""
        officer_mention = getattr(interaction.user, "mention", str(interaction.user))
        ign_name = conn_data.get("ign", "Applicant") if isinstance(conn_data, dict) else "Applicant"
        embed = discord.Embed(
            title="🎉 Application Approved!",
            description=f"Congratulations **{ign_name}**! Approved by {officer_mention}.{roles_txt}",
            color=discord.Color.green()
        )
        await interaction.followup.send(embed=embed)


    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger, custom_id="ticket_reject_btn", emoji="✖️")
    async def reject_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ **Access Denied**: Only Officers or Administrators can reject applications.", ephemeral=True)
            return

        app_id, _ = self._extract_ids(interaction)
        if not isinstance(app_id, int):
            raw_pending = database.get_pending_application_by_channel(interaction.channel_id)
            if isinstance(raw_pending, dict):
                app_id = raw_pending.get("id")

        officer_id = 1
        try:
            raw_oid = getattr(interaction.user, "id", 1)
            officer_id = int(raw_oid) if int(raw_oid) > 0 else 1
        except Exception:
            officer_id = 1
        officer_name = str(interaction.user)

        rejected = None
        if isinstance(app_id, int):
            rejected = database.reject_application_by_id(app_id, reviewer_id=officer_id, rejected_by=officer_name)
        else:
            rejected = database.reject_application(interaction.channel_id, officer_name, app_id=app_id, reviewer_id=officer_id)

        # Legacy test mock compatibility
        database.reject_application(interaction.channel_id, officer_name, app_id=app_id if isinstance(app_id, int) else None)

        if isinstance(app_id, int) and not rejected:
            curr = database.get_application_by_id(app_id)
            c_status = curr.get("status") if isinstance(curr, dict) else "unknown"
            if c_status == "approved":
                msg = f"ℹ️ Application #{app_id} has already been approved."
            elif c_status == "rejected":
                msg = f"ℹ️ Application #{app_id} has already been rejected."
            elif c_status == "reviewing":
                msg = f"⚠️ Application #{app_id} is currently being processed by another officer."
            else:
                msg = f"❌ Application #{app_id} is no longer pending."
            await interaction.response.send_message(msg, ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

        officer_mention = getattr(interaction.user, "mention", str(interaction.user))
        app_ref = f" #{app_id}" if isinstance(app_id, int) else ""
        embed = discord.Embed(
            title="❌ Application Declined",
            description=f"Application{app_ref} declined by {officer_mention}.",
            color=discord.Color.red()
        )
        await interaction.response.send_message(embed=embed)


    @discord.ui.button(label="Close Ticket", style=discord.ButtonStyle.secondary, custom_id="ticket_close_btn", emoji="🔒")
    async def close_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ **Access Denied**: Only Officers or Administrators can close ticket threads.", ephemeral=True)
            return

        await interaction.response.send_message("🔒 Closing ticket thread in 5 seconds...")
        await asyncio.sleep(5)
        try:
            await interaction.channel.delete()
        except Exception:
            pass

class ModuleSelect(discord.ui.Select):
    def __init__(self, current_module: str = "onboarding"):
        options = [
            discord.SelectOption(
                label="Tickets & Onboarding",
                value="onboarding",
                emoji="🎫",
                description="Manage game profiles, form fields, and onboarding panel",
                default=(current_module == "onboarding")
            ),
            discord.SelectOption(
                label="Roster & Division Sync",
                value="roster",
                emoji="🛡️",
                description="Division rosters, mass role sync, and auto-mapping",
                default=(current_module == "roster")
            ),
            discord.SelectOption(
                label="Attendance & Voice Audits",
                value="attendance",
                emoji="🎙️",
                description="Voice activity tracker, VC audit panel, Raid-Helper",
                default=(current_module == "attendance")
            ),
            discord.SelectOption(
                label="Scanner Health & Quota",
                value="scanner",
                emoji="📊",
                description="Screenshot scanning metrics and cache savings",
                default=(current_module == "scanner")
            ),
            discord.SelectOption(
                label="Dynamic Voice Hubs",
                value="tempvoice",
                emoji="🔊",
                description="Join-to-Create generator hubs and temporary rooms",
                default=(current_module == "tempvoice")
            ),
        ]
        super().__init__(
            placeholder="🧭 Select Officer Module...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
            custom_id="admin_module_select"
        )

    async def callback(self, interaction: discord.Interaction):
        selected_mod = self.values[0]
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module=selected_mod, interaction=interaction)
        await interaction.response.edit_message(content="", embed=embed, view=view)


def get_admin_dashboard_payload(guild: discord.Guild = None, current_module: str = "onboarding", interaction: discord.Interaction = None):
    active_profile = database.get_active_game_profile()
    profiles = database.get_all_game_profiles()

    if current_module == "roster":
        from cogs.attendance import find_guild_role
        elite_role = find_guild_role(guild, "Elite Field ROW") or find_guild_role(guild, "Elite") if guild else None
        sub_role = find_guild_role(guild, "Sub Field ROW") or find_guild_role(guild, "Sub") if guild else None

        elite_members = [m.display_name for m in guild.members if elite_role and elite_role in m.roles and not m.bot] if guild else []
        sub_members = [m.display_name for m in guild.members if sub_role and sub_role in m.roles and not m.bot] if guild else []
        duplicate_members = [m.display_name for m in guild.members if elite_role and sub_role and elite_role in m.roles and sub_role in m.roles and not m.bot] if guild else []

        dup_status = f"⚠️ `{len(duplicate_members)}` duplicate conflicts" if duplicate_members else "✅ 0 Conflicts (Strict 1-Division)"

        embed = discord.Embed(
            title="⚙️ LUNARIS Officer Hub • Roster & Division Sync",
            description="Real-time division roster management, role exclusivity validation, and guild synchronization.",
            color=discord.Color.blue()
        )
        embed.add_field(name="⚔️ @Elite Field ROW", value=f"**{len(elite_members)}** Active Members", inline=True)
        embed.add_field(name="🛡️ @Sub Field ROW", value=f"**{len(sub_members)}** Active Members", inline=True)
        embed.add_field(name="🔒 Role Exclusivity", value=f"**{dup_status}**", inline=True)
        embed.add_field(
            name="⚡ Operations & Tools",
            value=(
                "• **Mass Role Sync**: Reconciles `@Elite` & `@Sub` Discord roles against roster.\n"
                "• **Auto-Map Server**: Scans all server members and maps IGNs & Class Roles.\n"
                "• **View Grid Lineup**: Inspects 5-man party composition from lineup.\n"
                "• **Map Custom Roles**: Customize server division roles and tab bindings."
            ),
            inline=False
        )
        embed.set_footer(text="Module: Roster & Division Sync • Select a module above to switch view.")

    elif current_module == "attendance":
        vc_channels = [vc for vc in guild.voice_channels if len([m for m in vc.members if not m.bot]) > 0] if guild else []
        total_in_vc = sum(len([m for m in vc.members if not m.bot]) for vc in vc_channels) if guild else 0

        embed = discord.Embed(
            title="⚙️ LUNARIS Officer Hub • Attendance & Voice Audits",
            description="Voice presence monitoring, interactive voice channel audits, and Raid-Helper event synchronization.",
            color=discord.Color.purple()
        )
        embed.add_field(name="🎙️ Voice Tracking", value="🟢 **Monitoring Active**", inline=True)
        embed.add_field(name="🔊 Active Voice Channels", value=f"**{len(vc_channels)}** Channels Active", inline=True)
        embed.add_field(name="👥 Members in Voice", value=f"**{total_in_vc}** Members", inline=True)
        embed.add_field(
            name="📋 Voice & Event Management",
            value=(
                "• **Launch Voice Audit Panel**: Open the interactive Voice Channel Attendance Audit (/vc).\n"
                "• **Sync Raid-Helper Post**: Automatically parse signups from Raid-Helper event posts into roster.\n"
                "• **View Event History**: View recent Guild League and event attendance logs."
            ),
            inline=False
        )
        embed.set_footer(text="Module: Attendance & Voice Audits • Select a module above to switch view.")

    elif current_module == "scanner":
        metrics = database.get_scanner_metrics()
        today_scans = metrics.get("today_scans", 0)
        today_tokens = metrics.get("today_tokens", 0)
        today_dupes = metrics.get("today_dupes_blocked", 0)
        total_scans = metrics.get("total_scans", 0)
        total_tokens = metrics.get("total_tokens", 0)
        total_dupes = metrics.get("total_dupes_blocked", 0)
        tokens_saved = today_dupes * 2000

        embed = discord.Embed(
            title="⚙️ LUNARIS Master Officer Hub • Character Scanner Health",
            description="Real-time screenshot scanning performance, duplicate cache filtering, and quota metrics.",
            color=discord.Color.teal()
        )
        embed.add_field(name="📈 Today's Scans", value=f"**{today_scans}** Processed", inline=True)
        embed.add_field(name="🛡️ Duplicate Images Filtered", value=f"**{today_dupes}** (Saved ~{tokens_saved:,} tokens)", inline=True)
        embed.add_field(name="⚡ Tokens Ingested Today", value=f"**{today_tokens:,}** Tokens", inline=True)
        embed.add_field(
            name="🌐 All-Time Scanner Stats",
            value=(
                f"• **Total Completed Ingestions**: `{total_scans}`\n"
                f"• **Total Blocked Redundant Submissions**: `{total_dupes}`\n"
                f"• **Total Tokens Consumed**: `{total_tokens:,}`\n"
                f"• **Scanner health**: not checked"
            ),
            inline=False
        )
        embed.set_footer(text="Module: Scanner Health & Quota • Select a module above to switch view.")

    elif current_module == "tempvoice":
        hubs = database.get_all_temp_voice_hubs(guild.id) if guild else []
        hubs_lines = []
        for h in hubs[:10]:
            ch = guild.get_channel(h.get("hub_channel_id", 0)) if guild else None
            cat = guild.get_channel(h.get("category_id", 0)) if guild else None
            ch_str = ch.mention if ch else f"Channel ID `{h.get('hub_channel_id')}`"
            cat_str = cat.name if cat else f"Category ID `{h.get('category_id')}`"
            hubs_lines.append(f"• **{ch_str}** in **{cat_str}** (Template: `{h.get('channel_name_template', '🔊 {name}')}`)")

        hubs_text = "\n".join(hubs_lines) if hubs_lines else "*No generator hubs configured in this server.*"

        embed = discord.Embed(
            title="⚙️ Lunaris Master Officer Hub • Dynamic Voice Hubs",
            description="Join-to-Create voice generator channels and temporary voice room system.",
            color=discord.Color.dark_teal()
        )
        embed.add_field(name="🔊 Configured Generator Hubs", value=f"**{len(hubs)}** Active Hubs", inline=True)
        embed.add_field(name="🛡️ Officer Authority", value="Full Configuration Access", inline=True)
        embed.add_field(name="📋 Active Generator Channels", value=hubs_text, inline=False)
        embed.add_field(
            name="💡 How It Works",
            value=(
                "When a member joins a Generator Hub, a dedicated temporary room is automatically spawned for them. "
                "Members control room name, user limits, lock/unlock, and invites via interactive buttons."
            ),
            inline=False
        )
        embed.set_footer(text="Module: Dynamic Voice Hubs • Select a module above to switch view.")

    else:
        # Default: "onboarding"
        fields = database.get_profile_fields(active_profile.get("id", 1))
        officer_role = get_officer_role(guild) if guild else None
        assigned_role_id = active_profile.get("assigned_role_id", 0) if active_profile else 0
        assigned_role = guild.get_role(int(assigned_role_id)) if (guild and assigned_role_id) else (get_member_role(guild) if guild else None)

        embed = discord.Embed(
            title="⚙️ Lunaris Master Officer Hub • Onboarding & Profiles",
            description="Configure active game profiles, officer & member roles, and onboarding form fields.",
            color=discord.Color.gold()
        )
        embed.add_field(name="🎮 Active Profile", value=f"**{active_profile.get('name', 'Default')}**", inline=True)
        embed.add_field(name="🛡️ Officer Role", value=f"**{officer_role.name if officer_role else 'Auto-Detect'}**", inline=True)
        embed.add_field(name="⚔️ Member Role", value=f"**{assigned_role.name if assigned_role else 'None'}**", inline=True)

        field_summary = "\n".join([f"• `{f['field_label']}` ({'Required' if f['is_required'] else 'Optional'})" for f in fields]) or "None"
        embed.add_field(name="📝 Active Form Fields", value=field_summary, inline=False)
        embed.set_footer(text="Module: Tickets & Onboarding • Select a module above to switch view.")

    view = AdminDashboardView(guild=guild, current_module=current_module, profiles=profiles, interaction=interaction)
    return embed, view


class AdminSubScreenView(EphemeralAutoCloseView):
    """Sub-screen container that renders inside the SAME ephemeral message with a Back button."""
    def __init__(self, guild: Optional[discord.Guild], return_module: str = "onboarding", interaction: Optional[discord.Interaction] = None):
        super().__init__(timeout=60.0, interaction=interaction)
        self.guild = guild
        self.return_module = return_module

    @discord.ui.button(label="◀️ Back to Control Panel", style=discord.ButtonStyle.secondary, row=0)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, view = get_admin_dashboard_payload(self.guild, current_module=self.return_module, interaction=interaction)
        await interaction.response.edit_message(content="", embed=embed, view=view)


class RoleSelectView(EphemeralAutoCloseView):
    def __init__(self, target_role_type: str = "member", return_module: str = "onboarding", interaction: Optional[discord.Interaction] = None):
        super().__init__(timeout=60.0, interaction=interaction)
        self.target_role_type = target_role_type
        self.return_module = return_module
        ph = "Select Officer Role..." if target_role_type == "officer" else "Select Member Role for Active Game..."
        select = discord.ui.RoleSelect(placeholder=ph, custom_id="admin_role_select_dropdown", row=0)
        select.callback = self.role_select_callback
        self.add_item(select)

    async def role_select_callback(self, interaction: discord.Interaction):
        selected_role_id = interaction.data["values"][0]
        role_obj = interaction.guild.get_role(int(selected_role_id))

        if self.target_role_type == "officer":
            database.set_setting("officer_role_id", str(selected_role_id))
            msg = f"✅ Set **{role_obj.name}** as the Global Officer Role!"
        else:
            active_prof = database.get_active_game_profile()
            prof_id = active_prof.get("id", 1)
            prof_name = active_prof.get("name", "Active Profile")
            database.update_game_profile_role(prof_id, enable_role=True, assigned_role_id=int(selected_role_id))
            msg = f"✅ Attached role **{role_obj.name}** to **{prof_name}**!"

        embed, view = get_admin_dashboard_payload(interaction.guild, current_module=self.return_module, interaction=interaction)
        await interaction.response.edit_message(content=msg, embed=embed, view=view)

    @discord.ui.button(label="◀️ Back to Control Panel", style=discord.ButtonStyle.secondary, custom_id="btn_back_admin_panel", row=1)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module=self.return_module, interaction=interaction)
        await interaction.response.edit_message(content="", embed=embed, view=view)


class CreateGameProfileModal(discord.ui.Modal):
    def __init__(self, parent_view: Optional[EphemeralAutoCloseView] = None):
        super().__init__(title="➕ Create New Game Profile")
        self.parent_view = parent_view
        self.profile_name = discord.ui.TextInput(label="Game Name", placeholder="e.g. World of Warcraft", required=True, max_length=100)
        self.panel_title = discord.ui.TextInput(label="Ticket Panel Title", placeholder="e.g. ⚔️ WoW Guild Onboarding", required=True, max_length=100)
        self.instructions = discord.ui.TextInput(label="Instructions", placeholder="e.g. 1️⃣ Click Fill Form to submit Class & Spec.", style=discord.TextStyle.paragraph, required=True, max_length=300)
        self.sheet_tab = discord.ui.TextInput(label="Roster Tab Name", placeholder="e.g. WoW Roster", required=True, max_length=50)

        self.add_item(self.profile_name)
        self.add_item(self.panel_title)
        self.add_item(self.instructions)
        self.add_item(self.sheet_tab)

    async def on_submit(self, interaction: discord.Interaction):
        created = database.create_game_profile(
            name=self.profile_name.value.strip(),
            panel_title=self.panel_title.value.strip(),
            instructions=self.instructions.value.strip(),
            enable_picture=True,
            sheet_tab_name=self.sheet_tab.value.strip()
        )
        if self.parent_view:
            self.parent_view.on_modal_submit(interaction)
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module="onboarding", interaction=interaction)
        await interaction.response.edit_message(content=f"✅ Created game profile **{self.profile_name.value}**!", embed=embed, view=view)


class EditActiveProfileModal(discord.ui.Modal):
    def __init__(self, active_profile: dict, parent_view: Optional[EphemeralAutoCloseView] = None):
        super().__init__(title=f"✏️ Edit Profile - {active_profile.get('name', 'Active')}"[:45])
        self.active_profile = active_profile
        self.parent_view = parent_view
        self.profile_name = discord.ui.TextInput(
            label="Game Name",
            default=active_profile.get("name", ""),
            required=True,
            max_length=100
        )
        self.panel_title = discord.ui.TextInput(
            label="Ticket Panel Title",
            default=active_profile.get("panel_title", ""),
            required=True,
            max_length=100
        )
        self.instructions = discord.ui.TextInput(
            label="Instructions",
            default=active_profile.get("instructions", ""),
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=300
        )
        self.sheet_tab = discord.ui.TextInput(
            label="Roster Tab Name",
            default=active_profile.get("sheet_tab_name", "Roster"),
            required=True,
            max_length=50
        )

        self.add_item(self.profile_name)
        self.add_item(self.panel_title)
        self.add_item(self.instructions)
        self.add_item(self.sheet_tab)

    async def on_submit(self, interaction: discord.Interaction):
        prof_id = self.active_profile.get("id", 1)
        database.update_game_profile_details(
            profile_id=prof_id,
            name=self.profile_name.value.strip(),
            panel_title=self.panel_title.value.strip(),
            instructions=self.instructions.value.strip(),
            sheet_tab_name=self.sheet_tab.value.strip()
        )
        if self.parent_view:
            self.parent_view.on_modal_submit(interaction)
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module="onboarding", interaction=interaction)
        await interaction.response.edit_message(content=f"✅ Updated game profile **{self.profile_name.value}**!", embed=embed, view=view)


class AdminDashboardView(EphemeralAutoCloseView):
    def __init__(self, guild: Optional[discord.Guild], current_module: str = "onboarding", profiles: list = None, interaction: Optional[discord.Interaction] = None):
        super().__init__(timeout=60.0, interaction=interaction)
        self.guild = guild
        self.current_module = current_module
        self.profiles = profiles or database.get_all_game_profiles()
        self._build_components()

    def _build_components(self):
        # Row 0: Module Switcher Dropdown
        self.add_item(ModuleSelect(current_module=self.current_module))

        if self.current_module == "onboarding":
            if not self.profiles:
                options = [discord.SelectOption(label="No game profiles available", value="0", description="Create a profile to begin", default=True)]
                prof_select = discord.ui.Select(
                    placeholder="🎮 Switch Active Game Profile...",
                    options=options,
                    custom_id="admin_profile_select_dropdown",
                    disabled=True,
                    row=1
                )
            else:
                chunk = self.profiles[:25]
                options = [
                    discord.SelectOption(
                        label=p.get("name", f"Profile {p.get('id', 1)}")[:100],
                        value=str(p.get("id", 1)),
                        description="Click to switch active game profile"[:100],
                        default=bool(p.get("is_active"))
                    ) for p in chunk
                ]
                prof_select = discord.ui.Select(
                    placeholder="🎮 Switch Active Game Profile...",
                    options=options,
                    custom_id="admin_profile_select_dropdown",
                    row=1
                )
                prof_select.callback = self.profile_select_callback
            self.add_item(prof_select)

            # Row 2
            edit_btn = discord.ui.Button(label="✏️ Edit Details", style=discord.ButtonStyle.secondary, custom_id="admin_btn_edit_profile", row=2)
            edit_btn.callback = self.edit_profile_callback
            self.add_item(edit_btn)

            create_btn = discord.ui.Button(label="➕ Create Profile", style=discord.ButtonStyle.secondary, custom_id="admin_btn_create_profile", row=2)
            create_btn.callback = self.create_profile_callback
            self.add_item(create_btn)

            class_roles_btn = discord.ui.Button(label="🧙 Manage Class Roles", style=discord.ButtonStyle.primary, custom_id="admin_btn_class_roles", row=2)
            class_roles_btn.callback = self.manage_class_roles_callback
            self.add_item(class_roles_btn)

            # Row 3
            member_role_btn = discord.ui.Button(label="⚔️ Set Member Role", style=discord.ButtonStyle.secondary, custom_id="admin_btn_set_member_role", row=3)
            member_role_btn.callback = self.set_member_role_callback
            self.add_item(member_role_btn)

            officer_role_btn = discord.ui.Button(label="🛡️ Set Officer Role", style=discord.ButtonStyle.secondary, custom_id="admin_btn_set_officer_role", row=3)
            officer_role_btn.callback = self.set_officer_role_callback
            self.add_item(officer_role_btn)

            send_panel_btn = discord.ui.Button(label="🎫 Send Ticket Panel", style=discord.ButtonStyle.success, custom_id="admin_btn_send_panel", row=3)
            send_panel_btn.callback = self.send_ticket_panel_callback
            self.add_item(send_panel_btn)

        elif self.current_module == "roster":
            # Row 1
            sync_btn = discord.ui.Button(label="⚡ Run Mass Role Sync", style=discord.ButtonStyle.danger, custom_id="admin_btn_mass_sync", row=1)
            sync_btn.callback = self.mass_sync_callback
            self.add_item(sync_btn)

            automap_btn = discord.ui.Button(label="🤖 Auto-Map Server", style=discord.ButtonStyle.primary, custom_id="admin_btn_automap", row=1)
            automap_btn.callback = self.automap_callback
            self.add_item(automap_btn)

            # Row 2
            lineup_btn = discord.ui.Button(label="📋 View Grid Lineup", style=discord.ButtonStyle.secondary, custom_id="admin_btn_lineup", row=2)
            lineup_btn.callback = self.lineup_callback
            self.add_item(lineup_btn)

            map_roles_btn = discord.ui.Button(label="⚙️ Map Custom Roles", style=discord.ButtonStyle.secondary, custom_id="admin_btn_map_roles", row=2)
            map_roles_btn.callback = self.map_roles_callback
            self.add_item(map_roles_btn)

        elif self.current_module == "attendance":
            # Row 1
            vc_panel_btn = discord.ui.Button(label="🎙️ Launch Voice Audit Panel", style=discord.ButtonStyle.primary, custom_id="admin_btn_vc_panel", row=1)
            vc_panel_btn.callback = self.vc_panel_callback
            self.add_item(vc_panel_btn)

            sync_rh_btn = discord.ui.Button(label="📥 Sync Raid-Helper Post", style=discord.ButtonStyle.secondary, custom_id="admin_btn_sync_rh", row=1)
            sync_rh_btn.callback = self.sync_rh_callback
            self.add_item(sync_rh_btn)

            events_btn = discord.ui.Button(label="📊 View Event History", style=discord.ButtonStyle.secondary, custom_id="admin_btn_events", row=1)
            events_btn.callback = self.events_callback
            self.add_item(events_btn)

        elif self.current_module == "scanner":
            # Row 1
            refresh_btn = discord.ui.Button(label="🔄 Refresh Metrics", style=discord.ButtonStyle.primary, custom_id="admin_btn_refresh_metrics", row=1)
            refresh_btn.callback = self.refresh_metrics_callback
            self.add_item(refresh_btn)

            recent_scans_btn = discord.ui.Button(label="📋 View Recent Scans", style=discord.ButtonStyle.secondary, custom_id="admin_btn_recent_scans", row=1)
            recent_scans_btn.callback = self.recent_scans_callback
            self.add_item(recent_scans_btn)

        elif self.current_module == "tempvoice":
            # Row 1
            hubs_btn = discord.ui.Button(label="📋 View Active Hubs", style=discord.ButtonStyle.secondary, custom_id="admin_btn_view_hubs", row=1)
            hubs_btn.callback = self.view_hubs_callback
            self.add_item(hubs_btn)

            setup_hub_btn = discord.ui.Button(label="➕ Setup Hub", style=discord.ButtonStyle.success, custom_id="admin_btn_setup_hub", row=1)
            setup_hub_btn.callback = self.setup_hub_callback
            self.add_item(setup_hub_btn)

            del_hub_btn = discord.ui.Button(label="🗑️ Remove Hub", style=discord.ButtonStyle.danger, custom_id="admin_btn_del_hub", row=1)
            del_hub_btn.callback = self.del_hub_callback
            self.add_item(del_hub_btn)

            reset_hubs_btn = discord.ui.Button(label="🔄 Reset All Hubs", style=discord.ButtonStyle.secondary, custom_id="admin_btn_reset_hubs", row=1)
            reset_hubs_btn.callback = self.reset_hubs_callback
            self.add_item(reset_hubs_btn)

    # Callbacks
    async def profile_select_callback(self, interaction: discord.Interaction):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ Access denied.", ephemeral=True)
            return
        sel_id = int(interaction.data["values"][0])
        profile = database.get_game_profile(sel_id)
        if not profile:
            await interaction.response.send_message("❌ Selected game profile is invalid or has been deleted.", ephemeral=True)
            return
        database.set_active_game_profile(sel_id)
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module="onboarding", interaction=interaction)
        await interaction.response.edit_message(content="✅ **Active Game Profile Switched!**", embed=embed, view=view)

    async def edit_profile_callback(self, interaction: discord.Interaction):
        active_profile = database.get_active_game_profile()
        await self.on_modal_open(interaction, EditActiveProfileModal(active_profile, parent_view=self))

    async def create_profile_callback(self, interaction: discord.Interaction):
        await self.on_modal_open(interaction, CreateGameProfileModal(parent_view=self))

    async def manage_class_roles_callback(self, interaction: discord.Interaction):
        active_prof = database.get_active_game_profile()
        prof_id = active_prof.get("id", 1)
        embed, view = get_class_role_manager_payload(interaction.guild, prof_id, interaction=interaction)
        await interaction.response.edit_message(content="🧙 **Class Role Manager**", embed=embed, view=view)

    async def set_member_role_callback(self, interaction: discord.Interaction):
        active_prof = database.get_active_game_profile()
        prof_name = active_prof.get("name", "Active Game")
        assigned_id = active_prof.get("assigned_role_id", 0)
        curr_role = interaction.guild.get_role(int(assigned_id)) if assigned_id else get_member_role(interaction.guild)
        role_info = f"⚔️ **Active Game Profile**: `{prof_name}`\n⚔️ **Assigned Member Role**: `{curr_role.name if curr_role else 'Auto-Detect'}`"
        view = RoleSelectView(target_role_type="member", return_module="onboarding", interaction=interaction)
        await interaction.response.edit_message(content=f"{role_info}\n\nSelect the Member Role for **{prof_name}** below:", embed=None, view=view)

    async def set_officer_role_callback(self, interaction: discord.Interaction):
        curr_role = get_officer_role(interaction.guild)
        role_info = f"🛡️ **Current Officer Role**: `{curr_role.name}`" if curr_role else "🛡️ **Current Officer Role**: `Auto-Detect (Officer/Admin)`"
        view = RoleSelectView(target_role_type="officer", return_module="onboarding", interaction=interaction)
        await interaction.response.edit_message(content=f"{role_info}\n\nSelect a new Officer Role below:", embed=None, view=view)

    async def send_ticket_panel_callback(self, interaction: discord.Interaction):
        active_profile = database.get_active_game_profile()
        prof_name = active_profile.get("name", "Lunaris Onboarding")
        embed = discord.Embed(
            title=active_profile.get("panel_title", "⚔️ Lunaris Onboarding"),
            description=active_profile.get("instructions", "Click **Open Onboarding Ticket** to begin."),
            color=discord.Color.gold()
        )
        embed.set_footer(text="Lunaris Guild Management System • 24/7 Automated Bot")
        if interaction.guild and interaction.guild.icon:
            embed.set_thumbnail(url=interaction.guild.icon.url)

        embed.set_footer(text=f"Profile ID: {self.selected_profile_id} • Lunaris Guild Management System")
        view = CreateTicketView(profile_id=self.selected_profile_id)
        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message(f"✅ Onboarding Ticket Panel for **{prof_name}** sent to {interaction.channel.mention}!", ephemeral=True)

    async def mass_sync_callback(self, interaction: discord.Interaction):
        from cogs.attendance import MassRoleSyncDashboardView
        sync_view = MassRoleSyncDashboardView(guild=interaction.guild)
        await sync_view.handle_mass_sync(interaction)

    async def automap_callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("AttendanceCog")
        if cog:
            from cogs.attendance import AutoMapCategorySelectView
            embed = discord.Embed(
                title="⚡ Auto-Map Category Selection",
                description="Please select what you would like to auto-map below:\n\n"
                            "1️⃣ **🛡️ Auto-Map Guild Divisions**: Map `@Elite Field ROW` & `@Sub Field ROW` roles to Sheet tabs.\n"
                            "2️⃣ **🎭 Auto-Map Class Roles**: Map `@<Class> - ROW` roles into Database & Sheet.\n"
                            "3️⃣ **⚡ Auto-Map Everything**: Map Divisions AND Class Roles together.",
                color=discord.Color.blue()
            )
            view = AutoMapCategorySelectView(cog, return_to_admin=True, guild=self.guild, interaction=interaction)
            await interaction.response.edit_message(content="", embed=embed, view=view)
        else:
            await interaction.response.send_message("❌ AttendanceCog is not loaded.", ephemeral=True)

    async def lineup_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        res = await sheets_service.get_structured_party_layout_async(sheet_tab="Elite")
        if not res.get("success"):
            err = res.get("error", "Unknown error")
            embed = discord.Embed(title="❌ Roster Sync Error", description=f"Failed to fetch lineup: {err}", color=discord.Color.red())
            view = AdminSubScreenView(self.guild, return_module="roster", interaction=interaction)
            await interaction.edit_original_response(content="", embed=embed, view=view)
            return

        parties = res.get("parties", [])
        embed = discord.Embed(
            title="📋 MASTER GUILD LINEUP — ELITE DIVISION",
            description=f"**Lineup Division**: `Elite` | **Total Parties**: `{len(parties)}` Cards\n"
                        f"*Live party composition directly from Master Lineups*",
            color=discord.Color.blue()
        )
        for p in parties[:24]:
            members = p.get("members", [])
            if not members:
                m_text = "*Empty Party Slot*"
            else:
                lines = []
                for m in members:
                    leader_flag = " 👑 *(Leader)*" if m.get("is_leader") else ""
                    icon_str = f"`{m['class_icon']}` " if m.get("class_icon") else ""
                    lines.append(f"└ {icon_str}**{m['ign']}**{leader_flag}")
                m_text = "\n".join(lines)
            embed.add_field(name=f"🛡️ {p.get('group', 'Party')} ({len(members)}/5)", value=m_text, inline=True)

        embed.set_footer(text="Master Lineup Grid • Auto-closing after 60s inactivity")
        view = AdminSubScreenView(self.guild, return_module="roster", interaction=interaction)
        await interaction.edit_original_response(content="", embed=embed, view=view)

    async def map_roles_callback(self, interaction: discord.Interaction):
        from cogs.attendance import MapDivisionRolesModal
        await self.on_modal_open(interaction, MapDivisionRolesModal(interaction.guild_id, parent_view=self))

    async def vc_panel_callback(self, interaction: discord.Interaction):
        vc_cog = interaction.client.get_cog("VCAuditCog")
        if vc_cog and interaction.guild:
            from cogs.vc_audit import VCPresetControlView
            view = VCPresetControlView(vc_cog, interaction.guild, return_to_admin=True, interaction=interaction)
            embed = await view.build_panel_embed()
            await interaction.response.edit_message(content="", embed=embed, view=view)
        else:
            await interaction.response.send_message("❌ Voice Audit service is not currently available.", ephemeral=True)

    async def sync_rh_callback(self, interaction: discord.Interaction):
        if interaction.guild:
            from cogs.attendance import AttendanceSetupView
            view = AttendanceSetupView(interaction.channel_id, interaction.guild, return_to_admin=True, interaction=interaction)
            embed = discord.Embed(
                title="📅 Lunaris Guild Attendance Event Setup",
                description="Select which Event Panel to create in this channel below, or select **Sync Raid-Helper Post** to scan existing posts:",
                color=discord.Color.blue()
            )
            await interaction.response.edit_message(content="", embed=embed, view=view)
        else:
            await interaction.response.send_message("❌ Must be used inside a Discord server.", ephemeral=True)

    async def events_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        rows = database.execute_query(
            """
            SELECT 
                e.id,
                e.event_title,
                e.event_date,
                e.event_time,
                e.host,
                COUNT(l.id) as log_count
            FROM attendance_events e
            LEFT JOIN attendance_logs l ON e.id = l.event_id
            GROUP BY e.id, e.event_title, e.event_date, e.event_time, e.host
            ORDER BY e.id DESC
            LIMIT 5
            """,
            fetch_all=True
        ) or []
        embed = discord.Embed(
            title="📊 RECENT ATTENDANCE EVENT LOGS",
            description="Overview of recorded Raid-Helper and voice attendance audits:",
            color=discord.Color.purple()
        )
        if rows:
            for r in rows:
                embed.add_field(
                    name=f"⚔️ {r.get('event_title', 'Event')}",
                    value=f"• **Date/Time**: `{r.get('event_date', 'N/A')} {r.get('event_time', '')}`\n• **Host**: `{r.get('host', 'N/A')}`\n• **Members Logged**: `{r.get('log_count', 0)}`",
                    inline=False
                )
        else:
            embed.description = "*No past attendance event logs found in database.*"
        embed.set_footer(text="Attendance Audit Logs • Auto-closing after 60s inactivity")
        view = AdminSubScreenView(self.guild, return_module="attendance", interaction=interaction)
        await interaction.edit_original_response(content="", embed=embed, view=view)

    async def refresh_metrics_callback(self, interaction: discord.Interaction):
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module="scanner", interaction=interaction)
        await interaction.response.edit_message(content="🔄 **Character Scanner Metrics Updated!**", embed=embed, view=view)

    async def recent_scans_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        recent = database.execute_query(
            "SELECT user_id, tokens_estimated, is_duplicate, status, created_at FROM scanner_metrics ORDER BY id DESC LIMIT 8",
            fetch_all=True
        ) or []
        embed = discord.Embed(
            title="📋 RECENT CHARACTER SCAN LOGS",
            description="Latest screenshot scanning activity and duplicate image filtering:",
            color=discord.Color.teal()
        )
        if recent:
            lines = []
            for r in recent:
                u_id = r.get("user_id", 0)
                user_mention = f"<@{u_id}>"
                dupe_flag = "⚠️ **[DUPLICATE BLOCKED]**" if r.get("is_duplicate") else "✅ **[INGESTED]**"
                lines.append(f"• {dupe_flag} {user_mention} — `{r.get('tokens_estimated', 0)}` tokens (`{r.get('created_at', '')}`)")
            embed.description = "\n".join(lines)
        else:
            embed.description = "*No recent character scans recorded yet today.*"
        embed.set_footer(text="Character Scanner Health Log • Auto-closing after 60s inactivity")
        view = AdminSubScreenView(self.guild, return_module="scanner", interaction=interaction)
        await interaction.edit_original_response(content="", embed=embed, view=view)

    async def view_hubs_callback(self, interaction: discord.Interaction):
        hubs = database.get_all_temp_voice_hubs(self.guild.id) if self.guild else []
        temp_cog = interaction.client.get_cog("TempVoiceCog")
        if temp_cog and self.guild:
            embed = temp_cog._build_hubs_embed(self.guild, hubs)
        else:
            embed = discord.Embed(
                title="🔊 Configured Generator Hubs",
                description=f"Found `{len(hubs)}` active generator hubs in this server.",
                color=discord.Color.dark_teal()
            )
        embed.set_footer(text="Dynamic Voice Hubs • Auto-closing after 60s inactivity")
        view = AdminSubScreenView(self.guild, return_module="tempvoice", interaction=interaction)
        await interaction.response.edit_message(content="", embed=embed, view=view)

    async def setup_hub_callback(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="💡 Setup Generator Hub",
            description=(
                "To configure a new Join-to-Create generator hub with auto-created voice & control channels:\n\n"
                "Run `/tempvoice action:Setup Generator Hub (Officers Only) category:<Select Category>` "
                "with full Discord category autocomplete!"
            ),
            color=discord.Color.green()
        )
        view = AdminSubScreenView(self.guild, return_module="tempvoice", interaction=interaction)
        await interaction.response.edit_message(content="", embed=embed, view=view)

    async def del_hub_callback(self, interaction: discord.Interaction):
        hubs = database.get_all_temp_voice_hubs(self.guild.id) if self.guild else []
        if not hubs:
            embed = discord.Embed(
                title="🗑️ Remove Generator Hub",
                description="ℹ️ No active generator hubs found to remove in this server.",
                color=discord.Color.red()
            )
            view = AdminSubScreenView(self.guild, return_module="tempvoice", interaction=interaction)
            await interaction.response.edit_message(content="", embed=embed, view=view)
            return
        from cogs.temp_voice import DeleteHubSelectView
        view = DeleteHubSelectView(self.guild, hubs, return_module="tempvoice", interaction=interaction)
        embed = discord.Embed(
            title="🗑️ Remove Generator Hub",
            description="Select a generator channel from the dropdown below to permanently remove it:",
            color=discord.Color.red()
        )
        await interaction.response.edit_message(content="", embed=embed, view=view)

    async def reset_hubs_callback(self, interaction: discord.Interaction):
        if self.guild:
            database.delete_temp_voice_hub(self.guild.id)
        embed, view = get_admin_dashboard_payload(interaction.guild, current_module="tempvoice", interaction=interaction)
        await interaction.response.edit_message(content="✅ **All TempVoice Hubs reset for this server.**", embed=embed, view=view)


def get_class_role_manager_payload(guild: discord.Guild, prof_id: int, interaction: Optional[discord.Interaction] = None):
    active_prof = database.get_active_game_profile()
    is_enabled = database.get_class_roles_enabled(prof_id)
    mappings = database.get_class_role_mappings(prof_id)

    lines = []
    for c_name, r_id in mappings.items():
        role_obj = guild.get_role(r_id) if guild else None
        r_str = role_obj.mention if role_obj else f"ID {r_id}"
        lines.append(f"• **{c_name.title()}**: {r_str}")

    m_text = "\n".join(lines) if lines else "*No custom mappings registered. System automatically auto-detects server roles matching form input (e.g. Wizard ➔ @Wizard).*"

    status_str = "🟢 **ENABLED**" if is_enabled else "🔴 **DISABLED**"
    embed = discord.Embed(
        title=f"🧙 CLASS ROLE MANAGER — {active_prof.get('name', 'Active Profile')}",
        description=f"Automated class role assignment is {status_str}.\n\n**Registered Custom Class Mappings**:\n{m_text}",
        color=discord.Color.green() if is_enabled else discord.Color.red()
    )
    embed.set_footer(text="Auto-Detect: Recruits submitting 'Wizard' will automatically receive @Wizard role upon approval.")

    view = ClassRoleManagerView(prof_id=prof_id, is_enabled=is_enabled)
    if interaction:
        view.interaction = interaction
    return embed, view


class ClassRoleManagerView(EphemeralAutoCloseView):
    def __init__(self, prof_id: int, is_enabled: bool = True):
        super().__init__(timeout=60)
        self.prof_id = prof_id
        self.is_enabled = is_enabled

        toggle_label = "🔴 Disable Class Roles" if is_enabled else "🟢 Enable Class Roles"
        toggle_style = discord.ButtonStyle.danger if is_enabled else discord.ButtonStyle.success

        toggle_btn = discord.ui.Button(label=toggle_label, style=toggle_style, custom_id="class_role_toggle_btn", row=0)
        toggle_btn.callback = self.toggle_callback
        self.add_item(toggle_btn)

        add_btn = discord.ui.Button(label="➕ Add / Edit Class Mapping", style=discord.ButtonStyle.primary, custom_id="class_role_add_btn", row=0)
        add_btn.callback = self.add_callback
        self.add_item(add_btn)

        back_btn = discord.ui.Button(label="🔙 Back to Control Panel", style=discord.ButtonStyle.secondary, custom_id="class_role_back_btn", row=0)
        back_btn.callback = self.back_callback
        self.add_item(back_btn)

    async def toggle_callback(self, interaction: discord.Interaction):
        new_state = not self.is_enabled
        database.set_class_roles_enabled(self.prof_id, new_state)
        embed, view = get_class_role_manager_payload(interaction.guild, self.prof_id, interaction=interaction)
        await interaction.response.edit_message(content=f"✅ Class Role Auto-Grant set to **{'ENABLED' if new_state else 'DISABLED'}**!", embed=embed, view=view)

    async def add_callback(self, interaction: discord.Interaction):
        modal = AddClassRoleModal(self.prof_id, parent_view=self)
        await self.on_modal_open(interaction, modal)

    async def back_callback(self, interaction: discord.Interaction):
        embed, view = get_admin_dashboard_payload(interaction.guild, interaction=interaction)
        await interaction.response.edit_message(content="⚙️ **Lunaris Admin & Officer Control Panel**", embed=embed, view=view)


class AddClassRoleModal(discord.ui.Modal):
    def __init__(self, prof_id: int, parent_view: Optional[EphemeralAutoCloseView] = None):
        super().__init__(title="Add / Edit Class Role Mapping")
        self.prof_id = prof_id
        self.parent_view = parent_view
        self.class_name = discord.ui.TextInput(
            label="Class Name (e.g. Wizard, Knight)",
            placeholder="Wizard",
            required=True,
            max_length=50
        )
        self.role_input = discord.ui.TextInput(
            label="Discord Role Name (e.g. Wizard, @Wizard)",
            placeholder="Wizard",
            required=True,
            max_length=60
        )
        self.add_item(self.class_name)
        self.add_item(self.role_input)

    async def on_submit(self, interaction: discord.Interaction):
        if self.parent_view:
            self.parent_view.on_modal_submit()
        c_name = self.class_name.value.strip()
        r_input = self.role_input.value.strip()
        guild = interaction.guild

        role_obj = None
        
        # 1. Check numeric Role ID
        if r_input.isdigit():
            role_obj = guild.get_role(int(r_input))

        # 2. Check by Role Name / Mention
        if not role_obj:
            clean_r = r_input.lstrip("@").strip().lower()
            for r in guild.roles:
                if r.name.lower() == clean_r:
                    role_obj = r
                    break
            if not role_obj:
                for r in guild.roles:
                    if clean_r in r.name.lower():
                        role_obj = r
                        break

        if not role_obj:
            await interaction.response.send_message(f"❌ Could not find a role named **'{r_input}'** in this server. Please check the spelling.", ephemeral=True)
            return

        database.set_class_role_mapping(self.prof_id, c_name, role_obj.id)
        await interaction.response.send_message(f"✅ Successfully mapped Class **{c_name}** to Role {role_obj.mention}!", ephemeral=True)


class CreateTicketView(discord.ui.View):
    def __init__(self, profile_id: Optional[int] = None):
        super().__init__(timeout=None)
        self.profile_id = profile_id

    @discord.ui.button(
        label="Open Onboarding Ticket",
        style=discord.ButtonStyle.primary,
        custom_id="open_onboarding_ticket_btn",
        emoji="🎫"
    )
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command must be used within a server.", ephemeral=True)
            return

        cat_id = getattr(config, "TICKET_CATEGORY_ID", TICKET_CATEGORY_ID)
        category = guild.get_channel(int(cat_id)) if cat_id else None

        channel_name = f"ticket-{interaction.user.name.lower()}"[:95]
        existing_channel = discord.utils.get(guild.channels, name=channel_name)
        if existing_channel:
            await interaction.response.send_message(
                f"⚠️ You already have an active ticket: {existing_channel.mention}",
                ephemeral=True
            )
            return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True, manage_channels=True)
        }

        # Merged officer permissions
        for rid in sorted(get_effective_officer_role_ids()):
            role = guild.get_role(rid)
            if role:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True)

        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                reason=f"Lunaris Onboarding ticket for {interaction.user}"
            )
        except Exception as e:
            logger.error(f"Failed to create ticket channel: {e}")
            await interaction.response.send_message(
                "⚠️ Unable to create ticket channel. Please contact an officer.",
                ephemeral=True
            )
            return

        # Fetch bound profile or fallback to active
        target_prof_id = self.profile_id
        active_profile = database.get_game_profile(target_prof_id) if target_prof_id else None
        if not active_profile:
            active_profile = database.get_active_game_profile()
            target_prof_id = active_profile.get("id", 1) if active_profile else 1

        prof_title = active_profile.get("panel_title") or f"⚔️ Welcome to {active_profile.get('name', 'Lunaris')}!"
        embed = discord.Embed(
            title=prof_title,
            description=active_profile.get("instructions", "Click **Fill Form** below to begin onboarding."),
            color=discord.Color.blue()
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.set_footer(text=f"Profile ID: {target_prof_id} • Lunaris Guild Management System")

        view = TicketFormLauncher(profile_id=target_prof_id)
        await ticket_channel.send(content=f"Welcome {interaction.user.mention}!", embed=embed, view=view)
        await interaction.response.send_message(
            f"✅ Ticket created! Head over to {ticket_channel.mention}",
            ephemeral=True
        )


class TicketFormLauncher(discord.ui.View):
    def __init__(self, profile_id: Optional[int] = None):
        super().__init__(timeout=None)
        self.profile_id = profile_id

    @discord.ui.button(
        label="Fill Form",
        style=discord.ButtonStyle.success,
        custom_id="fill_form_btn",
        emoji="📝"
    )
    async def fill_form_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        target_prof_id = self.profile_id
        active_profile = database.get_game_profile(target_prof_id) if target_prof_id else None
        if not active_profile:
            active_profile = database.get_active_game_profile()
            target_prof_id = active_profile.get("id", 1) if active_profile else 1

        fields = database.get_profile_fields(target_prof_id)
        if not fields:
            fields = [
                {"field_key": "ign", "field_label": "In-Game Name (IGN)", "placeholder": "Enter character IGN", "is_required": 1},
                {"field_key": "current_class", "field_label": "Class", "placeholder": "Enter current class", "is_required": 1},
                {"field_key": "alt_class", "field_label": "Alt Class", "placeholder": "Enter alt class (or N/A)", "is_required": 0},
                {"field_key": "title_rank", "field_label": "Title Rank", "placeholder": "e.g. Explorer III", "is_required": 0},
            ]
        await interaction.response.send_modal(
            DynamicOnboardingModal(active_profile, fields, profile_id=target_prof_id)
        )


class SendPanelSelectView(EphemeralAutoCloseView):
    def __init__(self, profiles_list: list, interaction: Optional[discord.Interaction] = None):
        super().__init__(timeout=60, interaction=interaction)
        self.profiles_list = profiles_list or []
        self.page = 0
        self.PAGE_SIZE = 25

        active_p = next((p for p in self.profiles_list if p.get("is_active")), (self.profiles_list[0] if self.profiles_list else {}))
        self.selected_profile_id = active_p.get("id", 0)

        self._rebuild_components()

    def _rebuild_components(self):
        self.clear_items()
        total_profiles = len(self.profiles_list)

        if total_profiles == 0:
            options = [discord.SelectOption(label="No game profiles available", value="0", description="Create a profile to begin", default=True)]
            select = discord.ui.Select(placeholder="Select Game Profile...", options=options, custom_id="send_panel_profile_dropdown", disabled=True, row=0)
            self.add_item(select)
            return

        max_page = max(0, (total_profiles - 1) // self.PAGE_SIZE)
        self.page = min(self.page, max_page)
        chunk = self.profiles_list[self.page * self.PAGE_SIZE : (self.page + 1) * self.PAGE_SIZE]

        options = [
            discord.SelectOption(
                label=p.get("name", f"Profile {p.get('id', 1)}")[:100],
                value=str(p.get("id", 1)),
                description=f"Send {p.get('name')} Onboarding Panel"[:100],
                default=(p.get("id", 1) == self.selected_profile_id)
            ) for p in chunk
        ]

        select = discord.ui.Select(placeholder="Select Game Profile...", options=options, custom_id="send_panel_profile_dropdown", row=0)
        select.callback = self.on_select_change
        self.add_item(select)

        # Row 1: Pagination Buttons (when multiple pages exist)
        if max_page > 0:
            btn_prev = discord.ui.Button(label="◀ Previous", style=discord.ButtonStyle.secondary, disabled=(self.page == 0), custom_id=f"send_panel_prev_{id(self)}", row=1)
            btn_prev.callback = self.on_prev_page
            self.add_item(btn_prev)

            btn_indicator = discord.ui.Button(label=f"Page {self.page + 1}/{max_page + 1}", style=discord.ButtonStyle.secondary, disabled=True, row=1)
            self.add_item(btn_indicator)

            btn_next = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.secondary, disabled=(self.page >= max_page), custom_id=f"send_panel_next_{id(self)}", row=1)
            btn_next.callback = self.on_next_page
            self.add_item(btn_next)

        # Action Button: Confirm Send
        btn_confirm = discord.ui.Button(label="📤 Send Panel to Channel", style=discord.ButtonStyle.success, custom_id="btn_confirm_send_panel", row=2 if max_page > 0 else 1)
        btn_confirm.callback = self.confirm_send
        self.add_item(btn_confirm)

    async def on_select_change(self, interaction: discord.Interaction):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ Access denied.", ephemeral=True)
            return
        selected_id = int(interaction.data["values"][0])
        profile = database.get_game_profile(selected_id)
        if not profile:
            await interaction.response.send_message("❌ Selected game profile is invalid or has been deleted.", ephemeral=True)
            return

        self.selected_profile_id = selected_id
        self._rebuild_components()
        await interaction.response.edit_message(view=self)

    async def on_prev_page(self, interaction: discord.Interaction):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ Access denied.", ephemeral=True)
            return
        if self.page > 0:
            self.page -= 1
        self._rebuild_components()
        await interaction.response.edit_message(view=self)

    async def on_next_page(self, interaction: discord.Interaction):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ Access denied.", ephemeral=True)
            return
        max_page = max(0, (len(self.profiles_list) - 1) // self.PAGE_SIZE)
        if self.page < max_page:
            self.page += 1
        self._rebuild_components()
        await interaction.response.edit_message(view=self)

    async def confirm_send(self, interaction: discord.Interaction):
        if not is_ticket_officer_or_admin(interaction):
            await interaction.response.send_message("❌ Access denied.", ephemeral=True)
            return

        selected_profile = database.get_game_profile(self.selected_profile_id)
        if not selected_profile:
            selected_profile = database.get_active_game_profile()
            if not selected_profile:
                await interaction.response.send_message("❌ No valid game profile found.", ephemeral=True)
                return

        prof_name = selected_profile.get("name", "Lunaris Onboarding")
        embed = discord.Embed(
            title=selected_profile.get("panel_title", "⚔️ Lunaris Onboarding"),
            description=selected_profile.get("instructions", "Click **Open Onboarding Ticket** to begin."),
            color=discord.Color.gold()
        )
        embed.set_footer(text="Lunaris Guild Management System • 24/7 Automated Bot")

        if interaction.guild and interaction.guild.icon:
            embed.set_thumbnail(url=interaction.guild.icon.url)

        view = CreateTicketView(profile_id=self.selected_profile_id)
        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.edit_message(content=f"✅ Onboarding Panel for **{prof_name}** Sent!", embed=None, view=None)


class TicketOnboarding(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        self.bot.add_view(CreateTicketView())
        self.bot.add_view(TicketFormLauncher())
        self.bot.add_view(TicketOfficerApprovalView())
        logger.info("✅ Persistent ticket onboarding views registered!")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Captures gear screenshot evidence uploaded in onboarding ticket threads (B09-F09)."""
        if getattr(message.author, "bot", False):
            return

        valid_extensions = (".png", ".jpg", ".jpeg", ".webp")
        attachments = getattr(message, "attachments", [])
        image_attachments = [
            a for a in attachments
            if any(getattr(a, "filename", "").lower().endswith(ext) for ext in valid_extensions)
            or (getattr(a, "content_type", None) and str(a.content_type).startswith("image/"))
        ]
        if not image_attachments:
            return

        channel_id = getattr(message.channel, "id", None)
        if not channel_id:
            return

        # Target active pending application in this ticket channel
        pending_app = database.get_pending_application_by_channel(channel_id)
        if not pending_app:
            return

        # Verify sender identity: applicant or officer/admin (B09-F09)
        applicant_id = int(pending_app.get("user_id", 0))
        is_applicant = (message.author.id == applicant_id)
        is_officer_user = is_officer(message.author)
        if not is_applicant and not is_officer_user:
            return

        screenshot_url = image_attachments[0].url
        updated = database.update_screenshot(channel_id, screenshot_url, app_id=pending_app["id"])
        if updated:
            try:
                await message.reply(
                    f"📸 **Gear Screenshot Attached!** Received image for **{pending_app.get('ign')}** (Application #{pending_app['id']}).",
                    mention_author=False
                )
            except Exception as e_reply:
                logger.debug(f"Could not reply to screenshot in ticket channel {channel_id}: {e_reply}")

    # 🛠️ Consolidated Admin Command Group
    admin_group = app_commands.Group(
        name="admin",
        description="Officer & Admin Control Panel (Officers only)",
        default_permissions=discord.Permissions(manage_guild=True)
    )

    @admin_group.command(name="dashboard", description="Open the Officer & Admin Control Panel")
    async def admin_dashboard(self, interaction: discord.Interaction):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ **Access Denied**: You need Officer or Administrator permissions to run this command.", ephemeral=True)
            return

        embed, view = get_admin_dashboard_payload(interaction.guild, interaction=interaction)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

    @admin_group.command(name="panel", description="Spawn permanent button panels across guild channels")
    @app_commands.describe(panel_type="Select which panel to spawn")
    @app_commands.choices(panel_type=[
        app_commands.Choice(name="🎫 Onboarding Ticket Panel (Current Channel)", value="onboarding"),
        app_commands.Choice(name="⚔️ DPS Submissions Panel (#dps-submissions)", value="dps"),
        app_commands.Choice(name="🛡️ Utility Submissions Panel (#util-submissions)", value="util"),
        app_commands.Choice(name="⚡ Both DPS & Utility Submissions Panels", value="both_submissions"),
        app_commands.Choice(name="🏢 Human Resources Desk (#human-resources)", value="hr_desk"),
        app_commands.Choice(name="🛡️ Character Self-Service Desk (#character-settings)", value="self_service"),
        app_commands.Choice(name="📋 Leave of Absence (LOA) Desk", value="loa_desk"),
        app_commands.Choice(name="⚔️ Character Stat Upload Guide (#stat-check)", value="stat_check")
    ])
    async def spawn_panel(self, interaction: discord.Interaction, panel_type: app_commands.Choice[str]):
        officer_role = get_officer_role(interaction.guild)
        is_admin = interaction.user.guild_permissions.administrator
        is_officer = bool(officer_role and officer_role in interaction.user.roles)

        if not (is_admin or is_officer):
            await interaction.response.send_message("❌ **Access Denied**: You need Officer or Administrator permissions to run this command.", ephemeral=True)
            return

        if panel_type.value == "onboarding":
            profiles_list = database.get_all_game_profiles()
            if not profiles_list:
                profiles_list = [
                    {"id": 1, "name": "Ragnarok: The New World", "panel_title": "⚔️ LUNARIS Onboarding - Ragnarok", "instructions": "Click Fill Form to begin.", "is_active": True},
                    {"id": 2, "name": "General Guild", "panel_title": "🛡️ LUNARIS Community Onboarding", "instructions": "Click Fill Form to begin.", "is_active": False}
                ]

            view = SendPanelSelectView(profiles_list)
            await interaction.response.send_message("🎮 **Select Game Profile**: Choose a game profile and click **Send Panel to Channel**:", view=view, ephemeral=True)
            await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)
        elif panel_type.value == "self_service":
            profile_cog = self.bot.get_cog("ProfileCog")
            if not profile_cog or not hasattr(profile_cog, "repost_self_service_desk"):
                await interaction.response.send_message(
                    "❌ ProfileCog is not loaded or missing repost_self_service_desk. Unable to post Self-Service Desk.",
                    ephemeral=True
                )
                return
            await profile_cog.repost_self_service_desk(interaction.channel)
            await interaction.response.send_message(
                f"✅ **Character Self-Service Desk** posted in {interaction.channel.mention}!",
                ephemeral=True
            )
        elif panel_type.value == "hr_desk":
            loa_cog = self.bot.get_cog("LOADeskCog")
            if not loa_cog or not hasattr(loa_cog, "repost_loa_desk"):
                await interaction.response.send_message(
                    "❌ LOADeskCog is not loaded or missing repost_loa_desk. Unable to post Human Resources Desk.",
                    ephemeral=True
                )
                return
            await loa_cog.repost_loa_desk(interaction.channel, panel_type="hr_desk")
            await interaction.response.send_message(
                f"✅ **Human Resources Desk** posted in {interaction.channel.mention}!",
                ephemeral=True
            )
        elif panel_type.value == "loa_desk":
            loa_cog = self.bot.get_cog("LOADeskCog")
            if not loa_cog or not hasattr(loa_cog, "repost_loa_desk"):
                await interaction.response.send_message(
                    "❌ LOADeskCog is not loaded or missing repost_loa_desk. Unable to post Leave of Absence Desk.",
                    ephemeral=True
                )
                return
            await loa_cog.repost_loa_desk(interaction.channel, panel_type="loa_desk")
            await interaction.response.send_message(
                f"✅ **Leave of Absence (LOA) Desk** posted in {interaction.channel.mention}!",
                ephemeral=True
            )
        elif panel_type.value == "stat_check":
            profile_cog = self.bot.get_cog("ProfileCog")
            if profile_cog and hasattr(profile_cog, "repost_sticky_tutorial"):
                await profile_cog.repost_sticky_tutorial(interaction.channel, force=True)
                await interaction.response.send_message(f"✅ **Character Stat Upload Guide** reposted in {interaction.channel.mention}!", ephemeral=True)
            else:
                await interaction.response.send_message("❌ ProfileCog is not loaded.", ephemeral=True)
        else:
            submission_cog = self.bot.get_cog("ProgressSubmissionCog")
            if not submission_cog:
                await interaction.response.send_message("❌ ProgressSubmissionCog is not loaded.", ephemeral=True)
                return
            await submission_cog.spawn_panels_internal(interaction, panel_type.value)

    @admin_group.command(name="metrics", description="View character scanner operational volume, estimated quota, and blocked duplicates")
    async def scanner_metrics(self, interaction: discord.Interaction):
        officer_role = get_officer_role(interaction.guild)
        is_admin = interaction.user.guild_permissions.administrator
        is_officer = bool(officer_role and officer_role in interaction.user.roles)

        if not (is_admin or is_officer):
            await interaction.response.send_message("❌ **Access Denied**: Only Guild Officers can view scanner metrics.", ephemeral=True)
            return

        metrics = database.get_scanner_metrics()
        embed = discord.Embed(
            title="📊 Character Scanner Operational Metrics",
            description="Operational health and quota protection metrics for character screenshot extraction.",
            color=discord.Color.from_rgb(6, 182, 212)
        )
        embed.add_field(
            name="📅 Today's Activity",
            value=(
                f"• **Scans Completed**: `{metrics['today_scans']:,}` / 3,000 max\n"
                f"• **Est. Tokens Used**: `{metrics['today_tokens']:,}` tokens\n"
                f"• **Duplicate Scans Blocked**: `{metrics['today_dupes_blocked']:,}` (Quota Saved)"
            ),
            inline=False
        )
        embed.add_field(
            name="📈 All-Time Activity",
            value=(
                f"• **Total Scans Completed**: `{metrics['total_scans']:,}`\n"
                f"• **Total Tokens Consumed**: `{metrics['total_tokens']:,}`\n"
                f"• **Total Duplicates Blocked**: `{metrics['total_dupes_blocked']:,}`"
            ),
            inline=False
        )
        embed.set_footer(text="Lunaris Ragnarok: New World • Scanner Protection Active")
        from cogs.profile import ScannerMetricsView
        view = ScannerMetricsView()
        view.interaction = interaction
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

    @admin_group.command(name="purge_stat_check", description="Purge all chat messages and uploads from #stat-check to guarantee member privacy")
    async def purge_stat_check_cmd(self, interaction: discord.Interaction):
        officer_role = get_officer_role(interaction.guild)
        is_admin = interaction.user.guild_permissions.administrator
        is_officer = bool(officer_role and officer_role in interaction.user.roles)

        if not (is_admin or is_officer):
            await interaction.response.send_message("❌ **Access Denied**: Only Guild Officers can purge #stat-check.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        profile_cog = self.bot.get_cog("ProfileCog")
        if not profile_cog:
            await interaction.followup.send("❌ ProfileCog is not loaded.", ephemeral=True)
            return

        target_id = getattr(config, "BOT_CHANNEL_ID", 1562141810204082348)
        chan = interaction.guild.get_channel(target_id)
        if not chan:
            try:
                chan = await self.bot.fetch_channel(target_id)
            except Exception:
                pass

        if not chan:
            await interaction.followup.send(f"❌ Could not find #stat-check channel (ID: `{target_id}`).", ephemeral=True)
            return

        deleted_count = await profile_cog.purge_stat_check_channel(chan)
        await profile_cog.repost_sticky_tutorial(chan, force=True)

        await interaction.followup.send(
            f"🧹 **Anti-Spy Purge Complete**:\n"
            f"Successfully purged `{deleted_count}` messages from {chan.mention}.\n"
            f"The privacy guide has been reposted as the sole message in the channel.",
            ephemeral=True
        )

async def setup(bot: commands.Bot):
    await bot.add_cog(TicketOnboarding(bot))

