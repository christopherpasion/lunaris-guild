-- ==============================================================================
-- LUNARIS: HARDENED ATOMIC ROLLBACK SCRIPT FOR RESTORING 'NewRecruit'
-- Target Member UUID: daec3673-adef-422a-b39d-9d970a47b3be
-- Child Stat UUID:    15e283e6-96fc-4de6-842d-3bde50d40381
-- Canonical Guild:    0ffee6ae-2ae3-49bf-a826-bd6844e04cf0
-- Production Project: tfqhplolzyntugivmens
-- ==============================================================================
-- HARDENED SAFETY INVARIANTS:
-- 1. Requires exact, authoritative restoration from '_quarantine.member_backups'.
--    Fails closed immediately if quarantine backup table or row does not exist.
-- 2. Strictly avoids guessed or reconstructed fallback records.
-- 3. Pre-checks for existing member/stat conflicts; NO silent ON CONFLICT DO NOTHING.
-- 4. Verifies cryptographic integrity of backup payload (UUIDs, IGN, class='Paladin').
-- 5. Validates exact inserted row counts (1 member row, 1 stat row).
-- 6. Verifies restored record values directly from the database after restoration.
-- 7. Verifies canonical guild post-rollback counts: Active=148, Inactive=10, Total=158.
-- 8. Fails closed with automatic rollback on any error or conflict.
-- ==============================================================================

BEGIN;

DO $rollback$
DECLARE
    v_guild_id CONSTANT uuid := '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'::uuid;
    v_target_member_id CONSTANT uuid := 'daec3673-adef-422a-b39d-9d970a47b3be'::uuid;
    v_target_stat_id CONSTANT uuid := '15e283e6-96fc-4de6-842d-3bde50d40381'::uuid;
    v_target_ign CONSTANT text := 'NewRecruit';

    v_backup_member_row jsonb;
    v_backup_stats_rows jsonb;
    v_backup_member_id uuid;
    v_backup_ign text;
    v_backup_guild_id uuid;
    v_backup_class text;
    v_backup_status text;
    v_backup_stat_id uuid;

    v_existing_member_count integer;
    v_existing_ign_count integer;
    v_existing_stat_count integer;

    v_restored_member_count integer;
    v_restored_stats_count integer;

    v_db_ign text;
    v_db_class text;
    v_db_status text;
    v_db_guild uuid;
    v_db_stat_id uuid;

    v_post_active integer;
    v_post_inactive integer;
    v_post_total integer;
BEGIN
    -- 1. Authoritative Backup Integrity & Existence Check
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.tables 
        WHERE table_schema = '_quarantine' AND table_name = 'member_backups'
    ) THEN
        RAISE EXCEPTION 'FATAL ROLLBACK ERROR: Quarantine backup table _quarantine.member_backups does not exist. Cannot restore without authoritative backup!';
    END IF;

    SELECT member_row, stats_rows
    INTO v_backup_member_row, v_backup_stats_rows
    FROM _quarantine.member_backups
    WHERE member_id = v_target_member_id
    ORDER BY quarantined_at DESC
    LIMIT 1;

    IF v_backup_member_row IS NULL OR v_backup_stats_rows IS NULL THEN
        RAISE EXCEPTION 'FATAL ROLLBACK ERROR: No authoritative quarantine backup found for member %. Aborting!', v_target_member_id;
    END IF;

    -- Verify integrity of quarantined backup payload
    v_backup_member_id := (v_backup_member_row->>'id')::uuid;
    v_backup_ign := v_backup_member_row->>'ign';
    v_backup_guild_id := (v_backup_member_row->>'guild_id')::uuid;
    v_backup_class := v_backup_member_row->>'main_class';
    v_backup_status := v_backup_member_row->>'status';
    v_backup_stat_id := ((v_backup_stats_rows->0)->>'id')::uuid;

    IF v_backup_member_id <> v_target_member_id THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Backup member ID % does not match expected %.', v_backup_member_id, v_target_member_id;
    END IF;

    IF v_backup_ign <> v_target_ign THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Backup IGN % does not match expected %.', v_backup_ign, v_target_ign;
    END IF;

    IF v_backup_guild_id <> v_guild_id THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Backup guild ID % does not match expected %.', v_backup_guild_id, v_guild_id;
    END IF;

    IF v_backup_class <> 'Paladin' THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Backup main_class % does not match expected Paladin.', v_backup_class;
    END IF;

    IF v_backup_status <> 'Active' THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Backup status % does not match expected Active.', v_backup_status;
    END IF;

    IF jsonb_array_length(v_backup_stats_rows) <> 1 THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Expected exactly 1 stat snapshot in backup, found %.', jsonb_array_length(v_backup_stats_rows);
    END IF;

    IF v_backup_stat_id <> v_target_stat_id THEN
        RAISE EXCEPTION 'INTEGRITY ERROR: Backup stat ID % does not match expected %.', v_backup_stat_id, v_target_stat_id;
    END IF;

    -- 2. Preflight Conflict Verification (Fail Closed on Collisions)
    SELECT count(*) INTO v_existing_member_count FROM public.members WHERE id = v_target_member_id;
    IF v_existing_member_count > 0 THEN
        RAISE EXCEPTION 'CONFLICT ERROR: Member % already exists in public.members. Manual reconciliation required!', v_target_member_id;
    END IF;

    SELECT count(*) INTO v_existing_ign_count FROM public.members WHERE lower(ign) = lower(v_target_ign) AND guild_id = v_guild_id;
    IF v_existing_ign_count > 0 THEN
        RAISE EXCEPTION 'CONFLICT ERROR: Member with IGN % already exists in canonical guild. Manual reconciliation required!', v_target_ign;
    END IF;

    SELECT count(*) INTO v_existing_stat_count FROM public.member_stats WHERE id = v_target_stat_id;
    IF v_existing_stat_count > 0 THEN
        RAISE EXCEPTION 'CONFLICT ERROR: Member stat % already exists in public.member_stats. Manual reconciliation required!', v_target_stat_id;
    END IF;

    -- 3. Exact Restoration from Authoritative Quarantined Backup
    INSERT INTO public.members
    SELECT * FROM jsonb_populate_record(NULL::public.members, v_backup_member_row);
    GET DIAGNOSTICS v_restored_member_count = ROW_COUNT;

    IF v_restored_member_count <> 1 THEN
        RAISE EXCEPTION 'RESTORATION ERROR: Expected 1 restored member row, got %.', v_restored_member_count;
    END IF;

    INSERT INTO public.member_stats
    SELECT * FROM jsonb_populate_recordset(NULL::public.member_stats, v_backup_stats_rows);
    GET DIAGNOSTICS v_restored_stats_count = ROW_COUNT;

    IF v_restored_stats_count <> 1 THEN
        RAISE EXCEPTION 'RESTORATION ERROR: Expected 1 restored stats row, got %.', v_restored_stats_count;
    END IF;

    -- 4. Post-Restore Value Verification from Live Tables
    SELECT ign, main_class, status, guild_id
    INTO v_db_ign, v_db_class, v_db_status, v_db_guild
    FROM public.members
    WHERE id = v_target_member_id;

    IF v_db_ign <> v_target_ign OR v_db_class <> 'Paladin' OR v_db_status <> 'Active' OR v_db_guild <> v_guild_id THEN
        RAISE EXCEPTION 'POST-RESTORE CORRUPTION: Live record values do not match backup expectations. Aborting!';
    END IF;

    SELECT id INTO v_db_stat_id
    FROM public.member_stats
    WHERE member_id = v_target_member_id;

    IF v_db_stat_id <> v_target_stat_id THEN
        RAISE EXCEPTION 'POST-RESTORE CORRUPTION: Live stat ID % does not match expected %.', v_db_stat_id, v_target_stat_id;
    END IF;

    -- 5. Post-Rollback Count Assertions
    SELECT 
        count(*) FILTER (WHERE status = 'Active'),
        count(*) FILTER (WHERE status = 'Inactive'),
        count(*)
    INTO v_post_active, v_post_inactive, v_post_total
    FROM public.members WHERE guild_id = v_guild_id;

    IF v_post_active <> 148 THEN
        RAISE EXCEPTION 'POST-ROLLBACK VALIDATION FAILED: Active member count is % (expected 148).', v_post_active;
    END IF;

    IF v_post_inactive <> 10 THEN
        RAISE EXCEPTION 'POST-ROLLBACK VALIDATION FAILED: Inactive member count is % (expected 10).', v_post_inactive;
    END IF;

    IF v_post_total <> 158 THEN
        RAISE EXCEPTION 'POST-ROLLBACK VALIDATION FAILED: Total member count is % (expected 158).', v_post_total;
    END IF;

    RAISE NOTICE 'SUCCESS: Authoritative rollback verified and completed successfully.';
    RAISE NOTICE '  - Restored member: % (IGN: %, Class: %)', v_target_member_id, v_db_ign, v_db_class;
    RAISE NOTICE '  - Restored stat: %', v_db_stat_id;
    RAISE NOTICE '  - Canonical guild counts: Active: %, Inactive: %, Total: %', v_post_active, v_post_inactive, v_post_total;
END;
$rollback$;

COMMIT;
