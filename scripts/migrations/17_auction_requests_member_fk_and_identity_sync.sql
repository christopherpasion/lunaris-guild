-- =============================================================================
-- Migration 17: Add member_id Foreign Key, Backfill Identity & Sync Trigger
-- Task: Auction Queue Identity Backfill & Foreign Key Integrity
-- =============================================================================
-- Description:
-- 1. Adds nullable member_id (uuid) referencing public.members(id) ON DELETE SET NULL.
-- 2. Creates performance indexes on (member_id) and (member_id, status).
-- 3. Backfills member_id, user_id (Discord ID), and guild_id across all auction_requests
--    matching active members via exact IGN and previous aliases.
-- 4. Creates an atomic BEFORE INSERT OR UPDATE trigger function to ensure all future bids
--    from Discord bot, web portal, or imports synchronize member_id, user_id, guild_id, and ign.
-- 5. Non-destructive, idempotent, and maintains 100% backward compatibility.
-- =============================================================================

BEGIN;

-- 1. Add foreign key column if not exists
ALTER TABLE public.auction_requests
  ADD COLUMN IF NOT EXISTS member_id uuid REFERENCES public.members(id) ON DELETE SET NULL;

-- 2. Create performance indexes
CREATE INDEX IF NOT EXISTS idx_auction_requests_member_id
  ON public.auction_requests (member_id);

CREATE INDEX IF NOT EXISTS idx_auction_requests_member_status
  ON public.auction_requests (member_id, status);

CREATE INDEX IF NOT EXISTS idx_auction_requests_guild_status
  ON public.auction_requests (guild_id, status);

-- 3. Deterministic Backfill Phase 1: Exact IGN Match
UPDATE public.auction_requests ar
SET 
  member_id = m.id,
  user_id = COALESCE(ar.user_id, m.discord_id),
  guild_id = COALESCE(ar.guild_id, m.guild_id, '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'::uuid)
FROM public.members m
WHERE LOWER(TRIM(ar.ign)) = LOWER(TRIM(m.ign))
  AND (ar.member_id IS NULL OR ar.user_id IS NULL OR ar.guild_id IS NULL);

-- 4. Deterministic Backfill Phase 2: Previous IGNs / Aliases Match
UPDATE public.auction_requests ar
SET 
  member_id = m.id,
  user_id = COALESCE(ar.user_id, m.discord_id),
  guild_id = COALESCE(ar.guild_id, m.guild_id, '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'::uuid),
  ign = m.ign
FROM public.members m
WHERE ar.member_id IS NULL
  AND m.previous_igns IS NOT NULL
  AND LOWER(TRIM(ar.ign)) = ANY(SELECT LOWER(TRIM(unnest(m.previous_igns))));

-- 5. Atomic Identity Synchronization Trigger Function
CREATE OR REPLACE FUNCTION public.sync_auction_request_identity()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_member record;
BEGIN
  -- Default canonical guild_id if missing
  IF NEW.guild_id IS NULL THEN
    NEW.guild_id := '0ffee6ae-2ae3-49bf-a826-bd6844e04cf0'::uuid;
  END IF;

  -- Case A: member_id explicitly provided (e.g. from Web Portal)
  IF NEW.member_id IS NOT NULL THEN
    SELECT id, ign, discord_id, guild_id INTO v_member
    FROM public.members
    WHERE id = NEW.member_id;

    IF FOUND THEN
      IF NEW.user_id IS NULL AND v_member.discord_id IS NOT NULL THEN
        NEW.user_id := v_member.discord_id;
      END IF;
      IF NEW.ign IS NULL OR TRIM(NEW.ign) = '' THEN
        NEW.ign := v_member.ign;
      END IF;
      IF v_member.guild_id IS NOT NULL THEN
        NEW.guild_id := v_member.guild_id;
      END IF;
      RETURN NEW;
    END IF;
  END IF;

  -- Case B: user_id provided (e.g. Discord Bot snowflake ID)
  IF NEW.user_id IS NOT NULL AND TRIM(NEW.user_id) != '' THEN
    SELECT id, ign, discord_id, guild_id INTO v_member
    FROM public.members
    WHERE discord_id = TRIM(NEW.user_id)
    ORDER BY (status = 'Active') DESC, updated_at DESC
    LIMIT 1;

    IF FOUND THEN
      NEW.member_id := v_member.id;
      IF NEW.ign IS NULL OR TRIM(NEW.ign) = '' THEN
        NEW.ign := v_member.ign;
      END IF;
      IF v_member.guild_id IS NOT NULL THEN
        NEW.guild_id := v_member.guild_id;
      END IF;
      RETURN NEW;
    END IF;
  END IF;

  -- Case C: Resolve by IGN (exact or alias)
  IF NEW.ign IS NOT NULL AND TRIM(NEW.ign) != '' THEN
    -- Try exact IGN first
    SELECT id, ign, discord_id, guild_id INTO v_member
    FROM public.members
    WHERE LOWER(TRIM(ign)) = LOWER(TRIM(NEW.ign))
    ORDER BY (status = 'Active') DESC, updated_at DESC
    LIMIT 1;

    IF NOT FOUND THEN
      -- Try previous aliases
      SELECT id, ign, discord_id, guild_id INTO v_member
      FROM public.members
      WHERE previous_igns IS NOT NULL
        AND LOWER(TRIM(NEW.ign)) = ANY(SELECT LOWER(TRIM(unnest(previous_igns))))
      ORDER BY (status = 'Active') DESC, updated_at DESC
      LIMIT 1;
    END IF;

    IF FOUND THEN
      NEW.member_id := v_member.id;
      NEW.ign := v_member.ign; -- Canonicalize
      IF NEW.user_id IS NULL AND v_member.discord_id IS NOT NULL THEN
        NEW.user_id := v_member.discord_id;
      END IF;
      IF v_member.guild_id IS NOT NULL THEN
        NEW.guild_id := v_member.guild_id;
      END IF;
    END IF;
  END IF;

  RETURN NEW;
END;
$$;

-- 6. Attach Trigger to public.auction_requests
DROP TRIGGER IF EXISTS trg_auction_requests_identity_sync ON public.auction_requests;
CREATE TRIGGER trg_auction_requests_identity_sync
  BEFORE INSERT OR UPDATE OF member_id, user_id, ign
  ON public.auction_requests
  FOR EACH ROW
  EXECUTE FUNCTION public.sync_auction_request_identity();

COMMIT;
