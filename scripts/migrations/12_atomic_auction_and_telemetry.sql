-- =============================================================================
-- Migration 12: Atomic Auction Award, Priority Mutations & Telemetry Hardening
-- Task: TASK-P1-12 — Step 1.12D (Findings B15-F04, B15-F05, B15-F06, B15-F07, B15-F14, B15-F16)
-- =============================================================================
-- Objectives:
-- 1. Add awarded_at timestamp to public.auction_requests for correct award ordering (B15-F14).
-- 2. Define public.award_auction_request_atomic() for transactional, atomic auction awards:
--    - Row-level locking on auction_requests FOR UPDATE
--    - Exact status check (must be 'Pending') preventing double awards
--    - Expected IGN and canonical item validation
--    - Transactional round-robin queue rotation (shifting remaining pending bids to tail)
--    - Transactional removal from priority list (guild_settings) if requested
--    - Transactional audit log recording inside the same database transaction (B15-F04)
-- 3. Define public.update_auction_priority_atomic() for serialized priority list mutations:
--    - Advisory transaction lock on guild priority to prevent concurrent lost updates (B15-F06)
--    - Row-level lock on public.guild_settings FOR UPDATE
--    - Transactional audit log recording inside the same database transaction (B15-F07)
-- 4. Enforce strict least-privilege security: REVOKE EXECUTE from PUBLIC/anon/authenticated;
--    GRANT EXECUTE strictly to service_role.
-- =============================================================================

BEGIN;

-- 1. Ensure public.guild_settings table exists and configure strict RLS
CREATE TABLE IF NOT EXISTS public.guild_settings (
  key text PRIMARY KEY,
  value text NOT NULL
);

ALTER TABLE public.guild_settings ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.guild_settings FROM PUBLIC, anon;
GRANT SELECT ON public.guild_settings TO authenticated;
GRANT ALL ON public.guild_settings TO service_role;

DROP POLICY IF EXISTS "Authenticated users can read guild settings" ON public.guild_settings;
CREATE POLICY "Authenticated users can read guild settings" ON public.guild_settings
  FOR SELECT TO authenticated, service_role USING (true);

DROP POLICY IF EXISTS "Service role manages guild settings" ON public.guild_settings;
CREATE POLICY "Service role manages guild settings" ON public.guild_settings
  FOR ALL TO service_role USING (true) WITH CHECK (true);

-- 2. Add columns and indexes to public.auction_requests (B15-F04, B15-F14, Timestamp Preservation)
ALTER TABLE public.auction_requests
  ADD COLUMN IF NOT EXISTS guild_id uuid REFERENCES public.guilds(id),
  ADD COLUMN IF NOT EXISTS awarded_at timestamptz,
  ADD COLUMN IF NOT EXISTS original_created_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_auction_requests_guild_id
  ON public.auction_requests (guild_id);

CREATE INDEX IF NOT EXISTS idx_auction_requests_awarded_at
  ON public.auction_requests (awarded_at DESC)
  WHERE status = 'Awarded';

-- 3. Atomic Auction Award Stored Procedure (B15-F04, B15-F14)
CREATE OR REPLACE FUNCTION public.award_auction_request_atomic(
  p_guild_id uuid,
  p_request_id text,
  p_actor_ign text,
  p_actor_role text DEFAULT 'admin',
  p_expected_ign text DEFAULT NULL,
  p_expected_item text DEFAULT NULL,
  p_remove_from_priority boolean DEFAULT false,
  p_category text DEFAULT NULL,
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_req record;
  v_now timestamptz := clock_timestamp();
  v_remaining_count int := 0;
  v_rot_idx int := 0;
  v_rem record;
  v_removed_from_priority boolean := false;
  v_norm_cat text := NULL;
  v_setting_row record;
  v_priority_data jsonb;
  v_current_list jsonb;
  v_filtered_list jsonb;
  v_elem jsonb;
BEGIN
  -- 1. Fail closed on missing caller guild ID
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Missing authoritative caller guild ID',
      'code', 'MISSING_GUILD_CONTEXT'
    );
  END IF;

  -- 2. Lock the target auction request row for update
  SELECT *
  INTO v_req
  FROM public.auction_requests
  WHERE request_id = p_request_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request not found',
      'code', 'NOT_FOUND'
    );
  END IF;

  -- 3. Target request must belong to caller's authorized guild (no silent bypass)
  IF v_req.guild_id IS NULL OR v_req.guild_id <> p_guild_id THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Forbidden: Target request does not belong to authorized guild',
      'code', 'FORBIDDEN_GUILD'
    );
  END IF;

  -- 4. Mutual exclusion: Must currently be 'Pending'
  IF v_req.status <> 'Pending' THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request is no longer pending or was already awarded/cancelled',
      'code', 'ALREADY_PROCESSED'
    );
  END IF;

  -- 5. Identity and Item Validation
  IF p_expected_ign IS NOT NULL AND lower(trim(v_req.ign)) <> lower(trim(p_expected_ign)) THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'IGN mismatch: request belongs to ' || v_req.ign || ', not ' || p_expected_ign,
      'code', 'IGN_MISMATCH'
    );
  END IF;

  IF p_expected_item IS NOT NULL AND lower(trim(v_req.canonical_item)) <> lower(trim(p_expected_item)) THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Item mismatch: request is for ' || v_req.canonical_item || ', not ' || p_expected_item,
      'code', 'ITEM_MISMATCH'
    );
  END IF;

  -- 6. Mark target request as 'Awarded'
  UPDATE public.auction_requests
  SET status = 'Awarded',
      awarded_at = v_now,
      updated_at = v_now
  WHERE request_id = p_request_id;

  -- 7. Round-Robin Queue Push-Back with Original Timestamp Preservation:
  -- Rotate any remaining pending requests for this member + canonical item within same guild to tail
  SELECT COUNT(*)
  INTO v_remaining_count
  FROM public.auction_requests
  WHERE guild_id = p_guild_id
    AND lower(trim(ign)) = lower(trim(v_req.ign))
    AND lower(trim(canonical_item)) = lower(trim(v_req.canonical_item))
    AND status = 'Pending'
    AND request_id <> p_request_id;

  IF v_remaining_count > 0 THEN
    FOR v_rem IN
      SELECT request_id
      FROM public.auction_requests
      WHERE guild_id = p_guild_id
        AND lower(trim(ign)) = lower(trim(v_req.ign))
        AND lower(trim(canonical_item)) = lower(trim(v_req.canonical_item))
        AND status = 'Pending'
        AND request_id <> p_request_id
      ORDER BY created_at ASC
      FOR UPDATE
    LOOP
      v_rot_idx := v_rot_idx + 1;
      UPDATE public.auction_requests
      SET original_created_at = COALESCE(original_created_at, created_at),
          created_at = v_now + (v_rot_idx || ' seconds')::interval,
          updated_at = v_now
      WHERE request_id = v_rem.request_id;
    END LOOP;
  END IF;

  -- 8. Auto-remove from priority list in public.guild_settings if requested
  IF p_remove_from_priority AND p_category IS NOT NULL THEN
    IF lower(trim(p_category)) IN ('card', 'cards') THEN
      v_norm_cat := 'Card';
    ELSIF lower(trim(p_category)) IN ('relic', 'relics') THEN
      v_norm_cat := 'Relic';
    ELSIF lower(trim(p_category)) IN ('gear', 'gears') THEN
      v_norm_cat := 'Gear';
    END IF;

    IF v_norm_cat IS NOT NULL THEN
      -- Synchronize priority mutation using shared resource lock
      PERFORM pg_advisory_xact_lock(('x' || substr(md5('auction_priority_categories_resource'), 1, 16))::bit(64)::bigint);

      SELECT value INTO v_setting_row
      FROM public.guild_settings
      WHERE key = 'auction_priority_categories'
      FOR UPDATE;

      IF FOUND AND v_setting_row.value IS NOT NULL THEN
        BEGIN
          IF pg_typeof(v_setting_row.value) = 'jsonb'::regtype THEN
            v_priority_data := v_setting_row.value;
          ELSE
            v_priority_data := (v_setting_row.value)::text::jsonb;
          END IF;
        EXCEPTION WHEN OTHERS THEN
          v_priority_data := '{}'::jsonb;
        END;

        IF v_priority_data ? v_norm_cat AND jsonb_typeof(v_priority_data -> v_norm_cat) = 'array' THEN
          v_current_list := v_priority_data -> v_norm_cat;
          v_filtered_list := '[]'::jsonb;

          FOR v_elem IN SELECT * FROM jsonb_array_elements(v_current_list)
          LOOP
            IF lower(trim(v_elem #>> '{}')) <> lower(trim(v_req.ign)) THEN
              v_filtered_list := v_filtered_list || jsonb_build_array(v_elem);
            ELSE
              v_removed_from_priority := true;
            END IF;
          END LOOP;

          IF v_removed_from_priority THEN
            v_priority_data := jsonb_set(v_priority_data, ARRAY[v_norm_cat], v_filtered_list);
            UPDATE public.guild_settings
            SET value = v_priority_data::text
            WHERE key = 'auction_priority_categories';
          END IF;
        END IF;
      END IF;
    END IF;
  END IF;

  -- 9. Transactional Audit Log Entry (B15-F04)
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
    'AUCTION',
    'AUCTION_AWARD',
    'auction',
    p_actor_ign,
    COALESCE(p_actor_role, 'admin'),
    v_req.ign,
    p_client_ip,
    p_user_agent,
    jsonb_build_object(
      'requestId', p_request_id,
      'itemName', v_req.canonical_item,
      'category', v_req.category,
      'remainingCount', v_remaining_count,
      'rotatedToBottom', (v_remaining_count > 0),
      'removedFromPriority', v_removed_from_priority
    ),
    v_now
  );

  -- 10. Return structured success payload
  RETURN jsonb_build_object(
    'success', true,
    'requestId', v_req.request_id,
    'ign', v_req.ign,
    'itemName', v_req.canonical_item,
    'category', v_req.category,
    'userId', v_req.user_id,
    'awardedAt', v_now,
    'remainingCount', v_remaining_count,
    'rotatedToBottom', (v_remaining_count > 0),
    'removedFromPriority', v_removed_from_priority
  );
END;
$$;

-- 4. Atomic Priority Mutations Stored Procedure (B15-F06, B15-F07)
CREATE OR REPLACE FUNCTION public.update_auction_priority_atomic(
  p_guild_id uuid,
  p_actor_ign text,
  p_actor_role text DEFAULT 'admin',
  p_action text DEFAULT 'set',
  p_category text DEFAULT NULL,
  p_ign text DEFAULT NULL,
  p_new_order jsonb DEFAULT NULL,
  p_priorities jsonb DEFAULT NULL,
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_lock_key bigint;
  v_setting_row record;
  v_priorities jsonb := '{"Card": [], "Relic": [], "Gear": []}'::jsonb;
  v_before_state jsonb;
  v_norm_cat text := NULL;
  v_clean_ign text := NULL;
  v_elem jsonb;
  v_found boolean := false;
  v_filtered_list jsonb;
  v_now timestamptz := clock_timestamp();
BEGIN
  -- 1. Validate authoritative guild context
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Missing authoritative caller guild ID',
      'code', 'MISSING_GUILD_CONTEXT'
    );
  END IF;

  PERFORM 1 FROM public.guilds WHERE id = p_guild_id;
  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Unauthorized guild context',
      'code', 'UNAUTHORIZED_GUILD'
    );
  END IF;

  -- 2. Advisory transaction lock on priority resource to serialize concurrent mutations across all writers (B15-F06)
  v_lock_key := ('x' || substr(md5('auction_priority_categories_resource'), 1, 16))::bit(64)::bigint;
  PERFORM pg_advisory_xact_lock(v_lock_key);

  -- 3. Lock and retrieve current priority settings
  SELECT value INTO v_setting_row
  FROM public.guild_settings
  WHERE key = 'auction_priority_categories'
  FOR UPDATE;

  IF FOUND AND v_setting_row.value IS NOT NULL THEN
    BEGIN
      IF pg_typeof(v_setting_row.value) = 'jsonb'::regtype THEN
        v_priorities := v_setting_row.value;
      ELSE
        v_priorities := (v_setting_row.value)::text::jsonb;
      END IF;
    EXCEPTION WHEN OTHERS THEN
      v_priorities := '{"Card": [], "Relic": [], "Gear": []}'::jsonb;
    END;
  END IF;

  -- Ensure standard keys exist
  IF NOT (v_priorities ? 'Card' AND jsonb_typeof(v_priorities -> 'Card') = 'array') THEN
    v_priorities := jsonb_set(v_priorities, '{Card}', '[]'::jsonb);
  END IF;
  IF NOT (v_priorities ? 'Relic' AND jsonb_typeof(v_priorities -> 'Relic') = 'array') THEN
    v_priorities := jsonb_set(v_priorities, '{Relic}', '[]'::jsonb);
  END IF;
  IF NOT (v_priorities ? 'Gear' AND jsonb_typeof(v_priorities -> 'Gear') = 'array') THEN
    v_priorities := jsonb_set(v_priorities, '{Gear}', '[]'::jsonb);
  END IF;

  v_before_state := v_priorities;

  -- 4. Normalize category if provided
  IF p_category IS NOT NULL THEN
    IF lower(trim(p_category)) IN ('card', 'cards') THEN
      v_norm_cat := 'Card';
    ELSIF lower(trim(p_category)) IN ('relic', 'relics') THEN
      v_norm_cat := 'Relic';
    ELSIF lower(trim(p_category)) IN ('gear', 'gears') THEN
      v_norm_cat := 'Gear';
    END IF;
  END IF;

  IF p_ign IS NOT NULL THEN
    v_clean_ign := trim(p_ign);
  END IF;

  -- 5. Apply Action
  IF p_action = 'set' THEN
    IF p_priorities IS NULL OR jsonb_typeof(p_priorities) <> 'object' THEN
      RETURN jsonb_build_object('success', false, 'error', 'Missing priorities payload', 'code', 'INVALID_PAYLOAD');
    END IF;

    v_priorities := jsonb_build_object(
      'Card', COALESCE(p_priorities -> 'Card', '[]'::jsonb),
      'Relic', COALESCE(p_priorities -> 'Relic', '[]'::jsonb),
      'Gear', COALESCE(p_priorities -> 'Gear', '[]'::jsonb)
    );

  ELSIF p_action = 'add' THEN
    IF v_norm_cat IS NULL OR v_clean_ign IS NULL OR length(v_clean_ign) = 0 THEN
      RETURN jsonb_build_object('success', false, 'error', 'Valid category and IGN are required', 'code', 'INVALID_ARGS');
    END IF;

    -- Case-insensitive check if already present
    FOR v_elem IN SELECT * FROM jsonb_array_elements(v_priorities -> v_norm_cat)
    LOOP
      IF lower(trim(v_elem #>> '{}')) = lower(v_clean_ign) THEN
        v_found := true;
        EXIT;
      END IF;
    END LOOP;

    IF NOT v_found THEN
      v_priorities := jsonb_set(
        v_priorities,
        ARRAY[v_norm_cat],
        (v_priorities -> v_norm_cat) || to_jsonb(v_clean_ign)
      );
    END IF;

  ELSIF p_action = 'remove' THEN
    IF v_norm_cat IS NULL OR v_clean_ign IS NULL OR length(v_clean_ign) = 0 THEN
      RETURN jsonb_build_object('success', false, 'error', 'Valid category and IGN are required', 'code', 'INVALID_ARGS');
    END IF;

    v_filtered_list := '[]'::jsonb;
    FOR v_elem IN SELECT * FROM jsonb_array_elements(v_priorities -> v_norm_cat)
    LOOP
      IF lower(trim(v_elem #>> '{}')) <> lower(v_clean_ign) THEN
        v_filtered_list := v_filtered_list || jsonb_build_array(v_elem);
      END IF;
    END LOOP;

    v_priorities := jsonb_set(v_priorities, ARRAY[v_norm_cat], v_filtered_list);

  ELSIF p_action = 'reorder' THEN
    IF v_norm_cat IS NULL OR p_new_order IS NULL OR jsonb_typeof(p_new_order) <> 'array' THEN
      RETURN jsonb_build_object('success', false, 'error', 'Valid category and newOrder array are required', 'code', 'INVALID_ARGS');
    END IF;

    v_priorities := jsonb_set(v_priorities, ARRAY[v_norm_cat], p_new_order);

  ELSE
    RETURN jsonb_build_object('success', false, 'error', 'Unsupported action: ' || p_action, 'code', 'UNSUPPORTED_ACTION');
  END IF;

  -- 6. Upsert back to public.guild_settings
  INSERT INTO public.guild_settings (key, value)
  VALUES ('auction_priority_categories', v_priorities::text)
  ON CONFLICT (key) DO UPDATE
  SET value = EXCLUDED.value;

  -- 7. Transactional Audit Log Entry (B15-F07)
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
    before_state,
    after_state,
    details,
    created_at
  ) VALUES (
    p_guild_id,
    'AUCTION',
    'AUCTION_PRIORITY_UPDATE',
    'auction_priority',
    p_actor_ign,
    COALESCE(p_actor_role, 'admin'),
    COALESCE(v_clean_ign, v_norm_cat, 'ALL'),
    p_client_ip,
    p_user_agent,
    v_before_state,
    v_priorities,
    jsonb_build_object(
      'action', p_action,
      'category', v_norm_cat,
      'ign', v_clean_ign
    ),
    v_now
  );

  RETURN jsonb_build_object(
    'success', true,
    'priorities', v_priorities,
    'updatedAt', v_now
  );
END;
$$;

-- 4. Enforce least privilege
REVOKE ALL ON FUNCTION public.award_auction_request_atomic FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.award_auction_request_atomic TO service_role;

REVOKE ALL ON FUNCTION public.update_auction_priority_atomic FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.update_auction_priority_atomic TO service_role;

COMMIT;
