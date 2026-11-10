"""
Regression tests for TASK-P1-02 Step 1.2B:
- B02-F03: Atomic multi-step transactions across sync_member_profile_to_supabase,
  update_member_ign_in_supabase, replace_member_in_supabase, and batch/single mutators
  on both pooled and direct connections.
- B02-F04: Post-commit guild identity caching, concurrent guild creation convergence,
  guild-scoped vs cross-guild member uniqueness, and non-destructive duplicate guild
  reconciliation in Migration 07 / setup_supabase_schema.py.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
from unittest.mock import MagicMock, patch
import pytest

from services import supabase_service
from scripts import setup_supabase_schema

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _TransactionalDBDouble:
    """
    Stateful in-memory transactional database double supporting SAVEPOINT/COMMIT/ROLLBACK,
    guild uniqueness, and guild-scoped member uniqueness (guild_id, lower(ign)).
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.guilds = {}  # id -> {"id": id, "name": name, "created_at": seq}
        self.members = {}  # id -> {"id": id, "guild_id": gid, "ign": ign, "status": status, "previous_igns": [], "notes": ""}
        self.member_stats = []  # list of {"member_id": mid, "stats": ...}
        self.roster_slots = {}  # slot_id -> {"member_id": mid}
        self.web_accounts = {}  # id -> {"ign": ign, "discord_id": did, "previous_igns": []}
        self._seq = 0
        self.fail_on_table = None
        self.fail_on_commit = False

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:04d}"

    def snapshot(self):
        import copy
        return copy.deepcopy(
            (
                self.guilds,
                self.members,
                self.member_stats,
                self.roster_slots,
                self.web_accounts,
                self._seq,
            )
        )

    def restore(self, snap):
        (
            self.guilds,
            self.members,
            self.member_stats,
            self.roster_slots,
            self.web_accounts,
            self._seq,
        ) = snap


class _TransactionalConnDouble:
    def __init__(self, db: _TransactionalDBDouble):
        self.db = db
        self.closed = 0
        self.autocommit = False
        self.committed = 0
        self.rolled_back = 0
        self._tx_snap = None
        self._in_tx = False

    def _ensure_tx(self):
        if not self.autocommit and not self._in_tx:
            self._tx_snap = self.db.snapshot()
            self._in_tx = True

    def commit(self):
        if self.db.fail_on_commit:
            raise RuntimeError("injected commit failure")
        self.committed += 1
        self._tx_snap = None
        self._in_tx = False

    def rollback(self):
        self.rolled_back += 1
        if self._in_tx and self._tx_snap is not None:
            self.db.restore(self._tx_snap)
        self._tx_snap = None
        self._in_tx = False

    def close(self):
        self.closed = 1

    def cursor(self):
        return _TransactionalCursorDouble(self)


class _TransactionalCursorDouble:
    def __init__(self, conn: _TransactionalConnDouble):
        self.conn = conn
        self.db = conn.db
        self._results = []
        self.rowcount = 0

    def execute(self, sql: str, params=None):
        norm = " ".join(sql.split())
        upper = norm.upper()
        self.conn._ensure_tx()
        self._results = []
        self.rowcount = 0

        if "PG_ADVISORY_XACT_LOCK" in upper:
            return

        if upper.startswith("SELECT ID FROM PUBLIC.GUILDS WHERE NAME ="):
            target_name = params[0]
            with self.db.lock:
                matches = [
                    g for g in self.db.guilds.values() if g["name"] == target_name
                ]
                matches.sort(key=lambda g: (g["created_at"], g["id"]))
                if matches:
                    self._results = [(matches[0]["id"],)]
            return

        if upper.startswith("INSERT INTO PUBLIC.GUILDS"):
            if self.db.fail_on_table == "guilds":
                raise RuntimeError("injected guilds insert failure")
            target_name = params[0]
            with self.db.lock:
                existing = [
                    g for g in self.db.guilds.values() if g["name"].lower() == target_name.lower()
                ]
                if existing:
                    # ON CONFLICT DO NOTHING returns no row
                    self._results = []
                else:
                    gid = self.db._next_id("guild")
                    self.db.guilds[gid] = {
                        "id": gid,
                        "name": target_name,
                        "created_at": self.db._seq,
                    }
                    self._results = [(gid,)]
                    self.rowcount = 1
            return

        if upper.startswith("INSERT INTO PUBLIC.MEMBERS"):
            if self.db.fail_on_table == "members_insert":
                raise RuntimeError("injected members upsert failure")
            guild_id = params[0]
            ign = params[1]
            with self.db.lock:
                if guild_id not in self.db.guilds:
                    raise RuntimeError(f"FK violation: guild_id {guild_id} not in public.guilds")
                # Guild-scoped uniqueness: (guild_id, ign)
                existing_member = next(
                    (
                        m
                        for m in self.db.members.values()
                        if m["guild_id"] == guild_id and m["ign"].lower() == ign.lower()
                    ),
                    None,
                )
                if existing_member:
                    existing_member["ign"] = ign
                    existing_member["status"] = "Active"
                    mid = existing_member["id"]
                else:
                    mid = self.db._next_id("member")
                    self.db.members[mid] = {
                        "id": mid,
                        "guild_id": guild_id,
                        "ign": ign,
                        "status": "Active",
                        "previous_igns": [],
                        "notes": "",
                    }
                self._results = [(mid,)]
                self.rowcount = 1
            return

        if upper.startswith("INSERT INTO PUBLIC.MEMBER_STATS"):
            if self.db.fail_on_table == "member_stats":
                raise RuntimeError("injected member_stats insert failure")
            member_id = params[0]
            with self.db.lock:
                if member_id not in self.db.members:
                    raise RuntimeError(f"FK violation: member_id {member_id} not in public.members")
                self.db.member_stats.append({"member_id": member_id, "stats": params[1]})
                self.rowcount = 1
            return

        if upper.startswith("UPDATE PUBLIC.MEMBERS SET PREVIOUS_IGNS"):
            if self.db.fail_on_table == "members_rename":
                raise RuntimeError("injected members rename failure")
            old_clean, _, new_clean, guild_id, old_lookup = params
            with self.db.lock:
                # Check guild-scoped unique conflict on new_clean
                conflict = next(
                    (
                        m
                        for m in self.db.members.values()
                        if m["guild_id"] == guild_id
                        and m["ign"].lower() == new_clean.lower()
                        and m["ign"].lower() != old_lookup.lower()
                    ),
                    None,
                )
                if conflict:
                    raise RuntimeError("duplicate key value violates unique constraint members_guild_id_ign_key")
                updated = 0
                for m in self.db.members.values():
                    if m["guild_id"] == guild_id and m["ign"].lower() == old_lookup.lower():
                        if old_clean not in m["previous_igns"]:
                            m["previous_igns"].append(old_clean)
                        m["ign"] = new_clean
                        updated += 1
                self.rowcount = updated
            return

        if upper.startswith("UPDATE PUBLIC.WEB_ACCOUNTS"):
            if self.db.fail_on_table == "web_accounts":
                raise RuntimeError("injected web_accounts update failure")
            old_clean = params[0]
            new_clean = params[2]
            old_lookup = params[3]
            discord_id = params[4] if len(params) > 4 else None
            with self.db.lock:
                updated = 0
                for acc in self.db.web_accounts.values():
                    if acc["ign"].lower() == old_lookup.lower() or (
                        discord_id and acc.get("discord_id") == discord_id
                    ):
                        if old_clean not in acc["previous_igns"]:
                            acc["previous_igns"].append(old_clean)
                        acc["ign"] = new_clean
                        updated += 1
                self.rowcount = updated
            return

        if upper.startswith("UPDATE PUBLIC.MEMBERS SET STATUS = 'INACTIVE'"):
            if self.db.fail_on_table == "members_archive":
                raise RuntimeError("injected members archive failure")
            new_ign, guild_id, old_ign = params
            with self.db.lock:
                target = next(
                    (
                        m
                        for m in self.db.members.values()
                        if m["guild_id"] == guild_id and m["ign"].lower() == old_ign.lower()
                    ),
                    None,
                )
                if target:
                    target["status"] = "Inactive"
                    target["notes"] = f"Archived - Replaced by {new_ign}"
                    self._results = [(target["id"],)]
                    self.rowcount = 1
            return

        if upper.startswith("UPDATE PUBLIC.ROSTER_SLOTS"):
            if self.db.fail_on_table == "roster_slots":
                raise RuntimeError("injected roster_slots clear failure")
            old_member_id = params[0]
            with self.db.lock:
                for slot in self.db.roster_slots.values():
                    if slot["member_id"] == old_member_id:
                        slot["member_id"] = None
                        self.rowcount += 1
            return

    def fetchone(self):
        if self._results:
            return self._results.pop(0)
        return None

    def close(self):
        pass


def test_sync_member_profile_rolls_back_member_and_guild_when_stats_insert_fails():
    """
    B02-F03 & B02-F04: When INSERT INTO public.member_stats fails, the preceding
    INSERT INTO public.guilds and INSERT INTO public.members must roll back completely,
    and _cached_guild_id must remain None.
    """
    supabase_service.invalidate_guild_id_cache()
    db = _TransactionalDBDouble()
    db.fail_on_table = "member_stats"
    conn = _TransactionalConnDouble(db)

    with patch.object(supabase_service, "get_pg_connection", return_value=conn):
        res = supabase_service.sync_member_profile_to_supabase(
            "ArcherOne",
            {"class": "Sniper", "gear_rating": 68000, "hp": 190000},
            discord_id="100200300",
            discord_name="ArcherOne",
        )

    assert res is False
    assert conn.committed == 0
    assert conn.rolled_back >= 1
    assert db.guilds == {}
    assert db.members == {}
    assert db.member_stats == []
    assert supabase_service._cached_guild_id is None


def test_sync_member_profile_rejects_malformed_numbers_before_opening_connection():
    """
    B02-F03: Invalid numeric stats must fail validation before opening a DB connection
    or executing any partial SQL writes.
    """
    with patch.object(supabase_service, "get_pg_connection") as mock_get_conn:
        res = supabase_service.sync_member_profile_to_supabase(
            "ArcherOne",
            {"class": "Sniper", "gear_rating": "not-a-number"},
        )
    assert res is False
    mock_get_conn.assert_not_called()


def test_update_member_ign_rolls_back_member_rename_when_web_accounts_update_fails():
    """
    B02-F03: If updating public.web_accounts fails during a rename, the preceding
    UPDATE on public.members must roll back so member and portal account identities
    never diverge.
    """
    supabase_service.invalidate_guild_id_cache()
    db = _TransactionalDBDouble()
    db.guilds["guild-0001"] = {"id": "guild-0001", "name": "LUNARIS", "created_at": 1}
    db.members["member-0001"] = {
        "id": "member-0001",
        "guild_id": "guild-0001",
        "ign": "OldKnight",
        "status": "Active",
        "previous_igns": [],
        "notes": "",
    }
    db.web_accounts["acc-0001"] = {
        "ign": "OldKnight",
        "discord_id": "555666777",
        "previous_igns": [],
    }

    db.fail_on_table = "web_accounts"
    conn = _TransactionalConnDouble(db)
    with patch.object(supabase_service, "get_pg_connection", return_value=conn):
        ok = supabase_service.update_member_ign_in_supabase("OldKnight", "NewKnight", discord_id="555666777")

    assert ok is False
    assert conn.committed == 0
    assert conn.rolled_back >= 1
    assert db.members["member-0001"]["ign"] == "OldKnight"
    assert db.members["member-0001"]["previous_igns"] == []
    assert db.web_accounts["acc-0001"]["ign"] == "OldKnight"

    # Now clear the failure and retry: both tables must update atomically without duplicate previous_igns
    db.fail_on_table = None
    conn_retry = _TransactionalConnDouble(db)
    with patch.object(supabase_service, "get_pg_connection", return_value=conn_retry):
        ok_retry = supabase_service.update_member_ign_in_supabase("OldKnight", "NewKnight", discord_id="555666777")

    assert ok_retry is True
    assert conn_retry.committed == 1
    assert db.members["member-0001"]["ign"] == "NewKnight"
    assert db.members["member-0001"]["previous_igns"] == ["OldKnight"]
    assert db.web_accounts["acc-0001"]["ign"] == "NewKnight"
    assert db.web_accounts["acc-0001"]["previous_igns"] == ["OldKnight"]


def test_replace_member_rolls_back_archive_and_slot_vacate_on_step2_step3_or_commit_failure():
    """
    B02-F03: replace_member_in_supabase must execute archive, roster slot clearing,
    and recruit upsert atomically. Failure at Step 2 (roster_slots), Step 3 (recruit upsert),
    or commit must leave the displaced member Active and still assigned to their roster slot.
    """
    supabase_service.invalidate_guild_id_cache()
    db = _TransactionalDBDouble()
    db.guilds["guild-0001"] = {"id": "guild-0001", "name": "LUNARIS", "created_at": 1}
    db.members["member-old"] = {
        "id": "member-old",
        "guild_id": "guild-0001",
        "ign": "VeteranTank",
        "status": "Active",
        "previous_igns": [],
        "notes": "",
    }
    db.roster_slots["slot-1"] = {"member_id": "member-old"}

    # 1. Fail at Step 2 (roster_slots update) -> Step 1 archive must roll back
    db.fail_on_table = "roster_slots"
    conn1 = _TransactionalConnDouble(db)
    with patch.object(supabase_service, "get_pg_connection", return_value=conn1):
        assert (
            supabase_service.replace_member_in_supabase(
                "VeteranTank", {"ign": "FreshPaladin", "class": "Paladin"}
            )
            is False
        )
    assert db.members["member-old"]["status"] == "Active"
    assert db.roster_slots["slot-1"]["member_id"] == "member-old"
    assert len(db.members) == 1

    # 2. Fail at Step 3 (new recruit insert) -> Step 1 archive & Step 2 slot clear must roll back
    db.fail_on_table = "members_insert"
    conn2 = _TransactionalConnDouble(db)
    with patch.object(supabase_service, "get_pg_connection", return_value=conn2):
        assert (
            supabase_service.replace_member_in_supabase(
                "VeteranTank", {"ign": "FreshPaladin", "class": "Paladin"}
            )
            is False
        )
    assert db.members["member-old"]["status"] == "Active"
    assert db.roster_slots["slot-1"]["member_id"] == "member-old"
    assert len(db.members) == 1

    # 3. Fail at commit -> all 3 steps must roll back
    db.fail_on_table = None
    db.fail_on_commit = True
    conn3 = _TransactionalConnDouble(db)
    with patch.object(supabase_service, "get_pg_connection", return_value=conn3):
        assert (
            supabase_service.replace_member_in_supabase(
                "VeteranTank", {"ign": "FreshPaladin", "class": "Paladin"}
            )
            is False
        )
    assert db.members["member-old"]["status"] == "Active"
    assert db.roster_slots["slot-1"]["member_id"] == "member-old"
    assert len(db.members) == 1

    # 4. Succeed cleanly on retry (using pooled connection wrapper for pool/direct parity)
    db.fail_on_commit = False
    raw_conn = _TransactionalConnDouble(db)
    mock_pool = MagicMock()
    pooled_conn = supabase_service.PooledConnectionWrapper(raw_conn, mock_pool)
    with patch.object(supabase_service, "get_pg_connection", return_value=pooled_conn):
        assert (
            supabase_service.replace_member_in_supabase(
                "VeteranTank", {"ign": "FreshPaladin", "class": "Paladin"}
            )
            is True
        )
    assert raw_conn.committed == 1
    assert db.members["member-old"]["status"] == "Inactive"
    assert db.roster_slots["slot-1"]["member_id"] is None
    assert any(
        m["ign"] == "FreshPaladin" and m["status"] == "Active"
        for m in db.members.values()
    )
    mock_pool.putconn.assert_called_once_with(raw_conn)


def test_guild_id_cache_not_populated_before_commit_and_concurrent_creators_converge():
    """
    B02-F04: Calling get_guild_id(cur) directly without committing must not populate
    _cached_guild_id, and concurrent creators must converge on a single guild row/UUID.
    """
    supabase_service.invalidate_guild_id_cache()
    db = _TransactionalDBDouble()

    # 1. Uncommitted direct get_guild_id call does not populate global cache
    uncommitted_conn = _TransactionalConnDouble(db)
    cur = uncommitted_conn.cursor()
    gid = supabase_service.get_guild_id(cur)
    assert gid == "guild-0001"
    assert supabase_service._cached_guild_id is None
    uncommitted_conn.rollback()
    assert db.guilds == {}

    # 2. Concurrent first-time creators converge on a single LUNARIS guild UUID
    def _creator(idx: int):
        c = _TransactionalConnDouble(db)
        with patch.object(supabase_service, "get_pg_connection", return_value=c):
            return supabase_service.sync_member_profile_to_supabase(
                f"Member_{idx}",
                {"class": "High Wizard", "gear_rating": 70000},
            )

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_creator, range(8)))

    assert all(results)
    assert len(db.guilds) == 1
    canonical_gid = next(iter(db.guilds.keys()))
    assert supabase_service._cached_guild_id == canonical_gid
    assert all(m["guild_id"] == canonical_gid for m in db.members.values())


def test_guild_scoped_member_uniqueness_allows_same_ign_across_different_guilds():
    """
    Requirements 4 & 5: Duplicate member IGNs within one guild update in-place or
    conflict on (guild_id, ign), whereas equivalent IGNs across two distinct guilds
    ('LUNARIS' and 'SOLARIS') coexist without cross-guild collision.
    """
    supabase_service.invalidate_guild_id_cache()
    db = _TransactionalDBDouble()
    conn = _TransactionalConnDouble(db)

    with supabase_service._db_transaction(conn) as cur:
        lunaris_id = supabase_service.get_guild_id(cur, "LUNARIS")
        solaris_id = supabase_service.get_guild_id(cur, "SOLARIS")
        assert lunaris_id != solaris_id

        cur.execute(
            "INSERT INTO public.members (guild_id, ign) VALUES (%s, %s) RETURNING id;",
            (lunaris_id, "SharedHero"),
        )
        m1 = cur.fetchone()[0]

        cur.execute(
            "INSERT INTO public.members (guild_id, ign) VALUES (%s, %s) RETURNING id;",
            (solaris_id, "SharedHero"),
        )
        m2 = cur.fetchone()[0]

        assert m1 != m2

    assert len(db.members) == 2
    assert {m["guild_id"] for m in db.members.values()} == {lunaris_id, solaris_id}


def test_migration_07_and_setup_schema_enforce_non_destructive_guild_uniqueness():
    """
    B02-F04: Migration 07 and scripts/setup_supabase_schema.py must enforce UNIQUE (name)
    on public.guilds and reconcile pre-existing duplicates without any DELETE statement.
    """
    mig_path = PROJECT_ROOT / "scripts" / "migrations" / "07_guilds_uniqueness_and_member_constraints.sql"
    assert mig_path.exists()
    mig_sql = mig_path.read_text(encoding="utf-8")
    mig_upper = " ".join(mig_sql.upper().split())

    assert "ADD CONSTRAINT GUILDS_NAME_KEY UNIQUE (NAME)" in mig_upper
    assert "CREATE UNIQUE INDEX IF NOT EXISTS IDX_GUILDS_NAME_LOWER_UNIQ ON PUBLIC.GUILDS" in mig_upper
    assert "CREATE OR REPLACE FUNCTION PUBLIC.ENSURE_GUILD_ID" in mig_upper
    assert "DELETE FROM PUBLIC.GUILDS" not in mig_upper
    assert "__DUPLICATE_" in mig_upper

    schema_upper = " ".join(setup_supabase_schema.SCHEMA_SQL.upper().split())
    assert "NAME TEXT NOT NULL UNIQUE" in schema_upper
    assert "ADD CONSTRAINT GUILDS_NAME_KEY UNIQUE (NAME)" in schema_upper
