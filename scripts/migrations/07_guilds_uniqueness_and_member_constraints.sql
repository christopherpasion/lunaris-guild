-- ============================================================================
-- Migration 07: Guild Identity Uniqueness, Non-Destructive Duplicate
-- Reconciliation & Guild-Scoped Member Lookup Indexes (TASK-P1-02 Step 1.2B)
-- Related Findings: B02-F03, B02-F04
-- ============================================================================
-- SAFETY NOTES:
-- 1. Never deletes any rows from public.guilds or any dependent tables.
-- 2. If duplicate guild names already exist in public.guilds, safely re-points
--    non-conflicting dependent foreign keys to the canonical guild record
--    (most populated by member count, then oldest created_at, then lowest id)
--    and renames residual duplicate guild names in-place (`<name>__duplicate_<id>`)
--    before adding the UNIQUE(name) constraint.
-- 3. Preserves guild-scoped member uniqueness (`UNIQUE (guild_id, ign)`) rather
--    than global uniqueness so distinct guilds can legitimately hold members
--    with the same IGN or Discord ID.
-- ============================================================================

BEGIN;

DO $$
DECLARE
  v_dup_group RECORD;
  v_canonical_id uuid;
  v_dup_row RECORD;
BEGIN
  -- 1. Non-destructively reconcile any pre-existing duplicate guild names
  FOR v_dup_group IN
    SELECT lower(btrim(name)) AS norm_name
    FROM public.guilds
    GROUP BY lower(btrim(name))
    HAVING count(*) > 1
  LOOP
    -- Select canonical guild row: most members first, then oldest created_at, then lowest UUID
    SELECT g.id
    INTO v_canonical_id
    FROM public.guilds g
    LEFT JOIN public.members m ON m.guild_id = g.id
    WHERE lower(btrim(g.name)) = v_dup_group.norm_name
    GROUP BY g.id, g.created_at
    ORDER BY count(m.id) DESC, g.created_at ASC, g.id ASC
    LIMIT 1;

    FOR v_dup_row IN
      SELECT g.id, g.name
      FROM public.guilds g
      WHERE lower(btrim(g.name)) = v_dup_group.norm_name
        AND g.id <> v_canonical_id
      ORDER BY g.created_at ASC, g.id ASC
      FOR UPDATE
    LOOP
      -- Re-point profiles
      UPDATE public.profiles
      SET guild_id = v_canonical_id
      WHERE guild_id = v_dup_row.id;

      -- Re-point members where (guild_id, ign) does not collide in canonical guild
      UPDATE public.members m
      SET guild_id = v_canonical_id,
          updated_at = now()
      WHERE m.guild_id = v_dup_row.id
        AND NOT EXISTS (
          SELECT 1
          FROM public.members c
          WHERE c.guild_id = v_canonical_id
            AND lower(btrim(c.ign)) = lower(btrim(m.ign))
        );

      -- Re-point class_benchmarks where (guild_id, class_name, build_type) does not collide
      UPDATE public.class_benchmarks b
      SET guild_id = v_canonical_id,
          updated_at = now()
      WHERE b.guild_id = v_dup_row.id
        AND NOT EXISTS (
          SELECT 1
          FROM public.class_benchmarks c
          WHERE c.guild_id = v_canonical_id
            AND c.class_name = b.class_name
            AND c.build_type = b.build_type
        );

      -- Re-point events, auction_events, and audit_logs
      UPDATE public.events
      SET guild_id = v_canonical_id
      WHERE guild_id = v_dup_row.id;

      UPDATE public.auction_events
      SET guild_id = v_canonical_id
      WHERE guild_id = v_dup_row.id;

      UPDATE public.audit_logs
      SET guild_id = v_canonical_id
      WHERE guild_id = v_dup_row.id;

      -- Non-destructively disambiguate the duplicate guild's name without deleting the row
      UPDATE public.guilds
      SET name = btrim(v_dup_row.name) || '__duplicate_' || v_dup_row.id::text
      WHERE id = v_dup_row.id;
    END LOOP;
  END LOOP;

  -- 2. Add UNIQUE (name) constraint on public.guilds if not already present
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public'
      AND t.relname = 'guilds'
      AND c.contype = 'u'
      AND c.conname = 'guilds_name_key'
  ) THEN
    ALTER TABLE public.guilds
      ADD CONSTRAINT guilds_name_key UNIQUE (name);
  END IF;
END;
$$;

-- Case-insensitive unique index on normalized guild name
CREATE UNIQUE INDEX IF NOT EXISTS idx_guilds_name_lower_uniq
  ON public.guilds (lower(btrim(name)));

-- Guild-scoped case-insensitive lookup index on public.members (never global across guilds)
CREATE INDEX IF NOT EXISTS idx_members_guild_ign_lower
  ON public.members (guild_id, lower(btrim(ign)));

-- Atomic, concurrency-safe guild resolution/provisioning RPC
CREATE OR REPLACE FUNCTION public.ensure_guild_id(
  p_name text DEFAULT 'LUNARIS',
  p_server_name text DEFAULT 'LUNARIS Guild'
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
  v_clean_name text := COALESCE(NULLIF(btrim(p_name), ''), 'LUNARIS');
  v_clean_server text := COALESCE(NULLIF(btrim(p_server_name), ''), v_clean_name || ' Guild');
  v_guild_id uuid;
BEGIN
  SELECT g.id
  INTO v_guild_id
  FROM public.guilds g
  WHERE lower(btrim(g.name)) = lower(v_clean_name)
  ORDER BY g.created_at ASC, g.id ASC
  LIMIT 1;

  IF v_guild_id IS NOT NULL THEN
    RETURN v_guild_id;
  END IF;

  PERFORM pg_advisory_xact_lock(hashtext('public.guilds:' || lower(v_clean_name)));

  INSERT INTO public.guilds (name, server_name)
  VALUES (v_clean_name, v_clean_server)
  ON CONFLICT DO NOTHING
  RETURNING id INTO v_guild_id;

  IF v_guild_id IS NOT NULL THEN
    RETURN v_guild_id;
  END IF;

  SELECT g.id
  INTO v_guild_id
  FROM public.guilds g
  WHERE lower(btrim(g.name)) = lower(v_clean_name)
  ORDER BY g.created_at ASC, g.id ASC
  LIMIT 1;

  IF v_guild_id IS NULL THEN
    RAISE EXCEPTION 'Unable to resolve or create guild %', v_clean_name;
  END IF;

  RETURN v_guild_id;
END;
$$;

REVOKE ALL ON FUNCTION public.ensure_guild_id(text, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ensure_guild_id(text, text) TO service_role;

COMMIT;
