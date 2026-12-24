-- =============================================================================
-- Migration 42: Prevent Vacated previous_igns Name-Handoff Collisions in
--               Auction RPCs & Re-Link Stale Web Account Member References
-- =============================================================================
-- Objectives:
-- 1. When Member A vacates an IGN (recording it in `previous_igns`) and active
--    Member B subsequently claims that IGN (e.g. Jujubee -> Androstane ->
--    AndrostaneFS while Helper -> Jujubee), prevent Member A's `previous_igns`
--    from matching, rotating, or cancelling Member B's active auction requests
--    across:
--      - public.award_auction_request_atomic
--      - public.pass_auction_request_atomic
--      - public.cancel_auction_request_atomic (officer 9-arg & member 3-arg)
-- 2. Never match sibling `public.auction_requests` rows by `ign = ANY(v_aliases)`
--    when that row carries a non-null `member_id` belonging to a different member.
-- 3. Idempotently heal `public.web_accounts.member_id` where an active member
--    exists with the account's authoritative `discord_id` while `member_id`
--    still points to an Inactive pre-handoff record (e.g. Yokishiro).
-- =============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

-- -----------------------------------------------------------------------------
-- 1. public.award_auction_request_atomic (collision-safe previous_igns & member_id)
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
  v_alias_lower text;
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
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Missing authoritative caller guild ID',
      'code', 'MISSING_GUILD_CONTEXT'
    );
  END IF;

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

  IF v_req.guild_id IS NULL OR v_req.guild_id <> p_guild_id THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Forbidden: Target request does not belong to authorized guild',
      'code', 'FORBIDDEN_GUILD'
    );
  END IF;

  IF v_req.status <> 'Pending' THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request is no longer pending or was already awarded/cancelled',
      'code', 'ALREADY_PROCESSED'
    );
  END IF;

  -- Resolve owning member record prioritizing immutable member_id, then discord_id,
  -- then exact active ign before non-colliding previous_igns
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
    ORDER BY
      (pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))) DESC,
      (status = 'Active') DESC,
      updated_at DESC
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
        v_alias_lower := pg_catalog.lower(pg_catalog.btrim(COALESCE(v_alias, '')));
        IF v_alias_lower <> ''
           AND NOT EXISTS (
             SELECT 1
             FROM public.members m_other
             WHERE m_other.guild_id = p_guild_id
               AND m_other.id <> v_member.id
               AND m_other.status = 'Active'
               AND pg_catalog.lower(pg_catalog.btrim(COALESCE(m_other.ign, ''))) = v_alias_lower
           ) THEN
          v_aliases := array_append(v_aliases, v_alias_lower);
        END IF;
      END LOOP;
    END IF;
  ELSE
    v_canonical_ign := v_req.ign;
    v_canonical_uid := v_req.user_id;
  END IF;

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

  UPDATE public.auction_requests
  SET status = 'Awarded',
      ign = v_canonical_ign,
      member_id = COALESCE(CASE WHEN v_member_found THEN v_member.id ELSE NULL END, member_id),
      user_id = COALESCE(v_canonical_uid, user_id),
      awarded_at = v_now,
      updated_at = v_now
  WHERE request_id = p_request_id;

  -- Round-Robin Queue Push-Back: never match sibling rows whose member_id belongs to a different member
  SELECT COUNT(*)
  INTO v_remaining_count
  FROM public.auction_requests
  WHERE guild_id = p_guild_id
    AND (
      (v_member_found AND member_id = v_member.id)
      OR ((NOT v_member_found OR member_id IS NULL) AND pg_catalog.lower(pg_catalog.btrim(ign)) = ANY(v_aliases))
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
          OR ((NOT v_member_found OR member_id IS NULL) AND pg_catalog.lower(pg_catalog.btrim(ign)) = ANY(v_aliases))
        )
        AND pg_catalog.lower(pg_catalog.btrim(canonical_item)) = pg_catalog.lower(pg_catalog.btrim(v_req.canonical_item))
        AND status = 'Pending'
        AND request_id <> p_request_id
      ORDER BY created_at ASC, request_id ASC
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

  IF p_remove_from_priority AND COALESCE(p_category, v_req.category) IS NOT NULL THEN
    IF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('card', 'cards') THEN
      v_norm_cat := 'Card';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('relic', 'relics') THEN
      v_norm_cat := 'Relic';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('gear', 'gears') THEN
      v_norm_cat := 'Gear';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('chest', 'chests') THEN
      v_norm_cat := 'Chest';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('material', 'materials') THEN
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

-- -----------------------------------------------------------------------------
-- 2. public.pass_auction_request_atomic (collision-safe previous_igns & member_id)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.pass_auction_request_atomic(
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
  v_alias_lower text;
  v_canonical_ign text;
  v_canonical_uid text;
  v_now timestamptz := clock_timestamp();
  v_rotated_count int := 0;
  v_rem record;
  v_removed_from_priority boolean := false;
  v_norm_cat text := NULL;
  v_setting_row record;
  v_priority_data jsonb;
  v_current_list jsonb;
  v_filtered_list jsonb;
  v_elem jsonb;
BEGIN
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Missing authoritative caller guild ID',
      'code', 'MISSING_GUILD_CONTEXT'
    );
  END IF;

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

  IF v_req.guild_id IS NULL OR v_req.guild_id <> p_guild_id THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Forbidden: Target request does not belong to authorized guild',
      'code', 'FORBIDDEN_GUILD'
    );
  END IF;

  IF v_req.status <> 'Pending' THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request is no longer pending or was already awarded/cancelled',
      'code', 'ALREADY_PROCESSED'
    );
  END IF;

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
    ORDER BY
      (pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))) DESC,
      (status = 'Active') DESC,
      updated_at DESC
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
        v_alias_lower := pg_catalog.lower(pg_catalog.btrim(COALESCE(v_alias, '')));
        IF v_alias_lower <> ''
           AND NOT EXISTS (
             SELECT 1
             FROM public.members m_other
             WHERE m_other.guild_id = p_guild_id
               AND m_other.id <> v_member.id
               AND m_other.status = 'Active'
               AND pg_catalog.lower(pg_catalog.btrim(COALESCE(m_other.ign, ''))) = v_alias_lower
           ) THEN
          v_aliases := array_append(v_aliases, v_alias_lower);
        END IF;
      END LOOP;
    END IF;
  ELSE
    v_canonical_ign := v_req.ign;
    v_canonical_uid := v_req.user_id;
  END IF;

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

  FOR v_rem IN
    SELECT request_id
    FROM public.auction_requests
    WHERE guild_id = p_guild_id
      AND (
        request_id = p_request_id
        OR (v_member_found AND member_id = v_member.id)
        OR ((NOT v_member_found OR member_id IS NULL) AND pg_catalog.lower(pg_catalog.btrim(ign)) = ANY(v_aliases))
      )
      AND pg_catalog.lower(pg_catalog.btrim(canonical_item)) = pg_catalog.lower(pg_catalog.btrim(v_req.canonical_item))
      AND status = 'Pending'
    ORDER BY created_at ASC, request_id ASC
    FOR UPDATE
  LOOP
    v_rotated_count := v_rotated_count + 1;
    UPDATE public.auction_requests
    SET original_created_at = COALESCE(original_created_at, created_at),
        created_at = v_now + (v_rotated_count || ' seconds')::interval,
        ign = v_canonical_ign,
        member_id = COALESCE(CASE WHEN v_member_found THEN v_member.id ELSE NULL END, member_id),
        user_id = COALESCE(v_canonical_uid, user_id),
        updated_at = v_now
    WHERE request_id = v_rem.request_id;
  END LOOP;

  IF p_remove_from_priority AND COALESCE(p_category, v_req.category) IS NOT NULL THEN
    IF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('card', 'cards') THEN
      v_norm_cat := 'Card';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('relic', 'relics') THEN
      v_norm_cat := 'Relic';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('gear', 'gears') THEN
      v_norm_cat := 'Gear';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('chest', 'chests') THEN
      v_norm_cat := 'Chest';
    ELSIF pg_catalog.lower(pg_catalog.btrim(COALESCE(p_category, v_req.category))) IN ('material', 'materials') THEN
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
    'AUCTION_PASS',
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
      'rotatedCount', v_rotated_count,
      'removedFromPriority', v_removed_from_priority
    ),
    v_now
  );

  RETURN jsonb_build_object(
    'success', true,
    'requestId', v_req.request_id,
    'ign', v_canonical_ign,
    'itemName', v_req.canonical_item,
    'category', v_req.category,
    'userId', v_canonical_uid,
    'passedAt', v_now,
    'rotatedCount', v_rotated_count,
    'removedFromPriority', v_removed_from_priority
  );
END;
$function$;

-- -----------------------------------------------------------------------------
-- 3. Officer 9-arg public.cancel_auction_request_atomic (collision-safe)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.cancel_auction_request_atomic(
  p_guild_id uuid,
  p_request_id text,
  p_actor_ign text,
  p_actor_role text DEFAULT 'admin'::text,
  p_expected_ign text DEFAULT NULL::text,
  p_expected_item text DEFAULT NULL::text,
  p_cancel_all boolean DEFAULT true,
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
  v_alias_lower text;
  v_canonical_ign text;
  v_canonical_uid text;
  v_now timestamptz := clock_timestamp();
  v_cancelled_count int := 0;
BEGIN
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Missing authoritative caller guild ID',
      'code', 'MISSING_GUILD_CONTEXT'
    );
  END IF;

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

  IF v_req.guild_id IS NULL OR v_req.guild_id <> p_guild_id THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Forbidden: Target request does not belong to authorized guild',
      'code', 'FORBIDDEN_GUILD'
    );
  END IF;

  IF v_req.status <> 'Pending' THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request is no longer pending or was already awarded/cancelled',
      'code', 'ALREADY_PROCESSED'
    );
  END IF;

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
    ORDER BY
      (pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))) DESC,
      (status = 'Active') DESC,
      updated_at DESC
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
        v_alias_lower := pg_catalog.lower(pg_catalog.btrim(COALESCE(v_alias, '')));
        IF v_alias_lower <> ''
           AND NOT EXISTS (
             SELECT 1
             FROM public.members m_other
             WHERE m_other.guild_id = p_guild_id
               AND m_other.id <> v_member.id
               AND m_other.status = 'Active'
               AND pg_catalog.lower(pg_catalog.btrim(COALESCE(m_other.ign, ''))) = v_alias_lower
           ) THEN
          v_aliases := array_append(v_aliases, v_alias_lower);
        END IF;
      END LOOP;
    END IF;
  ELSE
    v_canonical_ign := v_req.ign;
    v_canonical_uid := v_req.user_id;
  END IF;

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

  IF p_cancel_all THEN
    UPDATE public.auction_requests
    SET status = 'Cancelled',
        ign = v_canonical_ign,
        member_id = COALESCE(CASE WHEN v_member_found THEN v_member.id ELSE NULL END, member_id),
        user_id = COALESCE(v_canonical_uid, user_id),
        updated_at = v_now
    WHERE guild_id = p_guild_id
      AND (
        request_id = p_request_id
        OR (v_member_found AND member_id = v_member.id)
        OR ((NOT v_member_found OR member_id IS NULL) AND pg_catalog.lower(pg_catalog.btrim(ign)) = ANY(v_aliases))
      )
      AND pg_catalog.lower(pg_catalog.btrim(canonical_item)) = pg_catalog.lower(pg_catalog.btrim(v_req.canonical_item))
      AND status = 'Pending';
    GET DIAGNOSTICS v_cancelled_count = ROW_COUNT;
  ELSE
    UPDATE public.auction_requests
    SET status = 'Cancelled',
        ign = v_canonical_ign,
        member_id = COALESCE(CASE WHEN v_member_found THEN v_member.id ELSE NULL END, member_id),
        user_id = COALESCE(v_canonical_uid, user_id),
        updated_at = v_now
    WHERE request_id = p_request_id
      AND status = 'Pending';
    GET DIAGNOSTICS v_cancelled_count = ROW_COUNT;
  END IF;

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
    'AUCTION_CANCEL',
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
      'cancelledCount', v_cancelled_count,
      'cancelAll', p_cancel_all
    ),
    v_now
  );

  RETURN jsonb_build_object(
    'success', true,
    'requestId', v_req.request_id,
    'ign', v_canonical_ign,
    'itemName', v_req.canonical_item,
    'category', v_req.category,
    'userId', v_canonical_uid,
    'cancelledAt', v_now,
    'cancelledCount', v_cancelled_count,
    'cancelAll', p_cancel_all
  );
END;
$function$;

-- -----------------------------------------------------------------------------
-- 4. Member self-service 3-arg public.cancel_auction_request_atomic (collision-safe)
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
  v_alias_lower text;
BEGIN
  SELECT request_id, guild_id, member_id, user_id, ign, canonical_item, status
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
      SELECT id, guild_id, ign, previous_igns INTO v_member
      FROM public.members
      WHERE id = v_req.member_id;
      v_member_found := FOUND;
    END IF;

    IF NOT v_member_found
       AND NULLIF(pg_catalog.btrim(COALESCE(v_req.user_id, '')), '') IS NOT NULL
       AND pg_catalog.btrim(v_req.user_id) NOT LIKE '88000%' THEN
      SELECT id, guild_id, ign, previous_igns INTO v_member
      FROM public.members
      WHERE discord_id = pg_catalog.btrim(v_req.user_id)
      ORDER BY (status = 'Active') DESC, updated_at DESC
      LIMIT 1;
      v_member_found := FOUND;
    END IF;

    IF NOT v_member_found AND NULLIF(pg_catalog.btrim(COALESCE(v_req.ign, '')), '') IS NOT NULL THEN
      SELECT id, guild_id, ign, previous_igns INTO v_member
      FROM public.members
      WHERE pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))
         OR (
           previous_igns IS NOT NULL
           AND pg_catalog.lower(pg_catalog.btrim(v_req.ign)) = ANY(
             SELECT pg_catalog.lower(pg_catalog.btrim(unnest(previous_igns)))
           )
         )
      ORDER BY
        (pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(v_req.ign))) DESC,
        (status = 'Active') DESC,
        updated_at DESC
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
          v_alias_lower := pg_catalog.lower(pg_catalog.btrim(COALESCE(v_alias, '')));
          IF v_alias_lower <> ''
             AND NOT EXISTS (
               SELECT 1
               FROM public.members m_other
               WHERE (v_member.guild_id IS NULL OR m_other.guild_id = v_member.guild_id)
                 AND m_other.id <> v_member.id
                 AND m_other.status = 'Active'
                 AND pg_catalog.lower(pg_catalog.btrim(COALESCE(m_other.ign, ''))) = v_alias_lower
             ) THEN
            v_aliases := array_append(v_aliases, v_alias_lower);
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

  IF v_req.status <> 'Pending' THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Auction request is no longer pending (current status: ' || v_req.status || ')',
      'code', 'CONFLICT',
      'currentStatus', v_req.status
    );
  END IF;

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

-- -----------------------------------------------------------------------------
-- 5. Heal web_accounts.member_id pointing to Inactive rows when an Active member
--    is authoritatively bound to the same discord_id (e.g. Yokishiro)
-- -----------------------------------------------------------------------------
UPDATE public.web_accounts wa
SET member_id = m_active.id,
    ign = pg_catalog.btrim(m_active.ign),
    updated_at = pg_catalog.clock_timestamp()
FROM public.members m_active
WHERE wa.discord_id IS NOT NULL
  AND pg_catalog.btrim(wa.discord_id) <> ''
  AND pg_catalog.btrim(wa.discord_id) NOT LIKE '88000%'
  AND m_active.discord_id = pg_catalog.btrim(wa.discord_id)
  AND m_active.status = 'Active'
  AND wa.member_id IS DISTINCT FROM m_active.id
  AND NOT EXISTS (
    SELECT 1
    FROM public.members m_old
    WHERE m_old.id = wa.member_id
      AND m_old.status = 'Active'
  );

-- -----------------------------------------------------------------------------
-- 6. Enforce least privilege
-- -----------------------------------------------------------------------------
REVOKE ALL ON FUNCTION public.award_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.award_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) TO service_role;

REVOKE ALL ON FUNCTION public.pass_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.pass_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text, text) TO service_role;

REVOKE ALL ON FUNCTION public.cancel_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cancel_auction_request_atomic(uuid, text, text, text, text, text, boolean, text, text) TO service_role;

REVOKE ALL ON FUNCTION public.cancel_auction_request_atomic(text, text, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cancel_auction_request_atomic(text, text, boolean) TO service_role;

COMMIT;
