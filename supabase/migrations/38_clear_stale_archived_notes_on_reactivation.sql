-- =============================================================================
-- Migration 38: Heal Stale Archival Notes on Active Members & Reactivation Cleanup
-- =============================================================================
-- Objectives:
-- 1. Heal any currently Active members in public.members whose notes still carry
--    stale pre-reactivation archival strings ('Archived%' or '%Left Guild%'),
--    such as 'Ais-san' ('Archived - Replaced by Soraka...'), ensuring 100% parity
--    between SQL Active count (150), Google Sheets (150), and Website Active count (150).
-- 2. Update apply_guild_import_atomic so reactivating an Inactive/returning member
--    automatically clears stale 'Archived' / 'Left Guild' notes.
-- =============================================================================

BEGIN;

-- 1. One-time data heal for currently Active members carrying stale archival notes
UPDATE public.members
SET notes = '',
    updated_at = now()
WHERE status = 'Active'
  AND COALESCE(notes, '') ~* '(archived|left guild)';

-- 2. Update apply_guild_import_atomic to clear stale archival notes on reactivation
CREATE OR REPLACE FUNCTION public.apply_guild_import_atomic(
  p_guild_id uuid,
  p_import_payload jsonb,
  p_actor_ign text DEFAULT 'GodAdmin'::text,
  p_actor_role text DEFAULT 'godadmin'::text,
  p_client_ip text DEFAULT NULL::text,
  p_user_agent text DEFAULT NULL::text
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
  v_file_checksum text;
  v_filename text;
  v_active_count int;
  v_updated_count int := 0;
  v_new_count int := 0;
  v_inactive_count int := 0;
  v_row jsonb;
  v_member_id uuid;
  v_new_ign text;
  v_old_ign text;
  v_old_class text;
  v_old_status text;
  v_new_class text;
  v_new_role text;
  v_class_changed boolean;
  v_gear_score numeric;
  v_title text;
  v_effective_title text;
  v_is_trailblazer_up boolean;
  v_old_has_ult boolean;
  v_classification text;
  v_existing_prev_igns text[];
  v_prev_stats jsonb;
  v_merged_stats jsonb;
  v_assigned_slot int;
  v_existing_slot int;
  v_pending_slot_member_ids uuid[] := ARRAY[]::uuid[];
  v_now timestamptz := now();
BEGIN
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object('success', false, 'code', 'INVALID_GUILD', 'error', 'Guild ID is required.');
  END IF;

  PERFORM pg_advisory_xact_lock(hashtext('guild_import_' || p_guild_id::text));

  v_file_checksum := btrim(COALESCE(p_import_payload->>'file_checksum', ''));
  v_filename := btrim(COALESCE(p_import_payload->>'file_name', 'import.csv'));

  IF v_file_checksum = '' THEN
    RETURN jsonb_build_object('success', false, 'code', 'MISSING_CHECKSUM', 'error', 'Import payload is missing file checksum.');
  END IF;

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

  IF COALESCE((p_import_payload->'summary'->>'unresolvedCount')::int, 0) > 0 THEN
    RETURN jsonb_build_object('success', false, 'code', 'UNRESOLVED_IDENTITIES', 'error', 'Cannot confirm import: All records must have an explicit verified outcome.');
  END IF;

  FOR v_row IN SELECT * FROM jsonb_array_elements(COALESCE(p_import_payload->'rows', '[]'::jsonb))
  LOOP
    v_classification := v_row->>'classification';

    -- A. Updated, Renamed, or Admin-Reactivated Member
    IF v_classification IN ('updated', 'returning') AND v_row->>'memberId' IS NOT NULL THEN
      v_member_id := (v_row->>'memberId')::uuid;
      v_new_ign := btrim(COALESCE(v_row->>'player', ''));
      v_new_class := btrim(COALESCE(v_row->>'normalizedClass', ''));
      v_gear_score := COALESCE((v_row->>'gearScore')::numeric, 0);
      v_title := btrim(COALESCE(v_row->>'title', ''));

      SELECT previous_igns, ign, main_class, status, COALESCE(has_ultimate, false)
      INTO v_existing_prev_igns, v_old_ign, v_old_class, v_old_status, v_old_has_ult
      FROM public.members
      WHERE id = v_member_id AND guild_id = p_guild_id
      FOR UPDATE;

      IF FOUND THEN
        v_existing_prev_igns := COALESCE(v_existing_prev_igns, ARRAY[]::text[]);
        IF v_old_ign <> v_new_ign AND NOT (v_old_ign = ANY(v_existing_prev_igns)) THEN
          v_existing_prev_igns := array_append(v_existing_prev_igns, v_old_ign);
        END IF;

        v_class_changed := (lower(btrim(COALESCE(v_old_class, ''))) <> lower(btrim(COALESCE(v_new_class, ''))));
        v_new_role := CASE
          WHEN v_new_class = 'High Priest' THEN 'Healer'
          WHEN v_new_class IN ('Professor', 'Bard', 'Dancer', 'Whitesmith') THEN 'Support'
          WHEN v_new_class IN ('Paladin', 'Lord Knight') THEN 'Tank'
          ELSE 'DPS'
        END;

        SELECT stats INTO v_prev_stats
        FROM public.member_stats
        WHERE member_id = v_member_id
          AND (source IS NULL OR source != 'member_proof')
        ORDER BY captured_at DESC
        LIMIT 1;

        v_prev_stats := COALESCE(v_prev_stats, '{}'::jsonb);
        v_effective_title := COALESCE(NULLIF(v_title, ''), v_prev_stats->>'title', '');
        v_is_trailblazer_up := (v_effective_title ~* '^(trailblazer|pioneer|dawnbringer)(\s|$)');

        UPDATE public.members
        SET ign = v_new_ign,
            main_class = v_new_class,
            status = 'Active',
            notes = CASE
              WHEN COALESCE(notes, '') ~* '(archived|left guild)' THEN ''
              ELSE notes
            END,
            build_type = CASE
              WHEN v_class_changed THEN ''
              WHEN lower(btrim(COALESCE(build_type, ''))) = lower(btrim(COALESCE(v_new_class, ''))) THEN ''
              WHEN lower(btrim(COALESCE(build_type, ''))) = lower(btrim(COALESCE(v_old_class, ''))) THEN ''
              WHEN lower(btrim(COALESCE(build_type, ''))) = 'general' THEN ''
              ELSE build_type
            END,
            role = CASE
              WHEN v_class_changed THEN v_new_role
              ELSE COALESCE(NULLIF(btrim(role), ''), v_new_role)
            END,
            previous_igns = v_existing_prev_igns,
            has_ultimate = COALESCE(has_ultimate, false) OR v_is_trailblazer_up,
            updated_at = v_now
        WHERE id = v_member_id;

        v_merged_stats := v_prev_stats || jsonb_build_object(
          'gearRating', v_gear_score,
          'title', v_effective_title,
          'has_ultimate', (v_old_has_ult OR v_is_trailblazer_up)
        );
        IF v_class_changed THEN
          v_merged_stats := v_merged_stats - 'build_type';
        END IF;

        INSERT INTO public.member_stats (member_id, stats, source, captured_at)
        VALUES (v_member_id, v_merged_stats, 'official_csv_import', v_now);

        -- If this member was reactivated from Inactive, ensure they have an active roster slot
        IF COALESCE(v_old_status, '') <> 'Active' THEN
          SELECT slot_number INTO v_existing_slot
          FROM public.guild_roster_slots
          WHERE guild_id = p_guild_id AND member_id = v_member_id
          LIMIT 1
          FOR UPDATE;

          IF v_existing_slot IS NOT NULL THEN
            UPDATE public.guild_roster_slots
            SET slot_state = 'OCCUPIED',
                updated_at = v_now,
                notes = 'Reactivated via official import'
            WHERE guild_id = p_guild_id AND slot_number = v_existing_slot;
          ELSE
            SELECT slot_number INTO v_assigned_slot
            FROM public.guild_roster_slots
            WHERE guild_id = p_guild_id AND slot_state = 'AVAILABLE' AND member_id IS NULL
            ORDER BY slot_number ASC
            LIMIT 1
            FOR UPDATE;

            IF v_assigned_slot IS NOT NULL THEN
              UPDATE public.guild_roster_slots
              SET member_id = v_member_id,
                  slot_state = 'OCCUPIED',
                  assigned_at = v_now,
                  updated_at = v_now,
                  notes = 'Assigned via official import reactivation'
              WHERE guild_id = p_guild_id AND slot_number = v_assigned_slot;
            ELSE
              v_pending_slot_member_ids := array_append(v_pending_slot_member_ids, v_member_id);
            END IF;
          END IF;
        END IF;

        v_updated_count := v_updated_count + 1;
      END IF;

    -- B. Confirmed New Member (with conflict-safe Inactive fallback)
    ELSIF v_classification = 'new' THEN
      v_new_ign := btrim(COALESCE(v_row->>'player', ''));
      v_new_class := btrim(COALESCE(v_row->>'normalizedClass', ''));
      v_gear_score := COALESCE((v_row->>'gearScore')::numeric, 0);
      v_title := btrim(COALESCE(v_row->>'title', ''));
      v_is_trailblazer_up := (v_title ~* '^(trailblazer|pioneer|dawnbringer)(\s|$)');
      v_new_role := CASE
        WHEN v_new_class = 'High Priest' THEN 'Healer'
        WHEN v_new_class IN ('Professor', 'Bard', 'Dancer', 'Whitesmith') THEN 'Support'
        WHEN v_new_class IN ('Paladin', 'Lord Knight') THEN 'Tank'
        ELSE 'DPS'
      END;

      -- Check if a member with the same IGN already exists (e.g. Inactive record)
      SELECT id, main_class, COALESCE(has_ultimate, false)
      INTO v_member_id, v_old_class, v_old_has_ult
      FROM public.members
      WHERE guild_id = p_guild_id AND lower(btrim(ign)) = lower(v_new_ign)
      LIMIT 1
      FOR UPDATE;

      IF FOUND THEN
        v_class_changed := (lower(btrim(COALESCE(v_old_class, ''))) <> lower(btrim(COALESCE(v_new_class, ''))));
        UPDATE public.members
        SET ign = v_new_ign,
            main_class = v_new_class,
            status = 'Active',
            notes = CASE
              WHEN COALESCE(notes, '') ~* '(archived|left guild)' THEN ''
              ELSE notes
            END,
            build_type = CASE WHEN v_class_changed THEN '' ELSE COALESCE(build_type, '') END,
            role = v_new_role,
            has_ultimate = v_old_has_ult OR v_is_trailblazer_up,
            updated_at = v_now
        WHERE id = v_member_id;
      ELSE
        v_member_id := gen_random_uuid();
        INSERT INTO public.members (
          id, guild_id, ign, main_class, build_type, role, rank, status, main_team_assignment, has_ultimate, previous_igns, created_at, updated_at
        ) VALUES (
          v_member_id, p_guild_id, v_new_ign, v_new_class, '', v_new_role, 'Member', 'Active', 'Bench', v_is_trailblazer_up, ARRAY[]::text[], v_now, v_now
        );
      END IF;

      INSERT INTO public.member_stats (member_id, stats, source, captured_at)
      VALUES (
        v_member_id,
        jsonb_build_object('gearRating', v_gear_score, 'title', v_title, 'has_ultimate', v_is_trailblazer_up),
        'official_csv_import',
        v_now
      );

      v_new_count := v_new_count + 1;

      SELECT slot_number INTO v_existing_slot
      FROM public.guild_roster_slots
      WHERE guild_id = p_guild_id AND member_id = v_member_id
      LIMIT 1
      FOR UPDATE;

      IF v_existing_slot IS NOT NULL THEN
        UPDATE public.guild_roster_slots
        SET slot_state = 'OCCUPIED',
            updated_at = v_now,
            notes = 'Reactivated via official import'
        WHERE guild_id = p_guild_id AND slot_number = v_existing_slot;
      ELSE
        SELECT slot_number INTO v_assigned_slot
        FROM public.guild_roster_slots
        WHERE guild_id = p_guild_id AND slot_state = 'AVAILABLE' AND member_id IS NULL
        ORDER BY slot_number ASC
        LIMIT 1
        FOR UPDATE;

        IF v_assigned_slot IS NOT NULL THEN
          UPDATE public.guild_roster_slots
          SET member_id = v_member_id,
              slot_state = 'OCCUPIED',
              assigned_at = v_now,
              updated_at = v_now,
              notes = 'Assigned via official import'
          WHERE guild_id = p_guild_id AND slot_number = v_assigned_slot;
        ELSE
          v_pending_slot_member_ids := array_append(v_pending_slot_member_ids, v_member_id);
        END IF;
      END IF;

    -- C. Confirmed Proposed Inactive Member
    ELSIF v_classification = 'missing' AND v_row->>'memberId' IS NOT NULL THEN
      v_member_id := (v_row->>'memberId')::uuid;
      UPDATE public.members
      SET status = 'Inactive',
          updated_at = v_now
      WHERE id = v_member_id AND guild_id = p_guild_id;

      UPDATE public.guild_roster_slots
      SET slot_state = 'PENDING_ARCHIVE',
          updated_at = v_now,
          notes = 'Member deactivated via official import; awaiting physical Sheet archival'
      WHERE guild_id = p_guild_id AND member_id = v_member_id;

      v_inactive_count := v_inactive_count + 1;
    END IF;
  END LOOP;

  SELECT count(*) INTO v_active_count
  FROM public.members
  WHERE guild_id = p_guild_id AND status = 'Active';

  IF v_active_count > 150 THEN
    RAISE EXCEPTION 'Active guild membership (%) exceeds the maximum capacity of 150 members.', v_active_count;
  END IF;

  INSERT INTO public.audit_logs (
    guild_id, category, action, entity_type, actor_ign, actor_role, target_name, client_ip, user_agent, details, created_at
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
      'pending_slot_member_ids', to_jsonb(v_pending_slot_member_ids),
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
    'pending_slot_count', COALESCE(array_length(v_pending_slot_member_ids, 1), 0),
    'pending_slot_member_ids', to_jsonb(v_pending_slot_member_ids),
    'file_name', v_filename,
    'checksum', v_file_checksum
  );
END;
$function$;

REVOKE ALL ON FUNCTION public.apply_guild_import_atomic(uuid, jsonb, text, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.apply_guild_import_atomic(uuid, jsonb, text, text, text, text) TO service_role;

COMMIT;
