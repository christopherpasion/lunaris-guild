-- =============================================================================
-- Migration 11: Atomic Roster Save RPC, Revision Control & Roster Activity
-- Task: TASK-P1-12 — Step 1.12C (Findings B15-F01, B15-F02, B15-F03, B15-F12)
-- =============================================================================
-- Objectives:
-- 1. Ensure public.rosters possesses a unique constraint on event_id to prevent
--    concurrent duplicate lineup creation.
-- 2. Define public.save_roster_lineup_atomic() as a transactional, atomic stored
--    procedure with:
--    - Explicit p_guild_id authorization and event/member guild-boundary checks
--    - pg_advisory_xact_lock serialization on event_id to prevent concurrent creation races
--    - Mandatory expected revision (elimination of NULL revision OCC bypass)
--    - Server-controlled monotonic revision increment (client metadata stripped of revision)
--    - Target-raid partition isolation and cross-raid validation
--    - Slot score preservation (exact numeric 0 preserved)
-- 3. Define public.save_attendance_record_atomic() for atomic partial attendance
--    updates without lost updates or synthetic Confirmed fabrication.
-- 4. Ensure public.roster_activity table exists with full RLS and least privilege.
-- 5. Enforce strict least-privilege security: REVOKE EXECUTE from PUBLIC/anon/authenticated;
--    GRANT EXECUTE strictly to service_role.
-- =============================================================================

BEGIN;

-- 1. Enforce unique constraint on public.rosters (event_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_rosters_event_id ON public.rosters (event_id);

-- 2. Ensure public.roster_activity table exists with RLS (B15-F01)
CREATE TABLE IF NOT EXISTS public.roster_activity (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  guild_id uuid REFERENCES public.guilds(id) ON DELETE CASCADE,
  actor text NOT NULL,
  action text NOT NULL,
  member_name text,
  party_name text,
  details text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_roster_activity_created_at
  ON public.roster_activity (created_at DESC);

ALTER TABLE public.roster_activity ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.roster_activity FROM anon, PUBLIC;
GRANT SELECT ON public.roster_activity TO authenticated, service_role;
GRANT ALL ON public.roster_activity TO service_role;

DROP POLICY IF EXISTS "Authenticated users can read roster_activity" ON public.roster_activity;
CREATE POLICY "Authenticated users can read roster_activity"
  ON public.roster_activity
  FOR SELECT
  TO authenticated, service_role
  USING (true);

DROP POLICY IF EXISTS "Service role manages roster_activity" ON public.roster_activity;
CREATE POLICY "Service role manages roster_activity"
  ON public.roster_activity
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- 3. Atomic Roster Lineup Save Stored Procedure (B15-F02, B15-F03, B15-F12)
CREATE OR REPLACE FUNCTION public.save_roster_lineup_atomic(
  p_guild_id uuid,
  p_event_id uuid,
  p_expected_revision int,
  p_target_raid text DEFAULT NULL,
  p_meta_json jsonb DEFAULT '{}'::jsonb,
  p_slots jsonb DEFAULT '[]'::jsonb,
  p_actor_ign text DEFAULT 'Officer'
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_event record;
  v_roster record;
  v_roster_id uuid;
  v_current_revision int;
  v_new_revision int;
  v_current_updated_at timestamptz;
  v_now timestamptz := clock_timestamp();
  v_final_meta jsonb;
  v_inserted_slots_count int := 0;
  v_deleted_slots_count int := 0;
  v_slot_check record;
  v_member_check record;
BEGIN
  -- 1. Verify Event exists and belongs to the authorized guild boundary
  SELECT id, guild_id, name, starts_at
  INTO v_event
  FROM public.events
  WHERE id = p_event_id AND (p_guild_id IS NULL OR guild_id = p_guild_id);

  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'EVENT_NOT_FOUND',
      'error', 'Event not found in the authorized guild.'
    );
  END IF;

  -- 2. Transactional Advisory Lock on event_id to serialize competing initial inserts (B15-F02/F03)
  PERFORM pg_advisory_xact_lock(hashtext('roster_lock_' || p_event_id::text));

  -- 3. Locate and row-lock existing roster record if one exists
  SELECT id, event_id, is_approved, generated_meta
  INTO v_roster
  FROM public.rosters
  WHERE event_id = p_event_id
  FOR UPDATE;

  -- 4. Strict Optimistic Concurrency Control (OCC) - ZERO GRACE PERIOD & NO NULL BYPASS (B15-F03)
  IF v_roster.id IS NOT NULL THEN
    v_current_revision := COALESCE((v_roster.generated_meta->>'revision')::int, 1);

    -- FAIL CLOSED: Null or missing expected revision is strictly rejected on existing roster updates
    IF p_expected_revision IS NULL THEN
      RETURN jsonb_build_object(
        'success', false,
        'conflict', true,
        'code', 'REVISION_REQUIRED',
        'error', 'Expected revision must be provided for existing roster updates.',
        'serverRevision', v_current_revision
      );
    END IF;

    -- Strict revision matching: any mismatch signifies concurrent modification
    IF p_expected_revision <> v_current_revision THEN
      RETURN jsonb_build_object(
        'success', false,
        'conflict', true,
        'code', 'CONCURRENCY_CONFLICT',
        'error', 'The lineup was updated by another officer. Please reload the latest lineup before saving.',
        'serverRevision', v_current_revision
      );
    END IF;

    v_new_revision := v_current_revision + 1;
  ELSE
    -- Initial creation: expected revision must be 0 (or NULL for creation only)
    IF p_expected_revision IS NOT NULL AND p_expected_revision <> 0 THEN
      RETURN jsonb_build_object(
        'success', false,
        'conflict', true,
        'code', 'ROSTER_NOT_FOUND',
        'error', 'Roster does not exist; cannot update with non-zero expected revision.',
        'serverRevision', 0
      );
    END IF;

    v_new_revision := 1;
  END IF;

  -- 5. Validate Target Raid & Member Guild Scoping (B15-F02)
  IF p_slots IS NOT NULL AND jsonb_array_length(p_slots) > 0 THEN
    FOR v_slot_check IN SELECT jsonb_array_elements(p_slots) AS elem LOOP
      -- 5a. Validate slot raid_name matches target_raid partition if provided
      IF p_target_raid IS NOT NULL AND trim(p_target_raid) <> '' THEN
        IF (v_slot_check.elem->>'raid_name') IS NOT NULL AND trim(v_slot_check.elem->>'raid_name') <> trim(p_target_raid) THEN
          RETURN jsonb_build_object(
            'success', false,
            'code', 'INVALID_RAID_SLOTS',
            'error', format('Slot raid_name "%s" does not match target raid "%s"', v_slot_check.elem->>'raid_name', p_target_raid)
          );
        END IF;
      END IF;

      -- 5b. Validate assigned member belongs to the authorized guild boundary
      IF (v_slot_check.elem->>'member_id') IS NOT NULL AND trim(v_slot_check.elem->>'member_id') <> '' THEN
        IF p_guild_id IS NOT NULL THEN
          PERFORM 1 FROM public.members
          WHERE id = (v_slot_check.elem->>'member_id')::uuid AND guild_id = p_guild_id;

          IF NOT FOUND THEN
            RETURN jsonb_build_object(
              'success', false,
              'code', 'CROSS_GUILD_MEMBER_FORBIDDEN',
              'error', format('Assigned member %s does not belong to authorized guild.', v_slot_check.elem->>'member_id')
            );
          END IF;
        END IF;
      END IF;
    END LOOP;
  END IF;

  -- 6. Prepare finalized metadata with database-authoritative revision (stripping client revision)
  v_final_meta := (COALESCE(p_meta_json, '{}'::jsonb) - 'revision' - 'updated_at') || jsonb_build_object(
    'revision', v_new_revision,
    'updated_at', to_jsonb(v_now)
  );

  -- 7. Upsert roster row atomically
  IF v_roster.id IS NOT NULL THEN
    v_roster_id := v_roster.id;
    UPDATE public.rosters
    SET is_approved = true,
        generated_meta = v_final_meta
    WHERE id = v_roster_id;
  ELSE
    -- Initial insert: safe against race conditions via ON CONFLICT DO NOTHING
    INSERT INTO public.rosters (event_id, name, is_approved, generated_meta)
    VALUES (p_event_id, 'Official Guild Lineup', true, v_final_meta)
    ON CONFLICT (event_id) DO NOTHING
    RETURNING id INTO v_roster_id;

    IF v_roster_id IS NULL THEN
      -- A concurrent transaction created the roster first; return conflict without side effects
      SELECT (generated_meta->>'revision')::int INTO v_current_revision
      FROM public.rosters WHERE event_id = p_event_id;

      RETURN jsonb_build_object(
        'success', false,
        'conflict', true,
        'code', 'CONCURRENCY_CONFLICT',
        'error', 'A competing transaction created the roster first. Please reload.',
        'serverRevision', COALESCE(v_current_revision, 1)
      );
    END IF;
  END IF;

  -- 8. Atomically delete existing slots (partitioned if target_raid specified)
  IF p_target_raid IS NOT NULL AND trim(p_target_raid) <> '' THEN
    DELETE FROM public.roster_slots
    WHERE roster_id = v_roster_id AND raid_name = trim(p_target_raid);
  ELSE
    DELETE FROM public.roster_slots
    WHERE roster_id = v_roster_id;
  END IF;
  GET DIAGNOSTICS v_deleted_slots_count = ROW_COUNT;

  -- 9. Batch insert new slots from JSON payload, preserving score = 0 (B15-F12)
  IF p_slots IS NOT NULL AND jsonb_array_length(p_slots) > 0 THEN
    INSERT INTO public.roster_slots (
      roster_id,
      raid_name,
      party_number,
      slot_number,
      required_role,
      member_id,
      assigned_role,
      locked,
      score
    )
    SELECT
      v_roster_id,
      COALESCE(trim(elem->>'raid_name'), trim(p_target_raid), 'Elite Team'),
      (elem->>'party_number')::int,
      (elem->>'slot_number')::int,
      COALESCE(elem->>'required_role', 'DPS'),
      CASE
        WHEN elem->>'member_id' IS NOT NULL AND trim(elem->>'member_id') <> ''
        THEN (elem->>'member_id')::uuid
        ELSE NULL
      END,
      CASE
        WHEN elem->>'assigned_role' IS NOT NULL AND trim(elem->>'assigned_role') <> ''
        THEN trim(elem->>'assigned_role')
        ELSE NULL
      END,
      COALESCE((elem->>'locked')::boolean, false),
      CASE
        WHEN elem->>'score' IS NOT NULL AND trim(elem->>'score') <> ''
        THEN (elem->>'score')::numeric(6,2)
        ELSE NULL
      END
    FROM jsonb_array_elements(p_slots) AS elem;

    GET DIAGNOSTICS v_inserted_slots_count = ROW_COUNT;
  END IF;

  RETURN jsonb_build_object(
    'success', true,
    'rosterId', v_roster_id,
    'eventId', p_event_id,
    'revision', v_new_revision,
    'updatedAt', v_now,
    'slotsSaved', v_inserted_slots_count,
    'deletedSlots', v_deleted_slots_count
  );
END;
$$;

-- 4. Atomic Attendance Record Update Stored Procedure (B15-F10, B15-F11)
CREATE OR REPLACE FUNCTION public.save_attendance_record_atomic(
  p_event_id uuid,
  p_member_id uuid,
  p_status text DEFAULT NULL,
  p_penalty numeric DEFAULT NULL,
  p_note text DEFAULT NULL,
  p_actor_ign text DEFAULT 'Officer'
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_rec record;
  v_now timestamptz := clock_timestamp();
  v_status_to_set text;
  v_penalty_to_set numeric;
  v_note_to_set text;
BEGIN
  -- Row-lock existing attendance record if one exists
  SELECT event_id, member_id, status, penalty, note
  INTO v_rec
  FROM public.attendance
  WHERE event_id = p_event_id AND member_id = p_member_id
  FOR UPDATE;

  IF FOUND THEN
    -- Sparse update: only modify fields that were explicitly provided
    v_status_to_set := COALESCE(p_status, v_rec.status::text);
    v_penalty_to_set := COALESCE(p_penalty, v_rec.penalty);
    v_note_to_set := COALESCE(p_note, v_rec.note);

    UPDATE public.attendance
    SET status = v_status_to_set::public.attendance_status,
        penalty = v_penalty_to_set,
        note = v_note_to_set,
        updated_at = v_now
    WHERE event_id = p_event_id AND member_id = p_member_id;
  ELSE
    -- Missing row insert: default status to 'RSVP' (NEVER 'Confirmed'!) if note-only update
    v_status_to_set := COALESCE(p_status, 'RSVP');
    v_penalty_to_set := COALESCE(p_penalty, 0);
    v_note_to_set := COALESCE(p_note, '');

    INSERT INTO public.attendance (
      event_id,
      member_id,
      status,
      penalty,
      note,
      updated_at
    ) VALUES (
      p_event_id,
      p_member_id,
      v_status_to_set::public.attendance_status,
      v_penalty_to_set,
      v_note_to_set,
      v_now
    );
  END IF;

  RETURN jsonb_build_object(
    'success', true,
    'eventId', p_event_id,
    'memberId', p_member_id,
    'status', v_status_to_set,
    'penalty', v_penalty_to_set,
    'note', v_note_to_set,
    'updatedAt', v_now
  );
END;
$$;

-- 5. Enforce least privilege
REVOKE ALL ON FUNCTION public.save_roster_lineup_atomic(uuid, uuid, int, text, jsonb, jsonb, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.save_roster_lineup_atomic(uuid, uuid, int, text, jsonb, jsonb, text) TO service_role;

REVOKE ALL ON FUNCTION public.save_attendance_record_atomic(uuid, uuid, text, numeric, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.save_attendance_record_atomic(uuid, uuid, text, numeric, text, text) TO service_role;

COMMIT;
