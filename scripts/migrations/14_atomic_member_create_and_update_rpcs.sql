-- =============================================================================
-- Migration 14: Atomic Member Creation, Multi-Table Update & Capacity Control RPCs
-- Task: TASK-P2-01 — Step 2.01D / Step 2.01E (Findings B18-F01, B18-F02)
-- =============================================================================
-- Objectives:
-- 1. Ensure authoritative 150-member active guild ceiling is strictly enforced
--    inside a transaction-level boundary with pg_advisory_xact_lock serialization.
-- 2. Define public.create_member_atomic() as a transactional, atomic stored
--    procedure with:
--    - Transactional advisory lock on the guild boundary to serialize concurrent creation
--    - Case-insensitive duplicate IGN collision prevention within the guild
--    - Authoritative 150 Active member capacity check (status = 'Active')
--    - Canonical UUID generation and member insertion
--    - Mandatory actor audit log recorded in public.audit_logs within the same transaction
-- 3. Define public.update_member_atomic() as a transactional, atomic stored
--    procedure with:
--    - Row-level locking (FOR UPDATE) on the target member record
--    - Guild boundary ownership verification
--    - Safe case-insensitive rename collision detection with previous_igns preservation
--    - Capacity ceiling check if status is transitioned to 'Active'
--    - Single-transaction atomic update of public.members AND insertion of
--      raw statistics snapshot into public.member_stats
--    - Mandatory actor audit log recorded in public.audit_logs within the same transaction
-- 4. Enforce strict least-privilege security: REVOKE EXECUTE from PUBLIC/anon/authenticated;
--    GRANT EXECUTE strictly to service_role.
-- =============================================================================

BEGIN;

-- 1. Atomic Member Creation Stored Procedure (B18-F01)
CREATE OR REPLACE FUNCTION public.create_member_atomic(
  p_guild_id uuid,
  p_ign text,
  p_main_class text,
  p_build_type text DEFAULT 'General',
  p_role text DEFAULT 'DPS',
  p_rank text DEFAULT 'Member',
  p_status text DEFAULT 'Active',
  p_main_team_assignment text DEFAULT 'Bench',
  p_discord_name text DEFAULT NULL,
  p_discord_id text DEFAULT NULL,
  p_notes text DEFAULT '',
  p_actor_ign text DEFAULT 'Officer',
  p_actor_role text DEFAULT 'officer',
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_clean_ign text := btrim(COALESCE(p_ign, ''));
  v_clean_class text := btrim(COALESCE(p_main_class, ''));
  v_clean_status text := btrim(COALESCE(p_status, 'Active'));
  v_clean_rank text := btrim(COALESCE(p_rank, 'Member'));
  v_clean_team text := btrim(COALESCE(p_main_team_assignment, 'Bench'));
  v_clean_build text := btrim(COALESCE(p_build_type, 'General'));
  v_clean_role text := btrim(COALESCE(p_role, 'DPS'));
  v_member_id uuid := gen_random_uuid();
  v_active_count int;
  v_created_row public.members%ROWTYPE;
BEGIN
  -- 1. Input Validation
  IF p_guild_id IS NULL THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'INVALID_GUILD',
      'error', 'Guild ID is required.'
    );
  END IF;

  IF v_clean_ign = '' OR length(v_clean_ign) > 64 THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'INVALID_IGN',
      'error', 'Valid In-Game Name (IGN) between 1 and 64 characters is required.'
    );
  END IF;

  IF v_clean_class = '' OR length(v_clean_class) > 64 THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'INVALID_CLASS',
      'error', 'Valid character main class is required.'
    );
  END IF;

  -- 2. Verify guild existence
  PERFORM 1 FROM public.guilds WHERE id = p_guild_id;
  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'GUILD_NOT_FOUND',
      'error', 'Target guild does not exist.'
    );
  END IF;

  -- 3. Transaction-scoped advisory lock to serialize concurrent member additions per guild (B18-F01)
  PERFORM pg_advisory_xact_lock(hashtext('member_creation_' || p_guild_id::text));

  -- 4. Case-insensitive duplicate IGN check within the same guild boundary
  PERFORM 1 FROM public.members
  WHERE guild_id = p_guild_id
    AND lower(btrim(ign)) = lower(v_clean_ign);

  IF FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'DUPLICATE_IGN',
      'error', format('A member with the IGN "%s" already exists in this guild.', v_clean_ign)
    );
  END IF;

  -- 5. Authoritative 150-Active member ceiling check
  IF v_clean_status = 'Active' THEN
    SELECT count(*) INTO v_active_count
    FROM public.members
    WHERE guild_id = p_guild_id AND status = 'Active';

    IF v_active_count >= 150 THEN
      RETURN jsonb_build_object(
        'success', false,
        'code', 'CAPACITY_REACHED',
        'error', format('Guild active roster capacity reached (maximum 150 active members). Currently active: %s', v_active_count)
      );
    END IF;
  END IF;

  -- 6. Insert new member record with canonical UUID
  INSERT INTO public.members (
    id,
    guild_id,
    ign,
    main_class,
    build_type,
    role,
    rank,
    status,
    main_team_assignment,
    discord_name,
    discord_id,
    notes,
    join_date,
    attendance_score,
    auction_allocation_score,
    performance_score,
    previous_igns,
    created_at,
    updated_at
  ) VALUES (
    v_member_id,
    p_guild_id,
    v_clean_ign,
    v_clean_class,
    v_clean_build,
    v_clean_role,
    v_clean_rank::guild_rank,
    v_clean_status::member_status,
    v_clean_team,
    NULLIF(btrim(COALESCE(p_discord_name, '')), ''),
    NULLIF(btrim(COALESCE(p_discord_id, '')), ''),
    COALESCE(p_notes, ''),
    CURRENT_DATE,
    100,
    0,
    0,
    ARRAY[]::text[],
    now(),
    now()
  )
  RETURNING * INTO v_created_row;

  -- 7. Mandatory audit log in the exact same transaction
  INSERT INTO public.audit_logs (
    guild_id,
    category,
    action,
    entity_type,
    entity_id,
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
    'ROSTER',
    'MEMBER_CREATED',
    'member',
    v_member_id,
    COALESCE(p_actor_ign, 'Officer'),
    COALESCE(p_actor_role, 'officer'),
    v_clean_ign,
    p_client_ip,
    p_user_agent,
    NULL,
    to_jsonb(v_created_row),
    jsonb_build_object(
      'memberId', v_member_id,
      'ign', v_clean_ign,
      'mainClass', v_clean_class,
      'rank', v_clean_rank,
      'status', v_clean_status
    ),
    now()
  );

  RETURN jsonb_build_object(
    'success', true,
    'memberId', v_member_id,
    'member', row_to_json(v_created_row)
  );
END;
$$;

REVOKE ALL ON FUNCTION public.create_member_atomic(uuid, text, text, text, text, text, text, text, text, text, text, text, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.create_member_atomic(uuid, text, text, text, text, text, text, text, text, text, text, text, text, text, text) TO service_role;

-- 2. Atomic Member Update & Statistics Persistence Stored Procedure (B18-F02)
CREATE OR REPLACE FUNCTION public.update_member_atomic(
  p_member_id uuid,
  p_guild_id uuid,
  p_ign text DEFAULT NULL,
  p_main_class text DEFAULT NULL,
  p_build_type text DEFAULT NULL,
  p_role text DEFAULT NULL,
  p_rank text DEFAULT NULL,
  p_status text DEFAULT NULL,
  p_main_team_assignment text DEFAULT NULL,
  p_discord_name text DEFAULT NULL,
  p_discord_id text DEFAULT NULL,
  p_notes text DEFAULT NULL,
  p_stats jsonb DEFAULT NULL,
  p_actor_ign text DEFAULT 'Officer',
  p_actor_role text DEFAULT 'officer',
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_member public.members%ROWTYPE;
  v_updated_row public.members%ROWTYPE;
  v_clean_ign text;
  v_prev_igns text[];
  v_active_count int;
  v_stats_row_id uuid;
  v_action_name text;
BEGIN
  -- 1. Locate and row-lock the target member within the authorized guild boundary
  SELECT * INTO v_member
  FROM public.members
  WHERE id = p_member_id AND (p_guild_id IS NULL OR guild_id = p_guild_id)
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'code', 'MEMBER_NOT_FOUND',
      'error', 'Member not found in authorized guild.'
    );
  END IF;

  v_prev_igns := COALESCE(v_member.previous_igns, ARRAY[]::text[]);

  -- 2. Handle rename with duplicate check and previous_igns history preservation
  IF p_ign IS NOT NULL AND btrim(p_ign) <> '' THEN
    v_clean_ign := btrim(p_ign);
    IF lower(v_clean_ign) <> lower(v_member.ign) THEN
      PERFORM 1 FROM public.members
      WHERE guild_id = v_member.guild_id
        AND lower(btrim(ign)) = lower(v_clean_ign)
        AND id <> p_member_id;

      IF FOUND THEN
        RETURN jsonb_build_object(
          'success', false,
          'code', 'DUPLICATE_IGN',
          'error', format('Cannot rename: Another member already has the IGN "%s".', v_clean_ign)
        );
      END IF;

      IF NOT (v_member.ign = ANY(v_prev_igns)) THEN
        v_prev_igns := array_append(v_prev_igns, v_member.ign);
      END IF;
    END IF;
  ELSE
    v_clean_ign := v_member.ign;
  END IF;

  -- 3. If activating member, acquire per-guild transaction advisory lock and check active ceiling (B18-F01, B18-F02)
  IF p_status IS NOT NULL AND p_status = 'Active' AND v_member.status <> 'Active' THEN
    PERFORM pg_advisory_xact_lock(hashtext('member_creation_' || v_member.guild_id::text));

    SELECT count(*) INTO v_active_count
    FROM public.members
    WHERE guild_id = v_member.guild_id AND status = 'Active' AND id <> p_member_id;

    IF v_active_count >= 150 THEN
      RETURN jsonb_build_object(
        'success', false,
        'code', 'CAPACITY_REACHED',
        'error', format('Guild active roster capacity reached (maximum 150 active members). Currently active: %s', v_active_count)
      );
    END IF;
  END IF;

  -- 4. Update member fields
  UPDATE public.members
  SET
    ign = v_clean_ign,
    main_class = COALESCE(NULLIF(btrim(p_main_class), ''), v_member.main_class),
    build_type = COALESCE(NULLIF(btrim(p_build_type), ''), v_member.build_type),
    role = COALESCE(NULLIF(btrim(p_role), ''), v_member.role),
    rank = COALESCE(NULLIF(btrim(p_rank), '')::guild_rank, v_member.rank),
    status = COALESCE(NULLIF(btrim(p_status), '')::member_status, v_member.status),
    main_team_assignment = COALESCE(NULLIF(btrim(p_main_team_assignment), ''), v_member.main_team_assignment),
    discord_name = CASE WHEN p_discord_name IS NOT NULL THEN NULLIF(btrim(p_discord_name), '') ELSE v_member.discord_name END,
    discord_id = CASE WHEN p_discord_id IS NOT NULL THEN NULLIF(btrim(p_discord_id), '') ELSE v_member.discord_id END,
    notes = CASE WHEN p_notes IS NOT NULL THEN btrim(p_notes) ELSE v_member.notes END,
    previous_igns = v_prev_igns,
    updated_at = now()
  WHERE id = p_member_id
  RETURNING * INTO v_updated_row;

  -- 5. Atomically insert raw statistics snapshot if provided
  IF p_stats IS NOT NULL AND jsonb_typeof(p_stats) = 'object' THEN
    INSERT INTO public.member_stats (
      member_id,
      stats,
      captured_at
    ) VALUES (
      p_member_id,
      p_stats,
      now()
    )
    RETURNING id INTO v_stats_row_id;
  END IF;

  -- 6. Audit Logging in the same transaction
  v_action_name := CASE
    WHEN p_main_class IS NOT NULL AND p_main_class <> v_member.main_class THEN 'MEMBER_CLASS_CHANGED'
    WHEN p_build_type IS NOT NULL AND p_build_type <> v_member.build_type THEN 'MEMBER_BUILD_CHANGED'
    WHEN p_status IS NOT NULL AND p_status <> v_member.status::text THEN 'MEMBER_STATUS_CHANGED'
    ELSE 'MEMBER_UPDATED'
  END;

  INSERT INTO public.audit_logs (
    guild_id,
    category,
    action,
    entity_type,
    entity_id,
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
    v_member.guild_id,
    'ROSTER',
    v_action_name,
    'member',
    p_member_id,
    COALESCE(p_actor_ign, 'Officer'),
    COALESCE(p_actor_role, 'officer'),
    v_updated_row.ign,
    p_client_ip,
    p_user_agent,
    to_jsonb(v_member),
    to_jsonb(v_updated_row),
    jsonb_build_object(
      'memberId', p_member_id,
      'statsPersisted', (p_stats IS NOT NULL),
      'previousClass', v_member.main_class,
      'newClass', v_updated_row.main_class
    ),
    now()
  );

  RETURN jsonb_build_object(
    'success', true,
    'memberId', p_member_id,
    'member', row_to_json(v_updated_row),
    'statsPersisted', (p_stats IS NOT NULL)
  );
END;
$$;

REVOKE ALL ON FUNCTION public.update_member_atomic(uuid, uuid, text, text, text, text, text, text, text, text, text, text, jsonb, text, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.update_member_atomic(uuid, uuid, text, text, text, text, text, text, text, text, text, text, jsonb, text, text, text, text) TO service_role;

COMMIT;
