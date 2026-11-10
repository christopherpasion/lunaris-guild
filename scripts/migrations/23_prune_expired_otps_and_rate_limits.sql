-- =============================================================================
-- Migration 23: Automatic Pruning of >24h Expired Portal OTPs & Stale Rate Limits
-- =============================================================================

BEGIN;

-- 1. Purge historical portal_otps expired more than 24 hours ago
DELETE FROM public.portal_otps
WHERE expires_at < now() - interval '24 hours';

-- 2. Purge any currently expired auth_rate_limits rows
DELETE FROM public.auth_rate_limits
WHERE window_expires_at <= now()
  AND (blocked_until IS NULL OR blocked_until <= now());

-- 3. Embed bounded opportunistic cleanup of >24h expired OTPs in portal_otps_before_insert_fn
CREATE OR REPLACE FUNCTION public.portal_otps_before_insert_fn()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
  v_now timestamptz := pg_catalog.clock_timestamp();
BEGIN
  NEW.discord_id := pg_catalog.btrim(NEW.discord_id);
  NEW.ign := pg_catalog.btrim(NEW.ign);

  IF NEW.code_hash IS NULL AND NEW.code IS NOT NULL AND NEW.code <> '[HASHED]' THEN
    NEW.code_hash := pg_catalog.encode(
      pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.btrim(NEW.code), 'UTF8')),
      'hex'
    );
  END IF;

  IF NEW.token_hash IS NULL AND NEW.token IS NOT NULL AND NEW.token <> '[HASHED]' THEN
    NEW.token_hash := pg_catalog.encode(
      pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.btrim(NEW.token), 'UTF8')),
      'hex'
    );
  END IF;

  NEW.code := '[HASHED]';
  NEW.token := '[HASHED]';
  NEW.attempt_count := COALESCE(NEW.attempt_count, 0);
  NEW.max_attempts := COALESCE(NEW.max_attempts, 5);

  -- Bounded opportunistic cleanup of OTP rows expired more than 24 hours ago
  DELETE FROM public.portal_otps AS p
  WHERE p.ctid IN (
    SELECT d.ctid
    FROM public.portal_otps AS d
    WHERE d.expires_at < v_now - interval '24 hours'
    LIMIT 128
  );

  -- Retire expired unused rows and any prior active OTP for the same Discord user
  IF COALESCE(NEW.used, false) = false THEN
    UPDATE public.portal_otps AS o
    SET used = true,
        used_at = COALESCE(o.used_at, v_now)
    WHERE o.used = false
      AND (
        o.expires_at <= v_now
        OR o.discord_id = NEW.discord_id
      );
  END IF;

  RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION public.portal_otps_before_insert_fn() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portal_otps_before_insert_fn() TO service_role;

COMMIT;
