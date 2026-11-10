-- ============================================================================
-- Migration 28: Covering Indexes for All Remaining Foreign Keys in public Schema
-- ============================================================================
-- Prevents sequential-scan lock contention during parent row UPDATE / DELETE
-- cascades (ON DELETE CASCADE / ON DELETE SET NULL) and speeds up joins.
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

CREATE INDEX IF NOT EXISTS idx_profile_fields_profile_id
  ON public.profile_fields (profile_id);

CREATE INDEX IF NOT EXISTS idx_profiles_guild_id
  ON public.profiles (guild_id);

CREATE INDEX IF NOT EXISTS idx_events_guild_id
  ON public.events (guild_id);

CREATE INDEX IF NOT EXISTS idx_events_created_by
  ON public.events (created_by);

CREATE INDEX IF NOT EXISTS idx_attendance_updated_by
  ON public.attendance (updated_by);

CREATE INDEX IF NOT EXISTS idx_rosters_created_by
  ON public.rosters (created_by);

CREATE INDEX IF NOT EXISTS idx_auction_events_guild_id
  ON public.auction_events (guild_id);

CREATE INDEX IF NOT EXISTS idx_auction_events_event_id
  ON public.auction_events (event_id);

CREATE INDEX IF NOT EXISTS idx_auction_items_auction_event_id
  ON public.auction_items (auction_event_id);

CREATE INDEX IF NOT EXISTS idx_bids_member_id
  ON public.bids (member_id);

CREATE INDEX IF NOT EXISTS idx_allocations_auction_item_id
  ON public.allocations (auction_item_id);

CREATE INDEX IF NOT EXISTS idx_allocations_event_id
  ON public.allocations (event_id);

CREATE INDEX IF NOT EXISTS idx_allocations_created_by
  ON public.allocations (created_by);

CREATE INDEX IF NOT EXISTS idx_audit_logs_actor_id
  ON public.audit_logs (actor_id);

COMMIT;
