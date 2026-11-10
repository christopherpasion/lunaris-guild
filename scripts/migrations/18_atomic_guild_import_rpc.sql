-- =============================================================================
-- Migration 18: Atomic Guild Roster Import & Provenance Synchronization RPC
-- Task: LUNARIS Authoritative Official CSV/Excel Import Architecture
-- =============================================================================
-- Objectives:
-- 1. Enforce that the entire official CSV/XLSX guild import executes within a single
--    PostgreSQL transaction boundary serialized via pg_advisory_xact_lock.
-- 2. Verify idempotency by checking file_checksum in public.audit_logs.
-- 3. Strictly enforce the authoritative 150-Active member ceiling (status = 'Active').
-- 4. Atomically apply:
--    - Member renames with automatic history preservation in previous_igns
--    - Class/job normalizations
--    - Approved stats snapshots with updated gearRating and title, preserving
--      all non-CSV combat stats (hp, atk, def, enhancements, multipliers)
--    - Confirmed new recruit creations
--    - Confirmed inactive transitions
--    - Persistent outbox audit log entry with sync_status = 'pending'
-- 5. Roll back entire batch on any violation or database failure.
-- 6. Restrict execution strictly to service_role.
-- =============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION public.apply_guild_import_atomic(
  p_guild_id uuid,
  p_import_payload jsonb,
  p_actor_ign text DEFAULT 'GodAdmin',
  p_actor_role text DEFAULT 'godadmin',
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_file_checksum text;
  v_filename text;
  v_active_count int;
  v_expected_final_count int;
  v_updated_count int := 0;
  v_new_count int := 0;
  v_inactive_count int := 0;
  v_row jsonb;
  v_member_id uuid;
  v_new_ign text;
  v_old_ign text;
  v_new_class text;
  v_gear_score numeric;
  v_title text;
  v_classification text;
  v_existing_prev_igns text[];
  v_prev_stats jsonb;
  v_merged_stats jsonb;
  v_now timestamptz := now();
BEGIN
  -- 1. Validate Guild ID
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'INVALID_GUILD',
      'error', 'Guild ID is required.'
    );
  END IF;

  -- 2. Transaction-scoped advisory lock to serialize concurrent bulk imports per guild
  PERFORM pg_advisory_xact_lock(hashtext('guild_import_' || p_guild_id::text));

  v_file_checksum := btrim(COALESCE(p_import_payload->>'file_checksum', ''));
  v_filename := btrim(COALESCE(p_import_payload->>'file_name', 'import.csv'));

  IF v_file_checksum = '' THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'MISSING_CHECKSUM',
      'error', 'Import payload is missing file checksum.'
    );
  END IF;

  -- 3. Idempotency Check: Reject duplicate import
  PERFORM 1 FROM public.audit_logs
  WHERE action = 'OFFICIAL_CSV_IMPORT'
    AND details->>'file_checksum' = v_file_checksum;

  IF FOUND THEN
    RETURN jsonb_build_object(
      'success', true,
      'already_imported', true,
      'code', 'ALREADY_IMPORTED',
      'message', format('File "%s" (SHA: %s) was already imported. Zero mutations applied.', v_filename, substring(v_file_checksum from 1 for 8))
    );
  END IF;

  -- 4. Check Unresolved Count
  IF COALESCE((p_import_payload->'summary'->>'unresolvedCount')::int, 0) > 0 THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'UNRESOLVED_IDENTITIES',
      'error', 'Cannot confirm import: All records must have an explicit verified outcome.'
    );
  END IF;

  -- 5. Process Rows
  FOR v_row IN SELECT * FROM jsonb_array_elements(COALESCE(p_import_payload->'rows', '[]'::jsonb))
  LOOP
    v_classification := v_row->>'classification';

    -- A. Updated or Renamed Active Member
    IF v_classification = 'updated' AND v_row->>'memberId' IS NOT NULL THEN
      v_member_id := (v_row->>'memberId')::uuid;
      v_new_ign := btrim(COALESCE(v_row->>'player', ''));
      v_new_class := btrim(COALESCE(v_row->>'normalizedClass', ''));
      v_gear_score := COALESCE((v_row->>'gearScore')::numeric, 0);
      v_title := btrim(COALESCE(v_row->>'title', ''));

      -- Fetch current member state with row lock
      SELECT previous_igns, ign INTO v_existing_prev_igns, v_old_ign
      FROM public.members
      WHERE id = v_member_id AND guild_id = p_guild_id
      FOR UPDATE;

      IF FOUND THEN
        v_existing_prev_igns := COALESCE(v_existing_prev_igns, ARRAY[]::text[]);
        IF v_old_ign <> v_new_ign AND NOT (v_old_ign = ANY(v_existing_prev_igns)) THEN
          v_existing_prev_igns := array_append(v_existing_prev_igns, v_old_ign);
        END IF;

        UPDATE public.members
        SET ign = v_new_ign,
            main_class = v_new_class,
            previous_igns = v_existing_prev_igns,
            updated_at = v_now
        WHERE id = v_member_id;

        -- Preserve all non-CSV combat stats, updating only gearRating and title
        SELECT stats INTO v_prev_stats
        FROM public.member_stats
        WHERE member_id = v_member_id
          AND (source IS NULL OR source != 'member_proof')
        ORDER BY captured_at DESC
        LIMIT 1;

        v_prev_stats := COALESCE(v_prev_stats, '{}'::jsonb);
        v_merged_stats := v_prev_stats || jsonb_build_object(
          'gearRating', v_gear_score,
          'title', COALESCE(NULLIF(v_title, ''), v_prev_stats->>'title', '')
        );

        INSERT INTO public.member_stats (
          member_id,
          stats,
          source,
          captured_at
        ) VALUES (
          v_member_id,
          v_merged_stats,
          'official_csv_import',
          v_now
        );

        v_updated_count := v_updated_count + 1;
      END IF;

    -- B. Confirmed New Member
    ELSIF v_classification = 'new' THEN
      v_new_ign := btrim(COALESCE(v_row->>'player', ''));
      v_new_class := btrim(COALESCE(v_row->>'normalizedClass', ''));
      v_gear_score := COALESCE((v_row->>'gearScore')::numeric, 0);
      v_title := btrim(COALESCE(v_row->>'title', ''));
      v_member_id := gen_random_uuid();

      INSERT INTO public.members (
        id,
        guild_id,
        ign,
        main_class,
        role,
        rank,
        status,
        main_team_assignment,
        previous_igns,
        created_at,
        updated_at
      ) VALUES (
        v_member_id,
        p_guild_id,
        v_new_ign,
        v_new_class,
        'DPS',
        'Member',
        'Active',
        'Bench',
        ARRAY[]::text[],
        v_now,
        v_now
      );

      INSERT INTO public.member_stats (
        member_id,
        stats,
        source,
        captured_at
      ) VALUES (
        v_member_id,
        jsonb_build_object('gearRating', v_gear_score, 'title', v_title),
        'official_csv_import',
        v_now
      );

      v_new_count := v_new_count + 1;

    -- C. Confirmed Proposed Inactive
    ELSIF v_classification = 'missing' AND v_row->>'memberId' IS NOT NULL THEN
      v_member_id := (v_row->>'memberId')::uuid;
      UPDATE public.members
      SET status = 'Inactive',
          updated_at = v_now
      WHERE id = v_member_id AND guild_id = p_guild_id;

      v_inactive_count := v_inactive_count + 1;
    END IF;
  END LOOP;

  -- 6. Enforce 150-Active Capacity Ceiling
  SELECT count(*) INTO v_active_count
  FROM public.members
  WHERE guild_id = p_guild_id AND status = 'Active';

  IF v_active_count > 150 THEN
    RAISE EXCEPTION 'Active guild membership (%) exceeds the maximum capacity of 150 members.', v_active_count;
  END IF;

  -- 7. Insert Persistent Outbox Audit Log
  INSERT INTO public.audit_logs (
    guild_id,
    category,
    action,
    entity_type,
    actor_ign,
    actor_role,
    target_name,
    client_ip,
    user_agent,
    details,
    created_at
  ) VALUES (
    p_guild_id,
    'GUILD_IMPORT',
    'OFFICIAL_CSV_IMPORT',
    'guild',
    COALESCE(p_actor_ign, 'GodAdmin'),
    COALESCE(p_actor_role, 'godadmin'),
    v_filename,
    p_client_ip,
    p_user_agent,
    p_import_payload || jsonb_build_object(
      'sync_status', 'pending',
      'final_active_count', v_active_count,
      'updated_count', v_updated_count,
      'new_count', v_new_count,
      'inactive_count', v_inactive_count,
      'applied_at', v_now
    ),
    v_now
  );

  RETURN jsonb_build_object(
    'success', true,
    'final_active_count', v_active_count,
    'updated_count', v_updated_count,
    'new_count', v_new_count,
    'inactive_count', v_inactive_count,
    'file_name', v_filename,
    'checksum', v_file_checksum
  );
END;
$$;

REVOKE ALL ON FUNCTION public.apply_guild_import_atomic(uuid, jsonb, text, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.apply_guild_import_atomic(uuid, jsonb, text, text, text, text) TO service_role;

COMMIT;
