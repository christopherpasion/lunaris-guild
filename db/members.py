import re
import json
import uuid
import sqlite3
import logging
from datetime import datetime, timezone
from typing import Optional, List, Dict, Union, Any
from db.connection import execute_query, transaction, DatabaseError, DB_PATH, IS_POSTGRES, get_sqlite_db_path
from db.settings import set_setting, get_setting

logger = logging.getLogger("Database")


def save_application(
    user_id: int,
    username: str,
    ign: str,
    current_class: str,
    alt_class: str,
    title: str,
    gears: str,
    ticket_channel_id: int,
    game_profile_name: str = "General Guild",
    field_data: dict = None,
    profile_id: Optional[int] = None,
) -> int:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    field_data_json = json.dumps(field_data or {})

    app_id = execute_query(
        """
        INSERT INTO applications (user_id, username, ign, current_class, alt_class, title, gears, ticket_channel_id, status, created_at, updated_at, game_profile_name, field_data, profile_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
        """,
        (user_id, username, ign, current_class, alt_class, title, gears, ticket_channel_id, now, now, game_profile_name, field_data_json, profile_id),
        return_lastrowid=True,
        raise_on_error=True,
    )
    if not app_id:
        raise DatabaseError("Failed to insert application record into applications table")
    return int(app_id)


def get_application_by_id(app_id: int) -> Optional[dict]:
    """Fetches a single application by exact ID."""
    row = execute_query("SELECT * FROM applications WHERE id = ?", (app_id,), fetch_one=True)
    return dict(row) if row else None


def get_pending_application_by_channel(ticket_channel_id: int) -> Optional[dict]:
    """Fetches the latest pending application in a specific ticket channel."""
    row = execute_query(
        "SELECT * FROM applications WHERE ticket_channel_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
        (ticket_channel_id,),
        fetch_one=True,
    )
    return dict(row) if row else None


def claim_application_for_review(app_id: int, reviewer_id: int, officer_name: str) -> Optional[dict]:
    """
    Atomically transitions an application from 'pending' to 'reviewing'.
    Generates a unique claim_token and binds reviewer_id.
    Guarantees that only one officer can claim the application.
    Returns the updated application dict (including claim_token and reviewer_id),
    or None if the application was not in 'pending' status.
    """
    if not reviewer_id or int(reviewer_id) <= 0:
        raise ValueError("Valid positive reviewer_id is mandatory for claiming an application.")
    claim_token = str(uuid.uuid4())
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE applications
            SET status = 'reviewing',
                approved_by = ?,
                reviewer_id = ?,
                claim_token = ?,
                claimed_at = ?,
                updated_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (officer_name, int(reviewer_id), claim_token, now, now, app_id),
        )
        if cursor.rowcount == 0:
            return None
        cursor.execute("SELECT * FROM applications WHERE id = ?", (app_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def finalize_application_approval(app_id: int, reviewer_id: int, claim_token: str, officer_name: str) -> Optional[dict]:
    """
    Transitions an application from 'reviewing' to 'approved'.
    Requires exact claim_token and reviewer_id match.
    Fails if the claim does not match the active review session.
    """
    if not claim_token:
        raise ValueError("claim_token is mandatory for application finalization")
    if not reviewer_id or int(reviewer_id) <= 0:
        raise ValueError("Valid positive reviewer_id is mandatory for application finalization")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE applications
            SET status = 'approved',
                approved_by = ?,
                reviewer_id = ?,
                approved_at = ?,
                updated_at = ?
            WHERE id = ?
              AND status = 'reviewing'
              AND claim_token = ?
              AND reviewer_id = ?
            """,
            (officer_name, int(reviewer_id), now, now, app_id, claim_token, int(reviewer_id)),
        )
        if cursor.rowcount == 0:
            return None
        cursor.execute("SELECT * FROM applications WHERE id = ?", (app_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def release_application_claim(app_id: int, reviewer_id: int, claim_token: str) -> bool:
    """
    Reverts an application from 'reviewing' back to 'pending' if onboarding operations fail,
    allowing safe retry without leaving the application permanently stuck.
    Requires exact claim_token and reviewer_id match.
    """
    if not claim_token:
        raise ValueError("claim_token is mandatory to release an application claim")
    if not reviewer_id or int(reviewer_id) <= 0:
        raise ValueError("Valid positive reviewer_id is mandatory to release an application claim")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE applications
            SET status = 'pending',
                approved_by = '',
                reviewer_id = 0,
                claim_token = '',
                claimed_at = '',
                updated_at = ?
            WHERE id = ?
              AND status = 'reviewing'
              AND claim_token = ?
              AND reviewer_id = ?
            """,
            (now, app_id, claim_token, int(reviewer_id)),
        )
        return cursor.rowcount > 0


def update_screenshot(ticket_channel_id: int, screenshot_url: str, app_id: Optional[int] = None) -> bool:
    """
    Updates the gear screenshot URL for a pending application.
    If app_id is provided, updates by exact ID. Otherwise updates the latest pending application in the channel.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if app_id is not None:
        rc = execute_query(
            "UPDATE applications SET screenshot_url = ?, updated_at = ? WHERE id = ? AND status IN ('pending', 'reviewing')",
            (screenshot_url, now, app_id),
            return_rowcount=True,
        )
    else:
        row = execute_query(
            "SELECT id FROM applications WHERE ticket_channel_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
            (ticket_channel_id,),
            fetch_one=True,
        )
        if not row or not row.get("id"):
            return False
        rc = execute_query(
            "UPDATE applications SET screenshot_url = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
            (screenshot_url, now, row["id"]),
            return_rowcount=True,
        )
    return bool(rc and rc > 0)


def reject_application_by_id(app_id: int, reviewer_id: int, rejected_by: str) -> Optional[dict]:
    """
    Atomically transitions an application from 'pending' to 'rejected'.
    Rejection is permitted ONLY when the application is in 'pending' status.
    If the application is currently in 'reviewing' (or already decided),
    this operation is rejected, preventing concurrent races while another officer
    is performing approval operations.
    """
    if not reviewer_id or int(reviewer_id) <= 0:
        raise ValueError("Valid positive reviewer_id is mandatory for rejecting an application.")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE applications
            SET status = 'rejected',
                approved_by = ?,
                reviewer_id = ?,
                approved_at = ?,
                claim_token = '',
                updated_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (rejected_by, int(reviewer_id), now, now, app_id),
        )
        if cursor.rowcount == 0:
            return None
        cursor.execute("SELECT * FROM applications WHERE id = ?", (app_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def admin_force_release_claim(
    app_id: int,
    admin_user_id: int,
    admin_name: str = "",
    reason: str = "",
    *,
    admin_username: str = "",
    reconciled_roles_revoked: bool = False,
    is_administrator: Optional[bool] = None,
    admin_member: Any = None,
    guild: Any = None,
    applicant_member: Any = None,
    applicant_confirmed_left: bool = False,
) -> tuple[bool, str]:
    """
    Privileged administrative recovery tool for stranded claims (e.g. process crash mid-review).
    Enforces independent administrator authorization, records in security_audit_logs,
    verifies that no unresolved privileged roles remain on the applicant,
    and requires verified side-effect reconciliation (reconciled_roles_revoked=True)
    before returning application to 'pending'. Fail-closed on missing or inconsistent context.
    """
    effective_name = admin_name or admin_username or f"Admin_{admin_user_id}"

    # 1. Independent administrator authorization check - fail closed
    if admin_member is None:
        return False, "Unauthorized: Missing administrative authorization context (verified admin_member is required)."

    if int(getattr(admin_member, "id", 0)) != int(admin_user_id):
        return False, "Unauthorized: Administrator identity mismatch between admin_member and admin_user_id."

    perms = getattr(admin_member, "guild_permissions", None)
    if not perms or not getattr(perms, "administrator", False):
        return False, "Unauthorized: Discord member does not possess verified Administrator permissions."

    # 2. Guild context validation
    target_guild = guild or getattr(admin_member, "guild", None)
    if target_guild is None:
        return False, "Authorization error: Missing verified guild context."

    admin_guild = getattr(admin_member, "guild", None)
    if admin_guild is not None and guild is not None:
        admin_gid = getattr(admin_guild, "id", None)
        target_gid = getattr(target_guild, "id", None)
        if admin_gid is not None and target_gid is not None and admin_gid != target_gid:
            return False, "Authorization error: Administrator does not belong to the target guild."

    if not reconciled_roles_revoked:
        return False, "Reconciliation required: Must confirm that any assigned Discord roles have been verified or revoked before releasing claim."
    if not reason or not reason.strip():
        return False, "Audit reason is required for administrative force-release."

    # 3. Application existence and reviewing state check
    app = get_application_by_id(app_id)
    if not app:
        return False, f"Application #{app_id} does not exist."

    if app.get("status") != "reviewing":
        return False, f"Application #{app_id} is not currently in 'reviewing' status."

    if app.get("guild_id") and int(app.get("guild_id")) != int(getattr(target_guild, "id", 0)):
        return False, "Guild mismatch: Application belongs to a different guild."

    # 4. Side-effect verification: Check if applicant in guild still holds privileged member roles
    applicant_uid = app.get("user_id")
    if applicant_uid:
        applicant = applicant_member or target_guild.get_member(int(applicant_uid))
        if applicant is None and not applicant_confirmed_left:
            return False, "Reconciliation failed: Unable to verify applicant member state in guild cache. Caller must provide verified applicant_member or confirm applicant left guild."

        if applicant and hasattr(applicant, "roles"):
            import config
            ronw_role_id = getattr(config, "MEMBER_RONW_ROLE_ID", 1526892371487227924)
            romc_role_id = getattr(config, "MEMBER_ROMC_ROLE_ID", 1340143822113476650)
            held_ids = {r.id for r in getattr(applicant, "roles", []) if hasattr(r, "id")}
            privileged_held = []
            if ronw_role_id and ronw_role_id in held_ids:
                privileged_held.append("RONW Member")
            if romc_role_id and romc_role_id in held_ids:
                privileged_held.append("ROMC Member")
            if privileged_held:
                return False, f"Unresolved privileged roles ({', '.join(privileged_held)}) detected on applicant {applicant}. Revoke privileged member roles before releasing claim."

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            """
            UPDATE applications
            SET status = 'pending',
                approved_by = '',
                reviewer_id = 0,
                claim_token = '',
                claimed_at = '',
                notes = notes || '\n[Claim Force-Released by Admin ' || ? || ' (' || ? || '): ' || ? || ']',
                updated_at = ?
            WHERE id = ? AND status = 'reviewing'
            """,
            (effective_name, int(admin_user_id), reason, now, app_id),
        )
        if cursor.rowcount == 0:
            return False, f"Application #{app_id} is not currently in 'reviewing' status."

        cursor.execute(
            """
            INSERT INTO security_audit_logs (event_type, user_id, user_name, details, created_at)
            VALUES ('ADMIN_CLAIM_FORCE_RELEASE', ?, ?, ?, ?)
            """,
            (int(admin_user_id), effective_name, f"Force-released claim on app #{app_id}. Reason: {reason}", now),
        )
        return True, f"Claim on application #{app_id} successfully force-released."


def approve_application(ticket_channel_id: int, approved_by: str, app_id: Optional[int] = None) -> dict:
    """
    Legacy compatibility facade.
    If the application is already approved, returns it.
    Direct approval of pending applications without claiming review is prohibited.
    """
    if app_id is not None:
        target_id = app_id
    else:
        row = execute_query(
            "SELECT id FROM applications WHERE ticket_channel_id = ? ORDER BY id DESC LIMIT 1",
            (ticket_channel_id,),
            fetch_one=True,
        )
        if not row or not row.get("id"):
            return {}
        target_id = row["id"]

    return approve_application_by_id(target_id, approved_by)


def approve_application_by_id(app_id: int, approved_by: str, reviewer_id: int = 0) -> dict:
    """
    Legacy approval facade.
    Rejects direct approval of pending applications to enforce the mandatory review workflow.
    """
    app = get_application_by_id(app_id)
    if not app:
        return {}
    if app.get("status") == "approved":
        return app
    if app.get("status") == "pending":
        logger.warning("Direct approval bypass prohibited for pending application #%s. Use review claim workflow.", app_id)
        raise ValueError(f"Direct approval bypass prohibited: application #{app_id} must be claimed and finalized via review workflow.")
    return app


def reject_application(ticket_channel_id: int, rejected_by: str, app_id: Optional[int] = None, reviewer_id: int = 0) -> Optional[dict]:
    """
    Rejects an application. Scoped to exact app_id if provided, or targets only
    the latest pending application in the ticket channel.
    """
    if app_id is not None:
        target_id = app_id
    else:
        row = execute_query(
            "SELECT id FROM applications WHERE ticket_channel_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
            (ticket_channel_id,),
            fetch_one=True,
        )
        if not row or not row.get("id"):
            return None
        target_id = row["id"]

    r_id = reviewer_id if reviewer_id > 0 else 1
    return reject_application_by_id(target_id, reviewer_id=r_id, rejected_by=rejected_by)


def update_member_profile(
    user_id: int,
    ign: str = None,
    current_class: str = None,
    alt_class: str = None,
    title: str = None,
    gears: str = None,
    screenshot_url: str = None,
) -> dict:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cursor:
        cursor.execute(
            "SELECT * FROM applications WHERE user_id = ? AND status = 'approved' ORDER BY id DESC LIMIT 1",
            (user_id,),
        )
        row = cursor.fetchone()
        if not row:
            return {}

        new_ign = ign if ign is not None else row["ign"]
        new_class = current_class if current_class is not None else row["current_class"]
        new_alt = alt_class if alt_class is not None else row["alt_class"]
        new_title = title if title is not None else row["title"]
        new_gears = gears if gears is not None else row["gears"]
        new_shot = screenshot_url if screenshot_url is not None else row["screenshot_url"]

        cursor.execute(
            """
            UPDATE applications
            SET ign = ?, current_class = ?, alt_class = ?, title = ?, gears = ?, screenshot_url = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_ign, new_class, new_alt, new_title, new_gears, new_shot, now, row["id"]),
        )
        cursor.execute("SELECT * FROM applications WHERE id = ?", (row["id"],))
        updated_row = cursor.fetchone()
        return dict(updated_row) if updated_row else {}


def update_officer_notes(app_id: int, notes: str) -> dict:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    execute_query("UPDATE applications SET notes = ?, updated_at = ? WHERE id = ?", (notes, now, app_id))
    return execute_query("SELECT * FROM applications WHERE id = ?", (app_id,), fetch_one=True) or {}


def get_all_approved_members() -> list:
    return execute_query(
        "SELECT * FROM applications WHERE status = 'approved' ORDER BY approved_at DESC, id DESC",
        fetch_all=True,
    ) or []


def get_pending_applications() -> list:
    return execute_query("SELECT * FROM applications WHERE status = 'pending' ORDER BY created_at DESC", fetch_all=True) or []


def normalize_division(value: Optional[str]) -> str:
    """
    Normalizes a guild division string into canonical 'Elite' or 'Sub'.
    Returns '' for empty, unrecognized, or conflicting values (e.g. 'Elite/Sub') (B04-F04).
    """
    if not value or not isinstance(value, str):
        return ""
    low = value.strip().lower()
    if not low or low in ("n/a", "none", "null", "unknown"):
        return ""
    has_elite = bool(re.search(r"\belite\b", low)) or ("elite" in low and "sub" not in low)
    has_sub = bool(re.search(r"\bsub\b", low)) or ("sub" in low and "elite" not in low)
    if has_elite and has_sub:
        return ""
    if has_elite:
        return "Elite"
    if has_sub:
        return "Sub"
    return ""


def extract_member_division(record: Optional[dict]) -> str:
    """
    Extracts canonical division ('Elite' or 'Sub') from a member profile or application row dict.
    Checks explicit 'division' field, 'field_data' JSON, and 'notes' ('Division: <val>') (B04-F04).
    Returns '' if absent, unrecognized, or conflicting across tags.
    """
    if not isinstance(record, dict):
        return ""

    raw_div = record.get("division")
    if raw_div is not None and str(raw_div).strip():
        return normalize_division(str(raw_div))

    field_data = record.get("field_data")
    if field_data:
        fd_dict = None
        if isinstance(field_data, dict):
            fd_dict = field_data
        elif isinstance(field_data, str) and field_data.strip():
            try:
                parsed = json.loads(field_data)
                if isinstance(parsed, dict):
                    fd_dict = parsed
            except Exception:
                fd_dict = None
        if isinstance(fd_dict, dict):
            fd_div = fd_dict.get("division")
            if fd_div is not None and str(fd_div).strip():
                return normalize_division(str(fd_div))

    notes = record.get("notes")
    if isinstance(notes, str) and notes.strip():
        matches = re.findall(r"(?:^|\|)\s*Division:\s*([^|\r\n]+)", notes, flags=re.IGNORECASE)
        if matches:
            normalized = {normalize_division(m) for m in matches if m and m.strip()}
            if "" in normalized or len(normalized) != 1:
                return ""
            return next(iter(normalized))

    return ""


def get_member_by_user_id(user_id: int) -> dict:
    """
    Primary Member Identity Resolver.
    Multi-tiered cascade:
    1. Active member_profiles (true entity where stats/jobs/renames live)
    2. Approved applications (historical onboarding tickets)
    3. KV Settings cache (user_ign_map_{user_id})
    """
    if not user_id:
        return {}

    app_row = execute_query(
        "SELECT * FROM applications WHERE user_id = ? AND status = 'approved' ORDER BY id DESC LIMIT 1",
        (user_id,),
        fetch_one=True
    )
    app_dict = dict(app_row) if app_row else {}
    app_div = extract_member_division(app_dict) if app_dict else ""

    # Tier 1: Active Member Profile Entity
    prof = get_member_profile(user_id)
    if prof and prof.get("ign") and str(prof.get("ign")).strip():
        prof_div = extract_member_division(prof) or app_div
        return {
            "user_id": user_id,
            "ign": str(prof["ign"]).strip(),
            "current_class": prof.get("game_class") or prof.get("class") or app_dict.get("current_class") or "N/A",
            "title": prof.get("title") or app_dict.get("title") or "N/A",
            "gear_rating": prof.get("gear_rating") or app_dict.get("gear_rating") or 0,
            "division": prof_div,
            "status": "approved"
        }

    # Tier 2: Historical Onboarding Ticket Record
    if app_dict:
        app_dict["division"] = app_div
        return app_dict

    # Tier 3: Atomic KV Setting Fallback
    kv_ign = get_setting(f"user_ign_map_{user_id}", "")
    if kv_ign and str(kv_ign).strip():
        any_app_row = execute_query(
            "SELECT notes, field_data FROM applications WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,),
            fetch_one=True,
        )
        kv_div = extract_member_division(dict(any_app_row)) if any_app_row else ""
        return {
            "user_id": user_id,
            "ign": str(kv_ign).strip(),
            "division": kv_div,
            "status": "approved"
        }

    return {}


def get_class_statistics() -> dict:
    rows = execute_query("SELECT current_class, COUNT(*) as count FROM applications WHERE status = 'approved' AND current_class != 'N/A' GROUP BY current_class", fetch_all=True) or []
    res = {}
    for r in rows:
        if isinstance(r, dict):
            c_name = str(r.get("current_class", "N/A"))
            cnt = int(r.get("count", 0))
            res[c_name] = cnt
    return res


def get_member_profile(user_id: int) -> Optional[dict]:
    """Fetches member profile stats by user ID."""
    row = execute_query("SELECT * FROM member_profiles WHERE user_id = ?", (user_id,), fetch_one=True)
    if row:
        d = dict(row)
        if d.get("raw_data_json"):
            try:
                raw = json.loads(d["raw_data_json"])
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k not in d or d[k] is None:
                            d[k] = v
            except Exception:
                pass
        return d
    return None


def sync_member_name_change(user_id: int, new_ign: str, old_ign: Optional[str] = None) -> bool:
    """
    Atomically updates a member's In-Game Name (IGN) across all SQL tables in a single transaction:
    - applications (status='approved' or by user_id, sets ign & previous_ign)
    - guild_settings (key: user_ign_map_{user_id})
    - member_profiles (updates ign, previous_ign, raw_data_json)
    - attendance_logs (if user_id > 0)
    - auction_requests
    - related tables (attendance_loas, vc_pilot_mappings, pvp5v5_members, pvp5v5_teams, tactical_lineups, job_change_requests, lunaris_applications)
    Does NOT swallow table update errors: any failure rolls back the entire rename across all tables.
    """
    if not user_id or not new_ign or not str(new_ign).strip():
        return False

    new_clean = str(new_ign).strip()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    with transaction() as cursor:
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        existing_tables = {row[0] for row in cursor.fetchall() if row and row[0]}

        resolved_old = str(old_ign).strip() if old_ign and str(old_ign).strip() else ""
        prof_row = None
        if "member_profiles" in existing_tables:
            cursor.execute("SELECT * FROM member_profiles WHERE user_id = ?", (user_id,))
            prof_row = cursor.fetchone()
            if not resolved_old and prof_row and prof_row["ign"]:
                cand = str(prof_row["ign"]).strip()
                if cand.lower() != new_clean.lower():
                    resolved_old = cand

        if not resolved_old and "applications" in existing_tables:
            cursor.execute(
                "SELECT ign FROM applications WHERE user_id = ? AND status = 'approved' ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
            app_row = cursor.fetchone()
            if app_row and app_row["ign"]:
                cand = str(app_row["ign"]).strip()
                if cand.lower() != new_clean.lower():
                    resolved_old = cand

        if not resolved_old and "guild_settings" in existing_tables:
            cursor.execute("SELECT value FROM guild_settings WHERE key = ?", (f"user_ign_map_{user_id}",))
            kv_row = cursor.fetchone()
            if kv_row and kv_row["value"]:
                cand = str(kv_row["value"]).strip()
                if cand.lower() != new_clean.lower():
                    resolved_old = cand

        # 1. Update applications table
        if "applications" in existing_tables:
            if resolved_old and resolved_old.lower() != new_clean.lower():
                cursor.execute(
                    "UPDATE applications SET ign = ?, previous_ign = ?, updated_at = ? WHERE user_id = ?",
                    (new_clean, resolved_old, now, user_id),
                )
            else:
                cursor.execute(
                    "UPDATE applications SET ign = ?, updated_at = ? WHERE user_id = ?",
                    (new_clean, now, user_id),
                )

        # 2. Update guild_settings fallback KV
        if "guild_settings" in existing_tables:
            cursor.execute(
                "INSERT INTO guild_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"user_ign_map_{user_id}", new_clean),
            )

        # 3. Update member_profiles table
        if "member_profiles" in existing_tables:
            if prof_row:
                prof = dict(prof_row)
                raw_dict = {}
                if prof.get("raw_data_json"):
                    try:
                        raw_dict = json.loads(prof["raw_data_json"])
                    except Exception:
                        pass
                raw_dict["ign"] = new_clean
                if resolved_old and resolved_old.lower() != new_clean.lower():
                    raw_dict["previous_ign"] = resolved_old
                    cursor.execute(
                        "UPDATE member_profiles SET ign = ?, previous_ign = ?, raw_data_json = ?, updated_at = ? WHERE user_id = ?",
                        (new_clean, resolved_old, json.dumps(raw_dict), now, user_id),
                    )
                else:
                    cursor.execute(
                        "UPDATE member_profiles SET ign = ?, raw_data_json = ?, updated_at = ? WHERE user_id = ?",
                        (new_clean, json.dumps(raw_dict), now, user_id),
                    )
            elif old_ign and str(old_ign).strip():
                old_clean = str(old_ign).strip()
                cursor.execute(
                    "SELECT user_id, raw_data_json FROM member_profiles WHERE LOWER(ign) = LOWER(?)",
                    (old_clean,),
                )
                old_row = cursor.fetchone()
                if old_row:
                    row_dict = dict(old_row)
                    owner_uid = int(row_dict.get("user_id") or 0)
                    # Only rebind by old_ign if owned by the same user or an unlinked placeholder (owner_uid <= 0)
                    if owner_uid <= 0 or owner_uid == int(user_id):
                        raw_dict = {}
                        if row_dict.get("raw_data_json"):
                            try:
                                raw_dict = json.loads(row_dict["raw_data_json"])
                            except Exception:
                                pass
                        raw_dict["ign"] = new_clean
                        raw_dict["user_id"] = user_id
                        if old_clean.lower() != new_clean.lower():
                            raw_dict["previous_ign"] = old_clean
                            cursor.execute(
                                "UPDATE member_profiles SET user_id = ?, ign = ?, previous_ign = ?, raw_data_json = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?) AND user_id = ?",
                                (user_id, new_clean, old_clean, json.dumps(raw_dict), now, old_clean, owner_uid),
                            )
                        else:
                            cursor.execute(
                                "UPDATE member_profiles SET user_id = ?, ign = ?, raw_data_json = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?) AND user_id = ?",
                                (user_id, new_clean, json.dumps(raw_dict), now, old_clean, owner_uid),
                            )

        # 4. Update attendance_logs table
        if "attendance_logs" in existing_tables:
            cursor.execute("UPDATE attendance_logs SET ign = ? WHERE user_id = ?", (new_clean, user_id))

        # 5. Update active auction_requests rows only (preserves historical Awarded/Cancelled audit rows
        #    and also covers web-submitted Pending rows with user_id <= 0 matching resolved_old)
        if "auction_requests" in existing_tables:
            if resolved_old and resolved_old.lower() != new_clean.lower():
                cursor.execute(
                    """
                    UPDATE auction_requests
                    SET ign = ?, user_id = CASE WHEN COALESCE(user_id, 0) <= 0 THEN ? ELSE user_id END,
                        updated_at = ?, sheet_synced = 0
                    WHERE status IN ('Pending', 'On Hold')
                      AND (user_id = ? OR (COALESCE(user_id, 0) <= 0 AND LOWER(TRIM(ign)) = LOWER(TRIM(?))))
                    """,
                    (new_clean, user_id, now, user_id, resolved_old),
                )
            else:
                cursor.execute(
                    """
                    UPDATE auction_requests
                    SET ign = ?, updated_at = ?, sheet_synced = 0
                    WHERE status IN ('Pending', 'On Hold') AND user_id = ?
                    """,
                    (new_clean, now, user_id),
                )

        # 6. Update related domain tables without swallowing errors
        optional_updates = [
            ("attendance_loas", "UPDATE attendance_loas SET ign = ? WHERE user_id = ?", (new_clean, str(user_id))),
            ("vc_pilot_mappings", "UPDATE vc_pilot_mappings SET member_name = ? WHERE member_user_id = ?", (new_clean, user_id)),
            ("pvp5v5_members", "UPDATE pvp5v5_members SET ign = ? WHERE user_id = ?", (new_clean, user_id)),
            ("pvp5v5_teams", "UPDATE pvp5v5_teams SET captain_ign = ? WHERE captain_user_id = ?", (new_clean, user_id)),
            ("job_change_requests", "UPDATE job_change_requests SET ign = ? WHERE user_id = ?", (new_clean, user_id)),
            ("lunaris_applications", "UPDATE lunaris_applications SET ign = ?, updated_at = ? WHERE user_id = ?", (new_clean, now, user_id)),
        ]
        if resolved_old and resolved_old.lower() != new_clean.lower():
            optional_updates.append(
                ("tactical_lineups", "UPDATE tactical_lineups SET ign = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?)", (new_clean, now, resolved_old))
            )

        for tbl_name, extra_sql, extra_params in optional_updates:
            if tbl_name in existing_tables:
                cursor.execute(extra_sql, extra_params)

    logger.info(f"✅ Synchronized member name change in SQL: user_id {user_id} -> '{new_clean}' (was: '{resolved_old or 'unknown'}')")
    return True


rename_member_atomic = sync_member_name_change


def register_member_ign(user_id: int, ign: str, username: str = "") -> bool:
    """Explicitly registers or updates a Discord user's mapped IGN."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    existing = get_member_by_user_id(user_id)
    clean_ign = str(ign).strip()
    if existing:
        old_ign = existing.get("ign")
        return sync_member_name_change(user_id=user_id, new_ign=clean_ign, old_ign=old_ign)
    else:
        execute_query("""
            INSERT INTO applications (
                user_id, username, ign, current_class, alt_class, title, gears,
                gear_rating, screenshot_url, status, approved_by, created_at, approved_at,
                notes, updated_at, game_profile_name, field_data
            )
            VALUES (?, ?, ?, 'N/A', 'N/A', 'N/A', 'N/A', 0, '', 'approved', 'Auto-Mapped', ?, ?, '', ?, 'Ragnarok: The New World', '{}')
        """, (user_id, username, clean_ign, now, now, now))
        sync_member_name_change(user_id=user_id, new_ign=clean_ign)
        return True


def get_member_ign_map() -> dict:
    """
    Returns mapping dictionary of IGN -> info, username -> info, user_id -> info.
    Iterates oldest-to-newest so newer approved applications take precedence over stale older applications (B03-F06).
    Includes canonical 'division' metadata for returning-member role assignment (B04-F04).
    """
    apps = get_all_approved_members()
    ign_map = {}
    for m in reversed(apps):
        ign = (m.get("ign") or "").strip()
        uname = (m.get("username") or "").strip()
        uid = m.get("user_id", 0)
        c_class = m.get("current_class", "N/A")
        prev_div = ign_map.get(str(uid), {}).get("division", "") if uid else ""
        div = extract_member_division(m) or prev_div

        info = {
            "ign": ign,
            "username": uname,
            "user_id": uid,
            "class": c_class,
            "division": div,
        }
        if ign:
            ign_map[ign.lower()] = info
        if uname:
            ign_map[uname.lower()] = info
        if uid:
            ign_map[str(uid)] = info

    # Also pull KV setting overrides
    kv_rows = execute_query("SELECT key, value FROM guild_settings WHERE key LIKE 'user_ign_map_%'", fetch_all=True) or []
    pending_kv = []
    missing_div_uids = []
    for r in kv_rows:
        if isinstance(r, dict):
            k = r.get("key", "")
            v = (r.get("value") or "").strip()
            if k.startswith("user_ign_map_") and v:
                u_id = k.replace("user_ign_map_", "")
                pending_kv.append((u_id, v))
                existing_info = ign_map.get(u_id, {})
                if not existing_info.get("division", "") and u_id.lstrip("-").isdigit():
                    missing_div_uids.append(int(u_id))

    fallback_div_map = {}
    if missing_div_uids:
        placeholders = ",".join("?" for _ in missing_div_uids)
        fallback_rows = execute_query(
            f"SELECT user_id, notes, field_data FROM applications WHERE user_id IN ({placeholders}) ORDER BY id ASC",
            tuple(missing_div_uids),
            fetch_all=True,
        ) or []
        for fb in fallback_rows:
            if isinstance(fb, dict):
                fb_uid = str(fb.get("user_id", ""))
                if fb_uid:
                    fallback_div_map[fb_uid] = extract_member_division(fb)

    for u_id, v in pending_kv:
        existing_info = ign_map.get(u_id, {})
        div = existing_info.get("division", "") or fallback_div_map.get(u_id, "")
        merged_info = {
            "ign": v,
            "username": existing_info.get("username", ""),
            "user_id": int(u_id) if u_id.lstrip("-").isdigit() else 0,
            "class": existing_info.get("class", "N/A"),
            "division": div,
        }
        ign_map[u_id] = merged_info
        ign_map[v.lower()] = merged_info

    return ign_map


def get_member_mapping(user_id: int) -> dict:
    """Returns IGN mapping info dict for a given user_id."""
    ign_map = get_member_ign_map()
    return ign_map.get(str(user_id), {})


def update_member_division(user_id: int, division: str) -> bool:
    """Updates a member's guild division ('Elite' or 'Sub') in applications database while preserving existing officer notes."""
    norm_div = normalize_division(division)
    if not norm_div:
        return False
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    row = execute_query("SELECT id, notes FROM applications WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,), fetch_one=True)
    if row:
        existing_notes = (row.get("notes") or "").strip()
        cleaned = re.sub(r'(?:^|\s*\|\s*)Division:\s*[^|\r\n]+', '', existing_notes, flags=re.IGNORECASE).strip(" |")
        new_notes = f"Division: {norm_div} | {cleaned}" if cleaned else f"Division: {norm_div}"
        execute_query("UPDATE applications SET notes = ?, updated_at = ? WHERE id = ?", (new_notes, now, row["id"]))
    else:
        execute_query("UPDATE applications SET notes = ?, updated_at = ? WHERE user_id = ?", (f"Division: {norm_div}", now, user_id))
    prof_row = execute_query("SELECT raw_data_json FROM member_profiles WHERE user_id = ?", (user_id,), fetch_one=True)
    if prof_row:
        raw_dict = {}
        if prof_row.get("raw_data_json"):
            try:
                loaded = json.loads(prof_row["raw_data_json"])
                if isinstance(loaded, dict):
                    raw_dict = loaded
            except Exception:
                raw_dict = {}
        raw_dict["division"] = norm_div
        execute_query(
            "UPDATE member_profiles SET raw_data_json = ?, updated_at = ? WHERE user_id = ?",
            (json.dumps(raw_dict), now, user_id),
        )
    return True


def update_member_class(user_id: int, new_class: str) -> bool:
    """
    Updates a member's class consistently across applications and member_profiles (B07-F13).
    """
    if not user_id or not new_class:
        return False
    clean_class = str(new_class).strip()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cur:
        cur.execute(
            "UPDATE applications SET current_class = ?, updated_at = ? WHERE user_id = ? AND status = 'approved';",
            (clean_class, now, user_id),
        )
        if cur.rowcount == 0:
            cur.execute(
                "UPDATE applications SET current_class = ?, updated_at = ? WHERE user_id = ?;",
                (clean_class, now, user_id),
            )
        cur.execute(
            "UPDATE member_profiles SET game_class = ?, updated_at = ? WHERE user_id = ?;",
            (clean_class, now, user_id),
        )
        if cur.rowcount == 0:
            cur.execute(
                "INSERT INTO member_profiles (user_id, game_class, updated_at) VALUES (?, ?, ?);",
                (user_id, clean_class, now),
            )
    return True


def deprovision_member_mapping(user_id: int, reason: str = "left_guild") -> bool:
    """
    Cleans up local SQLite mappings when a member departs or is unmapped (B07-F10).
    Updates applications status away from 'approved', removes guild_settings override,
    and cancels user LOAs. Also attempts to mark Supabase public.members inactive if configured.
    """
    if not user_id:
        return False
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as cur:
        cur.execute(
            "UPDATE applications SET status = ?, updated_at = ? WHERE user_id = ? AND status = 'approved';",
            (reason, now, user_id),
        )
        cur.execute("DELETE FROM guild_settings WHERE key = ?;", (f"user_ign_map_{user_id}",))

    # Cancel active/pending user LOAs
    try:
        from db.attendance import cancel_user_loas
        cancel_user_loas(str(user_id))
    except Exception as e:
        logger.warning(f"Error cancelling LOAs during deprovision for user {user_id}: {e}")

    # Synchronize Supabase status to Inactive if available
    try:
        from services.supabase_service import get_pg_connection, get_guild_id, _db_transaction
        p_conn = get_pg_connection()
        if p_conn:
            try:
                with _db_transaction(p_conn):
                    p_cur = p_conn.cursor()
                    try:
                        g_uuid = get_guild_id(p_cur)
                        p_cur.execute(
                            """
                            UPDATE public.members
                            SET status = 'Inactive', updated_at = now()
                            WHERE guild_id = %s AND discord_id = %s;
                            """,
                            (g_uuid, str(user_id)),
                        )
                    finally:
                        p_cur.close()
            finally:
                p_conn.close()
    except Exception as sup_err:
        logger.debug(f"Optional Supabase deprovision sync skipped/failed for user {user_id}: {sup_err}")

    logger.info(f"Deprovisioned member mapping for user_id {user_id} (reason: {reason})")
    return True


def get_member_by_user_id_and_profile(user_id: int, profile_name: Optional[str] = None) -> dict:
    """Fetches a member's application record matching a specific game profile."""
    if profile_name:
        res = execute_query(
            "SELECT * FROM applications WHERE user_id = ? AND LOWER(game_profile_name) = LOWER(?) AND status = 'approved' ORDER BY id DESC LIMIT 1",
            (user_id, profile_name.strip()),
            fetch_one=True
        )
        if res:
            return dict(res)
    res = execute_query(
        "SELECT * FROM applications WHERE user_id = ? AND status = 'approved' ORDER BY id DESC LIMIT 1",
        (user_id,),
        fetch_one=True
    )
    if res:
        return dict(res)
    return dict(get_member_by_user_id(user_id) or {})


def update_member_class_by_ign(
    ign: str,
    new_class: str,
    title: Optional[str] = None,
    user_id: Optional[int] = None,
) -> bool:
    """
    Updates the class (and optionally title) of an approved member by IGN.
    When user_id is provided, prohibits overwriting an application bound to a different positive Discord user_id (B03-F03, B66-F01).
    """
    if not ign or not new_class:
        return False
    clean_ign = ign.strip()
    now_str = datetime.now().isoformat()

    if user_id is not None and int(user_id) != 0:
        caller_uid = int(user_id)
        if title:
            updated = execute_query(
                """
                UPDATE applications
                SET current_class = ?, title = ?, updated_at = ?
                WHERE LOWER(ign) = LOWER(?) AND (user_id = ? OR user_id <= 0)
                """,
                (new_class, title, now_str, clean_ign, caller_uid),
                return_rowcount=True,
            )
        else:
            updated = execute_query(
                """
                UPDATE applications
                SET current_class = ?, updated_at = ?
                WHERE LOWER(ign) = LOWER(?) AND (user_id = ? OR user_id <= 0)
                """,
                (new_class, now_str, clean_ign, caller_uid),
                return_rowcount=True,
            )
        return bool(updated and int(updated) > 0)

    if title:
        updated = execute_query(
            "UPDATE applications SET current_class = ?, title = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?)",
            (new_class, title, now_str, clean_ign),
            return_rowcount=True,
        )
    else:
        updated = execute_query(
            "UPDATE applications SET current_class = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?)",
            (new_class, now_str, clean_ign),
            return_rowcount=True,
        )
    return bool(updated and int(updated) > 0)


def sync_all_classes_from_sheet_data(class_map: dict) -> int:
    """Batch updates all existing approved members with their new classes from sheet dictionary."""
    if not class_map:
        return 0
    updated_count = 0
    now_str = datetime.now().isoformat()
    for raw_ign, cls_data in class_map.items():
        if isinstance(cls_data, dict):
            cls_name = cls_data.get("class")
            title = cls_data.get("title")
        else:
            cls_name = str(cls_data)
            title = None

        if cls_name and cls_name.lower() not in ("n/a", "none", "", "class"):
            if title:
                execute_query(
                    "UPDATE applications SET current_class = ?, title = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?) AND status = 'approved'",
                    (cls_name, title, now_str, raw_ign.strip())
                )
            else:
                execute_query(
                    "UPDATE applications SET current_class = ?, updated_at = ? WHERE LOWER(ign) = LOWER(?) AND status = 'approved'",
                    (cls_name, now_str, raw_ign.strip())
                )
            updated_count += 1
    return updated_count


def sync_classes_from_sheet_mapping(mapping_dict: dict, db_tab_dict: Optional[dict] = None) -> dict:
    if not mapping_dict and not db_tab_dict:
        return {"profiles_updated": 0, "applications_updated": 0}

    now_str = datetime.now().isoformat()
    profiles_updated = 0
    applications_updated = 0

    def _is_sentinel(val):
        if not val:
            return True
        return str(val).strip().lower() in ("n/a", "none", "adventurer", "null", "")

    def _clean_single_class(val):
        if not val:
            return None
        s = str(val).strip()
        if _is_sentinel(s):
            return None
        if any(sep in s for sep in (",", "/", "&")):
            parts = [p.strip() for p in re.split(r"[,/&]+", s) if p.strip()]
            for p in parts:
                if not _is_sentinel(p):
                    return p
            return None
        return s

    id_to_class = {}
    ign_to_class = {}

    if db_tab_dict:
        for k, v in db_tab_dict.items():
            if isinstance(v, dict):
                cls = _clean_single_class(v.get("class"))
                ign = str(v.get("ign") or "").strip()
                if cls:
                    if ign:
                        ign_to_class[ign.lower()] = cls
                    if k:
                        ign_to_class[k.lower()] = cls

    if mapping_dict:
        for k, v in mapping_dict.items():
            if isinstance(v, dict):
                cls = _clean_single_class(v.get("class"))
                uid = str(v.get("user_id") or "").strip()
                ign = str(v.get("ign") or "").strip()
                if cls:
                    if uid:
                        id_to_class[uid] = cls
                        if uid.isdigit():
                            id_to_class[int(uid)] = cls
                    if ign and ign.lower() not in ign_to_class:
                        ign_to_class[ign.lower()] = cls
                    if k and not k.isdigit() and k.lower() not in ign_to_class:
                        ign_to_class[k.lower()] = cls

    profile_rows = execute_query("SELECT user_id, ign, game_class, raw_data_json FROM member_profiles", fetch_all=True) or []
    for p in profile_rows:
        p_uid = p.get("user_id")
        p_ign = (p.get("ign") or "").strip()
        p_cls = p.get("game_class")
        raw_dict = {}
        if p.get("raw_data_json"):
            try:
                raw_dict = json.loads(p["raw_data_json"])
            except Exception:
                pass

        raw_cls = raw_dict.get("class")
        target_class = (
            ign_to_class.get(p_ign.lower()) or
            id_to_class.get(p_uid) or
            id_to_class.get(str(p_uid))
        )

        if target_class and not _is_sentinel(target_class):
            needs_update = _is_sentinel(p_cls) or _is_sentinel(raw_cls) or (p_cls != target_class) or ("," in str(p_cls))
            if needs_update:
                raw_dict["class"] = target_class
                new_raw_json = json.dumps(raw_dict)
                execute_query(
                    "UPDATE member_profiles SET game_class = ?, raw_data_json = ?, updated_at = ? WHERE user_id = ?",
                    (target_class, new_raw_json, now_str, p_uid)
                )
                profiles_updated += 1

    app_rows = execute_query("SELECT id, user_id, ign, current_class FROM applications", fetch_all=True) or []
    for a in app_rows:
        a_id = a.get("id")
        a_uid = a.get("user_id")
        a_ign = (a.get("ign") or "").strip()
        a_cls = a.get("current_class")

        target_class = (
            ign_to_class.get(a_ign.lower()) or
            id_to_class.get(a_uid) or
            id_to_class.get(str(a_uid))
        )

        if target_class and not _is_sentinel(target_class):
            if _is_sentinel(a_cls) or (a_cls != target_class) or ("," in str(a_cls)):
                execute_query(
                    "UPDATE applications SET current_class = ?, updated_at = ? WHERE id = ?",
                    (target_class, now_str, a_id)
                )
                applications_updated += 1

    return {"profiles_updated": profiles_updated, "applications_updated": applications_updated}


def _has_explicit_value(data: dict, *keys: str) -> tuple[bool, object]:
    """Returns (True, value) if any key in `keys` is explicitly present in `data` with a non-None value."""
    for k in keys:
        if k in data and data[k] is not None:
            return True, data[k]
    return False, None


def _resolve_int_stat(profile_data: dict, keys: tuple[str, ...], existing_val: object = 0) -> int:
    """
    Distinguishes None (unspecified -> preserve existing_val) from explicit 0 (reset to 0).
    """
    present, raw_val = _has_explicit_value(profile_data, *keys)
    if present:
        if isinstance(raw_val, str):
            cleaned = raw_val.replace(",", "").strip()
            if cleaned == "":
                return int(existing_val or 0)
            return int(float(cleaned))
        return int(raw_val)
    return int(existing_val or 0)


def _resolve_float_stat(profile_data: dict, keys: tuple[str, ...], existing_val: object = 0.0) -> float:
    """
    Distinguishes None (unspecified -> preserve existing_val) from explicit 0.0 (reset to 0.0).
    """
    present, raw_val = _has_explicit_value(profile_data, *keys)
    if present:
        if isinstance(raw_val, str):
            cleaned = raw_val.replace("%", "").replace(",", "").strip()
            if cleaned == "":
                return float(existing_val or 0.0)
            return float(cleaned)
        return float(raw_val)
    return float(existing_val or 0.0)


def _resolve_enhancement_str(profile_data: dict, keys: tuple[str, ...], existing_val: object = "") -> str:
    """
    Distinguishes None (unspecified -> preserve existing_val) from explicit 0 / '0' / '' (clear to '').
    """
    present, raw_val = _has_explicit_value(profile_data, *keys)
    if present:
        if raw_val in (0, "0", ""):
            return ""
        return str(raw_val).strip()
    return str(existing_val or "").strip()


def save_member_profile(user_id: int, guild_id: int, profile_data: dict) -> bool:
    """
    Atomically inserts or merges a member profile inside a single transaction (B03-F04),
    respecting explicit 0/clear resets (B03-F05) and prohibiting cross-user IGN hijacking
    when a different positive Discord user_id already owns the IGN (B03-F03, B66-F01).
    """
    if not user_id:
        return False
    caller_uid = int(user_id)
    now_str = datetime.now().isoformat()
    payload = dict(profile_data or {})
    payload.pop("raw_data_json", None)
    req_ign = str(payload.get("ign") or "").strip()
    req_class = str(payload.get("class") or "").strip()

    def _clean_cls(c):
        if not c or str(c).strip().lower() in ("n/a", "none", "adventurer", "null", ""):
            return ""
        return str(c).strip()

    with transaction() as cursor:
        # Guard against IGN hijacking: if req_ign is already bound to a different positive user_id, reject overwrite
        if req_ign:
            cursor.execute(
                "SELECT user_id FROM member_profiles WHERE LOWER(ign) = LOWER(?) AND user_id > 0 AND user_id != ? LIMIT 1",
                (req_ign, caller_uid),
            )
            conflict_prof = cursor.fetchone()
            if conflict_prof:
                logger.warning(
                    "Rejected save_member_profile IGN collision for ign='%s': caller user_id=%s conflicts with existing positive user_id=%s",
                    req_ign,
                    caller_uid,
                    conflict_prof["user_id"],
                )
                return False

            cursor.execute(
                "SELECT user_id FROM applications WHERE LOWER(ign) = LOWER(?) AND status = 'approved' AND user_id > 0 AND user_id != ? LIMIT 1",
                (req_ign, caller_uid),
            )
            conflict_app = cursor.fetchone()
            if conflict_app:
                logger.warning(
                    "Rejected save_member_profile application IGN collision for ign='%s': caller user_id=%s conflicts with approved user_id=%s",
                    req_ign,
                    caller_uid,
                    conflict_app["user_id"],
                )
                return False

        cursor.execute("SELECT * FROM member_profiles WHERE user_id = ?", (caller_uid,))
        existing_row = cursor.fetchone()

        if existing_row:
            ex = dict(existing_row)
            hp = _resolve_int_stat(payload, ("hp",), ex.get("hp"))
            base_atk = _resolve_int_stat(payload, ("base_atk",), ex.get("base_atk"))
            base_matk = _resolve_int_stat(payload, ("base_matk",), ex.get("base_matk"))
            p_def = _resolve_int_stat(payload, ("def", "p_def"), ex.get("p_def"))
            m_def = _resolve_int_stat(payload, ("mdef", "m_def"), ex.get("m_def"))
            dmg_bonus = _resolve_float_stat(payload, ("dmg_bonus",), ex.get("dmg_bonus"))
            pdmg_bonus = _resolve_float_stat(payload, ("pdmg_bonus",), ex.get("pdmg_bonus"))
            mdmg_bonus = _resolve_float_stat(payload, ("mdmg_bonus",), ex.get("mdmg_bonus"))
            atk_matk_percent = _resolve_float_stat(payload, ("atk_matk_percent",), ex.get("atk_matk_percent"))
            gear_rating = _resolve_int_stat(payload, ("gear_rating", "gear"), ex.get("gear_rating"))

            has_title, raw_title = _has_explicit_value(payload, "title")
            title = str(raw_title).strip() if has_title else str(ex.get("title") or "").strip()

            enhancement_weapon = _resolve_enhancement_str(
                payload, ("enhancement_weapon", "enh_weapon"), ex.get("enhancement_weapon")
            )
            enhancement_accessories = _resolve_enhancement_str(
                payload, ("enhancement_accessories", "enh_accessories"), ex.get("enhancement_accessories")
            )
            enhancement_armor = _resolve_enhancement_str(
                payload, ("enhancement_armor", "enh_armor"), ex.get("enhancement_armor")
            )

            ign = req_ign if req_ign else str(ex.get("ign") or "").strip()
            clean_new = _clean_cls(req_class)
            clean_old = _clean_cls(ex.get("game_class"))
            game_class = clean_new or clean_old

            merged_dict = {}
            if ex.get("raw_data_json"):
                try:
                    loaded_raw = json.loads(ex["raw_data_json"])
                    if isinstance(loaded_raw, dict):
                        loaded_raw.pop("raw_data_json", None)
                        merged_dict = loaded_raw
                except Exception:
                    pass

            prev_ign_val = str(
                payload.get("previous_ign") or ex.get("previous_ign") or merged_dict.get("previous_ign") or ""
            ).strip()

            # Preserve explicit 0 / 0.0 / "" resets while ignoring None omissions
            for k, v in payload.items():
                if v is not None:
                    merged_dict[k] = v

            if prev_ign_val:
                merged_dict["previous_ign"] = prev_ign_val
            merged_dict["user_id"] = caller_uid

            aggressive_val = _resolve_int_stat(payload, ("aggressive",), merged_dict.get("aggressive", 0))
            defensive_val = _resolve_int_stat(payload, ("defensive",), merged_dict.get("defensive", 0))

            merged_dict.update({
                "ign": ign,
                "class": game_class,
                "hp": hp,
                "base_atk": base_atk,
                "base_matk": base_matk,
                "p_def": p_def,
                "m_def": m_def,
                "dmg_bonus": dmg_bonus,
                "pdmg_bonus": pdmg_bonus,
                "mdmg_bonus": mdmg_bonus,
                "atk_matk_percent": atk_matk_percent,
                "gear_rating": gear_rating,
                "title": title,
                "enhancement_weapon": enhancement_weapon,
                "enhancement_accessories": enhancement_accessories,
                "enhancement_armor": enhancement_armor,
                "aggressive": aggressive_val,
                "defensive": defensive_val,
            })
            merged_dict.pop("raw_data_json", None)
            raw_json = json.dumps(merged_dict)
            if len(raw_json) > 16384:
                merged_dict = {
                    k: v
                    for k, v in merged_dict.items()
                    if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 512)
                }
                raw_json = json.dumps(merged_dict)

            cursor.execute(
                """
                UPDATE member_profiles
                SET guild_id = ?, ign = ?, previous_ign = ?, game_class = ?, hp = ?, base_atk = ?, base_matk = ?,
                    p_def = ?, m_def = ?, dmg_bonus = ?, pdmg_bonus = ?, mdmg_bonus = ?, atk_matk_percent = ?, gear_rating = ?,
                    title = ?, enhancement_weapon = ?, enhancement_accessories = ?, enhancement_armor = ?,
                    raw_data_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    guild_id, ign, prev_ign_val, game_class, hp, base_atk, base_matk,
                    p_def, m_def, dmg_bonus, pdmg_bonus, mdmg_bonus, atk_matk_percent,
                    gear_rating, title, enhancement_weapon, enhancement_accessories, enhancement_armor,
                    raw_json, now_str, caller_uid,
                ),
            )
        else:
            ign = req_ign
            game_class = _clean_cls(req_class)
            hp = _resolve_int_stat(payload, ("hp",), 0)
            base_atk = _resolve_int_stat(payload, ("base_atk",), 0)
            base_matk = _resolve_int_stat(payload, ("base_matk",), 0)
            p_def = _resolve_int_stat(payload, ("def", "p_def"), 0)
            m_def = _resolve_int_stat(payload, ("mdef", "m_def"), 0)
            dmg_bonus = _resolve_float_stat(payload, ("dmg_bonus",), 0.0)
            pdmg_bonus = _resolve_float_stat(payload, ("pdmg_bonus",), 0.0)
            mdmg_bonus = _resolve_float_stat(payload, ("mdmg_bonus",), 0.0)
            atk_matk_percent = _resolve_float_stat(payload, ("atk_matk_percent",), 0.0)
            gear_rating = _resolve_int_stat(payload, ("gear_rating", "gear"), 0)
            title = str(payload.get("title") or "").strip()
            enhancement_weapon = _resolve_enhancement_str(payload, ("enhancement_weapon", "enh_weapon"), "")
            enhancement_accessories = _resolve_enhancement_str(payload, ("enhancement_accessories", "enh_accessories"), "")
            enhancement_armor = _resolve_enhancement_str(payload, ("enhancement_armor", "enh_armor"), "")
            prev_ign_val = str(payload.get("previous_ign") or "").strip()

            merged_dict = {k: v for k, v in payload.items() if v is not None}
            merged_dict.update({
                "user_id": caller_uid,
                "ign": ign,
                "class": game_class,
                "hp": hp,
                "base_atk": base_atk,
                "base_matk": base_matk,
                "p_def": p_def,
                "m_def": m_def,
                "dmg_bonus": dmg_bonus,
                "pdmg_bonus": pdmg_bonus,
                "mdmg_bonus": mdmg_bonus,
                "atk_matk_percent": atk_matk_percent,
                "title": title,
                "gear_rating": gear_rating,
                "enhancement_weapon": enhancement_weapon,
                "enhancement_accessories": enhancement_accessories,
                "enhancement_armor": enhancement_armor,
                "previous_ign": prev_ign_val,
                "aggressive": _resolve_int_stat(payload, ("aggressive",), 0),
                "defensive": _resolve_int_stat(payload, ("defensive",), 0),
            })
            merged_dict.pop("raw_data_json", None)
            raw_json = json.dumps(merged_dict)
            if len(raw_json) > 16384:
                merged_dict = {
                    k: v
                    for k, v in merged_dict.items()
                    if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 512)
                }
                raw_json = json.dumps(merged_dict)
            cursor.execute(
                """
                INSERT INTO member_profiles
                    (user_id, guild_id, ign, previous_ign, game_class, hp, base_atk, base_matk, p_def, m_def, dmg_bonus, pdmg_bonus, mdmg_bonus, atk_matk_percent,
                     gear_rating, title, enhancement_weapon, enhancement_accessories, enhancement_armor, raw_data_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    caller_uid, guild_id, ign, prev_ign_val, game_class, hp, base_atk, base_matk,
                    p_def, m_def, dmg_bonus, pdmg_bonus, mdmg_bonus, atk_matk_percent,
                    gear_rating, title, enhancement_weapon, enhancement_accessories, enhancement_armor,
                    raw_json, now_str,
                ),
            )

        if ign and game_class:
            cursor.execute(
                """
                UPDATE applications
                SET current_class = ?, updated_at = ?
                WHERE LOWER(ign) = LOWER(?) AND (user_id = ? OR user_id <= 0)
                """,
                (game_class, now_str, ign, caller_uid),
            )

    return True


def update_member_profile_role(user_id: int, role: str) -> bool:
    if not user_id or not role:
        return False
    role_clean = str(role).strip().upper()
    now_str = datetime.now().isoformat()
    with transaction() as cursor:
        cursor.execute("SELECT raw_data_json FROM member_profiles WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        if row:
            raw_dict = {}
            if row["raw_data_json"]:
                try:
                    raw_dict = json.loads(row["raw_data_json"])
                except Exception:
                    pass
            raw_dict["role"] = role_clean
            cursor.execute(
                "UPDATE member_profiles SET raw_data_json = ?, updated_at = ? WHERE user_id = ?",
                (json.dumps(raw_dict), now_str, user_id),
            )
            return True
        else:
            raw_dict = {"role": role_clean}
            cursor.execute(
                """
                INSERT INTO member_profiles (user_id, guild_id, raw_data_json, updated_at)
                VALUES (?, 0, ?, ?)
                """,
                (user_id, json.dumps(raw_dict), now_str),
            )
            return True


def get_stat_leaderboard(guild_id: Optional[int] = None, category: str = "gear", limit: int = 10) -> list:
    cat = (category or "gear").lower().strip()
    if cat in ("patk", "atk", "physical"):
        order_clause = "base_atk DESC"
        filter_clause = "base_atk > 0"
    elif cat in ("matk", "magic"):
        order_clause = "base_matk DESC"
        filter_clause = "base_matk > 0"
    elif cat in ("hp", "health", "tank"):
        order_clause = "hp DESC"
        filter_clause = "hp > 0"
    elif cat in ("pdmg", "pdmg_bonus", "physical_dmg", "p_dmg"):
        order_clause = "pdmg_bonus DESC"
        filter_clause = "pdmg_bonus > 0"
    elif cat in ("mdmg", "mdmg_bonus", "magic_dmg", "m_dmg"):
        order_clause = "mdmg_bonus DESC"
        filter_clause = "mdmg_bonus > 0"
    elif cat in ("dmg", "dmg_bonus", "damage"):
        order_clause = "dmg_bonus DESC"
        filter_clause = "dmg_bonus > 0"
    elif cat in ("def", "defense", "mdef"):
        order_clause = "(p_def + m_def) DESC"
        filter_clause = "(p_def + m_def) > 0"
    elif cat in ("gear", "gear_rating", "rating", "score"):
        order_clause = "gear_rating DESC"
        filter_clause = "gear_rating > 0"
    else:
        order_clause = "gear_rating DESC"
        filter_clause = "gear_rating > 0"

    if guild_id is not None and int(guild_id) > 0:
        sql = f"SELECT * FROM member_profiles WHERE {filter_clause} AND guild_id = ? GROUP BY lower(ign) ORDER BY {order_clause} LIMIT ?"
        rows = execute_query(sql, (int(guild_id), limit), fetch_all=True) or []
    else:
        sql = f"SELECT * FROM member_profiles WHERE {filter_clause} GROUP BY lower(ign) ORDER BY {order_clause} LIMIT ?"
        rows = execute_query(sql, (limit,), fetch_all=True) or []

    results = []
    for idx, r in enumerate(rows, 1):
        item = dict(r)
        if item.get("raw_data_json"):
            try:
                raw = json.loads(item["raw_data_json"])
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k not in item or item[k] is None:
                            item[k] = v
            except Exception:
                pass
        item["rank"] = idx
        u_id = item.get("user_id", 0)
        mem = get_member_by_user_id(u_id)
        if mem:
            item["division"] = "Elite" if "Elite" in (mem.get("notes") or "") else ("Sub" if "Sub" in (mem.get("notes") or "") else "Member")
        else:
            item["division"] = "Member"
        results.append(item)

    return results


def get_profile_by_ign(ign: str) -> Optional[dict]:
    if not ign:
        return None
    row = execute_query("SELECT * FROM member_profiles WHERE LOWER(ign) = LOWER(?)", (ign.strip(),), fetch_one=True)
    if row:
        d = dict(row)
        if d.get("raw_data_json"):
            try:
                raw = json.loads(d["raw_data_json"])
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k not in d or d[k] is None:
                            d[k] = v
            except Exception:
                pass
        return d
    return None


def backfill_profile_gear_ratings() -> int:
    updated_count = 0
    try:
        with transaction() as cursor:
            cursor.execute("SELECT user_id, raw_data_json FROM member_profiles WHERE gear_rating = 0 OR gear_rating IS NULL;")
            rows = cursor.fetchall()
            for r in rows:
                uid, raw_json = r[0], r[1]
                if raw_json:
                    try:
                        data = json.loads(raw_json)
                        g_val = data.get("gear_rating") or data.get("gear")
                        if g_val:
                            g_clean = int(float(str(g_val).replace(",", "").strip()))
                            if g_clean > 0:
                                cursor.execute("UPDATE member_profiles SET gear_rating = ? WHERE user_id = ?", (g_clean, uid))
                                updated_count += 1
                    except Exception:
                        pass
    except Exception as e:
        logger.error(f"Error backfilling gear ratings: {e}")
    return updated_count
