-- ============================================================================
-- Migration 25: Web Accounts RBAC Overrides, Member FK, Identity Sync Trigger,
--               and Atomic OTP Role Preservation
-- ============================================================================
-- Goals:
-- 1. Add nullable `member_id` FK (referencing public.members ON DELETE SET NULL)
--    and explicit web RBAC override columns (`role_override`, `role_override_by`,
--    `role_override_at`) on `public.web_accounts`.
-- 2. Deduplicate 3 redundant B-tree indexes on `public.web_accounts` while
--    indexing `(member_id)`.
-- 3. Rebind stale `senku` account (`d1902d80-20b4-4b57-922a-60fe4a1bb7eb`) to
--    his active `/roster map` Discord ID (`1371719522192461886`) with anti-takeover
--    credential rotation, and backfill `member_id` across `public.web_accounts`.
-- 4. Install `trg_sync_web_account_from_member` on `public.members` so any future
--    `/roster map`, CSV import, or web roster edit updating `discord_id`, `ign`,
--    or `status` automatically synchronizes `public.web_accounts` with anti-takeover
--    password reset and `session_version` rotation.
-- 5. Harden `public.redeem_portal_otp_for_account` so appointed `superadmin` and
--    `role_override` (`admin` / `member`) states are never overwritten during
--    OTP login, magic-link login, or passwordless registration activation.
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

-- ----------------------------------------------------------------------------
-- 1. Schema Extensions on public.web_accounts
-- ----------------------------------------------------------------------------
ALTER TABLE public.web_accounts
  ADD COLUMN IF NOT EXISTS member_id uuid REFERENCES public.members(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS role_override text,
  ADD COLUMN IF NOT EXISTS role_override_by text,
  ADD COLUMN IF NOT EXISTS role_override_at timestamptz;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conrelid = 'public.web_accounts'::regclass
      AND conname = 'web_accounts_role_override_check'
  ) THEN
    ALTER TABLE public.web_accounts
      ADD CONSTRAINT web_accounts_role_override_check
      CHECK (role_override IS NULL OR role_override IN ('admin', 'member'));
  END IF;
END
$$;

-- ----------------------------------------------------------------------------
-- 2. Foreign-Key Index & Duplicate Index Cleanup
-- ----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_web_accounts_member_id
  ON public.web_accounts (member_id);

-- Retain constraint-backing unique indexes (`web_accounts_discord_id_key`,
-- `web_accounts_username_key`) and functional `lower(...)` indexes; drop redundant duplicates.
DROP INDEX IF EXISTS public.idx_web_accounts_discord_id;
DROP INDEX IF EXISTS public.uidx_web_accounts_discord_id;
DROP INDEX IF EXISTS public.idx_web_accounts_username;

-- ----------------------------------------------------------------------------
-- 3. Rebind Senku's Existing Account & Backfill member_id
-- ----------------------------------------------------------------------------
UPDATE public.web_accounts AS w
SET
  discord_id = m.discord_id,
  discord_name = COALESCE(NULLIF(pg_catalog.btrim(m.discord_name), ''), w.discord_name),
  member_id = m.id,
  password_hash = NULL,
  role = 'member',
  role_override = NULL,
  role_override_by = NULL,
  role_override_at = NULL,
  session_version = COALESCE(w.session_version, 1) + 1,
  revoked_jtis = '{}'::text[],
  updated_at = pg_catalog.clock_timestamp()
FROM public.members AS m
WHERE w.id = 'd1902d80-20b4-4b57-922a-60fe4a1bb7eb'::uuid
  AND w.discord_id = '386845916008677376'
  AND m.id = '6c0cf006-22c9-4fe1-9e14-f8d72722c448'::uuid
  AND m.status = 'Active'
  AND NULLIF(pg_catalog.btrim(m.discord_id), '') = '1371719522192461886'
  AND NOT EXISTS (
    SELECT 1
    FROM public.web_accounts AS w_dup
    WHERE w_dup.discord_id = m.discord_id
      AND w_dup.id <> w.id
  );

-- Backfill member_id for all web_accounts linked by immutable discord_id (preferring Active member row)
WITH matched_members AS (
  SELECT DISTINCT ON (pg_catalog.btrim(m.discord_id))
    pg_catalog.btrim(m.discord_id) AS clean_discord_id,
    m.id AS member_id
  FROM public.members AS m
  WHERE NULLIF(pg_catalog.btrim(COALESCE(m.discord_id, '')), '') IS NOT NULL
    AND m.discord_id !~~ '88000%'
  ORDER BY pg_catalog.btrim(m.discord_id), (m.status = 'Active') DESC, m.updated_at DESC NULLS LAST
)
UPDATE public.web_accounts AS w
SET member_id = mm.member_id
FROM matched_members AS mm
WHERE w.member_id IS NULL
  AND pg_catalog.btrim(w.discord_id) = mm.clean_discord_id
  AND w.id <> '09a2b017-d15b-46e9-8a8f-e247c4b98a9a'::uuid
  AND pg_catalog.lower(w.username) <> 'meowi';

-- ----------------------------------------------------------------------------
-- 4. Database Trigger: Synchronize public.web_accounts on public.members Changes
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.sync_web_account_from_member()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_new_did text := NULLIF(pg_catalog.btrim(COALESCE(NEW.discord_id, '')), '');
  v_old_did text := CASE WHEN TG_OP = 'UPDATE' THEN NULLIF(pg_catalog.btrim(COALESCE(OLD.discord_id, '')), '') ELSE NULL END;
  v_new_ign text := NULLIF(pg_catalog.btrim(COALESCE(NEW.ign, '')), '');
  v_new_dname text := NULLIF(pg_catalog.btrim(COALESCE(NEW.discord_name, '')), '');
  v_acc public.web_accounts%ROWTYPE;
  v_conflict public.web_accounts%ROWTYPE;
  v_prev_igns text[];
  v_did_changed boolean := false;
  v_deactivated boolean := false;
BEGIN
  IF v_new_did IS NOT NULL AND v_new_did LIKE '88000%' THEN
    v_new_did := NULL;
  END IF;
  IF v_old_did IS NOT NULL AND v_old_did LIKE '88000%' THEN
    v_old_did := NULL;
  END IF;

  -- Step A: Locate linked web_accounts row by FK, prior discord_id, new discord_id, or orphaned IGN
  SELECT * INTO v_acc
  FROM public.web_accounts AS w
  WHERE w.member_id = NEW.id
  LIMIT 1
  FOR UPDATE;

  IF NOT FOUND AND v_old_did IS NOT NULL THEN
    SELECT * INTO v_acc
    FROM public.web_accounts AS w
    WHERE pg_catalog.btrim(w.discord_id) = v_old_did
    LIMIT 1
    FOR UPDATE;
  END IF;

  IF NOT FOUND AND v_new_did IS NOT NULL THEN
    SELECT * INTO v_acc
    FROM public.web_accounts AS w
    WHERE pg_catalog.btrim(w.discord_id) = v_new_did
    LIMIT 1
    FOR UPDATE;
  END IF;

  IF NOT FOUND AND v_new_ign IS NOT NULL AND NEW.status = 'Active' THEN
    -- Recover orphaned unlinked account with matching IGN whose discord_id is not active on roster
    SELECT * INTO v_acc
    FROM public.web_accounts AS w
    WHERE w.member_id IS NULL
      AND pg_catalog.lower(pg_catalog.btrim(w.ign)) = pg_catalog.lower(v_new_ign)
      AND w.id <> '09a2b017-d15b-46e9-8a8f-e247c4b98a9a'::uuid
      AND pg_catalog.lower(w.username) <> 'meowi'
      AND NOT EXISTS (
        SELECT 1
        FROM public.members AS m_other
        WHERE m_other.id <> NEW.id
          AND m_other.status = 'Active'
          AND pg_catalog.btrim(COALESCE(m_other.discord_id, '')) = pg_catalog.btrim(w.discord_id)
      )
    LIMIT 1
    FOR UPDATE;
  END IF;

  IF NOT FOUND THEN
    RETURN NEW;
  END IF;

  -- Never touch System Owner account
  IF v_acc.id = '09a2b017-d15b-46e9-8a8f-e247c4b98a9a'::uuid OR pg_catalog.lower(v_acc.username) = 'meowi' THEN
    RETURN NEW;
  END IF;

  v_prev_igns := COALESCE(v_acc.previous_igns, '{}'::text[]);
  IF v_new_ign IS NOT NULL AND pg_catalog.lower(pg_catalog.btrim(v_acc.ign)) <> pg_catalog.lower(v_new_ign) THEN
    IF NOT (v_acc.ign = ANY(v_prev_igns)) THEN
      v_prev_igns := pg_catalog.array_append(v_prev_igns, v_acc.ign);
    END IF;
  END IF;

  v_deactivated := (TG_OP = 'UPDATE' AND OLD.status = 'Active' AND NEW.status <> 'Active');
  v_did_changed := (v_new_did IS NOT NULL AND pg_catalog.btrim(v_acc.discord_id) <> v_new_did);

  IF v_did_changed THEN
    SELECT * INTO v_conflict
    FROM public.web_accounts AS w2
    WHERE pg_catalog.btrim(w2.discord_id) = v_new_did
      AND w2.id <> v_acc.id
    LIMIT 1
    FOR UPDATE;

    IF FOUND THEN
      -- Auto-merge if the conflicting row is merely an unactivated passwordless member shell
      IF NULLIF(pg_catalog.btrim(COALESCE(v_conflict.password_hash, '')), '') IS NULL
         AND v_conflict.role = 'member'
         AND v_conflict.role_override IS NULL
         AND v_conflict.id <> '09a2b017-d15b-46e9-8a8f-e247c4b98a9a'::uuid
         AND pg_catalog.lower(v_conflict.username) <> 'meowi' THEN
        DELETE FROM public.web_accounts WHERE id = v_conflict.id;
      ELSE
        -- Leave conflict for explicit SuperAdmin review in Administrator Management without blocking roster save
        UPDATE public.web_accounts
        SET member_id = NEW.id,
            ign = COALESCE(v_new_ign, ign),
            updated_at = pg_catalog.clock_timestamp()
        WHERE id = v_conflict.id;

        UPDATE public.web_accounts
        SET member_id = NULL,
            session_version = COALESCE(session_version, 1) + 1,
            revoked_jtis = '{}'::text[],
            updated_at = pg_catalog.clock_timestamp()
        WHERE id = v_acc.id;

        RETURN NEW;
      END IF;
    END IF;

    -- Anti-takeover credential & override reset when rebinding to a new Discord snowflake
    UPDATE public.web_accounts
    SET
      member_id = NEW.id,
      discord_id = v_new_did,
      discord_name = COALESCE(v_new_dname, discord_name),
      ign = COALESCE(v_new_ign, ign),
      previous_igns = v_prev_igns,
      password_hash = NULL,
      role = 'member',
      role_override = NULL,
      role_override_by = NULL,
      role_override_at = NULL,
      session_version = COALESCE(session_version, 1) + 1,
      revoked_jtis = '{}'::text[],
      updated_at = pg_catalog.clock_timestamp()
    WHERE id = v_acc.id;

    RETURN NEW;
  END IF;

  -- Standard non-discord_id sync (IGN rename, discord_name sync, FK attachment, or deactivation session bump)
  IF v_acc.member_id IS DISTINCT FROM NEW.id
     OR (v_new_ign IS NOT NULL AND v_acc.ign IS DISTINCT FROM v_new_ign)
     OR (v_new_dname IS NOT NULL AND v_acc.discord_name IS DISTINCT FROM v_new_dname)
     OR v_deactivated THEN
    UPDATE public.web_accounts
    SET
      member_id = NEW.id,
      discord_name = COALESCE(v_new_dname, discord_name),
      ign = COALESCE(v_new_ign, ign),
      previous_igns = v_prev_igns,
      session_version = CASE
        WHEN v_deactivated THEN COALESCE(session_version, 1) + 1
        ELSE COALESCE(session_version, 1)
      END,
      revoked_jtis = CASE
        WHEN v_deactivated THEN '{}'::text[]
        ELSE COALESCE(revoked_jtis, '{}'::text[])
      END,
      updated_at = pg_catalog.clock_timestamp()
    WHERE id = v_acc.id;
  END IF;

  RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION public.sync_web_account_from_member() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.sync_web_account_from_member() TO service_role;

DROP TRIGGER IF EXISTS trg_sync_web_account_from_member ON public.members;
CREATE TRIGGER trg_sync_web_account_from_member
  AFTER INSERT OR UPDATE OF discord_id, discord_name, ign, status
  ON public.members
  FOR EACH ROW
  EXECUTE FUNCTION public.sync_web_account_from_member();

-- ----------------------------------------------------------------------------
-- 5. Harden Atomic OTP/Token Redemption RPC (Preserve SuperAdmin & role_override)
-- ----------------------------------------------------------------------------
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
  v_member_id uuid;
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

  -- Resolve canonical roster member_id if present
  SELECT m.id INTO v_member_id
  FROM public.members AS m
  WHERE pg_catalog.btrim(COALESCE(m.discord_id, '')) = v_discord_id
  ORDER BY (m.status = 'Active') DESC, m.updated_at DESC NULLS LAST
  LIMIT 1;

  -- Step 3: Lock existing web_accounts row for this verified Discord identity in the same transaction
  SELECT w.id, w.username, NULLIF(pg_catalog.btrim(COALESCE(w.password_hash, '')), '')
  INTO v_existing_id, v_existing_username, v_existing_pw_hash
  FROM public.web_accounts AS w
  WHERE w.discord_id = v_discord_id
  LIMIT 1
  FOR UPDATE;

  IF v_existing_id IS NULL AND v_mode = 'login' THEN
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
        RAISE EXCEPTION 'ACCOUNT_ALREADY_ACTIVATED' USING ERRCODE = 'P0001';
      END IF;

      RETURN QUERY
      UPDATE public.web_accounts AS w
      SET password_hash = v_pw_hash,
          member_id = COALESCE(v_member_id, w.member_id),
          discord_id = v_discord_id,
          discord_name = v_discord_name,
          ign = v_ign,
          role = CASE
            WHEN w.id = '09a2b017-d15b-46e9-8a8f-e247c4b98a9a'::uuid
              OR pg_catalog.lower(w.username) = 'meowi'
              OR w.role = 'superadmin' THEN 'superadmin'
            WHEN w.role_override IN ('admin', 'member') THEN w.role_override
            ELSE v_role
          END,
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
      member_id,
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
      v_member_id,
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
    SET member_id = COALESCE(v_member_id, w.member_id),
        discord_id = v_discord_id,
        discord_name = v_discord_name,
        ign = v_ign,
        role = CASE
          WHEN w.id = '09a2b017-d15b-46e9-8a8f-e247c4b98a9a'::uuid
            OR pg_catalog.lower(w.username) = 'meowi'
            OR w.role = 'superadmin' THEN 'superadmin'
          WHEN w.role_override IN ('admin', 'member') THEN w.role_override
          ELSE v_role
        END,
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
    member_id,
    discord_id,
    discord_name,
    ign,
    role,
    last_login_at,
    updated_at
  )
  VALUES (
    v_candidate_username,
    v_member_id,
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

COMMIT;
