-- =============================================================================
-- Migration 31: Lock Down Default Privileges (pg_default_acl) & Storage RLS
-- =============================================================================
-- 1. Revokes default INSERT/UPDATE/DELETE/TRUNCATE on future public tables from anon
-- 2. Revokes default TRUNCATE on future public tables from authenticated
-- 3. Revokes default EXECUTE on future public functions from PUBLIC, anon, authenticated
-- 4. Adds explicit service_role RLS policy on storage.objects for gear-screenshots
-- =============================================================================

BEGIN;

-- 1. Lock down default privileges for objects created by postgres in schema public
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
  REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLES FROM PUBLIC, anon;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
  REVOKE TRUNCATE ON TABLES FROM authenticated;

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
  REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated;

-- 2. Also attempt for supabase_admin if current role is a member/superuser
DO $$
BEGIN
  EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLES FROM PUBLIC, anon';
  EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public REVOKE TRUNCATE ON TABLES FROM authenticated';
  EXECUTE 'ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated';
EXCEPTION
  WHEN insufficient_privilege OR undefined_object THEN
    NULL;
END $$;

-- 3. Explicit service_role policy on storage.objects for gear-screenshots bucket
DO $$
BEGIN
  IF to_regclass('storage.objects') IS NOT NULL THEN
    DROP POLICY IF EXISTS "Service role manages gear-screenshots" ON storage.objects;
    CREATE POLICY "Service role manages gear-screenshots"
      ON storage.objects
      FOR ALL
      TO service_role
      USING (bucket_id = 'gear-screenshots')
      WITH CHECK (bucket_id = 'gear-screenshots');
  END IF;
EXCEPTION
  WHEN insufficient_privilege THEN
    NULL;
END $$;

COMMIT;
