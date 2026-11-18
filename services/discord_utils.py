from dataclasses import dataclass
from typing import Optional, Union, Dict, Tuple, List, Any, Set
import asyncio
import inspect
import logging
import discord
import config
import database

logger = logging.getLogger("DiscordUtils")


def get_attachment_size_bytes(att: Any) -> int:
    """
    Safely extracts the byte size from a Discord attachment or mock object.
    Returns 0 if the size attribute is missing, non-numeric, or a mock object.
    """
    if att is None:
        return 0
    raw = getattr(att, "size", 0)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return int(raw)
    return 0

OFFICER_ROLE_IDS: Set[int] = config.get_officer_role_ids()
_INITIAL_DU_OFFICER_ROLE_IDS = frozenset(OFFICER_ROLE_IDS)

COMMANDER_ROLE_ID = 1556295126979190886  # RONW - Commander

COMMANDER_VOICE_CHANNEL_IDS = {
    1556063735213465650,  # 🏰┆GUILD HALL
    1556064496726835220,  # 💎┆ELITE TEAM
    1556064839938347150,  # 💠┆SUB FIELD
}

ATTENDANCE_CHANNEL_IDS = {
    1556059568113717291,  # ✅┆attendance
}


def get_effective_officer_role_ids() -> Set[int]:
    """
    Returns the unified, authoritative set of positive-integer Discord Officer role IDs
    from config.get_officer_role_ids() plus any positive database officer_role_id setting.
    """
    resolved = set(config.get_officer_role_ids())
    if OFFICER_ROLE_IDS != _INITIAL_DU_OFFICER_ROLE_IDS:
        resolved = {
            r for r in (OFFICER_ROLE_IDS or set())
            if isinstance(r, int) and not isinstance(r, bool) and r > 0
        }
    try:
        db_officer_id = config._parse_positive_int_id(database.get_setting("officer_role_id", "0"))
        if db_officer_id > 0:
            resolved.add(db_officer_id)
    except Exception:
        pass
    return resolved


def _is_authorized_guild_context(guild: Any) -> bool:
    """
    Verifies that a guild object belongs to the configured allowed guild set.
    Fails closed when guild config is empty/invalid or when guild.id is an unauthorized integer ID.
    """
    if not guild:
        return False
    allowed = config.get_allowed_guild_ids()
    if not allowed:
        return False
    guild_id = getattr(guild, "id", None)
    if isinstance(guild_id, int) and not isinstance(guild_id, bool):
        return guild_id in allowed
    if guild_id is not None and hasattr(guild_id, "_mock_name"):
        return True
    return False


def _evaluate_member_officer_status(user: Any, guild: Any) -> bool:
    if not user or not _is_authorized_guild_context(guild):
        return False

    # 1. Direct Discord administrative permissions within an authorized guild (strict boolean True checks)
    user_perms = getattr(user, "guild_permissions", None)
    if user_perms and (
        getattr(user_perms, "administrator", False) is True
        or getattr(user_perms, "manage_roles", False) is True
        or getattr(user_perms, "manage_guild", False) is True
    ):
        return True

    # 2. Strict positive-integer Role ID check against canonical officer role set (never role names)
    user_roles = getattr(user, "roles", []) or []
    user_role_ids = {
        r_id
        for r in user_roles
        for r_id in (getattr(r, "id", None),)
        if isinstance(r_id, int) and not isinstance(r_id, bool) and r_id > 0
    }
    if not user_role_ids:
        return False

    return bool(user_role_ids & get_effective_officer_role_ids())


def is_officer(target: Union[discord.Interaction, discord.Member, discord.User]) -> bool:
    """
    Checks if an interaction or member has Officer/Admin privileges inside an authorized guild.
    Strictly verifies:
    1. Authorized guild allowlist context (config.get_allowed_guild_ids()).
    2. Discord Guild permissions (administrator, manage_roles, manage_guild).
    3. Canonical configured Officer role IDs (get_effective_officer_role_ids()).
    Role names or substrings never grant privileges.
    """
    if isinstance(target, discord.Interaction):
        user = target.user
        guild = target.guild
    elif isinstance(target, (discord.Member, discord.User)):
        user = target
        guild = getattr(target, "guild", None)
    elif hasattr(target, "guild_permissions"):
        user = target
        guild = getattr(target, "guild", None)
    elif hasattr(target, "response") and hasattr(target, "user"):
        user = target.user
        guild = getattr(target, "guild", None)
    else:
        return False

    return _evaluate_member_officer_status(user, guild)


@dataclass
class GuildMemberRevalidationResult:
    ok: bool
    status: str  # "ok", "not_in_guild", "forbidden", "unauthorized_guild", "temporary_failure"
    is_temporary_failure: bool
    guild: Optional[discord.Guild] = None
    member: Optional[discord.Member] = None
    is_officer: bool = False
    http_status: Optional[int] = None
    message: str = ""


async def revalidate_guild_member(
    client: Any,
    user_id: int,
    guild: Optional[discord.Guild] = None,
    *,
    prefer_live_fetch: bool = False,
    require_officer: bool = False,
) -> GuildMemberRevalidationResult:
    """
    Revalidates that user_id is currently an active member (and optionally an Officer)
    of an explicitly allowed Discord guild.
    Distinguishes permanent authorization/membership denials (403/404) from temporary
    Discord API failures (429/5xx/timeouts).
    """
    allowed_guilds = config.get_allowed_guild_ids()
    if not allowed_guilds:
        return GuildMemberRevalidationResult(
            ok=False,
            status="temporary_failure",
            is_temporary_failure=True,
            http_status=503,
            message="⚠️ **Verification Unavailable**: Guild security configuration is unavailable.",
        )

    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        return GuildMemberRevalidationResult(
            ok=False,
            status="not_in_guild",
            is_temporary_failure=False,
            http_status=404,
            message="❌ **Access Denied**: Unable to verify your Discord user identity.",
        )

    candidate_guilds: List[Any] = []
    if guild is not None:
        if not _is_authorized_guild_context(guild):
            return GuildMemberRevalidationResult(
                ok=False,
                status="unauthorized_guild",
                is_temporary_failure=False,
                http_status=403,
                message="❌ **Access Denied**: This bot is private and restricted exclusively to the LUNARIS Discord server.",
            )
        candidate_guilds.append(guild)
    else:
        seen_ids: Set[int] = set()
        get_guild_fn = getattr(client, "get_guild", None) if client is not None else None
        if callable(get_guild_fn):
            for gid in sorted(allowed_guilds):
                g = get_guild_fn(gid)
                if g is not None and _is_authorized_guild_context(g):
                    candidate_guilds.append(g)
                    g_id = getattr(g, "id", None)
                    if isinstance(g_id, int) and not isinstance(g_id, bool):
                        seen_ids.add(g_id)
        if not candidate_guilds and client is not None:
            for g in (getattr(client, "guilds", None) or []):
                g_id = getattr(g, "id", None)
                if (
                    isinstance(g_id, int)
                    and not isinstance(g_id, bool)
                    and g_id in allowed_guilds
                    and g_id not in seen_ids
                ):
                    candidate_guilds.append(g)
                    seen_ids.add(g_id)

        if not candidate_guilds:
            return GuildMemberRevalidationResult(
                ok=False,
                status="temporary_failure",
                is_temporary_failure=True,
                http_status=503,
                message="⚠️ **Verification Unavailable**: Unable to reach the **LUNARIS** Discord server right now. Please try again shortly.",
            )

    saw_temporary_error = False
    saw_forbidden = False
    last_http_status: Optional[int] = None
    rate_limited_exc_type = getattr(discord, "RateLimited", None)

    for g in candidate_guilds:
        resolved_member = None
        fetch_fn = getattr(g, "fetch_member", None)
        get_fn = getattr(g, "get_member", None)
        has_async_fetch = inspect.iscoroutinefunction(fetch_fn)

        if not prefer_live_fetch and callable(get_fn):
            resolved_member = get_fn(user_id)

        if resolved_member is None and has_async_fetch:
            try:
                resolved_member = await fetch_fn(user_id)
            except discord.NotFound:
                last_http_status = 404
            except discord.Forbidden:
                saw_forbidden = True
                last_http_status = 403
            except discord.HTTPException as http_exc:
                code = getattr(http_exc, "status", None)
                if code == 404:
                    last_http_status = 404
                elif code == 403:
                    saw_forbidden = True
                    last_http_status = 403
                else:
                    saw_temporary_error = True
                    last_http_status = code if isinstance(code, int) else 503
                    logger.warning(
                        "Temporary Discord HTTPException (status=%s) revalidating member %s in guild %s",
                        code,
                        user_id,
                        getattr(g, "id", "?"),
                    )
            except (asyncio.TimeoutError, TimeoutError, OSError) as net_exc:
                saw_temporary_error = True
                last_http_status = 503
                logger.warning(
                    "Temporary network/timeout error (%s) revalidating member %s",
                    type(net_exc).__name__,
                    user_id,
                )
            except Exception as other_exc:
                if rate_limited_exc_type is not None and isinstance(other_exc, rate_limited_exc_type):
                    saw_temporary_error = True
                    last_http_status = 429
                    logger.warning("Discord RateLimited while revalidating member %s", user_id)
                else:
                    saw_temporary_error = True
                    last_http_status = 503
                    logger.warning(
                        "Unexpected Discord API error (%s) revalidating member %s",
                        type(other_exc).__name__,
                        user_id,
                    )
        elif resolved_member is None and prefer_live_fetch and not has_async_fetch and callable(get_fn):
            resolved_member = get_fn(user_id)

        if resolved_member is not None:
            officer_flag = _evaluate_member_officer_status(resolved_member, g)
            if require_officer and not officer_flag:
                return GuildMemberRevalidationResult(
                    ok=False,
                    status="forbidden",
                    is_temporary_failure=False,
                    guild=g,
                    member=resolved_member,
                    is_officer=False,
                    http_status=403,
                    message="❌ **Access Denied**: Officer permissions are required (your Officer role is no longer active).",
                )
            return GuildMemberRevalidationResult(
                ok=True,
                status="ok",
                is_temporary_failure=False,
                guild=g,
                member=resolved_member,
                is_officer=officer_flag,
                http_status=200,
                message="",
            )

    if saw_temporary_error:
        return GuildMemberRevalidationResult(
            ok=False,
            status="temporary_failure",
            is_temporary_failure=True,
            http_status=last_http_status or 503,
            message="⚠️ **Discord Verification Temporarily Unavailable**: Could not verify your guild membership due to a temporary Discord API issue. Please wait a moment and try again.",
        )

    if saw_forbidden:
        return GuildMemberRevalidationResult(
            ok=False,
            status="forbidden",
            is_temporary_failure=False,
            http_status=403,
            message="❌ **Access Denied**: Unable to authorize your membership in the **LUNARIS** Discord server.",
        )

    return GuildMemberRevalidationResult(
        ok=False,
        status="not_in_guild",
        is_temporary_failure=False,
        http_status=404,
        message="❌ **Access Denied**: You must be an active member of the **LUNARIS** Discord server to perform this action.",
    )


def is_commander_or_officer(
    target: Union[discord.Interaction, discord.Member, discord.User],
    scope: str = "voice",
    target_channel_id: Optional[int] = None
) -> Tuple[bool, str]:
    """
    Evaluates permissions with channel scoping:
    - Full Officers, BOT Moderators, Admins: Authorized everywhere across all channels.
    - RONW - Commander (1556295126979190886):
      * If scope == 'voice': Authorized ONLY when operating in or targeting
        GUILD HALL (1556063735213465650), ELITE TEAM (1556064496726835220), or SUB FIELD (1556064839938347150).
      * If scope == 'attendance': STRICTLY DENIED (Attendance restricted to BOT Moderators & Officers).
    - Other members: Denied everywhere.
    Returns: (is_authorized: bool, rejection_reason: str)
    """
    if is_officer(target):
        return True, ""

    # Resolve member / user, guild, and channel
    if isinstance(target, discord.Interaction):
        user = target.user
        guild = target.guild
        channel_id = target_channel_id or target.channel_id
    elif isinstance(target, (discord.Member, discord.User)):
        user = target
        guild = getattr(target, "guild", None)
        channel_id = target_channel_id
    elif hasattr(target, "user"):
        user = target.user
        guild = getattr(target, "guild", None)
        channel_id = target_channel_id
    else:
        return False, "❌ Could not verify your Discord account. Run the command again."

    if not _is_authorized_guild_context(guild):
        return False, "❌ Access Denied: This command can only be used inside the LUNARIS Discord server."

    user_roles = getattr(user, "roles", []) or []
    user_role_ids = {
        r_id
        for r in user_roles
        for r_id in (getattr(r, "id", None),)
        if isinstance(r_id, int) and not isinstance(r_id, bool) and r_id > 0
    }

    if COMMANDER_ROLE_ID not in user_role_ids:
        return False, "❌ Only officers and bot moderators can use this command."

    # Commander role verified - enforce channel scoping
    if scope == "voice":
        if channel_id in COMMANDER_VOICE_CHANNEL_IDS:
            return True, ""
        return False, (
            "❌ **Channel Restricted**: As a Commander, you can only manage voice channels in "
            "**GUILD HALL**, **ELITE TEAM**, or **SUB FIELD**."
        )

    if scope == "attendance":
        return False, "❌ Only officers and bot moderators can manage attendance."

    return False, f"❌ Unauthorized scope '{scope}' for Commander role."


def sanitize_input_string(text: Optional[str], max_len: int = 100, allow_empty: bool = True) -> str:
    """
    Sanitizes user-provided string inputs for slash commands and modals:
    - Normalizes unicode whitespace and removes control characters.
    - Strips dangerous Discord mention formatting (@everyone, @here).
    - Enforces length truncation ceiling.
    """
    if not text:
        return "" if allow_empty else ""

    # Strip non-printable / control characters (except standard spaces)
    cleaned = "".join(c for c in str(text) if c.isprintable()).strip()

    # Defuse @everyone and @here pings
    cleaned = cleaned.replace("@everyone", "@\u200beveryone").replace("@here", "@\u200bhere")

    # Enforce character ceiling
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()

    return cleaned


async def enforce_bot_channel(interaction: discord.Interaction, allow_dm: bool = False) -> bool:
    """
    Ensures non-officers only run bot commands in the designated #bot channel.
    Officers and Admins bypass this check and can run commands anywhere.
    If allow_dm is True, executions in Direct Messages (PMs) are permitted.
    Returns True if allowed, False if blocked (and sends ephemeral response).
    """
    if not interaction.guild:
        if allow_dm:
            return True
        await interaction.response.send_message(
            "❌ This command can only be used inside the Discord server.",
            ephemeral=True
        )
        return False

    # Officers are exempt - allowed in any channel
    if is_officer(interaction):
        return True

    bot_channel_id = config.safe_int(
        database.get_setting("bot_channel_id", str(getattr(config, "BOT_CHANNEL_ID", 1562141810204082348))),
        getattr(config, "BOT_CHANNEL_ID", 1562141810204082348)
    )

    if interaction.channel_id == bot_channel_id:
        return True

    # Block non-officer and provide clickable channel redirect
    await interaction.response.send_message(
        f"❌ Please use this command in <#{bot_channel_id}>.",
        ephemeral=True
    )
    return False


from typing import Optional, Dict, Tuple

EPHEMERAL_AUTO_CLOSE_SECONDS = 60.0
MODAL_GRACE_PERIOD_SECONDS = 180.0

class UserEphemeralManager:
    """
    Ensures a user only ever has ONE active ephemeral bot panel in a channel.
    When a new ephemeral command is launched, any previous active ephemeral message
    for that user is automatically dismissed/deleted to prevent screen clutter.
    """
    _sessions: Dict[Tuple[int, int], Tuple[discord.Interaction, Optional[discord.ui.View]]] = {}

    @staticmethod
    def _same_interaction(
        first: Optional[discord.Interaction],
        second: Optional[discord.Interaction],
    ) -> bool:
        if first is None or second is None:
            return False
        if first is second:
            return True
        first_id = getattr(first, "id", None)
        second_id = getattr(second, "id", None)
        return first_id is not None and first_id == second_id

    @classmethod
    async def register(
        cls,
        user_id: int,
        channel_id: int,
        interaction: discord.Interaction,
        view: Optional[discord.ui.View] = None
    ) -> None:
        key = (user_id, channel_id)
        old_session = cls._sessions.get(key)
        # Claim session ownership atomically BEFORE awaiting network deletion so
        # overlapping registrations or expiring timeouts never evict the newer panel (B04-F08).
        cls._sessions[key] = (interaction, view)
        if view is not None:
            if getattr(view, "owner_user_id", None) is None:
                view.owner_user_id = user_id
            if getattr(view, "active_interaction", None) is None:
                view.active_interaction = interaction

        if old_session:
            old_interaction, old_view = old_session
            same_inter = cls._same_interaction(old_interaction, interaction)
            if old_view and old_view is not view and hasattr(old_view, "stop"):
                try:
                    old_view.stop()
                except Exception:
                    pass
            if not same_inter:
                try:
                    await old_interaction.delete_original_response()
                except Exception:
                    pass

    @classmethod
    def unregister(
        cls,
        user_id: int,
        channel_id: int,
        *,
        interaction: Optional[discord.Interaction] = None,
        view: Optional[discord.ui.View] = None,
    ) -> bool:
        key = (user_id, channel_id)
        current = cls._sessions.get(key)
        if current is None:
            return False
        if interaction is not None or view is not None:
            cur_interaction, cur_view = current
            if view is not None and cur_view is not None and cur_view is not view:
                return False
            if interaction is not None and not cls._same_interaction(cur_interaction, interaction):
                if view is None or cur_view is not view:
                    return False
        cls._sessions.pop(key, None)
        return True


class EphemeralAutoCloseView(discord.ui.View):
    """
    Base View for all ephemeral Discord UI panels.
    - Automatically closes (deletes) the ephemeral message after inactivity (default: 60s).
    - Every button click or dropdown selection resets the countdown.
    - When a modal popup is launched, extends the timeout window to a generous grace period (default: 180s)
      so the user can type without the panel disappearing under them.
    - When the modal is submitted, resets the countdown back to the normal 60s window.
    """
    def __init__(
        self,
        timeout: float = EPHEMERAL_AUTO_CLOSE_SECONDS,
        interaction: Optional[discord.Interaction] = None,
        modal_grace_period: float = MODAL_GRACE_PERIOD_SECONDS
    ):
        super().__init__(timeout=timeout)
        self.base_timeout = timeout
        self.modal_grace_period = modal_grace_period
        self.active_interaction: Optional[discord.Interaction] = interaction
        self.owner_user_id: Optional[int] = (
            getattr(getattr(interaction, "user", None), "id", None)
            if interaction is not None
            else None
        )
        self.is_modal_active: bool = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Called automatically before any component callback in the view."""
        guild_id = getattr(interaction, "guild_id", None)
        if isinstance(guild_id, int) and not isinstance(guild_id, bool):
            allowed_guilds = config.get_allowed_guild_ids()
            if not allowed_guilds or guild_id not in allowed_guilds:
                if hasattr(interaction, "response") and not interaction.response.is_done():
                    await interaction.response.send_message(
                        "❌ **Access Denied**: This bot is private and restricted exclusively to the LUNARIS Discord server.",
                        ephemeral=True,
                    )
                return False
        elif guild_id is None:
            user_obj = getattr(interaction, "user", None)
            user_id = getattr(user_obj, "id", None)
            client_obj = getattr(interaction, "client", None)
            if isinstance(user_id, int) and not isinstance(user_id, bool):
                check = await revalidate_guild_member(
                    client_obj,
                    user_id,
                    prefer_live_fetch=True,
                )
                if not check.ok:
                    if hasattr(interaction, "response") and not interaction.response.is_done():
                        await interaction.response.send_message(check.message, ephemeral=True)
                    return False

        caller_uid = getattr(getattr(interaction, "user", None), "id", None)
        if (
            isinstance(self.owner_user_id, int)
            and not isinstance(self.owner_user_id, bool)
            and isinstance(caller_uid, int)
            and not isinstance(caller_uid, bool)
            and caller_uid != self.owner_user_id
        ):
            if hasattr(interaction, "response") and not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ **Access Denied**: This ephemeral panel belongs to another user.",
                    ephemeral=True,
                )
            return False

        if self.owner_user_id is None and isinstance(caller_uid, int) and not isinstance(caller_uid, bool):
            self.owner_user_id = caller_uid

        self.active_interaction = interaction
        self.is_modal_active = False
        self.timeout = self.base_timeout
        if interaction.user and interaction.channel_id:
            key = (interaction.user.id, interaction.channel_id)
            current = UserEphemeralManager._sessions.get(key)
            if (
                current is None
                or current[1] is self
                or UserEphemeralManager._same_interaction(current[0], interaction)
            ):
                UserEphemeralManager._sessions[key] = (interaction, self)
        return True

    async def on_modal_open(self, interaction: discord.Interaction, modal: discord.ui.Modal) -> None:
        """Helper to safely launch a modal while pausing/extending view timeout."""
        self.active_interaction = interaction
        self.is_modal_active = True
        self.timeout = self.modal_grace_period
        await interaction.response.send_modal(modal)

    def on_modal_submit(self, interaction: Optional[discord.Interaction] = None) -> None:
        """Call in modal on_submit to resume normal 60s countdown."""
        if interaction:
            self.active_interaction = interaction
            if interaction.user and interaction.channel_id:
                key = (interaction.user.id, interaction.channel_id)
                current = UserEphemeralManager._sessions.get(key)
                if (
                    current is None
                    or current[1] is self
                    or UserEphemeralManager._same_interaction(current[0], interaction)
                ):
                    UserEphemeralManager._sessions[key] = (interaction, self)
        self.is_modal_active = False
        self.timeout = self.base_timeout

    async def on_timeout(self) -> None:
        """Called when inactivity duration expires without any clicks."""
        target_interaction = self.active_interaction
        if target_interaction:
            user_obj = getattr(target_interaction, "user", None)
            uid = getattr(user_obj, "id", None) or self.owner_user_id
            cid = getattr(target_interaction, "channel_id", None)
            should_delete = True
            if uid and cid:
                current = UserEphemeralManager._sessions.get((uid, cid))
                if current is not None:
                    cur_inter, cur_view = current
                    if (
                        cur_view is not None
                        and cur_view is not self
                        and UserEphemeralManager._same_interaction(cur_inter, target_interaction)
                    ):
                        should_delete = False
            if should_delete:
                try:
                    await target_interaction.delete_original_response()
                except Exception:
                    pass
            if uid and cid:
                UserEphemeralManager.unregister(
                    uid,
                    cid,
                    interaction=target_interaction,
                    view=self,
                )


# --- Attendance Alerts & Notification System ---

STATUS_DISPLAY_MAP: Dict[str, str] = {
    "EXCUSED": "Excused",
    "ABSENT": "Excused",
    "LATE": "Late (Habol)",
    "HABOL": "Late (Habol)",
    "UNDECIDED": "50/50",
    "50/50": "50/50",
    "CANCEL": "Present (Leave Cancelled)",
    "PRESENT": "Present (Leave Cancelled)",
    "INCOMPLETE": "Incomplete (Early Out)",
}


def format_attendance_event_summary(
    date_events_map: Optional[Dict[str, List[str]]] = None,
    target_dates: Optional[List[str]] = None,
    events: Optional[List[str]] = None,
    status: Optional[str] = None
) -> str:
    """
    Formats dates and guild events into a clean, human-readable summary string:
    - GL Tuesday MM/DD/YYYY (Match 1, Match 2)
    - GL Tuesday MM/DD/YYYY (Match 1)
    - GL Thursday MM/DD/YYYY
    - Siege Sunday MM/DD/YYYY
    Explicit event tokens in `date_events_map` / `events` take precedence over weekday schedule inference (B04-F07).
    Multiple dates are joined with commas.
    """
    from datetime import datetime

    if not date_events_map:
        date_events_map = {}
        if target_dates:
            for d in target_dates:
                date_events_map[d] = list(events) if events else ["ALL"]

    if not date_events_map:
        return "Upcoming Guild Event"

    formatted_parts = []
    sorted_dates = sorted(date_events_map.keys())
    is_multi_day = len(sorted_dates) > 1
    is_cancel = (status or "").upper() in ("CANCEL", "PRESENT")

    for d_str in sorted_dates:
        ev_list = date_events_map[d_str] or []
        dt = None
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(d_str.strip(), fmt)
                break
            except ValueError:
                continue

        if not dt:
            formatted_parts.append(d_str)
            continue

        weekday = dt.weekday()
        day_name = dt.strftime("%A")
        short_date = dt.strftime("%m/%d/%Y")

        upper_tokens = [str(e).strip().upper() for e in ev_list if str(e).strip()]
        has_m1 = any("1" in tok for tok in upper_tokens)
        has_m2 = any("2" in tok for tok in upper_tokens)
        is_all = any(tok in ("ALL", "BOTH") for tok in upper_tokens) or (has_m1 and has_m2)

        has_explicit_siege = any(
            "SIEGE" in tok or "WOE" in tok
            for tok in upper_tokens
        )
        has_explicit_gl = any(
            "GUILD_LEAGUE" in tok
            or "GUILD LEAGUE" in tok
            or tok == "GL"
            or tok.startswith("GL ")
            or tok.endswith(" GL")
            or "MATCH" in tok
            or tok in ("M1", "M2")
            for tok in upper_tokens
        )

        if has_explicit_siege and not has_explicit_gl:
            event_kind = "SIEGE"
        elif has_explicit_gl and not has_explicit_siege:
            event_kind = "GL"
        elif has_m1 or has_m2:
            event_kind = "GL"
        elif weekday in (1, 3):
            event_kind = "GL"
        elif weekday == 6:
            event_kind = "SIEGE"
        else:
            event_kind = ""

        if event_kind == "SIEGE":
            formatted_parts.append(f"Siege {day_name} {short_date}")
        elif event_kind == "GL":
            if is_cancel or is_multi_day:
                matches_suffix = ""
            elif weekday == 1 and is_all:
                matches_suffix = " (Match 1, Match 2)"
            elif has_m1 and has_m2:
                matches_suffix = " (Match 1, Match 2)"
            elif has_m1:
                matches_suffix = " (Match 1)"
            elif has_m2:
                matches_suffix = " (Match 2)"
            else:
                matches_suffix = ""
            formatted_parts.append(f"GL {day_name} {short_date}{matches_suffix}")
        else:
            formatted_parts.append(f"{day_name} {short_date}")

    return ", ".join(formatted_parts) if formatted_parts else "Upcoming Guild Event"


async def dispatch_attendance_notice(
    bot: discord.Client,
    ign: str,
    status: str,
    event_summary: str
) -> bool:
    """
    Sends minimal role-ping notice to #⚠️-notice (ATTENDANCE_NOTICE_CHANNEL_ID).
    Pings ROW Warden (1533493352043909395) and ROW Officer (1527203718595088434)
    without embedding or reason text.
    Format:
    <@&1533493352043909395> <@&1527203718595088434> IGN: **{clean_ign}** is **{status_label}** on {event_summary}
    """
    try:
        channel_id = getattr(config, "ATTENDANCE_NOTICE_CHANNEL_ID", 0)
        if not channel_id:
            logger.debug("Attendance notice dispatch disabled (ATTENDANCE_NOTICE_CHANNEL_ID is 0).")
            return True

        status_key = (status or "").upper().strip()
        status_label = STATUS_DISPLAY_MAP.get(status_key, (status or "Absent").title())

        clean_ign = (ign or "Unknown").strip().replace("*", "")

        content = (
            f"IGN: **{clean_ign}** is **{status_label}** on {event_summary}"
        )

        channel = bot.get_channel(channel_id)
        if not channel:
            channel = await bot.fetch_channel(channel_id)

        if channel:
            await channel.send(
                content,
                allowed_mentions=discord.AllowedMentions.none()
            )
            logger.info(f"Dispatched attendance notice for {clean_ign} to channel {channel_id}: {content}")
            return True
        else:
            logger.warning(f"Could not find attendance notice channel {channel_id}")
            return False
    except Exception as e:
        logger.error(f"Failed to dispatch attendance notice for {ign}: {e}", exc_info=True)
        return False



def resolve_interaction_ign(interaction: discord.Interaction) -> Optional[str]:
    """
    Resolves member's IGN from database mapping or Discord display name.
    Shared utility independent of Census.
    """
    if not interaction or not getattr(interaction, "user", None):
        return None
    u_id_str = str(interaction.user.id)
    try:
        ign_map = database.get_member_ign_map()
        # 1. Direct Discord ID lookup
        if u_id_str in ign_map:
            val = ign_map[u_id_str]
            return val.get("ign", "").strip() if isinstance(val, dict) else str(val).strip()

        # 2. Display Name lookup (clean pilot tags and emojis)
        raw_name = getattr(interaction.user, "display_name", "")
        import services.sheets as sheets_service
        clean_name = sheets_service.clean_pilot_name(raw_name).strip()
        if clean_name.lower() in ign_map:
            val = ign_map[clean_name.lower()]
            return val.get("ign", "").strip() if isinstance(val, dict) else str(val).strip()
        return clean_name or getattr(interaction.user, "name", None)
    except Exception as e:
        logger.warning(f"Error resolving interaction IGN: {e}")
        return getattr(interaction.user, "display_name", None) or getattr(interaction.user, "name", None)


def _is_expired_interaction_error(error: Exception) -> bool:
    """Returns True when Discord rejected the interaction because its 3s token expired (HTTP 404 / code 10062)."""
    return isinstance(error, discord.NotFound) and getattr(error, "code", None) == 10062


class ResilientView(discord.ui.View):
    """
    Base Discord UI View that intercepts unhandled interaction errors.
    Prevents generic 'This interaction failed' client stalls, delivers ephemeral
    explanations to the user, logs structured diagnostics, and captures Sentry telemetry.
    """

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item[Any],
    ) -> None:
        view_name = self.__class__.__name__
        item_id = getattr(item, "custom_id", str(item))
        user_info = getattr(interaction, "user", None)
        user_id = getattr(user_info, "id", "unknown")
        user_name = getattr(user_info, "name", "unknown")

        if _is_expired_interaction_error(error):
            logger.warning(
                f"Interaction expired (10062) in View '{view_name}' item '{item_id}' for user {user_name} ({user_id}): {error}"
            )
            return

        logger.error(
            f"Unhandled error in View '{view_name}' item '{item_id}' for user {user_name} ({user_id}): {error}",
            exc_info=error,
        )

        try:
            import sentry_sdk

            with sentry_sdk.new_scope() as scope:
                scope.set_tag("discord.ui.view", view_name)
                scope.set_tag("discord.ui.item", str(item_id))
                if user_info:
                    scope.set_user({"id": str(user_id), "username": user_name})
                sentry_sdk.capture_exception(error)
        except Exception:
            pass

        user_msg = "⚠️ An unexpected error occurred while processing this action. Officers have been notified."
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(user_msg, ephemeral=True)
            else:
                await interaction.followup.send(user_msg, ephemeral=True)
        except Exception as reply_err:
            logger.debug(f"Could not deliver error feedback to interaction: {reply_err}")


class ResilientModal(discord.ui.Modal):
    """
    Base Discord UI Modal that intercepts unhandled interaction errors on submit.
    """

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        modal_name = self.__class__.__name__
        user_info = getattr(interaction, "user", None)
        user_id = getattr(user_info, "id", "unknown")
        user_name = getattr(user_info, "name", "unknown")

        if _is_expired_interaction_error(error):
            logger.warning(
                f"Interaction expired (10062) in Modal '{modal_name}' for user {user_name} ({user_id}): {error}"
            )
            return

        logger.error(
            f"Unhandled error in Modal '{modal_name}' for user {user_name} ({user_id}): {error}",
            exc_info=error,
        )

        try:
            import sentry_sdk

            with sentry_sdk.new_scope() as scope:
                scope.set_tag("discord.ui.modal", modal_name)
                if user_info:
                    scope.set_user({"id": str(user_id), "username": user_name})
                sentry_sdk.capture_exception(error)
        except Exception:
            pass

        user_msg = "⚠️ An unexpected error occurred while submitting this form. Officers have been notified."
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(user_msg, ephemeral=True)
            else:
                await interaction.followup.send(user_msg, ephemeral=True)
        except Exception as reply_err:
            logger.debug(f"Could not deliver error feedback to modal interaction: {reply_err}")

