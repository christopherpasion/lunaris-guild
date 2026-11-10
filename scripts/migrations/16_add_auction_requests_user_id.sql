-- =============================================================================
-- Migration 16: Add user_id column to public.auction_requests
-- Task: GATE-STG-PG — Auction Schema Parity & Missing-Column Remediation
-- =============================================================================
-- Description:
-- 1. Adds nullable user_id (text) to public.auction_requests to store the Discord
--    snowflake ID associated with auction bids, resolving the missing-column
--    runtime failure in award_auction_request_atomic() (line 282) and route handlers.
-- 2. Uses 'text' data type to match discord_id across members, profiles, and portal_otps,
--    preventing 64-bit integer overflow in JavaScript / JSON clients.
-- 3. Non-destructive and idempotent: adds column IF NOT EXISTS with NULL default,
--    preserving all historical auction rows without data fabrication.
-- 4. Creates indexes on (user_id) and (user_id, status) for efficient Discord ID lookup.
-- 5. Preserves existing RLS policies, table permissions, and transactional contracts.
-- =============================================================================

BEGIN;

ALTER TABLE public.auction_requests
  ADD COLUMN IF NOT EXISTS user_id text;

CREATE INDEX IF NOT EXISTS idx_auction_requests_user_id
  ON public.auction_requests (user_id);

CREATE INDEX IF NOT EXISTS idx_auction_requests_user_status
  ON public.auction_requests (user_id, status);

COMMIT;
