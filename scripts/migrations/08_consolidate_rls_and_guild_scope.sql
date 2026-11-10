-- ============================================================================
-- Migration 08: Consolidated Supabase RLS & Guild-Scoped Policies
-- (TASK-P1-02 Step 1.2C — Related Finding: B02-F07)
-- ============================================================================
-- SECURITY OBJECTIVES:
-- 1. Revoke unrestricted anonymous (`anon` / `PUBLIC`) table reads opened by
--    legacy `03_allow_anon_read_roster_and_members.sql` across rosters,
--    roster_slots, members, member_stats, events, attendance, guilds,
--    class_benchmarks, bids, allocations, auction_events, auction_items,
--    and audit_logs.
-- 2. Enforce guild row scope (`guild_id = public.current_guild_id()`) on all
--    `authenticated` read and Officer mutation policies so direct JWT clients
--    cannot read or mutate rows across guild boundaries, while preserving full
--    `service_role` access for authenticated Next.js server routes and the
--    Python Discord bot.
-- 3. Preserve all protections from Migrations 04, 05, 06, and 07.
-- ============================================================================

BEGIN;

-- 1. Harden helper functions with explicit search_path
CREATE OR REPLACE FUNCTION public.current_guild_id()
RETURNS uuid
LANGUAGE sql
STABLE
SET search_path = public, pg_temp
AS $$
  SELECT guild_id FROM public.profiles WHERE id = auth.uid()
$$;

CREATE OR REPLACE FUNCTION public.current_guild_rank()
RETURNS public.guild_rank
LANGUAGE sql
STABLE
SET search_path = public, pg_temp
AS $$
  SELECT role FROM public.profiles WHERE id = auth.uid()
$$;

CREATE OR REPLACE FUNCTION public.is_officer()
RETURNS boolean
LANGUAGE sql
STABLE
SET search_path = public, pg_temp
AS $$
  SELECT COALESCE(public.current_guild_rank() IN ('Guild Leader', 'Officer', 'Leadership'), false)
$$;

-- 2. Enable RLS across all core guild tables
ALTER TABLE IF EXISTS public.guilds ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.members ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.member_stats ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.class_benchmarks ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.events ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.attendance ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.rosters ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.roster_slots ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.auction_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.auction_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.bids ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.allocations ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.auction_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.audit_logs ENABLE ROW LEVEL SECURITY;

-- 3. Revoke anonymous / PUBLIC table-level grants across all guild tables
REVOKE ALL ON TABLE
  public.guilds,
  public.profiles,
  public.members,
  public.member_stats,
  public.class_benchmarks,
  public.events,
  public.attendance,
  public.rosters,
  public.roster_slots,
  public.auction_events,
  public.auction_items,
  public.bids,
  public.allocations,
  public.auction_requests,
  public.audit_logs
FROM PUBLIC, anon;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE
  public.guilds,
  public.profiles,
  public.auction_requests,
  public.audit_logs
FROM authenticated;

GRANT SELECT ON TABLE
  public.guilds,
  public.profiles,
  public.members,
  public.member_stats,
  public.class_benchmarks,
  public.events,
  public.attendance,
  public.rosters,
  public.roster_slots,
  public.auction_events,
  public.auction_items,
  public.bids,
  public.allocations,
  public.auction_requests,
  public.audit_logs
TO authenticated;

GRANT ALL ON TABLE
  public.guilds,
  public.profiles,
  public.members,
  public.member_stats,
  public.class_benchmarks,
  public.events,
  public.attendance,
  public.rosters,
  public.roster_slots,
  public.auction_events,
  public.auction_items,
  public.bids,
  public.allocations,
  public.auction_requests,
  public.audit_logs
TO service_role;

-- 4. Guilds policies
DROP POLICY IF EXISTS "Anyone can read guilds" ON public.guilds;
DROP POLICY IF EXISTS "Authenticated users can read guilds" ON public.guilds;
CREATE POLICY "Authenticated users can read guilds" ON public.guilds
FOR SELECT TO authenticated, service_role
USING (auth.role() = 'service_role' OR id = public.current_guild_id());

DROP POLICY IF EXISTS "Service role manages guilds" ON public.guilds;
CREATE POLICY "Service role manages guilds" ON public.guilds
FOR ALL TO service_role
USING (true)
WITH CHECK (true);

-- 5. Profiles policies (preserving Migration 04 contract)
DROP POLICY IF EXISTS "Users can read own profile" ON public.profiles;
CREATE POLICY "Users can read own profile" ON public.profiles
FOR SELECT TO authenticated, service_role
USING (id = auth.uid() OR auth.role() = 'service_role');

DROP POLICY IF EXISTS "Service role manages profiles" ON public.profiles;
CREATE POLICY "Service role manages profiles" ON public.profiles
FOR ALL TO service_role
USING (true)
WITH CHECK (true);

-- 6. Members policies (guild-scoped)
DROP POLICY IF EXISTS "Anyone can read members" ON public.members;
DROP POLICY IF EXISTS "Authenticated users can read members" ON public.members;
CREATE POLICY "Authenticated users can read members" ON public.members
FOR SELECT TO authenticated, service_role
USING (auth.role() = 'service_role' OR guild_id = public.current_guild_id());

DROP POLICY IF EXISTS "Officers manage members" ON public.members;
CREATE POLICY "Officers manage members" ON public.members
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
);

-- 7. Member Stats policies (scoped via parent member's guild_id)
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

DROP POLICY IF EXISTS "Officers manage member stats" ON public.member_stats;
CREATE POLICY "Officers manage member stats" ON public.member_stats
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.members m
      WHERE m.id = member_stats.member_id
        AND m.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.members m
      WHERE m.id = member_stats.member_id
        AND m.guild_id = public.current_guild_id()
    )
  )
);

-- 8. Class Benchmarks policies (guild-scoped)
DROP POLICY IF EXISTS "Anyone can read benchmarks" ON public.class_benchmarks;
DROP POLICY IF EXISTS "Authenticated users can read benchmarks" ON public.class_benchmarks;
CREATE POLICY "Authenticated users can read benchmarks" ON public.class_benchmarks
FOR SELECT TO authenticated, service_role
USING (auth.role() = 'service_role' OR guild_id = public.current_guild_id());

DROP POLICY IF EXISTS "Officers manage benchmarks" ON public.class_benchmarks;
CREATE POLICY "Officers manage benchmarks" ON public.class_benchmarks
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
);

-- 9. Events policies (guild-scoped)
DROP POLICY IF EXISTS "Anyone can read events" ON public.events;
DROP POLICY IF EXISTS "Authenticated users can read events" ON public.events;
CREATE POLICY "Authenticated users can read events" ON public.events
FOR SELECT TO authenticated, service_role
USING (auth.role() = 'service_role' OR guild_id = public.current_guild_id());

DROP POLICY IF EXISTS "Officers manage events" ON public.events;
CREATE POLICY "Officers manage events" ON public.events
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
);

-- 10. Attendance policies (scoped via parent event's guild_id)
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

DROP POLICY IF EXISTS "Officers manage attendance" ON public.attendance;
CREATE POLICY "Officers manage attendance" ON public.attendance
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.events e
      WHERE e.id = attendance.event_id
        AND e.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.events e
      WHERE e.id = attendance.event_id
        AND e.guild_id = public.current_guild_id()
    )
  )
);

-- 11. Rosters policies (scoped via parent event's guild_id)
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

DROP POLICY IF EXISTS "Officers manage rosters" ON public.rosters;
CREATE POLICY "Officers manage rosters" ON public.rosters
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.events e
      WHERE e.id = rosters.event_id
        AND e.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.events e
      WHERE e.id = rosters.event_id
        AND e.guild_id = public.current_guild_id()
    )
  )
);

-- 12. Roster Slots policies (scoped via parent roster -> event guild_id)
DROP POLICY IF EXISTS "Anyone can read roster slots" ON public.roster_slots;
DROP POLICY IF EXISTS "Authenticated users can read roster slots" ON public.roster_slots;
CREATE POLICY "Authenticated users can read roster slots" ON public.roster_slots
FOR SELECT TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR EXISTS (
    SELECT 1
    FROM public.rosters r
    JOIN public.events e ON e.id = r.event_id
    WHERE r.id = roster_slots.roster_id
      AND e.guild_id = public.current_guild_id()
  )
);

DROP POLICY IF EXISTS "Officers manage roster slots" ON public.roster_slots;
CREATE POLICY "Officers manage roster slots" ON public.roster_slots
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1
      FROM public.rosters r
      JOIN public.events e ON e.id = r.event_id
      WHERE r.id = roster_slots.roster_id
        AND e.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1
      FROM public.rosters r
      JOIN public.events e ON e.id = r.event_id
      WHERE r.id = roster_slots.roster_id
        AND e.guild_id = public.current_guild_id()
    )
  )
);

-- 13. Auction Events, Auction Items, Bids, Allocations policies (guild-scoped)
DROP POLICY IF EXISTS "Anyone can read auction events" ON public.auction_events;
DROP POLICY IF EXISTS "Authenticated users can read auction events" ON public.auction_events;
CREATE POLICY "Authenticated users can read auction events" ON public.auction_events
FOR SELECT TO authenticated, service_role
USING (auth.role() = 'service_role' OR guild_id = public.current_guild_id());

DROP POLICY IF EXISTS "Officers manage auction events" ON public.auction_events;
CREATE POLICY "Officers manage auction events" ON public.auction_events
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
);

DROP POLICY IF EXISTS "Anyone can read auction items" ON public.auction_items;
DROP POLICY IF EXISTS "Authenticated users can read auction items" ON public.auction_items;
CREATE POLICY "Authenticated users can read auction items" ON public.auction_items
FOR SELECT TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR EXISTS (
    SELECT 1 FROM public.auction_events ae
    WHERE ae.id = auction_items.auction_event_id
      AND ae.guild_id = public.current_guild_id()
  )
);

DROP POLICY IF EXISTS "Officers manage auction items" ON public.auction_items;
CREATE POLICY "Officers manage auction items" ON public.auction_items
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.auction_events ae
      WHERE ae.id = auction_items.auction_event_id
        AND ae.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.auction_events ae
      WHERE ae.id = auction_items.auction_event_id
        AND ae.guild_id = public.current_guild_id()
    )
  )
);

DROP POLICY IF EXISTS "Anyone can read bids" ON public.bids;
DROP POLICY IF EXISTS "Authenticated users can read bids" ON public.bids;
CREATE POLICY "Authenticated users can read bids" ON public.bids
FOR SELECT TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = bids.member_id
      AND m.guild_id = public.current_guild_id()
  )
);

DROP POLICY IF EXISTS "Officers manage bids" ON public.bids;
CREATE POLICY "Officers manage bids" ON public.bids
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.members m
      WHERE m.id = bids.member_id
        AND m.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.members m
      WHERE m.id = bids.member_id
        AND m.guild_id = public.current_guild_id()
    )
  )
);

DROP POLICY IF EXISTS "Anyone can read allocations" ON public.allocations;
DROP POLICY IF EXISTS "Authenticated users can read allocations" ON public.allocations;
CREATE POLICY "Authenticated users can read allocations" ON public.allocations
FOR SELECT TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR EXISTS (
    SELECT 1 FROM public.members m
    WHERE m.id = allocations.member_id
      AND m.guild_id = public.current_guild_id()
  )
);

DROP POLICY IF EXISTS "Officers manage allocations" ON public.allocations;
CREATE POLICY "Officers manage allocations" ON public.allocations
FOR ALL TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.members m
      WHERE m.id = allocations.member_id
        AND m.guild_id = public.current_guild_id()
    )
  )
)
WITH CHECK (
  auth.role() = 'service_role'
  OR (
    public.is_officer()
    AND EXISTS (
      SELECT 1 FROM public.members m
      WHERE m.id = allocations.member_id
        AND m.guild_id = public.current_guild_id()
    )
  )
);

-- 14. Auction Requests policies (preserving Migration 04 contract)
DROP POLICY IF EXISTS "Anyone can read auction requests" ON public.auction_requests;
DROP POLICY IF EXISTS "Service can manage auction requests" ON public.auction_requests;
DROP POLICY IF EXISTS "Authenticated users can read auction requests" ON public.auction_requests;
CREATE POLICY "Authenticated users can read auction requests" ON public.auction_requests
FOR SELECT TO authenticated, service_role
USING (true);

DROP POLICY IF EXISTS "Service role manages auction requests" ON public.auction_requests;
CREATE POLICY "Service role manages auction requests" ON public.auction_requests
FOR ALL TO service_role
USING (true)
WITH CHECK (true);

-- 15. Audit Logs policies (restricted to guild officers & service_role; never anon)
DROP POLICY IF EXISTS "Anyone can read audit logs" ON public.audit_logs;
DROP POLICY IF EXISTS "Officers can read guild audit logs" ON public.audit_logs;
CREATE POLICY "Officers can read guild audit logs" ON public.audit_logs
FOR SELECT TO authenticated, service_role
USING (
  auth.role() = 'service_role'
  OR (public.is_officer() AND guild_id = public.current_guild_id())
);

DROP POLICY IF EXISTS "Service role manages audit logs" ON public.audit_logs;
CREATE POLICY "Service role manages audit logs" ON public.audit_logs
FOR ALL TO service_role
USING (true)
WITH CHECK (true);

COMMIT;
