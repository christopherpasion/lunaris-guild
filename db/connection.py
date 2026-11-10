import os
import sqlite3
import logging
import threading
from contextlib import contextmanager
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("Database")

DATABASE_URL = os.getenv("DATABASE_URL", "")
IS_POSTGRES = False

_db_error_state = threading.local()
_thread_local = threading.local()


class DatabaseError(RuntimeError):
    """Raised when a SQLite query or schema operation fails with raise_on_error=True."""


class DatabaseMutationError(DatabaseError):
    """Raised when an INSERT, UPDATE, DELETE, or REPLACE operation fails."""


def get_last_db_error() -> Optional[Exception]:
    """Returns the most recent exception encountered by execute_query on the current thread."""
    return getattr(_db_error_state, "last_error", None)


def get_sqlite_db_path() -> str:
    """Returns a writable SQLite path, handling custom DB_PATH or read-only serverless environments like Vercel/AWS Lambda."""
    if os.environ.get("DB_PATH"):
        return os.environ["DB_PATH"]
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    is_serverless = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or not os.access(base_dir, os.W_OK))
    if is_serverless:
        tmp_db = "/tmp/onboarding.db"
        bundled_db = os.path.join(base_dir, "data", "onboarding.db")
        if not os.path.exists(bundled_db):
            bundled_db = os.path.join(base_dir, "onboarding.db")
        if not os.path.exists(tmp_db) and os.path.exists(bundled_db):
            try:
                import shutil
                shutil.copyfile(bundled_db, tmp_db)
            except Exception as e:
                logger.warning(f"Could not copy bundled DB to /tmp: {e}")
        return tmp_db

    # Standardize data/onboarding.db vs ./onboarding.db:
    data_dir_db = os.path.join(base_dir, "data", "onboarding.db")
    if os.path.exists(data_dir_db):
        return data_dir_db

    root_db = os.path.join(base_dir, "onboarding.db")
    if os.path.exists(root_db):
        return root_db

    data_dir = os.path.join(base_dir, "data")
    if os.path.isdir(data_dir):
        return data_dir_db

    return root_db


DB_PATH = get_sqlite_db_path()


def secure_db_file_permissions(db_path: Optional[str] = None) -> None:
    """Enforces owner-only read/write (0600) on POSIX/Linux systems for database and WAL files."""
    target_path = db_path or get_sqlite_db_path()
    if os.name != "nt" and os.path.exists(target_path):
        try:
            os.chmod(target_path, 0o600)
            for ext in ("-wal", "-shm"):
                aux_path = f"{target_path}{ext}"
                if os.path.exists(aux_path):
                    os.chmod(aux_path, 0o600)
        except OSError as e:
            logger.debug("Could not set 0600 permissions on %s: %s", target_path, e)


def get_sqlite_connection() -> sqlite3.Connection:
    """Returns a tuned SQLite connection with 30s timeout, WAL pragmas, and foreign key enforcement."""
    conn = sqlite3.connect(get_sqlite_db_path(), timeout=30.0)
    conn.row_factory = sqlite3.Row
    for pragma in (
        "PRAGMA temp_store = MEMORY;",
        "PRAGMA busy_timeout = 30000;",
        "PRAGMA synchronous = NORMAL;",
        "PRAGMA foreign_keys = ON;",
        "PRAGMA cache_size = -64000;",
    ):
        try:
            conn.execute(pragma)
        except sqlite3.Error as pragma_err:
            logger.debug("SQLite pragma skipped (%s): %s", pragma, pragma_err)
    return conn


def get_db_connection() -> sqlite3.Connection:
    return get_sqlite_connection()


def get_thread_sqlite_connection() -> sqlite3.Connection:
    """
    Returns or creates a cached, tuned SQLite connection for the current thread.
    Preserves SQLite's in-memory page cache across queries on the same thread.
    Automatically invalidates if the target database path changes.
    """
    conn = getattr(_thread_local, "sqlite_conn", None)
    cached_path = getattr(_thread_local, "sqlite_db_path", None)
    current_path = get_sqlite_db_path()
    if conn is not None and cached_path == current_path:
        try:
            conn.cursor()
            return conn
        except (sqlite3.ProgrammingError, sqlite3.OperationalError):
            pass
    conn = get_sqlite_connection()
    _thread_local.sqlite_conn = conn
    _thread_local.sqlite_db_path = current_path
    return conn


def close_thread_sqlite_connection() -> None:
    """Closes and unregisters the current thread's cached SQLite connection."""
    conn = getattr(_thread_local, "sqlite_conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _thread_local.sqlite_conn = None
        _thread_local.sqlite_db_path = None


@contextmanager
def transaction():
    """Context manager for atomic multi-statement SQLite transactions."""
    conn = get_sqlite_connection()
    try:
        yield conn.cursor()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def execute_mutation(
    query: str,
    params: tuple = (),
    return_lastrowid: bool = False,
    return_rowcount: bool = True,
    use_thread_connection: bool = False,
) -> int:
    """
    Executes an INSERT, UPDATE, DELETE, or REPLACE statement.
    Always runs in a transaction, commits on success, rollbacks on error,
    and unconditionally raises DatabaseMutationError on failure.
    """
    conn = get_thread_sqlite_connection() if use_thread_connection else get_sqlite_connection()
    _db_error_state.last_error = None
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        conn.commit()
        if return_lastrowid:
            return cursor.lastrowid or 0
        if return_rowcount:
            return cursor.rowcount
        return 0
    except Exception as sq_err:
        _db_error_state.last_error = sq_err
        try:
            conn.rollback()
        except Exception:
            pass
        logger.error("Database mutation error: %s [SQL: %s]", sq_err, query)
        raise DatabaseMutationError(f"Database mutation error: {sq_err}") from sq_err
    finally:
        if not use_thread_connection:
            try:
                conn.close()
            except Exception:
                pass


def execute_query(
    query: str,
    params: tuple = (),
    fetch_one: bool = False,
    fetch_all: bool = False,
    commit: bool = True,
    return_rowcount: bool = False,
    return_lastrowid: bool = False,
    raise_on_error: bool = False,
):
    sq_conn = None
    _db_error_state.last_error = None
    try:
        sq_conn = get_sqlite_connection()
        cursor = sq_conn.cursor()
        cursor.execute(query, params)
        if commit:
            sq_conn.commit()

        if return_rowcount:
            return cursor.rowcount
        if return_lastrowid:
            return cursor.lastrowid

        res = None
        if fetch_one:
            row = cursor.fetchone()
            res = dict(row) if row else {}
        elif fetch_all:
            rows = cursor.fetchall()
            res = [dict(r) for r in rows]
        return res
    except Exception as sq_err:
        _db_error_state.last_error = sq_err
        if sq_conn:
            try:
                sq_conn.rollback()
            except Exception:
                pass
        logger.error("Database query error: %s", sq_err)
        if raise_on_error:
            raise DatabaseError(f"Database query error: {sq_err}") from sq_err
        if return_rowcount or return_lastrowid:
            return 0
        if fetch_all:
            return []
        if fetch_one:
            return {}
        return None
    finally:
        if sq_conn:
            try:
                sq_conn.close()
            except Exception:
                pass


def _add_column_if_missing(cursor: sqlite3.Cursor, table_name: str, column_def: str) -> None:
    """Safely adds a column to a SQLite table, ignoring only duplicate-column OperationalErrors."""
    try:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_def};")
    except sqlite3.OperationalError as err:
        if "duplicate column name" in str(err).lower():
            return
        logger.error("Schema migration failed adding %s to %s: %s", column_def, table_name, err)
        raise


def init_sqlite_db():
    conn = get_sqlite_connection()
    try:
        cursor = conn.cursor()
        for pragma in (
            "PRAGMA journal_mode=WAL;",
            "PRAGMA busy_timeout=30000;",
            "PRAGMA synchronous=NORMAL;",
            "PRAGMA cache_size=-64000;",
        ):
            try:
                cursor.execute(pragma)
            except sqlite3.Error as pragma_err:
                logger.debug("SQLite init pragma skipped (%s): %s", pragma, pragma_err)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                ign TEXT NOT NULL,
                current_class TEXT DEFAULT 'N/A',
                alt_class TEXT DEFAULT 'N/A',
                title TEXT DEFAULT 'N/A',
                gears TEXT DEFAULT 'N/A',
                gear_rating INTEGER DEFAULT 0,
                screenshot_url TEXT DEFAULT '',
                ticket_channel_id INTEGER,
                status TEXT DEFAULT 'pending',
                approved_by TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                approved_at TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                updated_at TEXT DEFAULT '',
                game_profile_name TEXT DEFAULT 'Ragnarok: The New World',
                field_data TEXT DEFAULT '{}'
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS guild_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS game_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                panel_title TEXT NOT NULL,
                instructions TEXT NOT NULL,
                enable_picture BOOLEAN DEFAULT 1,
                enable_role BOOLEAN DEFAULT 0,
                assigned_role_id INTEGER DEFAULT 0,
                sheet_tab_name TEXT DEFAULT 'Main Roster',
                is_active BOOLEAN DEFAULT 0
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS profile_fields (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL,
                field_key TEXT NOT NULL,
                field_label TEXT NOT NULL,
                placeholder TEXT DEFAULT '',
                is_required BOOLEAN DEFAULT 1,
                display_order INTEGER DEFAULT 1,
                FOREIGN KEY(profile_id) REFERENCES game_profiles(id) ON DELETE CASCADE
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS security_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                user_id INTEGER DEFAULT 0,
                user_name TEXT DEFAULT '',
                details TEXT DEFAULT '',
                ip_address TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS vc_audit_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL DEFAULT 0,
                name TEXT NOT NULL,
                channel_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(guild_id, name)
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS attendance_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_title TEXT NOT NULL,
                event_type TEXT DEFAULT 'General',
                event_date TEXT NOT NULL,
                event_time TEXT DEFAULT '',
                host TEXT DEFAULT '',
                message_id INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS attendance_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                user_id INTEGER DEFAULT 0,
                discord_name TEXT NOT NULL,
                ign TEXT NOT NULL,
                status TEXT NOT NULL,
                squad_officer TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS game_class_roles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL DEFAULT 1,
                class_name TEXT NOT NULL,
                role_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(profile_id, class_name)
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS temp_voice_hubs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                hub_channel_id INTEGER NOT NULL UNIQUE,
                category_id INTEGER NOT NULL,
                interface_channel_id INTEGER DEFAULT 0,
                allowed_role_id INTEGER DEFAULT 0,
                profile_id INTEGER DEFAULT 1,
                channel_name_template TEXT DEFAULT '🔊 {name}''s Room',
                default_limit INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
        """)

        _add_column_if_missing(cursor, "temp_voice_hubs", "allowed_role_id INTEGER DEFAULT 0")
        _add_column_if_missing(cursor, "temp_voice_hubs", "profile_id INTEGER DEFAULT 1")

        cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='temp_voice_hubs';")
        row = cursor.fetchone()
        if row and row[0] and "guild_id INTEGER NOT NULL UNIQUE" in row[0]:
            cursor.execute("SAVEPOINT sp_temp_voice_hubs_v2;")
            try:
                cursor.execute("DROP TABLE IF EXISTS temp_voice_hubs_v2;")
                cursor.execute("""
                    CREATE TABLE temp_voice_hubs_v2 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        guild_id INTEGER NOT NULL,
                        hub_channel_id INTEGER NOT NULL UNIQUE,
                        category_id INTEGER NOT NULL,
                        interface_channel_id INTEGER DEFAULT 0,
                        allowed_role_id INTEGER DEFAULT 0,
                        profile_id INTEGER DEFAULT 1,
                        channel_name_template TEXT DEFAULT '🔊 {name}''s Room',
                        default_limit INTEGER DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                """)
                cursor.execute("""
                    INSERT OR IGNORE INTO temp_voice_hubs_v2 (id, guild_id, hub_channel_id, category_id, interface_channel_id, allowed_role_id, profile_id, channel_name_template, default_limit, created_at)
                    SELECT id, guild_id, hub_channel_id, category_id, interface_channel_id, allowed_role_id, profile_id, channel_name_template, default_limit, created_at
                    FROM temp_voice_hubs;
                """)
                cursor.execute("DROP TABLE temp_voice_hubs;")
                cursor.execute("ALTER TABLE temp_voice_hubs_v2 RENAME TO temp_voice_hubs;")
                cursor.execute("RELEASE SAVEPOINT sp_temp_voice_hubs_v2;")
            except Exception as mig_err:
                cursor.execute("ROLLBACK TO SAVEPOINT sp_temp_voice_hubs_v2;")
                cursor.execute("RELEASE SAVEPOINT sp_temp_voice_hubs_v2;")
                logger.error("Failed to migrate temp_voice_hubs table constraint: %s", mig_err)
                raise

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS temp_voice_user_presets (
                user_id INTEGER PRIMARY KEY,
                custom_template TEXT DEFAULT '',
                default_limit INTEGER DEFAULT 0,
                default_privacy TEXT DEFAULT 'open',
                updated_at TEXT NOT NULL
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS active_temp_channels (
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                hub_id INTEGER NOT NULL,
                is_locked INTEGER DEFAULT 0,
                is_hidden INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS member_activity (
                user_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                xp INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1,
                messages_count INTEGER DEFAULT 0,
                voice_minutes INTEGER DEFAULT 0,
                last_message_at TEXT DEFAULT '',
                last_voice_tick_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, guild_id)
            );
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_member_activity_xp ON member_activity(guild_id, xp DESC);")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS member_profiles (
                user_id INTEGER PRIMARY KEY,
                guild_id INTEGER DEFAULT 0,
                ign TEXT DEFAULT '',
                previous_ign TEXT DEFAULT '',
                game_class TEXT DEFAULT '',
                hp INTEGER DEFAULT 0,
                base_atk INTEGER DEFAULT 0,
                base_matk INTEGER DEFAULT 0,
                p_def INTEGER DEFAULT 0,
                m_def INTEGER DEFAULT 0,
                dmg_bonus REAL DEFAULT 0.0,
                pdmg_bonus REAL DEFAULT 0.0,
                mdmg_bonus REAL DEFAULT 0.0,
                atk_matk_percent REAL DEFAULT 0.0,
                gear_rating INTEGER DEFAULT 0,
                title TEXT DEFAULT '',
                enhancement_weapon TEXT DEFAULT '',
                enhancement_accessories TEXT DEFAULT '',
                enhancement_armor TEXT DEFAULT '',
                raw_data_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            );
        """)

        _add_column_if_missing(cursor, "member_profiles", "previous_ign TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "applications", "previous_ign TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "applications", "profile_id INTEGER DEFAULT NULL")
        _add_column_if_missing(cursor, "applications", "claim_token TEXT DEFAULT ''")
        _add_column_if_missing(cursor, "applications", "reviewer_id INTEGER DEFAULT 0")
        _add_column_if_missing(cursor, "applications", "claimed_at TEXT DEFAULT ''")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scanned_image_hashes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                image_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_image_hashes ON scanned_image_hashes(user_id, image_hash);")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scanner_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                tokens_estimated INTEGER DEFAULT 500,
                is_duplicate INTEGER DEFAULT 0,
                status TEXT DEFAULT 'success',
                created_at TEXT NOT NULL
            );
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scanner_metrics_date ON scanner_metrics(created_at);")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS progress_submission_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id INTEGER NOT NULL DEFAULT 0,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                applicant_id INTEGER NOT NULL,
                applicant_ign TEXT NOT NULL DEFAULT '',
                submission_mode TEXT NOT NULL DEFAULT 'dps',
                status TEXT NOT NULL DEFAULT 'active',
                reservation_token TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT '',
                closed_at TEXT DEFAULT '',
                closed_by TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            );
        """)
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_submission_threads_active
            ON progress_submission_threads(guild_id, channel_id, applicant_id)
            WHERE status IN ('reserved', 'active', 'closing');
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_submission_threads_lookup ON progress_submission_threads(guild_id, thread_id);")

        cursor.execute("SELECT COUNT(*) FROM game_profiles")
        if cursor.fetchone()[0] == 0:
            cursor.execute("""
                INSERT INTO game_profiles (name, panel_title, instructions, enable_picture, enable_role, sheet_tab_name, is_active)
                VALUES ('Ragnarok: The New World', '⚔️ Lunaris Onboarding', '1️⃣ Click **Open Onboarding Ticket** below.\n2️⃣ Complete the popup form.\n3️⃣ Drag & drop your picture if required.', 1, 0, 'Roster', 1)
            """)
            p1_id = cursor.lastrowid
            cursor.execute("""
                INSERT INTO game_profiles (name, panel_title, instructions, enable_picture, enable_role, sheet_tab_name, is_active)
                VALUES ('General Guild', '🛡️ Lunaris Community Onboarding', '1️⃣ Click **Open Onboarding Ticket** below.\n2️⃣ Complete the popup form.\n3️⃣ Welcome to the community!', 0, 0, 'General', 0)
            """)
            p2_id = cursor.lastrowid

            fields_p1 = [
                (p1_id, "ign", "In-Game Name (IGN)", "e.g. meowi", 1, 1),
                (p1_id, "current_class", "Current Class", "e.g. Lord Knight", 1, 2),
                (p1_id, "alt_class", "Alternate Class", "e.g. High Wizard", 0, 3),
                (p1_id, "title", "Title / Achievement", "e.g. MVP Hunter", 0, 4),
                (p1_id, "gears", "Main Gears / Build", "e.g. Full Fire Set", 0, 5)
            ]
            for f in fields_p1:
                cursor.execute("INSERT INTO profile_fields (profile_id, field_key, field_label, placeholder, is_required, display_order) VALUES (?, ?, ?, ?, ?, ?)", f)

            fields_p2 = [
                (p2_id, "ign", "In-Game Name / Nickname", "e.g. Alex", 1, 1),
                (p2_id, "notes", "Short Intro / Bio", "e.g. Just joined, excited to play!", 0, 2)
            ]
            for f in fields_p2:
                cursor.execute("INSERT INTO profile_fields (profile_id, field_key, field_label, placeholder, is_required, display_order) VALUES (?, ?, ?, ?, ?, ?)", f)

        default_settings = {
            "bot_name": "Lunaris Management",
            "panel_title": "⚔️ Lunaris Onboarding",
            "requirements_text": "1️⃣ Click **Open Onboarding Ticket** below.\n2️⃣ Complete the popup form.\n3️⃣ Drag & drop your picture if required.",
            "ticket_counter": "0"
        }
        for k, v in default_settings.items():
            cursor.execute("INSERT OR IGNORE INTO guild_settings (key, value) VALUES (?, ?)", (k, v))

        # Performance indexes
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_applications_user_status ON applications(user_id, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_applications_ign ON applications(ign COLLATE NOCASE);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_member_profiles_ign ON member_profiles(ign COLLATE NOCASE);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_attendance_logs_event_user ON attendance_logs(event_id, user_id);")

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
        secure_db_file_permissions(get_sqlite_db_path())


def init_db():
    """Initializes local SQLite database tables and indexes."""
    init_sqlite_db()


def checkpoint_sqlite_db() -> bool:
    """Forces an active SQLite WAL checkpoint to truncate pending journal pages into the main database file."""
    conn = None
    try:
        conn = get_sqlite_connection()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        logger.info("SQLite WAL checkpoint truncated cleanly.")
        return True
    except Exception as cp_err:
        logger.debug("SQLite WAL checkpoint warning: %s", cp_err)
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
