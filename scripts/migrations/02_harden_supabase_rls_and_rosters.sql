-- 02_harden_supabase_rls_and_rosters.sql
-- Hardens RLS on rosters, roster_slots, members, member_stats, events, attendance, and allocations.
-- Restricts public/anonymous SELECT access to authenticated users and service_role only.

DO $$
BEGIN
    -- 1. Members
    ALTER TABLE IF EXISTS public.members ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read members" ON public.members;
    DROP POLICY IF EXISTS "Authenticated users can read members" ON public.members;
    CREATE POLICY "Authenticated users can read members" ON public.members FOR SELECT TO authenticated, service_role USING (true);

    -- 2. Member Stats
    ALTER TABLE IF EXISTS public.member_stats ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read member stats" ON public.member_stats;
    DROP POLICY IF EXISTS "Authenticated users can read member stats" ON public.member_stats;
    CREATE POLICY "Authenticated users can read member stats" ON public.member_stats FOR SELECT TO authenticated, service_role USING (true);

    -- 3. Events
    ALTER TABLE IF EXISTS public.events ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read events" ON public.events;
    DROP POLICY IF EXISTS "Authenticated users can read events" ON public.events;
    CREATE POLICY "Authenticated users can read events" ON public.events FOR SELECT TO authenticated, service_role USING (true);

    -- 4. Rosters
    ALTER TABLE IF EXISTS public.rosters ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read rosters" ON public.rosters;
    DROP POLICY IF EXISTS "Authenticated users can read rosters" ON public.rosters;
    CREATE POLICY "Authenticated users can read rosters" ON public.rosters FOR SELECT TO authenticated, service_role USING (true);

    -- 5. Roster Slots
    ALTER TABLE IF EXISTS public.roster_slots ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read roster slots" ON public.roster_slots;
    DROP POLICY IF EXISTS "Authenticated users can read roster slots" ON public.roster_slots;
    CREATE POLICY "Authenticated users can read roster slots" ON public.roster_slots FOR SELECT TO authenticated, service_role USING (true);

    -- 6. Attendance
    ALTER TABLE IF EXISTS public.attendance ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read attendance" ON public.attendance;
    DROP POLICY IF EXISTS "Authenticated users can read attendance" ON public.attendance;
    CREATE POLICY "Authenticated users can read attendance" ON public.attendance FOR SELECT TO authenticated, service_role USING (true);

    -- 7. Allocations & Auctions
    ALTER TABLE IF EXISTS public.allocations ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read allocations" ON public.allocations;
    DROP POLICY IF EXISTS "Authenticated users can read allocations" ON public.allocations;
    CREATE POLICY "Authenticated users can read allocations" ON public.allocations FOR SELECT TO authenticated, service_role USING (true);

    ALTER TABLE IF EXISTS public.auction_events ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read auction events" ON public.auction_events;
    DROP POLICY IF EXISTS "Authenticated users can read auction events" ON public.auction_events;
    CREATE POLICY "Authenticated users can read auction events" ON public.auction_events FOR SELECT TO authenticated, service_role USING (true);

    ALTER TABLE IF EXISTS public.auction_items ENABLE ROW LEVEL SECURITY;
    DROP POLICY IF EXISTS "Anyone can read auction items" ON public.auction_items;
    DROP POLICY IF EXISTS "Authenticated users can read auction items" ON public.auction_items;
    CREATE POLICY "Authenticated users can read auction items" ON public.auction_items FOR SELECT TO authenticated, service_role USING (true);
END $$;
