"""
Regression tests for TASK-P0-04 — Step 4A:
Database Authentication Schema & Atomic OTP RPCs (B02-F05, B02-F09, B01-F07).

NOTE ON VERIFICATION BOUNDARY:
- No local PostgreSQL server is running on this workstation, and Phase 4 rules
  prohibit connecting to production Supabase.
- These executable unit/contract tests verify:
  1. Complete DDL & SECURITY DEFINER RPC provisioning synchronization across
     Migration 05, setup_supabase_schema.py, and create_portal_otps_table.py.
  2. PooledConnectionWrapper commit/rollback correctness, SHA-256 secret hashing,
     prior-OTP supersession SQL, parameterized intervals,UndefinedColumn fallback
     isolation, and secret log redaction in services/supabase_service.py.
- Live PostgreSQL catalog inspection and multi-connection FOR UPDATE / EvalPlanQual
  concurrency tests require an isolated PostgreSQL instance before production rollout.
"""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path
from unittest.mock import patch

import pytest

import scripts.create_portal_otps_table as create_portal_otps_mod
import scripts.setup_supabase_schema as setup_schema_mod
import services.supabase_service as sb_service

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_05_PATH = REPO_ROOT / "scripts" / "migrations" / "05_auth_schema_and_atomic_otp_rpcs.sql"


class FakePool:
    def __init__(self) -> None:
        self.returned = []

    def putconn(self, conn) -> None:
        self.returned.append(conn)


class FakeCursor:
    def __init__(self, raw_conn: "FakeRawConnection") -> None:
        self.raw_conn = raw_conn
        self.closed = False
        self._next_row = None

    def execute(self, sql: str, params=None) -> None:
        self.raw_conn.executed.append((sql, params))
        if self.raw_conn.execute_hook is not None:
            self._next_row = self.raw_conn.execute_hook(sql, params, self.raw_conn)

    def fetchone(self):
        return self._next_row

    def close(self) -> None:
        self.closed = True


class FakeRawConnection:
    """Simulates a real psycopg2 connection wrapped inside PooledConnectionWrapper."""

    def __init__(self, execute_hook=None) -> None:
        self.closed = False
        self.autocommit = False
        self.commits = 0
        self.rollbacks = 0
        self.executed: list[tuple[str, object]] = []
        self.committed_snapshots: list[list[tuple[str, object]]] = []
        self.execute_hook = execute_hook

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1
        self.committed_snapshots.append(list(self.executed))

    def rollback(self) -> None:
        self.rollbacks += 1


# ---------------------------------------------------------------------------
# 1. Schema & SECURITY DEFINER RPC Provisioning Contract Tests (B02-F05)
# ---------------------------------------------------------------------------


def test_migration_05_and_provisioning_scripts_are_synchronized() -> None:
    mig_sql = MIGRATION_05_PATH.read_text(encoding="utf-8")
    assert mig_sql.strip().startswith("--")
    assert "BEGIN;" in mig_sql
    assert "COMMIT;" in mig_sql

    stripped_expected = "\n".join(
        line
        for line in mig_sql.splitlines()
        if line.strip().upper() not in ("BEGIN;", "COMMIT;")
    )
    assert create_portal_otps_mod.PORTAL_AUTH_SQL == stripped_expected
    assert stripped_expected in setup_schema_mod.SCHEMA_SQL


def test_web_accounts_and_portal_otps_schema_and_rls_hardening() -> None:
    mig_sql = MIGRATION_05_PATH.read_text(encoding="utf-8")

    # Canonical tables and required security columns
    assert "CREATE TABLE IF NOT EXISTS public.web_accounts" in mig_sql
    for col in (
        "username text NOT NULL UNIQUE",
        "password_hash text",
        "discord_id text UNIQUE",
        "previous_igns text[]",
        "role text NOT NULL DEFAULT 'member'",
        "session_version integer NOT NULL DEFAULT 1",
        "revoked_jtis text[] NOT NULL DEFAULT '{}'",
    ):
        assert col in mig_sql

    assert "CREATE TABLE IF NOT EXISTS public.portal_otps" in mig_sql
    for col in (
        "code text NOT NULL DEFAULT '[HASHED]'",
        "token text NOT NULL DEFAULT '[HASHED]'",
        "code_hash text",
        "token_hash text",
        "attempt_count integer NOT NULL DEFAULT 0",
        "max_attempts integer NOT NULL DEFAULT 5",
        "used_at timestamptz",
    ):
        assert col in mig_sql

    # Active-credential uniqueness & trigger defense-in-depth (B02-F09)
    assert "uidx_portal_otps_active_discord_id" in mig_sql
    assert "uidx_portal_otps_active_code_hash" in mig_sql
    assert "uidx_portal_otps_active_token_hash" in mig_sql
    assert "CREATE TRIGGER trg_portal_otps_before_insert" in mig_sql

    # Table-level RLS + privilege lockdown
    assert "ALTER TABLE public.web_accounts ENABLE ROW LEVEL SECURITY;" in mig_sql
    assert "REVOKE ALL ON public.web_accounts FROM PUBLIC, anon, authenticated;" in mig_sql
    assert "GRANT ALL ON public.web_accounts TO service_role;" in mig_sql
    assert "ALTER TABLE public.portal_otps ENABLE ROW LEVEL SECURITY;" in mig_sql
    assert "REVOKE ALL ON public.portal_otps FROM PUBLIC, anon, authenticated;" in mig_sql
    assert "GRANT ALL ON public.portal_otps TO service_role;" in mig_sql


def test_all_security_definer_rpcs_enforce_search_path_and_service_role_grants() -> None:
    mig_sql = MIGRATION_05_PATH.read_text(encoding="utf-8")

    expected_functions = [
        ("public.portal_otps_before_insert_fn", "()"),
        ("public.get_portal_member", "(text, text)"),
        ("public.verify_portal_otp", "(text, boolean, text, text)"),
        ("public.verify_portal_token", "(text, boolean)"),
        ("public.consume_portal_otp", "(uuid)"),
        (
            "public.redeem_portal_otp_for_account",
            "(uuid, text, text, text, text, text, text, boolean)",
        ),
        ("public.revoke_portal_session", "(text, text, text, bigint)"),
        ("public.revoke_all_portal_sessions", "(text, text, integer)"),
        (
            "public.check_and_increment_auth_rate_limit",
            "(text, text, integer, integer, integer, integer)",
        ),
    ]

    for fn_name, arg_sig in expected_functions:
        assert f"CREATE OR REPLACE FUNCTION {fn_name}" in mig_sql
        assert (
            f"REVOKE ALL ON FUNCTION {fn_name}{arg_sig}" in mig_sql
        ), f"Missing REVOKE ALL for {fn_name}{arg_sig}"
        assert (
            f"GRANT EXECUTE ON FUNCTION {fn_name}{arg_sig}" in mig_sql
        ), f"Missing service_role GRANT for {fn_name}{arg_sig}"

    # Every SECURITY DEFINER occurrence must pair with SET search_path = public, pg_temp
    sec_def_blocks = re.findall(
        r"SECURITY DEFINER\s+SET search_path = public, pg_temp",
        mig_sql,
    )
    assert len(sec_def_blocks) == len(expected_functions)

    # Ensure zero unqualified pgcrypto digest/gen_random_bytes calls that break under strict search_path
    assert "gen_random_bytes(" not in mig_sql
    assert "pg_catalog.sha256(" in mig_sql


def test_create_portal_otps_migration_commits_on_pooled_connection() -> None:
    raw_conn = FakeRawConnection()
    pool_ref = FakePool()
    wrapped = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)

    with patch.object(create_portal_otps_mod, "get_pg_connection", return_value=wrapped):
        create_portal_otps_mod.run_migration(dry_run=False)

    assert raw_conn.commits == 1
    assert len(raw_conn.committed_snapshots) == 1
    assert len(pool_ref.returned) == 1


# ---------------------------------------------------------------------------
# 2. Python Auth Service Hardening & Transaction Safety Tests (B02-F09)
# ---------------------------------------------------------------------------


def test_create_portal_otp_entry_hashes_secrets_supersedes_prior_and_commits() -> None:
    raw_conn = FakeRawConnection()
    pool_ref = FakePool()
    wrapped = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)

    pin = "482910"
    magic_token = "tok_secret_urlsafe_value_1234567890"
    expected_code_hash = hashlib.sha256(pin.encode("utf-8")).hexdigest()
    expected_token_hash = hashlib.sha256(magic_token.encode("utf-8")).hexdigest()

    with patch.object(sb_service, "get_pg_connection", return_value=wrapped):
        ok = sb_service.create_portal_otp_entry(
            discord_id="123456789012345678",
            ign="TestKnight",
            code=pin,
            token=magic_token,
            duration_minutes=15,
            max_attempts=5,
        )

    assert ok is True
    # Must commit BEFORE PooledConnectionWrapper.close() runs its safety rollback
    assert raw_conn.commits == 1
    assert len(pool_ref.returned) == 1

    committed = raw_conn.committed_snapshots[0]
    sql_blob = "\n".join(sql for sql, _ in committed)
    assert "UPDATE public.portal_otps" in sql_blob
    assert "INSERT INTO public.portal_otps" in sql_blob
    assert "make_interval(mins => %s)" in sql_blob
    assert "interval '%s minutes'" not in sql_blob

    insert_calls = [(s, p) for s, p in committed if "INSERT INTO public.portal_otps" in s]
    assert len(insert_calls) == 1
    insert_sql, insert_params = insert_calls[0]
    assert "'[HASHED]'" in insert_sql
    assert insert_params == (
        "123456789012345678",
        "TestKnight",
        expected_code_hash,
        expected_token_hash,
        5,
        15,
    )
    # Raw secrets must never be passed as SQL parameters in hashed mode
    assert pin not in insert_params
    assert magic_token not in insert_params


@pytest.mark.parametrize(
    "bad_code,bad_token,bad_ttl,bad_attempts",
    [
        ("12345", "valid_token_length_123456", 15, 5),     # 5 digits
        ("1234567", "valid_token_length_123456", 15, 5),   # 7 digits
        ("12ab56", "valid_token_length_123456", 15, 5),    # non-numeric
        ("123456", "short_tok", 15, 5),                    # token < 16 chars
        ("123456", "valid_token_length_123456", 0, 5),     # TTL <= 0
        ("123456", "valid_token_length_123456", 120, 5),   # TTL > 60
        ("123456", "valid_token_length_123456", 15, 0),    # attempts < 1
        ("123456", "valid_token_length_123456", 15, 25),   # attempts > 10
    ],
)
def test_create_portal_otp_entry_rejects_malformed_inputs_without_db_call(
    bad_code: str,
    bad_token: str,
    bad_ttl: int,
    bad_attempts: int,
) -> None:
    with patch.object(sb_service, "get_pg_connection") as mock_conn:
        ok = sb_service.create_portal_otp_entry(
            discord_id="123456789012345678",
            ign="TestKnight",
            code=bad_code,
            token=bad_token,
            duration_minutes=bad_ttl,
            max_attempts=bad_attempts,
        )
    assert ok is False
    mock_conn.assert_not_called()


def test_create_portal_otp_entry_rolls_back_and_redacts_secrets_on_db_collision(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pin = "908172"
    magic_token = "super_secret_magic_token_value_998877"

    class UniqueCollisionError(Exception):
        pgcode = "23505"

    def fail_on_insert(sql: str, params, conn: FakeRawConnection):
        if "INSERT INTO public.portal_otps" in sql:
            raise UniqueCollisionError(
                f"duplicate key value violates uidx_portal_otps_active_code_hash (pin={pin}, tok={magic_token})"
            )
        return None

    raw_conn = FakeRawConnection(execute_hook=fail_on_insert)
    pool_ref = FakePool()
    wrapped = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)

    with caplog.at_level(logging.WARNING), patch.object(
        sb_service, "get_pg_connection", return_value=wrapped
    ):
        ok = sb_service.create_portal_otp_entry(
            discord_id="123456789012345678",
            ign="CollisionUser",
            code=pin,
            token=magic_token,
        )

    assert ok is False
    assert raw_conn.commits == 0
    assert raw_conn.rollbacks >= 1
    # Must NOT fall back to plaintext insert on 23505 unique collision
    insert_attempts = [s for s, _ in raw_conn.executed if "INSERT INTO public.portal_otps" in s]
    assert len(insert_attempts) == 1

    log_text = caplog.text
    assert pin not in log_text
    assert magic_token not in log_text
    assert "[REDACTED]" in log_text


def test_verify_and_consume_helpers_commit_durably_through_pooled_wrapper() -> None:
    def hook(sql: str, params, conn: FakeRawConnection):
        if "verify_portal_otp" in sql:
            code, consume, discord_id, ign = params
            if code == "654321":
                return (
                    "11111111-2222-3333-4444-555555555555",
                    discord_id or "999888777",
                    ign or "PaladinOne",
                    "2026-10-29T05:00:00Z",
                    bool(consume),
                    0,
                )
            return None
        if "consume_portal_otp" in sql:
            return (True,)
        return None

    raw_conn = FakeRawConnection(execute_hook=hook)
    pool_ref = FakePool()

    # 1. Failed verification MUST still commit so PostgreSQL persists attempt_count += 1
    wrapped_fail = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)
    with patch.object(sb_service, "get_pg_connection", return_value=wrapped_fail):
        failed = sb_service.verify_portal_otp_entry(
            "000000", consume=False, discord_id="999888777", ign="PaladinOne"
        )
    assert failed is None
    assert raw_conn.commits == 1

    # 2. Valid verification commits and returns normalized dict
    wrapped_ok = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)
    with patch.object(sb_service, "get_pg_connection", return_value=wrapped_ok):
        verified = sb_service.verify_portal_otp_entry(
            "654321", consume=True, discord_id="999888777", ign="PaladinOne"
        )
    assert verified is not None
    assert verified["id"] == "11111111-2222-3333-4444-555555555555"
    assert verified["used"] is True
    assert raw_conn.commits == 2

    # 3. Explicit consume commits and returns True
    wrapped_consume = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)
    with patch.object(sb_service, "get_pg_connection", return_value=wrapped_consume):
        consumed = sb_service.consume_portal_otp_entry("11111111-2222-3333-4444-555555555555")
    assert consumed is True
    assert raw_conn.commits == 3


def test_set_member_portal_password_commits_on_pooled_wrapper() -> None:
    def hook(sql: str, params, conn: FakeRawConnection):
        return None

    raw_conn = FakeRawConnection(execute_hook=hook)
    pool_ref = FakePool()
    wrapped = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)

    with patch.object(sb_service, "get_pg_connection", return_value=wrapped):
        ok = sb_service.set_member_portal_password(
            discord_id="123456789012345678",
            ign="HighWizard",
            password_hash="$2b$10$syntheticbcryptdigestvalue",
        )

    assert ok is True
    assert raw_conn.commits == 1
    committed_sql = "\n".join(s for s, _ in raw_conn.committed_snapshots[0])
    assert "INSERT INTO public.web_accounts" in committed_sql


def test_create_portal_otp_entry_never_falls_back_to_plaintext_on_42703() -> None:
    class UndefinedColumnError(Exception):
        pgcode = "42703"

    def fail_missing_hash_col(sql: str, params, conn: FakeRawConnection):
        if "INSERT INTO public.portal_otps" in sql:
            raise UndefinedColumnError('column "code_hash" of relation "portal_otps" does not exist')
        return None

    raw_conn = FakeRawConnection(execute_hook=fail_missing_hash_col)
    pool_ref = FakePool()
    wrapped = sb_service.PooledConnectionWrapper(raw_conn, pool_ref)

    with patch.object(sb_service, "get_pg_connection", return_value=wrapped):
        ok = sb_service.create_portal_otp_entry(
            discord_id="123456789012345678",
            ign="NoFallbackUser",
            code="482910",
            token="valid_token_no_fallback_123456",
        )

    assert ok is False
    assert raw_conn.commits == 0
    assert raw_conn.rollbacks >= 1
    insert_attempts = [s for s, _ in raw_conn.executed if "INSERT INTO public.portal_otps" in s]
    assert len(insert_attempts) == 1


def test_migration_06_auth_rate_limiting_and_csprng_otp_generation() -> None:
    mig06_path = REPO_ROOT / "scripts" / "migrations" / "06_auth_rate_limiting.sql"
    assert mig06_path.exists()
    mig06_sql = mig06_path.read_text(encoding="utf-8")

    assert "CREATE TABLE IF NOT EXISTS public.auth_rate_limits" in mig06_sql
    assert "ALTER TABLE public.auth_rate_limits ENABLE ROW LEVEL SECURITY;" in mig06_sql
    assert "CREATE OR REPLACE FUNCTION public.check_and_increment_auth_rate_limit(" in mig06_sql
    assert "SECURITY DEFINER" in mig06_sql
    assert "SET search_path = public, pg_temp" in mig06_sql
    assert re.search(
        r"REVOKE ALL ON FUNCTION public\.check_and_increment_auth_rate_limit\(text, text, integer, integer, integer, integer\)\s+FROM PUBLIC, anon, authenticated;",
        mig06_sql,
    )
    assert re.search(
        r"GRANT EXECUTE ON FUNCTION public\.check_and_increment_auth_rate_limit\(text, text, integer, integer, integer, integer\)\s+TO service_role;",
        mig06_sql,
    )

    profile_cog_src = (REPO_ROOT / "cogs" / "profile.py").read_text(encoding="utf-8")
    assert "random.randint(100000, 999999)" not in profile_cog_src
    assert "secrets.randbelow(900000) + 100000" in profile_cog_src


def test_step_1_1b_passwordless_activation_and_no_global_otp_attempt_increment() -> None:
    mig05_sql = (REPO_ROOT / "scripts" / "migrations" / "05_auth_schema_and_atomic_otp_rpcs.sql").read_text(
        encoding="utf-8"
    )
    # 1. Step 1.1A targeted fix: Case 2 (code-only lookup without subject identity) must never run
    # a table-wide UPDATE on public.portal_otps that increments attempt_count across all users' active OTPs.
    assert "WHERE o.used = false" not in mig05_sql or "SET attempt_count = o.attempt_count + 1" in mig05_sql
    # Specifically verify every attempt_count increment in verify_portal_otp is subject-bound
    # (never a table-wide unscoped WHERE o.used = false update in Case 2).
    attempt_updates = re.findall(
        r"UPDATE\s+public\.portal_otps(?:\s+AS)?\s+o\s+SET\s+attempt_count\s*=\s*o\.attempt_count\s*\+\s*1.*?;",
        mig05_sql,
        flags=re.DOTALL,
    )
    assert len(attempt_updates) == 2
    assert "v_discord_id IS NOT NULL" in attempt_updates[0]
    assert "WHERE o.id = v_row_id" in attempt_updates[1]

    # 2. Step 1.1B: redeem_portal_otp_for_account enforces strict discord_id ownership and passwordless activation
    assert "ACCOUNT_OWNERSHIP_CONFLICT" in mig05_sql
    assert "p_allow_passwordless_activation" in mig05_sql
    assert "session_version = COALESCE(w.session_version, 1) + 1" in mig05_sql
    assert "revoked_jtis = '{}'::text[]" in mig05_sql


