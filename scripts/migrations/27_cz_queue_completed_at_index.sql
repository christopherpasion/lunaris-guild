-- ============================================================================
-- Migration 27: Partial Index on calamity_zone_queue(completed_at DESC)
-- ============================================================================
-- Optimizes weekly Top Runners leaderboard & weeklyClears aggregation queries:
--   WHERE status = 'Completed' AND completed_at >= weekStartIso
--   ORDER BY completed_at DESC
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

CREATE INDEX IF NOT EXISTS idx_cz_queue_completed_at
  ON public.calamity_zone_queue (completed_at DESC)
  WHERE status = 'Completed';

COMMIT;
