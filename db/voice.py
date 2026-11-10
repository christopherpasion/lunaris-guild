import logging
from datetime import datetime, timezone
from typing import Optional, List
from db.connection import execute_query, transaction, DatabaseError

logger = logging.getLogger("Database")


def get_vc_presets(guild_id: int = 0) -> list:
    return execute_query("SELECT * FROM vc_audit_profiles WHERE guild_id = ? ORDER BY id DESC", (guild_id,), fetch_all=True) or []


def get_vc_preset_by_id(preset_id: int) -> dict:
    return execute_query("SELECT * FROM vc_audit_profiles WHERE id = ?", (preset_id,), fetch_one=True) or {}


def create_vc_preset(guild_id: int, name: str, channel_id: int, role_id: int) -> int:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            INSERT INTO vc_audit_profiles (guild_id, name, channel_id, role_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                channel_id = EXCLUDED.channel_id,
                role_id = EXCLUDED.role_id,
                created_at = EXCLUDED.created_at;
            """,
            (guild_id, name, channel_id, role_id, now),
        )
        cursor.execute(
            "SELECT id FROM vc_audit_profiles WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        )
        row = cursor.fetchone()
        if not row or row["id"] is None:
            raise DatabaseError(f"Failed to persist vc_audit_profiles preset '{name}' for guild {guild_id}")
        return int(row["id"])


def update_vc_preset(preset_id: int, name: str, channel_id: int, role_id: int) -> bool:
    updated = execute_query(
        """
        UPDATE vc_audit_profiles
        SET name = ?, channel_id = ?, role_id = ?
        WHERE id = ?
        """,
        (name, channel_id, role_id, preset_id),
        return_rowcount=True,
    )
    return bool(updated and int(updated) > 0)


def delete_vc_preset(preset_id: int) -> bool:
    deleted = execute_query(
        "DELETE FROM vc_audit_profiles WHERE id = ?",
        (preset_id,),
        return_rowcount=True,
    )
    return bool(deleted and int(deleted) > 0)




def validate_voice_user_limit(limit: int) -> int:
    """Validates that a room user limit is an integer between 0 and 99."""
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError(f"User limit must be an integer, got {type(limit).__name__}")
    if limit < 0 or limit > 99:
        raise ValueError(f"User limit must be between 0 and 99 (0 for unlimited), got {limit}")
    return limit


def normalize_legacy_user_limit(raw_limit: any, context: str = "") -> int:
    """
    Safely normalizes legacy or unconstrained user limits from the database.
    Logs a warning if normalization is needed so corrupt data is visible to operators.
    """
    try:
        limit_val = int(raw_limit)
        if 0 <= limit_val <= 99:
            return limit_val
        logger.warning(
            f"Normalizing out-of-range legacy user_limit {limit_val} to 0 (unlimited) [{context}]"
        )
        return 0
    except (ValueError, TypeError):
        logger.warning(
            f"Normalizing malformed legacy user_limit {raw_limit!r} to 0 (unlimited) [{context}]"
        )
        return 0


def save_temp_voice_hub(
    guild_id: int,
    hub_channel_id: int,
    category_id: int,
    interface_channel_id: int = 0,
    channel_name_template: str = "🔊 {name}'s Room",
    default_limit: int = 0,
    allowed_role_id: int = 0,
    profile_id: int = 1
) -> bool:
    """Creates or updates a Join-to-Create Hub configuration keyed by its generator channel."""
    validated_limit = validate_voice_user_limit(default_limit)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    existing = get_temp_voice_hub_by_channel(hub_channel_id)
    if existing:
        execute_query("""
            UPDATE temp_voice_hubs
            SET guild_id = ?, category_id = ?, interface_channel_id = ?,
                channel_name_template = ?, default_limit = ?, allowed_role_id = ?, profile_id = ?
            WHERE hub_channel_id = ?
        """, (guild_id, category_id, interface_channel_id, channel_name_template, validated_limit, allowed_role_id, profile_id, hub_channel_id))
    else:
        execute_query("""
            INSERT INTO temp_voice_hubs (guild_id, hub_channel_id, category_id, interface_channel_id, allowed_role_id, profile_id, channel_name_template, default_limit, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (guild_id, hub_channel_id, category_id, interface_channel_id, allowed_role_id, profile_id, channel_name_template, validated_limit, now))
    return True


def get_temp_voice_hub(guild_id: int) -> dict:
    """Retrieves the first Join-to-Create Hub configuration for a guild."""
    res = execute_query("SELECT * FROM temp_voice_hubs WHERE guild_id = ? ORDER BY id ASC LIMIT 1", (guild_id,), fetch_one=True)
    return dict(res) if res else {}


def get_all_temp_voice_hubs(guild_id: Optional[int] = None) -> list:
    """Retrieves all configured Join-to-Create Hubs for a guild."""
    if guild_id:
        rows = execute_query("SELECT * FROM temp_voice_hubs WHERE guild_id = ? ORDER BY id ASC", (guild_id,), fetch_all=True) or []
    else:
        rows = execute_query("SELECT * FROM temp_voice_hubs ORDER BY id ASC", fetch_all=True) or []
    return [dict(r) for r in rows if isinstance(r, dict)]


def get_temp_voice_hub_by_channel(hub_channel_id: int) -> dict:
    """Retrieves the hub configuration matching a specific generator channel ID."""
    res = execute_query("SELECT * FROM temp_voice_hubs WHERE hub_channel_id = ?", (hub_channel_id,), fetch_one=True)
    return dict(res) if res else {}


def delete_temp_voice_hub_by_channel(hub_channel_id: int) -> bool:
    """Deletes a specific generator hub configuration."""
    execute_query("DELETE FROM temp_voice_hubs WHERE hub_channel_id = ?", (hub_channel_id,))
    return True


def delete_temp_voice_hub(guild_id: int) -> bool:
    """Deletes all Join-to-Create Hub configurations for a guild."""
    execute_query("DELETE FROM temp_voice_hubs WHERE guild_id = ?", (guild_id,))
    return True


def save_user_voice_preset(
    user_id: int,
    custom_template: str = "",
    default_limit: int = 0,
    default_privacy: str = "open"
) -> bool:
    """Saves or updates a member's personal temporary voice channel preferences."""
    validated_limit = validate_voice_user_limit(default_limit)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    existing = get_user_voice_preset(user_id)
    if existing:
        execute_query("""
            UPDATE temp_voice_user_presets
            SET custom_template = ?, default_limit = ?, default_privacy = ?, updated_at = ?
            WHERE user_id = ?
        """, (custom_template, validated_limit, default_privacy, now, user_id))
    else:
        execute_query("""
            INSERT INTO temp_voice_user_presets (user_id, custom_template, default_limit, default_privacy, updated_at)
            VALUES (?, ?, ?, ?, ?)
        """, (user_id, custom_template, validated_limit, default_privacy, now))
    return True


def get_user_voice_preset(user_id: int) -> dict:
    """Retrieves a member's personal voice preset preferences."""
    res = execute_query("SELECT * FROM temp_voice_user_presets WHERE user_id = ?", (user_id,), fetch_one=True)
    return dict(res) if res else {}


def register_active_temp_channel(
    channel_id: int,
    guild_id: int,
    owner_id: int,
    hub_id: int = 0,
    is_locked: int = 0,
    is_hidden: int = 0
) -> bool:
    """Registers a newly spawned temporary voice channel in the database."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    execute_query("""
        INSERT INTO active_temp_channels (channel_id, guild_id, owner_id, hub_id, is_locked, is_hidden, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (channel_id, guild_id, owner_id, hub_id, is_locked, is_hidden, now))
    return True


def get_active_temp_channel(channel_id: int) -> dict:
    """Fetches details of an active temporary voice channel."""
    res = execute_query("SELECT * FROM active_temp_channels WHERE channel_id = ?", (channel_id,), fetch_one=True)
    return dict(res) if res else {}


def remove_active_temp_channel(channel_id: int) -> bool:
    """Removes a destroyed temporary voice channel from tracking."""
    execute_query("DELETE FROM active_temp_channels WHERE channel_id = ?", (channel_id,))
    return True


def get_all_active_temp_channels(guild_id: Optional[int] = None) -> list:
    """Returns all currently tracked active temporary voice channels."""
    if guild_id:
        rows = execute_query("SELECT * FROM active_temp_channels WHERE guild_id = ?", (guild_id,), fetch_all=True) or []
    else:
        rows = execute_query("SELECT * FROM active_temp_channels", fetch_all=True) or []
    return [dict(r) for r in rows if isinstance(r, dict)]


def update_active_temp_channel_owner(channel_id: int, new_owner_id: int) -> bool:
    """Updates the owner user ID of an active temporary voice channel."""
    updated = execute_query(
        "UPDATE active_temp_channels SET owner_id = ? WHERE channel_id = ?",
        (new_owner_id, channel_id),
        return_rowcount=True
    )
    return bool(updated and int(updated) > 0)


def update_active_temp_channel_state(
    channel_id: int,
    is_locked: Optional[bool] = None,
    is_hidden: Optional[bool] = None
) -> bool:
    """Updates the locked and/or hidden state flags of an active temporary voice channel."""
    if is_locked is not None and is_hidden is not None:
        execute_query("UPDATE active_temp_channels SET is_locked = ?, is_hidden = ? WHERE channel_id = ?", (1 if is_locked else 0, 1 if is_hidden else 0, channel_id))
    elif is_locked is not None:
        execute_query("UPDATE active_temp_channels SET is_locked = ? WHERE channel_id = ?", (1 if is_locked else 0, channel_id))
    elif is_hidden is not None:
        execute_query("UPDATE active_temp_channels SET is_hidden = ? WHERE channel_id = ?", (1 if is_hidden else 0, channel_id))
    return True
