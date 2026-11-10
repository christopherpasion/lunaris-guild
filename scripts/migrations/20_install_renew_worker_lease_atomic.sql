-- Migration 20: Install renew_worker_lease_atomic
-- Purpose: Safe distributed worker lease extension during Google Sheets reconciliation retries
-- Production Supabase Target: tfqhplolzyntugivmens

BEGIN;

CREATE OR REPLACE FUNCTION public.renew_worker_lease_atomic(
    p_guild_id uuid,
    p_lease_name text,
    p_worker_id text,
    p_duration_seconds integer DEFAULT 60
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
    v_renewed BOOLEAN := false;
BEGIN
    UPDATE public.guild_worker_leases
    SET expires_at = now() + (p_duration_seconds || ' seconds')::interval
    WHERE guild_id = p_guild_id
      AND lease_name = p_lease_name
      AND locked_by = p_worker_id
      AND expires_at >= now();

    IF FOUND THEN
        v_renewed := true;
    END IF;

    RETURN v_renewed;
END;
$function$;

ALTER FUNCTION public.renew_worker_lease_atomic(uuid, text, text, integer) OWNER TO postgres;

REVOKE ALL ON FUNCTION public.renew_worker_lease_atomic(uuid, text, text, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.renew_worker_lease_atomic(uuid, text, text, integer) TO postgres, service_role;

COMMIT;
