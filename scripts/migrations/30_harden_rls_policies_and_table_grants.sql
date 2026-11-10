-- =============================================================================
-- Migration 30: PostgreSQL RLS Lockdown, Table Grant Hardening & InitPlan Optimization
-- =============================================================================
-- 1. Drops unauthenticated 'TO public' policies on public.guild_settings
-- 2. Revokes INSERT/UPDATE/DELETE/TRUNCATE table privileges from anon across public
-- 3. Drops unscoped legacy 'Officers manage roster_slots' and duplicate 'Service role manage events'
-- 4. Adds explicit service_role policies on internal tables with RLS enabled and 0 policies
-- 5. Wraps auth.role() and auth.uid() in (SELECT ...) across RLS policies for InitPlan caching
-- =============================================================================

BEGIN;

-- 1. Lock down public.guild_settings (remove 'TO public' policies)
DROP POLICY IF EXISTS "Service can manage guild settings" ON public.guild_settings;
DROP POLICY IF EXISTS "Anyone can read guild settings" ON public.guild_settings;

-- 2. Revoke dangerous table-level write privileges from anon and authenticated
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM anon;
REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM authenticated;

DO $$
DECLARE
  v_tbl text;
BEGIN
  FOREACH v_tbl IN ARRAY ARRAY[
    'guild_settings',
    'applications',
    'game_profiles',
    'guild_roster_slots',
    'guild_worker_leases',
    'job_change_requests',
    'officer_presence',
    'profile_fields'
  ]
  LOOP
    IF to_regclass('public.' || v_tbl) IS NOT NULL THEN
      EXECUTE format('REVOKE INSERT, UPDATE, DELETE ON TABLE public.%I FROM authenticated', v_tbl);
    END IF;
  END LOOP;
END $$;

-- 3. Drop legacy unscoped / duplicate policies
DROP POLICY IF EXISTS "Officers manage roster_slots" ON public.roster_slots;
DROP POLICY IF EXISTS "Service role manage events" ON public.events;

-- 4. Add explicit service_role policies on internal tables with RLS enabled and 0 policies
DO $$
DECLARE
  v_tbl text;
  v_pol text;
BEGIN
  FOREACH v_tbl IN ARRAY ARRAY[
    'applications',
    'game_profiles',
    'guild_roster_slots',
    'guild_worker_leases',
    'job_change_requests',
    'officer_presence',
    'profile_fields'
  ]
  LOOP
    IF to_regclass('public.' || v_tbl) IS NOT NULL THEN
      v_pol := 'Service role manages ' || v_tbl;
      EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I', v_pol, v_tbl);
      EXECUTE format(
        'CREATE POLICY %I ON public.%I FOR ALL TO service_role USING (true) WITH CHECK (true)',
        v_pol,
        v_tbl
      );
    END IF;
  END LOOP;
END $$;

-- 5. Rewrite public RLS policies to wrap auth.role() and auth.uid() in (SELECT ...) InitPlans
ALTER POLICY "Authenticated users can read allocations" ON public.allocations
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = allocations.member_id AND m.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage allocations" ON public.allocations
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = allocations.member_id AND m.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = allocations.member_id AND m.guild_id = public.current_guild_id()
  ))));

ALTER POLICY "Authenticated users can read attendance" ON public.attendance
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.events e
    WHERE e.id = attendance.event_id AND e.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage attendance" ON public.attendance
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.events e
    WHERE e.id = attendance.event_id AND e.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.events e
    WHERE e.id = attendance.event_id AND e.guild_id = public.current_guild_id()
  ))));

ALTER POLICY "Authenticated users can read auction events" ON public.auction_events
  USING (((SELECT auth.role()) = 'service_role'::text) OR (guild_id = public.current_guild_id()));

ALTER POLICY "Officers manage auction events" ON public.auction_events
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())));

ALTER POLICY "Authenticated users can read auction items" ON public.auction_items
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.auction_events ae
    WHERE ae.id = auction_items.auction_event_id AND ae.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage auction items" ON public.auction_items
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.auction_events ae
    WHERE ae.id = auction_items.auction_event_id AND ae.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.auction_events ae
    WHERE ae.id = auction_items.auction_event_id AND ae.guild_id = public.current_guild_id()
  ))));

ALTER POLICY "Officers can read guild audit logs" ON public.audit_logs
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())));

ALTER POLICY "Authenticated users can read bids" ON public.bids
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = bids.member_id AND m.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage bids" ON public.bids
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = bids.member_id AND m.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = bids.member_id AND m.guild_id = public.current_guild_id()
  ))));

ALTER POLICY "Authenticated users can read benchmarks" ON public.class_benchmarks
  USING (((SELECT auth.role()) = 'service_role'::text) OR (guild_id = public.current_guild_id()));

ALTER POLICY "Officers manage benchmarks" ON public.class_benchmarks
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())));

ALTER POLICY "Authenticated users can read events" ON public.events
  USING (((SELECT auth.role()) = 'service_role'::text) OR (guild_id = public.current_guild_id()));

ALTER POLICY "Officers manage events" ON public.events
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())));

ALTER POLICY "Authenticated users can read guilds" ON public.guilds
  USING (((SELECT auth.role()) = 'service_role'::text) OR (id = public.current_guild_id()));

ALTER POLICY "Authenticated users can read member stats" ON public.member_stats
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = member_stats.member_id AND m.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage member stats" ON public.member_stats
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = member_stats.member_id AND m.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = member_stats.member_id AND m.guild_id = public.current_guild_id()
  ))));

ALTER POLICY "Authenticated users can read members" ON public.members
  USING (((SELECT auth.role()) = 'service_role'::text) OR (guild_id = public.current_guild_id()));

ALTER POLICY "Officers manage members" ON public.members
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (guild_id = public.current_guild_id())));

ALTER POLICY "Users can read own profile" ON public.profiles
  USING ((id = (SELECT auth.uid())) OR ((SELECT auth.role()) = 'service_role'::text));

ALTER POLICY "Authenticated users can read roster slots" ON public.roster_slots
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.rosters r
    JOIN public.events e ON e.id = r.event_id
    WHERE r.id = roster_slots.roster_id AND e.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage roster slots" ON public.roster_slots
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.rosters r
    JOIN public.events e ON e.id = r.event_id
    WHERE r.id = roster_slots.roster_id AND e.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.rosters r
    JOIN public.events e ON e.id = r.event_id
    WHERE r.id = roster_slots.roster_id AND e.guild_id = public.current_guild_id()
  ))));

ALTER POLICY "Authenticated users can read rosters" ON public.rosters
  USING (((SELECT auth.role()) = 'service_role'::text) OR (EXISTS (
    SELECT 1 FROM public.events e
    WHERE e.id = rosters.event_id AND e.guild_id = public.current_guild_id()
  )));

ALTER POLICY "Officers manage rosters" ON public.rosters
  USING (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.events e
    WHERE e.id = rosters.event_id AND e.guild_id = public.current_guild_id()
  ))))
  WITH CHECK (((SELECT auth.role()) = 'service_role'::text) OR (public.is_officer() AND (EXISTS (
    SELECT 1 FROM public.events e
    WHERE e.id = rosters.event_id AND e.guild_id = public.current_guild_id()
  ))));

COMMIT;
