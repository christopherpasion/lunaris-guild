import os
import sys
import time
import signal
import asyncio
import logging
import re
import tempfile
import discord
from discord.ext import commands, tasks
import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("DiscordBot")

_DSN_URL_AUTH_RE = re.compile(r"(postgres(?:ql)?://[^:/?#\s]+:)([^@/\s]+)(@)", re.IGNORECASE)
_DSN_KV_PASS_RE = re.compile(r"(\bpassword\s*=\s*)([^\s'\"]+|\'[^\']*\'|\"[^\"]*\")", re.IGNORECASE)


def _scrub_sentry_data(data):
    if not data:
        return data
    if isinstance(data, str):
        data = _DSN_URL_AUTH_RE.sub(r"\1[REDACTED]\3", data)
        data = _DSN_KV_PASS_RE.sub(r"\1[REDACTED]", data)
        token = getattr(config, "DISCORD_BOT_TOKEN", None)
        if token and len(token) > 10:
            data = data.replace(token, "[REDACTED_DISCORD_TOKEN]")
        db_pass = os.getenv("SUPABASE_DB_PASS")
        if db_pass and len(db_pass) > 3:
            data = data.replace(db_pass, "[REDACTED_DB_PASS]")
        return data
    if isinstance(data, dict):
        return {
            k: (
                "[REDACTED]"
                if any(s in str(k).lower() for s in ("token", "password", "secret", "authorization", "cookie"))
                else _scrub_sentry_data(v)
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [_scrub_sentry_data(item) for item in data]
    return data


def _sentry_before_send(event, hint):
    # Drop transient, handled discord.py Gateway reconnect handshakes
    if isinstance(event, dict) and event.get("logger") == "discord.client":
        log_msg = str((event.get("logentry") or {}).get("formatted") or event.get("message") or "")
        exc_values = (event.get("exception") or {}).get("values") or []
        is_ws_handshake = any(
            isinstance(v, dict) and v.get("type") == "WSServerHandshakeError"
            for v in exc_values
        )
        if is_ws_handshake and "Attempting a reconnect" in log_msg:
            return None
    return _scrub_sentry_data(event)


def _sentry_before_breadcrumb(crumb, hint):
    return _scrub_sentry_data(crumb)

try:
    import sentry_sdk
    from sentry_sdk.integrations.asyncio import AsyncioIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=os.getenv(
            "SENTRY_BOT_DSN",
            "https://63ed7f0aa7b39b6fb48ce27d05b8674c@o4512384463601664.ingest.us.sentry.io/4512384488570880",
        ),
        environment="staging" if config.is_staging_mode() else "production",
        send_default_pii=False,
        traces_sample_rate=0.2,
        before_send=_sentry_before_send,
        before_breadcrumb=_sentry_before_breadcrumb,
        integrations=[
            AsyncioIntegration(),
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
        ],
    )
except Exception as _sentry_err:
    logger.warning(f"Sentry SDK initialization skipped: {_sentry_err}")

# Privileged Intent Configuration: Server Members Intent enabled for auto-onboarding
intents = discord.Intents.default()
intents.members = True
if getattr(config, "ENABLE_MESSAGE_CONTENT_INTENT", False) or getattr(config, "ENABLE_GUILD_AUCTION", False):
    intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)


DM_ALLOWED_COMMANDS = {"profile"}


async def global_guild_interaction_check(interaction: discord.Interaction) -> bool:
    """Blocks any slash command or UI interaction from executing outside the authorized guild."""
    from services.discord_utils import revalidate_guild_member

    allowed_guilds = config.get_allowed_guild_ids()

    # Case 1: Direct Message (DM / PM) interaction
    if interaction.guild_id is None:
        cmd_obj = interaction.command
        root_parent = getattr(cmd_obj, "root_parent", None) if cmd_obj else None
        root_name = getattr(root_parent, "name", None) if root_parent else None
        cmd_name = root_name if isinstance(root_name, str) else (getattr(cmd_obj, "name", "") if cmd_obj else "")
        if cmd_name in DM_ALLOWED_COMMANDS:
            check = await revalidate_guild_member(bot, interaction.user.id, prefer_live_fetch=False)
            if not check.ok:
                if not interaction.response.is_done():
                    msg = (
                        check.message
                        if check.is_temporary_failure
                        else "❌ **Access Denied**: You must be an active member of the **LUNARIS** Discord server to use commands in private messages."
                    )
                    await interaction.response.send_message(msg, ephemeral=True)
                return False
            return True
        else:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ **Access Denied**: This command can only be used inside the **LUNARIS** Discord server.",
                    ephemeral=True
                )
            return False

    # Case 2: Server interaction (must be an authorized guild)
    if interaction.guild_id not in allowed_guilds:
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "❌ **Access Denied**: This bot is private and restricted exclusively to the LUNARIS Discord server.",
                ephemeral=True
            )
        return False

    return True


bot.tree.interaction_check = global_guild_interaction_check


@bot.event
async def on_error(event_method: str, *args, **kwargs):
    """Captures unhandled Discord gateway event exceptions and forwards them to Sentry."""
    exc = sys.exc_info()[1]
    logger.error(f"Unhandled exception in Discord event '{event_method}': {exc}", exc_info=True)
    try:
        import sentry_sdk

        if exc is not None:
            sentry_sdk.capture_exception(exc)
    except Exception:
        pass


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    """Captures unhandled Discord slash command exceptions and forwards them to Sentry."""
    if isinstance(error, discord.app_commands.CheckFailure):
        return
    original = getattr(error, "original", error)
    cmd_name = getattr(interaction.command, "qualified_name", "unknown")
    logger.error(f"Unhandled error in slash command '/{cmd_name}': {original}", exc_info=original)
    try:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("discord.command", cmd_name)
            sentry_sdk.capture_exception(original)
    except Exception:
        pass

    try:
        error_msg = "⚠️ An unexpected error occurred while executing this command. Officers have been alerted."
        if not interaction.response.is_done():
            await interaction.response.send_message(error_msg, ephemeral=True)
        else:
            await interaction.followup.send(error_msg, ephemeral=True)
    except Exception as reply_err:
        logger.debug(f"Could not deliver error message to interaction: {reply_err}")


@bot.event
async def on_guild_join(guild: discord.Guild):
    """Auto-leaves any unauthorized guild immediately upon being invited."""
    allowed_guilds = config.get_allowed_guild_ids()
    if not allowed_guilds:
        logger.error(
            "🚨 Guild allowlist configuration is invalid or empty; skipping destructive auto-leave for guild ID %s.",
            getattr(guild, "id", None),
        )
        return
    if guild.id not in allowed_guilds:
        logger.warning(
            f"🚨 Unauthorized invitation to guild '{guild.name}' (ID: {guild.id})! "
            f"Leaving guild immediately..."
        )
        try:
            await guild.leave()
            logger.info(f"👋 Left unauthorized guild '{guild.name}' (ID: {guild.id}).")
        except Exception as err:
            logger.error(f"Failed to leave unauthorized guild {guild.id}: {err}")

# ---------------------------------------------------------------------------
# Restart after a prolonged gateway disconnect (checked every 15 seconds).
# ---------------------------------------------------------------------------
is_connected_to_gateway = False
disconnected_timestamp: float | None = None


@tasks.loop(seconds=30.0)
async def health_heartbeat():
    """Periodically writes current timestamp to heartbeat file for Docker container HEALTHCHECK."""
    try:
        heartbeat_dir = "/tmp" if os.path.exists("/tmp") else tempfile.gettempdir()
        heartbeat_path = os.path.join(heartbeat_dir, "bot_alive.heartbeat")
        with open(heartbeat_path, "w") as f:
            f.write(f"{time.time()}\n")
    except Exception as hb_err:
        logger.debug(f"Health heartbeat write warning: {hb_err}")


@tasks.loop(seconds=15.0)
async def gateway_watchdog():
    """Background watchdog that checks for prolonged Discord gateway disconnects every 15 seconds and exits after 45 seconds for process manager restart."""
    global disconnected_timestamp, is_connected_to_gateway
    if not is_connected_to_gateway:
        if disconnected_timestamp is None:
            disconnected_timestamp = time.time()
        else:
            elapsed = time.time() - disconnected_timestamp
            if elapsed > 30.0 and elapsed <= 45.0:
                try:
                    import services.alert_service as alert_svc
                    asyncio.create_task(
                        alert_svc.send_officer_alert(
                            title="🚨 [CRITICAL] Discord Gateway Disconnect",
                            description=(
                                f"The bot process has lost connection to the Discord Gateway WebSocket.\n"
                                f"Elapsed downtime: **{elapsed:.1f}s**.\n"
                                f"Watchdog timeout is **45.0s**. If reconnection fails within **{max(0.0, 45.0 - elapsed):.1f}s**, "
                                f"PM2 will trigger an automatic restart."
                            ),
                            severity="critical",
                            fields=[
                                {"name": "Elapsed Downtime", "value": f"`{elapsed:.1f}s`", "inline": True},
                                {"name": "Process PID", "value": f"`{os.getpid()}`", "inline": True},
                                {"name": "Status", "value": "⚠️ Awaiting Gateway Reconnect", "inline": True},
                            ],
                            category="gateway_disconnect",
                        )
                    )
                except Exception:
                    pass

            if elapsed > 45.0:
                logger.critical(
                    f"🚨 Gateway Watchdog: Bot disconnected for {elapsed:.1f}s (>45s limit). "
                    f"Initiating graceful shutdown for PM2 auto-restart..."
                )
                try:
                    await graceful_shutdown("WATCHDOG_TIMEOUT")
                except Exception as shut_err:
                    logger.error(f"Error during watchdog graceful shutdown: {shut_err}")
                finally:
                    os._exit(1)
    else:
        disconnected_timestamp = None
        if not bot.is_ready():
            logger.warning(
                "⏳ Gateway Watchdog: Connected to Discord Gateway WebSocket, waiting for bot.is_ready() guild cache sync..."
            )


_last_loop_tick = time.monotonic()


@tasks.loop(seconds=5.0)
async def event_loop_lag_monitor():
    """Detects event loop starvation/lag caused by blocking synchronous calls."""
    global _last_loop_tick
    now = time.monotonic()
    delta = now - _last_loop_tick
    _last_loop_tick = now
    lag = delta - 5.0
    if lag > 2.5:
        active_tasks = []
        try:
            current = asyncio.current_task()
            for t in asyncio.all_tasks():
                if t is current or t.done():
                    continue
                coro = t.get_coro()
                coro_name = getattr(coro, "__qualname__", getattr(coro, "__name__", type(coro).__name__))
                active_tasks.append(coro_name)
                if len(active_tasks) >= 8:
                    break
        except Exception:
            pass
        task_hint = f" Active tasks: {', '.join(active_tasks)}" if active_tasks else ""
        logger.warning(
            f"⚠️ [EventLoop] Significant event loop lag detected ({lag:.2f}s)! Potential blocking synchronous I/O.{task_hint}"
        )


@tasks.loop(hours=1.0)
async def sqlite_wal_maintenance_loop():
    """Periodically truncates and checkpoints the SQLite Write-Ahead Log (WAL) to prevent unbounded file growth during long uptime."""
    try:
        import db.connection
        await asyncio.to_thread(db.connection.checkpoint_sqlite_db)
        logger.debug("Hourly SQLite WAL checkpoint completed.")
    except Exception as wal_err:
        logger.warning(f"Hourly SQLite WAL checkpoint failed: {wal_err}")


@sqlite_wal_maintenance_loop.before_loop
async def before_sqlite_wal_maintenance_loop():
    await bot.wait_until_ready()


@bot.event
async def on_connect():
    global is_connected_to_gateway, disconnected_timestamp
    if disconnected_timestamp and (time.time() - disconnected_timestamp >= 15.0):
        total_down = time.time() - disconnected_timestamp
        try:
            import services.alert_service as alert_svc
            asyncio.create_task(
                alert_svc.send_officer_alert(
                    title="🟢 [RESOLVED] Discord Bot Reconnected",
                    description="The bot has successfully re-established connection to the Discord Gateway WebSocket.",
                    severity="success",
                    fields=[
                        {"name": "Total Outage Duration", "value": f"`{total_down:.1f}s`", "inline": True},
                        {"name": "Process PID", "value": f"`{os.getpid()}`", "inline": True},
                        {"name": "Status", "value": "🟢 Online & Operational", "inline": True},
                    ],
                    category="gateway_reconnect",
                )
            )
        except Exception:
            pass

    is_connected_to_gateway = True
    disconnected_timestamp = None
    logger.info("🔌 Connected to Discord Gateway WebSocket.")


@bot.event
async def on_disconnect():
    global is_connected_to_gateway, disconnected_timestamp
    is_connected_to_gateway = False
    if disconnected_timestamp is None:
        disconnected_timestamp = time.time()
    logger.warning("⚠️ Disconnected from Discord Gateway WebSocket. Watchdog armed (checked every 15 seconds, exits after 45s disconnect).")


@bot.event
async def on_resumed():
    global is_connected_to_gateway, disconnected_timestamp
    if disconnected_timestamp and (time.time() - disconnected_timestamp >= 15.0):
        total_down = time.time() - disconnected_timestamp
        try:
            import services.alert_service as alert_svc
            asyncio.create_task(
                alert_svc.send_officer_alert(
                    title="🟢 [RESOLVED] Discord Bot Resumed Session",
                    description="The bot has successfully resumed its active Discord Gateway session without packet loss.",
                    severity="success",
                    fields=[
                        {"name": "Total Outage Duration", "value": f"`{total_down:.1f}s`", "inline": True},
                        {"name": "Process PID", "value": f"`{os.getpid()}`", "inline": True},
                        {"name": "Status", "value": "🟢 Online & Resumed", "inline": True},
                    ],
                    category="gateway_reconnect",
                )
            )
        except Exception:
            pass

    is_connected_to_gateway = True
    disconnected_timestamp = None
    logger.info("🔄 Successfully resumed Discord Gateway session.")


@bot.event
async def on_member_join(member: discord.Member):
    """Automatically assigns Class role, Division role, and syncs nickname when a mapped member joins."""
    if member.bot:
        return
    logger.info(f"👋 New member joined {member.guild.name}: {member} (ID: {member.id})")
    try:
        import database
        m_info = dict(await asyncio.to_thread(database.get_member_mapping, member.id) or {})
        existing_app = await asyncio.to_thread(database.get_member_by_user_id, member.id)
        if not m_info:
            m_info = dict(existing_app or {})
        elif existing_app:
            for key_name in ("ign", "class", "current_class", "division", "notes", "field_data"):
                if not m_info.get(key_name) and existing_app.get(key_name):
                    m_info[key_name] = existing_app[key_name]

        ign = (m_info.get("ign") if m_info else None)
        game_class = (m_info.get("class") or m_info.get("current_class") if m_info else None)

        roles_to_add = []
        # Assign class role
        if game_class and game_class.lower() not in ("n/a", "none", "adventurer", ""):
            c_role = discord.utils.get(member.guild.roles, name=game_class)
            if c_role and c_role not in member.roles:
                roles_to_add.append(c_role)

        # Assign division role if stored (B04-F04)
        raw_div = m_info.get("division") if m_info else ""
        if not raw_div and m_info and (m_info.get("notes") or m_info.get("field_data")):
            raw_div = database.extract_member_division(m_info)
        norm_div = database.normalize_division(raw_div) if raw_div else ""
        if norm_div == "Elite":
            if config.ELITE_ROLE_ID:
                e_role = member.guild.get_role(config.ELITE_ROLE_ID)
                if e_role and e_role not in member.roles:
                    roles_to_add.append(e_role)
            else:
                logger.warning(f"on_member_join: Member {member.id} mapped to Elite division, but ELITE_ROLE_ID is not configured.")
        elif norm_div == "Sub":
            if config.SUB_ROLE_ID:
                s_role = member.guild.get_role(config.SUB_ROLE_ID)
                if s_role and s_role not in member.roles:
                    roles_to_add.append(s_role)
            else:
                logger.warning(f"on_member_join: Member {member.id} mapped to Sub division, but SUB_ROLE_ID is not configured.")
        elif raw_div and str(raw_div).strip():
            logger.warning(f"on_member_join: Ignoring unrecognized or conflicting division {raw_div!r} for member {member.id}")

        if roles_to_add:
            try:
                await member.add_roles(*roles_to_add, reason="Auto-provisioned on server join")
                logger.info(f"✅ Auto-assigned roles {[r.name for r in roles_to_add]} to {member}")
            except Exception as r_err:
                logger.warning(f"Could not auto-assign roles to {member}: {r_err}")

        # Set nickname to IGN
        if ign and ign.lower() not in ("unmapped", "pending", "n/a"):
            try:
                await member.edit(nick=ign, reason="Auto-synced nickname to registered IGN")
                logger.info(f"✅ Auto-synced nickname for {member} -> '{ign}'")
            except Exception as n_err:
                logger.warning(f"Could not auto-set nickname for {member}: {n_err}")

    except Exception as e:
        logger.error(f"Error in on_member_join handler for {member.id}: {e}", exc_info=True)



_commands_synced_once = False
_tree_sync_lock = asyncio.Lock()
_tree_sync_failures = 0
_tree_sync_last_backoff = 0.0
_tree_sync_next_retry_at = 0.0
_TREE_SYNC_BASE_BACKOFF_SECONDS = 1.0
_TREE_SYNC_MAX_BACKOFF_SECONDS = 60.0
_TREE_SYNC_MIN_RETRY_SECONDS = 0.0

EXTENSIONS = [
    "cogs.ticket_onboarding",
    "cogs.vc_audit",
    "cogs.attendance",
    "cogs.temp_voice",
    "cogs.leveling",
    "cogs.profile",
    "cogs.progress_submission",
    "cogs.loa_desk",
    "cogs.guild_auction",
    "cogs.calamity_zone",
    "cogs.lunaris_onboarding",
    "cogs.storage_maintenance",
    "cogs.backup_maintenance",
]


@bot.event
async def on_ready():
    global is_connected_to_gateway, disconnected_timestamp, _commands_synced_once
    global _tree_sync_failures, _tree_sync_last_backoff, _tree_sync_next_retry_at
    is_connected_to_gateway = True
    disconnected_timestamp = None
    if not health_heartbeat.is_running():
        health_heartbeat.start()
        logger.info("Health Heartbeat active (30s interval for Docker HEALTHCHECK).")

    if not gateway_watchdog.is_running():
        gateway_watchdog.start()
        logger.info("Gateway Watchdog active (15s heartbeat, 45s max recovery window).")

    if not event_loop_lag_monitor.is_running():
        event_loop_lag_monitor.start()
        logger.info("Event Loop Lag Monitor active (5s interval, 2.5s lag threshold).")

    if not sqlite_wal_maintenance_loop.is_running():
        sqlite_wal_maintenance_loop.start()
        logger.info("SQLite WAL Maintenance Loop active (1h interval).")

    try:
        from services.outbox_worker import get_outbox_worker
        get_outbox_worker().start()
    except Exception as outbox_start_err:
        logger.error(f"Failed to start OutboxWorker: {outbox_start_err}")

    logger.info(f"Discord Bot online as {bot.user} (ID: {bot.user.id})")

    # Audit connected guilds and automatically prune any unauthorized servers
    allowed_guilds = config.get_allowed_guild_ids()
    if not allowed_guilds:
        logger.error(
            "🚨 Guild allowlist configuration is invalid or empty; skipping startup guild auto-pruning."
        )
    else:
        for guild in list(bot.guilds):
            if guild.id not in allowed_guilds:
                logger.warning(
                    f"Bot detected in unauthorized guild '{guild.name}' (ID: {guild.id}). Leaving guild immediately!"
                )
                try:
                    await guild.leave()
                    logger.info(f"Left unauthorized guild '{guild.name}' (ID: {guild.id}).")
                except Exception as err:
                    logger.error(f"Failed to leave unauthorized guild {guild.id}: {err}")

    failed_extensions = []
    for ext in EXTENSIONS:
        if ext not in bot.extensions:
            try:
                await bot.load_extension(ext)
                logger.info(f"Loaded extension: {ext}")
            except Exception as e:
                failed_extensions.append(ext)
                logger.error(f"Failed to load {ext}: {e}")

    if not _commands_synced_once:
        async with _tree_sync_lock:
            if not _commands_synced_once:
                now_mono = time.monotonic()
                if _tree_sync_next_retry_at > 0.0 and now_mono < _tree_sync_next_retry_at:
                    remaining = _tree_sync_next_retry_at - now_mono
                    logger.warning(
                        f"Skipping command tree sync during retry backoff window ({remaining:.1f}s remaining)."
                    )
                elif failed_extensions:
                    _tree_sync_failures += 1
                    _tree_sync_last_backoff = min(
                        _TREE_SYNC_MAX_BACKOFF_SECONDS,
                        _TREE_SYNC_BASE_BACKOFF_SECONDS * (2 ** max(0, _tree_sync_failures - 1)),
                    )
                    if _TREE_SYNC_MIN_RETRY_SECONDS > 0.0:
                        _tree_sync_next_retry_at = now_mono + min(
                            _TREE_SYNC_MAX_BACKOFF_SECONDS,
                            _TREE_SYNC_MIN_RETRY_SECONDS * (2 ** max(0, _tree_sync_failures - 1)),
                        )
                    logger.error(
                        f"Deferring command tree sync because {len(failed_extensions)} extension(s) failed to load: {failed_extensions}"
                    )
                else:
                    try:
                        synced_global = await bot.tree.sync()
                        _commands_synced_once = True
                        _tree_sync_failures = 0
                        _tree_sync_last_backoff = 0.0
                        _tree_sync_next_retry_at = 0.0
                        cmd_names = [cmd.name for cmd in synced_global]
                        logger.info(f"Synced {len(synced_global)} global slash commands: {cmd_names}")
                    except Exception as e:
                        _tree_sync_failures += 1
                        _tree_sync_last_backoff = min(
                            _TREE_SYNC_MAX_BACKOFF_SECONDS,
                            _TREE_SYNC_BASE_BACKOFF_SECONDS * (2 ** max(0, _tree_sync_failures - 1)),
                        )
                        if _TREE_SYNC_MIN_RETRY_SECONDS > 0.0:
                            _tree_sync_next_retry_at = time.monotonic() + min(
                                _TREE_SYNC_MAX_BACKOFF_SECONDS,
                                _TREE_SYNC_MIN_RETRY_SECONDS * (2 ** max(0, _tree_sync_failures - 1)),
                            )
                        logger.error(f"Failed to sync command tree: {e}")


@bot.command(name="sync")
@commands.has_permissions(administrator=True)
async def sync_cmd(ctx: commands.Context):
    """Force instant slash command cleanup and global sync."""
    global _commands_synced_once, _tree_sync_failures, _tree_sync_last_backoff, _tree_sync_next_retry_at
    try:
        await ctx.message.delete()
    except Exception:
        pass

    try:
        allowed_guilds = config.get_allowed_guild_ids()
        for guild in bot.guilds:
            if guild.id in allowed_guilds:
                try:
                    bot.tree.clear_commands(guild=guild)
                    await bot.tree.sync(guild=guild)
                except Exception:
                    pass
        synced = await bot.tree.sync()
        _commands_synced_once = True
        _tree_sync_failures = 0
        _tree_sync_last_backoff = 0.0
        _tree_sync_next_retry_at = 0.0
        msg = await ctx.send(f"✅ Successfully cleared duplicate guild commands and synced {len(synced)} global slash commands!")
        await asyncio.sleep(5)
        try:
            await msg.delete()
        except Exception:
            pass
    except Exception as e:
        msg = await ctx.send(f"❌ Failed to sync slash commands: {e}")
        await asyncio.sleep(5)
        try:
            await msg.delete()
        except Exception:
            pass


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    """Suppress CommandNotFound noise from casual `!` messages and handle prefix command failures cleanly."""
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, (commands.MissingPermissions, commands.CheckFailure)):
        logger.info("Prefix command '%s' denied for user %s: %s", getattr(ctx.command, "name", "unknown"), getattr(ctx.author, "id", "unknown"), error)
        return
    logger.error(
        "Unhandled prefix command error in %s: %s",
        getattr(ctx.command, "name", "unknown"),
        error,
        exc_info=error,
    )




_INSTANCE_LOCK_FH = None


def _acquire_single_instance_lock() -> bool:
    """Acquires an exclusive OS file lock on Linux/POSIX and Windows so duplicate bot.py processes cannot run concurrently."""
    global _INSTANCE_LOCK_FH
    lock_name = "ahc-bot-staging.lock" if config.is_staging_mode() else "ahc-bot.lock"
    try:
        import fcntl
        lock_dir = "/tmp" if os.path.exists("/tmp") else tempfile.gettempdir()
        lock_path = os.path.join(lock_dir, lock_name)
        try:
            fh = open(lock_path, "w")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fh.write(str(os.getpid()))
            fh.flush()
            _INSTANCE_LOCK_FH = fh
            return True
        except OSError:
            return False
    except ImportError:
        pass

    try:
        import msvcrt
        lock_path = os.path.join(tempfile.gettempdir(), lock_name)
        try:
            fh = open(lock_path, "a+b")
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            fh.seek(0)
            fh.truncate(0)
            fh.write(f"{os.getpid()}\n".encode("utf-8"))
            fh.flush()
            _INSTANCE_LOCK_FH = fh
            return True
        except (OSError, IOError):
            return False
    except ImportError:
        return True


async def graceful_shutdown(sig_name: str = "SIGTERM"):
    """Gracefully disconnects from the Discord Gateway, stops task loops, and releases process locks."""
    logger.info(f"🛑 Received {sig_name}. Initiating graceful bot shutdown...")
    if health_heartbeat.is_running():
        health_heartbeat.stop()
    if gateway_watchdog.is_running():
        gateway_watchdog.stop()
    if event_loop_lag_monitor.is_running():
        event_loop_lag_monitor.stop()
    if sqlite_wal_maintenance_loop.is_running():
        sqlite_wal_maintenance_loop.stop()

    try:
        from services.outbox_worker import get_outbox_worker
        await get_outbox_worker().stop()
    except Exception as outbox_stop_err:
        logger.debug(f"OutboxWorker shutdown notice: {outbox_stop_err}")
    try:
        if not bot.is_closed():
            await bot.close()
            logger.info("✅ Discord Gateway WebSocket connection closed cleanly (Opcode 1000).")
    except Exception as close_err:
        logger.error(f"Error during bot.close(): {close_err}")
    finally:
        # Drain PostgreSQL connection pool
        try:
            import services.supabase_service
            services.supabase_service.close_pg_pool()
            logger.info("Closed Supabase PostgreSQL connection pool.")
        except Exception as pool_err:
            logger.debug(f"PostgreSQL pool shutdown notice: {pool_err}")

        # Truncate SQLite WAL
        try:
            import db.connection
            db.connection.checkpoint_sqlite_db()
        except Exception as wal_err:
            logger.debug(f"SQLite WAL checkpoint notice: {wal_err}")

        global _INSTANCE_LOCK_FH
        if _INSTANCE_LOCK_FH:
            try:
                _INSTANCE_LOCK_FH.close()
                _INSTANCE_LOCK_FH = None
                logger.info("🔓 Released single-instance process lock.")
            except Exception:
                pass


async def main():
    if not _acquire_single_instance_lock():
        logger.critical("🚨 Another instance of bot.py is already running on this host! Exiting to prevent duplicate Gateway login...")
        sys.exit(1)

    # Register OS signal handlers for graceful shutdown (SIGINT / SIGTERM)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda s=sig: asyncio.create_task(graceful_shutdown(s.name)))
        except NotImplementedError:
            try:
                signal.signal(sig, lambda s, f: asyncio.create_task(graceful_shutdown(signal.Signals(s).name)))
            except Exception:
                pass

    if config.is_staging_mode():
        try:
            config.validate_staging_config()
            logger.info("🛡️ Staging configuration validated: isolated test environment confirmed.")
        except Exception as stg_err:
            logger.critical(f"🚨 Staging Configuration Validation Failed: {stg_err}. Exiting before connecting...")
            sys.exit(1)

    if not config.DISCORD_BOT_TOKEN:
        logger.error("❌ DISCORD_BOT_TOKEN is missing from .env file! Exiting...")
        sys.exit(1)

    try:
        config.validate_guild_config()
    except ValueError as cfg_err:
        logger.error(f"❌ Guild configuration validation failed: {cfg_err}. Exiting before connecting...")
        sys.exit(1)

    try:
        await bot.start(config.DISCORD_BOT_TOKEN)
    except (asyncio.CancelledError, KeyboardInterrupt):
        logger.info("Bot execution cancelled or interrupted. Shutting down cleanly...")
    except Exception as e:
        logger.critical(f"❌ bot.start encountered fatal error: {e}")
        sys.exit(1)
    finally:
        if not bot.is_closed():
            await graceful_shutdown("SHUTDOWN_FINALLY")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped manually via KeyboardInterrupt.")
    except Exception as err:
        logger.critical(f"Fatal crash in bot event loop: {err}")
        sys.exit(1)
