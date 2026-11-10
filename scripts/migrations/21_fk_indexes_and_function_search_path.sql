-- Migration 21: Foreign-Key Leading Indexes, Duplicate Index Cleanup & Trigger Function search_path
-- Ensures fast B-tree lookups on hot foreign-key columns, drops redundant composite index,
-- and pins search_path = public, pg_temp on remaining public trigger functions.

BEGIN;

-- 1. Add missing leading B-tree indexes on hot foreign-key columns
CREATE INDEX IF NOT EXISTS idx_member_stats_member_id
    ON public.member_stats (member_id);

CREATE INDEX IF NOT EXISTS idx_attendance_member_id
    ON public.attendance (member_id);

CREATE INDEX IF NOT EXISTS idx_roster_slots_member_id
    ON public.roster_slots (member_id);

CREATE INDEX IF NOT EXISTS idx_guild_roster_slots_member_id
    ON public.guild_roster_slots (member_id);

CREATE INDEX IF NOT EXISTS idx_members_profile_id
    ON public.members (profile_id);

CREATE INDEX IF NOT EXISTS idx_audit_logs_guild_id
    ON public.audit_logs (guild_id);

-- 2. Drop duplicate index on public.guild_roster_slots
-- (uq_guild_roster_slots_member already indexes (guild_id, member_id))
DROP INDEX IF EXISTS public.idx_guild_roster_slots_guild_member;

-- 3. Pin search_path on remaining public trigger functions
ALTER FUNCTION public.check_active_guild_member_cap()
    SET search_path = public, pg_temp;

ALTER FUNCTION public.validate_job_change_request()
    SET search_path = public, pg_temp;

COMMIT;
