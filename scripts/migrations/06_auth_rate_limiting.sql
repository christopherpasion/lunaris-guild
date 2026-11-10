-- =============================================================================
-- Migration 06: Distributed Authentication Rate-Limiting & OTP Attempt Hardening
-- Task: TASK-P1-01 — Step 1.1A (Finding B01-F06)
-- =============================================================================
-- Execution Notes:
--   1. Idempotent and non-destructive: provisions public.auth_rate_limits and
--      public.check_and_increment_auth_rate_limit(text, text, integer, integer, integer, integer)
--      with service_role-only RLS and EXECUTE permissions.
--   2. Can be applied standalone if an earlier draft of Migration 05 was already
--      applied, or together with the updated Migration 05.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.auth_rate_limits (
  bucket_key text PRIMARY KEY,
  scope text NOT NULL,
  attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  window_started_at timestamptz NOT NULL DEFAULT pg_catalog.clock_timestamp(),
  window_expires_at timestamptz NOT NULL,
  blocked_until timestamptz,
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.clock_timestamp()
);

CREATE INDEX IF NOT EXISTS idx_auth_rate_limits_window_expires_at
  ON public.auth_rate_limits (window_expires_at);

ALTER TABLE public.auth_rate_limits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.auth_rate_limits FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.auth_rate_limits TO service_role;

DROP POLICY IF EXISTS "Service role full access on auth_rate_limits" ON public.auth_rate_limits;
CREATE POLICY "Service role full access on auth_rate_limits"
  ON public.auth_rate_limits
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

DROP FUNCTION IF EXISTS public.check_and_increment_auth_rate_limit(text, text, integer, integer, integer, integer);

CREATE OR REPLACE FUNCTION public.check_and_increment_auth_rate_limit(
  p_bucket_key text,
  p_scope text,
  p_max_attempts integer,
  p_window_seconds integer,
  p_block_seconds integer DEFAULT NULL,
  p_cost integer DEFAULT 1
)
RETURNS TABLE (
  allowed boolean,
  attempt_count integer,
  remaining integer,
  retry_after_seconds integer,
  reset_at timestamptz
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_bucket_key text := NULLIF(pg_catalog.btrim(COALESCE(p_bucket_key, '')), '');
  v_scope text := COALESCE(NULLIF(pg_catalog.btrim(COALESCE(p_scope, '')), ''), 'auth');
  v_max integer := GREATEST(1, COALESCE(p_max_attempts, 5));
  v_window_sec integer := GREATEST(1, COALESCE(p_window_seconds, 900));
  v_block_sec integer := GREATEST(1, COALESCE(p_block_seconds, v_window_sec));
  v_cost integer := GREATEST(0, COALESCE(p_cost, 1));
  v_now timestamptz := pg_catalog.clock_timestamp();
  v_row public.auth_rate_limits%ROWTYPE;
  v_effective_reset timestamptz;
  v_is_allowed boolean;
BEGIN
  IF v_bucket_key IS NULL THEN
    RAISE EXCEPTION 'INVALID_RATE_LIMIT_KEY' USING ERRCODE = '22023';
  END IF;

  DELETE FROM public.auth_rate_limits AS r
   WHERE r.ctid IN (
     SELECT d.ctid
       FROM public.auth_rate_limits AS d
      WHERE d.window_expires_at <= v_now
        AND (d.blocked_until IS NULL OR d.blocked_until <= v_now)
      FOR UPDATE SKIP LOCKED
      LIMIT 32
   );

  INSERT INTO public.auth_rate_limits AS r (
    bucket_key,
    scope,
    attempt_count,
    window_started_at,
    window_expires_at,
    blocked_until,
    updated_at
  )
  VALUES (
    v_bucket_key,
    v_scope,
    v_cost,
    v_now,
    v_now + pg_catalog.make_interval(secs => v_window_sec),
    CASE
      WHEN v_cost > v_max THEN v_now + pg_catalog.make_interval(secs => v_block_sec)
      ELSE NULL
    END,
    v_now
  )
  ON CONFLICT (bucket_key) DO UPDATE
     SET scope = EXCLUDED.scope,
         attempt_count = CASE
           WHEN r.window_expires_at <= v_now AND (r.blocked_until IS NULL OR r.blocked_until <= v_now)
             THEN v_cost
           ELSE r.attempt_count + v_cost
         END,
         window_started_at = CASE
           WHEN r.window_expires_at <= v_now AND (r.blocked_until IS NULL OR r.blocked_until <= v_now)
             THEN v_now
           ELSE r.window_started_at
         END,
         window_expires_at = CASE
           WHEN r.window_expires_at <= v_now AND (r.blocked_until IS NULL OR r.blocked_until <= v_now)
             THEN v_now + pg_catalog.make_interval(secs => v_window_sec)
           ELSE r.window_expires_at
         END,
         blocked_until = CASE
           WHEN r.window_expires_at <= v_now AND (r.blocked_until IS NULL OR r.blocked_until <= v_now) THEN
             CASE
               WHEN v_cost > v_max THEN v_now + pg_catalog.make_interval(secs => v_block_sec)
               ELSE NULL
             END
           WHEN r.blocked_until IS NOT NULL AND r.blocked_until > v_now THEN
             r.blocked_until
           WHEN (r.attempt_count + v_cost) > v_max THEN
             v_now + pg_catalog.make_interval(secs => v_block_sec)
           ELSE NULL
         END,
         updated_at = v_now
  RETURNING * INTO v_row;

  v_is_allowed := (v_row.attempt_count <= v_max)
                  AND (v_row.blocked_until IS NULL OR v_row.blocked_until <= v_now);
  v_effective_reset := GREATEST(
    v_row.window_expires_at,
    COALESCE(v_row.blocked_until, v_row.window_expires_at)
  );

  RETURN QUERY
  SELECT
    v_is_allowed,
    v_row.attempt_count,
    GREATEST(0, v_max - v_row.attempt_count)::integer,
    CASE
      WHEN v_is_allowed THEN 0
      ELSE GREATEST(1, pg_catalog.ceil(EXTRACT(EPOCH FROM (v_effective_reset - v_now)))::integer)
    END,
    v_effective_reset;
END;
$$;

REVOKE ALL ON FUNCTION public.check_and_increment_auth_rate_limit(text, text, integer, integer, integer, integer)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.check_and_increment_auth_rate_limit(text, text, integer, integer, integer, integer)
  TO service_role;

COMMIT;
