-- =============================================================================
-- Migration 32: Automatic Cascading Member Deactivation Trigger
-- =============================================================================
-- Description:
-- When a member transitions from 'Active' to 'Inactive' or 'Retired':
-- 1. Automatically cancel all pending auction requests ('Cancelled (Left Guild)')
-- 2. Automatically vacate all active roster slots (SET member_id = NULL)
-- 3. Automatically evict from Calamity Zone matchmaking queues
-- =============================================================================

CREATE OR REPLACE FUNCTION public.cascade_member_deactivation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
  -- Only fire when member transitions from Active to non-Active
  IF OLD.status = 'Active' AND NEW.status <> 'Active' THEN
    -- 1. Cancel pending auction requests
    UPDATE public.auction_requests
    SET status = 'Cancelled (Left Guild)',
        updated_at = pg_catalog.clock_timestamp()
    WHERE (member_id = NEW.id OR pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(NEW.ign)))
      AND status = 'Pending';

    -- 2. Vacate active roster slots
    UPDATE public.roster_slots
    SET member_id = NULL
    WHERE member_id = NEW.id;

    -- 3. Evict from calamity zone matchmaking queues
    DELETE FROM public.calamity_zone_queue
    WHERE member_id = NEW.id
       OR pg_catalog.lower(pg_catalog.btrim(ign)) = pg_catalog.lower(pg_catalog.btrim(NEW.ign));
  END IF;

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_cascade_member_deactivation ON public.members;
CREATE TRIGGER trg_cascade_member_deactivation
  AFTER UPDATE OF status ON public.members
  FOR EACH ROW
  EXECUTE FUNCTION public.cascade_member_deactivation();
