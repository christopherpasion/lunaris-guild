-- =============================================================================
-- Migration 33: Non-blocking Auth Rate-Limiting Scavenger (FOR UPDATE SKIP LOCKED)
-- =============================================================================
-- Updates public.check_and_increment_auth_rate_limit to use FOR UPDATE SKIP LOCKED
-- when opportunistically deleting expired rate-limit buckets. Under concurrent bursts,
-- transactions will never queue or block waiting on identical ctid locks.
-- =============================================================================

BEGIN;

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
