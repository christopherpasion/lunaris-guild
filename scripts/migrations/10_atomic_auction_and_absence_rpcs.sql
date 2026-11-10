-- =============================================================================
-- Migration 10: Atomic Auction Cancellation & Future Attendance LOA Persistence
-- Task: TASK-P1-12 — Step 1.12B (Findings B14-F01, B14-F03)
-- =============================================================================
-- Objectives:
-- 1. Create public.attendance_loas table to preserve future absence requests
--    when no attendance event exists yet (preventing dropped LOAs and avoiding
--    fictitious events).
-- 2. Define public.cancel_auction_request_atomic() for atomic conditional cancellation.
-- 3. Enforce strict least-privilege security: REVOKE EXECUTE from PUBLIC/anon/authenticated;
--    GRANT EXECUTE strictly to service_role.
-- =============================================================================

BEGIN;

-- 1. Future Absence Table (public.attendance_loas)
CREATE TABLE IF NOT EXISTS public.attendance_loas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  guild_id uuid NOT NULL REFERENCES public.guilds(id) ON DELETE CASCADE,
  member_id uuid NOT NULL REFERENCES public.members(id) ON DELETE CASCADE,
  target_date date NOT NULL,
  status text NOT NULL DEFAULT 'Excused',
  reason text DEFAULT '',
  event_name text DEFAULT 'ALL',
  is_active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (guild_id, member_id, target_date, event_name)
);

CREATE INDEX IF NOT EXISTS idx_attendance_loas_guild_date_active
  ON public.attendance_loas (guild_id, target_date, is_active);

CREATE INDEX IF NOT EXISTS idx_attendance_loas_member_date
  ON public.attendance_loas (member_id, target_date);

-- Add explicit provenance foreign key to public.attendance (Defect 2 Remediation)
ALTER TABLE public.attendance
  ADD COLUMN IF NOT EXISTS loa_id uuid REFERENCES public.attendance_loas(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_attendance_loa_id
  ON public.attendance (loa_id);

ALTER TABLE public.attendance_loas ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.attendance_loas FROM anon, PUBLIC;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.attendance_loas FROM authenticated;
GRANT SELECT ON public.attendance_loas TO authenticated;
GRANT ALL ON public.attendance_loas TO service_role;

DROP POLICY IF EXISTS "Authenticated users can read attendance_loas" ON public.attendance_loas;
CREATE POLICY "Authenticated users can read attendance_loas"
  ON public.attendance_loas
  FOR SELECT
  TO authenticated, service_role
  USING (true);

DROP POLICY IF EXISTS "Service role manages attendance_loas" ON public.attendance_loas;
CREATE POLICY "Service role manages attendance_loas"
  ON public.attendance_loas
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- 2. Atomic Auction Cancellation Stored Procedure (B14-F01)
CREATE OR REPLACE FUNCTION public.cancel_auction_request_atomic(
  p_request_id text,
  p_actor_ign text,
  p_is_admin boolean DEFAULT false
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_req record;
BEGIN
  -- Row-lock the auction request
  SELECT request_id, ign, canonical_item, status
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

  -- Verify ownership if not administrator
  IF NOT p_is_admin AND lower(v_req.ign) <> lower(p_actor_ign) THEN
    RETURN jsonb_build_object(
      'success', false,
      'error', 'Forbidden: You cannot cancel another member''s bid',
      'code', 'FORBIDDEN'
    );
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
$$;

REVOKE EXECUTE ON FUNCTION public.cancel_auction_request_atomic(text, text, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cancel_auction_request_atomic(text, text, boolean) TO service_role;

COMMIT;
