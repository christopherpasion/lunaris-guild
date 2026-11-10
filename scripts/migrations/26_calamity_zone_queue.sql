-- ============================================================================
-- Migration 26: Calamity Zone (/cz) Dungeon Queue & Readiness Tracking
-- ============================================================================
-- Goals:
-- 1. Create `public.calamity_zone_queue` to track live dungeon queue entries,
--    Aggressive (A) & Defensive (D) stat snapshots, target boss scope, runner
--    completions, and Discord bot notification synchronization.
-- 2. Enforce a partial unique index `uq_cz_active_member_queue` on
--    `(discord_id, difficulty) WHERE status IN ('Queued', 'In Run')` so each
--    member can have at most one active queue entry per difficulty while
--    retaining full historical `Completed` and `Cancelled` records.
-- 3. Enable Row-Level Security (RLS) locked down exclusively to `service_role`
--    so all reads and writes are strictly mediated by authenticated Next.js
--    server routes and the Python Discord bot.
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

CREATE TABLE IF NOT EXISTS public.calamity_zone_queue (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  guild_id uuid REFERENCES public.guilds(id) ON DELETE CASCADE,
  member_id uuid REFERENCES public.members(id) ON DELETE SET NULL,
  discord_id text NOT NULL,
  ign text NOT NULL,
  main_class text NOT NULL DEFAULT 'Adventurer',
  difficulty text NOT NULL DEFAULT 'Nightmare',
  boss_scope text NOT NULL DEFAULT 'All Bosses',
  aggressive_stat integer NOT NULL DEFAULT 0,
  defensive_stat integer NOT NULL DEFAULT 0,
  eab_tier text NOT NULL DEFAULT '',
  gear_rating integer NOT NULL DEFAULT 0,
  status text NOT NULL DEFAULT 'Queued',
  notes text NOT NULL DEFAULT '',
  runner_ign text,
  runner_discord_id text,
  source text NOT NULL DEFAULT 'discord',
  bot_notified_status text NOT NULL DEFAULT 'Queued',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  CONSTRAINT calamity_zone_queue_status_check
    CHECK (status IN ('Queued', 'In Run', 'Completed', 'Cancelled')),
  CONSTRAINT calamity_zone_queue_difficulty_check
    CHECK (difficulty IN ('Common', 'Hard', 'Nightmare', 'Hell', 'Endless'))
);

DROP INDEX IF EXISTS public.uq_cz_active_member_queue;

CREATE UNIQUE INDEX IF NOT EXISTS uq_cz_active_member_boss_queue
  ON public.calamity_zone_queue (discord_id, difficulty, boss_scope)
  WHERE status IN ('Queued', 'In Run');

CREATE INDEX IF NOT EXISTS idx_cz_queue_boss_status_created
  ON public.calamity_zone_queue (boss_scope, status, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_cz_queue_guild_id
  ON public.calamity_zone_queue (guild_id);

CREATE INDEX IF NOT EXISTS idx_cz_queue_member_id
  ON public.calamity_zone_queue (member_id);

CREATE INDEX IF NOT EXISTS idx_cz_queue_status_created
  ON public.calamity_zone_queue (status, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_cz_queue_completed_at
  ON public.calamity_zone_queue (completed_at DESC)
  WHERE status = 'Completed';

CREATE INDEX IF NOT EXISTS idx_cz_queue_discord_id
  ON public.calamity_zone_queue (discord_id);

CREATE INDEX IF NOT EXISTS idx_cz_queue_bot_sync
  ON public.calamity_zone_queue (updated_at ASC)
  WHERE status <> bot_notified_status OR (source = 'web' AND bot_notified_status = 'Pending');

ALTER TABLE public.calamity_zone_queue ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.calamity_zone_queue FROM anon, authenticated;
GRANT ALL ON public.calamity_zone_queue TO service_role;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_policies
    WHERE schemaname = 'public'
      AND tablename = 'calamity_zone_queue'
      AND policyname = 'service_role_full_access_cz_queue'
  ) THEN
    CREATE POLICY "service_role_full_access_cz_queue"
      ON public.calamity_zone_queue
      FOR ALL
      TO service_role
      USING (true)
      WITH CHECK (true);
  END IF;
END
$$;

COMMIT;
