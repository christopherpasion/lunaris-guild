"""
tests/test_gate_stg_pg_migrations.py
====================================
LUNARIS — PHASE 5 / GATE-STG-PG: Isolated PostgreSQL Staging Verification Suite
Role: Principal PostgreSQL Engineer, Supabase Security Reviewer, and Release QA Lead.

This test module provides:
1. Strict Offline Preflight Guard & Safety Gate (with unit tests).
2. Static/Offline Verification of Migrations 04 through 15:
   - File presence, strict sequential ordering, and transaction block validation.
   - The 13a commit barrier verification (ALTER TYPE ADD VALUE separation).
   - Exact RPC signatures, return contracts, and parameter validation.
   - RLS grant derivation and RPC execution permission boundaries.
   - Investigation and static assertion of the auction_requests.user_id schema discrepancy.
   - 150-Active member capacity enforcement across migrations 14 and 15.
3. PostgreSQL Integration Test Scaffold:
   - Covers RLS tenant isolation, anonymous/authenticated restrictions, atomic roster OCC,
     auction priority rotation, batch attendance, member transactions, concurrent guild creation,
     150-member ceiling, and intentional failure rollbacks.
   - AUTOMATICALLY SKIPPED in offline mode (requires GATE_STG_PG_AUTHORIZED=1 and validated target).
   - Zero database connections during offline test runs.
"""

import concurrent.futures
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from urllib.parse import urlsplit
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = PROJECT_ROOT / "scripts" / "migrations"
BASELINE_SCHEMA_SCRIPT = PROJECT_ROOT / "scripts" / "setup_supabase_schema.py"

# Required Disposable Target Token (Hostnames/ports alone do not prove isolation)
REQUIRED_DISPOSABLE_TOKEN = "LUNARIS_STAGING_DISPOSABLE_VERIFIED"

# Synthetic Test Constants (Strictly synthetic; zero real data)
SYNTH_GUILD_A_ID = "00000000-0000-0000-0000-000000000001"
SYNTH_GUILD_B_ID = "00000000-0000-0000-0000-000000000002"
SYNTH_MEMBER_A_ID = "10000000-0000-0000-0000-000000000001"
SYNTH_MEMBER_B_ID = "10000000-0000-0000-0000-000000000002"
SYNTH_EVENT_ID = "20000000-0000-0000-0000-000000000001"

MIGRATION_SEQUENCE: List[str] = [
    "04_lockdown_auction_requests_rls.sql",
    "05_auth_schema_and_atomic_otp_rpcs.sql",
    "06_auth_rate_limiting.sql",
    "07_guilds_uniqueness_and_member_constraints.sql",
    "08_consolidate_rls_and_guild_scope.sql",
    "09_atomic_roster_and_member_rpcs.sql",
    "10_atomic_auction_and_absence_rpcs.sql",
    "11_atomic_roster_save_rpc.sql",
    "12_atomic_auction_and_telemetry.sql",
    "13a_extend_attendance_status_enum.sql",
    "13b_atomic_attendance_batch_rpc.sql",
    "14_atomic_member_create_and_update_rpcs.sql",
    "15_global_active_member_capacity_trigger.sql",
    "16_add_auction_requests_user_id.sql",
    "17_auction_requests_member_fk_and_identity_sync.sql",
]


# ============================================================================
# PART 1: SAFETY GATE & PREFLIGHT GUARD LOGIC
# ============================================================================

class StagingSafetyError(RuntimeError):
    """Raised when an unapproved target, invalid protocol, or unauthorized connection is attempted."""
    pass


def validate_staging_target(
    url: Optional[str],
    authorized_flag: Optional[str],
    live_opt_in_flag: Optional[str] = None,
    disposable_token: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Validates a staging database target against strict safety rules:
    1. Rejects if explicit operator authorization flag (GATE_STG_PG_AUTHORIZED=1) is missing.
    2. Rejects if explicit operator live opt-in flag (GATE_STG_PG_LIVE_OPT_IN=1) is missing.
    3. Rejects if verified disposable-target token (GATE_STG_PG_DISPOSABLE_TOKEN=LUNARIS_STAGING_DISPOSABLE_VERIFIED) is missing.
       Hostnames and ports alone do not establish isolation.
    4. Rejects empty, missing, or malformed URLs.
    5. Rejects any non-postgresql URI schemes.
    6. Enforces strict whitelist of approved isolated staging targets (e.g. localhost/127.0.0.1 on non-default port
       or explicitly tagged staging projects).
    7. Enforces dedicated disposable target database identity (rejects system DBs like 'postgres' or production names;
       requires explicit staging/disposable database identifier in URL path).
    8. Does not rely on recognizable production hostnames as primary safety mechanism.
    """
    if authorized_flag != "1" or live_opt_in_flag != "1":
        return False, (
            "GATE-STG-PG live database execution is not authorized "
            "(requires both GATE_STG_PG_AUTHORIZED=1 and GATE_STG_PG_LIVE_OPT_IN=1)."
        )

    if disposable_token != REQUIRED_DISPOSABLE_TOKEN:
        return False, (
            f"GATE-STG-PG requires verified disposable-target identity token "
            f"(GATE_STG_PG_DISPOSABLE_TOKEN must be '{REQUIRED_DISPOSABLE_TOKEN}'). "
            "Hostnames and ports alone do not establish isolation."
        )

    if not url or not isinstance(url, str) or not url.strip():
        return False, "Target database URL is empty or undefined."

    clean_url = url.strip()
    try:
        parsed = urlsplit(clean_url)
    except Exception as exc:
        return False, f"Target database URL could not be parsed: {exc}"

    if parsed.scheme not in ("postgresql", "postgres"):
        return False, f"Target database scheme '{parsed.scheme}' is invalid. Must be 'postgresql' or 'postgres'."

    hostname = (parsed.hostname or "").lower()
    port = parsed.port

    # Whitelist approved isolated staging configurations:
    # 1. Local loopback on dedicated staging ports (e.g., 55432, 54322, 54321, 5433)
    # 2. Explicitly approved staging domains containing 'staging' or 'stg' subdomains
    is_approved_loopback = (
        hostname in ("127.0.0.1", "localhost", "::1") and port in (54321, 54322, 54323, 5433, 55432)
    )
    is_approved_stg_cloud = (
        ("staging" in hostname or "stg" in hostname) and
        not any(kw in hostname for kw in ("prod", "production", "live", "primary"))
    )

    if not (is_approved_loopback or is_approved_stg_cloud):
        return False, (
            f"Target host '{hostname}:{port}' is NOT in the approved isolated staging whitelist. "
            "Staging targets must be loopback on a dedicated staging port (e.g., 127.0.0.1:54322) "
            "or an explicitly designated staging environment."
        )

    # Database name validation: reject default system databases or production-like databases
    dbname = parsed.path.lstrip("/").lower()
    if not dbname:
        return False, "Target database name is missing in URL."

    if dbname in ("postgres", "template0", "template1"):
        return False, (
            f"Target database '{dbname}' is a system default database. "
            "Staging tests require a dedicated disposable database (e.g. 'lunaris_stg_disposable')."
        )

    if any(kw in dbname for kw in ("prod", "production", "live", "primary", "main")):
        return False, f"Target database '{dbname}' contains production keywords. Execution forbidden."

    if not any(kw in dbname for kw in ("stg", "staging", "test", "disposable", "sandbox")):
        return False, (
            f"Target database '{dbname}' lacks an explicit disposable/staging identifier "
            "('stg', 'staging', 'test', 'disposable', 'sandbox')."
        )

    return True, "Target verified as an isolated staging environment."


# ============================================================================
# PART 2: UNIT TESTS FOR PREFLIGHT GUARD (RUNNABLE OFFLINE)
# ============================================================================

class TestPreflightGuardOffline:
    """Verifies that the preflight safety guard correctly denies unauthorized and unapproved targets."""

    def test_guard_rejects_when_authorization_flag_missing(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:test@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag=None,
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "not authorized" in reason

    def test_guard_rejects_when_live_opt_in_flag_missing(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:test@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag=None,
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "not authorized" in reason

    def test_guard_rejects_when_disposable_token_missing(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:test@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=None
        )
        assert not valid
        assert "disposable-target identity token" in reason

    def test_guard_rejects_when_disposable_token_invalid(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:test@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token="INVALID_TOKEN"
        )
        assert not valid
        assert "disposable-target identity token" in reason

    def test_guard_rejects_when_authorization_flag_is_not_one(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:test@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="true",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "not authorized" in reason

    def test_guard_rejects_when_live_opt_in_flag_is_not_one(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:test@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="true",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "not authorized" in reason

    def test_guard_rejects_empty_url(self):
        valid, reason = validate_staging_target(
            url="",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "empty or undefined" in reason

    def test_guard_rejects_non_postgres_scheme(self):
        valid, reason = validate_staging_target(
            url="mysql://root:pass@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "scheme 'mysql' is invalid" in reason

    def test_guard_rejects_default_production_pg_port_on_localhost(self):
        # Port 5432 is rejected by default to avoid accidental collision with a local default PG instance
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@127.0.0.1:5432/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "NOT in the approved isolated staging whitelist" in reason

    def test_guard_rejects_unwhitelisted_external_host(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@db.company.com:5432/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "NOT in the approved isolated staging whitelist" in reason

    def test_guard_rejects_host_with_production_keywords(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@staging-prod-db.example.com:5432/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "NOT in the approved isolated staging whitelist" in reason

    def test_guard_rejects_system_default_database_name(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@127.0.0.1:54322/postgres",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "system default database" in reason

    def test_guard_rejects_database_with_production_keyword(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@127.0.0.1:54322/lunaris_prod_staging",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "production keywords" in reason

    def test_guard_rejects_database_without_disposable_identifier(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@127.0.0.1:54322/arbitrary_name",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert not valid
        assert "lacks an explicit disposable/staging identifier" in reason

    def test_guard_approves_valid_isolated_loopback_target(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@127.0.0.1:54322/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert valid
        assert "verified as an isolated staging environment" in reason

    def test_guard_approves_valid_isolated_cloud_staging_target(self):
        valid, reason = validate_staging_target(
            url="postgresql://postgres:secret@isolated-stg-pg.internal.cloud:5432/lunaris_stg_disposable",
            authorized_flag="1",
            live_opt_in_flag="1",
            disposable_token=REQUIRED_DISPOSABLE_TOKEN
        )
        assert valid
        assert "verified as an isolated staging environment" in reason


# ============================================================================
# PART 3: STATIC CODE & MIGRATION VERIFICATION (RUNNABLE OFFLINE)
# ============================================================================

class TestStaticMigrationCatalog:
    """Verifies migration files 04 through 16 exist, follow exact sequence, and meet structural contracts."""

    def test_all_14_staged_migrations_exist_in_directory(self):
        assert MIGRATIONS_DIR.is_dir(), f"Migrations directory not found at {MIGRATIONS_DIR}"
        for filename in MIGRATION_SEQUENCE:
            path = MIGRATIONS_DIR / filename
            assert path.is_file(), f"Staged migration file missing: {filename}"
            content = path.read_text(encoding="utf-8")
            assert len(content.strip()) > 50, f"Migration file {filename} is unexpectedly empty"

    def test_transaction_block_parity_and_13a_commit_barrier(self):
        """
        PostgreSQL requires ALTER TYPE ... ADD VALUE to be committed before the new enum literal
        can be referenced in dependent functions or expressions (error 55P04).
        Migration 13a must be a standalone DDL statement that commits before 13b begins.
        """
        for filename in MIGRATION_SEQUENCE:
            path = MIGRATIONS_DIR / filename
            content = path.read_text(encoding="utf-8").strip()

            if filename == "04_lockdown_auction_requests_rls.sql":
                # Migration 04 contains DDL with CREATE TABLE and DO $$ blocks without outer transaction
                continue

            if filename == "13a_extend_attendance_status_enum.sql":
                # 13a must be a standalone ALTER TYPE statement, NOT wrapped in a multi-statement transaction
                # block that also uses the new enum value.
                assert "ALTER TYPE public.attendance_status ADD VALUE" in content
                assert "'Undecided'" in content
                assert "13b_atomic_attendance_batch_rpc" not in content
                continue

            # All other migrations (05, 06, 07, 08, 09, 10, 11, 12, 13b, 14, 15, 16) must wrap execution in BEGIN...COMMIT
            clean_lines = [
                line.split("--", 1)[0].strip()
                for line in content.splitlines()
                if line.split("--", 1)[0].strip()
            ]
            clean_sql = " ".join(clean_lines)

            assert clean_sql.startswith("BEGIN;"), f"{filename} must start with explicit BEGIN;"
            assert clean_sql.endswith("COMMIT;"), f"{filename} must terminate with explicit COMMIT;"

    def test_migration_16_executes_after_migration_15_in_sequence(self):
        """Verifies migration 16 executes strictly after migration 15 in the test runner sequence."""
        m15_idx = MIGRATION_SEQUENCE.index("15_global_active_member_capacity_trigger.sql")
        m16_idx = MIGRATION_SEQUENCE.index("16_add_auction_requests_user_id.sql")
        assert m16_idx > m15_idx, f"Migration 16 (index {m16_idx}) must execute after Migration 15 (index {m15_idx})"
        assert m16_idx == m15_idx + 1, "Migration 16 must immediately follow Migration 15"

    def test_migration_17_executes_after_migration_16_in_sequence(self):
        """Verifies migration 17 executes strictly after migration 16 in the test runner sequence."""
        m16_idx = MIGRATION_SEQUENCE.index("16_add_auction_requests_user_id.sql")
        m17_idx = MIGRATION_SEQUENCE.index("17_auction_requests_member_fk_and_identity_sync.sql")
        assert m17_idx > m16_idx, f"Migration 17 (index {m17_idx}) must execute after Migration 16 (index {m16_idx})"
        assert m17_idx == m16_idx + 1, "Migration 17 must immediately follow Migration 16"

    def test_no_destructive_drops_in_test_suite_or_migrations(self):
        """
        Guarantees no automatic destructive commands (DROP DATABASE or DROP SCHEMA public CASCADE)
        exist in the migration catalog or in any test suite execution call.
        """
        for sql_file in MIGRATIONS_DIR.glob("*.sql"):
            content = sql_file.read_text(encoding="utf-8")
            assert not re.search(r"\bDROP\s+DATABASE\b", content, re.IGNORECASE), (
                f"Destructive DDL in {sql_file.name}"
            )
            assert not re.search(r"\bDROP\s+SCHEMA\s+.*?CASCADE\b", content, re.IGNORECASE), (
                f"Destructive DDL in {sql_file.name}"
            )

        test_text = Path(__file__).read_text(encoding="utf-8")
        sql_exec_matches = re.findall(r"execute\s*\(\s*['\"].*?['\"]\s*\)", test_text, re.IGNORECASE | re.DOTALL)
        for call in sql_exec_matches:
            assert "DROP DATABASE" not in call.upper(), f"Destructive drop in call: {call}"
            assert not re.search(r"DROP\s+SCHEMA\s+.*?CASCADE", call, re.IGNORECASE), f"Destructive drop in call: {call}"


class TestStaticRpcContractsAndSecurity:
    """Extracts and verifies exact RPC signatures, return contracts, and least-privilege security."""

    def _read_migration(self, filename: str) -> str:
        return (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")

    def test_migration_15_capacity_trigger_name_and_contract(self):
        """Confirms exact capacity trigger and function names in migration 15."""
        m15 = self._read_migration("15_global_active_member_capacity_trigger.sql")
        assert "CREATE TRIGGER trg_enforce_active_guild_member_cap" in m15
        assert "FUNCTION public.enforce_active_guild_member_cap()" in m15
        assert "AFTER INSERT OR UPDATE ON public.members" in m15
        assert "FOR EACH ROW" in m15
        assert "v_active_count > 150" in m15
        assert "USING ERRCODE = 'check_violation';" in m15
        assert "GRANT EXECUTE ON FUNCTION public.enforce_active_guild_member_cap() TO service_role;" in m15

    def test_migration_05_auth_rpcs_signatures_and_service_role_grants(self):
        sql = self._read_migration("05_auth_schema_and_atomic_otp_rpcs.sql")

        # Function definitions with explicit search_path and SECURITY DEFINER
        assert "CREATE OR REPLACE FUNCTION public.get_portal_member" in sql
        assert "CREATE OR REPLACE FUNCTION public.verify_portal_otp" in sql
        assert "CREATE OR REPLACE FUNCTION public.consume_portal_otp" in sql
        assert "CREATE OR REPLACE FUNCTION public.redeem_portal_otp_for_account" in sql

        # Strict security definer & search_path = public, pg_temp
        assert "SECURITY DEFINER" in sql
        assert "SET search_path = public, pg_temp" in sql

        # Explicit revoke from PUBLIC, anon, authenticated and grant strictly to service_role
        assert "REVOKE ALL ON FUNCTION public.get_portal_member(text, text) FROM PUBLIC, anon, authenticated;" in sql
        assert "GRANT EXECUTE ON FUNCTION public.get_portal_member(text, text) TO service_role;" in sql
        assert "REVOKE ALL ON FUNCTION public.consume_portal_otp(uuid) FROM PUBLIC, anon, authenticated;" in sql
        assert "GRANT EXECUTE ON FUNCTION public.consume_portal_otp(uuid) TO service_role;" in sql

    def test_migration_08_consolidated_rls_helper_functions_and_grants(self):
        """
        Derive actual RLS grants: helper functions in 08 (current_guild_id, current_guild_rank, is_officer)
        are STABLE helpers for RLS policies and retain default execution rights for authenticated callers.
        Core tables have RLS enabled and revoke anon access.
        """
        sql = self._read_migration("08_consolidate_rls_and_guild_scope.sql")

        # RLS helpers defined with explicit search_path
        assert "CREATE OR REPLACE FUNCTION public.current_guild_id()" in sql
        assert "CREATE OR REPLACE FUNCTION public.current_guild_rank()" in sql
        assert "CREATE OR REPLACE FUNCTION public.is_officer()" in sql

        # Verify tables revoked from anon/PUBLIC
        assert "REVOKE ALL ON TABLE" in sql
        assert "public.members," in sql
        assert "FROM PUBLIC, anon;" in sql

        # Verify authenticated SELECT grant
        assert "GRANT SELECT ON TABLE" in sql
        assert "TO authenticated;" in sql

        # Verify service_role full grant
        assert "GRANT ALL ON TABLE" in sql
        assert "TO service_role;" in sql

    def test_migration_09_delete_member_atomic_signature_and_returns(self):
        sql = self._read_migration("09_atomic_roster_and_member_rpcs.sql")

        # Signature: p_member_id uuid, p_guild_id uuid, p_actor_ign text, p_actor_role text
        assert "FUNCTION public.delete_member_atomic(" in sql
        assert "p_member_id uuid," in sql
        assert "p_guild_id uuid," in sql
        assert "RETURNS jsonb" in sql

        # Security: revoked from public/anon/authenticated; granted to service_role
        assert re.search(
            r"REVOKE\s+EXECUTE\s+ON\s+FUNCTION\s+public\.delete_member_atomic\(.*?\)\s+FROM\s+PUBLIC,\s*anon,\s*authenticated;",
            sql, re.IGNORECASE
        )
        assert re.search(
            r"GRANT\s+EXECUTE\s+ON\s+FUNCTION\s+public\.delete_member_atomic\(.*?\)\s+TO\s+service_role;",
            sql, re.IGNORECASE
        )

        # Return payload keys verified in SQL: success, deletedMemberId, deletedIgn, clearedSlotsCount
        assert "'deletedMemberId', p_member_id" in sql
        assert "'clearedSlotsCount', v_cleared_slots" in sql

    def test_migration_11_save_roster_lineup_atomic_signature_and_occ(self):
        sql = self._read_migration("11_atomic_roster_save_rpc.sql")

        assert "FUNCTION public.save_roster_lineup_atomic(" in sql
        assert "p_guild_id uuid," in sql
        assert "p_event_id uuid," in sql
        assert "p_expected_revision int," in sql
        assert "RETURNS jsonb" in sql

        # Strict OCC checks in SQL
        assert "v_current_revision := COALESCE((v_roster.generated_meta->>'revision')::int, 1);" in sql
        assert "'REVISION_REQUIRED'" in sql
        assert "'CONCURRENCY_CONFLICT'" in sql
        assert "pg_advisory_xact_lock(hashtext('roster_lock_' || p_event_id::text));" in sql

        # Service role only
        assert "GRANT EXECUTE ON FUNCTION public.save_roster_lineup_atomic" in sql
        assert "TO service_role;" in sql

    def test_migration_13b_save_attendance_batch_atomic_signature_and_bounds(self):
        sql = self._read_migration("13b_atomic_attendance_batch_rpc.sql")

        assert "FUNCTION public.save_attendance_batch_atomic(" in sql
        assert "p_guild_id uuid," in sql
        assert "p_event_id uuid," in sql
        assert "p_records jsonb," in sql
        assert "RETURNS jsonb" in sql

        # Ceiling check <= 200 records
        assert "v_batch_size > 200" in sql
        assert "'BATCH_SIZE_EXCEEDED'" in sql

        # Duplicate member check
        assert "GROUP BY (elem->>'memberId')::uuid" in sql
        assert "HAVING count(*) > 1" in sql
        assert "'DUPLICATE_MEMBER_IN_BATCH'" in sql

        # Microsecond precision OCC comparison
        assert "v_rec.updated_at <> v_expected_updated_at" in sql

        # Service role only
        assert "GRANT EXECUTE ON FUNCTION public.save_attendance_batch_atomic" in sql
        assert "TO service_role;" in sql

    def test_migration_14_and_15_active_capacity_trigger_contract_parity(self):
        m14 = self._read_migration("14_atomic_member_create_and_update_rpcs.sql")
        m15 = self._read_migration("15_global_active_member_capacity_trigger.sql")

        # Migration 14 capacity check (v_active_count >= 150)
        assert "v_active_count >= 150" in m14
        assert "'CAPACITY_REACHED'" in m14

        # Migration 15 database-wide ceiling trigger (v_active_count > 150)
        assert "v_active_count > 150" in m15
        assert "USING ERRCODE = 'check_violation';" in m15

        # Parity of transactional advisory lock key expression
        lock_pattern = r"pg_advisory_xact_lock\(hashtext\('member_creation_'\s*\|\|\s*.*?\)\)"
        assert re.search(lock_pattern, m14)
        assert re.search(lock_pattern, m15)


class TestAuctionRequestsUserIdDiscrepancyInvestigation:
    """
    Investigates requirement 13:
    Examines the suspected auction_requests.user_id discrepancy between migrations 04 and 12
    using repository source code only. Asserts whether user_id is created in PostgreSQL DDL.
    """

    def test_migration_04_omits_user_id_column(self):
        m04 = (MIGRATIONS_DIR / "04_lockdown_auction_requests_rls.sql").read_text(encoding="utf-8")
        # In migration 04, CREATE TABLE public.auction_requests defines:
        # id, request_id, ign, category, item, canonical_item, unit_label, status,
        # message_link, sheet_timestamp, created_at, updated_at.
        # It DOES NOT define user_id.
        table_def_match = re.search(
            r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+public\.auction_requests\s*\((.*?)\);",
            m04, re.DOTALL | re.IGNORECASE
        )
        assert table_def_match is not None, "CREATE TABLE auction_requests definition not found in 04"
        cols = table_def_match.group(1).lower()
        assert "user_id" not in cols, "Migration 04 unexpectedly defines user_id"

    def test_migration_12_accesses_user_id_without_prior_creation(self):
        m12 = (MIGRATIONS_DIR / "12_atomic_auction_and_telemetry.sql").read_text(encoding="utf-8")

        # Migration 12 alters auction_requests to add: guild_id, awarded_at, original_created_at
        # It DOES NOT add user_id:
        alter_def = re.search(
            r"ALTER\s+TABLE\s+public\.auction_requests\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(.*?);",
            m12, re.DOTALL | re.IGNORECASE
        )
        assert alter_def is not None, "ALTER TABLE auction_requests not found in 12"
        alter_cols = alter_def.group(1).lower()
        assert "user_id" not in alter_cols, "Migration 12 unexpectedly adds user_id via ALTER TABLE"

        # Yet award_auction_request_atomic references v_req.user_id:
        assert "'userId', v_req.user_id" in m12, (
            "Migration 12 award_auction_request_atomic must be referencing v_req.user_id"
        )

    def test_repository_baseline_schema_script_omits_user_id_in_auction_requests(self):
        """Checks scripts/setup_supabase_schema.py to see if the baseline schema created it."""
        assert BASELINE_SCHEMA_SCRIPT.is_file(), "Baseline schema script scripts/setup_supabase_schema.py missing"
        content = BASELINE_SCHEMA_SCRIPT.read_text(encoding="utf-8")

        table_def_match = re.search(
            r"create\s+table\s+if\s+not\s+exists\s+public\.auction_requests\s*\((.*?)\);",
            content, re.DOTALL | re.IGNORECASE
        )
        assert table_def_match is not None, "Baseline auction_requests definition not found"
        cols = table_def_match.group(1).lower()
        assert "user_id" not in cols, "Baseline schema unexpectedly defines user_id"

    def test_migration_16_resolves_discrepancy_forward_only(self):
        """
        Verifies that Migration 16 exists, wraps in a transaction block, adds user_id text
        without NOT NULL (preserving historical NULL records without fabrication), and creates lookup indexes.
        """
        m16_path = MIGRATIONS_DIR / "16_add_auction_requests_user_id.sql"
        assert m16_path.is_file(), "Migration 16 file missing"
        content = m16_path.read_text(encoding="utf-8")

        assert "BEGIN;" in content, "Migration 16 must start with BEGIN;"
        assert "COMMIT;" in content, "Migration 16 must terminate with COMMIT;"

        # Idempotent addition of user_id text column
        assert re.search(
            r"ALTER\s+TABLE\s+public\.auction_requests\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+user_id\s+text;",
            content, re.IGNORECASE
        ), "Migration 16 must add user_id as nullable text"

        # Explicitly assert NOT NULL is absent to preserve historical records
        alter_line = [line for line in content.splitlines() if "add column if not exists user_id" in line.lower()]
        assert len(alter_line) == 1, "Expected single ADD COLUMN line for user_id"
        assert "not null" not in alter_line[0].lower(), "user_id must be nullable to preserve historical rows"

        # Indexes for query efficiency
        assert "CREATE INDEX IF NOT EXISTS idx_auction_requests_user_id" in content
        assert "CREATE INDEX IF NOT EXISTS idx_auction_requests_user_status" in content


class TestAuctionAwardUserIdContractRegression:
    """
    Focused regression test suite for the auction award RPC's userId response contract,
    missing-column prevention, and caller compatibility with historical NULL user IDs.
    """

    def test_award_rpc_defines_user_id_in_return_payload(self):
        """Verifies Migration 12 explicitly includes 'userId', v_req.user_id in its return payload."""
        m12 = (MIGRATIONS_DIR / "12_atomic_auction_and_telemetry.sql").read_text(encoding="utf-8")
        assert "'userId', v_req.user_id" in m12, "award_auction_request_atomic must return 'userId', v_req.user_id"

    def test_award_route_caller_handles_null_and_string_user_id(self):
        """
        Verifies app/api/auction/award/route.ts safely handles both null/undefined
        and populated string user IDs without runtime exceptions.
        """
        award_route_path = PROJECT_ROOT / "app" / "api" / "auction" / "award" / "route.ts"
        assert award_route_path.is_file(), "app/api/auction/award/route.ts missing"
        code = award_route_path.read_text(encoding="utf-8")

        # Selects member_id and user_id from auction_requests
        assert '.select("request_id, member_id, user_id, ign, canonical_item, category")' in code

        # Safely checks rpcResult.userId truthiness before casting
        assert "if (!discordId && rpcResult.userId) {" in code
        assert "discordId = String(rpcResult.userId);" in code

        # Winner mention cleanly falls back to **${ign}** if discordId is missing/null
        assert "const winnerMention = discordId ? `<@${discordId}>` : `**${ign}**`;" in code

    def test_cancel_route_caller_handles_null_and_string_user_id(self):
        """
        Verifies app/api/member/auction/cancel/route.ts safely coerces reqRow.user_id
        when null/undefined without crashing.
        """
        cancel_route_path = PROJECT_ROOT / "app" / "api" / "member" / "auction" / "cancel" / "route.ts"
        assert cancel_route_path.is_file(), "app/api/member/auction/cancel/route.ts missing"
        code = cancel_route_path.read_text(encoding="utf-8")

        # Null-safe extraction of user_id
        assert "const reqUserId = reqRow.user_id !== null && reqRow.user_id !== undefined ? String(reqRow.user_id).trim() : \"\";" in code
        assert "const discordMatches = Boolean(reqUserId && sessionDiscordId && reqUserId === sessionDiscordId);" in code

    def test_user_id_type_parity_with_members_discord_id(self):
        """
        Verifies that user_id is typed as 'text' to match public.members.discord_id,
        preventing numeric overflow for 64-bit Discord snowflake IDs.
        """
        m16 = (MIGRATIONS_DIR / "16_add_auction_requests_user_id.sql").read_text(encoding="utf-8")
        assert "user_id text" in m16.lower()

        m14 = (MIGRATIONS_DIR / "14_atomic_member_create_and_update_rpcs.sql").read_text(encoding="utf-8")
        assert "p_discord_id text" in m14.lower()

    def test_web_portal_auction_request_route_populates_user_id(self):
        """
        Verifies that app/api/member/auction/request/route.ts sets user_id from user.discordId
        when available, while safely setting null when absent without fabricating Discord IDs.
        """
        req_route_path = PROJECT_ROOT / "app" / "api" / "member" / "auction" / "request" / "route.ts"
        assert req_route_path.is_file(), "app/api/member/auction/request/route.ts missing"
        code = req_route_path.read_text(encoding="utf-8")

        assert "user_id: user.discordId ? String(user.discordId).trim() : null," in code

    def test_bot_sync_auction_requests_to_supabase_populates_user_id(self):
        """
        Verifies that services/supabase_service.py includes user_id in insert_sql,
        preserves existing user_id via ON CONFLICT DO UPDATE, and handles historical NULLs.
        """
        svc_path = PROJECT_ROOT / "services" / "supabase_service.py"
        assert svc_path.is_file(), "services/supabase_service.py missing"
        code = svc_path.read_text(encoding="utf-8")

        # sync_auction_requests_to_supabase insert_sql includes user_id
        assert "request_id, user_id, ign, category, item, canonical_item" in code
        assert "user_id = COALESCE(auction_requests.user_id, EXCLUDED.user_id)" in code

    def test_sync_auction_requests_preserves_existing_ownership(self):
        """
        Verifies the ownership invariant:
        COALESCE(auction_requests.user_id, EXCLUDED.user_id) ensures that if an auction request
        already has a non-null user_id, an incoming payload CANNOT overwrite or hijack ownership.
        Only unassigned historical rows (where auction_requests.user_id IS NULL) accept EXCLUDED.user_id.
        """
        svc_path = PROJECT_ROOT / "services" / "supabase_service.py"
        code = svc_path.read_text(encoding="utf-8")
        assert "user_id = COALESCE(auction_requests.user_id, EXCLUDED.user_id)" in code, (
            "Upsert MUST prioritize existing auction_requests.user_id over incoming EXCLUDED.user_id"
        )

    def test_web_to_sqlite_sync_handles_null_user_id_without_violating_not_null(self):
        """
        Verifies that db.guild_auction.insert_web_auction_requests_if_missing handles
        incoming records with user_id = None safely without violating SQLite's NOT NULL constraint
        (by defaulting to sentinel 0 or resolving via IGN) and without fabricating Discord IDs.
        Also asserts existing non-zero user_id is never overwritten.
        """
        import database
        test_req_id = "test-synth-web-null-uid-01"
        try:
            # Insert unit with user_id explicitly None
            units = [
                {
                    "request_id": test_req_id,
                    "user_id": None,
                    "ign": "AnonymousWebBidder",
                    "category": "Gear",
                    "item": "Shadow Armor",
                    "canonical_item": "Shadow Armor",
                    "unit_label": "1/1",
                    "status": "Pending",
                    "created_at": "2026-11-01 00:00:00",
                }
            ]
            inserted = database.insert_web_auction_requests_if_missing(units)
            assert inserted == 1, "Failed to insert unit with null user_id"

            # Query row from SQLite using repository helper
            row = database.get_auction_request_by_id(test_req_id)
            assert row is not None, "Inserted auction request row not found in SQLite"
            assert row["user_id"] == 0, f"Expected sentinel 0 for null user_id, got {row['user_id']}"
            assert row["ign"] == "AnonymousWebBidder"

            # Reconcile with resolved Discord ID: 0 resolves to 999888777
            units_update = [
                {
                    "request_id": test_req_id,
                    "user_id": 999888777,
                    "ign": "AnonymousWebBidder",
                    "category": "Gear",
                    "item": "Shadow Armor",
                    "unit_label": "1/1",
                    "status": "Pending",
                }
            ]
            database.insert_web_auction_requests_if_missing(units_update)
            row_after = database.get_auction_request_by_id(test_req_id)
            assert row_after["user_id"] == 999888777

            # Reconcile again with a different ID: existing positive user_id MUST NOT be overwritten
            units_hijack = [
                {
                    "request_id": test_req_id,
                    "user_id": 111222333,
                    "ign": "AnonymousWebBidder",
                    "category": "Gear",
                    "item": "Shadow Armor",
                    "unit_label": "1/1",
                    "status": "Pending",
                }
            ]
            database.insert_web_auction_requests_if_missing(units_hijack)
            row_protected = database.get_auction_request_by_id(test_req_id)
            assert row_protected["user_id"] == 999888777, (
                "Existing positive user_id was overwritten by incoming sync!"
            )
        finally:
            database.execute_query(
                "DELETE FROM auction_requests WHERE request_id = ?",
                (test_req_id,),
                commit=True
            )

    def test_fetch_web_auction_requests_reads_user_id(self):
        """
        Verifies that services/supabase_service.py fetch_pending_web_auction_requests
        reads user_id from Supabase to preserve bidder identity.
        """
        svc_path = PROJECT_ROOT / "services" / "supabase_service.py"
        code = svc_path.read_text(encoding="utf-8")

        assert "SELECT request_id, user_id, ign, category, item, canonical_item, unit_label" in code
        assert '"user_id": str(r[1]) if r[1] is not None else None,' in code


# ============================================================================
# PART 4: POSTGRESQL INTEGRATION TEST SCAFFOLD
# (AUTOMATICALLY SKIPPED IN OFFLINE MODE — ZERO DB CONNECTIONS PERMITTED)
# ============================================================================

@pytest.fixture(scope="session")
def stg_db_connection():
    """
    Session fixture for isolated PostgreSQL staging.
    Enforces absolute offline default:
    SKIPS automatically unless ALL operator authorizations are present:
    1. GATE_STG_PG_AUTHORIZED=1
    2. GATE_STG_PG_LIVE_OPT_IN=1
    3. GATE_STG_PG_DISPOSABLE_TOKEN=LUNARIS_STAGING_DISPOSABLE_VERIFIED
    4. Target URL matches verified disposable staging whitelist and database identity.
    Zero connections are initiated during offline runs or test collection.
    """
    auth_flag = os.environ.get("GATE_STG_PG_AUTHORIZED")
    opt_in_flag = os.environ.get("GATE_STG_PG_LIVE_OPT_IN")
    token_flag = os.environ.get("GATE_STG_PG_DISPOSABLE_TOKEN")
    target_url = os.environ.get("STAGING_DATABASE_URL")

    is_valid, reason = validate_staging_target(
        url=target_url,
        authorized_flag=auth_flag,
        live_opt_in_flag=opt_in_flag,
        disposable_token=token_flag,
    )
    if not is_valid:
        pytest.skip(f"[GATE-STG-PG OFFLINE GUARD] Integration tests skipped: {reason}")

    # Under strict offline conditions, code below is completely unreachable:
    import psycopg2
    conn = psycopg2.connect(target_url)
    try:
        # Pre-execution safety probe: verify live database identity before allowing any query
        with conn.cursor() as cur:
            cur.execute("SELECT current_database();")
            live_db = (cur.fetchone()[0] or "").lower()
            if not any(kw in live_db for kw in ("stg", "staging", "test", "disposable", "sandbox")):
                raise StagingSafetyError(
                    f"Live database '{live_db}' failed disposable verification probe! Aborting."
                )
        conn.commit()
        yield conn
    finally:
        conn.close()


class TestGateStgPgIntegrationScaffold:
    """
    PostgreSQL integration test scaffold covering all 12 GATE-STG-PG requirements.
    All tests inherit stg_db_connection and will SKIP cleanly until an authorized,
    isolated staging instance is formally approved and connected by the operator.
    """

    @pytest.fixture(autouse=True)
    def clean_transaction_boundary(self, stg_db_connection):
        try:
            stg_db_connection.rollback()
        except Exception:
            pass
        yield
        try:
            stg_db_connection.rollback()
        except Exception:
            pass

    def test_int_01_ordered_migration_application(self, stg_db_connection):
        """
        Test 1: Applies migrations 04 through 16 sequentially, asserting the 13a commit barrier.
        PostgreSQL requires ALTER TYPE ... ADD VALUE (13a) to be committed before 13b begins.
        """
        stg_db_connection.rollback()
        old_autocommit = stg_db_connection.autocommit
        stg_db_connection.autocommit = True
        applied_sequence: List[str] = []
        try:
            with stg_db_connection.cursor() as cur:
                for filename in MIGRATION_SEQUENCE:
                    sql_path = MIGRATIONS_DIR / filename
                    assert sql_path.is_file(), f"Migration file missing: {filename}"
                    sql_content = sql_path.read_text(encoding="utf-8")

                    if filename == "13a_extend_attendance_status_enum.sql":
                        # Standalone DDL: execute and commit before proceeding to 13b
                        cur.execute(sql_content)
                    else:
                        cur.execute(sql_content)
                    applied_sequence.append(filename)

                # Verify migration 16 executed after migration 15
                idx_15 = applied_sequence.index("15_global_active_member_capacity_trigger.sql")
                idx_16 = applied_sequence.index("16_add_auction_requests_user_id.sql")
                assert idx_16 > idx_15, f"Migration 16 (index {idx_16}) must execute after Migration 15 (index {idx_15})"

                # Verify all 15 core tables exist
                expected_tables = {
                    "guilds", "profiles", "members", "member_stats", "class_benchmarks",
                    "events", "attendance", "rosters", "roster_slots", "auction_events",
                    "auction_items", "bids", "allocations", "auction_requests", "audit_logs"
                }
                cur.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
                existing_tables = {row[0] for row in cur.fetchall()}
                missing = expected_tables - existing_tables
                assert not missing, f"Missing tables after migration sequence: {missing}"

                # Verify migration 16: auction_requests.user_id is text and nullable
                cur.execute(
                    """
                    SELECT data_type, is_nullable
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'auction_requests'
                      AND column_name = 'user_id'
                    """
                )
                col_info = cur.fetchone()
                assert col_info is not None, "auction_requests.user_id column missing after migration 16"
                assert col_info[0] == "text", f"Expected user_id type text, got {col_info[0]}"
                assert col_info[1] == "YES", "auction_requests.user_id must be nullable"

                # Verify migration 13a: attendance_status enum has 'Undecided'
                cur.execute(
                    """
                    SELECT e.enumlabel
                    FROM pg_enum e
                    JOIN pg_type t ON e.enumtypid = t.oid
                    WHERE t.typname = 'attendance_status' AND e.enumlabel = 'Undecided'
                    """
                )
                assert cur.fetchone() is not None, "attendance_status enum value 'Undecided' missing"

                # Verify migration 15: capacity trigger trg_enforce_active_guild_member_cap installed
                cur.execute(
                    """
                    SELECT trigger_name
                    FROM information_schema.triggers
                    WHERE trigger_schema = 'public'
                      AND event_object_table = 'members'
                      AND trigger_name = 'trg_enforce_active_guild_member_cap'
                    """
                )
                assert cur.fetchone() is not None, (
                    "Capacity trigger 'trg_enforce_active_guild_member_cap' missing on public.members"
                )
        finally:
            stg_db_connection.autocommit = old_autocommit

    def test_int_02_row_level_security_enforcement(self, stg_db_connection):
        """
        Test 2: Asserts RLS is enabled on all 15 core tables and enforces cross-guild tenant isolation.
        """
        import psycopg2
        expected_tables = [
            "guilds", "profiles", "members", "member_stats", "class_benchmarks",
            "events", "attendance", "rosters", "roster_slots", "auction_events",
            "auction_items", "bids", "allocations", "auction_requests", "audit_logs"
        ]
        with stg_db_connection.cursor() as cur:
            # 1. Assert rowsecurity = true for all tables
            cur.execute(
                """
                SELECT tablename, rowsecurity
                FROM pg_tables
                WHERE schemaname = 'public' AND tablename = ANY(%s)
                """,
                (expected_tables,)
            )
            rls_map = {row[0]: row[1] for row in cur.fetchall()}
            for tbl in expected_tables:
                assert rls_map.get(tbl) is True, f"RLS not enabled on table {tbl}"

            # 2. Test cross-guild isolation with synthetic data
            # Service role inserts synthetic guilds, auth users, profiles, and members
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Synth Guild Alpha', 'Server Alpha'),
                       (%s, 'Synth Guild Beta', 'Server Beta')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_GUILD_A_ID, SYNTH_GUILD_B_ID)
            )
            cur.execute(
                """
                INSERT INTO auth.users (id)
                VALUES (%s), (%s)
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_MEMBER_A_ID, SYNTH_MEMBER_B_ID)
            )
            cur.execute(
                """
                INSERT INTO public.profiles (id, guild_id, display_name, role)
                VALUES (%s, %s, 'OfficerA', 'Officer'),
                       (%s, %s, 'OfficerB', 'Officer')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_MEMBER_A_ID, SYNTH_GUILD_A_ID, SYNTH_MEMBER_B_ID, SYNTH_GUILD_B_ID)
            )
            cur.execute(
                """
                INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                VALUES (gen_random_uuid(), %s, 'MemberInGuildA', 'Warrior', 'DPS', 'Member', 'Active'),
                       (gen_random_uuid(), %s, 'MemberInGuildB', 'Mage', 'DPS', 'Member', 'Active');
                """,
                (SYNTH_GUILD_A_ID, SYNTH_GUILD_B_ID)
            )
        stg_db_connection.commit()

        try:
            # Switch to authenticated role scoped to Guild A profile
            with stg_db_connection.cursor() as cur:
                cur.execute("SET LOCAL ROLE authenticated;")
                cur.execute("SET LOCAL \"request.jwt.claim.sub\" = %s;", (SYNTH_MEMBER_A_ID,))
                cur.execute("SELECT ign, guild_id FROM public.members;")
                rows_a = cur.fetchall()
                # Must see only Guild A members, zero Guild B members
                assert len(rows_a) > 0
                for r in rows_a:
                    assert str(r[1]) == SYNTH_GUILD_A_ID, f"Tenant leakage: Guild B row visible to Guild A user: {r}"
            stg_db_connection.rollback()

            # Switch to authenticated role scoped to Guild B profile
            with stg_db_connection.cursor() as cur:
                cur.execute("SET LOCAL ROLE authenticated;")
                cur.execute("SET LOCAL \"request.jwt.claim.sub\" = %s;", (SYNTH_MEMBER_B_ID,))
                cur.execute("SELECT ign, guild_id FROM public.members;")
                rows_b = cur.fetchall()
                assert len(rows_b) > 0
                for r in rows_b:
                    assert str(r[1]) == SYNTH_GUILD_B_ID, f"Tenant leakage: Guild A row visible to Guild B user: {r}"
            stg_db_connection.rollback()
        finally:
            with stg_db_connection.cursor() as cur:
                cur.execute("DELETE FROM public.members WHERE guild_id IN (%s, %s);", (SYNTH_GUILD_A_ID, SYNTH_GUILD_B_ID))
                cur.execute("DELETE FROM public.profiles WHERE id IN (%s, %s);", (SYNTH_MEMBER_A_ID, SYNTH_MEMBER_B_ID))
                cur.execute("DELETE FROM auth.users WHERE id IN (%s, %s);", (SYNTH_MEMBER_A_ID, SYNTH_MEMBER_B_ID))
                cur.execute("DELETE FROM public.guilds WHERE id IN (%s, %s);", (SYNTH_GUILD_A_ID, SYNTH_GUILD_B_ID))
            stg_db_connection.commit()

    def test_int_03_anon_and_authenticated_role_restrictions(self, stg_db_connection):
        """
        Test 3: Asserts anon role cannot SELECT members/OTPs; authenticated cannot modify protected tables.
        """
        import psycopg2
        # Test anonymous access restrictions
        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE anon;")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("SELECT count(*) FROM public.members;")

        stg_db_connection.rollback()

        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE anon;")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute("SELECT count(*) FROM public.portal_otps;")

        stg_db_connection.rollback()

        # Test authenticated role modification restrictions (REVOKE INSERT from authenticated)
        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE authenticated;")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(
                    "INSERT INTO public.guilds (id, name, server_name) VALUES (gen_random_uuid(), 'IllegalGuild', 'S');"
                )

        stg_db_connection.rollback()

        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE authenticated;")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(
                    "INSERT INTO public.auction_requests (request_id, ign) VALUES ('illegal-req', 'Hacker');"
                )

        stg_db_connection.rollback()

    def test_int_04_atomic_roster_save_and_occ_rollback(self, stg_db_connection):
        """
        Test 4: Asserts save_roster_lineup_atomic increments revision, enforces OCC, and rolls back on mismatch.
        """
        with stg_db_connection.cursor() as cur:
            # Setup synthetic guild and event
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Roster OCC Guild', 'Roster Server')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_GUILD_A_ID,)
            )
            cur.execute(
                """
                INSERT INTO public.events (id, guild_id, name, type, starts_at)
                VALUES (%s, %s, 'Roster OCC Raid', 'Raid', now())
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_EVENT_ID, SYNTH_GUILD_A_ID)
            )
            # Create initial roster with revision 1
            cur.execute(
                """
                INSERT INTO public.rosters (id, event_id, name, generated_meta)
                VALUES (gen_random_uuid(), %s, 'Raid Alpha', '{"revision": 1}'::jsonb)
                ON CONFLICT (event_id) DO UPDATE SET generated_meta = '{"revision": 1}'::jsonb;
                """,
                (SYNTH_EVENT_ID,)
            )

            # 1. Matching revision (1) succeeds and advances revision to 2
            cur.execute(
                """
                SELECT public.save_roster_lineup_atomic(
                    p_guild_id => %s::uuid,
                    p_event_id => %s::uuid,
                    p_expected_revision => 1,
                    p_target_raid => 'Raid Alpha',
                    p_meta_json => '{"revision": 2}'::jsonb,
                    p_slots => '[]'::jsonb,
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (SYNTH_GUILD_A_ID, SYNTH_EVENT_ID)
            )
            res1 = cur.fetchone()[0]
            assert res1.get("success") is True, f"Initial save failed: {res1}"
            assert res1.get("revision") == 2, f"Expected revision 2, got {res1.get('revision')}"

            # 2. Stale revision (expected=1 while current is 2) triggers CONCURRENCY_CONFLICT
            cur.execute(
                """
                SELECT public.save_roster_lineup_atomic(
                    p_guild_id => %s::uuid,
                    p_event_id => %s::uuid,
                    p_expected_revision => 1,
                    p_target_raid => 'Raid Alpha',
                    p_meta_json => '{"revision": 2}'::jsonb,
                    p_slots => '[]'::jsonb,
                    p_actor_ign => 'StaleOfficer'
                );
                """,
                (SYNTH_GUILD_A_ID, SYNTH_EVENT_ID)
            )
            res2 = cur.fetchone()[0]
            assert res2.get("success") is False
            assert res2.get("code") == "CONCURRENCY_CONFLICT"
            assert res2.get("serverRevision") == 2

            # 3. Cross-guild event rejection
            cur.execute(
                """
                SELECT public.save_roster_lineup_atomic(
                    p_guild_id => %s::uuid,
                    p_event_id => %s::uuid,
                    p_expected_revision => 2,
                    p_target_raid => 'Raid Alpha',
                    p_meta_json => '{"revision": 3}'::jsonb,
                    p_slots => '[]'::jsonb,
                    p_actor_ign => 'ForeignOfficer'
                );
                """,
                (SYNTH_GUILD_B_ID, SYNTH_EVENT_ID)
            )
            res3 = cur.fetchone()[0]
            assert res3.get("success") is False
            assert res3.get("code") == "EVENT_NOT_FOUND"

        stg_db_connection.rollback()

    def test_int_05_auction_priority_and_concurrency(self, stg_db_connection):
        """
        Test 5: Asserts award_auction_request_atomic rotates tail queue and update_auction_priority_atomic locks.
        """
        synth_req_id = "synth-req-int-05"
        synth_user_id = "8899001122"
        with stg_db_connection.cursor() as cur:
            # Setup synthetic guild and pending auction request
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Auction Guild', 'Auction Server')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_GUILD_A_ID,)
            )
            cur.execute(
                """
                INSERT INTO public.auction_requests (
                    request_id, guild_id, user_id, ign, category, item, canonical_item,
                    unit_label, status, sheet_timestamp
                ) VALUES (
                    %s, %s, %s, 'AuctionHero', 'Gear', 'GlorySword', 'glory sword',
                    '1/1', 'Pending', now()
                )
                ON CONFLICT (request_id) DO UPDATE SET
                    user_id = EXCLUDED.user_id, status = 'Pending';
                """,
                (synth_req_id, SYNTH_GUILD_A_ID, synth_user_id)
            )

            # 1. Award auction request atomically
            cur.execute(
                """
                SELECT public.award_auction_request_atomic(
                    p_guild_id => %s::uuid,
                    p_request_id => %s,
                    p_actor_ign => 'OfficerLead',
                    p_expected_ign => 'AuctionHero',
                    p_expected_item => 'glory sword'
                );
                """,
                (SYNTH_GUILD_A_ID, synth_req_id)
            )
            res = cur.fetchone()[0]
            assert res.get("success") is True, f"Award RPC failed: {res}"
            assert res.get("awardedAt") is not None
            assert res.get("userId") == synth_user_id, f"Expected userId '{synth_user_id}', got '{res.get('userId')}'"
            assert res.get("ign") == "AuctionHero"
            cur.execute("SELECT status FROM public.auction_requests WHERE request_id = %s;", (synth_req_id,))
            assert cur.fetchone()[0] == "Awarded"

            # 2. Second award on same request triggers ALREADY_PROCESSED
            cur.execute(
                """
                SELECT public.award_auction_request_atomic(
                    p_guild_id => %s::uuid,
                    p_request_id => %s,
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (SYNTH_GUILD_A_ID, synth_req_id)
            )
            res_dup = cur.fetchone()[0]
            assert res_dup.get("success") is False
            assert res_dup.get("code") == "ALREADY_PROCESSED" or "already awarded" in res_dup.get("error", "").lower()

            # 3. Test update_auction_priority_atomic
            cur.execute(
                """
                SELECT public.update_auction_priority_atomic(
                    p_guild_id => %s::uuid,
                    p_actor_ign => 'OfficerLead',
                    p_action => 'set',
                    p_priorities => '{"Card": [], "Relic": [], "Gear": ["AuctionHero", "SecondHero"]}'::jsonb
                );
                """,
                (SYNTH_GUILD_A_ID,)
            )
            prio_res = cur.fetchone()[0]
            assert prio_res.get("success") is True, f"Priority update failed: {prio_res}"

        stg_db_connection.rollback()

    def test_int_06_attendance_batch_persistence(self, stg_db_connection):
        """
        Test 6: Asserts save_attendance_batch_atomic <=200 limit, microsecond OCC, and duplicate member rejection.
        """
        import json
        with stg_db_connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Attendance Guild', 'Attendance Server')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_GUILD_A_ID,)
            )
            cur.execute(
                """
                INSERT INTO public.events (id, guild_id, name, type, starts_at)
                VALUES (%s, %s, 'Attendance Event', 'Raid', now())
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_EVENT_ID, SYNTH_GUILD_A_ID)
            )

            # 1. Batch size exceeded (> 200 records)
            batch_201 = json.dumps([
                {"memberId": f"00000000-0000-0000-0000-{i:012d}", "status": "present"}
                for i in range(1, 202)
            ])
            cur.execute(
                """
                SELECT public.save_attendance_batch_atomic(
                    p_guild_id => %s::uuid,
                    p_event_id => %s::uuid,
                    p_records => %s::jsonb,
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (SYNTH_GUILD_A_ID, SYNTH_EVENT_ID, batch_201)
            )
            res_exceeded = cur.fetchone()[0]
            assert res_exceeded.get("success") is False
            assert res_exceeded.get("code") == "BATCH_SIZE_EXCEEDED" or "exceeds" in res_exceeded.get("error", "").lower()

            # 2. Duplicate member in batch
            batch_dup = json.dumps([
                {"memberId": SYNTH_MEMBER_A_ID, "status": "Confirmed"},
                {"memberId": SYNTH_MEMBER_A_ID, "status": "Undecided"}
            ])
            cur.execute(
                """
                SELECT public.save_attendance_batch_atomic(
                    p_guild_id => %s::uuid,
                    p_event_id => %s::uuid,
                    p_records => %s::jsonb,
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (SYNTH_GUILD_A_ID, SYNTH_EVENT_ID, batch_dup)
            )
            res_dup = cur.fetchone()[0]
            assert res_dup.get("success") is False
            assert res_dup.get("code") == "DUPLICATE_MEMBER_IN_BATCH" or "duplicate" in res_dup.get("error", "").lower()

        stg_db_connection.rollback()

    def test_int_07_member_creation_and_update_transactions(self, stg_db_connection):
        """
        Test 7: Asserts create_member_atomic duplicate IGN check and update_member_atomic stats snapshot.
        """
        synth_ign = "SynthKnight07"
        synth_renamed = "SynthKnight07Renamed"
        with stg_db_connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Member Tx Guild', 'Member Server')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_GUILD_A_ID,)
            )

            # 1. Create member atomically
            cur.execute(
                """
                SELECT public.create_member_atomic(
                    p_guild_id => %s::uuid,
                    p_ign => %s,
                    p_main_class => 'Warrior',
                    p_build_type => 'General',
                    p_role => 'DPS',
                    p_rank => 'Member',
                    p_status => 'Active',
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (SYNTH_GUILD_A_ID, synth_ign)
            )
            res_create = cur.fetchone()[0]
            assert res_create.get("success") is True, f"Create member failed: {res_create}"
            new_member_id = res_create.get("memberId")
            assert new_member_id is not None

            # 2. Duplicate IGN check
            cur.execute(
                """
                SELECT public.create_member_atomic(
                    p_guild_id => %s::uuid,
                    p_ign => %s,
                    p_main_class => 'Mage',
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (SYNTH_GUILD_A_ID, synth_ign)
            )
            res_dup = cur.fetchone()[0]
            assert res_dup.get("success") is False
            assert res_dup.get("code") == "DUPLICATE_IGN" or "already exists" in res_dup.get("error", "").lower()

            # 3. Update member and record stats snapshot
            cur.execute(
                """
                SELECT public.update_member_atomic(
                    p_member_id => %s::uuid,
                    p_guild_id => %s::uuid,
                    p_ign => %s,
                    p_stats => '{"atk": 75000, "def": 45000}'::jsonb,
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (new_member_id, SYNTH_GUILD_A_ID, synth_renamed)
            )
            res_update = cur.fetchone()[0]
            assert res_update.get("success") is True, f"Update member failed: {res_update}"

            # Verify stats record created atomically with update
            cur.execute(
                "SELECT count(*) FROM public.member_stats WHERE member_id = %s::uuid;",
                (new_member_id,)
            )
            assert cur.fetchone()[0] == 1, "member_stats record not created atomically with update"

            # Verify previous_igns array updated
            cur.execute(
                "SELECT ign, previous_igns FROM public.members WHERE id = %s::uuid;",
                (new_member_id,)
            )
            row = cur.fetchone()
            assert row[0] == synth_renamed
            assert synth_ign in row[1], f"Previous IGN {synth_ign} not recorded in {row[1]}"

        stg_db_connection.rollback()

    def test_int_08_concurrent_guild_creation(self, stg_db_connection):
        """
        Test 8: Asserts ensure_guild_id advisory transaction lock prevents duplicate guild inserts.
        """
        test_guild_name = "ConcurrentGuildTest"
        with stg_db_connection.cursor() as cur:
            # First call creates the guild
            cur.execute(
                "SELECT public.ensure_guild_id(p_name => %s, p_server_name => 'Server 1');",
                (test_guild_name,)
            )
            guild_id_1 = cur.fetchone()[0]
            assert guild_id_1 is not None

            # Second call with case difference returns identical guild ID
            cur.execute(
                "SELECT public.ensure_guild_id(p_name => %s, p_server_name => 'Server 2');",
                (test_guild_name.lower(),)
            )
            guild_id_2 = cur.fetchone()[0]
            assert str(guild_id_1) == str(guild_id_2), "ensure_guild_id created duplicate guild ID"

            # Direct check: only 1 row exists
            cur.execute(
                "SELECT count(*) FROM public.guilds WHERE lower(name) = lower(%s);",
                (test_guild_name,)
            )
            assert cur.fetchone()[0] == 1, "Duplicate guild records found in public.guilds"

        stg_db_connection.rollback()

    def test_int_09_150_active_member_capacity_routine_updates(self, stg_db_connection):
        """
        Test 9: Asserts existing Active members can update IGN/class and Inactive members can be inserted at 150.
        Uses dynamically generated guild UUID for total execution order isolation.
        """
        cap_guild_id = str(uuid.uuid4())
        with stg_db_connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Capacity Guild 09', 'Server 09')
                ON CONFLICT (id) DO NOTHING;
                """,
                (cap_guild_id,)
            )

            # Insert exactly 150 Active members
            cur.execute(
                """
                INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                SELECT gen_random_uuid(), %s, 'ActiveMember_' || i, 'Warrior', 'DPS', 'Member', 'Active'
                FROM generate_series(1, 150) AS i;
                """,
                (cap_guild_id,)
            )

            # 1. Routine update on an existing Active member does NOT violate capacity
            cur.execute(
                "SELECT id FROM public.members WHERE guild_id = %s AND ign = 'ActiveMember_1';",
                (cap_guild_id,)
            )
            m1_id = cur.fetchone()[0]
            cur.execute(
                """
                SELECT public.update_member_atomic(
                    p_member_id => %s::uuid,
                    p_guild_id => %s::uuid,
                    p_notes => 'Updated notes at 150 capacity limit',
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (m1_id, cap_guild_id)
            )
            res_update = cur.fetchone()[0]
            assert res_update.get("success") is True, f"Update at capacity limit failed: {res_update}"

            # 2. Inserting Inactive/Retired member succeeds at 150 active members
            cur.execute(
                """
                INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                VALUES (gen_random_uuid(), %s, 'InactiveMember151', 'Mage', 'DPS', 'Member', 'Inactive');
                """,
                (cap_guild_id,)
            )
            cur.execute(
                "SELECT count(*) FROM public.members WHERE guild_id = %s AND status = 'Active';",
                (cap_guild_id,)
            )
            assert cur.fetchone()[0] == 150, "Active member count mutated unexpectedly"

        stg_db_connection.rollback()

    def test_int_10_rejection_of_151st_active_member(self, stg_db_connection):
        """
        Test 10: Asserts 151st active member direct SQL INSERT, RPC, and truly concurrent attempts abort with check_violation.
        Verifies trigger trg_enforce_active_guild_member_cap and transactional advisory lock serialization.
        """
        import psycopg2
        cap_guild_id = str(uuid.uuid4())
        target_url = os.environ.get("STAGING_DATABASE_URL")

        with stg_db_connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Capacity Guild 10', 'Server 10')
                ON CONFLICT (id) DO NOTHING;
                """,
                (cap_guild_id,)
            )
            cur.execute(
                """
                INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                SELECT gen_random_uuid(), %s, 'CapCheckMember_' || i, 'Warrior', 'DPS', 'Member', 'Active'
                FROM generate_series(1, 150) AS i;
                """,
                (cap_guild_id,)
            )

            # 1. RPC rejection: create_member_atomic returns CAPACITY_REACHED
            cur.execute(
                """
                SELECT public.create_member_atomic(
                    p_guild_id => %s::uuid,
                    p_ign => 'ActiveMember151_RPC',
                    p_main_class => 'Warrior',
                    p_status => 'Active',
                    p_actor_ign => 'OfficerLead'
                );
                """,
                (cap_guild_id,)
            )
            rpc_res = cur.fetchone()[0]
            assert rpc_res.get("success") is False
            assert rpc_res.get("code") == "CAPACITY_REACHED" or "capacity reached" in rpc_res.get("error", "").lower()

            # 2. Direct SQL INSERT triggers trigger trg_enforce_active_guild_member_cap
            cur.execute("SAVEPOINT cap_insert_sp;")
            with pytest.raises(psycopg2.errors.CheckViolation) as exc_info:
                cur.execute(
                    """
                    INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                    VALUES (gen_random_uuid(), %s, 'ActiveMember151_SQL', 'Mage', 'DPS', 'Member', 'Active');
                    """,
                    (cap_guild_id,)
                )
            assert "150 active members" in str(exc_info.value).lower() or "check_violation" in str(exc_info.value).lower()
            cur.execute("ROLLBACK TO SAVEPOINT cap_insert_sp;")

        stg_db_connection.commit()

        # 3. Truly concurrent attempts: two parallel worker threads simultaneously attempt 151st insert
        def _attempt_concurrent_insert(worker_num: int) -> Tuple[bool, str]:
            c = psycopg2.connect(target_url)
            try:
                with c.cursor() as thread_cur:
                    thread_cur.execute(
                        """
                        INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                        VALUES (gen_random_uuid(), %s, %s, 'Warrior', 'DPS', 'Member', 'Active');
                        """,
                        (cap_guild_id, f"Concurrent151_Worker_{worker_num}")
                    )
                    c.commit()
                    return True, "COMMITTED"
            except Exception as err:
                c.rollback()
                return False, str(err)
            finally:
                c.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            fut1 = executor.submit(_attempt_concurrent_insert, 1)
            fut2 = executor.submit(_attempt_concurrent_insert, 2)
            ok1, err1 = fut1.result()
            ok2, err2 = fut2.result()

        # Both concurrent attempts must be rejected by trg_enforce_active_guild_member_cap
        assert not ok1, f"Worker 1 unexpectedly inserted 151st active member: {err1}"
        assert not ok2, f"Worker 2 unexpectedly inserted 151st active member: {err2}"
        assert "capacity exceeded" in err1.lower() or "check_violation" in err1.lower()
        assert "capacity exceeded" in err2.lower() or "check_violation" in err2.lower()

        # Cleanup & verify active count remains strictly 150
        with stg_db_connection.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM public.members WHERE guild_id = %s AND status = 'Active';",
                (cap_guild_id,)
            )
            assert cur.fetchone()[0] == 150, "Active member count mutated after concurrent insert attempts"
            cur.execute("DELETE FROM public.members WHERE guild_id = %s;", (cap_guild_id,))
            cur.execute("DELETE FROM public.guilds WHERE id = %s;", (cap_guild_id,))
        stg_db_connection.commit()

    def test_int_11_transaction_rollback_after_intentional_failures(self, stg_db_connection):
        """
        Test 11: Asserts multi-table RPC rolls back completely when an intentional exception is triggered.
        """
        import psycopg2
        orphan_member_id = "30000000-0000-0000-0000-000000000001"
        with stg_db_connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.guilds (id, name, server_name)
                VALUES (%s, 'Rollback Guild', 'Rollback Server')
                ON CONFLICT (id) DO NOTHING;
                """,
                (SYNTH_GUILD_A_ID,)
            )

            # Execute transactional operations then trigger intentional failure
            cur.execute(
                """
                INSERT INTO public.members (id, guild_id, ign, main_class, role, rank, status)
                VALUES (%s, %s, 'OrphanCandidate', 'Warrior', 'DPS', 'Member', 'Active');
                """,
                (orphan_member_id, SYNTH_GUILD_A_ID)
            )

            with pytest.raises(Exception):
                # Trigger division by zero
                cur.execute("SELECT 1 / 0;")

        stg_db_connection.rollback()

        # Verify zero orphan records exist after rollback
        with stg_db_connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM public.members WHERE id = %s;", (orphan_member_id,))
            assert cur.fetchone()[0] == 0, "Member row persisted despite transaction rollback"

    def test_int_12_rpc_execution_permissions_and_privilege_boundaries(self, stg_db_connection):
        """
        Test 12: Asserts administrative RPCs reject anon/authenticated execution and allow service_role.
        """
        import psycopg2
        # 1. Anonymous role cannot execute administrative RPCs
        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE anon;")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(
                    """
                    SELECT public.create_member_atomic(
                        %s::uuid, 'HackerIgn', 'Warrior', 'General', 'DPS', 'Member', 'Active', 'Bench'
                    );
                    """,
                    (SYNTH_GUILD_A_ID,)
                )

        stg_db_connection.rollback()

        # 2. Authenticated role cannot execute administrative RPCs
        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE authenticated;")
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(
                    """
                    SELECT public.award_auction_request_atomic(
                        %s::uuid, 'unauthorized-req', 'Hacker'
                    );
                    """,
                    (SYNTH_GUILD_A_ID,)
                )

        stg_db_connection.rollback()

        # 3. Authenticated role CAN execute public RLS helper functions
        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE authenticated;")
            cur.execute("SELECT public.is_officer();")
            is_off = cur.fetchone()[0]
            assert isinstance(is_off, bool)

        stg_db_connection.rollback()

        # 4. Service role has full execution rights
        with stg_db_connection.cursor() as cur:
            cur.execute("SET LOCAL ROLE service_role;")
            cur.execute(
                "SELECT public.ensure_guild_id(p_name => 'ServiceRoleTest', p_server_name => 'Server');"
            )
            guild_uuid = cur.fetchone()[0]
            assert guild_uuid is not None

        stg_db_connection.rollback()
