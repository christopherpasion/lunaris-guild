-- Migration: 04_lockdown_auction_requests_rls.sql
-- Findings: B36-F01 (P0), B02-F06 (P1)
-- Prerequisite: Ensure SUPABASE_SERVICE_ROLE_KEY is configured on the Next.js server
--               and src/lib/supabase.ts is deployed BEFORE executing against production.
-- Description:
--   1. Ensures public.auction_requests exists with RLS enabled.
--   2. Drops the P0 permissive FOR ALL TO public USING (true) policy ("Service can manage auction requests")
--      and public SELECT policy ("Anyone can read auction requests").
--   3. Revokes anonymous access on public.auction_requests and binds write access strictly to service_role.
--   4. Adds minimal self-read and service_role RLS policies on public.profiles so SQL helper functions
--      (current_guild_id, current_guild_rank, is_officer) have an explicit RLS contract.

CREATE TABLE IF NOT EXISTS public.auction_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id text UNIQUE NOT NULL,
    ign text NOT NULL,
    category text NOT NULL,
    item text NOT NULL,
    canonical_item text NOT NULL,
    unit_label text NOT NULL,
    status text NOT NULL DEFAULT 'Pending',
    message_link text DEFAULT '',
    sheet_timestamp text DEFAULT '',
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_auction_req_status ON public.auction_requests(status);
CREATE INDEX IF NOT EXISTS idx_auction_req_cat ON public.auction_requests(category);
CREATE INDEX IF NOT EXISTS idx_auction_req_item ON public.auction_requests(canonical_item);
CREATE INDEX IF NOT EXISTS idx_auction_req_ign ON public.auction_requests(ign);

ALTER TABLE public.auction_requests ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.auction_requests FROM anon;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.auction_requests FROM authenticated;
GRANT SELECT ON public.auction_requests TO authenticated;
GRANT ALL ON public.auction_requests TO service_role;

DROP POLICY IF EXISTS "Anyone can read auction requests" ON public.auction_requests;
DROP POLICY IF EXISTS "Service can manage auction requests" ON public.auction_requests;
DROP POLICY IF EXISTS "Authenticated users can read auction requests" ON public.auction_requests;
DROP POLICY IF EXISTS "Service role manages auction requests" ON public.auction_requests;

CREATE POLICY "Authenticated users can read auction requests"
    ON public.auction_requests
    FOR SELECT
    TO authenticated, service_role
    USING (true);

CREATE POLICY "Service role manages auction requests"
    ON public.auction_requests
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'profiles'
    ) THEN
        ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS "Users can read own profile" ON public.profiles;
        CREATE POLICY "Users can read own profile"
            ON public.profiles
            FOR SELECT
            TO authenticated, service_role
            USING (id = auth.uid() OR auth.role() = 'service_role');

        DROP POLICY IF EXISTS "Service role manages profiles" ON public.profiles;
        CREATE POLICY "Service role manages profiles"
            ON public.profiles
            FOR ALL
            TO service_role
            USING (true)
            WITH CHECK (true);
    END IF;
END $$;
