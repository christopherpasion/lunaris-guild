-- ============================================================================
-- Migration 40: Auction Material priority category parity
-- ----------------------------------------------------------------------------
-- Adds the 'Material' category to every authoritative priority-list RPC so the
-- new Material lane survives web-portal edits, awards, and IGN renames.
--
-- Supersedes prior definitions in:
--   - public.update_auction_priority_atomic    (supabase/migrations/39)
--   - public.award_auction_request_atomic      (supabase/migrations/39)
--   - public.cascade_member_identity_to_queues (supabase/migrations/39)
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. public.update_auction_priority_atomic (Material added to set + normalization)
-- ----------------------------------------------------------------------------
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
  v_priorities jsonb := '{"Card": [], "Relic": [], "Gear": [], "Chest": [], "Material": []}'::jsonb;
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
      v_priorities := '{"Card": [], "Relic": [], "Gear": [], "Chest": [], "Material": []}'::jsonb;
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
  IF NOT (v_priorities ? 'Chest' AND jsonb_typeof(v_priorities -> 'Chest') = 'array') THEN
    v_priorities := jsonb_set(v_priorities, '{Chest}', '[]'::jsonb);
  END IF;
  IF NOT (v_priorities ? 'Material' AND jsonb_typeof(v_priorities -> 'Material') = 'array') THEN
    v_priorities := jsonb_set(v_priorities, '{Material}', '[]'::jsonb);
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
    ELSIF lower(trim(p_category)) IN ('chest', 'chests') THEN
      v_norm_cat := 'Chest';
    ELSIF lower(trim(p_category)) IN ('material', 'materials') THEN
      v_norm_cat := 'Material';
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
      'Gear', COALESCE(p_priorities -> 'Gear', '[]'::jsonb),
      'Chest', COALESCE(p_priorities -> 'Chest', '[]'::jsonb),
      'Material', COALESCE(p_priorities -> 'Material', '[]'::jsonb)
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

-- ----------------------------------------------------------------------------
-- 2. public.cascade_member_identity_to_queues (Material added to rename cascade)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.cascade_member_identity_to_queues()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
  v_old_ign text := NULLIF(pg_catalog.btrim(COALESCE(OLD.ign, '')), '');
  v_new_ign text := NULLIF(pg_catalog.btrim(COALESCE(NEW.ign, '')), '');
  v_old_did text := NULLIF(pg_catalog.btrim(COALESCE(OLD.discord_id, '')), '');
  v_new_did text := NULLIF(pg_catalog.btrim(COALESCE(NEW.discord_id, '')), '');
  v_ign_changed boolean := false;
  v_did_changed boolean := false;
  v_now timestamptz := pg_catalog.clock_timestamp();
  v_setting_row record;
  v_priority_data jsonb;
  v_cat text;
  v_cat_list jsonb;
  v_rebuilt_list jsonb;
  v_elem jsonb;
  v_elem_text text;
  v_priority_changed boolean := false;
  v_seen_new boolean := false;
BEGIN
  IF v_old_did LIKE '88000%' THEN
    v_old_did := NULL;
  END IF;
  IF v_new_did LIKE '88000%' THEN
    v_new_did := NULL;
  END IF;

  v_ign_changed := (
    v_new_ign IS NOT NULL
    AND v_old_ign IS NOT NULL
    AND pg_catalog.lower(v_old_ign) <> pg_catalog.lower(v_new_ign)
  );
  v_did_changed := (v_new_did IS NOT NULL AND v_old_did IS DISTINCT FROM v_new_did);

  IF NOT v_ign_changed AND NOT v_did_changed THEN
    RETURN NEW;
  END IF;

  -- A. Cascade to Pending auction_requests only (preserves Awarded / Cancelled audit history)
  UPDATE public.auction_requests
  SET ign = COALESCE(v_new_ign, ign),
      member_id = NEW.id,
      user_id = COALESCE(v_new_did, user_id),
      updated_at = v_now
  WHERE status = 'Pending'
    AND (
      member_id = NEW.id
      OR (v_old_did IS NOT NULL AND pg_catalog.btrim(COALESCE(user_id, '')) = v_old_did)
      OR (
        v_old_ign IS NOT NULL
        AND member_id IS NULL
        AND pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(v_old_ign)
      )
    );

  -- B. Cascade IGN rename into active Category Priority Lists (Card / Relic / Gear / Chest / Material)
  IF v_ign_changed THEN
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
        v_priority_data := NULL;
      END;

      IF v_priority_data IS NOT NULL AND jsonb_typeof(v_priority_data) = 'object' THEN
        FOREACH v_cat IN ARRAY ARRAY['Card', 'Relic', 'Gear', 'Chest', 'Material']
        LOOP
          IF v_priority_data ? v_cat AND jsonb_typeof(v_priority_data -> v_cat) = 'array' THEN
            v_cat_list := v_priority_data -> v_cat;
            v_rebuilt_list := '[]'::jsonb;
            v_seen_new := false;

            -- Check whether new IGN is already listed in this category
            FOR v_elem IN SELECT * FROM jsonb_array_elements(v_cat_list)
            LOOP
              v_elem_text := pg_catalog.btrim(COALESCE(v_elem #>> '{}', ''));
              IF pg_catalog.lower(v_elem_text) = pg_catalog.lower(v_new_ign) THEN
                v_seen_new := true;
              END IF;
            END LOOP;

            FOR v_elem IN SELECT * FROM jsonb_array_elements(v_cat_list)
            LOOP
              v_elem_text := pg_catalog.btrim(COALESCE(v_elem #>> '{}', ''));
              IF pg_catalog.lower(v_elem_text) = pg_catalog.lower(v_old_ign) THEN
                v_priority_changed := true;
                IF NOT v_seen_new THEN
                  v_rebuilt_list := v_rebuilt_list || jsonb_build_array(to_jsonb(v_new_ign));
                  v_seen_new := true;
                END IF;
              ELSE
                v_rebuilt_list := v_rebuilt_list || jsonb_build_array(v_elem);
              END IF;
            END LOOP;

            v_priority_data := jsonb_set(v_priority_data, ARRAY[v_cat], v_rebuilt_list);
          END IF;
        END LOOP;

        IF v_priority_changed THEN
          UPDATE public.guild_settings
          SET value = v_priority_data::text
          WHERE key = 'auction_priority_categories';
        END IF;
      END IF;
    END IF;
  END IF;

  -- C. Cascade to active Calamity Zone queue entries ('Queued', 'In Run')
  UPDATE public.calamity_zone_queue
  SET ign = COALESCE(v_new_ign, ign),
      member_id = NEW.id,
      updated_at = v_now
  WHERE status IN ('Queued', 'In Run')
    AND (
      member_id = NEW.id
      OR (v_old_did IS NOT NULL AND pg_catalog.btrim(COALESCE(discord_id, '')) = v_old_did)
      OR (
        v_old_ign IS NOT NULL
        AND member_id IS NULL
        AND pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(v_old_ign)
      )
    );

  IF v_did_changed THEN
    UPDATE public.calamity_zone_queue AS q
    SET discord_id = v_new_did,
        updated_at = v_now
    WHERE q.status IN ('Queued', 'In Run')
      AND (
        q.member_id = NEW.id
        OR (v_old_did IS NOT NULL AND pg_catalog.btrim(COALESCE(q.discord_id, '')) = v_old_did)
      )
      AND q.discord_id <> v_new_did
      AND NOT EXISTS (
        SELECT 1
        FROM public.calamity_zone_queue AS q2
        WHERE q2.id <> q.id
          AND q2.status IN ('Queued', 'In Run')
          AND q2.discord_id = v_new_did
          AND q2.difficulty = q.difficulty
          AND q2.boss_scope = q.boss_scope
      );
  END IF;

  RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION public.cascade_member_identity_to_queues() FROM PUBLIC, anon, authenticated;

-- ----------------------------------------------------------------------------
-- 3. public.award_auction_request_atomic (Material added to priority auto-remove)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.award_auction_request_atomic(
  p_guild_id uuid,
  p_request_id text,
  p_actor_ign text,
  p_actor_role text DEFAULT 'admin'::text,
  p_expected_ign text DEFAULT NULL::text,
  p_expected_item text DEFAULT NULL::text,
  p_remove_from_priority boolean DEFAULT false,
  p_category text DEFAULT NULL::text,
  p_client_ip text DEFAULT NULL::text,
  p_user_agent text DEFAULT NULL::text
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
  v_req record;
  v_member record;
  v_member_found boolean := false;
  v_aliases text[] := ARRAY[]::text[];
  v_alias text;
  v_canonical_ign text;
  v_canonical_uid text;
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

  -- 4b. Resolve owning member record & full alias set (handles renamed members cleanly)
  IF v_req.member_id IS NOT NULL THEN
    SELECT id, ign, discord_id, previous_igns
    INTO v_member
    FROM public.members
    WHERE id = v_req.member_id;
    v_member_found := FOUND;
  END IF;

  IF NOT v_member_found
     AND NULLIF(pg_catalog.btrim(COALESCE(v_req.user_id, '')), '') IS NOT NULL
     AND pg_catalog.btrim(v_req.user_id) NOT LIKE '88000%' THEN
    SELECT id, ign, discord_id, previous_igns
    INTO v_member
    FROM public.members
    WHERE guild_id = p_guild_id
      AND discord_id = pg_catalog.btrim(v_req.user_id)
    ORDER BY (status = 'Active') DESC, updated_at DESC
    LIMIT 1;
    v_member_found := FOUND;
  END IF;

  IF NOT v_member_found AND NULLIF(pg_catalog.btrim(COALESCE(v_req.ign, '')), '') IS NOT NULL THEN
    SELECT id, ign, discord_id, previous_igns
    INTO v_member
    FROM public.members
    WHERE guild_id = p_guild_id
      AND (
        pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))
        OR (
          previous_igns IS NOT NULL
          AND pg_catalog.lower(pg_catalog.btrim(v_req.ign)) = ANY(
            SELECT pg_catalog.lower(pg_catalog.btrim(unnest(previous_igns)))
          )
        )
      )
    ORDER BY (status = 'Active') DESC, updated_at DESC
    LIMIT 1;
    v_member_found := FOUND;
  END IF;

  IF NULLIF(pg_catalog.btrim(COALESCE(v_req.ign, '')), '') IS NOT NULL THEN
    v_aliases := array_append(v_aliases, pg_catalog.lower(pg_catalog.btrim(v_req.ign)));
  END IF;

  IF v_member_found THEN
    v_canonical_ign := COALESCE(NULLIF(pg_catalog.btrim(v_member.ign), ''), v_req.ign);
    v_canonical_uid := CASE
      WHEN NULLIF(pg_catalog.btrim(COALESCE(v_member.discord_id, '')), '') IS NOT NULL
           AND pg_catalog.btrim(v_member.discord_id) NOT LIKE '88000%'
        THEN pg_catalog.btrim(v_member.discord_id)
      ELSE v_req.user_id
    END;

    IF NULLIF(pg_catalog.btrim(COALESCE(v_member.ign, '')), '') IS NOT NULL THEN
      v_aliases := array_append(v_aliases, pg_catalog.lower(pg_catalog.btrim(v_member.ign)));
    END IF;
    IF v_member.previous_igns IS NOT NULL THEN
      FOREACH v_alias IN ARRAY v_member.previous_igns
      LOOP
        IF NULLIF(pg_catalog.btrim(COALESCE(v_alias, '')), '') IS NOT NULL THEN
          v_aliases := array_append(v_aliases, pg_catalog.lower(pg_catalog.btrim(v_alias)));
        END IF;
      END LOOP;
    END IF;
  ELSE
    v_canonical_ign := v_req.ign;
    v_canonical_uid := v_req.user_id;
  END IF;

  -- 5. Identity and Item Validation (accepts current canonical IGN or member previous_igns alias)
  IF p_expected_ign IS NOT NULL
     AND NOT (pg_catalog.lower(pg_catalog.btrim(p_expected_ign)) = ANY(v_aliases)) THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'IGN mismatch: request belongs to ' || v_canonical_ign || ', not ' || p_expected_ign,
      'code', 'IGN_MISMATCH'
    );
  END IF;

  IF p_expected_item IS NOT NULL
     AND pg_catalog.lower(pg_catalog.btrim(v_req.canonical_item)) <> pg_catalog.lower(pg_catalog.btrim(p_expected_item)) THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Item mismatch: request is for ' || v_req.canonical_item || ', not ' || p_expected_item,
      'code', 'ITEM_MISMATCH'
    );
  END IF;

  -- 6. Mark target request as 'Awarded' and canonicalize identity
  UPDATE public.auction_requests
  SET status = 'Awarded',
      ign = v_canonical_ign,
      member_id = COALESCE(CASE WHEN v_member_found THEN v_member.id ELSE NULL END, member_id),
      user_id = COALESCE(v_canonical_uid, user_id),
      awarded_at = v_now,
      updated_at = v_now
  WHERE request_id = p_request_id;

  -- 7. Round-Robin Queue Push-Back with Original Timestamp Preservation (member_id + alias aware)
  SELECT COUNT(*)
  INTO v_remaining_count
  FROM public.auction_requests
  WHERE guild_id = p_guild_id
    AND (
      (v_member_found AND member_id = v_member.id)
      OR pg_catalog.lower(pg_catalog.btrim(ign)) = ANY(v_aliases)
    )
    AND pg_catalog.lower(pg_catalog.btrim(canonical_item)) = pg_catalog.lower(pg_catalog.btrim(v_req.canonical_item))
    AND status = 'Pending'
    AND request_id <> p_request_id;

  IF v_remaining_count > 0 THEN
    FOR v_rem IN
      SELECT request_id
      FROM public.auction_requests
      WHERE guild_id = p_guild_id
        AND (
          (v_member_found AND member_id = v_member.id)
          OR pg_catalog.lower(pg_catalog.btrim(ign)) = ANY(v_aliases)
        )
        AND pg_catalog.lower(pg_catalog.btrim(canonical_item)) = pg_catalog.lower(pg_catalog.btrim(v_req.canonical_item))
        AND status = 'Pending'
        AND request_id <> p_request_id
      ORDER BY created_at ASC
      FOR UPDATE
    LOOP
      v_rot_idx := v_rot_idx + 1;
      UPDATE public.auction_requests
      SET original_created_at = COALESCE(original_created_at, created_at),
          created_at = v_now + (v_rot_idx || ' seconds')::interval,
          ign = v_canonical_ign,
          member_id = COALESCE(CASE WHEN v_member_found THEN v_member.id ELSE NULL END, member_id),
          user_id = COALESCE(v_canonical_uid, user_id),
          updated_at = v_now
      WHERE request_id = v_rem.request_id;
    END LOOP;
  END IF;

  -- 8. Auto-remove from priority list in public.guild_settings if requested (alias aware)
  IF p_remove_from_priority AND p_category IS NOT NULL THEN
    IF pg_catalog.lower(pg_catalog.btrim(p_category)) IN ('card', 'cards') THEN
      v_norm_cat := 'Card';
    ELSIF pg_catalog.lower(pg_catalog.btrim(p_category)) IN ('relic', 'relics') THEN
      v_norm_cat := 'Relic';
    ELSIF pg_catalog.lower(pg_catalog.btrim(p_category)) IN ('gear', 'gears') THEN
      v_norm_cat := 'Gear';
    ELSIF pg_catalog.lower(pg_catalog.btrim(p_category)) IN ('chest', 'chests') THEN
      v_norm_cat := 'Chest';
    ELSIF pg_catalog.lower(pg_catalog.btrim(p_category)) IN ('material', 'materials') THEN
      v_norm_cat := 'Material';
    END IF;

    IF v_norm_cat IS NOT NULL THEN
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
            IF NOT (pg_catalog.lower(pg_catalog.btrim(COALESCE(v_elem #>> '{}', ''))) = ANY(v_aliases)) THEN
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

  -- 9. Transactional Audit Log Entry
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
    v_canonical_ign,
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
    'ign', v_canonical_ign,
    'itemName', v_req.canonical_item,
    'category', v_req.category,
    'userId', v_canonical_uid,
    'awardedAt', v_now,
    'remainingCount', v_remaining_count,
    'rotatedToBottom', (v_remaining_count > 0),
    'removedFromPriority', v_removed_from_priority
  );
END;
$function$;

-- 4. Enforce least privilege on redefined functions (privileges preserved by
--    CREATE OR REPLACE, but re-asserted here for defensive clarity)
REVOKE ALL ON FUNCTION public.update_auction_priority_atomic FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.update_auction_priority_atomic TO service_role;

REVOKE ALL ON FUNCTION public.award_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.award_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) TO service_role;
