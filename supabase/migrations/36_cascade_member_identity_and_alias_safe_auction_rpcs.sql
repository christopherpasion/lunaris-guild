-- =============================================================================
-- Migration 36: Member Identity Cascade to Active Queues & Alias-Safe Auction RPCs
-- =============================================================================
-- Objectives:
-- 1. Upgrade `public.sync_auction_request_identity()` so Pending inserts/updates
--    always canonicalize `ign`, `member_id`, and `user_id` from `public.members`.
-- 2. Install `trg_cascade_member_identity_to_queues` on `public.members`
--    (AFTER UPDATE OF ign, discord_id) to cascade IGN and Discord ID changes to:
--    - Pending `public.auction_requests` (preserving historical Awarded/Cancelled rows)
--    - Active `public.guild_settings` (`auction_priority_categories`) priority lists
--    - Active `public.calamity_zone_queue` rows (`Queued`, `In Run`)
-- 3. Harden `public.award_auction_request_atomic` and `public.cancel_auction_request_atomic`
--    so identity validation, Round-Robin FIFO push-back, and priority list removal
--    resolve across `member_id` and `previous_igns` aliases.
-- 4. Backfill existing drifted Pending `public.auction_requests` rows idempotently.
-- 5. Preserve strict `service_role`-only EXECUTE privileges and revoke PUBLIC/anon/authenticated.
-- =============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

-- -----------------------------------------------------------------------------
-- 1. Upgrade BEFORE INSERT/UPDATE identity normalizer on public.auction_requests
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.sync_auction_request_identity()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
  v_member record;
  v_member_did text := NULL;
  v_should_canonicalize boolean := (TG_OP = 'INSERT' OR COALESCE(NEW.status, 'Pending') = 'Pending');
BEGIN
  -- Default canonical guild_id if missing
  IF NEW.guild_id IS NULL THEN
    NEW.guild_id := '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'::uuid;
  END IF;

  -- Case A: member_id explicitly provided
  IF NEW.member_id IS NOT NULL THEN
    SELECT id, ign, discord_id, guild_id INTO v_member
    FROM public.members
    WHERE id = NEW.member_id;

    IF FOUND THEN
      v_member_did := NULLIF(pg_catalog.btrim(COALESCE(v_member.discord_id, '')), '');
      IF v_member_did LIKE '88000%' THEN
        v_member_did := NULL;
      END IF;

      IF v_should_canonicalize THEN
        IF v_member_did IS NOT NULL THEN
          NEW.user_id := v_member_did;
        END IF;
        IF NULLIF(pg_catalog.btrim(COALESCE(v_member.ign, '')), '') IS NOT NULL THEN
          NEW.ign := pg_catalog.btrim(v_member.ign);
        END IF;
      ELSE
        IF NEW.user_id IS NULL AND v_member_did IS NOT NULL THEN
          NEW.user_id := v_member_did;
        END IF;
        IF (NEW.ign IS NULL OR pg_catalog.btrim(NEW.ign) = '') AND v_member.ign IS NOT NULL THEN
          NEW.ign := pg_catalog.btrim(v_member.ign);
        END IF;
      END IF;

      IF v_member.guild_id IS NOT NULL THEN
        NEW.guild_id := v_member.guild_id;
      END IF;
      RETURN NEW;
    END IF;
  END IF;

  -- Case B: user_id provided (real Discord snowflake)
  IF NEW.user_id IS NOT NULL
     AND pg_catalog.btrim(NEW.user_id) <> ''
     AND pg_catalog.btrim(NEW.user_id) NOT LIKE '88000%' THEN
    SELECT id, ign, discord_id, guild_id INTO v_member
    FROM public.members
    WHERE discord_id = pg_catalog.btrim(NEW.user_id)
    ORDER BY (status = 'Active') DESC, updated_at DESC
    LIMIT 1;

    IF FOUND THEN
      NEW.member_id := v_member.id;
      IF v_should_canonicalize THEN
        IF NULLIF(pg_catalog.btrim(COALESCE(v_member.ign, '')), '') IS NOT NULL THEN
          NEW.ign := pg_catalog.btrim(v_member.ign);
        END IF;
      ELSIF (NEW.ign IS NULL OR pg_catalog.btrim(NEW.ign) = '') AND v_member.ign IS NOT NULL THEN
        NEW.ign := pg_catalog.btrim(v_member.ign);
      END IF;
      IF v_member.guild_id IS NOT NULL THEN
        NEW.guild_id := v_member.guild_id;
      END IF;
      RETURN NEW;
    END IF;
  END IF;

  -- Case C: Resolve by IGN (exact or previous_igns alias)
  IF NEW.ign IS NOT NULL AND pg_catalog.btrim(NEW.ign) <> '' THEN
    SELECT id, ign, discord_id, guild_id INTO v_member
    FROM public.members
    WHERE pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(NEW.ign))
    ORDER BY (status = 'Active') DESC, updated_at DESC
    LIMIT 1;

    IF NOT FOUND THEN
      SELECT id, ign, discord_id, guild_id INTO v_member
      FROM public.members
      WHERE previous_igns IS NOT NULL
        AND pg_catalog.lower(pg_catalog.btrim(NEW.ign)) = ANY(
          SELECT pg_catalog.lower(pg_catalog.btrim(unnest(previous_igns)))
        )
      ORDER BY (status = 'Active') DESC, updated_at DESC
      LIMIT 1;
    END IF;

    IF FOUND THEN
      v_member_did := NULLIF(pg_catalog.btrim(COALESCE(v_member.discord_id, '')), '');
      IF v_member_did LIKE '88000%' THEN
        v_member_did := NULL;
      END IF;

      NEW.member_id := v_member.id;
      IF v_should_canonicalize THEN
        NEW.ign := pg_catalog.btrim(v_member.ign);
        IF v_member_did IS NOT NULL THEN
          NEW.user_id := v_member_did;
        END IF;
      ELSIF NEW.user_id IS NULL AND v_member_did IS NOT NULL THEN
        NEW.user_id := v_member_did;
      END IF;

      IF v_member.guild_id IS NOT NULL THEN
        NEW.guild_id := v_member.guild_id;
      END IF;
    END IF;
  END IF;

  RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION public.sync_auction_request_identity() FROM PUBLIC, anon, authenticated;

-- -----------------------------------------------------------------------------
-- 2. Cascade member IGN / Discord ID updates to active queues & priority lists
-- -----------------------------------------------------------------------------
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

  -- B. Cascade IGN rename into active Category Priority Lists (Card / Relic / Gear)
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
        FOREACH v_cat IN ARRAY ARRAY['Card', 'Relic', 'Gear']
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

DROP TRIGGER IF EXISTS trg_cascade_member_identity_to_queues ON public.members;
CREATE TRIGGER trg_cascade_member_identity_to_queues
  AFTER UPDATE OF ign, discord_id ON public.members
  FOR EACH ROW
  EXECUTE FUNCTION public.cascade_member_identity_to_queues();

-- -----------------------------------------------------------------------------
-- 3. Harden public.award_auction_request_atomic (alias & member_id aware)
-- -----------------------------------------------------------------------------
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

REVOKE ALL ON FUNCTION public.award_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.award_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) TO service_role;

-- -----------------------------------------------------------------------------
-- 4. Harden public.cancel_auction_request_atomic (alias & member_id aware)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.cancel_auction_request_atomic(
  p_request_id text,
  p_actor_ign text,
  p_is_admin boolean DEFAULT false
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
BEGIN
  -- Row-lock the auction request
  SELECT request_id, member_id, user_id, ign, canonical_item, status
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

  IF NOT p_is_admin THEN
    IF v_req.member_id IS NOT NULL THEN
      SELECT id, ign, previous_igns INTO v_member
      FROM public.members
      WHERE id = v_req.member_id;
      v_member_found := FOUND;
    END IF;

    IF NOT v_member_found
       AND NULLIF(pg_catalog.btrim(COALESCE(v_req.user_id, '')), '') IS NOT NULL
       AND pg_catalog.btrim(v_req.user_id) NOT LIKE '88000%' THEN
      SELECT id, ign, previous_igns INTO v_member
      FROM public.members
      WHERE discord_id = pg_catalog.btrim(v_req.user_id)
      ORDER BY (status = 'Active') DESC, updated_at DESC
      LIMIT 1;
      v_member_found := FOUND;
    END IF;

    IF NOT v_member_found AND NULLIF(pg_catalog.btrim(COALESCE(v_req.ign, '')), '') IS NOT NULL THEN
      SELECT id, ign, previous_igns INTO v_member
      FROM public.members
      WHERE pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))
         OR (
           previous_igns IS NOT NULL
           AND pg_catalog.lower(pg_catalog.btrim(v_req.ign)) = ANY(
             SELECT pg_catalog.lower(pg_catalog.btrim(unnest(previous_igns)))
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
    END IF;

    IF NOT (pg_catalog.lower(pg_catalog.btrim(COALESCE(p_actor_ign, ''))) = ANY(v_aliases)) THEN
      RETURN jsonb_build_object(
        'success', false,
        'error', 'Forbidden: You cannot cancel another member''s bid',
        'code', 'FORBIDDEN'
      );
    END IF;
  END IF;

  -- Ensure request is currently Pending
  IF v_req.status <> 'Pending' THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request is no longer pending (current status: ' || v_req.status || ')',
      'code', 'CONFLICT',
      'currentStatus', v_req.status
    );
  END IF;

  -- Atomically cancel the request
  UPDATE public.auction_requests
  SET status = 'Cancelled', updated_at = now()
  WHERE request_id = p_request_id;

  RETURN jsonb_build_object(
    'success', true,
    'requestId', p_request_id,
    'canonicalItem', v_req.canonical_item,
    'status', 'Cancelled'
  );
END;
$function$;

REVOKE ALL ON FUNCTION public.cancel_auction_request_atomic(text, text, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cancel_auction_request_atomic(text, text, boolean) TO service_role;

-- -----------------------------------------------------------------------------
-- 5. Idempotent backfill of drifted / unlinked Pending auction_requests
-- -----------------------------------------------------------------------------
WITH matched_pending AS (
  SELECT DISTINCT ON (ar.id)
    ar.id AS req_uuid,
    m.id AS target_member_id,
    pg_catalog.btrim(m.ign) AS target_ign,
    CASE
      WHEN NULLIF(pg_catalog.btrim(COALESCE(m.discord_id, '')), '') IS NOT NULL
           AND pg_catalog.btrim(m.discord_id) NOT LIKE '88000%'
        THEN pg_catalog.btrim(m.discord_id)
      ELSE ar.user_id
    END AS target_user_id
  FROM public.auction_requests ar
  JOIN public.members m
    ON (ar.member_id IS NOT NULL AND m.id = ar.member_id)
    OR (
      ar.member_id IS NULL
      AND NULLIF(pg_catalog.btrim(COALESCE(ar.user_id, '')), '') IS NOT NULL
      AND pg_catalog.btrim(ar.user_id) NOT LIKE '88000%'
      AND m.discord_id = pg_catalog.btrim(ar.user_id)
    )
    OR (
      ar.member_id IS NULL
      AND (
        pg_catalog.lower(pg_catalog.btrim(m.ign)) = pg_catalog.lower(pg_catalog.btrim(ar.ign))
        OR (
          m.previous_igns IS NOT NULL
          AND pg_catalog.lower(pg_catalog.btrim(ar.ign)) = ANY(
            SELECT pg_catalog.lower(pg_catalog.btrim(unnest(m.previous_igns)))
          )
        )
      )
    )
  WHERE ar.status = 'Pending'
    AND (
      ar.member_id IS DISTINCT FROM m.id
      OR pg_catalog.lower(pg_catalog.btrim(ar.ign)) <> pg_catalog.lower(pg_catalog.btrim(m.ign))
      OR (
        NULLIF(pg_catalog.btrim(COALESCE(m.discord_id, '')), '') IS NOT NULL
        AND pg_catalog.btrim(m.discord_id) NOT LIKE '88000%'
        AND ar.user_id IS DISTINCT FROM pg_catalog.btrim(m.discord_id)
      )
    )
  ORDER BY
    ar.id,
    (ar.member_id = m.id) DESC NULLS LAST,
    (m.status = 'Active') DESC,
    m.updated_at DESC
)
UPDATE public.auction_requests ar
SET member_id = mp.target_member_id,
    ign = mp.target_ign,
    user_id = mp.target_user_id,
    updated_at = pg_catalog.clock_timestamp()
FROM matched_pending mp
WHERE ar.id = mp.req_uuid;

COMMIT;
