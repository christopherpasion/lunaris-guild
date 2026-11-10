-- Migration: 01_secure_portal_otps_rls.sql
-- Description: Enable Row Level Security on portal_otps and restrict access strictly to service_role.

ALTER TABLE IF EXISTS public.portal_otps ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.portal_otps FROM anon, authenticated;
GRANT ALL ON public.portal_otps TO service_role;

DROP POLICY IF EXISTS "Service role full access on portal_otps" ON public.portal_otps;
CREATE POLICY "Service role full access on portal_otps" 
    ON public.portal_otps 
    FOR ALL 
    TO service_role 
    USING (true) 
    WITH CHECK (true);
