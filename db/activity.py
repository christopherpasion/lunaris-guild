import math
import logging
from datetime import datetime, timezone
from typing import Optional, List
from db.connection import execute_query, transaction, DatabaseError
from db.members import get_member_by_user_id, get_all_approved_members

logger = logging.getLogger("Database")


def save_attendance_event_log(
    event_title: str,
    event_type: str,
    event_date: str,
    event_time: str,
    host: str,
    message_id: int,
    log_entries: list,
) -> int:
    """Atomically saves an attendance event record and its individual attendee logs in a single transaction."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            INSERT INTO attendance_events (event_title, event_type, event_date, event_time, host, message_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (event_title, event_type, event_date, event_time, host, message_id, now),
        )
        event_id = cursor.lastrowid
        if not event_id:
            raise DatabaseError("Failed to obtain attendance_events row ID")

        for entry in log_entries or []:
            cursor.execute(
                """
                INSERT INTO attendance_logs (event_id, user_id, discord_name, ign, status, squad_officer, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    entry.get("user_id", 0),
                    entry.get("discord_name", ""),
                    entry.get("ign", ""),
                    entry.get("status", "Accepted"),
                    entry.get("squad_officer", ""),
                    now,
                ),
            )
    return int(event_id)


def calculate_xp_for_level(level: int) -> int:
    """Returns cumulative XP needed to reach a given level (Level 1 = 0 XP)."""
    if level <= 1:
        return 0
    return 100 * ((level - 1) ** 2)


def calculate_level_from_xp(xp: int) -> int:
    """Calculates level from total XP using the formula: Level = 1 + floor(sqrt(xp / 100))."""
    if xp <= 0:
        return 1
    return int(math.isqrt(xp // 100)) + 1


def get_level_progress(xp: int) -> dict:
    """Calculates detailed level progress metrics (current level, base XP, next XP, progress percent)."""
    level = calculate_level_from_xp(xp)
    base_xp = calculate_xp_for_level(level)
    next_xp = calculate_xp_for_level(level + 1)
    needed = next_xp - base_xp
    current_progress = xp - base_xp
    percent = round((current_progress / needed) * 100, 1) if needed > 0 else 100.0
    return {
        "level": level,
        "xp": xp,
        "base_xp": base_xp,
        "next_xp": next_xp,
        "current_progress": current_progress,
        "needed_for_next": needed,
        "percent": min(100.0, max(0.0, percent)),
    }


def add_text_xp(user_id: int, guild_id: int, xp_amount: int = 20) -> dict:
    """
    Atomically awards text EXP to a user, increments message count, and updates level.
    Returns dict with updated stats and 'leveled_up' boolean.
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    initial_level = calculate_level_from_xp(xp_amount)

    with transaction() as cursor:
        cursor.execute(
            """
            INSERT INTO member_activity (
                user_id, guild_id, xp, level, messages_count, voice_minutes,
                last_message_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 1, 0, ?, ?, ?)
            ON CONFLICT(user_id, guild_id) DO UPDATE SET
                xp = member_activity.xp + excluded.xp,
                messages_count = member_activity.messages_count + 1,
                last_message_at = excluded.last_message_at,
                updated_at = excluded.updated_at
            """,
            (user_id, guild_id, xp_amount, initial_level, now_str, now_str, now_str),
        )
        cursor.execute(
            "SELECT xp, level, messages_count, voice_minutes FROM member_activity WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id),
        )
        row = cursor.fetchone()
        if not row:
            raise DatabaseError(f"Failed to read back member_activity for user_id={user_id}, guild_id={guild_id}")

        new_xp = int(row["xp"] or 0)
        old_level = int(row["level"] or 1)
        new_msgs = int(row["messages_count"] or 1)
        voice_mins = int(row["voice_minutes"] or 0)
        new_level = calculate_level_from_xp(new_xp)
        is_first_insert = new_msgs == 1 and voice_mins == 0 and new_xp == xp_amount
        leveled_up = False if is_first_insert else (new_level > old_level)

        if new_level != old_level:
            cursor.execute(
                "UPDATE member_activity SET level = ? WHERE user_id = ? AND guild_id = ?",
                (new_level, user_id, guild_id),
            )

    return {
        "user_id": user_id,
        "guild_id": guild_id,
        "xp": new_xp,
        "level": new_level,
        "messages_count": new_msgs,
        "voice_minutes": voice_mins,
        "leveled_up": leveled_up,
    }


def add_member_xp(user_id: int, guild_id: int, xp: int, is_message: bool = True, display_name: str = "") -> tuple:
    """Wrapper matching leveling cog signature returning (leveled_up: bool, new_level: int)."""
    res = add_text_xp(user_id=user_id, guild_id=guild_id, xp_amount=xp)
    return res.get("leveled_up", False), res.get("level", 1)


def add_voice_xp_batch(records: list) -> int:
    """
    Atomically batch-awards voice EXP to multiple users in a single transaction.
    Each item in records is a tuple: (user_id, guild_id, xp_amount, minutes)
    """
    if not records:
        return 0
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    updated_count = 0
    with transaction() as cursor:
        for u_id, g_id, xp_gain, mins in records:
            initial_level = calculate_level_from_xp(xp_gain)
            cursor.execute(
                """
                INSERT INTO member_activity (
                    user_id, guild_id, xp, level, messages_count, voice_minutes,
                    last_voice_tick_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)
                ON CONFLICT(user_id, guild_id) DO UPDATE SET
                    xp = member_activity.xp + excluded.xp,
                    voice_minutes = member_activity.voice_minutes + excluded.voice_minutes,
                    last_voice_tick_at = excluded.last_voice_tick_at,
                    updated_at = excluded.updated_at
                """,
                (u_id, g_id, xp_gain, initial_level, mins, now_str, now_str, now_str),
            )
            cursor.execute(
                "SELECT xp, level FROM member_activity WHERE user_id = ? AND guild_id = ?",
                (u_id, g_id),
            )
            row = cursor.fetchone()
            if row:
                new_xp = int(row["xp"] or 0)
                old_level = int(row["level"] or 1)
                new_level = calculate_level_from_xp(new_xp)
                if new_level != old_level:
                    cursor.execute(
                        "UPDATE member_activity SET level = ? WHERE user_id = ? AND guild_id = ?",
                        (new_level, u_id, g_id),
                    )
            updated_count += 1
    return updated_count


def get_member_activity(user_id: int, guild_id: int) -> dict:
    """Fetches user activity record enriched with their server rank number and IGN."""
    row = execute_query(
        "SELECT * FROM member_activity WHERE user_id = ? AND guild_id = ?",
        (user_id, guild_id),
        fetch_one=True,
    )
    if not row:
        mem = get_member_by_user_id(user_id)
        return {
            "user_id": user_id,
            "guild_id": guild_id,
            "xp": 0,
            "level": 1,
            "messages_count": 0,
            "voice_minutes": 0,
            "voice_hours": 0.0,
            "rank": "-",
            "ign": mem.get("ign", "N/A") if mem else f"User #{user_id}",
            "class": mem.get("current_class", "N/A") if mem else "N/A",
            "username": mem.get("username", "") if mem else f"ID: {user_id}",
            "progress": get_level_progress(0),
        }
    item = dict(row)
    rank_row = execute_query(
        "SELECT COUNT(*) as higher_count FROM member_activity WHERE guild_id = ? AND xp > ?",
        (guild_id, item.get("xp", 0)),
        fetch_one=True,
    )
    higher_cnt = rank_row.get("higher_count", 0) if rank_row else 0
    item["rank"] = higher_cnt + 1
    item["progress"] = get_level_progress(int(item.get("xp", 0)))
    item["voice_hours"] = round(int(item.get("voice_minutes", 0)) / 60.0, 1)

    mem = get_member_by_user_id(user_id)
    if mem:
        item["ign"] = mem.get("ign", "N/A")
        item["class"] = mem.get("current_class", "N/A")
        item["username"] = mem.get("username", "")
    else:
        item["ign"] = f"User #{user_id}"
        item["class"] = "N/A"
        item["username"] = f"ID: {user_id}"
    return item


def get_guild_leaderboard(guild_id: Optional[int] = None, limit: int = 100) -> list:
    """Returns top guild members sorted by XP descending with progress and member details."""
    if guild_id:
        rows = execute_query(
            "SELECT * FROM member_activity WHERE guild_id = ? ORDER BY xp DESC LIMIT ?",
            (guild_id, limit),
            fetch_all=True,
        ) or []
    else:
        rows = execute_query(
            "SELECT * FROM member_activity ORDER BY xp DESC LIMIT ?",
            (limit,),
            fetch_all=True,
        ) or []

    leaderboard = []
    # Preload member maps to avoid N+1 database queries
    all_approved = get_all_approved_members() or []
    approved_by_uid = {}
    for m in all_approved:
        uid = m.get("user_id")
        if uid and uid not in approved_by_uid:
            approved_by_uid[int(uid)] = m

    prof_rows = execute_query(
        "SELECT user_id, ign, game_class FROM member_profiles WHERE ign IS NOT NULL AND TRIM(ign) != ''",
        fetch_all=True,
    ) or []
    prof_by_uid = {int(pr["user_id"]): pr for pr in prof_rows if pr.get("user_id")}

    for idx, r in enumerate(rows, 1):
        item = dict(r)
        u_id = int(item.get("user_id", 0) or 0)
        item["rank"] = idx
        item["progress"] = get_level_progress(int(item.get("xp", 0)))
        item["voice_hours"] = round(int(item.get("voice_minutes", 0)) / 60.0, 1)

        prof = prof_by_uid.get(u_id)
        app_mem = approved_by_uid.get(u_id)
        if prof and prof.get("ign"):
            item["ign"] = str(prof["ign"]).strip()
            item["class"] = prof.get("game_class") or (app_mem.get("current_class") if app_mem else "N/A") or "N/A"
            item["username"] = (app_mem.get("username") if app_mem else "") or ""
            notes_val = (app_mem.get("notes") if app_mem else "") or ""
            item["division"] = "Elite" if "Elite" in notes_val else ("Sub" if "Sub" in notes_val else "Member")
        elif app_mem:
            item["ign"] = app_mem.get("ign", "N/A")
            item["class"] = app_mem.get("current_class", "N/A")
            item["username"] = app_mem.get("username", "")
            item["division"] = "Elite" if "Elite" in (app_mem.get("notes") or "") else ("Sub" if "Sub" in (app_mem.get("notes") or "") else "Member")
        else:
            mem = get_member_by_user_id(u_id)
            if mem:
                item["ign"] = mem.get("ign", "N/A")
                item["class"] = mem.get("current_class", "N/A")
                item["username"] = mem.get("username", "")
                item["division"] = "Elite" if "Elite" in (mem.get("notes") or "") else ("Sub" if "Sub" in (mem.get("notes") or "") else "Member")
            else:
                item["ign"] = f"User #{u_id}"
                item["class"] = "N/A"
                item["username"] = f"ID: {u_id}"
                item["division"] = "Member"
        leaderboard.append(item)
    return leaderboard


def get_inactive_members(guild_id: Optional[int] = None, days: int = 30) -> list:
    """Returns approved members with no activity in the last `days` days (scoped by guild_id when provided)."""
    approved = get_all_approved_members() or []
    if not approved:
        return []
    inactive = []
    now = datetime.now()
    scoped_guild_id = int(guild_id) if guild_id is not None and int(guild_id) > 0 else None

    if scoped_guild_id is not None:
        all_rows = execute_query(
            "SELECT * FROM member_activity WHERE guild_id = ?",
            (scoped_guild_id,),
            fetch_all=True,
        ) or []
    else:
        all_rows = execute_query(
            "SELECT * FROM member_activity ORDER BY updated_at ASC",
            fetch_all=True,
        ) or []

    activity_by_uid = {}
    for row in all_rows:
        try:
            activity_by_uid[int(row["user_id"])] = row
        except (KeyError, TypeError, ValueError):
            pass

    for mem in approved:
        u_id = int(mem.get("user_id", 0) or 0)
        act = activity_by_uid.get(u_id)
        if not act:
            mem_dict = dict(mem)
            mem_dict["last_active"] = "Never"
            mem_dict["days_inactive"] = 999
            inactive.append(mem_dict)
        else:
            last_msg = act.get("last_message_at") or ""
            last_vc = act.get("last_voice_tick_at") or ""
            latest_str = max(last_msg, last_vc, act.get("updated_at") or "")
            if latest_str:
                try:
                    latest_dt = datetime.strptime(latest_str[:19], "%Y-%m-%d %H:%M:%S")
                    diff_days = (now - latest_dt).days
                    if diff_days >= days:
                        mem_dict = dict(mem)
                        mem_dict["last_active"] = latest_str
                        mem_dict["days_inactive"] = diff_days
                        inactive.append(mem_dict)
                except Exception:
                    pass
    return inactive
