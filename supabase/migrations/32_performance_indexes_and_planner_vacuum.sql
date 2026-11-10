-- =============================================================================
-- Migration 32: Targeted Composite Performance Indexes & Query Planner Vacuum
-- =============================================================================
-- 1. Adds composite index on auth_rate_limits(scope, window_expires_at) for fast range pruning
-- 2. Adds composite indexes on roster_activity for member/actor timeline queries
-- 3. Runs VACUUM ANALYZE across high-traffic production tables to refresh planner statistics
-- =============================================================================

BEGIN;

-- 1. auth_rate_limits composite index
CREATE INDEX IF NOT EXISTS idx_auth_rate_limits_scope_expires
  ON public.auth_rate_limits (scope, window_expires_at);

-- 2. roster_activity composite indexes
CREATE INDEX IF NOT EXISTS idx_roster_activity_member_created
  ON public.roster_activity (member_name, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_roster_activity_actor_created
  ON public.roster_activity (actor, created_at DESC);

COMMIT;

-- 3. Query Planner Statistics Refresh (outside transaction block)
VACUUM ANALYZE public.members;
VACUUM ANALYZE public.member_stats;
VACUUM ANALYZE public.attendance;
VACUUM ANALYZE public.attendance_loas;
VACUUM ANALYZE public.auction_requests;
VACUUM ANALYZE public.calamity_zone_queue;
VACUUM ANALYZE public.auth_rate_limits;
VACUUM ANALYZE public.web_accounts;
VACUUM ANALYZE public.guild_roster_slots;
VACUUM ANALYZE public.roster_slots;
VACUUM ANALYZE public.audit_logs;
VACUUM ANALYZE public.roster_activity;
