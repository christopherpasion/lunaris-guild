-- =============================================================================
-- Migration 34: Create public.member_pilots (SSOT for [P] Pilot Assignments)
-- =============================================================================
-- 1. Stores many-to-many pilot-to-member links anchored by member_id (UUID) and
--    pilot_discord_id (TEXT) so IGN renames never break pilot assignments.
-- 2. Enforces strict RLS: anon has zero access; service_role manages rows.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.member_pilots (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  guild_id            uuid NOT NULL REFERENCES public.guilds(id) ON DELETE CASCADE,
  member_id           uuid NOT NULL REFERENCES public.members(id) ON DELETE CASCADE,
  pilot_discord_id    text NOT NULL,
  pilot_discord_name  text,
  is_active           boolean NOT NULL DEFAULT true,
  notes               text,
  created_by          text,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_member_pilots_guild_pilot_member UNIQUE (guild_id, pilot_discord_id, member_id)
);

CREATE INDEX IF NOT EXISTS idx_member_pilots_guild_pilot
  ON public.member_pilots (guild_id, pilot_discord_id)
  WHERE is_active = true;

CREATE INDEX IF NOT EXISTS idx_member_pilots_member_id
  ON public.member_pilots (member_id);

ALTER TABLE public.member_pilots ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.member_pilots FROM anon;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE public.member_pilots FROM authenticated;

DROP POLICY IF EXISTS "Service role manages member_pilots" ON public.member_pilots;
CREATE POLICY "Service role manages member_pilots"
  ON public.member_pilots
  FOR ALL
  TO service_role
  USING (true)
  WITH CHECK (true);

COMMIT;
