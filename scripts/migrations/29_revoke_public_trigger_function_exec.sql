-- ============================================================================
-- Migration 29: Revoke PUBLIC / anon / authenticated EXECUTE on Trigger & DDL Functions
-- ============================================================================
-- Prevents internal trigger functions and SECURITY DEFINER DDL helpers from
-- being invoked directly via PostgREST (/rest/v1/rpc/...).
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

REVOKE EXECUTE ON FUNCTION public.rls_auto_enable() FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.sync_auction_request_identity() FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.check_active_guild_member_cap() FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.validate_job_change_request() FROM PUBLIC, anon, authenticated;

COMMIT;
