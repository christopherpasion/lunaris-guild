-- ==============================================================================
-- LUNARIS: FAIL-CLOSED ATOMIC CLEANUP FOR ARTIFICIAL TEST MEMBER 'NewRecruit'
-- Target Member UUID: daec3673-adef-422a-b39d-9d970a47b3be
-- Target IGN:         NewRecruit
-- Child Stat UUID:    15e283e6-96fc-4de6-842d-3bde50d40381
-- Canonical Guild:    0ffee6ae-2ae3-49bf-a826-bd6844e04cf0
-- Production Project: tfqhplolzyntugivmens
-- ==============================================================================
-- SAFETY GUARANTEES:
-- 1. All operations execute inside an atomic transaction (BEGIN ... COMMIT).
-- 2. Complete original rows are preserved in restricted schema '_quarantine'
--    (NOT exposed to PostgREST API; PUBLIC, anon, and authenticated access revoked).
-- 3. Preflight locks target row with FOR UPDATE and validates identity and guild.
-- 4. Checks actual production schema foreign keys (member_id column in guild_roster_slots,
--    roster_slots, attendance, attendance_loas, bids, allocations).
-- 5. Checks application tables by IGN (web_accounts, portal_otps, job_change_requests, auction_requests).
-- 6. Validates exact deleted row count (exactly 1 stat row, 1 member row).
-- 7. Verifies canonical guild post-cleanup counts: Active=147, Inactive=10, Total=157.
-- 8. Fails closed with automatic rollback on any assertion violation or error.
-- ==============================================================================

BEGIN;

DO $cleanup$
DECLARE
    v_guild_id CONSTANT uuid := '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'::uuid;
    v_target_member_id CONSTANT uuid := 'daec3673-adef-422a-b39d-9d970a47b3be'::uuid;
    v_expected_stat_id CONSTANT uuid := '15e283e6-96fc-4de6-842d-3bde50d40381'::uuid;
    v_target_ign CONSTANT text := 'NewRecruit';
    
    v_found_ign text;
    v_found_status text;
    v_found_guild uuid;
    v_found_class text;
    
    v_stat_count integer;
    v_stat_id uuid;
    
    v_dep_count integer;
    v_deleted_stats_count integer;
    v_deleted_members_count integer;
    
    v_post_active integer;
    v_post_inactive integer;
    v_post_total integer;
BEGIN
    -- 1. Preflight Project & Guild Check
    IF NOT EXISTS (SELECT 1 FROM public.guilds WHERE id = v_guild_id) THEN
        RAISE EXCEPTION 'PREFLIGHT FAILED: Canonical guild % does not exist in this database.', v_guild_id;
    END IF;

    -- 2. Lock & Verify the exact target member record
    SELECT ign, status, guild_id, main_class
    INTO v_found_ign, v_found_status, v_found_guild, v_found_class
    FROM public.members
    WHERE id = v_target_member_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'PREFLIGHT FAILED: Target member % not found in public.members.', v_target_member_id;
    END IF;

    IF v_found_ign <> v_target_ign THEN
        RAISE EXCEPTION 'IDENTITY MISMATCH: Member % has IGN % (expected %). Aborting!', v_target_member_id, v_found_ign, v_target_ign;
    END IF;

    IF v_found_guild <> v_guild_id THEN
        RAISE EXCEPTION 'GUILD MISMATCH: Member % belongs to guild % (expected %). Aborting!', v_target_member_id, v_found_guild, v_guild_id;
    END IF;

    IF v_found_status <> 'Active' THEN
        RAISE EXCEPTION 'STATUS MISMATCH: Member % has status % (expected Active). Aborting!', v_target_member_id, v_found_status;
    END IF;

    -- 3. Lock & Verify child member_stats record
    SELECT count(*)
    INTO v_stat_count
    FROM public.member_stats
    WHERE member_id = v_target_member_id;

    IF v_stat_count <> 1 THEN
        RAISE EXCEPTION 'STATS COUNT MISMATCH: Expected exactly 1 member_stats record for %, found %. Aborting!', v_target_member_id, v_stat_count;
    END IF;

    SELECT id
    INTO v_stat_id
    FROM public.member_stats
    WHERE member_id = v_target_member_id
    LIMIT 1;

    IF v_stat_id <> v_expected_stat_id THEN
        RAISE EXCEPTION 'STAT ID MISMATCH: Found stat id % (expected %). Aborting!', v_stat_id, v_expected_stat_id;
    END IF;

    -- 4. Check actual production foreign keys & dependencies
    -- 4a. guild_roster_slots (actual production column: member_id)
    SELECT count(*) INTO v_dep_count FROM public.guild_roster_slots WHERE member_id = v_target_member_id;
    IF v_dep_count > 0 THEN
        RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member % is bound to % guild roster slot(s). Aborting!', v_target_member_id, v_dep_count;
    END IF;

    -- 4b. roster_slots (actual production column: member_id)
    SELECT count(*) INTO v_dep_count FROM public.roster_slots WHERE member_id = v_target_member_id;
    IF v_dep_count > 0 THEN
        RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member % is bound to % roster slot(s). Aborting!', v_target_member_id, v_dep_count;
    END IF;

    -- 4c. attendance (actual production column: member_id)
    SELECT count(*) INTO v_dep_count FROM public.attendance WHERE member_id = v_target_member_id;
    IF v_dep_count > 0 THEN
        RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member % has % attendance record(s). Aborting!', v_target_member_id, v_dep_count;
    END IF;

    -- 4d. attendance_loas (actual production column: member_id)
    SELECT count(*) INTO v_dep_count FROM public.attendance_loas WHERE member_id = v_target_member_id;
    IF v_dep_count > 0 THEN
        RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member % has % attendance LOA record(s). Aborting!', v_target_member_id, v_dep_count;
    END IF;

    -- 4e. bids (actual production column: member_id)
    SELECT count(*) INTO v_dep_count FROM public.bids WHERE member_id = v_target_member_id;
    IF v_dep_count > 0 THEN
        RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member % has % bid record(s). Aborting!', v_target_member_id, v_dep_count;
    END IF;

    -- 4f. allocations (actual production column: member_id)
    SELECT count(*) INTO v_dep_count FROM public.allocations WHERE member_id = v_target_member_id;
    IF v_dep_count > 0 THEN
        RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member % has % allocation record(s). Aborting!', v_target_member_id, v_dep_count;
    END IF;

    -- 4g. web_accounts (column: ign)
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'web_accounts') THEN
        EXECUTE 'SELECT count(*) FROM public.web_accounts WHERE lower(ign) = lower($1)' INTO v_dep_count USING v_target_ign;
        IF v_dep_count > 0 THEN
            RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member IGN % has % web account record(s). Aborting!', v_target_ign, v_dep_count;
        END IF;
    END IF;

    -- 4h. portal_otps (column: ign)
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'portal_otps') THEN
        EXECUTE 'SELECT count(*) FROM public.portal_otps WHERE lower(ign) = lower($1)' INTO v_dep_count USING v_target_ign;
        IF v_dep_count > 0 THEN
            RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member IGN % has % portal OTP record(s). Aborting!', v_target_ign, v_dep_count;
        END IF;
    END IF;

    -- 4i. job_change_requests (column: ign)
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'job_change_requests') THEN
        EXECUTE 'SELECT count(*) FROM public.job_change_requests WHERE lower(ign) = lower($1)' INTO v_dep_count USING v_target_ign;
        IF v_dep_count > 0 THEN
            RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member IGN % has % job change request record(s). Aborting!', v_target_ign, v_dep_count;
        END IF;
    END IF;

    -- 4j. auction_requests (column: ign)
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'auction_requests') THEN
        EXECUTE 'SELECT count(*) FROM public.auction_requests WHERE lower(ign) = lower($1)' INTO v_dep_count USING v_target_ign;
        IF v_dep_count > 0 THEN
            RAISE EXCEPTION 'DEPENDENCY VIOLATION: Member IGN % has % auction request record(s). Aborting!', v_target_ign, v_dep_count;
        END IF;
    END IF;

    -- 5. Create restricted quarantine backup schema & table outside public API schema
    -- Strictly isolated: PUBLIC, anon, and authenticated roles explicitly revoked
    EXECUTE 'CREATE SCHEMA IF NOT EXISTS _quarantine';
    EXECUTE 'REVOKE ALL ON SCHEMA _quarantine FROM PUBLIC, anon, authenticated';
    
    EXECUTE 'CREATE TABLE IF NOT EXISTS _quarantine.member_backups (' ||
            '  backup_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),' ||
            '  member_id uuid NOT NULL,' ||
            '  ign text NOT NULL,' ||
            '  member_row jsonb NOT NULL,' ||
            '  stats_rows jsonb NOT NULL,' ||
            '  quarantined_at timestamptz NOT NULL DEFAULT now(),' ||
            '  reason text NOT NULL' ||
            ')';
    EXECUTE 'REVOKE ALL ON TABLE _quarantine.member_backups FROM PUBLIC, anon, authenticated';
    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA _quarantine REVOKE ALL ON TABLES FROM PUBLIC, anon, authenticated';

    INSERT INTO _quarantine.member_backups (member_id, ign, member_row, stats_rows, reason)
    VALUES (
        v_target_member_id,
        v_target_ign,
        (SELECT to_jsonb(m.*) FROM public.members m WHERE m.id = v_target_member_id),
        (SELECT jsonb_agg(to_jsonb(s.*)) FROM public.member_stats s WHERE s.member_id = v_target_member_id),
        'Accidental test insertion cleanup (unmocked staging test)'
    );

    -- 6. Execute atomic deletions
    DELETE FROM public.member_stats
    WHERE member_id = v_target_member_id AND id = v_expected_stat_id;
    GET DIAGNOSTICS v_deleted_stats_count = ROW_COUNT;

    IF v_deleted_stats_count <> 1 THEN
        RAISE EXCEPTION 'AFFECTED ROWS ERROR: Expected 1 deleted member_stats row, got %. Aborting!', v_deleted_stats_count;
    END IF;

    DELETE FROM public.members
    WHERE id = v_target_member_id AND ign = v_target_ign;
    GET DIAGNOSTICS v_deleted_members_count = ROW_COUNT;

    IF v_deleted_members_count <> 1 THEN
        RAISE EXCEPTION 'AFFECTED ROWS ERROR: Expected 1 deleted members row, got %. Aborting!', v_deleted_members_count;
    END IF;

    -- 7. Validate Post-Execution Member Counts for Canonical Guild
    SELECT 
        count(*) FILTER (WHERE status = 'Active'),
        count(*) FILTER (WHERE status = 'Inactive'),
        count(*)
    INTO v_post_active, v_post_inactive, v_post_total
    FROM public.members
    WHERE guild_id = v_guild_id;

    IF v_post_active <> 147 THEN
        RAISE EXCEPTION 'POST-VALIDATION FAILED: Active member count is % (expected 147). Aborting!', v_post_active;
    END IF;

    IF v_post_inactive <> 10 THEN
        RAISE EXCEPTION 'POST-VALIDATION FAILED: Inactive member count is % (expected 10). Aborting!', v_post_inactive;
    END IF;

    IF v_post_total <> 157 THEN
        RAISE EXCEPTION 'POST-VALIDATION FAILED: Total member count is % (expected 157). Aborting!', v_post_total;
    END IF;

    RAISE NOTICE 'SUCCESS: NewRecruit cleanup verified and completed successfully.';
    RAISE NOTICE '  - Deleted stats row: % (id: %)', v_deleted_stats_count, v_expected_stat_id;
    RAISE NOTICE '  - Deleted member row: % (id: %, ign: %)', v_deleted_members_count, v_target_member_id, v_target_ign;
    RAISE NOTICE '  - Final canonical guild counts: Active: %, Inactive: %, Total: %', v_post_active, v_post_inactive, v_post_total;
END;
$cleanup$;

COMMIT;
