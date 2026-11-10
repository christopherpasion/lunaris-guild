import sqlite3
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional
from db.connection import execute_query, transaction, DB_PATH, IS_POSTGRES
from db.settings import get_setting, set_setting

logger = logging.getLogger("Database")


def get_game_profile(profile_id: int) -> Optional[dict]:
    """
    Fetches a specific game profile by its ID.
    Returns None if the profile does not exist. Caller must not silently default to profile 1.
    """
    try:
        row = execute_query("SELECT * FROM game_profiles WHERE id = ?", (profile_id,), fetch_one=True)
        if row:
            return dict(row)
    except Exception as e:
        logger.warning(f"Error fetching game profile id={profile_id}: {e}")
    return None


def get_active_game_profile() -> dict:
    try:
        row = execute_query("SELECT * FROM game_profiles WHERE is_active = 1 ORDER BY id ASC LIMIT 1", fetch_one=True)
        if not row:
            row = execute_query("SELECT * FROM game_profiles ORDER BY id ASC LIMIT 1", fetch_one=True)
        if row:
            return dict(row)
    except Exception as e:
        logger.warning(f"Error fetching active game profile: {e}")

    return {"id": 1, "name": "Ragnarok: The New World", "panel_title": "⚔️ Lunaris Onboarding", "instructions": "Click Fill Form", "enable_picture": True, "sheet_tab_name": "Roster", "is_active": True}


def get_profile_fields(profile_id: int) -> list:
    rows = execute_query("SELECT * FROM profile_fields WHERE profile_id = ? ORDER BY display_order ASC LIMIT 5", (profile_id,), fetch_all=True)
    if not rows:
        return [
            {"field_key": "ign", "field_label": "In-Game Name (IGN)", "placeholder": "e.g. meowi", "is_required": True},
            {"field_key": "current_class", "field_label": "Current Class", "placeholder": "e.g. Lord Knight", "is_required": True}
        ]
    return rows


def get_all_game_profiles() -> list:
    rows = execute_query("SELECT * FROM game_profiles ORDER BY id ASC", fetch_all=True)
    if not rows:
        return [
            {"id": 1, "name": "Ragnarok: The New World", "panel_title": "⚔️ Lunaris Onboarding", "instructions": "Click Fill Form", "enable_picture": True, "is_active": True},
            {"id": 2, "name": "General Guild", "panel_title": "🛡️ Lunaris Community Onboarding", "instructions": "Click Fill Form", "enable_picture": False, "is_active": False}
        ]
    return rows


def set_active_game_profile(profile_id: int) -> dict:
    """
    Atomically transitions the active game profile inside a single transaction.
    Verifies target profile_id exists before updating so game_profiles never ends up with zero or multiple active rows.
    """
    try:
        with transaction() as cursor:
            cursor.execute("SELECT id FROM game_profiles WHERE id = ?", (profile_id,))
            target = cursor.fetchone()
            if not target:
                logger.warning("Cannot activate non-existent game_profile id=%s", profile_id)
            else:
                cursor.execute(
                    "UPDATE game_profiles SET is_active = CASE WHEN id = ? THEN 1 ELSE 0 END",
                    (profile_id,),
                )
    except Exception as e:
        logger.warning(f"Error setting active game profile {profile_id}: {e}")

    return get_active_game_profile()


def update_game_profile_role(profile_id: int, enable_role: bool = True, assigned_role_id: int = 0):
    execute_query("""
        UPDATE game_profiles
        SET enable_role = ?, assigned_role_id = ?
        WHERE id = ?
    """, (1 if enable_role else 0, assigned_role_id, profile_id))


def update_game_profile_details(profile_id: int, name: str, panel_title: str, instructions: str, sheet_tab_name: str) -> dict:
    execute_query("""
        UPDATE game_profiles
        SET name = ?, panel_title = ?, instructions = ?, sheet_tab_name = ?
        WHERE id = ?
    """, (name, panel_title, instructions, sheet_tab_name, profile_id))
    return execute_query("SELECT * FROM game_profiles WHERE id = ?", (profile_id,), fetch_one=True) or {}


def create_game_profile(name: str, panel_title: str, instructions: str, enable_picture: bool = True, sheet_tab_name: str = "Roster") -> dict:
    try:
        with transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO game_profiles (name, panel_title, instructions, enable_picture, enable_role, assigned_role_id, sheet_tab_name, is_active)
                VALUES (?, ?, ?, ?, 0, 0, ?, 0)
                """,
                (name, panel_title, instructions, 1 if enable_picture else 0, sheet_tab_name),
            )
            profile_id = cursor.lastrowid
            if profile_id:
                cursor.execute(
                    """
                    INSERT INTO profile_fields (profile_id, field_key, field_label, placeholder, is_required, display_order)
                    VALUES (?, 'ign', 'In-Game Name (IGN)', 'e.g. your IGN', 1, 1)
                    """,
                    (profile_id,),
                )
                cursor.execute("SELECT * FROM game_profiles WHERE id = ?", (profile_id,))
                row = cursor.fetchone()
                return dict(row) if row else {}
    except Exception as e:
        logger.warning("Error creating game profile %s: %s", name, e)
    return {}


def get_class_roles_enabled(profile_id: int = 1) -> bool:
    """Returns True if class roles are enabled for this game profile (default True)."""
    val = get_setting(f"class_roles_enabled_{profile_id}", "true")
    return val.lower() == "true"


def set_class_roles_enabled(profile_id: int, enabled: bool) -> bool:
    """Sets class roles enabled state."""
    set_setting(f"class_roles_enabled_{profile_id}", "true" if enabled else "false")
    return True


def get_guild_division_roles(guild_id: int) -> dict:
    """Returns dict with division role IDs, custom names, and sheet tabs for a guild."""
    elite_id = get_setting(f"guild_{guild_id}_elite_role_id", "0")
    sub_id = get_setting(f"guild_{guild_id}_sub_role_id", "0")
    div1_name = get_setting(f"guild_{guild_id}_div1_name", "Elite")
    div1_tab = get_setting(f"guild_{guild_id}_div1_tab", "Elite")
    div2_name = get_setting(f"guild_{guild_id}_div2_name", "Sub")
    div2_tab = get_setting(f"guild_{guild_id}_div2_tab", "Sub")
    return {
        "elite_role_id": int(elite_id) if elite_id.isdigit() else 0,
        "sub_role_id": int(sub_id) if sub_id.isdigit() else 0,
        "div1_name": div1_name,
        "div1_tab": div1_tab,
        "div2_name": div2_name,
        "div2_tab": div2_tab
    }


def set_guild_division_roles(
    guild_id: int,
    elite_role_id: int,
    sub_role_id: int,
    div1_name: str = "Elite",
    div1_tab: str = "Elite",
    div2_name: str = "Sub",
    div2_tab: str = "Sub"
) -> bool:
    """Saves custom division role IDs, names, and sheet tabs for a guild."""
    set_setting(f"guild_{guild_id}_elite_role_id", str(elite_role_id))
    set_setting(f"guild_{guild_id}_sub_role_id", str(sub_role_id))
    set_setting(f"guild_{guild_id}_div1_name", div1_name)
    set_setting(f"guild_{guild_id}_div1_tab", div1_tab)
    set_setting(f"guild_{guild_id}_div2_name", div2_name)
    set_setting(f"guild_{guild_id}_div2_tab", div2_tab)
    return True


def get_class_role_mappings(profile_id: int = 1) -> dict:
    """Returns dict of class_name (lower) to role_id for a given game profile."""
    rows = execute_query("SELECT class_name, role_id FROM game_class_roles WHERE profile_id = ?", (profile_id,), fetch_all=True) or []
    mappings = {}
    for r in rows:
        if isinstance(r, dict):
            mappings[r["class_name"].lower()] = r["role_id"]
    return mappings


def set_class_role_mapping(profile_id: int, class_name: str, role_id: int) -> bool:
    """Inserts or updates a class to role mapping."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    clean_class = class_name.strip()
    execute_query("""
        INSERT INTO game_class_roles (profile_id, class_name, role_id, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(profile_id, class_name) DO UPDATE SET role_id = EXCLUDED.role_id, created_at = EXCLUDED.created_at
    """, (profile_id, clean_class, role_id, now))
    return True


def delete_class_role_mapping(profile_id: int, class_name: str) -> bool:
    """Deletes a class role mapping."""
    execute_query("DELETE FROM game_class_roles WHERE profile_id = ? AND LOWER(class_name) = LOWER(?)", (profile_id, class_name.strip()))
    return True
