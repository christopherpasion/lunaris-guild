"""
services/supabase_service.py
PostgreSQL / Supabase client for member profiles and raid rosters.
Synchronizes member records and combat stats with the central database.
"""

import os
import sys
import re
import json
import hashlib
import logging
import threading
import time
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager
from urllib.parse import urlsplit
import psycopg2
from psycopg2 import pool
from psycopg2.extras import Json
from typing import Optional, Dict, Any, List, Union

logger = logging.getLogger("SupabaseService")

DB_HOST = os.getenv("SUPABASE_DB_HOST", "aws-0-ap-northeast-1.pooler.supabase.com")
DB_PORT = int(os.getenv("SUPABASE_DB_PORT", "5432"))
DB_USER = os.getenv("SUPABASE_DB_USER", "")
DB_PASS = os.getenv("SUPABASE_DB_PASS", "")
DB_NAME = os.getenv("SUPABASE_DB_NAME", "postgres")

# Full PostgreSQL connection URI if specified (validated structurally at connection/pool init)
DATABASE_URL = os.getenv("DATABASE_URL")

_DSN_URL_AUTH_RE = re.compile(r"(postgres(?:ql)?://[^:/?#\s]+:)([^@/\s]+)(@)", re.IGNORECASE)
_DSN_KV_PASS_RE = re.compile(r"(\bpassword\s*=\s*)([^\s'\"]+|\'[^\']*\'|\"[^\"]*\")", re.IGNORECASE)


def _redact_dsn_credentials(message: Any) -> str:
    """Scrubs PostgreSQL URI passwords and discrete DB_PASS values from log diagnostics."""
    rendered = str(message)
    rendered = _DSN_URL_AUTH_RE.sub(r"\1[REDACTED]\3", rendered)
    rendered = _DSN_KV_PASS_RE.sub(r"\1[REDACTED]", rendered)
    if DB_PASS:
        rendered = rendered.replace(DB_PASS, "[REDACTED]")
    return rendered


def validate_postgres_dsn(raw_dsn: Optional[str]) -> str:
    """
    Validates a PostgreSQL connection URI (postgresql:// or postgres://) across any
    Supabase pooler region, direct host, or standard PostgreSQL endpoint.
    Raises ValueError on malformed URIs, unsupported schemes, missing hosts, or invalid ports.
    """
    if not isinstance(raw_dsn, str) or not raw_dsn.strip():
        raise ValueError("PostgreSQL DSN must be a non-empty string.")
    cleaned = raw_dsn.strip()
    upper_dsn = cleaned.upper()
    if "[YOUR-PASSWORD]" in upper_dsn or "<PASSWORD>" in upper_dsn or "[PASSWORD]" in upper_dsn:
        raise ValueError("PostgreSQL DSN contains an unreplaced password placeholder.")

    try:
        parsed = urlsplit(cleaned)
        scheme = (parsed.scheme or "").lower()
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"Malformed PostgreSQL DSN: {_redact_dsn_credentials(exc)}") from exc

    if scheme not in ("postgres", "postgresql"):
        raise ValueError(f"Unsupported PostgreSQL DSN scheme: {parsed.scheme!r}")
    if not hostname:
        raise ValueError("PostgreSQL DSN is missing a valid hostname.")

    lower_host = hostname.lower()
    if ".pooler." in lower_host and lower_host.endswith(".supabase.co"):
        raise ValueError(
            "Invalid Supabase pooler hostname ending in '.supabase.co'; "
            "Supabase pooler endpoints use '.pooler.supabase.com'."
        )

    return cleaned


CLASS_MAP = {
    "lord knight": "Lord Knight",
    "paladin": "Paladin",
    "high wizard": "High Wizard",
    "professor": "Professor",
    "scholar": "Professor",
    "druid": "Druid",
    "alithea": "Druid",
    "sniper": "Sniper",
    "bard": "Bard",
    "clown": "Bard",
    "dancer": "Dancer",
    "gypsy": "Dancer",
    "high priest": "High Priest",
    "champion": "Champion",
    "assassin x": "Assassin X",
    "assassin cross": "Assassin X",
    "sinx": "Assassin X",
    "sin x": "Assassin X",
    "stalker": "Stalker",
    "whitesmith": "Whitesmith",
    "creator": "Creator",
    "rebel": "Rebel",
    "night watch": "Rebel",
    "nightwatch": "Rebel"
}

_cached_guild_id: Optional[str] = None
_guild_cache_lock = threading.Lock()
_tx_state = threading.local()


def invalidate_guild_id_cache() -> None:
    """Clears the in-process cached primary guild UUID."""
    global _cached_guild_id
    with _guild_cache_lock:
        _cached_guild_id = None


def commit_guild_id_cache(guild_uuid: Optional[str]) -> None:
    """Publishes a resolved primary guild UUID into the cache only after transaction commit."""
    global _cached_guild_id
    if guild_uuid and isinstance(guild_uuid, str) and guild_uuid.strip():
        with _guild_cache_lock:
            _cached_guild_id = guild_uuid.strip()


def normalize_class(val: Any, default_class: Optional[str] = None) -> Optional[str]:
    if not val:
        return default_class
    c = str(val).strip().lower()
    return CLASS_MAP.get(c, default_class)


def normalize_role(val: Any, main_class: Optional[str]) -> str:
    if main_class == "High Priest":
        return "Healer"
    if str(val).strip().upper() in ("UTILITY", "SUPPORT") or main_class in ("Lord Knight", "Paladin", "Whitesmith"):
        return "Support"
    return "DPS"


_pg_pool: Optional[pool.ThreadedConnectionPool] = None
_pg_pool_lock = threading.Lock()

_WRAPPER_INTERNAL_ATTRS = frozenset({"_conn", "_pool", "_is_closed", "_close_lock"})


class PooledConnectionWrapper:
    """
    Thread-safe proxy wrapper around a pooled psycopg2 connection.
    Delegates `autocommit` reads and writes directly to the underlying connection,
    returns healthy connections to the pool in a clean transactional state (`autocommit = False`),
    and evicts broken/closed connections via `putconn(..., close=True)`.
    """
    def __init__(self, conn, pool_ref: pool.ThreadedConnectionPool):
        object.__setattr__(self, "_conn", conn)
        object.__setattr__(self, "_pool", pool_ref)
        object.__setattr__(self, "_is_closed", False)
        object.__setattr__(self, "_close_lock", threading.Lock())

    @property
    def autocommit(self) -> bool:
        return bool(getattr(self._conn, "autocommit", False))

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        self._conn.autocommit = bool(value)

    @property
    def closed(self) -> int:
        if self._is_closed:
            return 1
        return int(getattr(self._conn, "closed", 0))

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _WRAPPER_INTERNAL_ATTRS:
            object.__setattr__(self, name, value)
        elif name == "autocommit":
            self._conn.autocommit = bool(value)
        else:
            setattr(self._conn, name, value)

    def close(self):
        with self._close_lock:
            if self._is_closed:
                return
            object.__setattr__(self, "_is_closed", True)

        if self._pool and self._conn:
            discard_conn = bool(getattr(self._conn, "closed", 0))
            try:
                if not discard_conn:
                    was_autocommit = bool(getattr(self._conn, "autocommit", False))
                    if not was_autocommit:
                        try:
                            self._conn.rollback()
                        except Exception as rb_err:
                            logger.debug(f"Error rolling back connection: {_redact_dsn_credentials(rb_err)}")
                            discard_conn = True
                    if not discard_conn and was_autocommit:
                        try:
                            self._conn.autocommit = False
                        except Exception as ac_err:
                            logger.debug(f"Error resetting connection autocommit: {_redact_dsn_credentials(ac_err)}")
                            discard_conn = True
            finally:
                try:
                    if discard_conn:
                        try:
                            self._pool.putconn(self._conn, close=True)
                        except TypeError:
                            self._pool.putconn(self._conn)
                    else:
                        self._pool.putconn(self._conn)
                except Exception as e:
                    logger.debug(f"Error returning connection to pool: {_redact_dsn_credentials(e)}")

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if self._conn and not getattr(self._conn, "closed", 0):
                if exc_type is None:
                    if not getattr(self._conn, "autocommit", False):
                        self._conn.commit()
                else:
                    if not getattr(self._conn, "autocommit", False):
                        try:
                            self._conn.rollback()
                        except Exception:
                            pass
        finally:
            self.close()
        return False


_PooledConnProxy = PooledConnectionWrapper


PRODUCTION_SUPABASE_PROJECT_ID = "tfqhplolzyntugivmens"

# Strict allowlist of non-production database targets for test environments
ALLOWED_TEST_DB_PROJECTS = frozenset({
    "eyevqyxslwlwwvotewuf",  # Disposable staging Supabase project
})


def is_test_environment() -> bool:
    """
    Explicit test mode check.
    Activated deterministically by:
    - LUNARIS_TEST_MODE env var ('true', '1')
    - PYTEST_CURRENT_TEST env var (set by pytest runner)
    - ENVIRONMENT env var in ('test', 'testing')
    """
    return (
        os.getenv("LUNARIS_TEST_MODE", "").strip().lower() in ("1", "true", "yes")
        or "PYTEST_CURRENT_TEST" in os.environ
        or os.getenv("ENVIRONMENT", "").strip().lower() in ("test", "testing")
    )


def assert_database_target_allowed(target: str, context: str = "connection"):
    """
    Enforces that test environments NEVER target production Supabase.
    In test mode, connections targeting production Supabase project 'tfqhplolzyntugivmens'
    fail closed immediately.
    In normal production mode, authorized database targets pass without false positives.
    """
    clean_target = str(target or "").strip()
    if is_test_environment():
        if PRODUCTION_SUPABASE_PROJECT_ID in clean_target:
            raise RuntimeError(
                f"CRITICAL ISOLATION BREACH: Test execution ({context}) attempted connection targeting "
                f"production Supabase project '{PRODUCTION_SUPABASE_PROJECT_ID}'. Tests must never target production."
            )


PG_KEEPALIVE_KWARGS = {
    "connect_timeout": 8,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 5,
}


def get_pg_pool() -> Optional[pool.ThreadedConnectionPool]:
    """Initializes or returns the thread-safe Supabase connection pool (minconn=2, maxconn=10)."""
    global _pg_pool
    if _pg_pool is not None and not _pg_pool.closed:
        return _pg_pool
    with _pg_pool_lock:
        if _pg_pool is not None and not _pg_pool.closed:
            return _pg_pool
        # Production Test Isolation Guard:
        target_check = f"{DATABASE_URL} {DB_HOST} {DB_USER}"
        assert_database_target_allowed(target_check, context="pool initialization")
        try:
            import config
            if config.is_staging_mode():
                config.validate_staging_config()
        except Exception as stg_err:
            logger.critical(f"Supabase connection pool blocked in staging: {stg_err}")
            return None
        try:
            if DATABASE_URL and str(DATABASE_URL).strip():
                validated_dsn = validate_postgres_dsn(DATABASE_URL)
                _pg_pool = pool.ThreadedConnectionPool(
                    minconn=2,
                    maxconn=10,
                    dsn=validated_dsn,
                    **PG_KEEPALIVE_KWARGS,
                )
            elif DB_USER and DB_PASS:
                _pg_pool = pool.ThreadedConnectionPool(
                    minconn=2,
                    maxconn=10,
                    host=DB_HOST,
                    port=DB_PORT,
                    user=DB_USER,
                    password=DB_PASS,
                    dbname=DB_NAME,
                    **PG_KEEPALIVE_KWARGS,
                )
            else:
                return None
        except Exception as e:
            logger.warning(f"Could not initialize Supabase connection pool: {_redact_dsn_credentials(e)}")
            return None
    return _pg_pool


def close_pg_pool():
    """Gracefully closes all pooled Supabase connections."""
    global _pg_pool
    with _pg_pool_lock:
        if _pg_pool and not _pg_pool.closed:
            try:
                _pg_pool.closeall()
            except Exception:
                pass
            _pg_pool = None


def get_pg_connection():
    """Establishes or checks out a connection to Supabase via ThreadedConnectionPool or direct fallback."""
    # Production Test Isolation Guard:
    target_check = f"{DATABASE_URL} {DB_HOST} {DB_USER}"
    assert_database_target_allowed(target_check, context="direct connection")

    p = get_pg_pool()
    if p:
        for attempt in range(3):
            try:
                conn = p.getconn()
                if conn is not None and getattr(conn, "closed", 0):
                    try:
                        p.putconn(conn, close=True)
                    except TypeError:
                        p.putconn(conn)
                    continue

                if conn is not None:
                    # Validate transaction state: if dirty/open from prior borrower, roll it back
                    status = getattr(conn, "status", None)
                    if status is not None and status != 0:
                        try:
                            conn.rollback()
                        except Exception:
                            # Socket was severed by remote peer; discard and retry
                            try:
                                p.putconn(conn, close=True)
                            except TypeError:
                                p.putconn(conn)
                            continue

                    if getattr(conn, "autocommit", False):
                        conn.autocommit = False
                    return PooledConnectionWrapper(conn, p)
            except pool.PoolError as pe:
                if attempt < 2:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                logger.warning(
                    f"Pool checkout exhausted after {attempt + 1} attempts, falling back to direct connection: {_redact_dsn_credentials(pe)}"
                )
            except Exception as e:
                logger.warning(
                    f"Pool checkout failed, falling back to direct connection: {_redact_dsn_credentials(e)}"
                )
                break

    if DATABASE_URL and str(DATABASE_URL).strip():
        validated_dsn = validate_postgres_dsn(DATABASE_URL)
        return psycopg2.connect(validated_dsn, **PG_KEEPALIVE_KWARGS)
    if not DB_USER or not DB_PASS:
        raise ValueError("Supabase database credentials (DATABASE_URL or SUPABASE_DB_USER / SUPABASE_DB_PASS) not configured.")
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        password=DB_PASS,
        dbname=DB_NAME,
        **PG_KEEPALIVE_KWARGS,
    )


@contextmanager
def _db_transaction(conn):
    """
    Executes database statements inside an explicit atomic PostgreSQL transaction
    across both pooled (PooledConnectionWrapper) and direct connections.
    Commits only when all statements succeed, rolls back on any exception, and
    publishes _cached_guild_id strictly after commit succeeds (B02-F03, B02-F04).
    """
    prev_autocommit = bool(getattr(conn, "autocommit", False))
    prev_depth = getattr(_tx_state, "depth", 0)
    if prev_depth == 0:
        _tx_state.pending_guild_id = None
        _tx_state.used_cached_guild_id = False
    _tx_state.depth = prev_depth + 1
    cur = None
    try:
        if prev_autocommit:
            conn.autocommit = False
        cur = conn.cursor()
        yield cur
        if prev_depth == 0:
            conn.commit()
            pending_gid = getattr(_tx_state, "pending_guild_id", None)
            if pending_gid:
                commit_guild_id_cache(pending_gid)
    except Exception:
        if prev_depth == 0:
            _tx_state.pending_guild_id = None
            if getattr(_tx_state, "used_cached_guild_id", False):
                invalidate_guild_id_cache()
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    finally:
        _tx_state.depth = prev_depth
        if prev_depth == 0:
            _tx_state.pending_guild_id = None
            _tx_state.used_cached_guild_id = False
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        try:
            if bool(getattr(conn, "autocommit", False)) != prev_autocommit:
                conn.autocommit = prev_autocommit
        except Exception:
            pass


_auth_db_transaction = _db_transaction


def get_guild_id(cur, guild_name: str = "LUNARIS") -> str:
    """
    Retrieves or creates the guild UUID (default 'LUNARIS') inside the caller's transaction.
    Uses transaction-scoped advisory locking on first creation and defers caching until
    after the enclosing transaction commits (B02-F04).
    """
    target_name = str(guild_name or "LUNARIS").strip() or "LUNARIS"
    is_primary_guild = target_name.upper() == "LUNARIS"

    if is_primary_guild:
        with _guild_cache_lock:
            cached = _cached_guild_id
        if cached:
            if getattr(_tx_state, "depth", 0) > 0:
                _tx_state.used_cached_guild_id = True
            return cached

    cur.execute(
        "SELECT id FROM public.guilds WHERE name = %s ORDER BY created_at ASC, id ASC LIMIT 1",
        (target_name,),
    )
    row = cur.fetchone()
    if not row:
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s));",
            (f"public.guilds:{target_name.lower()}",),
        )
        cur.execute(
            """
            INSERT INTO public.guilds (name, server_name)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            RETURNING id;
            """,
            (target_name, f"{target_name} Guild"),
        )
        row = cur.fetchone()
        if not row:
            cur.execute(
                "SELECT id FROM public.guilds WHERE name = %s ORDER BY created_at ASC, id ASC LIMIT 1",
                (target_name,),
            )
            row = cur.fetchone()

    if not row or not row[0]:
        raise RuntimeError(f"Unable to resolve or create guild record for {target_name!r}")

    resolved_id = str(row[0])
    if is_primary_guild and getattr(_tx_state, "depth", 0) > 0:
        _tx_state.pending_guild_id = resolved_id
    return resolved_id


_CLASS_NAME_BUILD_BLACKLIST = {
    "lord knight", "knight", "swordsman",
    "paladin", "crusader",
    "high wizard", "wizard", "mage",
    "professor", "prof", "scholar", "sage", "sorcerer",
    "druid", "alithea",
    "sniper", "hunter", "archer",
    "bard", "clown",
    "dancer", "gypsy",
    "high priest", "priest", "acolyte",
    "champion", "monk",
    "assassin x", "assassin cross", "assassin", "thief",
    "stalker", "rogue",
    "whitesmith", "blacksmith", "merchant",
    "creator", "alchemist", "biochemist",
    "rebel", "night watch", "gunslinger",
    "general",
}


def sanitize_build_type(raw_build: Any, main_class: Optional[str] = None) -> str:
    """
    Returns a clean build_type string, rejecting empty values, 'General',
    or any canonical/legacy class name so Column B class names never leak into Column D (BUILD).
    """
    val = str(raw_build or "").strip()
    if not val:
        return ""
    low = val.lower()
    if low in _CLASS_NAME_BUILD_BLACKLIST:
        return ""
    if main_class and low == str(main_class).strip().lower():
        return ""
    return val


def sync_member_profile_to_supabase(
    ign: str,
    profile_data: Dict[str, Any],
    discord_id: Optional[str] = None,
    discord_name: Optional[str] = None,
    activate_member: bool = False,
) -> bool:
    """
    Atomically synchronizes member profile and stat snapshot to Supabase PostgreSQL
    inside a single transaction. If either statement or commit fails, the entire
    operation rolls back cleanly.
    """
    if not ign or not isinstance(ign, str) or not ign.strip() or not isinstance(profile_data, dict):
        return False

    try:
        clean_ign = ign.strip()
        raw_class = profile_data.get("class")
        main_class = normalize_class(raw_class) if raw_class else None
        role = normalize_role(profile_data.get("role"), main_class)
        build_type = sanitize_build_type(profile_data.get("build"), main_class)

        gear_rating = int(profile_data.get("gear_rating") or profile_data.get("gear") or 0)
        perf_score = max(0, min(100, round((gear_rating / 80000.0) * 100)))

        raw_did = discord_id if discord_id not in (None, "") else (profile_data.get("discord_id") or profile_data.get("user_id"))
        d_id = str(raw_did).strip() if raw_did is not None and str(raw_did).strip() not in ("", "0", "-1", "None") else None
        raw_dname = discord_name if discord_name not in (None, "") else (profile_data.get("discord_name") or profile_data.get("username"))
        d_name = str(raw_dname).strip() if raw_dname is not None and str(raw_dname).strip() not in ("", "None") else None

        stat_block = {
            "gearRating": gear_rating,
            "hp": int(profile_data.get("hp") or 0),
            "patk": int(profile_data.get("base_atk") or 0),
            "matk": int(profile_data.get("base_matk") or 0),
            "defense": int(profile_data.get("p_def") or profile_data.get("def") or 0),
            "magicDefense": int(profile_data.get("m_def") or profile_data.get("mdef") or 0),
            "physicalDamageBonus": float(profile_data.get("pdmg_bonus") or 0.0),
            "magicDamageBonus": float(profile_data.get("mdmg_bonus") or 0.0),
            "physicalAttackPercent": float(profile_data.get("patk_percent") or 0.0),
            "magicAttackPercent": float(profile_data.get("matk_percent") or 0.0),
            "demiHumanDamage": float(profile_data.get("demi_human_dmg") or 0.0),
            "mediumDamage": float(profile_data.get("medium_dmg") or 0.0),
            "physicalDamageReduction": float(profile_data.get("pdmg_reduction") or 0.0),
            "magicDamageReduction": float(profile_data.get("mdmg_reduction") or 0.0),
            "mediumReduction": float(profile_data.get("medium_reduction") or 0.0),
            "demiHumanReduction": float(profile_data.get("demi_human_reduction") or 0.0),
            "enhancement_weapon": str(profile_data.get("enhancement_weapon") or ""),
            "enhancement_accessories": str(profile_data.get("enhancement_accessories") or ""),
            "enhancement_armor": str(profile_data.get("enhancement_armor") or ""),
            "title": str(profile_data.get("title") or ""),
            "aggressive": int(profile_data.get("aggressive") or 0),
            "defensive": int(profile_data.get("defensive") or 0),
        }
        if profile_data.get("eab"):
            stat_block["eab"] = str(profile_data.get("eab")).strip()
    except Exception as parse_err:
        logger.warning(f"Invalid profile payload for {ign}: {parse_err}")
        return False

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)

            # Resolve existing member if main_class is not supplied or if partial update
            prev_stats: Dict[str, Any] = {}
            if not main_class or profile_data.get("is_partial"):
                cur.execute("""
                    SELECT id, ign, main_class, role, build_type, discord_name, discord_id
                    FROM public.members
                    WHERE guild_id = %s AND (lower(ign) = lower(%s) OR (discord_id IS NOT NULL AND discord_id = %s))
                    ORDER BY created_at ASC, id ASC;
                """, (guild_uuid, clean_ign, d_id if d_id else ""))
                candidate_rows = cur.fetchall()

                # Ambiguous identity safety check
                if len(candidate_rows) > 1:
                    exact_ign = [r for r in candidate_rows if r[1].lower() == clean_ign.lower()]
                    if len(exact_ign) == 1:
                        existing_row = exact_ign[0]
                    else:
                        logger.error(f"Supabase sync failed: ambiguous identity for IGN {clean_ign!r} ({len(candidate_rows)} candidate records)")
                        return False
                elif len(candidate_rows) == 1:
                    existing_row = candidate_rows[0]
                else:
                    existing_row = None

                if existing_row:
                    existing_id, existing_ign, existing_cls, existing_role, existing_build, existing_dname, existing_did = existing_row
                    # Preserve existing main_class if not supplied in partial update
                    if not main_class:
                        main_class = existing_cls
                        if not main_class:
                            logger.error(f"Supabase sync failed for {clean_ign}: existing member {existing_id} has no main_class")
                            return False
                        role = normalize_role(profile_data.get("role"), main_class) if profile_data.get("role") else (existing_role or normalize_role(None, main_class))
                        build_type = sanitize_build_type(profile_data.get("build") or existing_build, main_class)
                    elif existing_cls and str(existing_cls).strip().lower() == str(main_class).strip().lower() and not build_type:
                        build_type = sanitize_build_type(existing_build, main_class)

                    d_name = d_name or existing_dname
                    d_id = d_id or existing_did

                    # Fetch latest snapshot to preserve unsupplied stats and prevent stale overwrites
                    cur.execute("""
                        SELECT stats, captured_at
                        FROM public.member_stats
                        WHERE member_id = %s
                        ORDER BY captured_at DESC
                        LIMIT 1;
                    """, (existing_id,))
                    stat_row = cur.fetchone()
                    if stat_row:
                        prev_stats = stat_row[0] if isinstance(stat_row[0], dict) else {}
                        prev_captured = stat_row[1]

                        # Concurrency check: Reject stale bot sync if website has a newer edit
                        bot_ts = profile_data.get("updated_at") or profile_data.get("captured_at")
                        if bot_ts and prev_captured:
                            try:
                                b_dt = datetime.fromisoformat(str(bot_ts).replace("Z", "+00:00"))
                                if b_dt.tzinfo is None:
                                    b_dt = b_dt.replace(tzinfo=timezone.utc)
                                if prev_captured.tzinfo is None:
                                    prev_captured = prev_captured.replace(tzinfo=timezone.utc)
                                if b_dt < prev_captured:
                                    logger.warning(f"Supabase sync skipped for {clean_ign}: incoming timestamp ({b_dt}) is older than latest snapshot ({prev_captured})")
                                    return True
                            except Exception as parse_e:
                                logger.debug(f"Timestamp concurrency check skipped for {clean_ign}: {parse_e}")
                elif not main_class:
                    # Unregistered member with no class: do not invent a default class or create dummy record
                    logger.warning(f"Supabase sync skipped for {clean_ign}: missing required main_class for new member registration")
                    return False

            # If we resolved prev_stats from an existing member, merge unsupplied fields into stat_block
            if prev_stats:
                def _extract_stat(keys: tuple, fallback: Any, parser: type = int):
                    for k in keys:
                        if k in profile_data and profile_data[k] is not None and str(profile_data[k]).strip() != "":
                            try:
                                clean_str = str(profile_data[k]).replace(",", "").replace("%", "").strip()
                                return parser(clean_str)
                            except (ValueError, TypeError):
                                pass
                    return fallback

                gear_rating = _extract_stat(("gear_rating", "gear"), prev_stats.get("gearRating", 0), int)
                perf_score = max(0, min(100, round((gear_rating / 80000.0) * 100)))

                stat_block = {
                    "gearRating": gear_rating,
                    "hp": _extract_stat(("hp", "max_hp"), prev_stats.get("hp", 0), int),
                    "patk": _extract_stat(("base_atk", "patk"), prev_stats.get("patk", 0), int),
                    "matk": _extract_stat(("base_matk", "matk"), prev_stats.get("matk", 0), int),
                    "defense": _extract_stat(("p_def", "def", "defense"), prev_stats.get("defense", 0), int),
                    "magicDefense": _extract_stat(("m_def", "mdef", "magicDefense"), prev_stats.get("magicDefense", 0), int),
                    "physicalDamageBonus": _extract_stat(("pdmg_bonus", "physicalDamageBonus", "dmg_bonus"), prev_stats.get("physicalDamageBonus", 0.0), float),
                    "magicDamageBonus": _extract_stat(("mdmg_bonus", "magicDamageBonus"), prev_stats.get("magicDamageBonus", 0.0), float),
                    "physicalAttackPercent": _extract_stat(("patk_percent", "physicalAttackPercent", "atk_matk_percent"), prev_stats.get("physicalAttackPercent", 0.0), float),
                    "magicAttackPercent": _extract_stat(("matk_percent", "magicAttackPercent"), prev_stats.get("magicAttackPercent", 0.0), float),
                    "demiHumanDamage": _extract_stat(("demi_human_dmg", "demiHumanDamage"), prev_stats.get("demiHumanDamage", 0.0), float),
                    "mediumDamage": _extract_stat(("medium_dmg", "mediumDamage"), prev_stats.get("mediumDamage", 0.0), float),
                    "physicalDamageReduction": _extract_stat(("pdmg_reduction", "physicalDamageReduction"), prev_stats.get("physicalDamageReduction", 0.0), float),
                    "magicDamageReduction": _extract_stat(("mdmg_reduction", "magicDamageReduction"), prev_stats.get("magicDamageReduction", 0.0), float),
                    "mediumReduction": _extract_stat(("medium_reduction", "mediumReduction"), prev_stats.get("mediumReduction", 0.0), float),
                    "demiHumanReduction": _extract_stat(("demi_human_reduction", "demiHumanReduction"), prev_stats.get("demiHumanReduction", 0.0), float),
                    "enhancement_weapon": _extract_stat(("enhancement_weapon", "enh_weapon"), prev_stats.get("enhancement_weapon", ""), str),
                    "enhancement_accessories": _extract_stat(("enhancement_accessories", "enh_accessories"), prev_stats.get("enhancement_accessories", ""), str),
                    "enhancement_armor": _extract_stat(("enhancement_armor", "enh_armor"), prev_stats.get("enhancement_armor", ""), str),
                    "title": _extract_stat(("title",), prev_stats.get("title", ""), str),
                    "aggressive": _extract_stat(("aggressive",), prev_stats.get("aggressive", 0), int),
                    "defensive": _extract_stat(("defensive",), prev_stats.get("defensive", 0), int),
                }
                eab_val = _extract_stat(("eab",), prev_stats.get("eab", ""), str)
                if eab_val:
                    stat_block["eab"] = eab_val

            # 1. Upsert Member
            cur.execute("""
                INSERT INTO public.members (
                    guild_id, ign, discord_name, discord_id, main_class,
                    build_type, rank, status, main_team_assignment,
                    role, attendance_score, auction_allocation_score, performance_score
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (guild_id, ign) DO UPDATE SET
                    discord_name = COALESCE(NULLIF(EXCLUDED.discord_name, ''), members.discord_name),
                    discord_id = COALESCE(NULLIF(EXCLUDED.discord_id, ''), members.discord_id),
                    main_class = COALESCE(EXCLUDED.main_class, members.main_class),
                    build_type = COALESCE(NULLIF(EXCLUDED.build_type, ''), members.build_type),
                    role = COALESCE(NULLIF(EXCLUDED.role, ''), members.role),
                    status = CASE WHEN %s THEN 'Active'::member_status ELSE members.status END,
                    notes = CASE
                        WHEN %s AND COALESCE(members.notes, '') ~* '(archived|left guild)' THEN ''
                        ELSE members.notes
                    END,
                    performance_score = EXCLUDED.performance_score,
                    updated_at = now()
                RETURNING id;
            """, (
                guild_uuid, clean_ign, d_name, d_id, main_class,
                build_type, "Member", "Active", "Bench",
                role, 100.0, 0.0, float(perf_score),
                bool(activate_member), bool(activate_member)
            ))
            member_row = cur.fetchone()
            if not member_row or not member_row[0]:
                raise RuntimeError(f"Upsert into public.members returned no id for {clean_ign!r}")
            member_id = member_row[0]

            # 2. Insert stat snapshot in the same transaction
            cur.execute("""
                INSERT INTO public.member_stats (member_id, stats, source)
                VALUES (%s, %s, %s);
            """, (member_id, Json(stat_block), "bot_sync"))

        logger.info(f"✅ Supabase sync succeeded for {clean_ign} (ID: {member_id})")
        return True

    except Exception as e:
        if "CRITICAL ISOLATION BREACH" in str(e):
            raise
        logger.warning(f"Supabase sync non-fatal error for {ign}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_member_class_in_supabase(ign: str, new_class: str) -> bool:
    """Updates member main_class in Supabase PostgreSQL inside an explicit transaction."""
    if not ign or not new_class:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            main_class = normalize_class(new_class)
            role = normalize_role("", main_class)
            cur.execute("""
                UPDATE public.members
                SET build_type = CASE
                        WHEN lower(COALESCE(main_class, '')) <> lower(%s) THEN ''
                        ELSE build_type
                    END,
                    main_class = %s,
                    role = %s,
                    updated_at = now()
                WHERE guild_id = %s AND lower(ign) = lower(%s);
            """, (main_class, main_class, role, guild_uuid, ign.strip()))
            updated = cur.rowcount > 0
        return updated
    except Exception as e:
        logger.warning(f"Supabase class update error for {ign}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_member_ign_in_supabase(
    old_ign: str,
    new_ign: str,
    discord_id: Optional[str] = None,
    *,
    raise_on_error: bool = False,
) -> bool:
    """
    Atomically updates member in-game name (IGN) in Supabase PostgreSQL:
    1. Appends old_ign to previous_igns array on public.members (avoiding duplicate history entries) and sets new ign.
       Falls back to matching by discord_id (within guild_id) if old_ign does not match public.members.ign.
    2. Synchronizes public.web_accounts (ign and previous_igns) in the same transaction.
    If any step fails, both tables roll back cleanly.
    """
    if not isinstance(old_ign, str) or not isinstance(new_ign, str):
        return False
    old_clean = old_ign.strip()
    new_clean = new_ign.strip()
    if not old_clean or not new_clean or old_clean.lower() == new_clean.lower():
        return False
    discord_clean = str(discord_id).strip() if discord_id is not None and str(discord_id).strip() else ""
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)

            # 1. Update public.members (scoped to guild_id), preferring old_ign then falling back to discord_id
            cur.execute("""
                UPDATE public.members
                SET previous_igns = CASE
                        WHEN %s = ANY(COALESCE(previous_igns, '{}')) THEN COALESCE(previous_igns, '{}')
                        ELSE array_append(COALESCE(previous_igns, '{}'), %s)
                    END,
                    ign = %s,
                    updated_at = now()
                WHERE guild_id = %s AND lower(ign) = lower(%s);
            """, (old_clean, old_clean, new_clean, guild_uuid, old_clean))
            members_updated = cur.rowcount

            if members_updated <= 0 and discord_clean:
                cur.execute("""
                    UPDATE public.members
                    SET previous_igns = CASE
                            WHEN COALESCE(NULLIF(trim(ign), ''), %s) = ANY(COALESCE(previous_igns, '{}'))
                                OR lower(COALESCE(ign, '')) = lower(%s)
                                THEN COALESCE(previous_igns, '{}')
                            ELSE array_append(COALESCE(previous_igns, '{}'), COALESCE(NULLIF(trim(ign), ''), %s))
                        END,
                        ign = %s,
                        updated_at = now()
                    WHERE guild_id = %s AND discord_id = %s;
                """, (old_clean, new_clean, old_clean, new_clean, guild_uuid, discord_clean))
                members_updated = cur.rowcount

            if members_updated <= 0:
                msg = f"Supabase IGN update matched 0 public.members rows for '{old_clean}' -> '{new_clean}' (discord_id={discord_clean or 'N/A'})"
                logger.warning(msg)
                if raise_on_error:
                    raise RuntimeError(msg)
                return False

            # 2. Update public.web_accounts (by old_ign or discord_id) in the same transaction
            if discord_clean:
                cur.execute("""
                    UPDATE public.web_accounts
                    SET previous_igns = CASE
                            WHEN %s = ANY(COALESCE(previous_igns, '{}')) THEN COALESCE(previous_igns, '{}')
                            ELSE array_append(COALESCE(previous_igns, '{}'), %s)
                        END,
                        ign = %s,
                        updated_at = now()
                    WHERE lower(ign) = lower(%s) OR discord_id = %s;
                """, (old_clean, old_clean, new_clean, old_clean, discord_clean))
            else:
                cur.execute("""
                    UPDATE public.web_accounts
                    SET previous_igns = CASE
                            WHEN %s = ANY(COALESCE(previous_igns, '{}')) THEN COALESCE(previous_igns, '{}')
                            ELSE array_append(COALESCE(previous_igns, '{}'), %s)
                        END,
                        ign = %s,
                        updated_at = now()
                    WHERE lower(ign) = lower(%s);
                """, (old_clean, old_clean, new_clean, old_clean))

        logger.info(f"Supabase IGN updated: '{old_clean}' -> '{new_clean}' (members affected: {members_updated})")
        return True
    except Exception as e:
        logger.warning(f"Supabase IGN update error from '{old_ign}' to '{new_ign}': {e}")
        if raise_on_error:
            raise
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def sync_web_accounts_ign_drift(guild_id: Optional[str] = None) -> int:
    """
    Heals any public.web_accounts rows whose ign drifted from their linked active
    public.members record (matching by immutable discord_id).
    Returns the number of web_accounts rows updated.
    """
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            target_guild_id = guild_id or get_guild_id(cur)
            cur.execute(
                """
                UPDATE public.web_accounts wa
                SET ign = m.ign,
                    previous_igns = CASE
                        WHEN wa.ign IS NOT NULL
                             AND btrim(wa.ign) != ''
                             AND lower(btrim(wa.ign)) != lower(btrim(m.ign))
                             AND NOT (btrim(wa.ign) = ANY(COALESCE(wa.previous_igns, '{}')))
                        THEN array_append(COALESCE(wa.previous_igns, '{}'), btrim(wa.ign))
                        ELSE COALESCE(wa.previous_igns, '{}')
                    END,
                    updated_at = now()
                FROM public.members m
                WHERE m.guild_id = %s
                  AND m.status = 'Active'
                  AND m.discord_id IS NOT NULL
                  AND btrim(m.discord_id) != ''
                  AND wa.discord_id = m.discord_id
                  AND lower(COALESCE(wa.ign, '')) != lower(m.ign);
                """,
                (target_guild_id,),
            )
            healed = int(cur.rowcount or 0)
        if healed > 0:
            logger.info(f"Healed {healed} drifted public.web_accounts IGN row(s) from public.members.")
        return healed
    except Exception as e:
        logger.warning(f"Error healing public.web_accounts IGN drift: {e}")
        return 0
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def rebind_member_discord_in_supabase(ign: str, discord_id: str, discord_name: str = "") -> bool:
    """
    Atomically binds or rebinds a guild roster member's Discord identity in Supabase PostgreSQL.
    Updating public.members(discord_id, discord_name) fires trg_sync_web_account_from_member
    in the same transaction, automatically rebinding any existing public.web_accounts row,
    rotating session_version, and resetting stale password_hash on Discord account migration.
    """
    if not isinstance(ign, str) or not isinstance(discord_id, (str, int)):
        return False
    clean_ign = ign.strip()
    clean_did = str(discord_id).strip()
    clean_dname = str(discord_name or "").strip()
    if not clean_ign or not clean_did.isdigit() or len(clean_did) < 5 or clean_did.startswith("88000"):
        return False

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)

            # Guard uq_members_active_discord_id: reject if another Active roster member already owns this discord_id
            cur.execute("""
                SELECT ign
                FROM public.members
                WHERE status = 'Active'
                  AND btrim(COALESCE(discord_id, '')) = %s
                  AND NOT (guild_id = %s AND lower(btrim(ign)) = lower(%s))
                LIMIT 1;
            """, (clean_did, guild_uuid, clean_ign))
            conflict = cur.fetchone()
            if conflict:
                logger.warning(
                    f"Supabase Discord rebind skipped for '{clean_ign}': discord_id {clean_did} is already bound to active member '{conflict[0]}'"
                )
                return False

            cur.execute("""
                UPDATE public.members
                SET discord_id = %s,
                    discord_name = COALESCE(NULLIF(%s, ''), discord_name),
                    updated_at = now()
                WHERE guild_id = %s
                  AND lower(btrim(ign)) = lower(%s);
            """, (clean_did, clean_dname, guild_uuid, clean_ign))
            updated = cur.rowcount > 0

        if updated:
            logger.info(f"Supabase Discord identity bound: '{clean_ign}' -> discord_id={clean_did}")
        return updated
    except Exception as e:
        logger.warning(f"Supabase Discord rebind error for '{clean_ign}' ({clean_did}): {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_member_build_in_supabase(ign: str, new_build: str) -> bool:
    """Updates member build_type in Supabase PostgreSQL inside an explicit transaction."""
    if not ign or not new_build:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            cur.execute("""
                UPDATE public.members
                SET build_type = %s, updated_at = now()
                WHERE guild_id = %s AND lower(ign) = lower(%s);
            """, (new_build.strip(), guild_uuid, ign.strip()))
            updated = cur.rowcount > 0
        return updated
    except Exception as e:
        logger.warning(f"Supabase build update error for {ign}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_member_role_in_supabase(ign: str, new_role: str) -> bool:
    """Updates member role (DPS, Support, Healer, All-Rounder) in Supabase PostgreSQL inside an explicit transaction."""
    if not ign or not new_role:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            clean_role = str(new_role).strip()
            if clean_role.upper() == "UTILITY":
                clean_role = "Support"
            cur.execute("""
                UPDATE public.members
                SET role = %s, updated_at = now()
                WHERE guild_id = %s AND lower(ign) = lower(%s);
            """, (clean_role, guild_uuid, ign.strip()))
            updated = cur.rowcount > 0
        return updated
    except Exception as e:
        logger.warning(f"Supabase role update error for {ign}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def sync_auction_requests_to_supabase(units: list, raise_on_error: bool = False) -> bool:
    """
    Atomically synchronizes new or updated auction request units to Supabase public.auction_requests.
    Sorts records by request_id ascending to eliminate batch lock inversion deadlocks.
    """
    if not units:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            insert_sql = """
                INSERT INTO public.auction_requests (
                    request_id, user_id, ign, category, item, canonical_item,
                    unit_label, status, message_link, sheet_timestamp, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (request_id) DO UPDATE SET
                    user_id = COALESCE(auction_requests.user_id, EXCLUDED.user_id),
                    status = EXCLUDED.status,
                    canonical_item = EXCLUDED.canonical_item,
                    sheet_timestamp = COALESCE(NULLIF(EXCLUDED.sheet_timestamp, ''), auction_requests.sheet_timestamp),
                    updated_at = now();
            """

            records = []
            for u in units:
                raw_uid = u.get("user_id")
                clean_uid = str(raw_uid).strip() if raw_uid is not None and str(raw_uid).strip() not in ("", "0", "-1") else None
                records.append((
                    str(u.get("request_id")),
                    clean_uid,
                    str(u.get("ign") or "").strip(),
                    str(u.get("category") or "Gear").strip(),
                    str(u.get("item") or "").strip(),
                    str(u.get("canonical_item") or u.get("item") or "").strip(),
                    str(u.get("unit_label") or "1/1").strip(),
                    str(u.get("status") or "Pending").strip(),
                    str(u.get("message_link") or "").strip(),
                    str(u.get("created_at") or "").strip()
                ))

            # Deterministic ordering by request_id to prevent concurrent batch deadlocks
            records.sort(key=lambda r: r[0])

            psycopg2.extras.execute_batch(cur, insert_sql, records)
        logger.info(f"✅ Synced {len(records)} auction units to Supabase public.auction_requests")
        return True
    except Exception as e:
        logger.warning(f"Supabase auction units sync error: {e}")
        if raise_on_error:
            raise
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_auction_request_status_in_supabase(request_id: str, new_status: str, raise_on_error: bool = False) -> bool:
    """
    Updates the status (e.g. 'Awarded', 'Cancelled', 'Pending') of an auction request in Supabase.
    """
    if not request_id or not new_status:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute("""
                UPDATE public.auction_requests
                SET status = %s, updated_at = now()
                WHERE request_id = %s;
            """, (str(new_status).strip(), str(request_id).strip()))
            updated = cur.rowcount > 0
        return updated
    except Exception as e:
        logger.warning(f"Supabase auction status update error for {request_id}: {e}")
        if raise_on_error:
            raise
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def cancel_auction_requests_in_supabase(message_id: int, raise_on_error: bool = False) -> bool:
    """
    Cancels pending auction units associated with a deleted message in Supabase.
    Acquires row locks in ascending primary key order to eliminate deadlock contention.
    """
    if not message_id:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute("""
                UPDATE public.auction_requests
                SET status = 'Cancelled', updated_at = now()
                WHERE id IN (
                    SELECT id FROM public.auction_requests
                    WHERE request_id LIKE %s AND status = 'Pending'
                    ORDER BY id ASC
                    FOR UPDATE
                );
            """, (f"{message_id}-%",))
            updated = cur.rowcount > 0
        return updated
    except Exception as e:
        logger.warning(f"Supabase auction cancellation error for message {message_id}: {e}")
        if raise_on_error:
            raise
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def cancel_single_auction_item_in_supabase(message_id: int, canonical_item: str, raise_on_error: bool = False) -> bool:
    """
    Cancels pending units for a specific item in a message in Supabase.
    Acquires row locks in ascending primary key order to eliminate deadlock contention.
    """
    if not message_id or not canonical_item:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute("""
                UPDATE public.auction_requests
                SET status = 'Cancelled', updated_at = now()
                WHERE id IN (
                    SELECT id FROM public.auction_requests
                    WHERE request_id LIKE %s 
                      AND (lower(canonical_item) = lower(%s) OR lower(item) = lower(%s))
                      AND status = 'Pending'
                    ORDER BY id ASC
                    FOR UPDATE
                );
            """, (f"{message_id}-%", canonical_item.strip(), canonical_item.strip()))
            updated = cur.rowcount > 0
        return updated
    except Exception as e:
        logger.warning(f"Supabase cancel single item error for {message_id}/{canonical_item}: {e}")
        if raise_on_error:
            raise
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def replace_member_in_supabase(
    old_ign: str,
    new_member_data: Dict[str, Any],
    officer_name: str = "Officer"
) -> bool:
    """
    Atomically updates Supabase PostgreSQL inside a single transaction when a roster member is replaced:
    1. Archives displaced member: status = 'Inactive', notes updated with replacement info.
    2. Removes displaced member from public.roster_slots to prevent lineup contamination.
    3. Upserts the new recruit into public.members with status = 'Active', main_team_assignment = 'Bench'.
    If any step or commit fails, all prior steps roll back completely.
    """
    if not old_ign or not isinstance(old_ign, str) or not isinstance(new_member_data, dict):
        return False
    old_clean = old_ign.strip()
    new_ign = str(new_member_data.get("ign") or "").strip()
    if not old_clean or not new_ign or old_clean.lower() == new_ign.lower():
        return False

    new_class = normalize_class(new_member_data.get("class"))
    role = normalize_role(new_member_data.get("role"), new_class)
    build_type = str(new_member_data.get("build") or new_class or "").strip()
    discord_id = str(new_member_data.get("discord_id") or "").strip() or None
    discord_name = str(new_member_data.get("discord_name") or new_member_data.get("discord") or "").strip() or None

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)

            # 1. Archive old member
            cur.execute("""
                UPDATE public.members
                SET status = 'Inactive',
                    notes = 'Archived - Replaced by ' || %s || ' (' || now()::text || ')',
                    updated_at = now()
                WHERE guild_id = %s AND lower(ign) = lower(%s)
                RETURNING id;
            """, (new_ign, guild_uuid, old_clean))
            displaced_row = cur.fetchone()

            # 2. Clear old member from roster slots if displaced
            if displaced_row and displaced_row[0]:
                old_member_id = displaced_row[0]
                cur.execute("""
                    UPDATE public.roster_slots
                    SET member_id = NULL
                    WHERE member_id = %s;
                """, (old_member_id,))

            # 3. Upsert new recruit in the same transaction
            cur.execute("""
                INSERT INTO public.members (
                    guild_id, ign, discord_name, discord_id, main_class,
                    build_type, rank, status, main_team_assignment,
                    role, attendance_score, auction_allocation_score, performance_score, notes
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (guild_id, ign) DO UPDATE SET
                    discord_name = COALESCE(NULLIF(EXCLUDED.discord_name, ''), members.discord_name),
                    discord_id = COALESCE(NULLIF(EXCLUDED.discord_id, ''), members.discord_id),
                    main_class = EXCLUDED.main_class,
                    build_type = EXCLUDED.build_type,
                    role = EXCLUDED.role,
                    status = 'Active',
                    notes = EXCLUDED.notes,
                    updated_at = now()
                RETURNING id;
            """, (
                guild_uuid, new_ign, discord_name, discord_id, new_class,
                build_type, "Member", "Active", "Bench",
                role, 100.0, 0.0, 50.0, f"Recruited via Officer Replacement ({officer_name})"
            ))
            recruit_row = cur.fetchone()
            if not recruit_row or not recruit_row[0]:
                raise RuntimeError(f"Replacement recruit upsert returned no id for {new_ign!r}")

        logger.info(f"✅ Supabase dual-write succeeded: Replaced '{old_clean}' with '{new_ign}' ({new_class})")
        return True
    except Exception as e:
        logger.warning(f"Supabase dual-write error replacing {old_ign} -> {new_ign}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_member_by_discord_id(
    discord_id: str,
    include_inactive: bool = True
) -> Optional[Dict[str, Any]]:
    """
    Looks up a member by discord_id.
    When include_inactive is False, strictly filters for status = 'Active'.
    """
    if not discord_id or not str(discord_id).strip():
        return None
    clean_discord_id = str(discord_id).strip()
    conn = None
    cur = None
    try:
        conn = get_pg_connection()
        cur = conn.cursor()
        if include_inactive:
            cur.execute("""
                SELECT id, ign, main_class, status, rank, main_team_assignment, discord_name
                FROM public.members
                WHERE discord_id = %s
                ORDER BY (status = 'Active') DESC, updated_at DESC
                LIMIT 1;
            """, (clean_discord_id,))
        else:
            cur.execute("""
                SELECT id, ign, main_class, status, rank, main_team_assignment, discord_name
                FROM public.members
                WHERE discord_id = %s
                  AND status = 'Active'
                ORDER BY updated_at DESC
                LIMIT 1;
            """, (clean_discord_id,))
        row = cur.fetchone()
        if not row:
            return None
        row_status = str(row[3] or "").strip()
        if not include_inactive and row_status.lower() != "active":
            return None
        return {
            "id": str(row[0]),
            "ign": row[1],
            "main_class": row[2],
            "status": row_status,
            "rank": row[4],
            "main_team_assignment": row[5] or "Bench",
            "discord_name": row[6] or ""
        }
    except Exception as e:
        logger.warning(f"Error looking up active member by discord_id {discord_id}: {_redact_dsn_credentials(e)}")
        return None
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_active_member_by_discord_id(
    discord_id: str,
    include_inactive: bool = False
) -> Optional[Dict[str, Any]]:
    """
    Looks up an ACTIVE member by discord_id (`status = 'Active'`).
    Never returns Inactive or Retired rows unless include_inactive=True is explicitly requested.
    """
    return get_member_by_discord_id(discord_id, include_inactive=include_inactive)


_OTP_CODE_RE = re.compile(r"^[0-9]{6}$")


def hash_portal_secret(secret_value: str) -> str:
    """Computes canonical lowercase SHA-256 hex digest of a trimmed OTP PIN or magic token."""
    if not isinstance(secret_value, str):
        raise ValueError("Portal secret must be a string")
    normalized = secret_value.strip()
    if not normalized:
        raise ValueError("Portal secret must be non-empty")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _redact_secret_values(message: Any, *secrets_to_scrub: Optional[str]) -> str:
    """Scrubs raw PINs, magic tokens, or password hashes before emitting log diagnostics."""
    rendered = str(message)
    for secret in secrets_to_scrub:
        if secret and isinstance(secret, str):
            trimmed = secret.strip()
            if trimmed:
                rendered = rendered.replace(trimmed, "[REDACTED]")
            rendered = rendered.replace(secret, "[REDACTED]")
    return rendered


def create_portal_otp_entry(
    discord_id: str,
    ign: str,
    code: str,
    token: str,
    duration_minutes: int = 15,
    max_attempts: int = 5,
) -> bool:
    """
    Stores hashed 6-digit PIN and 1-click magic token digests in public.portal_otps,
    atomically superseding any prior active OTP for the same Discord user.
    """
    if (
        not isinstance(discord_id, (str, int))
        or not isinstance(ign, str)
        or not isinstance(code, str)
        or not isinstance(token, str)
    ):
        return False

    clean_discord_id = str(discord_id).strip()
    clean_ign = ign.strip()
    clean_code = code.strip()
    clean_token = token.strip()

    if not clean_discord_id or not clean_ign:
        return False
    if not _OTP_CODE_RE.fullmatch(clean_code):
        logger.warning("Rejected portal OTP creation for %s: invalid 6-digit PIN format", clean_ign)
        return False
    if len(clean_token) < 16:
        logger.warning("Rejected portal OTP creation for %s: insufficient token length", clean_ign)
        return False

    try:
        ttl_minutes = int(duration_minutes)
        allowed_attempts = int(max_attempts)
    except (TypeError, ValueError):
        return False

    if ttl_minutes < 1 or ttl_minutes > 60 or allowed_attempts < 1 or allowed_attempts > 10:
        logger.warning("Rejected portal OTP creation for %s: out-of-range TTL or max_attempts", clean_ign)
        return False

    code_hash = hash_portal_secret(clean_code)
    token_hash = hash_portal_secret(clean_token)

    conn = None
    try:
        conn = get_pg_connection()
        with _auth_db_transaction(conn) as cur:
            cur.execute("SAVEPOINT sp_portal_otp_insert;")
            try:
                cur.execute(
                    """
                    UPDATE public.portal_otps
                    SET used = true,
                        used_at = COALESCE(used_at, now())
                    WHERE used = false
                      AND (expires_at <= now() OR discord_id = %s);
                    """,
                    (clean_discord_id,),
                )
                cur.execute(
                    """
                    INSERT INTO public.portal_otps (
                        discord_id,
                        ign,
                        code,
                        token,
                        code_hash,
                        token_hash,
                        attempt_count,
                        max_attempts,
                        expires_at,
                        used
                    )
                    VALUES (
                        %s,
                        %s,
                        '[HASHED]',
                        '[HASHED]',
                        %s,
                        %s,
                        0,
                        %s,
                        now() + make_interval(mins => %s),
                        false
                    );
                    """,
                    (
                        clean_discord_id,
                        clean_ign,
                        code_hash,
                        token_hash,
                        allowed_attempts,
                        ttl_minutes,
                    ),
                )
                cur.execute("RELEASE SAVEPOINT sp_portal_otp_insert;")
            except Exception as inner_exc:
                # Pre-Migration-05 fallback ONLY on PostgreSQL UndefinedColumn (42703)
                if True:  # Never fall back to plaintext credential storage (B01-F06 / P0-04)
                    raise
                cur.execute("ROLLBACK TO SAVEPOINT sp_portal_otp_insert;")
                cur.execute(
                    """
                    UPDATE public.portal_otps
                    SET used = true
                    WHERE used = false
                      AND (expires_at <= now() OR discord_id = %s);
                    """,
                    (clean_discord_id,),
                )
                cur.execute(
                    """
                    INSERT INTO public.portal_otps (discord_id, ign, code, token, expires_at, used)
                    VALUES (%s, %s, %s, %s, now() + make_interval(mins => %s), false);
                    """,
                    (clean_discord_id, clean_ign, clean_code, clean_token, ttl_minutes),
                )
        return True
    except Exception as e:
        safe_err = _redact_secret_values(e, clean_code, clean_token, code_hash, token_hash)
        logger.warning(f"Error creating portal OTP for {clean_ign}: {safe_err}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def verify_portal_otp_entry(
    code: str,
    consume: bool = True,
    discord_id: Optional[str] = None,
    ign: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Atomically verifies (and optionally consumes) a 6-digit portal OTP via
    public.verify_portal_otp(), persisting failed attempt increments durably.
    """
    if not isinstance(code, str) or not code.strip():
        return None
    clean_code = code.strip()
    clean_discord_id = str(discord_id).strip() if discord_id is not None and str(discord_id).strip() else None
    clean_ign = ign.strip() if isinstance(ign, str) and ign.strip() else None

    conn = None
    try:
        conn = get_pg_connection()
        with _auth_db_transaction(conn) as cur:
            cur.execute(
                """
                SELECT id, discord_id, ign, expires_at, used, attempt_count
                FROM public.verify_portal_otp(%s, %s, %s, %s);
                """,
                (clean_code, bool(consume), clean_discord_id, clean_ign),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "id": str(row[0]),
                "discord_id": row[1],
                "ign": row[2],
                "expires_at": row[3],
                "used": bool(row[4]),
                "attempt_count": int(row[5]) if row[5] is not None else 0,
            }
    except Exception as e:
        safe_err = _redact_secret_values(e, clean_code)
        logger.warning(f"Error verifying portal OTP: {safe_err}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def verify_portal_token_entry(token: str, consume: bool = True) -> Optional[Dict[str, Any]]:
    """Atomically verifies (and optionally consumes) a 1-click portal bearer token."""
    if not isinstance(token, str) or len(token.strip()) < 16:
        return None
    clean_token = token.strip()

    conn = None
    try:
        conn = get_pg_connection()
        with _auth_db_transaction(conn) as cur:
            cur.execute(
                """
                SELECT id, discord_id, ign, expires_at, used, attempt_count
                FROM public.verify_portal_token(%s, %s);
                """,
                (clean_token, bool(consume)),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "id": str(row[0]),
                "discord_id": row[1],
                "ign": row[2],
                "expires_at": row[3],
                "used": bool(row[4]),
                "attempt_count": int(row[5]) if row[5] is not None else 0,
            }
    except Exception as e:
        safe_err = _redact_secret_values(e, clean_token)
        logger.warning(f"Error verifying portal token: {safe_err}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def consume_portal_otp_entry(otp_id: str) -> bool:
    """Atomically consumes a single active, unexpired OTP record by UUID."""
    if not isinstance(otp_id, str) or not otp_id.strip():
        return False
    clean_id = otp_id.strip()

    conn = None
    try:
        conn = get_pg_connection()
        with _auth_db_transaction(conn) as cur:
            cur.execute("SELECT public.consume_portal_otp(%s::uuid);", (clean_id,))
            row = cur.fetchone()
            return bool(row and row[0])
    except Exception as e:
        logger.warning(f"Error consuming portal OTP {clean_id}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def set_member_portal_password(discord_id: str, ign: str, password_hash: str) -> bool:
    """Sets or updates password_hash in public.web_accounts inside an explicit transaction."""
    if not discord_id or not ign or not password_hash:
        return False
    if not isinstance(ign, str) or not isinstance(password_hash, str):
        return False

    clean_discord_id = str(discord_id).strip()
    clean_ign = ign.strip()
    clean_hash = password_hash.strip()
    if not clean_discord_id or not clean_ign or not clean_hash:
        return False

    conn = None
    try:
        conn = get_pg_connection()
        with _auth_db_transaction(conn) as cur:
            cur.execute(
                """
                SELECT id, username, ign
                FROM public.web_accounts
                WHERE discord_id = %s
                LIMIT 1
                FOR UPDATE;
                """,
                (clean_discord_id,),
            )
            existing = cur.fetchone()
            if existing:
                account_id = existing[0]
                current_username = existing[1]
                candidate_username = clean_ign.lower()
                cur.execute(
                    """
                    SELECT id
                    FROM public.web_accounts
                    WHERE lower(username) = lower(%s) AND id != %s
                    LIMIT 1;
                    """,
                    (candidate_username, account_id),
                )
                conflict = cur.fetchone()
                target_username = current_username if conflict else candidate_username
                cur.execute(
                    """
                    UPDATE public.web_accounts
                    SET password_hash = %s,
                        ign = %s,
                        username = %s,
                        updated_at = now()
                    WHERE id = %s;
                    """,
                    (clean_hash, clean_ign, target_username, account_id),
                )
            else:
                candidate_username = clean_ign.lower()
                cur.execute(
                    """
                    SELECT 1
                    FROM public.web_accounts
                    WHERE lower(username) = lower(%s)
                    LIMIT 1;
                    """,
                    (candidate_username,),
                )
                if cur.fetchone():
                    digits = re.sub(r"[^0-9]", "", clean_discord_id)[-6:] or "member"
                    candidate_username = f"{candidate_username}_{digits}"
                cur.execute(
                    """
                    INSERT INTO public.web_accounts (
                        username,
                        ign,
                        discord_id,
                        password_hash,
                        role,
                        updated_at
                    )
                    VALUES (%s, %s, %s, %s, 'member', now());
                    """,
                    (candidate_username, clean_ign, clean_discord_id, clean_hash),
                )
        return True
    except Exception as e:
        safe_err = _redact_secret_values(e, clean_hash)
        logger.warning(f"Error setting portal password for {clean_ign}: {safe_err}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_web_account_by_discord_id(discord_id: str) -> Optional[Dict[str, Any]]:
    """Fetches web account details by discord_id from Supabase public.web_accounts."""
    if not discord_id:
        return None
    conn = None
    try:
        conn = get_pg_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, username, ign, discord_id, role, password_hash, created_at, updated_at
            FROM public.web_accounts
            WHERE discord_id = %s
            LIMIT 1;
            """,
            (str(discord_id).strip(),),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "username": row[1],
            "ign": row[2],
            "discord_id": row[3],
            "role": row[4],
            "password_hash": row[5],
            "created_at": str(row[6]) if row[6] else None,
            "updated_at": str(row[7]) if row[7] else None,
        }
    except Exception as e:
        logger.warning(f"Error fetching web account by discord_id {discord_id}: {e}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def fetch_pending_web_auction_requests(
    limit: int = 50,
    after_updated_at: Optional[str] = None,
    after_request_id: Optional[str] = None,
    include_status_updates: bool = False,
) -> List[Dict[str, Any]]:
    """
    Fetches web-originated auction requests (and optionally remote status updates)
    from Supabase PostgreSQL with deterministic keyset pagination so >50 pending
    web requests never starve newer rows.
    """
    conn = None
    cur = None
    try:
        conn = get_pg_connection()
        cur = conn.cursor()
        page_limit = max(1, int(limit or 50))
        def _build_query(include_rotated_col: bool):
            where_clauses: List[str] = []
            params: List[Any] = []

            if include_status_updates:
                if include_rotated_col:
                    where_clauses.append(
                        "("
                        "request_id LIKE 'web-%%' "
                        "OR status != 'Pending' "
                        "OR original_created_at IS NOT NULL "
                        "OR (status = 'Pending' AND updated_at IS NOT NULL AND updated_at > created_at)"
                        ")"
                    )
                else:
                    where_clauses.append(
                        "("
                        "request_id LIKE 'web-%%' "
                        "OR status != 'Pending' "
                        "OR (status = 'Pending' AND updated_at IS NOT NULL AND updated_at > created_at)"
                        ")"
                    )
            else:
                where_clauses.append("request_id LIKE 'web-%%' AND status = 'Pending'")

            if after_updated_at:
                cursor_req_id = str(after_request_id or "")
                where_clauses.append(
                    "(COALESCE(updated_at, created_at) > %s OR (COALESCE(updated_at, created_at) = %s AND request_id > %s))"
                )
                params.extend([after_updated_at, after_updated_at, cursor_req_id])

            where_sql = " AND ".join(where_clauses)
            order_sql = (
                "ORDER BY COALESCE(updated_at, created_at) ASC, request_id ASC"
                if (after_updated_at or include_status_updates)
                else "ORDER BY created_at ASC, request_id ASC"
            )
            params.append(page_limit)
            sql = f"""
                SELECT request_id, user_id, ign, category, item, canonical_item, unit_label,
                       status, message_link, created_at, updated_at
                FROM public.auction_requests
                WHERE {where_sql}
                {order_sql}
                LIMIT %s;
            """
            return sql, tuple(params)

        try:
            sql, query_params = _build_query(include_rotated_col=True)
            cur.execute(sql, query_params)
        except Exception as col_err:
            pgcode = getattr(col_err, "pgcode", None)
            if include_status_updates and (pgcode == "42703" or "original_created_at" in str(col_err)):
                try:
                    conn.rollback()
                except Exception:
                    pass
                cur = conn.cursor()
                sql, query_params = _build_query(include_rotated_col=False)
                cur.execute(sql, query_params)
            else:
                raise
        rows = cur.fetchall()
        results = []
        for r in rows:
            results.append({
                "request_id": str(r[0]),
                "user_id": str(r[1]) if r[1] is not None else None,
                "ign": str(r[2]),
                "category": str(r[3]),
                "item": str(r[4]),
                "canonical_item": str(r[5] or r[4]),
                "unit_label": str(r[6]),
                "status": str(r[7]),
                "message_link": str(r[8] or ""),
                "created_at": str(r[9]),
                "updated_at": str(r[10])
            })
        return results
    except Exception as e:
        logger.warning(f"Error fetching web auction requests from Supabase: {e}")
        return []
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn:
            try:
                conn.close()
            except Exception:
                pass

# =============================================================================
# Job Change & Future Absence Integrations (TASK-P1-12 Step 1.12B, B14-F02, B14-F03)
# =============================================================================

def get_supabase_job_change_by_thread_id(thread_id: int) -> Optional[Dict[str, Any]]:
    """
    Fetches the authoritative job change request from Supabase public.job_change_requests
    by Discord thread ID. Returns None if not found or if database is unconfigured.
    TASK-P1-12 Step 1.12B (Finding B14-F02).
    """
    conn = None
    cur = None
    try:
        conn = get_pg_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, discord_id, ign, current_class, requested_class, reason,
                   status, thread_id, reviewed_by, reviewed_at, created_at
            FROM public.job_change_requests
            WHERE thread_id = %s
            ORDER BY created_at DESC
            LIMIT 1;
            """,
            (str(thread_id),)
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]),
            "discord_id": str(row[1]),
            "ign": str(row[2]),
            "current_class": str(row[3]),
            "requested_class": str(row[4]),
            "reason": str(row[5] or ""),
            "status": str(row[6]),
            "thread_id": str(row[7] or ""),
            "reviewed_by": str(row[8] or ""),
            "reviewed_at": str(row[9] or ""),
            "created_at": str(row[10])
        }
    except Exception as e:
        logger.warning(f"Error querying job change request by thread_id {thread_id} from Supabase: {e}")
        raise
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def resolve_supabase_job_change_request(req_id: str, status: str, reviewed_by: str) -> bool:
    """
    Atomically updates a pending job change request in Supabase.
    Returns True if 1 row was updated from 'pending', False otherwise.
    TASK-P1-12 Step 1.12B (Finding B14-F02).
    """
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute(
                """
                UPDATE public.job_change_requests
                SET status = %s, reviewed_by = %s, reviewed_at = now(), updated_at = now()
                WHERE id = %s AND status = 'pending';
                """,
                (status, reviewed_by, req_id)
            )
            return bool(cur.rowcount == 1)
    except Exception as e:
        logger.error(f"Error resolving job change request {req_id} in Supabase: {e}")
        raise
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def create_supabase_job_change_request(
    discord_id: str,
    ign: str,
    current_class: str,
    requested_class: str,
    reason: str,
    status: str = "pending",
    thread_id: Optional[str] = None
) -> Optional[str]:
    """
    Creates an authoritative job change request in Supabase public.job_change_requests.
    Returns the generated UUID as string.
    TASK-P1-12 Step 1.12B (Finding B14-F02).
    """
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute(
                """
                INSERT INTO public.job_change_requests (
                    discord_id, ign, current_class, requested_class, reason, status, thread_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (str(discord_id), ign, current_class, requested_class, reason, status, str(thread_id) if thread_id else None)
            )
            row = cur.fetchone()
            return str(row[0]) if row else None
    except Exception as e:
        if "does not belong to a valid guild member in public.members" in str(e):
            logger.warning(f"Skipping Supabase job change request for unregistered/Adventurer member ({ign}, {discord_id}): {e}")
        else:
            logger.error(f"Error creating job change request in Supabase: {e}")
        raise
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_supabase_job_change_thread_id(req_id: str, thread_id: str) -> bool:
    """
    Binds the Discord discussion thread ID to the Supabase job change request.
    TASK-P1-12 Step 1.12B (Finding B14-F02).
    """
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute(
                """
                UPDATE public.job_change_requests
                SET thread_id = %s, updated_at = now()
                WHERE id = %s;
                """,
                (str(thread_id), req_id)
            )
            return bool(cur.rowcount == 1)
    except Exception as e:
        logger.error(f"Error updating thread_id for job change {req_id} in Supabase: {e}")
        raise
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def reconcile_future_absences_for_event(event_id: str, guild_id: str, event_date: str, event_name: str = "") -> int:
    """
    Reconciles pending future absences from public.attendance_loas into public.attendance
    when an attendance event is created for that date (B14-F03).
    Returns count of attendance records created/updated.
    """
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute(
                """
                INSERT INTO public.attendance (event_id, member_id, status, note, loa_id, updated_at)
                SELECT %s, l.member_id, l.status::public.attendance_status, l.reason, l.id, now()
                FROM public.attendance_loas l
                WHERE l.guild_id = %s
                  AND l.target_date = %s::date
                  AND l.is_active = true
                  AND (
                    l.event_name = 'ALL'
                    OR lower(l.event_name) = lower(%s)
                    OR (l.event_name ILIKE '%%Guild League%%' AND %s ILIKE '%%Guild League%%')
                    OR (l.event_name ILIKE '%%Siege%%' AND %s ILIKE '%%Siege%%')
                    OR (l.event_name ILIKE '%%WoE%%' AND %s ILIKE '%%WoE%%')
                  )
                ON CONFLICT (event_id, member_id) DO UPDATE SET
                  status = EXCLUDED.status,
                  note = EXCLUDED.note,
                  loa_id = EXCLUDED.loa_id,
                  updated_at = now();
                """,
                (event_id, guild_id, event_date, event_name, event_name, event_name, event_name)
            )
            return int(cur.rowcount or 0)
    except Exception as e:
        logger.error(f"Error reconciling future absences for event {event_id}: {e}")
        raise
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def sync_member_loa_to_supabase(
    discord_id: Optional[str],
    ign: str,
    date_events_map: Dict[str, List[str]],
    status: str,
    reason: str = "",
    raise_on_error: bool = False
) -> Dict[str, Any]:
    """
    Synchronizes Discord LOA Desk submissions/cancellations directly into Supabase PostgreSQL
    (`public.attendance_loas` and `public.attendance`) so the Web Member Portal and Officer
    Attendance ledger reflect Discord-filed absences immediately.
    """
    conn = None
    try:
        conn = get_pg_connection()
        clean_discord = str(discord_id or "").strip()
        clean_ign = str(ign or "").strip()
        clean_status = str(status or "").strip().upper()
        clean_reason = str(reason or "").strip() or "Filed via Discord LOA Desk"
        is_cancellation = clean_status in ("CANCEL", "PRESENT")

        pg_status = "Excused"
        if clean_status in ("UNDECIDED", "50/50", "UNAVAILABLE"):
            pg_status = "Unavailable"
        elif clean_status in ("LATE", "HABOL"):
            pg_status = "Late"

        with _db_transaction(conn) as cur:
            member_row = None
            if clean_discord:
                cur.execute(
                    "SELECT id, guild_id, ign FROM public.members WHERE discord_id = %s LIMIT 1;",
                    (clean_discord,)
                )
                member_row = cur.fetchone()
            if not member_row and clean_ign:
                cur.execute(
                    "SELECT id, guild_id, ign FROM public.members WHERE lower(ign) = lower(%s) LIMIT 1;",
                    (clean_ign,)
                )
                member_row = cur.fetchone()

            if not member_row:
                return {"success": False, "reason": "member_not_found_in_supabase"}

            member_id = str(member_row[0])
            guild_id = str(member_row[1] or "") or get_guild_id(cur)
            if not guild_id:
                return {"success": False, "reason": "guild_not_found_in_supabase"}

            updated_dates = 0
            for d_str, ev_list in (date_events_map or {}).items():
                date_clean = str(d_str or "").strip()
                if not date_clean:
                    continue

                families = set()
                for ev_key in (ev_list or []):
                    k = str(ev_key or "").upper()
                    if "WOE" in k or "EMPERIUM" in k:
                        families.add("WoE")
                    elif "SIEGE" in k:
                        families.add("Siege")
                    elif "GUILD_LEAGUE" in k or "GL" in k:
                        families.add("Guild League")
                    else:
                        families.add("ALL")
                event_name = next(iter(families)) if len(families) == 1 else "ALL"

                if is_cancellation:
                    cur.execute(
                        """
                        UPDATE public.attendance_loas
                        SET is_active = false, updated_at = now()
                        WHERE member_id = %s AND target_date = %s::date AND is_active = true;
                        """,
                        (member_id, date_clean)
                    )
                    cur.execute(
                        """
                        DELETE FROM public.attendance a
                        USING public.events e
                        WHERE a.event_id = e.id
                          AND a.member_id = %s
                          AND a.loa_id IS NOT NULL
                          AND a.updated_by IS NULL
                          AND a.status::text != 'Confirmed'
                          AND e.starts_at >= (%s || 'T00:00:00+08:00')::timestamptz
                          AND e.starts_at <= (%s || 'T23:59:59.999+07:00')::timestamptz;
                        """,
                        (member_id, date_clean, date_clean)
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO public.attendance_loas (
                            guild_id, member_id, target_date, status, reason, event_name, is_active, updated_at
                        )
                        VALUES (%s, %s, %s::date, %s, %s, %s, true, now())
                        ON CONFLICT (guild_id, member_id, target_date, event_name) DO UPDATE SET
                            status = EXCLUDED.status,
                            reason = EXCLUDED.reason,
                            is_active = true,
                            updated_at = now()
                        RETURNING id;
                        """,
                        (guild_id, member_id, date_clean, pg_status, clean_reason, event_name)
                    )
                    loa_row = cur.fetchone()
                    loa_id = str(loa_row[0]) if loa_row and loa_row[0] else None

                    cur.execute(
                        """
                        INSERT INTO public.attendance (event_id, member_id, status, note, loa_id, updated_at)
                        SELECT e.id, %s, %s::public.attendance_status, %s, %s, now()
                        FROM public.events e
                        WHERE e.starts_at >= (%s || 'T00:00:00+08:00')::timestamptz
                          AND e.starts_at <= (%s || 'T23:59:59.999+07:00')::timestamptz
                        ON CONFLICT (event_id, member_id) DO UPDATE SET
                          status = EXCLUDED.status,
                          note = EXCLUDED.note,
                          loa_id = EXCLUDED.loa_id,
                          updated_at = now()
                        WHERE public.attendance.updated_by IS NULL
                          AND public.attendance.status::text != 'Confirmed';
                        """,
                        (member_id, pg_status, clean_reason, loa_id, date_clean, date_clean)
                    )
                updated_dates += 1

            return {"success": True, "updated_dates": updated_dates}
    except Exception as e:
        logger.warning(f"Supabase LOA sync skipped/failed for {ign}: {e}")
        if raise_on_error:
            raise
        return {"success": False, "error": str(e)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


MAX_GUILD_ROSTER_CAPACITY = 150


def get_sql_roster_capacity(guild_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Authoritative SQL-backed guild membership capacity calculation.
    Counts active members in public.members for the specified (or canonical) guild.
    Fails closed (is_full=True, success=False) on database errors.
    Google Sheets row count is never used to determine guild membership capacity.
    """
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            resolved_guild_id = guild_id or get_guild_id(cur)
            if not resolved_guild_id:
                raise ValueError("Could not resolve canonical guild ID for capacity check.")

            cur.execute(
                """
                SELECT count(*)
                FROM public.members
                WHERE guild_id = %s AND status = 'Active'
                """,
                (resolved_guild_id,)
            )
            row = cur.fetchone()
            active_count = int(row[0]) if row and row[0] is not None else 0
            vacant_count = max(0, MAX_GUILD_ROSTER_CAPACITY - active_count)
            is_full = active_count >= MAX_GUILD_ROSTER_CAPACITY

            return {
                "success": True,
                "total_capacity": MAX_GUILD_ROSTER_CAPACITY,
                "active_count": active_count,
                "vacant_count": vacant_count,
                "is_full": is_full,
                "guild_id": str(resolved_guild_id),
                "error": None
            }
    except Exception as exc:
        logger.error(f"Error querying authoritative SQL roster capacity: {_redact_dsn_credentials(exc)}", exc_info=True)
        return {
            "success": False,
            "total_capacity": MAX_GUILD_ROSTER_CAPACITY,
            "active_count": 0,
            "vacant_count": 0,
            "is_full": True,  # Fail closed: reject new additions when DB is unreachable
            "guild_id": str(guild_id) if guild_id else None,
            "error": str(exc)
        }
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_all_active_members_sql(guild_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Retrieves all Active members from public.members for the specified or canonical guild.
    Returns list of member dicts sorted deterministically by ign.
    """
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            resolved_guild_id = guild_id or get_guild_id(cur)
            if not resolved_guild_id:
                raise ValueError("Could not resolve canonical guild ID.")

            cur.execute(
                """
                SELECT id, ign, discord_id, discord_name, main_class, role, build_type,
                       has_ultimate, has_hydra, has_skel_worker, join_date, previous_igns, updated_at
                FROM public.members
                WHERE guild_id = %s AND status = 'Active'
                ORDER BY ign ASC
                """,
                (resolved_guild_id,)
            )
            rows = cur.fetchall()
            members = []
            for r in rows:
                members.append({
                    "id": str(r[0]),
                    "ign": str(r[1]).strip(),
                    "discord_id": str(r[2]).strip() if r[2] else None,
                    "discord_name": str(r[3]).strip() if r[3] else None,
                    "class": str(r[4]).strip() if r[4] else "Adventurer",
                    "role": str(r[5]).strip() if r[5] else "DPS",
                    "build_type": str(r[6]).strip() if r[6] else "",
                    "has_ultimate": bool(r[7]),
                    "has_hydra": bool(r[8]),
                    "has_skel_worker": bool(r[9]),
                    "join_date": str(r[10]) if r[10] else None,
                    "previous_igns": list(r[11]) if r[11] else [],
                    "updated_at": r[12].isoformat() if r[12] else None
                })
            return members
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def heal_trailblazer_ultimate_flags_sql(member_ids: List[str]) -> int:
    """
    Backfills public.members.has_ultimate = TRUE for members whose approved
    in-game title is Trailblazer I+, Pioneer I+, or Dawnbringer I+.
    """
    clean_ids = [str(m).strip() for m in (member_ids or []) if str(m or "").strip()]
    if not clean_ids:
        return 0
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.members
                SET has_ultimate = TRUE,
                    updated_at = NOW()
                WHERE id = ANY(%s::uuid[])
                  AND COALESCE(has_ultimate, FALSE) = FALSE
                """,
                (clean_ids,),
            )
            updated = cur.rowcount or 0
        conn.commit()
        return updated
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.debug(f"Could not backfill Trailblazer+ has_ultimate flags: {e}")
        return 0
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_approved_member_stats(member_id: str) -> Optional[Dict[str, Any]]:
    """
    Retrieves latest approved stats for a member from public.member_stats.
    STRICT SECURITY REQUIREMENT:
    Excludes pending screenshot submissions with source = 'member_proof'.
    """
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT stats, source, captured_at, screenshot_url
                FROM public.member_stats
                WHERE member_id = %s
                  AND (source IS NULL OR source != 'member_proof' OR (stats->>'proof_status' = 'approved') OR (stats->>'review_status' = 'approved'))
                ORDER BY captured_at DESC
                LIMIT 1
                """,
                (member_id,)
            )
            row = cur.fetchone()
            if not row:
                return None
            st = row[0] if isinstance(row[0], dict) else {}
            score_val = st.get("gearRating") or st.get("score") or 0.0
            try:
                score_num = float(score_val)
            except (ValueError, TypeError):
                score_num = 0.0
            return {
                "stats": st,
                "overall_score": score_num,
                "source": row[1],
                "captured_at": row[2].isoformat() if row[2] else None,
                "screenshot_url": row[3]
            }
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_all_approved_member_stats_map(guild_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """
    Retrieves the latest approved stats for all members in a single fast batch query.
    STRICT SECURITY REQUIREMENT:
    Excludes pending screenshot submissions with source = 'member_proof'.
    Returns: dict of member_id (UUID str) -> {stats, overall_score, source, captured_at, screenshot_url}
    """
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (member_id) member_id, stats, source, captured_at, screenshot_url
                FROM public.member_stats
                WHERE (source IS NULL OR source != 'member_proof' OR (stats->>'proof_status' = 'approved') OR (stats->>'review_status' = 'approved'))
                ORDER BY member_id, captured_at DESC
                """
            )
            rows = cur.fetchall()
            result_map = {}
            for r in rows:
                mem_id = str(r[0])
                st = r[1] if isinstance(r[1], dict) else {}
                score_val = st.get("gearRating") or st.get("score") or 0.0
                try:
                    score_num = float(score_val)
                except (ValueError, TypeError):
                    score_num = 0.0
                result_map[mem_id] = {
                    "stats": st,
                    "overall_score": score_num,
                    "source": r[2],
                    "captured_at": r[3].isoformat() if r[3] else None,
                    "screenshot_url": r[4]
                }
            return result_map
    except Exception as exc:
        logger.error(f"Error fetching batch approved member stats: {_redact_dsn_credentials(exc)}", exc_info=True)
        return {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


@contextmanager
def pg_advisory_lock(lock_key: str = "lunaris_sheets_reconciliation"):
    """
    Context manager that attempts to acquire a PostgreSQL advisory lock.
    Yields True if acquired, False if not acquired.
    """
    conn = None
    acquired = False
    try:
        conn = get_pg_connection()
        if not conn:
            yield False
            return
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_key,))
            row = cur.fetchone()
            acquired = bool(row and row[0])
    except Exception as e:
        logger.warning(f"Advisory lock check failed: {e}")
        yield False
        return

    try:
        yield acquired
    finally:
        if acquired and conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
                conn.commit()
            except Exception:
                pass
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_pending_guild_imports() -> List[Dict[str, Any]]:
    """Fetches any accepted CSV/Excel guild imports that have not yet synced to Google Sheets."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return []
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, action, category, target_name, details, created_at
                FROM public.audit_logs
                WHERE action = 'OFFICIAL_CSV_IMPORT'
                  AND details->>'sync_status' = 'pending'
                ORDER BY created_at ASC
            """)
            rows = cur.fetchall()
            results = []
            for r in rows:
                results.append({
                    "id": str(r[0]),
                    "action": r[1],
                    "category": r[2],
                    "target_name": r[3],
                    "details": r[4] if isinstance(r[4], dict) else {},
                    "created_at": r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5]),
                })
            return results
    except Exception as e:
        logger.warning(f"Could not fetch pending guild imports: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def mark_guild_import_synced(audit_log_id: str, error_message: Optional[str] = None) -> bool:
    """Updates the sync_status in audit_logs details JSON."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return False
        with conn.cursor() as cur:
            from datetime import datetime, timezone
            now_iso = datetime.now(timezone.utc).isoformat()
            if error_message:
                patch = {"sync_status": "error", "sync_error": error_message, "synced_at": now_iso}
            else:
                patch = {"sync_status": "completed", "synced_at": now_iso}
            cur.execute("""
                UPDATE public.audit_logs
                SET details = COALESCE(details, '{}'::jsonb) || %s::jsonb
                WHERE id = %s
            """, (Json(patch), audit_log_id))
            conn.commit()
            return True
    except Exception as e:
        logger.warning(f"Could not mark guild import synced: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_roster_slots_map(guild_id: Optional[str] = None) -> Dict[int, Dict[str, Any]]:
    """Returns all roster slots for the specified guild mapped by slot_number (1..150)."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return {}
        gid = guild_id or get_primary_guild_id()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT slot_number, sheet_row, member_id, slot_state, notes
                FROM public.guild_roster_slots
                WHERE guild_id = %s
                ORDER BY slot_number ASC;
            """, (gid,))
            rows = cur.fetchall()
            return {
                r[0]: {
                    "slot_number": r[0],
                    "sheet_row": r[1],
                    "member_id": str(r[2]) if r[2] else None,
                    "slot_state": r[3],
                    "notes": r[4] or "",
                }
                for r in rows
            }
    except Exception as e:
        logger.warning(f"Could not fetch roster slots map: {e}")
        return {}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_pending_archive_slots(guild_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Returns all slots in PENDING_ARCHIVE state waiting for physical Google Sheet archival."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return []
        gid = guild_id or get_primary_guild_id()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT s.slot_number, s.sheet_row, s.member_id, s.slot_state, s.notes,
                       m.ign, m.main_class, m.role, m.status
                FROM public.guild_roster_slots s
                LEFT JOIN public.members m ON s.member_id = m.id
                WHERE s.guild_id = %s AND s.slot_state = 'PENDING_ARCHIVE'
                ORDER BY s.slot_number ASC;
            """, (gid,))
            rows = cur.fetchall()
            return [
                {
                    "slot_number": r[0],
                    "sheet_row": r[1],
                    "member_id": str(r[2]) if r[2] else None,
                    "slot_state": r[3],
                    "notes": r[4] or "",
                    "ign": r[5] or "",
                    "class": r[6] or "",
                    "role": r[7] or "",
                    "member_status": r[8] or "",
                }
                for r in rows
            ]
    except Exception as e:
        logger.warning(f"Could not fetch pending archive slots: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_members_pending_slot_assignment(guild_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Returns active guild members who do not currently hold an assigned roster slot."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return []
        gid = guild_id or get_primary_guild_id()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT m.id, m.ign, m.main_class, m.role, m.status
                FROM public.members m
                WHERE m.guild_id = %s
                  AND m.status = 'Active'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.guild_roster_slots s
                      WHERE s.guild_id = m.guild_id AND s.member_id = m.id
                  )
                ORDER BY m.created_at ASC;
            """, (gid,))
            rows = cur.fetchall()
            return [
                {
                    "id": str(r[0]),
                    "ign": r[1],
                    "class": r[2],
                    "role": r[3],
                    "status": r[4],
                }
                for r in rows
            ]
    except Exception as e:
        logger.warning(f"Could not fetch members pending slot assignment: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def confirm_slot_archived_and_cleared_sql(
    guild_id: str, slot_number: int, expected_member_id: Optional[str] = None
) -> Dict[str, Any]:
    """Calls public.confirm_slot_archived_and_cleared_atomic RPC to transition slot to AVAILABLE."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return {"success": False, "error": "Database connection unavailable"}
        with conn.cursor() as cur:
            cur.execute(
                "SELECT public.confirm_slot_archived_and_cleared_atomic(%s::uuid, %s::integer, %s::uuid);",
                (guild_id, slot_number, expected_member_id),
            )
            res = cur.fetchone()[0]
            conn.commit()
            return res if isinstance(res, dict) else {"success": True, "raw": res}
    except Exception as e:
        logger.error(f"Error calling confirm_slot_archived_and_cleared_atomic({slot_number}): {e}")
        return {"success": False, "error": str(e)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def assign_roster_slot_sql(
    guild_id: Optional[str], member_id: str, target_slot: Optional[int] = None
) -> Dict[str, Any]:
    """Calls public.assign_roster_slot_atomic RPC to assign an available slot to an active member."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return {"success": False, "error": "Database connection unavailable"}
        with conn.cursor() as cur:
            resolved_guild_id = guild_id or get_guild_id(cur)
            if not resolved_guild_id:
                return {"success": False, "error": "Could not resolve guild ID"}
            cur.execute(
                "SELECT public.assign_roster_slot_atomic(%s::uuid, %s::uuid, %s::integer);",
                (resolved_guild_id, member_id, target_slot),
            )
            res = cur.fetchone()[0]
            conn.commit()
            return res if isinstance(res, dict) else {"success": True, "raw": res}
    except Exception as e:
        logger.error(f"Error calling assign_roster_slot_atomic({member_id}): {e}")
        return {"success": False, "error": str(e)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def apply_guild_import_sql(
    guild_id: str,
    import_payload: Dict[str, Any],
    actor_ign: str = "GodAdmin",
    actor_role: str = "godadmin",
    client_ip: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Dict[str, Any]:
    """Calls public.apply_guild_import_atomic RPC to atomically execute official CSV/Excel import."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return {"success": False, "error": "Database connection unavailable"}
        with conn.cursor() as cur:
            cur.execute(
                "SELECT public.apply_guild_import_atomic(%s, %s, %s, %s, %s, %s);",
                (guild_id, Json(import_payload), actor_ign, actor_role, client_ip, user_agent),
            )
            res = cur.fetchone()[0]
            conn.commit()
            return res if isinstance(res, dict) else {"success": True, "raw": res}
    except Exception as e:
        logger.error(f"Error calling apply_guild_import_atomic: {e}")
        return {"success": False, "error": str(e)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def acquire_worker_lease(
    guild_id: str, lease_name: str, worker_id: str, duration_seconds: int = 60
) -> bool:
    """Acquires or refreshes a database-backed worker lease atomically."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return False
        with conn.cursor() as cur:
            cur.execute(
                "SELECT public.acquire_worker_lease_atomic(%s::uuid, %s, %s, %s::integer);",
                (guild_id, lease_name, worker_id, duration_seconds),
            )
            res = cur.fetchone()[0]
            conn.commit()
            return bool(res)
    except Exception as e:
        logger.error(f"Error calling acquire_worker_lease_atomic: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def release_worker_lease(guild_id: str, lease_name: str, worker_id: str) -> bool:
    """Releases a database-backed worker lease atomically."""
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return False
        with conn.cursor() as cur:
            cur.execute(
                "SELECT public.release_worker_lease_atomic(%s::uuid, %s, %s);",
                (guild_id, lease_name, worker_id),
            )
            res = cur.fetchone()[0]
            conn.commit()
            return bool(res)
    except Exception as e:
        logger.error(f"Error calling release_worker_lease_atomic: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass



def renew_worker_lease(
    guild_id: str, lease_name: str, worker_id: str, duration_seconds: int = 60
) -> bool:
    """
    Renews an active database-backed worker lease atomically.
    Strictly fails closed (returns False) if:
    - The lease has expired (expires_at < now())
    - The lease was acquired by another worker (locked_by != worker_id)
    - The lease does not exist
    Uses public.renew_worker_lease_atomic if available, with direct atomic SQL fallback.
    """
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return False
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "SELECT public.renew_worker_lease_atomic(%s::uuid, %s, %s, %s::integer);",
                    (guild_id, lease_name, worker_id, duration_seconds),
                )
                res = cur.fetchone()[0]
                conn.commit()
                return bool(res)
            except Exception:
                conn.rollback()
                # Direct SQL fallback if function does not exist
                cur.execute(
                    """
                    UPDATE public.guild_worker_leases
                    SET expires_at = now() + (%s || ' seconds')::interval
                    WHERE guild_id = %s::uuid
                      AND lease_name = %s
                      AND locked_by = %s
                      AND expires_at >= now();
                    """,
                    (duration_seconds, guild_id, lease_name, worker_id),
                )
                renewed = cur.rowcount > 0
                conn.commit()
                return renewed
    except Exception as e:
        logger.error(f"Error calling renew_worker_lease: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def find_existing_member_by_ign(
    ign: str,
    guild_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Authoritative SQL lookup to determine if a recruit's IGN matches an existing member.
    Checks exact case-insensitive match on ign and matches against previous_igns array.
    Fails closed on ambiguous matches (multiple matching records).

    Returns:
        {
            "found": bool,
            "member": Optional[Dict[str, Any]],
            "is_ambiguous": bool,
            "error": Optional[str]
        }
    """
    if not ign or not isinstance(ign, str) or not ign.strip():
        return {"found": False, "member": None, "is_ambiguous": False, "error": "Invalid IGN"}

    clean_ign = ign.strip()
    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return {"found": False, "member": None, "is_ambiguous": False, "error": "Database connection unavailable"}

        with conn.cursor() as cur:
            resolved_guild_id = guild_id or get_guild_id(cur)
            if not resolved_guild_id:
                return {"found": False, "member": None, "is_ambiguous": False, "error": "Could not resolve guild ID"}

            cur.execute("""
                SELECT m.id, m.ign, m.discord_id, m.discord_name, m.main_class, m.role,
                       m.status, m.rank, m.attendance_score, m.auction_allocation_score,
                       m.performance_score, m.previous_igns, m.guild_id,
                       s.slot_number, s.slot_state
                FROM public.members m
                LEFT JOIN public.guild_roster_slots s ON s.member_id = m.id AND s.guild_id = m.guild_id
                WHERE m.guild_id = %s
                  AND (lower(m.ign) = lower(%s) OR %s = ANY(COALESCE(m.previous_igns, ARRAY[]::text[])))
                ORDER BY (lower(m.ign) = lower(%s)) DESC, m.created_at ASC;
            """, (resolved_guild_id, clean_ign, clean_ign, clean_ign))

            rows = cur.fetchall()
            if not rows:
                return {"found": False, "member": None, "is_ambiguous": False, "error": None}

            # Ambiguity check: multiple distinct members matching
            if len(rows) > 1:
                exact_ign_rows = [r for r in rows if str(r[1]).strip().lower() == clean_ign.lower()]
                if len(exact_ign_rows) == 1:
                    row = exact_ign_rows[0]
                else:
                    logger.warning(f"Ambiguous identity check for recruit IGN '{clean_ign}': {len(rows)} matching members found.")
                    return {"found": True, "member": None, "is_ambiguous": True, "error": "Multiple members match IGN"}
            else:
                row = rows[0]

            slot_num = int(row[13]) if row[13] is not None else None
            member_dict = {
                "id": str(row[0]),
                "ign": str(row[1]).strip(),
                "discord_id": str(row[2]).strip() if row[2] else None,
                "discord_name": str(row[3]).strip() if row[3] else None,
                "class": str(row[4]).strip() if row[4] else "Adventurer",
                "role": str(row[5]).strip() if row[5] else "DPS",
                "status": str(row[6]).strip() if row[6] else "Active",
                "rank": str(row[7]).strip() if row[7] else "Member",
                "attendance_score": float(row[8]) if row[8] is not None else 100.0,
                "auction_allocation_score": float(row[9]) if row[9] is not None else 0.0,
                "performance_score": float(row[10]) if row[10] is not None else 0.0,
                "previous_igns": row[11] if isinstance(row[11], list) else [],
                "guild_id": str(row[12]) if row[12] else str(resolved_guild_id),
                "slot_number": slot_num,
                "db_row": (slot_num + 1) if slot_num is not None else None,
                "slot_state": str(row[14]) if row[14] else None
            }
            return {"found": True, "member": member_dict, "is_ambiguous": False, "error": None}

    except Exception as exc:
        if "CRITICAL ISOLATION BREACH" in str(exc):
            raise
        logger.error(f"Error querying existing member by IGN '{clean_ign}': {_redact_dsn_credentials(exc)}")
        return {"found": False, "member": None, "is_ambiguous": False, "error": str(exc)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def link_existing_member_discord_id_sql(
    member_id: str,
    discord_id: str,
    discord_name: Optional[str] = None,
    guild_id: Optional[str] = None,
    allow_rebind: bool = False,
    reactivate_status: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Atomically and idempotently links an applicant's verified Discord ID to an existing member.
    By default (allow_rebind=False), fails closed if the member is already linked to a
    DIFFERENT Discord ID. When an officer explicitly confirms migration (allow_rebind=True),
    rebinds to the new Discord ID, optionally reactivates an Inactive/Retired member to
    Active, and cascades active auction/CZ entries to the new Discord ID.
    Preserves all existing attributes (UUID, class, role, stats, scores, slot assignment).
    """
    if not member_id or not str(member_id).strip():
        return {"success": False, "error": "Missing member_id"}
    if not discord_id or not str(discord_id).strip():
        return {"success": False, "error": "Missing discord_id"}

    clean_mid = str(member_id).strip()
    clean_did = str(discord_id).strip()
    clean_dname = str(discord_name).strip() if discord_name else None

    conn = None
    try:
        conn = get_pg_connection()
        if not conn:
            return {"success": False, "error": "Database connection unavailable"}

        with conn.cursor() as cur:
            resolved_guild_id = guild_id or get_guild_id(cur)
            if not resolved_guild_id:
                return {"success": False, "error": "Could not resolve guild ID"}

            # First, check if another member already holds this discord_id
            cur.execute("""
                SELECT id, ign FROM public.members
                WHERE guild_id = %s AND discord_id = %s AND id != %s::uuid;
            """, (resolved_guild_id, clean_did, clean_mid))
            conflict_row = cur.fetchone()
            if conflict_row:
                return {
                    "success": False,
                    "error": f"Discord ID {clean_did} is already linked to member '{conflict_row[1]}' ({conflict_row[0]})"
                }

            if not allow_rebind and not reactivate_status:
                # Default fail-closed conditional update: only if unlinked OR already linked to the same discord_id
                cur.execute("""
                    UPDATE public.members
                    SET discord_id = %s,
                        discord_name = COALESCE(NULLIF(%s, ''), discord_name),
                        updated_at = now()
                    WHERE id = %s::uuid
                      AND guild_id = %s
                      AND (discord_id IS NULL OR discord_id = '' OR discord_id = %s)
                    RETURNING id, ign, discord_id, discord_name, main_class, role;
                """, (clean_did, clean_dname, clean_mid, resolved_guild_id, clean_did))

                updated_row = cur.fetchone()
                if not updated_row:
                    cur.execute("""
                        SELECT id, ign, discord_id FROM public.members
                        WHERE id = %s::uuid AND guild_id = %s;
                    """, (clean_mid, resolved_guild_id))
                    curr_row = cur.fetchone()
                    if not curr_row:
                        return {"success": False, "error": f"Member record {clean_mid} not found"}
                    existing_did = curr_row[2]
                    return {
                        "success": False,
                        "error": f"Cannot link: member '{curr_row[1]}' is already linked to Discord ID {existing_did}"
                    }

                conn.commit()
                return {
                    "success": True,
                    "member_id": str(updated_row[0]),
                    "ign": str(updated_row[1]),
                    "discord_id": str(updated_row[2]),
                    "discord_name": str(updated_row[3]) if updated_row[3] else None,
                    "class": str(updated_row[4]),
                    "role": str(updated_row[5]),
                    "error": None
                }

            # Explicit officer-confirmed rebind / reactivation path
            cur.execute("""
                SELECT id, ign, discord_id, status
                FROM public.members
                WHERE id = %s::uuid AND guild_id = %s
                FOR UPDATE;
            """, (clean_mid, resolved_guild_id))
            curr_row = cur.fetchone()
            if not curr_row:
                return {"success": False, "error": f"Member record {clean_mid} not found"}

            old_did = str(curr_row[2]).strip() if curr_row[2] else None
            old_status = str(curr_row[3]).strip() if len(curr_row) > 3 and curr_row[3] else "Active"

            if not allow_rebind and old_did and old_did != clean_did:
                return {
                    "success": False,
                    "error": f"Cannot link: member '{curr_row[1]}' is already linked to Discord ID {old_did}"
                }

            should_reactivate = (
                reactivate_status == "Active"
                and old_status.lower() in ("inactive", "retired")
            )
            new_status = "Active" if should_reactivate else old_status

            cur.execute("""
                UPDATE public.members
                SET discord_id = %s,
                    discord_name = COALESCE(NULLIF(%s, ''), discord_name),
                    status = %s::member_status,
                    notes = CASE
                        WHEN %s = 'Active' AND COALESCE(notes, '') ~* '(archived|left guild)' THEN ''
                        ELSE notes
                    END,
                    updated_at = now()
                WHERE id = %s::uuid
                  AND guild_id = %s
                RETURNING id, ign, discord_id, discord_name, main_class, role;
            """, (clean_did, clean_dname, new_status, new_status, clean_mid, resolved_guild_id))
            updated_row = cur.fetchone()
            if not updated_row:
                return {"success": False, "error": f"Member record {clean_mid} not found"}

            if old_did and old_did != clean_did:
                cur.execute("""
                    UPDATE public.auction_requests
                    SET user_id = %s,
                        updated_at = now()
                    WHERE status = 'Pending'
                      AND (member_id = %s::uuid OR user_id = %s);
                """, (clean_did, clean_mid, old_did))
                cur.execute("""
                    UPDATE public.calamity_zone_queue
                    SET discord_id = %s
                    WHERE status = 'Queued'
                      AND discord_id = %s;
                """, (clean_did, old_did))

            conn.commit()
            return {
                "success": True,
                "member_id": str(updated_row[0]),
                "ign": str(updated_row[1]),
                "discord_id": str(updated_row[2]),
                "discord_name": str(updated_row[3]) if updated_row[3] else None,
                "class": str(updated_row[4]),
                "role": str(updated_row[5]),
                "previous_discord_id": old_did,
                "reactivated": should_reactivate,
                "error": None
            }

    except Exception as exc:
        if "CRITICAL ISOLATION BREACH" in str(exc):
            raise
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error(f"Error linking Discord ID {clean_did} to member {clean_mid}: {_redact_dsn_credentials(exc)}")
        return {"success": False, "error": str(exc)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# =============================================================================
# Calamity Zone (/cz) Queue & Aggressive/Defensive Stats Helpers
# =============================================================================

def get_member_aggressive_defensive_stats(
    discord_id: str,
    ign: Optional[str] = None
) -> Dict[str, Any]:
    """
    Fetches the latest Aggressive (A), Defensive (D), EAB, Gear Rating, and Main Class
    for a member from Supabase public.members + public.member_stats.
    """
    clean_did = str(discord_id or "").strip()
    clean_ign = str(ign or "").strip()
    result = {
        "member_id": None,
        "ign": clean_ign,
        "main_class": "Adventurer",
        "aggressive": 0,
        "defensive": 0,
        "eab": "",
        "gear_rating": 0,
    }
    if not clean_did and not clean_ign:
        return result

    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            guild_uuid = get_guild_id(cur)
            cur.execute(
                """
                SELECT id, ign, main_class
                FROM public.members
                WHERE guild_id = %s
                  AND (
                    (discord_id IS NOT NULL AND discord_id = %s)
                    OR (%s != '' AND lower(ign) = lower(%s))
                  )
                ORDER BY (discord_id = %s) DESC, updated_at DESC NULLS LAST
                LIMIT 1;
                """,
                (guild_uuid, clean_did, clean_ign, clean_ign, clean_did),
            )
            m_row = cur.fetchone()
            if not m_row:
                return result
            member_id, db_ign, db_class = m_row
            result["member_id"] = str(member_id)
            result["ign"] = str(db_ign or clean_ign)
            result["main_class"] = str(db_class or "Adventurer")

            cur.execute(
                """
                SELECT stats
                FROM public.member_stats
                WHERE member_id = %s
                ORDER BY captured_at DESC
                LIMIT 1;
                """,
                (member_id,),
            )
            s_row = cur.fetchone()
            if s_row and isinstance(s_row[0], dict):
                s_dict = s_row[0]
                result["aggressive"] = int(s_dict.get("aggressive") or 0)
                result["defensive"] = int(s_dict.get("defensive") or 0)
                result["eab"] = str(s_dict.get("eab") or "")
                result["gear_rating"] = int(s_dict.get("gearRating") or 0)
        return result
    except Exception as e:
        logger.warning(f"Error fetching A/D stats from Supabase for {clean_did}/{clean_ign}: {e}")
        return result
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def update_member_aggressive_defensive_stats_in_supabase(
    discord_id: str,
    ign: str,
    aggressive: int,
    defensive: int,
    eab: str = "",
    main_class: Optional[str] = None,
) -> bool:
    """
    Atomically updates a member's Aggressive (A), Defensive (D), and EAB stats in
    Supabase public.member_stats (preserving all other combat stats) AND updates
    any active row in public.calamity_zone_queue for this member.
    """
    clean_did = str(discord_id or "").strip()
    clean_ign = str(ign or "").strip()
    if not clean_did and not clean_ign:
        return False

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            cur.execute(
                """
                SELECT id, ign, main_class
                FROM public.members
                WHERE guild_id = %s
                  AND (
                    (discord_id IS NOT NULL AND discord_id = %s)
                    OR (%s != '' AND lower(ign) = lower(%s))
                  )
                ORDER BY (discord_id = %s) DESC, updated_at DESC NULLS LAST
                LIMIT 1;
                """,
                (guild_uuid, clean_did, clean_ign, clean_ign, clean_did),
            )
            m_row = cur.fetchone()
            if m_row:
                member_id = m_row[0]
                cur.execute(
                    """
                    SELECT stats, screenshot_url
                    FROM public.member_stats
                    WHERE member_id = %s
                    ORDER BY captured_at DESC
                    LIMIT 1;
                    """,
                    (member_id,),
                )
                s_row = cur.fetchone()
                prev_stats = dict(s_row[0]) if (s_row and isinstance(s_row[0], dict)) else {}
                prev_shot = s_row[1] if s_row else prev_stats.get("screenshot_url")

                prev_stats["aggressive"] = int(aggressive)
                prev_stats["defensive"] = int(defensive)
                prev_stats["eab"] = str(eab or "").strip()
                prev_stats["submitted_at"] = datetime.now(timezone.utc).isoformat()

                cur.execute(
                    """
                    INSERT INTO public.member_stats (member_id, stats, screenshot_url, source)
                    VALUES (%s, %s, %s, %s);
                    """,
                    (member_id, Json(prev_stats), prev_shot, "discord_cz_modal"),
                )
            elif main_class and clean_ign:
                norm_cls = normalize_class(main_class)
                role = normalize_role("", norm_cls)
                cur.execute(
                    """
                    INSERT INTO public.members (
                        guild_id, ign, discord_id, main_class, build_type,
                        rank, status, main_team_assignment, role,
                        attendance_score, auction_allocation_score, performance_score
                    )
                    VALUES (%s, %s, %s, %s, %s, 'Member', 'Active', 'Bench', %s, 100.0, 0.0, 0.0)
                    ON CONFLICT (guild_id, ign) DO UPDATE SET
                        discord_id = COALESCE(NULLIF(EXCLUDED.discord_id, ''), members.discord_id),
                        updated_at = now()
                    RETURNING id;
                    """,
                    (guild_uuid, clean_ign, clean_did or None, norm_cls, norm_cls, role),
                )
                new_m = cur.fetchone()
                if new_m:
                    stat_payload = {
                        "aggressive": int(aggressive),
                        "defensive": int(defensive),
                        "eab": str(eab or "").strip(),
                        "submitted_at": datetime.now(timezone.utc).isoformat(),
                    }
                    cur.execute(
                        """
                        INSERT INTO public.member_stats (member_id, stats, source)
                        VALUES (%s, %s, %s);
                        """,
                        (new_m[0], Json(stat_payload), "discord_cz_modal"),
                    )

            # Live propagation into any active queue row
            if clean_did:
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET aggressive_stat = %s,
                        defensive_stat = %s,
                        eab_tier = %s,
                        updated_at = now()
                    WHERE discord_id = %s
                      AND status IN ('Queued', 'In Run');
                    """,
                    (int(aggressive), int(defensive), str(eab or "").strip(), clean_did),
                )
        return True
    except Exception as e:
        logger.warning(f"Error updating A/D stats in Supabase for {clean_ign} ({clean_did}): {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def fetch_calamity_zone_queue(difficulty: str = "Nightmare") -> List[Dict[str, Any]]:
    """Fetches active ('Queued' and 'In Run') entries for the specified difficulty ordered by created_at ASC."""
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, discord_id, ign, main_class, difficulty, boss_scope,
                       aggressive_stat, defensive_stat, eab_tier, gear_rating,
                       status, notes, runner_ign, runner_discord_id, source, created_at
                FROM public.calamity_zone_queue
                WHERE difficulty = %s
                  AND status IN ('Queued', 'In Run')
                ORDER BY created_at ASC, id ASC;
                """,
                (difficulty,),
            )
            rows = cur.fetchall()
            results = []
            for r in rows:
                results.append({
                    "id": str(r[0]),
                    "discord_id": str(r[1] or ""),
                    "ign": str(r[2] or ""),
                    "main_class": str(r[3] or "Adventurer"),
                    "difficulty": str(r[4] or "Nightmare"),
                    "boss_scope": str(r[5] or "All Bosses"),
                    "aggressive_stat": int(r[6] or 0),
                    "defensive_stat": int(r[7] or 0),
                    "eab_tier": str(r[8] or ""),
                    "gear_rating": int(r[9] or 0),
                    "status": str(r[10] or "Queued"),
                    "notes": str(r[11] or ""),
                    "runner_ign": str(r[12]) if r[12] else None,
                    "runner_discord_id": str(r[13]) if r[13] else None,
                    "source": str(r[14] or "discord"),
                    "created_at": str(r[15]),
                })
            return results
    except Exception as e:
        logger.warning(f"Error fetching Calamity Zone queue from Supabase: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


CANONICAL_CZ_BOSSES = ("Amon Ra", "Pharaoh", "Bloody Knight", "Dark Lord", "Anubis")


def _expand_cz_boss_selection(raw_bosses: Any) -> List[str]:
    items: List[str] = []
    if isinstance(raw_bosses, (list, tuple, set)):
        items = [str(v or "").strip() for v in raw_bosses if str(v or "").strip()]
    elif isinstance(raw_bosses, str) and raw_bosses.strip():
        items = [raw_bosses.strip()]

    if not items:
        return list(CANONICAL_CZ_BOSSES)

    selected = set()
    for item in items:
        lower = item.lower()
        if lower in ("all", "all bosses"):
            return list(CANONICAL_CZ_BOSSES)
        for canonical in CANONICAL_CZ_BOSSES:
            if canonical.lower() == lower:
                selected.add(canonical)

    if not selected:
        return list(CANONICAL_CZ_BOSSES)

    return [b for b in CANONICAL_CZ_BOSSES if b in selected]


def enqueue_calamity_zone(
    discord_id: str,
    ign: str,
    main_class: str,
    aggressive: int,
    defensive: int,
    eab: str = "",
    boss_scope: Any = "All Bosses",
    notes: str = "",
    difficulty: str = "Nightmare",
) -> Optional[Dict[str, Any]]:
    """
    Inserts or updates active per-boss Calamity Zone queue entries for the given member in Supabase.
    Preserves `created_at` on already-queued bosses so FIFO order is never lost.
    """
    clean_did = str(discord_id or "").strip()
    clean_ign = str(ign or "").strip()
    clean_cls = normalize_class(main_class) if main_class else "Adventurer"
    if not clean_did or not clean_ign:
        return None

    target_bosses = _expand_cz_boss_selection(boss_scope)

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            cur.execute(
                """
                SELECT id, main_class
                FROM public.members
                WHERE guild_id = %s
                  AND (discord_id = %s OR lower(ign) = lower(%s))
                ORDER BY (discord_id = %s) DESC, updated_at DESC NULLS LAST
                LIMIT 1;
                """,
                (guild_uuid, clean_did, clean_ign, clean_did),
            )
            m_row = cur.fetchone()
            member_id = m_row[0] if m_row else None
            if m_row and m_row[1] and clean_cls == "Adventurer":
                clean_cls = str(m_row[1])

            cur.execute(
                """
                SELECT id, boss_scope, status
                FROM public.calamity_zone_queue
                WHERE discord_id = %s
                  AND difficulty = %s
                  AND status IN ('Queued', 'In Run')
                FOR UPDATE;
                """,
                (clean_did, difficulty),
            )
            existing_rows = cur.fetchall()
            existing_by_boss = {str(r[1]): str(r[0]) for r in existing_rows}

            if boss_scope is not None:
                target_boss_set = set(target_bosses)
                deselected_ids = [
                    str(r[0])
                    for r in existing_rows
                    if str(r[2]) == "Queued" and str(r[1]) not in target_boss_set
                ]
                if deselected_ids:
                    cur.execute(
                        """
                        UPDATE public.calamity_zone_queue
                        SET status = 'Cancelled',
                            bot_notified_status = 'Cancelled',
                            updated_at = now()
                        WHERE id = ANY(%s::uuid[])
                          AND status = 'Queued';
                        """,
                        (deselected_ids,),
                    )

            inserted_ids: List[str] = []
            updated_ids: List[str] = []

            for boss in target_bosses:
                existing_id = existing_by_boss.get(boss)
                if existing_id:
                    cur.execute(
                        """
                        UPDATE public.calamity_zone_queue
                        SET ign = %s,
                            main_class = %s,
                            aggressive_stat = %s,
                            defensive_stat = %s,
                            eab_tier = '',
                            notes = '',
                            updated_at = now()
                        WHERE id = %s::uuid
                        RETURNING id;
                        """,
                        (
                            clean_ign,
                            clean_cls,
                            int(aggressive),
                            int(defensive),
                            existing_id,
                        ),
                    )
                    u_row = cur.fetchone()
                    if u_row:
                        updated_ids.append(str(u_row[0]))
                else:
                    cur.execute(
                        """
                        INSERT INTO public.calamity_zone_queue (
                            guild_id, member_id, discord_id, ign, main_class,
                            difficulty, boss_scope, aggressive_stat, defensive_stat,
                            eab_tier, status, notes, source, bot_notified_status
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, '', 'Queued', '', 'discord', 'Queued')
                        RETURNING id;
                        """,
                        (
                            guild_uuid,
                            member_id,
                            clean_did,
                            clean_ign,
                            clean_cls,
                            difficulty,
                            boss,
                            int(aggressive),
                            int(defensive),
                        ),
                    )
                    i_row = cur.fetchone()
                    if i_row:
                        inserted_ids.append(str(i_row[0]))

            all_ids = inserted_ids + updated_ids
            return {
                "id": all_ids[0] if all_ids else "",
                "ids": all_ids,
                "bosses": target_bosses,
                "status": "Queued",
                "updated_existing": len(inserted_ids) == 0,
            }
    except Exception as e:
        logger.warning(f"Error enqueueing Calamity Zone entry for {clean_ign} ({clean_did}): {e}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def cancel_calamity_zone_entry(
    discord_id: str,
    queue_id: Optional[str] = None,
    is_runner: bool = False,
    bosses: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Cancels active Calamity Zone queue entry(s) for a member (all bosses or specific bosses)."""
    clean_did = str(discord_id or "").strip()
    clean_qid = str(queue_id or "").strip()
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            if clean_qid and is_runner:
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET status = 'Cancelled',
                        bot_notified_status = 'Cancelled',
                        updated_at = now()
                    WHERE id = %s::uuid
                      AND status IN ('Queued', 'In Run')
                    RETURNING id, ign, discord_id, boss_scope;
                    """,
                    (clean_qid,),
                )
            elif clean_qid:
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET status = 'Cancelled',
                        bot_notified_status = 'Cancelled',
                        updated_at = now()
                    WHERE id = %s::uuid
                      AND discord_id = %s
                      AND status IN ('Queued', 'In Run')
                    RETURNING id, ign, discord_id, boss_scope;
                    """,
                    (clean_qid, clean_did),
                )
            elif bosses:
                clean_bosses = [str(b).strip() for b in bosses if str(b).strip()]
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET status = 'Cancelled',
                        bot_notified_status = 'Cancelled',
                        updated_at = now()
                    WHERE discord_id = %s
                      AND boss_scope = ANY(%s::text[])
                      AND status IN ('Queued', 'In Run')
                    RETURNING id, ign, discord_id, boss_scope;
                    """,
                    (clean_did, clean_bosses),
                )
            else:
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET status = 'Cancelled',
                        bot_notified_status = 'Cancelled',
                        updated_at = now()
                    WHERE discord_id = %s
                      AND status IN ('Queued', 'In Run')
                    RETURNING id, ign, discord_id, boss_scope;
                    """,
                    (clean_did,),
                )
            rows = cur.fetchall()
            if not rows:
                return None
            return {
                "id": str(rows[0][0]),
                "ids": [str(r[0]) for r in rows],
                "ign": str(rows[0][1] or ""),
                "discord_id": str(rows[0][2] or ""),
                "bosses": [str(r[3] or "") for r in rows],
            }
    except Exception as e:
        logger.warning(f"Error cancelling Calamity Zone entry for {clean_did}: {e}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def complete_calamity_zone_entries(
    queue_ids: List[str],
    runner_ign: str,
    runner_discord_id: str,
    action: str = "complete",
) -> List[Dict[str, Any]]:
    """
    Atomically marks 1 or more active Calamity Zone queue entries as 'Completed' (or 'In Run').
    Only transitions rows currently in ('Queued', 'In Run') to prevent double-award races.
    """
    clean_ids = [str(qid).strip() for qid in (queue_ids or []) if str(qid).strip()]
    if not clean_ids:
        return []

    target_status = "In Run" if action == "start_run" else "Completed"
    allowed_statuses = ("Queued",) if action == "start_run" else ("Queued", "In Run")

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            if target_status == "Completed":
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET status = 'Completed',
                        bot_notified_status = 'Completed',
                        runner_ign = %s,
                        runner_discord_id = %s,
                        completed_at = now(),
                        updated_at = now()
                    WHERE id = ANY(%s::uuid[])
                      AND status = ANY(%s::text[])
                    RETURNING id, ign, discord_id, main_class, aggressive_stat, defensive_stat, boss_scope;
                    """,
                    (str(runner_ign or ""), str(runner_discord_id or ""), clean_ids, list(allowed_statuses)),
                )
            else:
                cur.execute(
                    """
                    UPDATE public.calamity_zone_queue
                    SET status = 'In Run',
                        bot_notified_status = 'In Run',
                        runner_ign = %s,
                        runner_discord_id = %s,
                        updated_at = now()
                    WHERE id = ANY(%s::uuid[])
                      AND status = ANY(%s::text[])
                    RETURNING id, ign, discord_id, main_class, aggressive_stat, defensive_stat, boss_scope;
                    """,
                    (str(runner_ign or ""), str(runner_discord_id or ""), clean_ids, list(allowed_statuses)),
                )
            rows = cur.fetchall()
            results = []
            for r in rows:
                results.append({
                    "id": str(r[0]),
                    "ign": str(r[1] or ""),
                    "discord_id": str(r[2] or ""),
                    "main_class": str(r[3] or "Adventurer"),
                    "aggressive_stat": int(r[4] or 0),
                    "defensive_stat": int(r[5] or 0),
                    "boss_scope": str(r[6] or "All Bosses"),
                })
            return results
    except Exception as e:
        logger.warning(f"Error completing Calamity Zone entries {clean_ids}: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def fetch_unnotified_cz_web_events(limit: int = 25) -> List[Dict[str, Any]]:
    """
    Fetches Calamity Zone queue rows where `status <> bot_notified_status` or `bot_notified_status = 'Pending'`
    so the Discord bot can announce web-triggered completions / starts and refresh the sticky message.
    """
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, discord_id, ign, main_class, difficulty, boss_scope,
                       aggressive_stat, defensive_stat, eab_tier, status,
                       runner_ign, runner_discord_id, source, bot_notified_status, updated_at
                FROM public.calamity_zone_queue
                WHERE status <> bot_notified_status
                   OR bot_notified_status = 'Pending'
                ORDER BY updated_at ASC
                LIMIT %s;
                """,
                (max(1, int(limit or 25)),),
            )
            rows = cur.fetchall()
            results = []
            for r in rows:
                results.append({
                    "id": str(r[0]),
                    "discord_id": str(r[1] or ""),
                    "ign": str(r[2] or ""),
                    "main_class": str(r[3] or "Adventurer"),
                    "difficulty": str(r[4] or "Nightmare"),
                    "boss_scope": str(r[5] or "All Bosses"),
                    "aggressive_stat": int(r[6] or 0),
                    "defensive_stat": int(r[7] or 0),
                    "eab_tier": str(r[8] or ""),
                    "status": str(r[9] or "Queued"),
                    "runner_ign": str(r[10]) if r[10] else None,
                    "runner_discord_id": str(r[11]) if r[11] else None,
                    "source": str(r[12] or "web"),
                    "bot_notified_status": str(r[13] or ""),
                    "updated_at": str(r[14]),
                })
            return results
    except Exception as e:
        logger.debug(f"Error fetching unnotified CZ web events: {e}")
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def mark_cz_web_event_notified(queue_id: str, notified_status: str) -> bool:
    """Marks a Calamity Zone queue entry's `bot_notified_status` as synced with `notified_status`."""
    clean_id = str(queue_id or "").strip()
    if not clean_id:
        return False
    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            cur.execute(
                """
                UPDATE public.calamity_zone_queue
                SET bot_notified_status = %s
                WHERE id = %s::uuid;
                """,
                (str(notified_status or "Queued"), clean_id),
            )
        return True
    except Exception as e:
        logger.warning(f"Error marking CZ web event notified for {clean_id}: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_cz_weekly_reset_cutoff_utc(now_utc: Optional[datetime] = None) -> datetime:
    """
    Returns the most recent Monday 06:00:00 UTC+8 (Manila) boundary in UTC.
    """
    manila_tz = timezone(timedelta(hours=8))
    ref_utc = now_utc if now_utc is not None else datetime.now(timezone.utc)
    now_manila = ref_utc.astimezone(manila_tz)
    monday_6am = (now_manila - timedelta(days=now_manila.weekday())).replace(
        hour=6, minute=0, second=0, microsecond=0
    )
    if now_manila < monday_6am:
        monday_6am -= timedelta(days=7)
    return monday_6am.astimezone(timezone.utc)


def reset_stale_calamity_zone_queue(
    cutoff_dt: Optional[datetime] = None,
    difficulty: Optional[str] = None,
) -> int:
    """
    Cancels active Calamity Zone queue entries ('Queued', 'In Run') created prior to cutoff_dt.
    If cutoff_dt is None, defaults to the most recent Monday 06:00:00 UTC+8 (Manila).
    Returns the count of entries cancelled.
    """
    if cutoff_dt is None:
        cutoff_dt = get_cz_weekly_reset_cutoff_utc()

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            query = """
                UPDATE public.calamity_zone_queue
                SET status = 'Cancelled',
                    bot_notified_status = 'Cancelled',
                    updated_at = now(),
                    notes = CASE 
                      WHEN notes IS NULL OR notes = '' THEN '[CZ Weekly Reset: Prior week queue expired]'
                      ELSE notes || ' [CZ Weekly Reset: Prior week queue expired]'
                    END
                WHERE status IN ('Queued', 'In Run')
                  AND created_at < %s
            """
            params: List[Any] = [cutoff_dt]
            if difficulty:
                query += " AND difficulty = %s"
                params.append(str(difficulty))
            query += " RETURNING id;"
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            return len(rows)
    except Exception as e:
        logger.warning(f"Error resetting stale Calamity Zone queue: {e}")
        return 0
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# =============================================================================
# Member Pilots SSOT (public.member_pilots)
# =============================================================================

def upsert_member_pilot_in_supabase(
    pilot_discord_id: Union[int, str],
    pilot_discord_name: str,
    member_discord_id: Union[int, str],
    *,
    created_by: Optional[str] = None,
    notes: Optional[str] = None,
) -> bool:
    """
    Links a pilot Discord user to a guild member (anchored by public.members.id)
    in Supabase public.member_pilots. Supports many-to-many links.
    """
    pilot_did = str(pilot_discord_id or "").strip()
    member_did = str(member_discord_id or "").strip()
    pilot_name = str(pilot_discord_name or "").strip() or pilot_did
    if not pilot_did or not member_did:
        return False

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            cur.execute(
                """
                SELECT id
                FROM public.members
                WHERE guild_id = %s AND discord_id = %s
                ORDER BY (LOWER(COALESCE(status, '')) = 'active') DESC, updated_at DESC
                LIMIT 1;
                """,
                (guild_uuid, member_did),
            )
            row = cur.fetchone()
            if not row:
                logger.warning(
                    f"upsert_member_pilot_in_supabase: no public.members row for discord_id={member_did}"
                )
                return False

            member_uuid = row[0]
            cur.execute(
                """
                INSERT INTO public.member_pilots (
                    guild_id, member_id, pilot_discord_id, pilot_discord_name,
                    is_active, notes, created_by, updated_at
                )
                VALUES (%s, %s, %s, %s, true, %s, %s, now())
                ON CONFLICT (guild_id, pilot_discord_id, member_id)
                DO UPDATE SET
                    pilot_discord_name = EXCLUDED.pilot_discord_name,
                    is_active = true,
                    notes = COALESCE(EXCLUDED.notes, public.member_pilots.notes),
                    updated_at = now();
                """,
                (guild_uuid, member_uuid, pilot_did, pilot_name, notes, created_by),
            )
            return True
    except Exception as e:
        logger.warning(f"Error upserting member_pilot in Supabase: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def remove_member_pilot_in_supabase(
    pilot_discord_id: Union[int, str],
    member_discord_id: Optional[Union[int, str]] = None,
) -> bool:
    """
    Deactivates a pilot-to-member link (or all links for pilot_discord_id if
    member_discord_id is omitted) in Supabase public.member_pilots.
    """
    pilot_did = str(pilot_discord_id or "").strip()
    member_did = str(member_discord_id or "").strip() if member_discord_id is not None else ""
    if not pilot_did:
        return False

    conn = None
    try:
        conn = get_pg_connection()
        with _db_transaction(conn) as cur:
            guild_uuid = get_guild_id(cur)
            if member_did:
                cur.execute(
                    """
                    UPDATE public.member_pilots mp
                    SET is_active = false, updated_at = now()
                    FROM public.members m
                    WHERE mp.member_id = m.id
                      AND mp.guild_id = %s
                      AND mp.pilot_discord_id = %s
                      AND m.discord_id = %s
                      AND mp.is_active = true;
                    """,
                    (guild_uuid, pilot_did, member_did),
                )
            else:
                cur.execute(
                    """
                    UPDATE public.member_pilots
                    SET is_active = false, updated_at = now()
                    WHERE guild_id = %s
                      AND pilot_discord_id = %s
                      AND is_active = true;
                    """,
                    (guild_uuid, pilot_did),
                )
            return cur.rowcount > 0
    except Exception as e:
        logger.warning(f"Error removing member_pilot in Supabase: {e}")
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_active_member_pilots_from_supabase() -> Optional[List[Dict[str, Any]]]:
    """
    Returns active pilot mappings from Supabase public.member_pilots joined
    with public.members, or None if Supabase is unavailable (allowing SQLite fallback).
    """
    conn = None
    try:
        conn = get_pg_connection()
        with conn.cursor() as cur:
            guild_uuid = get_guild_id(cur)
            cur.execute(
                """
                SELECT
                    mp.pilot_discord_id,
                    COALESCE(mp.pilot_discord_name, mp.pilot_discord_id) AS pilot_name,
                    m.discord_id AS member_discord_id,
                    m.ign AS member_name,
                    mp.member_id::text
                FROM public.member_pilots mp
                JOIN public.members m ON m.id = mp.member_id
                WHERE mp.guild_id = %s
                  AND mp.is_active = true
                  AND m.discord_id IS NOT NULL
                  AND TRIM(m.discord_id) <> ''
                ORDER BY m.ign ASC, mp.pilot_discord_name ASC;
                """,
                (guild_uuid,),
            )
            results: List[Dict[str, Any]] = []
            for p_did, p_name, m_did, m_name, m_uuid in cur.fetchall():
                if not str(p_did).isdigit() or not str(m_did).isdigit():
                    continue
                results.append(
                    {
                        "pilot_user_id": int(p_did),
                        "pilot_name": str(p_name or p_did),
                        "member_user_id": int(m_did),
                        "member_name": str(m_name or m_did),
                        "member_id": m_uuid,
                    }
                )
            return results
    except Exception as e:
        logger.warning(f"Error fetching member_pilots from Supabase: {e}")
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
