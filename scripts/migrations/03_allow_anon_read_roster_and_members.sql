-- 03_allow_anon_read_roster_and_members.sql
-- REMEDIATED (TASK-P1-02 Step 1.2C / B02-F07):
-- Superseded by 08_consolidate_rls_and_guild_scope.sql.
-- Anonymous (`anon`) SELECT access has been revoked across all guild and roster tables
-- so private member notes, Discord IDs, attendance, and roster data are accessed
-- exclusively via authenticated Next.js server routes (`service_role`) or guild-scoped
-- `authenticated` sessions.

DO $$
BEGIN
    -- 1. Rosters
    ALTER TABLE IF EXISTS public.rosters ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read rosters" ON public.rosters;
    DROP POLICY IF EXISTS "Authenticated users can read rosters" ON public.rosters;
    CREATE POLICY "Authenticated users can read rosters" ON public.rosters
        FOR SELECT TO authenticated, service_role
        USING (
            auth.role() = 'service_role'
            OR EXISTS (
                SELECT 1 FROM public.events e
                WHERE e.id = rosters.event_id
                  AND e.guild_id = public.current_guild_id()
            )
        );

    -- 2. Roster Slots
    ALTER TABLE IF EXISTS public.roster_slots ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read roster slots" ON public.roster_slots;
    DROP POLICY IF EXISTS "Authenticated users can read roster slots" ON public.roster_slots;
    CREATE POLICY "Authenticated users can read roster slots" ON public.roster_slots
        FOR SELECT TO authenticated, service_role
        USING (
            auth.role() = 'service_role'
            OR EXISTS (
                SELECT 1 FROM public.rosters r
                JOIN public.events e ON e.id = r.event_id
                WHERE r.id = roster_slots.roster_id
                  AND e.guild_id = public.current_guild_id()
            )
        );

    -- 3. Members
    ALTER TABLE IF EXISTS public.members ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read members" ON public.members;
    DROP POLICY IF EXISTS "Authenticated users can read members" ON public.members;
    CREATE POLICY "Authenticated users can read members" ON public.members
        FOR SELECT TO authenticated, service_role
        USING (auth.role() = 'service_role' OR guild_id = public.current_guild_id());

    -- 4. Member Stats
    ALTER TABLE IF EXISTS public.member_stats ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read member stats" ON public.member_stats;
    DROP POLICY IF EXISTS "Authenticated users can read member stats" ON public.member_stats;
    CREATE POLICY "Authenticated users can read member stats" ON public.member_stats
        FOR SELECT TO authenticated, service_role
        USING (
            auth.role() = 'service_role'
            OR EXISTS (
                SELECT 1 FROM public.members m
                WHERE m.id = member_stats.member_id
                  AND m.guild_id = public.current_guild_id()
            )
        );

    -- 5. Events
    ALTER TABLE IF EXISTS public.events ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read events" ON public.events;
    DROP POLICY IF EXISTS "Authenticated users can read events" ON public.events;
    CREATE POLICY "Authenticated users can read events" ON public.events
        FOR SELECT TO authenticated, service_role
        USING (auth.role() = 'service_role' OR guild_id = public.current_guild_id());

    -- 6. Attendance
    ALTER TABLE IF EXISTS public.attendance ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read attendance" ON public.attendance;
    DROP POLICY IF EXISTS "Authenticated users can read attendance" ON public.attendance;
    CREATE POLICY "Authenticated users can read attendance" ON public.attendance
        FOR SELECT TO authenticated, service_role
        USING (
            auth.role() = 'service_role'
            OR EXISTS (
                SELECT 1 FROM public.events e
                WHERE e.id = attendance.event_id
                  AND e.guild_id = public.current_guild_id()
            )
        );
END $$;
