from pathlib import Path
import sqlite3
import pytest

import database
import db
import db.connection as db_conn
import services.supabase_service as sb_svc


ROOT_DIR = Path(__file__).resolve().parent.parent


class TestStep12CSupabaseRlsConsolidation:
    """Verifies B02-F07: Consolidated, least-privilege, guild-scoped RLS policies."""

    def test_migration_08_exists_and_revokes_anon_and_public_access(self):
        mig_08 = (ROOT_DIR / "scripts" / "migrations" / "08_consolidate_rls_and_guild_scope.sql").read_text(
            encoding="utf-8"
        )
        assert "CREATE OR REPLACE FUNCTION public.current_guild_id()" in mig_08
        assert "CREATE OR REPLACE FUNCTION public.current_guild_rank()" in mig_08
        assert "CREATE OR REPLACE FUNCTION public.is_officer()" in mig_08

        expected_tables = [
            "public.guilds",
            "public.profiles",
            "public.members",
            "public.member_stats",
            "public.class_benchmarks",
            "public.events",
            "public.attendance",
            "public.rosters",
            "public.roster_slots",
            "public.auction_events",
            "public.auction_items",
            "public.bids",
            "public.allocations",
            "public.auction_requests",
            "public.audit_logs",
        ]
        for tbl in expected_tables:
            assert f"ALTER TABLE IF EXISTS {tbl} ENABLE ROW LEVEL SECURITY;" in mig_08
            assert tbl in mig_08

        assert "FROM PUBLIC, anon;" in mig_08
        assert "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE" in mig_08

        # No policy in Migration 08 may grant access TO anon
        upper_sql = mig_08.upper()
        assert "TO ANON" not in upper_sql
        assert "FOR SELECT USING (TRUE)" not in upper_sql

        # Conflicting permissive policies are explicitly dropped
        for legacy_policy in (
            'DROP POLICY IF EXISTS "Anyone can read guilds" ON public.guilds;',
            'DROP POLICY IF EXISTS "Anyone can read benchmarks" ON public.class_benchmarks;',
            'DROP POLICY IF EXISTS "Anyone can read rosters" ON public.rosters;',
            'DROP POLICY IF EXISTS "Anyone can read roster slots" ON public.roster_slots;',
            'DROP POLICY IF EXISTS "Anyone can read members" ON public.members;',
            'DROP POLICY IF EXISTS "Anyone can read member stats" ON public.member_stats;',
            'DROP POLICY IF EXISTS "Anyone can read events" ON public.events;',
            'DROP POLICY IF EXISTS "Anyone can read attendance" ON public.attendance;',
            'DROP POLICY IF EXISTS "Anyone can read auction requests" ON public.auction_requests;',
            'DROP POLICY IF EXISTS "Service can manage auction requests" ON public.auction_requests;',
            'DROP POLICY IF EXISTS "Anyone can read audit logs" ON public.audit_logs;',
        ):
            assert legacy_policy in mig_08

        # Guild-scoping predicates are enforced on authenticated policies
        assert "guild_id = public.current_guild_id()" in mig_08
        assert "public.is_officer()" in mig_08

    def test_migration_03_and_setup_schema_no_longer_expose_anon_policies(self):
        mig_03 = (ROOT_DIR / "scripts" / "migrations" / "03_allow_anon_read_roster_and_members.sql").read_text(
            encoding="utf-8"
        )
        assert "TO anon" not in mig_03
        assert "FOR SELECT TO authenticated, service_role" in mig_03
        assert "public.current_guild_id()" in mig_03

        import scripts.setup_supabase_schema as schema_mod

        schema_sql = schema_mod.SCHEMA_SQL
        assert "08_consolidate_rls_and_guild_scope.sql" in Path(schema_mod.__file__).read_text(encoding="utf-8")
        assert 'CREATE POLICY "Anyone can read guilds"' not in schema_sql
        assert 'CREATE POLICY "Anyone can read benchmarks"' not in schema_sql
        # Migrations 04-07 remain intact in composite SCHEMA_SQL
        assert 'CREATE POLICY "Service role manages auction requests" ON public.auction_requests' in schema_sql
        assert "CREATE OR REPLACE FUNCTION public.verify_portal_otp(" in schema_sql
        assert "CREATE OR REPLACE FUNCTION public.check_and_increment_auth_rate_limit(" in schema_sql
        assert "idx_guilds_name_lower_uniq" in schema_sql
        assert "CREATE OR REPLACE FUNCTION public.is_officer()" in schema_sql


class TestStep12CDatabaseExceptionHandling:
    """Verifies B02-F08: Explicit error surfacing, rollback safety, and independent domain init."""

    def test_execute_query_records_last_error_rolls_back_and_supports_raise_on_error(self, tmp_path, monkeypatch):
        test_db = tmp_path / "test_exec.db"
        monkeypatch.setenv("DB_PATH", str(test_db))

        db_conn.execute_query(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);",
            commit=True,
            raise_on_error=True,
        )
        assert db_conn.get_last_db_error() is None

        # Default backward-compatible mode returns fallback value but records get_last_db_error()
        res = db_conn.execute_query(
            "SELECT * FROM nonexistent_table_xyz;",
            fetch_all=True,
            raise_on_error=False,
        )
        assert res == []
        assert isinstance(db_conn.get_last_db_error(), sqlite3.OperationalError)

        # raise_on_error=True raises DatabaseError
        with pytest.raises(db_conn.DatabaseError, match="nonexistent_table_xyz"):
            db_conn.execute_query(
                "INSERT INTO nonexistent_table_xyz VALUES (1);",
                raise_on_error=True,
            )

    def test_add_column_if_missing_ignores_only_duplicate_column_and_reraises_other_errors(self):
        conn = sqlite3.connect(":memory:")
        cur = conn.cursor()
        cur.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, name TEXT);")

        # Adding a new column succeeds
        db_conn._add_column_if_missing(cur, "sample", "extra INTEGER DEFAULT 0")
        # Re-adding the same column is a no-op (duplicate column name)
        db_conn._add_column_if_missing(cur, "sample", "extra INTEGER DEFAULT 0")

        # Adding a column to a non-existent table must raise OperationalError (not swallowed)
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            db_conn._add_column_if_missing(cur, "missing_table", "extra INTEGER DEFAULT 0")
        conn.close()

    def test_init_sqlite_db_migrates_legacy_temp_voice_hubs_safely_with_savepoint(self, tmp_path, monkeypatch):
        test_db = tmp_path / "legacy_hubs.db"
        monkeypatch.setenv("DB_PATH", str(test_db))

        # Pre-seed legacy temp_voice_hubs table with UNIQUE constraint on guild_id
        conn = sqlite3.connect(str(test_db))
        conn.execute(
            """
            CREATE TABLE temp_voice_hubs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL UNIQUE,
                hub_channel_id INTEGER NOT NULL UNIQUE,
                category_id INTEGER NOT NULL,
                interface_channel_id INTEGER DEFAULT 0,
                allowed_role_id INTEGER DEFAULT 0,
                profile_id INTEGER DEFAULT 1,
                channel_name_template TEXT DEFAULT 'Room',
                default_limit INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO temp_voice_hubs (guild_id, hub_channel_id, category_id, created_at)
            VALUES (999, 111, 222, '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()
        conn.close()

        db_conn.init_sqlite_db()

        # Verify data was preserved and multiple hubs per guild_id are now allowed
        conn2 = sqlite3.connect(str(test_db))
        conn2.execute(
            """
            INSERT INTO temp_voice_hubs (guild_id, hub_channel_id, category_id, created_at)
            VALUES (999, 333, 222, '2026-01-02T00:00:00Z');
            """
        )
        conn2.commit()
        count = conn2.execute("SELECT COUNT(*) FROM temp_voice_hubs WHERE guild_id = 999;").fetchone()[0]
        conn2.close()
        assert count == 2

    def test_initialize_all_databases_runs_remaining_initializers_when_one_fails(self, monkeypatch):
        called = []

        def fail_first():
            called.append("core")
            raise RuntimeError("simulated core init failure")

        monkeypatch.setattr(db, "init_db", fail_first)
        monkeypatch.setattr(db, "init_attendance_tables", lambda: called.append("attendance"))
        monkeypatch.setattr(db, "init_vc_pilot_tables", lambda: called.append("vc_pilot"))
        monkeypatch.setattr(db, "init_auction_tables", lambda: called.append("auction"))
        monkeypatch.setattr(db, "init_lineups_table", lambda: called.append("lineups"))
        monkeypatch.setattr(db, "init_job_change_tables", lambda: called.append("job_changes"))
        monkeypatch.setattr(db, "init_submission_threads_table", lambda: called.append("threads"))

        ready = db.initialize_all_databases(raise_on_error=False)
        assert ready is False
        assert db.is_db_ready() is False
        assert called == [
            "core",
            "attendance",
            "vc_pilot",
            "auction",
            "lineups",
            "job_changes",
            "threads",
        ]
        errors = db.get_db_init_errors()
        assert len(errors) == 1
        assert "core: simulated core init failure" in errors[0]

        with pytest.raises(db.DatabaseError, match="Failed to initialize database domain 'core'"):
            db.initialize_all_databases(raise_on_error=True)


class TestStep12CFacadeExportsAndActiveMemberHelper:
    """Verifies B02-F10: Full facade parity and active-only member lookup."""

    def test_database_and_db_dunder_all_are_identical_and_include_transaction_and_domain_helpers(self):
        assert set(database.__all__) == set(db.__all__)
        required_exports = {
            "transaction",
            "DatabaseError",
            "get_last_db_error",
            "is_db_ready",
            "get_db_init_errors",
            "initialize_all_databases",
            "get_sqlite_connection",
            "add_member_xp",
            "update_auction_request_item",
            "get_all_pending_synced_auction_requests",
            "get_next_in_line",
            "flush_inactive_auction_bids",
            "set_auction_category_priorities",
        }
        for name in required_exports:
            assert name in db.__all__, f"{name} missing from db.__all__"
            assert name in database.__all__, f"{name} missing from database.__all__"
            assert getattr(database, name) is getattr(db, name)

    def test_get_active_member_by_discord_id_filters_active_status_and_rejects_inactive_rows(self, monkeypatch):
        executed_queries = []

        class FakeCursor:
            def __init__(self, row_to_return):
                self._row = row_to_return

            def execute(self, sql, params=None):
                executed_queries.append((sql, params))

            def fetchone(self):
                return self._row

            def close(self):
                pass

        class FakeConn:
            def __init__(self, row_to_return):
                self._row = row_to_return

            def cursor(self, **kwargs):
                return FakeCursor(self._row)

            def close(self):
                pass

        # 1. Active member is returned and SQL includes status = 'Active'
        # Row columns: (id, ign, main_class, status, rank, main_team_assignment, discord_name)
        active_row = (
            "uuid-1",
            "ActiveHero",
            "High Wizard",
            "Active",
            "Member",
            "Team 1",
            "activehero",
        )
        monkeypatch.setattr(sb_svc, "get_pg_connection", lambda: FakeConn(active_row))
        res_active = sb_svc.get_active_member_by_discord_id("123456789012345678")
        assert res_active is not None
        assert res_active["ign"] == "ActiveHero"
        assert res_active["status"] == "Active"
        assert "status = 'Active'" in executed_queries[-1][0]

        # 2. Even if an Inactive or Retired row were returned by a mock/fallback, get_active_member_by_discord_id rejects it
        inactive_row = (
            "uuid-2",
            "RetiredHero",
            "Paladin",
            "Inactive",
            "Member",
            "Bench",
            "retiredhero",
        )
        monkeypatch.setattr(sb_svc, "get_pg_connection", lambda: FakeConn(inactive_row))
        res_inactive = sb_svc.get_active_member_by_discord_id("123456789012345678")
        assert res_inactive is None

        # 3. Explicit get_member_by_discord_id(..., include_inactive=True) returns non-active rows when requested
        res_any = sb_svc.get_member_by_discord_id("123456789012345678", include_inactive=True)
        assert res_any is not None
        assert res_any["status"] == "Inactive"
