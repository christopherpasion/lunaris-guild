-- ============================================================================
-- Migration 24: Safe Purge of Unreferenced Duplicate Guild Rows
-- ============================================================================
-- Removes residual `<name>__duplicate_<uuid>` rows created during Migration 07
-- ONLY when they have zero referenced rows across all guild-scoped tables
-- (and only unassigned `member_id IS NULL` template rows in `guild_roster_slots`).
-- ============================================================================

BEGIN;

DO $$
DECLARE
  v_dup RECORD;
  v_ref_count bigint;
BEGIN
  FOR v_dup IN
    SELECT id, name
    FROM public.guilds
    WHERE name LIKE '%\_\_duplicate\_%' ESCAPE '\'
    FOR UPDATE
  LOOP
    SELECT
      (SELECT count(*) FROM public.members WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.events WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.class_benchmarks WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.auction_requests WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.auction_events WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.audit_logs WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.attendance_loas WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.profiles WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.guild_worker_leases WHERE guild_id = v_dup.id) +
      (SELECT count(*) FROM public.guild_roster_slots WHERE guild_id = v_dup.id AND member_id IS NOT NULL)
    INTO v_ref_count;

    IF v_ref_count = 0 THEN
      DELETE FROM public.guild_roster_slots
      WHERE guild_id = v_dup.id
        AND member_id IS NULL;

      DELETE FROM public.guilds
      WHERE id = v_dup.id;
    END IF;
  END LOOP;
END $$;

COMMIT;
