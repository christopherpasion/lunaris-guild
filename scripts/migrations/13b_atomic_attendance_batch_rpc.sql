-- =============================================================================
-- Migration 13b: Atomic Attendance Batch RPC, OCC, & Multi-Record Audit Logging
-- Task: TASK-P1-13 — Step 1.13B (Findings B20-F01, B20-F02, B20-F03, B20-F04)
-- =============================================================================
-- Objectives:
-- 1. Defines public.save_attendance_batch_atomic() for single-transaction atomic batch persistence:
--    - Replaces sequential N+1 HTTP loop with a single database transaction RPC (B20-F02).
--    - Mandatory non-null p_guild_id; fails closed if guild context is missing or invalid.
--    - Verifies event belongs to p_guild_id; fails closed if event not found or cross-guild.
--    - Verifies every submitted member belongs to p_guild_id (strict tenant boundary).
--    - Transactional advisory lock on event_id (attendance_lock_<event_id>).
--    - Batch size verification (<= 200 records; safe ceiling for 150-roster + bench).
--    - In-batch duplicate member check (fail-closed on duplicate member IDs).
--    - Strict attendance status validation against public.attendance_status enum.
--    - Strict Optimistic Concurrency Control (OCC): exact timestamp comparison down to
--      microsecond precision (NO date_trunc loss); rejects stale or missing tokens.
--    - Distinct first-create contract: expectedUpdatedAt must be null for non-existent row.
--    - Captures trigger-altered updated_at via RETURNING clause and returns per-record tokens.
--    - Server-authoritative penalty scale: No Show = 20, AFK = 15, Late = 5, others = 0.
--    - Transactional sparse upsert (preserves existing notes/penalties when omitted).
--    - Transactional audit log in public.roster_activity within the same database transaction.
-- 2. Strict security permissions: REVOKE EXECUTE from PUBLIC/anon/authenticated;
--    GRANT EXECUTE strictly to service_role.
-- =============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION public.save_attendance_batch_atomic(
  p_guild_id uuid,
  p_event_id uuid,
  p_records jsonb,
  p_actor_ign text DEFAULT 'Officer'
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_event record;
  v_now timestamptz := clock_timestamp();
  v_batch_size int;
  v_dup_check record;
  v_member_check record;
  v_status_check record;
  v_elem jsonb;
  v_member_id uuid;
  v_expected_updated_at timestamptz;
  v_raw_status text;
  v_input_status text;
  v_input_penalty numeric;
  v_input_note text;
  v_rec record;
  v_status_to_set text;
  v_penalty_to_set numeric;
  v_note_to_set text;
  v_actual_updated_at timestamptz;
  v_saved_count int := 0;
  v_updated_records jsonb := '[]'::jsonb;
BEGIN
  -- 1. Tenant Isolation Gate: Authoritative guild_id is strictly required
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'MISSING_GUILD_ID',
      'error', 'Authoritative guild_id is strictly required.'
    );
  END IF;

  IF p_event_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'MISSING_EVENT_ID',
      'error', 'Event ID is required.'
    );
  END IF;

  -- 2. Verify Event exists and belongs to the authorized guild boundary
  SELECT id, guild_id, name, starts_at
  INTO v_event
  FROM public.events
  WHERE id = p_event_id AND guild_id = p_guild_id;

  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'EVENT_NOT_FOUND',
      'error', 'Event not found in the authorized guild.'
    );
  END IF;

  -- 3. Transactional Advisory Lock on event_id to serialize concurrent attendance updates
  PERFORM pg_advisory_xact_lock(hashtext('attendance_lock_' || p_event_id::text));

  -- 4. Validate batch payload is a JSON array
  IF p_records IS NULL OR jsonb_typeof(p_records) <> 'array' THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'INVALID_RECORDS_PAYLOAD',
      'error', 'Attendance records must be a non-null JSON array.'
    );
  END IF;

  v_batch_size := jsonb_array_length(p_records);

  -- 5. Enforce batch size limit (maximum 200 records per batch: covers 150-roster + bench/trials)
  IF v_batch_size > 200 THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'BATCH_SIZE_EXCEEDED',
      'error', 'Batch size exceeds maximum limit of 200 records.'
    );
  END IF;

  IF v_batch_size = 0 THEN
    RETURN jsonb_build_object(
      'success', true,
      'eventId', p_event_id,
      'guildId', p_guild_id,
      'count', 0,
      'updatedAt', v_now,
      'updatedRecords', '[]'::jsonb
    );
  END IF;

  -- 6. Detect duplicate member_ids within the batch payload (fail-closed)
  SELECT (elem->>'memberId')::uuid AS dup_id, count(*) AS cnt
  INTO v_dup_check
  FROM jsonb_array_elements(p_records) AS elem
  WHERE elem->>'memberId' IS NOT NULL
  GROUP BY (elem->>'memberId')::uuid
  HAVING count(*) > 1
  LIMIT 1;

  IF FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'DUPLICATE_MEMBER_IN_BATCH',
      'error', 'Duplicate member_id found in batch payload: ' || v_dup_check.dup_id::text
    );
  END IF;

  -- 7. Verify all member_ids belong to the authorized guild boundary
  SELECT elem->>'memberId' AS invalid_member_id
  INTO v_member_check
  FROM jsonb_array_elements(p_records) AS elem
  WHERE elem->>'memberId' IS NOT NULL
    AND (elem->>'memberId')::uuid NOT IN (
      SELECT id FROM public.members WHERE guild_id = p_guild_id
    )
  LIMIT 1;

  IF FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'MEMBER_NOT_IN_GUILD',
      'error', 'Member ' || v_member_check.invalid_member_id || ' does not belong to the authorized guild.'
    );
  END IF;

  -- 8. Validate status values against permissible attendance statuses
  SELECT COALESCE(elem->>'duringStatus', elem->>'status') AS invalid_status
  INTO v_status_check
  FROM jsonb_array_elements(p_records) AS elem
  WHERE COALESCE(elem->>'duringStatus', elem->>'status') IS NOT NULL
    AND COALESCE(elem->>'duringStatus', elem->>'status') NOT IN (
      'Confirmed', 'Late', 'AFK', 'No Show', 'Excused', 'Unavailable', 'Undecided', 'RSVP'
    )
  LIMIT 1;

  IF FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'INVALID_STATUS',
      'error', 'Invalid attendance status: ' || v_status_check.invalid_status
    );
  END IF;

  -- =========================================================================
  -- PHASE 1: PRE-VALIDATION & ROW LOCKING PASS (NO WRITES PERFORMED)
  -- All OCC checks and row locks occur here BEFORE any row is updated or inserted.
  -- If any record fails OCC or has missing/invalid tokens, return immediately.
  -- Because zero writes have occurred, all-or-none atomicity is strictly preserved.
  -- =========================================================================
  FOR v_elem IN SELECT * FROM jsonb_array_elements(p_records) LOOP
    v_member_id := (v_elem->>'memberId')::uuid;

    IF v_elem ? 'expectedUpdatedAt' AND v_elem->>'expectedUpdatedAt' IS NOT NULL AND (v_elem->>'expectedUpdatedAt') <> '' THEN
      v_expected_updated_at := (v_elem->>'expectedUpdatedAt')::timestamptz;
    ELSE
      v_expected_updated_at := NULL;
    END IF;

    -- Row-lock existing record for update
    SELECT event_id, member_id, status, penalty, note, updated_at
    INTO v_rec
    FROM public.attendance
    WHERE event_id = p_event_id AND member_id = v_member_id
    FOR UPDATE;

    IF FOUND THEN
      -- Invariant 1: Existing row requires expectedUpdatedAt token (no blind overwrite)
      IF v_expected_updated_at IS NULL THEN
        RETURN jsonb_build_object(
          'success', false,
          'code', 'MISSING_OCC_TOKEN',
          'error', 'expectedUpdatedAt is required when updating existing attendance for member ' || v_member_id::text
        );
      END IF;

      -- Invariant 2: Strict OCC exact timestamp comparison (DEFECT 1)
      -- Disallows any timestamp drift, sub-millisecond deviation, or shared millisecond revisions
      IF v_rec.updated_at <> v_expected_updated_at THEN
        RETURN jsonb_build_object(
          'success', false,
          'code', 'CONCURRENCY_CONFLICT',
          'error', 'Attendance record for member ' || v_member_id::text || ' was modified concurrently. Please refresh.'
        );
      END IF;
    ELSE
      -- Invariant 3: First-create contract: expectedUpdatedAt must be null for non-existent row
      IF v_expected_updated_at IS NOT NULL THEN
        RETURN jsonb_build_object(
          'success', false,
          'code', 'CONCURRENCY_CONFLICT',
          'error', 'Attendance record for member ' || v_member_id::text || ' does not exist or was deleted concurrently.'
        );
      END IF;
    END IF;
  END LOOP;

  -- =========================================================================
  -- PHASE 2: MUTATION PASS (ALL RECORDS PRE-VALIDATED & LOCKED)
  -- Zero error RETURN statements exist in Phase 2.
  -- Uses RETURNING updated_at to capture exact trigger-modified timestamps.
  -- Accumulates per-record updated tokens mapped by memberId and eventId.
  -- =========================================================================
  FOR v_elem IN SELECT * FROM jsonb_array_elements(p_records) LOOP
    v_member_id := (v_elem->>'memberId')::uuid;

    v_raw_status := COALESCE(v_elem->>'duringStatus', v_elem->>'status', v_elem->>'beforeStatus');
    v_input_status := NULL;
    IF v_raw_status IS NOT NULL AND v_raw_status IN (
      'Confirmed', 'Late', 'AFK', 'No Show', 'Excused', 'Unavailable', 'Undecided', 'RSVP'
    ) THEN
      v_input_status := v_raw_status;
    END IF;

    v_input_penalty := NULL;
    IF v_elem ? 'penalty' AND v_elem->>'penalty' IS NOT NULL AND (v_elem->>'penalty') <> '' THEN
      v_input_penalty := (v_elem->>'penalty')::numeric;
    END IF;

    v_input_note := NULL;
    IF v_elem ? 'note' AND v_elem->>'note' IS NOT NULL THEN
      v_input_note := v_elem->>'note';
    END IF;

    SELECT event_id, member_id, status, penalty, note, updated_at
    INTO v_rec
    FROM public.attendance
    WHERE event_id = p_event_id AND member_id = v_member_id;

    IF FOUND THEN
      v_status_to_set := COALESCE(v_input_status, v_rec.status::text);
      v_penalty_to_set := COALESCE(
        v_input_penalty,
        CASE
          WHEN v_input_status IS NOT NULL THEN
            CASE v_input_status
              WHEN 'No Show' THEN 20
              WHEN 'AFK' THEN 15
              WHEN 'Late' THEN 5
              ELSE 0
            END
          ELSE v_rec.penalty
        END
      );
      v_note_to_set := COALESCE(v_input_note, v_rec.note);

      UPDATE public.attendance
      SET status = v_status_to_set::public.attendance_status,
          penalty = v_penalty_to_set,
          note = v_note_to_set,
          updated_at = v_now
      WHERE event_id = p_event_id AND member_id = v_member_id
      RETURNING updated_at INTO v_actual_updated_at;
    ELSE
      v_status_to_set := COALESCE(v_input_status, 'RSVP');
      v_penalty_to_set := COALESCE(
        v_input_penalty,
        CASE v_status_to_set
          WHEN 'No Show' THEN 20
          WHEN 'AFK' THEN 15
          WHEN 'Late' THEN 5
          ELSE 0
        END
      );
      v_note_to_set := COALESCE(v_input_note, '');

      INSERT INTO public.attendance (
        event_id,
        member_id,
        status,
        penalty,
        note,
        updated_at
      ) VALUES (
        p_event_id,
        v_member_id,
        v_status_to_set::public.attendance_status,
        v_penalty_to_set,
        v_note_to_set,
        v_now
      )
      RETURNING updated_at INTO v_actual_updated_at;
    END IF;

    v_updated_records := v_updated_records || jsonb_build_array(
      jsonb_build_object(
        'memberId', v_member_id,
        'eventId', p_event_id,
        'updatedAt', to_jsonb(v_actual_updated_at)
      )
    );

    v_saved_count := v_saved_count + 1;
  END LOOP;

  -- 10. Record transactional audit event in public.roster_activity within same transaction
  INSERT INTO public.roster_activity (
    guild_id,
    actor,
    action,
    member_name,
    party_name,
    details,
    created_at
  ) VALUES (
    p_guild_id,
    COALESCE(p_actor_ign, 'Officer'),
    'ATTENDANCE_BATCH_SAVE',
    NULL,
    NULL,
    'Saved attendance batch for ' || v_saved_count::text || ' members in event ' || v_event.name,
    v_now
  );

  RETURN jsonb_build_object(
    'success', true,
    'eventId', p_event_id,
    'guildId', p_guild_id,
    'count', v_saved_count,
    'updatedAt', v_now,
    'updatedRecords', v_updated_records
  );
END;
$$;

-- Enforce least privilege
REVOKE ALL ON FUNCTION public.save_attendance_batch_atomic(uuid, uuid, jsonb, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.save_attendance_batch_atomic(uuid, uuid, jsonb, text) TO service_role;

COMMIT;
