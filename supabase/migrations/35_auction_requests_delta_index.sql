-- =============================================================================
-- Migration 35: Composite Delta Cursor Index on public.auction_requests
-- =============================================================================
-- Supports high-water-mark keyset pagination in fetch_pending_web_auction_requests
-- so idle delta polls return 0 rows via an index scan with minimal egress/CPU.
-- =============================================================================

BEGIN;

CREATE INDEX IF NOT EXISTS idx_auction_requests_delta_cursor
  ON public.auction_requests ((COALESCE(updated_at, created_at)), request_id);

COMMIT;
