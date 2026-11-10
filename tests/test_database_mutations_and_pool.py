import sqlite3
import threading
import pytest
import database
import db
from db.connection import (
    DatabaseError,
    DatabaseMutationError,
    execute_mutation,
    get_thread_sqlite_connection,
    close_thread_sqlite_connection,
)


@pytest.fixture(autouse=True)
def cleanup_thread_conn():
    yield
    close_thread_sqlite_connection()


def test_execute_mutation_insert_and_lastrowid(tmp_path, monkeypatch):
    test_db = tmp_path / "test_mutation.db"
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: str(test_db))
    close_thread_sqlite_connection()

    # Create table
    database.execute_query(
        "CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);",
        commit=True
    )

    row_id = execute_mutation(
        "INSERT INTO items (name) VALUES (?);",
        ("Excalibur",),
        return_lastrowid=True
    )
    assert row_id == 1

    # Verify persistence
    row = database.execute_query("SELECT * FROM items WHERE id = ?", (1,), fetch_one=True)
    assert row is not None
    assert row["name"] == "Excalibur"


def test_execute_mutation_update_and_rowcount(tmp_path, monkeypatch):
    test_db = tmp_path / "test_mutation.db"
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: str(test_db))
    close_thread_sqlite_connection()

    database.execute_query(
        "CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, qty INTEGER);",
        commit=True
    )
    execute_mutation("INSERT INTO items (name, qty) VALUES (?, ?);", ("Potion", 10))
    execute_mutation("INSERT INTO items (name, qty) VALUES (?, ?);", ("Potion", 20))

    affected = execute_mutation("UPDATE items SET qty = ? WHERE name = ?;", (99, "Potion"))
    assert affected == 2

    rows = database.execute_query("SELECT qty FROM items WHERE name = ?", ("Potion",), fetch_all=True)
    assert len(rows) == 2
    assert all(r["qty"] == 99 for r in rows)


def test_execute_mutation_raises_and_rolls_back_on_constraint_violation(tmp_path, monkeypatch):
    test_db = tmp_path / "test_mutation.db"
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: str(test_db))
    close_thread_sqlite_connection()

    database.execute_query(
        "CREATE TABLE unique_members (id INTEGER PRIMARY KEY, ign TEXT NOT NULL UNIQUE);",
        commit=True
    )
    execute_mutation("INSERT INTO unique_members (id, ign) VALUES (?, ?);", (1, "KnightA"))

    with pytest.raises(DatabaseMutationError) as exc_info:
        execute_mutation("INSERT INTO unique_members (id, ign) VALUES (?, ?);", (2, "KnightA"))

    assert "UNIQUE constraint failed" in str(exc_info.value)
    assert issubclass(DatabaseMutationError, DatabaseError)

    # Verify only the first row exists
    rows = database.execute_query("SELECT * FROM unique_members;", fetch_all=True)
    assert len(rows) == 1
    assert rows[0]["id"] == 1


def test_execute_mutation_raises_on_syntax_error(tmp_path, monkeypatch):
    test_db = tmp_path / "test_mutation.db"
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: str(test_db))
    close_thread_sqlite_connection()

    with pytest.raises(DatabaseMutationError):
        execute_mutation("INSERT INTO non_existent_table_xyz VALUES (1, 2);")


def test_thread_local_connection_reuse_and_isolation(tmp_path, monkeypatch):
    test_db = tmp_path / "test_thread.db"
    monkeypatch.setattr("db.connection.get_sqlite_db_path", lambda: str(test_db))
    close_thread_sqlite_connection()

    # Same thread must return the identical connection instance
    conn1 = get_thread_sqlite_connection()
    conn2 = get_thread_sqlite_connection()
    assert conn1 is conn2

    other_thread_conn = []

    def worker():
        c = get_thread_sqlite_connection()
        other_thread_conn.append(c)
        close_thread_sqlite_connection()

    t = threading.Thread(target=worker)
    t.start()
    t.join()

    # Different thread must receive its own connection instance
    assert len(other_thread_conn) == 1
    assert other_thread_conn[0] is not conn1

    # Closing connection on main thread resets it
    close_thread_sqlite_connection()
    conn3 = get_thread_sqlite_connection()
    assert conn3 is not conn1
