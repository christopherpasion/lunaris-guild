"""
Unified Database Package (`db`)
Decomposed domain modules with clean boundaries:
- connection: Connection lifecycle, SQLite WAL pool, PostgreSQL fallback, execute_query, schema migrations
- settings: Key-value settings management, ticket sequence counter
- audit: Security event logs, image deduplication hashes, OCR scanner metrics
- profiles: Game profiles, profile fields, class roles, division roles
- members: Applications, member profiles, combat stats, IGN registry, gear rating
- voice: Temporary voice hubs, presets, active voice channel state
- activity: Member activity, EXP leveling, guild leaderboards, attendance events
"""

import os

from db.connection import (
    DATABASE_URL,
    IS_POSTGRES,
    DB_PATH,
    DatabaseError,
    DatabaseMutationError,
    get_last_db_error,
    logger,
    get_sqlite_db_path,
    get_sqlite_connection,
    get_db_connection,
    get_thread_sqlite_connection,
    close_thread_sqlite_connection,
    transaction,
    execute_query,
    execute_mutation,
    init_sqlite_db,
    init_db,
)

from db.settings import (
    get_setting,
    set_setting,
    get_next_ticket_number,
    get_all_settings,
)

from db.audit import (
    log_security_event,
    record_image_hash,
    check_image_hash_exists,
    record_scan_metric,
    get_scanner_metrics,
)

from db.profiles import (
    get_game_profile,
    get_active_game_profile,
    get_profile_fields,
    get_all_game_profiles,
    set_active_game_profile,
    update_game_profile_role,
    update_game_profile_details,
    create_game_profile,
    get_class_roles_enabled,
    set_class_roles_enabled,
    get_guild_division_roles,
    set_guild_division_roles,
    get_class_role_mappings,
    set_class_role_mapping,
    delete_class_role_mapping,
)

from db.members import (
    save_application,
    get_application_by_id,
    get_pending_application_by_channel,
    claim_application_for_review,
    finalize_application_approval,
    release_application_claim,
    admin_force_release_claim,
    update_screenshot,
    approve_application,
    approve_application_by_id,
    reject_application,
    reject_application_by_id,
    update_member_profile,
    update_officer_notes,
    get_all_approved_members,
    get_pending_applications,
    get_member_by_user_id,
    normalize_division,
    extract_member_division,
    get_class_statistics,
    get_member_profile,
    sync_member_name_change,
    rename_member_atomic,
    register_member_ign,
    get_member_ign_map,
    get_member_mapping,
    update_member_division,
    update_member_class,
    deprovision_member_mapping,
    get_member_by_user_id_and_profile,
    update_member_class_by_ign,
    sync_all_classes_from_sheet_data,
    sync_classes_from_sheet_mapping,
    save_member_profile,
    update_member_profile_role,
    get_stat_leaderboard,
    get_profile_by_ign,
    backfill_profile_gear_ratings,
)

from db.voice import (
    get_vc_presets,
    get_vc_preset_by_id,
    create_vc_preset,
    update_vc_preset,
    delete_vc_preset,
    validate_voice_user_limit,
    normalize_legacy_user_limit,
    save_temp_voice_hub,
    get_temp_voice_hub,
    get_all_temp_voice_hubs,
    get_temp_voice_hub_by_channel,
    delete_temp_voice_hub_by_channel,
    delete_temp_voice_hub,
    save_user_voice_preset,
    get_user_voice_preset,
    register_active_temp_channel,
    get_active_temp_channel,
    remove_active_temp_channel,
    get_all_active_temp_channels,
    update_active_temp_channel_owner,
    update_active_temp_channel_state,
)

from db.activity import (
    save_attendance_event_log,
    calculate_xp_for_level,
    calculate_level_from_xp,
    get_level_progress,
    add_text_xp,
    add_member_xp,
    add_voice_xp_batch,
    get_member_activity,
    get_guild_leaderboard,
    get_inactive_members,
)

from db.lineups import (
    init_lineups_table,
    save_tactical_lineup_db,
    get_tactical_lineup_db,
)

from db.attendance import (
    init_attendance_tables,
    record_loa,
    replace_event_loa,
    cancel_user_loas,
    cancel_member_loa_by_ign,
    get_active_loas_for_date,
    get_user_active_loas,
    get_member_loa,
    record_loa_bot_message,
    get_expired_loa_bot_messages,
    delete_loa_bot_message,
    init_vc_pilot_tables,
    add_pilot_mapping,
    remove_pilot_mapping,
    replace_pilot_mappings_cache,
    get_pilot_mappings,
    register_attendance_signup_panel,
    get_attendance_signup_panel,
    get_open_attendance_signup_panels,
    close_attendance_signup_panel,
    record_attendance_event_signup,
    get_attendance_event_signups,
)


from db.guild_auction import (
    init_auction_tables,
    insert_web_auction_requests_if_missing,
    get_pending_units_count,
    get_auction_requests_by_message_id,
    get_auction_request_by_id,
    save_auction_request_units,
    can_edit_auction_message,
    replace_auction_requests_for_message,
    cancel_auction_requests_by_message_id,
    get_unsynced_auction_requests,
    mark_auction_requests_synced,
    update_auction_request_status,
    get_latest_processed_message_id,
    get_pending_bidding_queue,
    update_auction_request_canonical_item,
    update_auction_request_item,
    get_all_auction_requests,
    get_user_active_bids,
    get_member_queue_position,
    cancel_single_auction_item,
    get_all_pending_synced_auction_requests,
    get_next_in_line,
    flush_inactive_auction_bids,
    get_auction_priority_list,
    set_auction_priority_list,
    get_auction_category_priorities,
    set_auction_category_priorities,
    normalize_auction_category,
    normalize_utc_timestamp,
    get_active_auction_items_dropdown,
    get_item_bidders_live_queue,
    award_auction_unit_direct,
    pass_auction_unit_direct,
)

from db.job_changes import (
    init_job_change_tables,
    create_job_change_request,
    get_active_job_request,
    get_job_change_request,
    get_job_change_request_by_thread_id,
    update_job_change_thread_id,
    resolve_job_change_request,
    get_user_job_history,
    get_pending_revert_reminders,
    update_job_revert_reminder_status,
    has_newer_job_change_request,
)

from db.threads import (
    init_submission_threads_table,
    reserve_submission_thread,
    get_current_submission_thread_record,
    activate_submission_thread,
    cancel_submission_thread_reservation,
    get_submission_thread,
    get_active_submission_thread,
    begin_close_submission_thread,
    complete_close_submission_thread,
    revert_close_submission_thread,
    cleanup_stale_reservations,
)

from db.outbox import (
    init_outbox_tables,
    enqueue_outbox_event,
    fetch_pending_outbox_events,
    mark_outbox_event_completed,
    mark_outbox_event_retry,
    mark_outbox_event_failed,
    prune_completed_outbox_events,
)

_db_initialized: bool = False
_db_init_errors: list[str] = []


def is_db_ready() -> bool:
    """Returns True if all SQLite database domain tables initialized without error."""
    return _db_initialized and not _db_init_errors


def get_db_init_errors() -> list[str]:
    """Returns a copy of any domain table initialization errors."""
    return list(_db_init_errors)


def initialize_all_databases(raise_on_error: bool = False) -> bool:
    """
    Runs each domain table initializer independently so a failure in one domain
    does not silently skip subsequent domain table initializers.
    """
    global _db_initialized, _db_init_errors
    _db_init_errors = []
    initializers = (
        ("core", init_db),
        ("attendance", init_attendance_tables),
        ("vc_pilot", init_vc_pilot_tables),
        ("auction", init_auction_tables),
        ("lineups", init_lineups_table),
        ("job_changes", init_job_change_tables),
        ("threads", init_submission_threads_table),
        ("outbox", init_outbox_tables),
    )
    for domain_name, init_fn in initializers:
        try:
            init_fn()
        except Exception as err:
            err_msg = f"{domain_name}: {err}"
            _db_init_errors.append(err_msg)
            logger.error("Database domain initialization failed (%s): %s", domain_name, err)
            if raise_on_error:
                _db_initialized = False
                raise DatabaseError(f"Failed to initialize database domain '{domain_name}': {err}") from err

    _db_initialized = len(_db_init_errors) == 0
    return _db_initialized


__all__ = [
    "DATABASE_URL",
    "IS_POSTGRES",
    "DB_PATH",
    "DatabaseError",
    "DatabaseMutationError",
    "get_last_db_error",
    "is_db_ready",
    "get_db_init_errors",
    "initialize_all_databases",
    "logger",
    "get_sqlite_db_path",
    "get_sqlite_connection",
    "get_db_connection",
    "get_thread_sqlite_connection",
    "close_thread_sqlite_connection",
    "transaction",
    "execute_query",
    "execute_mutation",
    "init_sqlite_db",
    "init_db",
    "get_setting",
    "set_setting",
    "get_next_ticket_number",
    "get_all_settings",
    "log_security_event",
    "record_image_hash",
    "check_image_hash_exists",
    "record_scan_metric",
    "get_scanner_metrics",
    "get_game_profile",
    "get_active_game_profile",
    "get_profile_fields",
    "get_all_game_profiles",
    "set_active_game_profile",
    "update_game_profile_role",
    "update_game_profile_details",
    "create_game_profile",
    "get_class_roles_enabled",
    "set_class_roles_enabled",
    "get_guild_division_roles",
    "set_guild_division_roles",
    "get_class_role_mappings",
    "set_class_role_mapping",
    "delete_class_role_mapping",
    "save_application",
    "get_application_by_id",
    "get_pending_application_by_channel",
    "claim_application_for_review",
    "finalize_application_approval",
    "release_application_claim",
    "admin_force_release_claim",
    "update_screenshot",
    "approve_application",
    "approve_application_by_id",
    "reject_application",
    "reject_application_by_id",
    "update_member_profile",
    "update_officer_notes",
    "get_all_approved_members",
    "get_pending_applications",
    "get_member_by_user_id",
    "get_class_statistics",
    "get_member_profile",
    "sync_member_name_change",
    "rename_member_atomic",
    "register_member_ign",
    "get_member_ign_map",
    "get_member_mapping",
    "update_member_division",
    "update_member_class",
    "deprovision_member_mapping",
    "get_member_by_user_id_and_profile",
    "update_member_class_by_ign",
    "sync_all_classes_from_sheet_data",
    "sync_classes_from_sheet_mapping",
    "save_member_profile",
    "update_member_profile_role",
    "get_stat_leaderboard",
    "get_profile_by_ign",
    "backfill_profile_gear_ratings",
    "get_vc_presets",
    "get_vc_preset_by_id",
    "create_vc_preset",
    "update_vc_preset",
    "delete_vc_preset",
    "validate_voice_user_limit",
    "normalize_legacy_user_limit",
    "save_temp_voice_hub",
    "get_temp_voice_hub",
    "get_all_temp_voice_hubs",
    "get_temp_voice_hub_by_channel",
    "delete_temp_voice_hub_by_channel",
    "delete_temp_voice_hub",
    "save_user_voice_preset",
    "get_user_voice_preset",
    "register_active_temp_channel",
    "get_active_temp_channel",
    "remove_active_temp_channel",
    "get_all_active_temp_channels",
    "update_active_temp_channel_owner",
    "update_active_temp_channel_state",
    "save_attendance_event_log",
    "calculate_xp_for_level",
    "calculate_level_from_xp",
    "get_level_progress",
    "add_text_xp",
    "add_member_xp",
    "add_voice_xp_batch",
    "get_member_activity",
    "get_guild_leaderboard",
    "get_inactive_members",
    "init_attendance_tables",
    "record_loa",
    "replace_event_loa",
    "cancel_user_loas",
    "cancel_member_loa_by_ign",
    "get_active_loas_for_date",
    "get_user_active_loas",
    "get_member_loa",
    "record_loa_bot_message",
    "get_expired_loa_bot_messages",
    "delete_loa_bot_message",
    "init_vc_pilot_tables",
    "add_pilot_mapping",
    "remove_pilot_mapping",
    "replace_pilot_mappings_cache",
    "get_pilot_mappings",
    "register_attendance_signup_panel",
    "get_attendance_signup_panel",
    "get_open_attendance_signup_panels",
    "close_attendance_signup_panel",
    "record_attendance_event_signup",
    "get_attendance_event_signups",
    "init_auction_tables",
    "insert_web_auction_requests_if_missing",
    "get_pending_units_count",
    "get_auction_requests_by_message_id",
    "get_auction_request_by_id",
    "save_auction_request_units",
    "can_edit_auction_message",
    "replace_auction_requests_for_message",
    "cancel_auction_requests_by_message_id",
    "get_unsynced_auction_requests",
    "mark_auction_requests_synced",
    "update_auction_request_status",
    "get_latest_processed_message_id",
    "get_pending_bidding_queue",
    "update_auction_request_canonical_item",
    "update_auction_request_item",
    "get_all_auction_requests",
    "get_user_active_bids",
    "get_member_queue_position",
    "cancel_single_auction_item",
    "get_all_pending_synced_auction_requests",
    "get_next_in_line",
    "flush_inactive_auction_bids",
    "get_auction_priority_list",
    "set_auction_priority_list",
    "get_auction_category_priorities",
    "set_auction_category_priorities",
    "normalize_auction_category",
    "normalize_utc_timestamp",
    "get_active_auction_items_dropdown",
    "get_item_bidders_live_queue",
    "award_auction_unit_direct",
    "pass_auction_unit_direct",
    "init_lineups_table",
    "save_tactical_lineup_db",
    "get_tactical_lineup_db",
    "init_job_change_tables",
    "create_job_change_request",
    "get_active_job_request",
    "get_job_change_request",
    "get_job_change_request_by_thread_id",
    "update_job_change_thread_id",
    "resolve_job_change_request",
    "get_user_job_history",
    "get_pending_revert_reminders",
    "update_job_revert_reminder_status",
    "has_newer_job_change_request",
    "init_submission_threads_table",
    "reserve_submission_thread",
    "get_current_submission_thread_record",
    "activate_submission_thread",
    "cancel_submission_thread_reservation",
    "get_submission_thread",
    "get_active_submission_thread",
    "begin_close_submission_thread",
    "complete_close_submission_thread",
    "revert_close_submission_thread",
    "cleanup_stale_reservations",
    "init_outbox_tables",
    "enqueue_outbox_event",
    "fetch_pending_outbox_events",
    "mark_outbox_event_completed",
    "mark_outbox_event_retry",
    "mark_outbox_event_failed",
    "prune_completed_outbox_events",
]

# Auto-initialize database tables on first import unless explicitly skipped
if os.environ.get("SKIP_DB_AUTO_INIT") != "1":
    initialize_all_databases(raise_on_error=False)

get_game_profile_by_id = get_game_profile
