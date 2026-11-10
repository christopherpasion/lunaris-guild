from typing import Dict
from db.connection import execute_query, transaction, DatabaseError, IS_POSTGRES


def get_setting(key: str, default: str = "") -> str:
    """Retrieves a guild configuration setting by key."""
    res = execute_query("SELECT value FROM guild_settings WHERE key = ?", (key,), fetch_one=True)
    return str(res.get("value", default)) if res else str(default)


def set_setting(key: str, value: str) -> None:
    """Sets or updates a guild configuration setting key-value pair."""
    if IS_POSTGRES:
        execute_query(
            "INSERT INTO guild_settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, str(value))
        )
    else:
        execute_query(
            "INSERT INTO guild_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value))
        )


def get_next_ticket_number() -> int:
    """Atomically increments and returns the next onboarding ticket sequence number."""
    with transaction() as cursor:
        cursor.execute("BEGIN IMMEDIATE;") if False else None
        cursor.execute(
            """
            INSERT INTO guild_settings (key, value)
            VALUES ('ticket_counter', '1')
            ON CONFLICT(key) DO UPDATE SET value = CAST(
                CASE
                    WHEN TRIM(guild_settings.value) GLOB '[0-9]*' AND TRIM(guild_settings.value) != ''
                    THEN CAST(guild_settings.value AS INTEGER) + 1
                    ELSE 1
                END AS TEXT
            );
            """
        )
        cursor.execute("SELECT value FROM guild_settings WHERE key = 'ticket_counter';")
        row = cursor.fetchone()
        if not row or row[0] is None:
            raise DatabaseError("Failed to increment ticket_counter in guild_settings")
        return int(row[0])


def get_all_settings() -> Dict[str, str]:
    """Retrieves all guild settings as a key-value dictionary."""
    rows = execute_query("SELECT key, value FROM guild_settings", fetch_all=True)
    settings = {}
    if rows:
        for r in rows:
            settings[r["key"]] = r["value"]
    return settings
