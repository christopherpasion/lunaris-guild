"""
Regression tests for TASK-P1-02 Step 1.2A:
- B02-F01: PooledConnectionWrapper autocommit delegation, state reset, and safe pool return.
- B02-F02: ThreadedConnectionPool thread safety, structural PostgreSQL DSN validation, and credential redaction.
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch
import pytest

from services import supabase_service
from scripts import create_portal_otps_table


class _FakePsycopgConn:
    def __init__(self, closed: int = 0, autocommit: bool = False):
        self.closed = closed
        self.autocommit = autocommit
        self.committed = 0
        self.rolled_back = 0
        self.executed = []
        self.fail_on_rollback = False

    def commit(self):
        self.committed += 1

    def rollback(self):
        if self.fail_on_rollback:
            raise RuntimeError("connection lost during rollback")
        self.rolled_back += 1

    def cursor(self):
        cur = MagicMock()
        cur.fetchone.return_value = ("00000000-0000-0000-0000-000000000001",)
        cur.rowcount = 1
        return cur


def test_pooled_connection_wrapper_delegates_autocommit_and_resets_on_close():
    """
    B02-F01: Setting wrapper.autocommit = True must mutate the underlying psycopg2
    connection, skip rollback on close(), and reset _conn.autocommit = False before
    returning the connection to the pool.
    """
    raw_conn = _FakePsycopgConn(closed=0, autocommit=False)
    mock_pool = MagicMock()

    wrapper = supabase_service.PooledConnectionWrapper(raw_conn, mock_pool)
    assert wrapper.autocommit is False
    assert raw_conn.autocommit is False

    wrapper.autocommit = True
    assert wrapper.autocommit is True
    assert raw_conn.autocommit is True
    assert "autocommit" not in wrapper.__dict__

    wrapper.close()

    # Must not roll back autocommitted writes
    assert raw_conn.rolled_back == 0
    # Must reset autocommit to False before returning to pool so next borrower starts clean
    assert raw_conn.autocommit is False
    mock_pool.putconn.assert_called_once_with(raw_conn)


def test_pooled_connection_wrapper_rolls_back_uncommitted_transaction_and_is_idempotent():
    """
    B02-F01: When autocommit is False, close() must roll back uncommitted work
    and return the connection to the pool exactly once even if called repeatedly.
    """
    raw_conn = _FakePsycopgConn(closed=0, autocommit=False)
    mock_pool = MagicMock()

    wrapper = supabase_service.PooledConnectionWrapper(raw_conn, mock_pool)
    assert wrapper.closed == 0

    wrapper.close()
    wrapper.close()

    assert wrapper.closed == 1
    assert raw_conn.rolled_back == 1
    mock_pool.putconn.assert_called_once_with(raw_conn)


def test_pooled_connection_wrapper_discards_broken_or_closed_connection():
    """
    B02-F01: Broken or already-closed connections must be returned via putconn(..., close=True)
    so ThreadedConnectionPool evicts them instead of handing dead sockets to subsequent callers.
    """
    closed_conn = _FakePsycopgConn(closed=1, autocommit=False)
    mock_pool_1 = MagicMock()
    wrapper_1 = supabase_service.PooledConnectionWrapper(closed_conn, mock_pool_1)
    wrapper_1.close()
    mock_pool_1.putconn.assert_called_once_with(closed_conn, close=True)

    broken_conn = _FakePsycopgConn(closed=0, autocommit=False)
    broken_conn.fail_on_rollback = True
    mock_pool_2 = MagicMock()
    wrapper_2 = supabase_service.PooledConnectionWrapper(broken_conn, mock_pool_2)
    wrapper_2.close()
    mock_pool_2.putconn.assert_called_once_with(broken_conn, close=True)


def test_pooled_connection_wrapper_context_manager_commit_and_rollback():
    """
    B02-F01: Using PooledConnectionWrapper as a context manager (`with conn:`)
    commits on clean exit, rolls back on exception, and always returns to the pool.
    """
    raw_ok = _FakePsycopgConn(closed=0, autocommit=False)
    pool_ok = MagicMock()
    with supabase_service.PooledConnectionWrapper(raw_ok, pool_ok) as conn:
        assert isinstance(conn, supabase_service.PooledConnectionWrapper)
    assert raw_ok.committed == 1
    pool_ok.putconn.assert_called_once_with(raw_ok)

    raw_err = _FakePsycopgConn(closed=0, autocommit=False)
    pool_err = MagicMock()
    with pytest.raises(ValueError, match="boom"):
        with supabase_service.PooledConnectionWrapper(raw_err, pool_err):
            raise ValueError("boom")
    assert raw_err.committed == 0
    assert raw_err.rolled_back >= 1
    pool_err.putconn.assert_called_once_with(raw_err)


def test_pooled_write_functions_commit_before_pool_return():
    """
    B02-F01 & B02-F03: End-to-end check that sync_member_profile_to_supabase commits
    explicitly on the underlying pooled connection before conn.close() returns the
    connection to the pool.
    """
    raw_conn = _FakePsycopgConn(closed=0, autocommit=False)
    committed_before_rollback = []

    cur = MagicMock()
    cur.fetchone.side_effect = [
        ("00000000-0000-0000-0000-000000000001",),
        ("11111111-1111-1111-1111-111111111111",),
    ]
    raw_conn.cursor = MagicMock(return_value=cur)

    orig_rollback = raw_conn.rollback

    def _track_rollback():
        committed_before_rollback.append(raw_conn.committed)
        orig_rollback()

    raw_conn.rollback = _track_rollback

    mock_pool = MagicMock()
    mock_pool.closed = 0
    mock_pool.getconn.return_value = raw_conn

    with patch.object(supabase_service, "get_pg_pool", return_value=mock_pool):
        supabase_service.invalidate_guild_id_cache()
        ok = supabase_service.sync_member_profile_to_supabase(
            "TestMember",
            {"class": "Sniper", "gear_rating": 72000},
            discord_id="999888777",
            discord_name="TestMember#0001",
        )
        assert ok is True
        assert raw_conn.committed == 1
        assert committed_before_rollback == [1]
        assert raw_conn.autocommit is False
        mock_pool.putconn.assert_called_once_with(raw_conn)


def test_create_portal_otps_table_script_works_with_pooled_wrapper():
    """
    B02-F01: scripts/create_portal_otps_table.py must commit cleanly through PooledConnectionWrapper.
    """
    raw_conn = _FakePsycopgConn(closed=0, autocommit=True)
    mock_pool = MagicMock()
    wrapper = supabase_service.PooledConnectionWrapper(raw_conn, mock_pool)

    with patch.object(create_portal_otps_table, "get_pg_connection", return_value=wrapper):
        create_portal_otps_table.run_migration(dry_run=False)

    assert raw_conn.committed == 1
    assert raw_conn.rolled_back == 0
    mock_pool.putconn.assert_called_once_with(raw_conn)


@pytest.mark.parametrize(
    "valid_dsn",
    [
        "postgresql://postgres.projref:S3cretP%40ss!@aws-0-ap-northeast-1.pooler.supabase.com:6543/postgres",
        "postgresql://postgres.projref:S3cretPass@aws-0-us-east-1.pooler.supabase.com:5432/postgres",
        "postgres://postgres.projref:S3cretPass@aws-1-eu-central-1.pooler.supabase.com:6543/postgres?sslmode=require",
        "postgresql://postgres:S3cretPass@db.abcdefghijklmnop.supabase.co:5432/postgres",
        "postgresql://postgres:localpass@localhost:5432/ahc_test",
        "postgresql://postgres:localpass@[::1]:5432/ahc_test",
    ],
)
def test_validate_postgres_dsn_accepts_all_valid_regions_and_hosts(valid_dsn):
    """
    B02-F02: Any valid postgres:// or postgresql:// DSN across any Supabase region,
    direct database host, localhost, or IPv6 host must be accepted without mangling.
    """
    assert supabase_service.validate_postgres_dsn(valid_dsn) == valid_dsn


@pytest.mark.parametrize(
    "invalid_dsn",
    [
        "",
        "   ",
        "mysql://user:pass@localhost:3306/db",
        "https://example.supabase.co",
        "postgresql:///postgres",
        "postgresql://postgres:[YOUR-PASSWORD]@aws-0-us-east-1.pooler.supabase.com:6543/postgres",
        "postgresql://postgres:secret@aws-0-ap-northeast-1.pooler.abcdefgh.supabase.co:5432/postgres",
        "postgresql://postgres:secret@localhost:99999/postgres",
    ],
)
def test_validate_postgres_dsn_rejects_malformed_or_placeholder_dsns(invalid_dsn):
    """
    B02-F02: Malformed URIs, non-PostgreSQL schemes, missing hosts, unreplaced password
    placeholders, invalid ports, and mangled `.pooler.<ref>.supabase.co` hosts must be rejected.
    """
    with pytest.raises(ValueError):
        supabase_service.validate_postgres_dsn(invalid_dsn)


def test_get_pg_pool_and_connection_support_non_default_regions_and_redact_errors(caplog):
    """
    B02-F02: get_pg_pool() and get_pg_connection() must accept valid DSNs in any region
    and must redact credentials if pool initialization or checkout logs a warning.
    """
    us_east_dsn = "postgresql://postgres.myref:UltraSecretPass123@aws-0-us-east-1.pooler.supabase.com:6543/postgres"
    supabase_service.close_pg_pool()

    mock_pool_instance = MagicMock()
    mock_pool_instance.closed = 0
    fake_conn = _FakePsycopgConn(closed=0, autocommit=False)
    mock_pool_instance.getconn.return_value = fake_conn

    with patch.object(supabase_service, "DATABASE_URL", us_east_dsn), patch.object(
        supabase_service.pool, "ThreadedConnectionPool", return_value=mock_pool_instance
    ) as mock_pool_cls:
        supabase_service._pg_pool = None
        conn = supabase_service.get_pg_connection()
        assert isinstance(conn, supabase_service.PooledConnectionWrapper)
        mock_pool_cls.assert_called_once_with(
            minconn=2,
            maxconn=10,
            dsn=us_east_dsn,
            **supabase_service.PG_KEEPALIVE_KWARGS,
        )
        conn.close()
        supabase_service._pg_pool = None

    # Verify credential redaction when pool initialization fails with DSN in exception message
    with caplog.at_level(logging.WARNING, logger="SupabaseService"):
        with patch.object(supabase_service, "DATABASE_URL", us_east_dsn), patch.object(
            supabase_service.pool,
            "ThreadedConnectionPool",
            side_effect=RuntimeError(f"could not connect to {us_east_dsn}"),
        ):
            supabase_service._pg_pool = None
            assert supabase_service.get_pg_pool() is None
            assert "UltraSecretPass123" not in caplog.text
            assert "[REDACTED]" in caplog.text


def test_threaded_pool_concurrent_checkout_and_release_thread_safety():
    """
    B02-F01 & B02-F02: Concurrent threads checking out connections, toggling autocommit=True,
    and closing wrappers must never leak autocommit=True state to subsequent borrowers.
    """
    pool_conns = [_FakePsycopgConn(closed=0, autocommit=False) for _ in range(4)]
    pool_lock = threading.Lock()
    available = list(pool_conns)

    mock_pool = MagicMock()
    mock_pool.closed = 0

    def _getconn():
        with pool_lock:
            return available.pop()

    def _putconn(c, close=False):
        with pool_lock:
            available.append(c)

    mock_pool.getconn.side_effect = _getconn
    mock_pool.putconn.side_effect = _putconn

    leaked_autocommit = []

    def _worker(idx: int):
        with patch.object(supabase_service, "get_pg_pool", return_value=mock_pool):
            conn = supabase_service.get_pg_connection()
            try:
                if conn.autocommit is not False:
                    leaked_autocommit.append(idx)
                if idx % 2 == 0:
                    conn.autocommit = True
                    assert conn._conn.autocommit is True
                else:
                    conn.commit()
            finally:
                conn.close()

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(_worker, range(24)))

    assert leaked_autocommit == []
    assert len(available) == 4
    assert all(c.autocommit is False for c in available)


def test_get_pg_connection_retries_on_pool_error_then_succeeds():
    """
    Supabase pool resilience: pool checkout retries up to 3 times on PoolError.
    """
    mock_pool = MagicMock()
    mock_pool.closed = 0
    fake_conn = _FakePsycopgConn(closed=0, autocommit=False)
    # Fails twice with PoolError, succeeds on 3rd attempt
    mock_pool.getconn.side_effect = [
        supabase_service.pool.PoolError("connection pool exhausted"),
        supabase_service.pool.PoolError("connection pool exhausted"),
        fake_conn,
    ]

    with patch.object(supabase_service, "get_pg_pool", return_value=mock_pool), patch("time.sleep") as mock_sleep:
        conn = supabase_service.get_pg_connection()
        assert isinstance(conn, supabase_service.PooledConnectionWrapper)
        assert mock_pool.getconn.call_count == 3
        assert mock_sleep.call_count == 2


def test_get_pg_connection_falls_back_to_direct_with_keepalives():
    """
    Supabase pool resilience: exhausted pool checkout falls back to psycopg2.connect
    with TCP keepalive options.
    """
    mock_pool = MagicMock()
    mock_pool.closed = 0
    mock_pool.getconn.side_effect = supabase_service.pool.PoolError("connection pool exhausted")

    fake_direct_conn = MagicMock()
    test_dsn = "postgresql://postgres:secret@aws-0-ap-northeast-1.pooler.supabase.com:5432/postgres"

    with patch.object(supabase_service, "get_pg_pool", return_value=mock_pool), patch.object(
        supabase_service, "DATABASE_URL", test_dsn
    ), patch("psycopg2.connect", return_value=fake_direct_conn) as mock_connect, patch("time.sleep"):
        conn = supabase_service.get_pg_connection()
        assert conn == fake_direct_conn
        assert mock_pool.getconn.call_count == 3
        mock_connect.assert_called_once_with(
            test_dsn,
            **supabase_service.PG_KEEPALIVE_KWARGS,
        )


def test_get_pg_connection_evicts_zombie_connection_on_checkout():
    """
    Verify get_pg_connection() evicts a connection that fails rollback during checkout
    due to remote socket disconnect, and fetches a healthy one.
    """
    mock_pool_instance = MagicMock()
    mock_pool_instance.closed = 0

    zombie_conn = _FakePsycopgConn(closed=0, autocommit=False)
    zombie_conn.status = 1  # STATUS_IN_TRANSACTION / dirty
    zombie_conn.fail_on_rollback = True

    healthy_conn = _FakePsycopgConn(closed=0, autocommit=False)
    healthy_conn.status = 0  # STATUS_READY

    mock_pool_instance.getconn.side_effect = [zombie_conn, healthy_conn]

    with patch.object(supabase_service, "get_pg_pool", return_value=mock_pool_instance):
        wrapper = supabase_service.get_pg_connection()
        assert isinstance(wrapper, supabase_service.PooledConnectionWrapper)
        assert wrapper._conn is healthy_conn
        mock_pool_instance.putconn.assert_any_call(zombie_conn, close=True)

