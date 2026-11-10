-- =============================================================================
-- Migration 09: Atomic Member Deletion & Privileged Operations RPCs
-- Task: TASK-P1-12 — Step 1.12A (Findings B13-F02, B13-F06)
-- =============================================================================
-- Objectives:
-- 1. Ensure public.audit_logs possesses all actor attribution columns
--    (category, actor_ign, actor_role, target_name, client_ip, user_agent, details).
-- 2. Define public.delete_member_atomic() as an atomic, transactional stored procedure
--    with row-locking (FOR UPDATE), guild-scoping, roster slot clearance, member
--    record deletion, and audit logging executed within a single transaction boundary.
-- 3. Enforce least-privilege security: REVOKE EXECUTE from PUBLIC, anon, and authenticated;
--    GRANT EXECUTE strictly to service_role.
-- =============================================================================

BEGIN;

-- 1. Ensure audit_logs schema has all required actor attribution columns
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS category text;
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS actor_ign text;
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS actor_role text;
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS target_name text;
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS client_ip text;
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS user_agent text;
ALTER TABLE public.audit_logs ADD COLUMN IF NOT EXISTS details jsonb DEFAULT '{}'::jsonb;

-- 2. Atomic Member Deletion Function
CREATE OR REPLACE FUNCTION public.delete_member_atomic(
  p_member_id uuid,
  p_guild_id uuid,
  p_actor_ign text,
  p_actor_role text,
  p_client_ip text DEFAULT NULL,
  p_user_agent text DEFAULT NULL
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_member record;
  v_cleared_slots int;
BEGIN
  -- 1. Locate and row-lock the target member within the verified guild boundary
  SELECT id, ign, main_class, rank, guild_id
  INTO v_member
  FROM public.members
  WHERE id = p_member_id AND guild_id = p_guild_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Member not found in target guild',
      'code', 'NOT_FOUND'
    );
  END IF;

  -- 2. Vacate any assigned roster slots before member deletion
  UPDATE public.roster_slots
  SET member_id = NULL, assigned_role = NULL, score = NULL
  WHERE member_id = p_member_id;
  GET DIAGNOSTICS v_cleared_slots = ROW_COUNT;

  -- 3. Delete the member record (cascading to dependent tables via foreign keys)
  DELETE FROM public.members
  WHERE id = p_member_id;

  -- 4. Record the audit log entry with complete actor attribution in the same transaction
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
    'ADMIN',
    'MEMBER_DELETED',
    'member',
    p_member_id,
    COALESCE(p_actor_ign, 'Admin'),
    COALESCE(p_actor_role, 'admin'),
    v_member.ign,
    p_client_ip,
    p_user_agent,
    jsonb_build_object(
      'ign', v_member.ign,
      'main_class', v_member.main_class,
      'rank', v_member.rank
    ),
    NULL,
    jsonb_build_object(
      'cleared_slots_count', v_cleared_slots
    ),
    now()
  );

  RETURN jsonb_build_object(
    'success', true,
    'deletedMemberId', p_member_id,
    'deletedIgn', v_member.ign,
    'clearedSlotsCount', v_cleared_slots
  );
END;
$$;

-- 3. Explicit permissions: REVOKE from untrusted roles, GRANT only to service_role
REVOKE EXECUTE ON FUNCTION public.delete_member_atomic(uuid, uuid, text, text, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.delete_member_atomic(uuid, uuid, text, text, text, text) TO service_role;

COMMIT;
