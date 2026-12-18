import sqlite3
import subprocess
import pytest

from dbbackup import connection
from dbbackup.config import ConnectionConfig, DbType
from dbbackup.connection import ConnectionTestError, check_connection

CFG = ConnectionConfig(db_type=DbType.postgres, database="shop", user="postgres", password="x")


def fake_run(*results):
    """Return a replacement for subprocess.run that gives the listed results in order."""
    queue = list(results)

    def _fake(cmd, **kwargs):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        returncode, stderr = item
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    return _fake


def test_success(monkeypatch):
    monkeypatch.setattr(connection.subprocess, "run", fake_run((0, ""), (0, "")))
    check_connection(CFG)


def test_server_down(monkeypatch):
    monkeypatch.setattr(connection.subprocess, "run", fake_run((2, "")))
    with pytest.raises(ConnectionTestError, match="not accepting connections"):
        check_connection(CFG)


def test_wrong_password(monkeypatch):
    err = 'FATAL:  password authentication failed for user "postgres"'
    monkeypatch.setattr(connection.subprocess, "run", fake_run((0, ""), (2, err)))
    with pytest.raises(ConnectionTestError, match="Authentication failed"):
        check_connection(CFG)


def test_missing_database(monkeypatch):
    err = 'FATAL:  database "shop" does not exist'
    monkeypatch.setattr(connection.subprocess, "run", fake_run((0, ""), (2, err)))
    with pytest.raises(ConnectionTestError, match="does not exist"):
        check_connection(CFG)


def test_tool_not_installed(monkeypatch):
    monkeypatch.setattr(connection.subprocess, "run", fake_run(FileNotFoundError()))
    with pytest.raises(ConnectionTestError, match="was not found"):
        check_connection(CFG)


def test_timeout(monkeypatch):
    monkeypatch.setattr(
        connection.subprocess, "run", fake_run(subprocess.TimeoutExpired("psql", 15))
    )
    with pytest.raises(ConnectionTestError, match="timed out"):
        check_connection(CFG)


def test_unsupported_database_type():
    cfg = ConnectionConfig(db_type=DbType.mysql, database="d")
    with pytest.raises(ConnectionTestError, match="not implemented yet"):
        check_connection(cfg)



def make_sqlite(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.commit()
    conn.close()


def test_sqlite_database_is_accepted(tmp_path):
    db = tmp_path / "app.db"
    make_sqlite(db)
    check_connection(ConnectionConfig(db_type=DbType.sqlite, database=str(db)))


def test_sqlite_missing_file_is_not_created(tmp_path):
    db = tmp_path / "nope.db"
    with pytest.raises(ConnectionTestError, match="file not found"):
        check_connection(ConnectionConfig(db_type=DbType.sqlite, database=str(db)))
    assert not db.exists()


def test_sqlite_file_that_is_not_a_database(tmp_path):
    db = tmp_path / "notes.db"
    db.write_text("this is just text, not a database " * 10)
    with pytest.raises(ConnectionTestError, match="not a valid SQLite database"):
        check_connection(ConnectionConfig(db_type=DbType.sqlite, database=str(db)))