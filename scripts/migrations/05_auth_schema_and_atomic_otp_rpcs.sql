-- =============================================================================
-- Migration 05: Canonical Portal Authentication Schema & Atomic OTP/Token RPCs
-- Task: TASK-P0-04 — Step 4A (Findings B02-F05, B02-F09, B01-F07)
-- =============================================================================
-- Execution Notes:
--   1. Idempotent and non-destructive: preserves all existing rows in
--      public.web_accounts and public.portal_otps.
--   2. Hashes existing plaintext OTP PINs and 1-click bearer tokens using
--      built-in pg_catalog.sha256(), scrubs plaintext columns to '[HASHED]',
--      and installs a BEFORE INSERT trigger so legacy or updated issuers never
--      persist plaintext credentials on disk.
--   3. Enforces 1 active OTP per discord_id, 1 active code_hash globally, and
--      1 active token_hash globally via partial unique indexes (B02-F09).
--   4. Defines versioned SECURITY DEFINER RPCs with explicit search_path and
--      service_role-only EXECUTE permissions (B02-F05, B01-F07):
--        - public.get_portal_member(text, text)
--        - public.verify_portal_otp(text, boolean, text, text)
--        - public.verify_portal_token(text, boolean)
--        - public.consume_portal_otp(uuid)
--        - public.redeem_portal_otp_for_account(uuid, text, text, text, text, text, text, boolean)
-- =============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- -----------------------------------------------------------------------------
-- 1. public.web_accounts (Versioned Schema + Non-Destructive Convergence)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.web_accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username text NOT NULL UNIQUE,
  password_hash text,
  discord_id text UNIQUE,
  discord_name text,
  ign text NOT NULL,
  previous_igns text[] NOT NULL DEFAULT '{}',
  role text NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'admin')),
  session_version integer NOT NULL DEFAULT 1,
  revoked_jtis text[] NOT NULL DEFAULT '{}',
  last_login_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS password_hash text;
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS discord_id text;
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS discord_name text;
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS previous_igns text[] DEFAULT '{}';
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS role text DEFAULT 'member';
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS session_version integer NOT NULL DEFAULT 1;
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS revoked_jtis text[] NOT NULL DEFAULT '{}';
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS last_login_at timestamptz;
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE public.web_accounts ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS uidx_web_accounts_discord_id
  ON public.web_accounts (discord_id);
CREATE INDEX IF NOT EXISTS idx_web_accounts_lower_ign
  ON public.web_accounts (lower(ign));
CREATE INDEX IF NOT EXISTS idx_web_accounts_lower_username
  ON public.web_accounts (lower(username));

ALTER TABLE public.web_accounts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.web_accounts FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.web_accounts TO service_role;

DROP POLICY IF EXISTS "Service role full access on web_accounts" ON public.web_accounts;
CREATE POLICY "Service role full access on web_accounts"
  ON public.web_accounts
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- -----------------------------------------------------------------------------
-- 2. public.portal_otps (Secret Hashing, Attempt Limits & Active Uniqueness)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.portal_otps (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  discord_id text NOT NULL,
  ign text NOT NULL,
  code text NOT NULL DEFAULT '[HASHED]',
  token text NOT NULL DEFAULT '[HASHED]',
  code_hash text,
  token_hash text,
  attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts >= 1),
  expires_at timestamptz NOT NULL,
  used boolean NOT NULL DEFAULT false,
  used_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.portal_otps ADD COLUMN IF NOT EXISTS code_hash text;
ALTER TABLE public.portal_otps ADD COLUMN IF NOT EXISTS token_hash text;
ALTER TABLE public.portal_otps ADD COLUMN IF NOT EXISTS attempt_count integer NOT NULL DEFAULT 0;
ALTER TABLE public.portal_otps ADD COLUMN IF NOT EXISTS max_attempts integer NOT NULL DEFAULT 5;
ALTER TABLE public.portal_otps ADD COLUMN IF NOT EXISTS used_at timestamptz;
ALTER TABLE public.portal_otps ALTER COLUMN code SET DEFAULT '[HASHED]';
ALTER TABLE public.portal_otps ALTER COLUMN token SET DEFAULT '[HASHED]';

-- Backfill SHA-256 digests for any pre-existing plaintext rows and scrub secrets
UPDATE public.portal_otps
SET
  code_hash = COALESCE(
    code_hash,
    CASE
      WHEN code IS NOT NULL AND code <> '[HASHED]' AND pg_catalog.btrim(code) <> ''
      THEN pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.btrim(code), 'UTF8')), 'hex')
      ELSE NULL
    END
  ),
  token_hash = COALESCE(
    token_hash,
    CASE
      WHEN token IS NOT NULL AND token <> '[HASHED]' AND pg_catalog.btrim(token) <> ''
      THEN pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.btrim(token), 'UTF8')), 'hex')
      ELSE NULL
    END
  ),
  code = '[HASHED]',
  token = '[HASHED]'
WHERE code_hash IS NULL
   OR token_hash IS NULL
   OR code <> '[HASHED]'
   OR token <> '[HASHED]';

-- Retire expired or superseded unused rows before creating active unique indexes
UPDATE public.portal_otps
SET used = true,
    used_at = COALESCE(used_at, now())
WHERE used = false AND expires_at <= now();

WITH ranked_active AS (
  SELECT
    id,
    ROW_NUMBER() OVER (PARTITION BY discord_id ORDER BY created_at DESC, id DESC) AS rn_discord,
    ROW_NUMBER() OVER (PARTITION BY code_hash ORDER BY created_at DESC, id DESC) AS rn_code,
    ROW_NUMBER() OVER (PARTITION BY token_hash ORDER BY created_at DESC, id DESC) AS rn_token
  FROM public.portal_otps
  WHERE used = false
)
UPDATE public.portal_otps AS p
SET used = true,
    used_at = COALESCE(p.used_at, now())
FROM ranked_active AS r
WHERE p.id = r.id
  AND (r.rn_discord > 1 OR r.rn_code > 1 OR r.rn_token > 1);

DROP INDEX IF EXISTS public.idx_portal_otps_code;
DROP INDEX IF EXISTS public.idx_portal_otps_token;

CREATE UNIQUE INDEX IF NOT EXISTS uidx_portal_otps_active_discord_id
  ON public.portal_otps (discord_id)
  WHERE used = false;

CREATE UNIQUE INDEX IF NOT EXISTS uidx_portal_otps_active_code_hash
  ON public.portal_otps (code_hash)
  WHERE used = false AND code_hash IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uidx_portal_otps_active_token_hash
  ON public.portal_otps (token_hash)
  WHERE used = false AND token_hash IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_portal_otps_active_ign
  ON public.portal_otps (lower(ign))
  WHERE used = false;

ALTER TABLE public.portal_otps ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.portal_otps FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.portal_otps TO service_role;

DROP POLICY IF EXISTS "Service role full access on portal_otps" ON public.portal_otps;
CREATE POLICY "Service role full access on portal_otps"
  ON public.portal_otps
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

-- -----------------------------------------------------------------------------
-- 3. Trigger: Hash Raw Credentials & Supersede Prior Active OTPs on Insert
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.portal_otps_before_insert_fn()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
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

  -- Retire expired unused rows and any prior active OTP for the same Discord user
  IF COALESCE(NEW.used, false) = false THEN
    UPDATE public.portal_otps AS o
    SET used = true,
        used_at = COALESCE(o.used_at, pg_catalog.clock_timestamp())
    WHERE o.used = false
      AND (
        o.expires_at <= pg_catalog.clock_timestamp()
        OR o.discord_id = NEW.discord_id
      );
  END IF;

  RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION public.portal_otps_before_insert_fn() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.portal_otps_before_insert_fn() TO service_role;

DROP TRIGGER IF EXISTS trg_portal_otps_before_insert ON public.portal_otps;
CREATE TRIGGER trg_portal_otps_before_insert
  BEFORE INSERT ON public.portal_otps
  FOR EACH ROW
  EXECUTE FUNCTION public.portal_otps_before_insert_fn();

-- -----------------------------------------------------------------------------
-- 4. Canonical Portal Auth RPCs (SECURITY DEFINER + Strict search_path & Grants)
-- -----------------------------------------------------------------------------

-- 4A. Roster Member Lookup RPC
DROP FUNCTION IF EXISTS public.get_portal_member(text, text);
CREATE OR REPLACE FUNCTION public.get_portal_member(
  p_discord_id text DEFAULT NULL,
  p_ign text DEFAULT NULL
)
RETURNS TABLE (
  id uuid,
  ign text,
  discord_id text,
  discord_name text,
  main_class text,
  rank text,
  status text,
  main_team_assignment text
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
  v_discord_id text := NULLIF(pg_catalog.btrim(COALESCE(p_discord_id, '')), '');
  v_ign text := NULLIF(pg_catalog.btrim(COALESCE(p_ign, '')), '');
BEGIN
  IF v_discord_id IS NOT NULL THEN
    RETURN QUERY
    SELECT
      m.id,
      m.ign,
      m.discord_id,
      m.discord_name,
      m.main_class,
      m.rank::text,
      m.status::text,
      COALESCE(m.main_team_assignment, 'Bench')
    FROM public.members AS m
    WHERE m.discord_id = v_discord_id
    ORDER BY (m.status::text = 'Active') DESC, m.updated_at DESC NULLS LAST
    LIMIT 1;

    IF FOUND THEN
      RETURN;
    END IF;
  END IF;

  IF v_ign IS NOT NULL THEN
    -- Fail closed if multiple roster rows match the same IGN with distinct identities
    IF (
      SELECT pg_catalog.count(DISTINCT COALESCE(NULLIF(pg_catalog.btrim(m2.discord_id), ''), m2.id::text))
      FROM public.members AS m2
      WHERE pg_catalog.lower(pg_catalog.btrim(m2.ign)) = pg_catalog.lower(v_ign)
    ) > 1 THEN
      RETURN;
    END IF;

    RETURN QUERY
    SELECT
      m.id,
      m.ign,
      m.discord_id,
      m.discord_name,
      m.main_class,
      m.rank::text,
      m.status::text,
      COALESCE(m.main_team_assignment, 'Bench')
    FROM public.members AS m
    WHERE pg_catalog.lower(pg_catalog.btrim(m.ign)) = pg_catalog.lower(v_ign)
    ORDER BY (m.status::text = 'Active') DESC, m.updated_at DESC NULLS LAST
    LIMIT 1;
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.get_portal_member(text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_portal_member(text, text) TO service_role;

-- 4B. Atomic 6-Digit PIN Verification & Attempt-Bounded Consumption RPC
DROP FUNCTION IF EXISTS public.verify_portal_otp(text, boolean);
DROP FUNCTION IF EXISTS public.verify_portal_otp(text, boolean, text, text);
CREATE OR REPLACE FUNCTION public.verify_portal_otp(
  p_code text,
  p_consume boolean DEFAULT true,
  p_discord_id text DEFAULT NULL,
  p_ign text DEFAULT NULL
)
RETURNS TABLE (
  id uuid,
  discord_id text,
  ign text,
  expires_at timestamptz,
  used boolean,
  attempt_count integer
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
  v_code text := NULLIF(pg_catalog.btrim(COALESCE(p_code, '')), '');
  v_discord_id text := NULLIF(pg_catalog.btrim(COALESCE(p_discord_id, '')), '');
  v_ign text := NULLIF(pg_catalog.btrim(COALESCE(p_ign, '')), '');
  v_code_hash text;
  v_row_id uuid;
  v_row_hash text;
  v_attempts integer;
  v_max_attempts integer;
  v_matched_ids uuid[];
  v_match_count integer;
BEGIN
  IF v_code IS NULL OR v_code !~ '^[0-9]{6}$' THEN
    -- If subject identity was provided, still count malformed guesses against active OTP budget
    IF v_discord_id IS NOT NULL OR v_ign IS NOT NULL THEN
      UPDATE public.portal_otps AS o
      SET attempt_count = o.attempt_count + 1,
          used = CASE WHEN o.attempt_count + 1 >= o.max_attempts THEN true ELSE o.used END,
          used_at = CASE WHEN o.attempt_count + 1 >= o.max_attempts THEN pg_catalog.clock_timestamp() ELSE o.used_at END
      WHERE o.used = false
        AND o.expires_at > pg_catalog.clock_timestamp()
        AND (
          (v_discord_id IS NOT NULL AND o.discord_id = v_discord_id)
          OR (v_discord_id IS NULL AND v_ign IS NOT NULL AND pg_catalog.lower(pg_catalog.btrim(o.ign)) = pg_catalog.lower(v_ign))
        );
    END IF;
    RETURN;
  END IF;

  v_code_hash := pg_catalog.encode(
    pg_catalog.sha256(pg_catalog.convert_to(v_code, 'UTF8')),
    'hex'
  );

  -- Case 1: Subject-bound verification (tracks failed PIN guesses per active OTP)
  IF v_discord_id IS NOT NULL OR v_ign IS NOT NULL THEN
    SELECT o.id, o.code_hash, o.attempt_count, o.max_attempts
    INTO v_row_id, v_row_hash, v_attempts, v_max_attempts
    FROM public.portal_otps AS o
    WHERE o.used = false
      AND o.expires_at > pg_catalog.clock_timestamp()
      AND (
        (v_discord_id IS NOT NULL AND o.discord_id = v_discord_id)
        OR (v_discord_id IS NULL AND v_ign IS NOT NULL AND pg_catalog.lower(pg_catalog.btrim(o.ign)) = pg_catalog.lower(v_ign))
      )
    ORDER BY o.created_at DESC
    LIMIT 1
    FOR UPDATE;

    IF v_row_id IS NULL THEN
      RETURN;
    END IF;

    IF v_attempts >= v_max_attempts THEN
      UPDATE public.portal_otps AS o
      SET used = true,
          used_at = COALESCE(o.used_at, pg_catalog.clock_timestamp())
      WHERE o.id = v_row_id;
      RETURN;
    END IF;

    IF v_row_hash IS NULL OR v_row_hash <> v_code_hash THEN
      UPDATE public.portal_otps AS o
      SET attempt_count = o.attempt_count + 1,
          used = CASE WHEN o.attempt_count + 1 >= o.max_attempts THEN true ELSE o.used END,
          used_at = CASE WHEN o.attempt_count + 1 >= o.max_attempts THEN pg_catalog.clock_timestamp() ELSE o.used_at END
      WHERE o.id = v_row_id;
      RETURN;
    END IF;

    IF COALESCE(p_consume, true) THEN
      RETURN QUERY
      UPDATE public.portal_otps AS o
      SET used = true,
          used_at = pg_catalog.clock_timestamp()
      WHERE o.id = v_row_id
        AND o.used = false
        AND o.expires_at > pg_catalog.clock_timestamp()
        AND o.attempt_count < o.max_attempts
      RETURNING o.id, o.discord_id, o.ign, o.expires_at, o.used, o.attempt_count;
      RETURN;
    ELSE
      RETURN QUERY
      SELECT o.id, o.discord_id, o.ign, o.expires_at, o.used, o.attempt_count
      FROM public.portal_otps AS o
      WHERE o.id = v_row_id
        AND o.used = false
        AND o.expires_at > pg_catalog.clock_timestamp()
        AND o.attempt_count < o.max_attempts;
      RETURN;
    END IF;
  END IF;

  -- Case 2: Code-only lookup (/api/auth/otp) — enforce unambiguous single-owner match
  v_matched_ids := ARRAY(
    SELECT c.id
    FROM public.portal_otps AS c
    WHERE c.code_hash = v_code_hash
      AND c.used = false
      AND c.expires_at > pg_catalog.clock_timestamp()
      AND c.attempt_count < c.max_attempts
    ORDER BY c.created_at DESC
    FOR UPDATE
  );
  v_match_count := COALESCE(pg_catalog.array_length(v_matched_ids, 1), 0);
  v_row_id := v_matched_ids[1];

  IF v_match_count IS NULL OR v_match_count = 0 THEN
    -- Do NOT increment attempt_count across unrelated users' active OTPs when no subject
    -- identity was supplied; code-only brute-force is bounded by distributed rate limiting
    -- on public.auth_rate_limits without cross-user OTP invalidation (B01-F06).
    RETURN;
  END IF;

  IF v_match_count > 1 THEN
    -- Defense-in-depth: invalidate ambiguous colliding active codes rather than guessing owner
    UPDATE public.portal_otps AS o
    SET used = true,
        used_at = pg_catalog.clock_timestamp()
    WHERE o.code_hash = v_code_hash
      AND o.used = false;
    RETURN;
  END IF;

  IF COALESCE(p_consume, true) THEN
    RETURN QUERY
    UPDATE public.portal_otps AS o
    SET used = true,
        used_at = pg_catalog.clock_timestamp()
    WHERE o.id = v_row_id
      AND o.used = false
      AND o.expires_at > pg_catalog.clock_timestamp()
      AND o.attempt_count < o.max_attempts
    RETURNING o.id, o.discord_id, o.ign, o.expires_at, o.used, o.attempt_count;
    RETURN;
  ELSE
    RETURN QUERY
    SELECT o.id, o.discord_id, o.ign, o.expires_at, o.used, o.attempt_count
    FROM public.portal_otps AS o
    WHERE o.id = v_row_id
      AND o.used = false
      AND o.expires_at > pg_catalog.clock_timestamp()
      AND o.attempt_count < o.max_attempts;
    RETURN;
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.verify_portal_otp(text, boolean, text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.verify_portal_otp(text, boolean, text, text) TO service_role;

-- 4C. Atomic 1-Click Magic Token Verification & Consumption RPC
DROP FUNCTION IF EXISTS public.verify_portal_token(text, boolean);
CREATE OR REPLACE FUNCTION public.verify_portal_token(
  p_token text,
  p_consume boolean DEFAULT true
)
RETURNS TABLE (
  id uuid,
  discord_id text,
  ign text,
  expires_at timestamptz,
  used boolean,
  attempt_count integer
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
  v_token text := NULLIF(pg_catalog.btrim(COALESCE(p_token, '')), '');
  v_token_hash text;
  v_matched_ids uuid[];
  v_row_id uuid;
  v_match_count integer;
BEGIN
  IF v_token IS NULL OR pg_catalog.length(v_token) < 16 THEN
    RETURN;
  END IF;

  v_token_hash := pg_catalog.encode(
    pg_catalog.sha256(pg_catalog.convert_to(v_token, 'UTF8')),
    'hex'
  );

  v_matched_ids := ARRAY(
    SELECT c.id
    FROM public.portal_otps AS c
    WHERE c.token_hash = v_token_hash
      AND c.used = false
      AND c.expires_at > pg_catalog.clock_timestamp()
      AND c.attempt_count < c.max_attempts
    ORDER BY c.created_at DESC
    FOR UPDATE
  );
  v_match_count := COALESCE(pg_catalog.array_length(v_matched_ids, 1), 0);
  v_row_id := v_matched_ids[1];

  IF v_match_count IS NULL OR v_match_count = 0 THEN
    RETURN;
  END IF;

  IF v_match_count > 1 THEN
    UPDATE public.portal_otps AS o
    SET used = true,
        used_at = pg_catalog.clock_timestamp()
    WHERE o.token_hash = v_token_hash
      AND o.used = false;
    RETURN;
  END IF;

  IF COALESCE(p_consume, true) THEN
    RETURN QUERY
    UPDATE public.portal_otps AS o
    SET used = true,
        used_at = pg_catalog.clock_timestamp()
    WHERE o.id = v_row_id
      AND o.used = false
      AND o.expires_at > pg_catalog.clock_timestamp()
      AND o.attempt_count < o.max_attempts
    RETURNING o.id, o.discord_id, o.ign, o.expires_at, o.used, o.attempt_count;
    RETURN;
  ELSE
    RETURN QUERY
    SELECT o.id, o.discord_id, o.ign, o.expires_at, o.used, o.attempt_count
    FROM public.portal_otps AS o
    WHERE o.id = v_row_id
      AND o.used = false
      AND o.expires_at > pg_catalog.clock_timestamp()
      AND o.attempt_count < o.max_attempts;
    RETURN;
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public.verify_portal_token(text, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.verify_portal_token(text, boolean) TO service_role;

-- 4D. Explicit Atomic Single-Row OTP Consumption RPC
DROP FUNCTION IF EXISTS public.consume_portal_otp(uuid);
CREATE OR REPLACE FUNCTION public.consume_portal_otp(
  p_id uuid
)
RETURNS boolean
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  IF p_id IS NULL THEN
    RETURN false;
  END IF;

  UPDATE public.portal_otps AS o
  SET used = true,
      used_at = pg_catalog.clock_timestamp()
  WHERE o.id = p_id
    AND o.used = false
    AND o.expires_at > pg_catalog.clock_timestamp()
    AND o.attempt_count < o.max_attempts;

  RETURN FOUND;
END;
$$;

REVOKE ALL ON FUNCTION public.consume_portal_otp(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.consume_portal_otp(uuid) TO service_role;

-- 4E. Single-Transaction Atomic OTP/Token Redemption + Account Persistence RPC (B01-F07)
DROP FUNCTION IF EXISTS public.redeem_portal_otp_for_account(uuid, text, text, text, text, text, text, boolean);
CREATE OR REPLACE FUNCTION public.redeem_portal_otp_for_account(
  p_otp_id uuid,
  p_discord_id text,
  p_ign text,
  p_discord_name text,
  p_role text,
  p_mode text DEFAULT 'login',
  p_password_hash text DEFAULT NULL,
  p_allow_passwordless_activation boolean DEFAULT false
)
RETURNS TABLE (
  account_id uuid,
  username text,
  ign text,
  discord_id text,
  discord_name text,
  role text,
  session_version integer
)
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
  v_discord_id text := NULLIF(pg_catalog.btrim(COALESCE(p_discord_id, '')), '');
  v_ign text := NULLIF(pg_catalog.btrim(COALESCE(p_ign, '')), '');
  v_discord_name text := COALESCE(NULLIF(pg_catalog.btrim(COALESCE(p_discord_name, '')), ''), v_ign);
  v_role text := CASE WHEN p_role = 'admin' THEN 'admin' ELSE 'member' END;
  v_mode text := pg_catalog.lower(pg_catalog.btrim(COALESCE(p_mode, 'login')));
  v_pw_hash text := NULLIF(pg_catalog.btrim(COALESCE(p_password_hash, '')), '');
  v_consumed_otp_id uuid;
  v_existing_id uuid;
  v_existing_username text;
  v_existing_pw_hash text;
  v_candidate_username text;
BEGIN
  IF p_otp_id IS NULL OR v_discord_id IS NULL OR v_ign IS NULL THEN
    RAISE EXCEPTION 'INVALID_REDEMPTION_PARAMETERS' USING ERRCODE = '22023';
  END IF;

  IF v_mode NOT IN ('login', 'register') THEN
    RAISE EXCEPTION 'INVALID_REDEMPTION_MODE' USING ERRCODE = '22023';
  END IF;

  IF v_mode = 'register' AND v_pw_hash IS NULL THEN
    RAISE EXCEPTION 'MISSING_PASSWORD_HASH' USING ERRCODE = '22023';
  END IF;

  -- Step 1: Atomic compare-and-consume with strict subject identity binding
  UPDATE public.portal_otps AS o
  SET used = true,
      used_at = pg_catalog.clock_timestamp()
  WHERE o.id = p_otp_id
    AND o.used = false
    AND o.expires_at > pg_catalog.clock_timestamp()
    AND o.attempt_count < o.max_attempts
    AND (
      (NULLIF(pg_catalog.btrim(o.discord_id), '') IS NOT NULL AND pg_catalog.btrim(o.discord_id) = v_discord_id)
      OR (
        v_mode = 'login'
        AND NULLIF(pg_catalog.btrim(o.discord_id), '') IS NULL
        AND pg_catalog.lower(pg_catalog.btrim(o.ign)) = pg_catalog.lower(v_ign)
      )
    )
  RETURNING o.id INTO v_consumed_otp_id;

  IF v_consumed_otp_id IS NULL THEN
    RAISE EXCEPTION 'OTP_INVALID_OR_CONSUMED' USING ERRCODE = 'P0001';
  END IF;

  -- Step 2: Prevent cross-user account hijacking or IGN/username ownership claims on registration (B01-F03)
  IF v_mode = 'register' AND EXISTS (
    SELECT 1
    FROM public.web_accounts AS w_conflict
    WHERE (
        pg_catalog.lower(pg_catalog.btrim(w_conflict.ign)) = pg_catalog.lower(v_ign)
        OR pg_catalog.lower(pg_catalog.btrim(w_conflict.username)) = pg_catalog.lower(v_ign)
      )
      AND NULLIF(pg_catalog.btrim(COALESCE(w_conflict.discord_id, '')), '') IS DISTINCT FROM v_discord_id
  ) THEN
    RAISE EXCEPTION 'ACCOUNT_OWNERSHIP_CONFLICT' USING ERRCODE = 'P0001';
  END IF;

  -- Step 3: Lock existing web_accounts row for this verified Discord identity in the same transaction
  SELECT w.id, w.username, NULLIF(pg_catalog.btrim(COALESCE(w.password_hash, '')), '')
  INTO v_existing_id, v_existing_username, v_existing_pw_hash
  FROM public.web_accounts AS w
  WHERE w.discord_id = v_discord_id
  LIMIT 1
  FOR UPDATE;

  IF v_existing_id IS NULL AND v_mode = 'login' THEN
    -- Allow binding an unlinked legacy account row only during login when discord_id IS NULL
    SELECT w.id, w.username, NULLIF(pg_catalog.btrim(COALESCE(w.password_hash, '')), '')
    INTO v_existing_id, v_existing_username, v_existing_pw_hash
    FROM public.web_accounts AS w
    WHERE w.discord_id IS NULL
      AND pg_catalog.lower(pg_catalog.btrim(w.ign)) = pg_catalog.lower(v_ign)
    LIMIT 1
    FOR UPDATE;
  END IF;

  IF v_mode = 'register' THEN
    IF v_existing_id IS NOT NULL THEN
      IF NOT COALESCE(p_allow_passwordless_activation, false) OR v_existing_pw_hash IS NOT NULL THEN
        -- Raising here rolls back Step 1 so an already-activated user does not lose their PIN
        RAISE EXCEPTION 'ACCOUNT_ALREADY_ACTIVATED' USING ERRCODE = 'P0001';
      END IF;

      RETURN QUERY
      UPDATE public.web_accounts AS w
      SET password_hash = v_pw_hash,
          discord_id = v_discord_id,
          discord_name = v_discord_name,
          ign = v_ign,
          role = v_role,
          session_version = COALESCE(w.session_version, 1) + 1,
          revoked_jtis = '{}'::text[],
          last_login_at = pg_catalog.clock_timestamp(),
          updated_at = pg_catalog.clock_timestamp()
      WHERE w.id = v_existing_id
        AND w.discord_id = v_discord_id
        AND NULLIF(pg_catalog.btrim(COALESCE(w.password_hash, '')), '') IS NULL
      RETURNING w.id, w.username, w.ign, w.discord_id, w.discord_name, w.role, w.session_version;

      IF NOT FOUND THEN
        RAISE EXCEPTION 'ACCOUNT_ALREADY_ACTIVATED' USING ERRCODE = 'P0001';
      END IF;
      RETURN;
    END IF;

    v_candidate_username := pg_catalog.lower(v_ign);
    IF EXISTS (
      SELECT 1 FROM public.web_accounts AS w2
      WHERE pg_catalog.lower(w2.username) = pg_catalog.lower(v_candidate_username)
    ) THEN
      v_candidate_username := v_candidate_username || '_' || COALESCE(
        NULLIF(pg_catalog.right(pg_catalog.regexp_replace(v_discord_id, '[^0-9]', '', 'g'), 6), ''),
        pg_catalog.substr(pg_catalog.replace(pg_catalog.gen_random_uuid()::text, '-', ''), 1, 6)
      );
    END IF;

    RETURN QUERY
    INSERT INTO public.web_accounts AS w (
      username,
      password_hash,
      discord_id,
      discord_name,
      ign,
      role,
      last_login_at,
      updated_at
    )
    VALUES (
      v_candidate_username,
      v_pw_hash,
      v_discord_id,
      v_discord_name,
      v_ign,
      v_role,
      pg_catalog.clock_timestamp(),
      pg_catalog.clock_timestamp()
    )
    RETURNING
      w.id,
      w.username,
      w.ign,
      w.discord_id,
      w.discord_name,
      w.role,
      w.session_version;
    RETURN;
  END IF;

  -- v_mode = 'login' (/api/auth/otp and /api/auth/token)
  IF v_existing_id IS NOT NULL THEN
    RETURN QUERY
    UPDATE public.web_accounts AS w
    SET discord_id = v_discord_id,
        discord_name = v_discord_name,
        ign = v_ign,
        role = v_role,
        last_login_at = pg_catalog.clock_timestamp(),
        updated_at = pg_catalog.clock_timestamp()
    WHERE w.id = v_existing_id
    RETURNING w.id, w.username, w.ign, w.discord_id, w.discord_name, w.role, w.session_version;
    RETURN;
  END IF;

  v_candidate_username := COALESCE(
    NULLIF(pg_catalog.regexp_replace(pg_catalog.lower(v_ign), '[^a-z0-9_]', '', 'g'), ''),
    'user_' || pg_catalog.right(v_discord_id, 4)
  );
  IF EXISTS (
    SELECT 1 FROM public.web_accounts AS w2
    WHERE pg_catalog.lower(w2.username) = pg_catalog.lower(v_candidate_username)
  ) THEN
    v_candidate_username := v_candidate_username || '_' || COALESCE(
      NULLIF(pg_catalog.right(pg_catalog.regexp_replace(v_discord_id, '[^0-9]', '', 'g'), 6), ''),
      pg_catalog.substr(pg_catalog.replace(pg_catalog.gen_random_uuid()::text, '-', ''), 1, 6)
    );
  END IF;

  RETURN QUERY
  INSERT INTO public.web_accounts AS w (
    username,
    discord_id,
    discord_name,
    ign,
    role,
    last_login_at,
    updated_at
  )
  VALUES (
    v_candidate_username,
    v_discord_id,
    v_discord_name,
    v_ign,
    v_role,
    pg_catalog.clock_timestamp(),
    pg_catalog.clock_timestamp()
  )
  RETURNING
    w.id,
    w.username,
    w.ign,
    w.discord_id,
    w.discord_name,
    w.role,
    w.session_version;
END;
$$;

REVOKE ALL ON FUNCTION public.redeem_portal_otp_for_account(uuid, text, text, text, text, text, text, boolean)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.redeem_portal_otp_for_account(uuid, text, text, text, text, text, text, boolean)
  TO service_role;

-- -----------------------------------------------------------------------------
-- 8. public.revoke_portal_session & public.revoke_all_portal_sessions
--    Atomic FOR UPDATE row-locked session revocation & expiration-aware pruning
-- -----------------------------------------------------------------------------
DROP FUNCTION IF EXISTS public.revoke_portal_session(text, text, text, bigint);

CREATE OR REPLACE FUNCTION public.revoke_portal_session(
  p_account_id text DEFAULT NULL,
  p_discord_id text DEFAULT NULL,
  p_revocation_entry text DEFAULT NULL,
  p_now_epoch bigint DEFAULT NULL
)
RETURNS TABLE (
  id uuid,
  session_version integer,
  revoked_jtis text[]
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_account_id uuid := NULL;
  v_discord_id text := NULLIF(pg_catalog.btrim(COALESCE(p_discord_id, '')), '');
  v_entry text := NULLIF(pg_catalog.btrim(COALESCE(p_revocation_entry, '')), '');
  v_now_epoch bigint := COALESCE(p_now_epoch, EXTRACT(EPOCH FROM pg_catalog.clock_timestamp())::bigint);
  v_account public.web_accounts%ROWTYPE;
  v_existing text;
  v_exp_str text;
  v_exp_epoch bigint;
  v_pruned text[] := '{}'::text[];
BEGIN
  IF NULLIF(pg_catalog.btrim(COALESCE(p_account_id, '')), '') IS NOT NULL THEN
    BEGIN
      v_account_id := pg_catalog.btrim(p_account_id)::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
      v_account_id := NULL;
    END;
  END IF;

  IF v_account_id IS NULL AND v_discord_id IS NULL THEN
    RAISE EXCEPTION 'ACCOUNT_NOT_FOUND' USING ERRCODE = 'P0002';
  END IF;

  SELECT w.*
    INTO v_account
    FROM public.web_accounts AS w
   WHERE (v_account_id IS NOT NULL AND w.id = v_account_id)
      OR (v_account_id IS NULL AND v_discord_id IS NOT NULL AND w.discord_id = v_discord_id)
   ORDER BY CASE WHEN v_account_id IS NOT NULL AND w.id = v_account_id THEN 0 ELSE 1 END
   LIMIT 1
     FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'ACCOUNT_NOT_FOUND' USING ERRCODE = 'P0002';
  END IF;

  FOREACH v_existing IN ARRAY COALESCE(v_account.revoked_jtis, '{}'::text[]) LOOP
    v_existing := pg_catalog.btrim(COALESCE(v_existing, ''));
    IF v_existing <> '' THEN
      IF pg_catalog.strpos(v_existing, '@') > 0 THEN
        v_exp_str := pg_catalog.split_part(v_existing, '@', 2);
        IF v_exp_str ~ '^[0-9]+$' THEN
          v_exp_epoch := v_exp_str::bigint;
          IF v_exp_epoch > v_now_epoch AND NOT (v_existing = ANY(v_pruned)) THEN
            v_pruned := pg_catalog.array_append(v_pruned, v_existing);
          END IF;
        ELSIF NOT (v_existing = ANY(v_pruned)) THEN
          v_pruned := pg_catalog.array_append(v_pruned, v_existing);
        END IF;
      ELSIF NOT (v_existing = ANY(v_pruned)) THEN
        v_pruned := pg_catalog.array_append(v_pruned, v_existing);
      END IF;
    END IF;
  END LOOP;

  IF v_entry IS NOT NULL AND NOT (v_entry = ANY(v_pruned)) THEN
    v_pruned := pg_catalog.array_append(v_pruned, v_entry);
  END IF;

  UPDATE public.web_accounts AS w
     SET revoked_jtis = v_pruned,
         updated_at = pg_catalog.clock_timestamp()
   WHERE w.id = v_account.id
   RETURNING w.* INTO v_account;

  RETURN QUERY
  SELECT
    v_account.id,
    COALESCE(v_account.session_version, 1)::integer,
    COALESCE(v_account.revoked_jtis, '{}'::text[]);
END;
$$;

REVOKE ALL ON FUNCTION public.revoke_portal_session(text, text, text, bigint)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.revoke_portal_session(text, text, text, bigint)
  TO service_role;

DROP FUNCTION IF EXISTS public.revoke_all_portal_sessions(text, text, integer);

CREATE OR REPLACE FUNCTION public.revoke_all_portal_sessions(
  p_account_id text DEFAULT NULL,
  p_discord_id text DEFAULT NULL,
  p_min_version integer DEFAULT NULL
)
RETURNS TABLE (
  id uuid,
  session_version integer,
  revoked_jtis text[]
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_account_id uuid := NULL;
  v_discord_id text := NULLIF(pg_catalog.btrim(COALESCE(p_discord_id, '')), '');
  v_account public.web_accounts%ROWTYPE;
  v_next_version integer;
BEGIN
  IF NULLIF(pg_catalog.btrim(COALESCE(p_account_id, '')), '') IS NOT NULL THEN
    BEGIN
      v_account_id := pg_catalog.btrim(p_account_id)::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
      v_account_id := NULL;
    END;
  END IF;

  IF v_account_id IS NULL AND v_discord_id IS NULL THEN
    RAISE EXCEPTION 'ACCOUNT_NOT_FOUND' USING ERRCODE = 'P0002';
  END IF;

  SELECT w.*
    INTO v_account
    FROM public.web_accounts AS w
   WHERE (v_account_id IS NOT NULL AND w.id = v_account_id)
      OR (v_account_id IS NULL AND v_discord_id IS NOT NULL AND w.discord_id = v_discord_id)
   ORDER BY CASE WHEN v_account_id IS NOT NULL AND w.id = v_account_id THEN 0 ELSE 1 END
   LIMIT 1
     FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'ACCOUNT_NOT_FOUND' USING ERRCODE = 'P0002';
  END IF;

  v_next_version := GREATEST(COALESCE(v_account.session_version, 1), COALESCE(p_min_version, 1)) + 1;

  UPDATE public.web_accounts AS w
     SET session_version = v_next_version,
         revoked_jtis = '{}'::text[],
         updated_at = pg_catalog.clock_timestamp()
   WHERE w.id = v_account.id
   RETURNING w.* INTO v_account;

  RETURN QUERY
  SELECT
    v_account.id,
    v_account.session_version,
    COALESCE(v_account.revoked_jtis, '{}'::text[]);
END;
$$;

REVOKE ALL ON FUNCTION public.revoke_all_portal_sessions(text, text, integer)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.revoke_all_portal_sessions(text, text, integer)
  TO service_role;

-- -----------------------------------------------------------------------------
-- 9. public.auth_rate_limits & public.check_and_increment_auth_rate_limit
--    Shared, Durable, Atomic Rate-Limiting for Serverless Auth Endpoints (B01-F06)
-- -----------------------------------------------------------------------------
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

  -- Bounded opportunistic cleanup of expired rate-limit buckets to prevent table bloat
  DELETE FROM public.auth_rate_limits AS r
   WHERE r.ctid IN (
     SELECT d.ctid
       FROM public.auth_rate_limits AS d
      WHERE d.window_expires_at <= v_now
        AND (d.blocked_until IS NULL OR d.blocked_until <= v_now)
      LIMIT 128
   );

  -- Atomic single-statement upsert with row-level conflict locking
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
