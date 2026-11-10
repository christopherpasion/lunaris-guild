-- =============================================================================
-- Migration 15: Global Database-Wide Active Member Capacity Enforcement Trigger
-- Task: TASK-P2-01 — Step 2.01 (Database-Wide 150 Active Member Ceiling Protection)
-- =============================================================================
-- Objectives:
-- 1. Enforce the authoritative maximum of 150 Active members per guild across
--    ALL direct database writers (direct SQL INSERT, UPDATE, UPSERT, batch scripts,
--    sync workers, and stored procedures).
-- 2. Concurrency Serialization: Acquire transactional advisory lock
--    pg_advisory_xact_lock(hashtext('member_creation_' || NEW.guild_id::text))
--    matching the exact locking contract established in Migration 14
--    (create_member_atomic and update_member_atomic).
-- 3. Trigger Timing: AFTER INSERT OR UPDATE FOR EACH ROW.
--    This cleanly supports `INSERT ... ON CONFLICT (guild_id, ign) DO UPDATE`
--    by allowing Postgres conflict resolution to evaluate before capacity checks.
-- 4. Scope & Selectivity: Lock and count ONLY when active membership in NEW.guild_id
--    increases:
--    - INSERT with status = 'Active'
--    - UPDATE transitioning status to 'Active' from Inactive/Retired
--    - UPDATE transferring an Active member from another guild into NEW.guild_id
--    Routine updates to existing Active members in the same guild (ign, class,
--    rank, notes, scores) do not acquire advisory locks or evaluate counts.
-- 5. Cross-Guild Transfer & Deadlock Avoidance:
--    When a member moves between guilds, only the destination guild (NEW.guild_id)
--    experiences an active population increase. Locking only NEW.guild_id eliminates
--    multi-resource lock inversion and prevents deadlocks.
-- 6. Historical Data Preservation: Historical inactive and retired records are
--    strictly preserved. Exceeding capacity raises a clean 'check_violation'
--    exception and rolls back without silent deletion or state corruption.
-- 7. Security: SECURITY DEFINER with search_path = public, pg_temp.
--    Revoke execute from PUBLIC, anon, authenticated; grant strictly to service_role.
-- =============================================================================

BEGIN;

-- 1. Preflight Verification: Verify existing active member counts across all guilds (Check 1.9)
DO $$
DECLARE
  v_violating_guild RECORD;
BEGIN
  FOR v_violating_guild IN
    SELECT guild_id, count(*) AS active_count
    FROM public.members
    WHERE status = 'Active'
    GROUP BY guild_id
    HAVING count(*) > 150
  LOOP
    RAISE EXCEPTION 'Preflight check failed: Guild % currently has % active members (exceeds 150). Resolve existing active count before deploying capacity trigger.',
      v_violating_guild.guild_id, v_violating_guild.active_count
      USING ERRCODE = 'check_violation';
  END LOOP;
END;
$$;

-- 2. Database-Wide Active Member Capacity Trigger Function
CREATE OR REPLACE FUNCTION public.enforce_active_guild_member_cap()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_active_count int;
BEGIN
  -- Only evaluate when an operation actually increases the Active member count in NEW.guild_id:
  -- 1. Newly inserted member with status = 'Active'
  -- 2. Existing member whose status transitions to 'Active' from non-Active
  -- 3. Existing Active member transferred from a different guild into NEW.guild_id
  IF NEW.status = 'Active' AND (
    TG_OP = 'INSERT' OR
    OLD.status IS DISTINCT FROM 'Active' OR
    OLD.guild_id IS DISTINCT FROM NEW.guild_id
  ) THEN
    -- Acquire transaction-scoped advisory lock on NEW.guild_id to serialize
    -- concurrent additions/reactivations. Uses the exact same key as Migration 14.
    PERFORM pg_advisory_xact_lock(hashtext('member_creation_' || NEW.guild_id::text));

    -- Count authoritative active members in the destination guild (including this row)
    SELECT count(*) INTO v_active_count
    FROM public.members
    WHERE guild_id = NEW.guild_id
      AND status = 'Active';

    -- Strictly enforce the 150-member ceiling
    IF v_active_count > 150 THEN
      RAISE EXCEPTION 'Guild active member capacity exceeded: Maximum 150 active members allowed in guild %. Currently active: %',
        NEW.guild_id, v_active_count
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;

  RETURN NEW;
END;
$$;

-- 2. Restrict execute permissions to service_role
REVOKE ALL ON FUNCTION public.enforce_active_guild_member_cap() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.enforce_active_guild_member_cap() TO service_role;

-- 3. Install AFTER INSERT OR UPDATE Trigger on public.members
DROP TRIGGER IF EXISTS trg_enforce_active_guild_member_cap ON public.members;
DROP TRIGGER IF EXISTS trg_check_active_member_cap ON public.members;

CREATE TRIGGER trg_enforce_active_guild_member_cap
  AFTER INSERT OR UPDATE ON public.members
  FOR EACH ROW
  EXECUTE FUNCTION public.enforce_active_guild_member_cap();

COMMIT;
