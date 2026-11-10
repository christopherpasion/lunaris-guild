import os
import sys
import shutil
import tempfile
import socket
import ipaddress
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Ensure global test environment configuration
os.environ["ALLOW_DEV_MOCK_LOGIN"] = "true"
os.environ["ENVIRONMENT"] = "development"

# Permanent Test Isolation: Production identifiers must never be targeted by tests
PRODUCTION_SUPABASE_PROJECT_ID = "tfqhplolzyntugivmens"
PRODUCTION_MASTER_ROSTER_SHEET_ID = "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"
DISPOSABLE_STAGING_SHEET_ID = "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"

# Neutralize production Master Roster Sheet ID to disposable staging sheet
if not os.environ.get("MASTER_ROSTER_SHEET_ID") or os.environ.get("MASTER_ROSTER_SHEET_ID") == PRODUCTION_MASTER_ROSTER_SHEET_ID:
    os.environ["MASTER_ROSTER_SHEET_ID"] = DISPOSABLE_STAGING_SHEET_ID

try:
    import config
    if getattr(config, "MASTER_ROSTER_SHEET_ID", "") == PRODUCTION_MASTER_ROSTER_SHEET_ID or not getattr(config, "MASTER_ROSTER_SHEET_ID", ""):
        config.MASTER_ROSTER_SHEET_ID = DISPOSABLE_STAGING_SHEET_ID
except Exception:
    pass

# B22-F01: Require intentional configuration for live integration tests.
# TEST_DATABASE_URL alone does not activate real connections unless RUN_LIVE_INTEGRATION_TESTS=1.
IS_INTEGRATION_ENABLED = (
    os.getenv("RUN_LIVE_INTEGRATION_TESTS", "").lower() in ("1", "true", "yes")
    and "TEST_DATABASE_URL" in os.environ
)

if IS_INTEGRATION_ENABLED:
    test_dsn = os.environ.get("TEST_DATABASE_URL", "")
    if PRODUCTION_SUPABASE_PROJECT_ID in test_dsn:
        raise RuntimeError(
            f"FATAL SECURITY VIOLATION: TEST_DATABASE_URL targets production Supabase project '{PRODUCTION_SUPABASE_PROJECT_ID}'. "
            f"Integration tests must use the disposable staging project ('eyevqyxslwlwwvotewuf') or local mock database."
        )
    os.environ["DATABASE_URL"] = test_dsn
else:
    # Always overwrite any live system DATABASE_URL with a safe mock DSN in unit test processes
    os.environ["DATABASE_URL"] = "postgresql://mock_test_user:mock_test_pass@localhost:5432/mock_test_db"

# Neutralize discrete production credentials to prevent fallback connections
os.environ["SUPABASE_DB_PASS"] = ""
os.environ["SUPABASE_KEY"] = "mock_test_key"
os.environ["SUPABASE_URL"] = "http://localhost:54321"

# Neutralize officer alert webhook to prevent mock tests from dispatching live Discord alerts
os.environ["OFFICER_ALERT_WEBHOOK_URL"] = ""
try:
    import config
    config.OFFICER_ALERT_WEBHOOK_URL = ""
except Exception:
    pass

# B22-F01: Comprehensive connection-layer outbound network boundary.
# Intercepts raw sockets, urllib, requests, httpx, aiohttp, and gspread at the transport layer.
_ORIGINAL_SOCKET_CONNECT = socket.socket.connect
_ORIGINAL_SOCKET_CONNECT_EX = socket.socket.connect_ex
_ORIGINAL_CREATE_CONNECTION = socket.create_connection

_ALLOWED_LOCAL_HOSTS = frozenset({
    "127.0.0.1",
    "localhost",
    "::1",
    "testserver",
})

_NETWORK_ISOLATION_ACTIVE = True


def is_destination_allowed(address) -> bool:
    if not _NETWORK_ISOLATION_ACTIVE:
        return True
    if not address:
        return False  # Fail closed on empty/invalid/None address

    try:
        if isinstance(address, tuple):
            if len(address) < 2:
                return False  # Fail closed on malformed tuple
            host = address[0]
            port = address[1]
        elif isinstance(address, str):
            host = address
            port = None
        else:
            return False  # Fail closed on unsupported network address types

        # Block database ports (PostgreSQL / Supabase) even on loopback during unit tests
        if port in (5432, 6543) and not IS_INTEGRATION_ENABLED:
            return False

        if host in _ALLOWED_LOCAL_HOSTS:
            return True

        str_host = str(host).strip().lower()

        # Check explicit allowed hostnames
        if str_host in _ALLOWED_LOCAL_HOSTS:
            return True

        # Strict loopback validation via standard library ipaddress
        # Rejects 0.0.0.0, fe80:: link-local, public IPs, and non-loopback CIDRs
        try:
            ip = ipaddress.ip_address(str_host)
            if ip.is_loopback:
                return True
        except ValueError:
            pass

        return False
    except Exception:
        return False  # Fail closed on any parsing or extraction exception


def _safe_socket_connect(self, address):
    if not is_destination_allowed(address):
        raise RuntimeError(f"External network connection blocked during unit test: {address} (B22-F01)")
    return _ORIGINAL_SOCKET_CONNECT(self, address)


def _safe_socket_connect_ex(self, address):
    if not is_destination_allowed(address):
        raise RuntimeError(f"External network connection blocked during unit test: {address} (B22-F01)")
    return _ORIGINAL_SOCKET_CONNECT_EX(self, address)


def _safe_create_connection(address, *args, **kwargs):
    if not is_destination_allowed(address):
        raise RuntimeError(f"External network connection blocked during unit test: {address} (B22-F01)")
    return _ORIGINAL_CREATE_CONNECTION(address, *args, **kwargs)


socket.socket.connect = _safe_socket_connect
socket.socket.connect_ex = _safe_socket_connect_ex
socket.create_connection = _safe_create_connection

# Intercept psycopg2 libpq connection initializers directly
try:
    import psycopg2
    _ORIGINAL_PSYCOPG2_CONNECT = psycopg2.connect

    def _safe_psycopg2_connect(*args, **kwargs):
        conn_str = " ".join([str(a) for a in args] + [f"{k}={v}" for k, v in kwargs.items()] + [os.environ.get("DATABASE_URL", "")])
        if "tfqhplolzyntugivmens" in conn_str:
            raise RuntimeError("CRITICAL ISOLATION BREACH: Attempted psycopg2 connection to production Supabase project 'tfqhplolzyntugivmens' during test execution!")
        if not _NETWORK_ISOLATION_ACTIVE or IS_INTEGRATION_ENABLED:
            return _ORIGINAL_PSYCOPG2_CONNECT(*args, **kwargs)
        raise RuntimeError("External PostgreSQL / Supabase connection blocked in unit test suite (B22-F01)")

    psycopg2.connect = _safe_psycopg2_connect
except ImportError:
    pass

try:
    import psycopg2.pool as _pg_pool_mod
    _ORIGINAL_THREADED_POOL = _pg_pool_mod.ThreadedConnectionPool

    def _safe_threaded_pool(*args, **kwargs):
        pool_str = " ".join([str(a) for a in args] + [f"{k}={v}" for k, v in kwargs.items()] + [os.environ.get("DATABASE_URL", "")])
        if "tfqhplolzyntugivmens" in pool_str:
            raise RuntimeError("CRITICAL ISOLATION BREACH: Attempted psycopg2 pool to production Supabase project 'tfqhplolzyntugivmens' during test execution!")
        if not _NETWORK_ISOLATION_ACTIVE or IS_INTEGRATION_ENABLED:
            return _ORIGINAL_THREADED_POOL(*args, **kwargs)
        raise RuntimeError("External PostgreSQL connection pool blocked in unit test suite (B22-F01)")

    _pg_pool_mod.ThreadedConnectionPool = _safe_threaded_pool
except ImportError:
    pass


# Isolate database: copy live database to temp location for tests to prevent test pollution
_CREATED_TEMP_DBS = []
test_db_fd, test_db = tempfile.mkstemp(prefix=f"ahc_test_onboarding_{os.getpid()}_", suffix=".db")
os.close(test_db_fd)
live_db = os.environ.get("DB_PATH")
if not live_db or not os.path.exists(live_db):
    data_db = os.path.join(PROJECT_ROOT, "data", "onboarding.db")
    root_db = os.path.join(PROJECT_ROOT, "onboarding.db")
    live_db = data_db if os.path.exists(data_db) else root_db
if os.path.exists(live_db):
    try:
        shutil.copyfile(live_db, test_db)
    except Exception:
        pass
os.environ["DB_PATH"] = test_db
_CREATED_TEMP_DBS.append(test_db)

ALL_DB_MODULES = (
    "database",
    "db",
    "db.connection",
    "db.members",
    "db.profiles",
    "db.activity",
    "db.attendance",
    "db.guild_auction",
    "db.job_changes",
    "db.settings",
    "db.threads",
    "db.voice"
)

for mod_name in ALL_DB_MODULES:
    if mod_name in sys.modules:
        mod = sys.modules[mod_name]
        if hasattr(mod, "DB_PATH"):
            setattr(mod, "DB_PATH", test_db)


def pytest_configure(config):
    """Register custom markers for integration testing."""
    config.addinivalue_line("markers", "integration: mark test as requiring real external service or database")


@pytest.fixture(autouse=True)
def guard_external_services(monkeypatch, request):
    """B22-F01: Enforce fail-closed network and database boundaries per-test."""
    global _NETWORK_ISOLATION_ACTIVE
    is_integration = request.node.get_closest_marker("integration") is not None
    if is_integration and IS_INTEGRATION_ENABLED:
        _NETWORK_ISOLATION_ACTIVE = False
        try:
            yield
        finally:
            _NETWORK_ISOLATION_ACTIVE = True
    else:
        try:
            import services.supabase_service as ss
            if not getattr(ss, "_POOL_IS_TEST_MOCKED", False):
                monkeypatch.setattr(ss, "DATABASE_URL", "postgresql://mock_test_user:mock_test_pass@localhost:5432/mock_test_db")
        except ImportError:
            pass
        try:
            import config
            monkeypatch.setattr(config, "MASTER_ROSTER_SHEET_ID", DISPOSABLE_STAGING_SHEET_ID)
        except ImportError:
            pass
        yield


def pytest_sessionfinish(session, exitstatus):
    for p in _CREATED_TEMP_DBS:
        for suffix in ("", "-wal", "-shm"):
            target = p + suffix
            if os.path.exists(target):
                try:
                    os.remove(target)
                except Exception:
                    pass
