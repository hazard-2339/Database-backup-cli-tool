import gzip
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from dbbackup import backup

from dbbackup.backup import BackupError, format_size, reserve_backup_path, run_backup

from dbbackup.config import ConnectionConfig, DbType

from dbbackup.config import BackupType, ConnectionConfig, DbType

from dbbackup.manifest import manifest_path, read_manifest, sha256_file
CFG = ConnectionConfig(db_type=DbType.postgres, database="shop", user="postgres", password="x")


def fake_pg_dump(returncode=0, stderr=""):
    """Stand-in for subprocess.run that writes the file pg_dump would have written."""

    def _fake(cmd, **kwargs):
        target = Path(cmd[cmd.index("-f") + 1])
        target.write_bytes(b"fake dump data")
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    return _fake


def test_success_creates_only_the_final_file(monkeypatch, tmp_path):
    monkeypatch.setattr(backup.subprocess, "run", fake_pg_dump())
    path = run_backup(CFG, tmp_path)
    assert path.exists()
    assert path.name.startswith("shop_full_") and path.suffix == ".dump"
    assert list(tmp_path.glob("*.partial")) == []


def test_failure_leaves_no_files_behind(monkeypatch, tmp_path):
    monkeypatch.setattr(backup.subprocess, "run", fake_pg_dump(1, "pg_dump: error: boom"))
    with pytest.raises(BackupError, match="boom"):
        run_backup(CFG, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_pg_dump_not_installed(monkeypatch, tmp_path):
    def missing(cmd, **kwargs):
        raise FileNotFoundError()
    monkeypatch.setattr(backup.subprocess, "run", missing)
    with pytest.raises(BackupError, match="was not found"):
        run_backup(CFG, tmp_path)
    assert list(tmp_path.iterdir()) == []  # the reserved name was released again
        


def test_missing_output_folder_is_created(monkeypatch, tmp_path):
    monkeypatch.setattr(backup.subprocess, "run", fake_pg_dump())
    target = tmp_path / "a" / "b"
    run_backup(CFG, target)
    assert target.is_dir()


def test_unsupported_database_type(tmp_path):
    cfg = ConnectionConfig(db_type=DbType.mysql, database="d")
    with pytest.raises(BackupError, match="not implemented yet"):
        run_backup(cfg, tmp_path)


def test_format_size():
    assert format_size(500) == "500.0 B"
    assert format_size(2048) == "2.0 KB"
    assert format_size(5 * 1024 * 1024) == "5.0 MB"

def test_two_backups_in_the_same_second_do_not_overwrite_each_other(monkeypatch, tmp_path):
    class FixedClock:
        @staticmethod
        def now():
            return datetime(2026, 12, 5, 17, 20, 48)

    monkeypatch.setattr(backup, "datetime", FixedClock)
    monkeypatch.setattr(backup.subprocess, "run", fake_pg_dump())
    first = run_backup(CFG, tmp_path)
    second = run_backup(CFG, tmp_path)
    assert first != second and first.exists() and second.exists()
    assert first.name == "shop_full_2026-12-05_172048.dump"
    assert second.name == "shop_full_2026-12-05_172048_2.dump"


def test_runs_starting_at_the_same_moment_get_different_names(monkeypatch, tmp_path):
    class FixedClock:
        @staticmethod
        def now():
            return datetime(2026, 12, 5, 17, 20, 48)

    monkeypatch.setattr(backup, "datetime", FixedClock)
    final1, partial1 = reserve_backup_path(CFG, tmp_path)
    final2, partial2 = reserve_backup_path(CFG, tmp_path)  # the first run has not finished yet
    assert final1 != final2
    assert partial1.exists() and partial2.exists()


def test_unusable_output_folder_gives_a_clear_error(tmp_path):
    not_a_folder = tmp_path / "file.txt"
    not_a_folder.write_text("x")
    with pytest.raises(BackupError, match="Cannot use the output folder"):
        run_backup(CFG, not_a_folder / "backups")    



def test_backup_writes_a_manifest(monkeypatch, tmp_path):
    monkeypatch.setattr(backup.subprocess, "run", fake_pg_dump())
    path = run_backup(CFG, tmp_path)
    manifest = read_manifest(path)
    assert manifest_path(path).exists()
    assert manifest.file == path.name
    assert manifest.database == "shop"
    assert manifest.backup_type == BackupType.full
    assert manifest.size == path.stat().st_size
    assert manifest.sha256 == sha256_file(path)


def test_manifest_write_failure_is_a_backup_error(monkeypatch, tmp_path):
    def disk_full(*args, **kwargs):
        raise OSError("No space left on device")
    monkeypatch.setattr(backup.subprocess, "run", fake_pg_dump())
    monkeypatch.setattr(backup, "write_manifest", disk_full)
    with pytest.raises(BackupError, match="manifest could not be written"):
        run_backup(CFG, tmp_path)


def make_sqlite(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.executemany("INSERT INTO customers (name) VALUES (?)", [("Amina",), ("Brian",)])
    conn.commit()
    conn.close()


def sqlite_cfg(path):
    return ConnectionConfig(db_type=DbType.sqlite, database=str(path))


def test_sqlite_backup_is_compressed_and_restorable(tmp_path):
    db = tmp_path / "data" / "shop.db"
    db.parent.mkdir()
    make_sqlite(db)
    path = run_backup(sqlite_cfg(db), tmp_path / "backups")
    assert path.name.startswith("shop_full_") and path.name.endswith(".sqlite.gz")
    assert list(path.parent.glob("*.partial")) == []

    copy = tmp_path / "copy.db"
    copy.write_bytes(gzip.decompress(path.read_bytes()))
    conn = sqlite3.connect(copy)
    assert conn.execute("SELECT name FROM customers ORDER BY id").fetchall() == [("Amina",), ("Brian",)]
    conn.close()


def test_sqlite_backup_has_a_manifest_named_by_label(tmp_path):
    db = tmp_path / "shop.db"
    make_sqlite(db)
    path = run_backup(sqlite_cfg(db), tmp_path / "backups")
    manifest = read_manifest(path)
    assert manifest.db_type == DbType.sqlite
    assert manifest.database == "shop"
    assert manifest.sha256 == sha256_file(path)


def test_sqlite_source_is_not_modified(tmp_path):
    db = tmp_path / "shop.db"
    make_sqlite(db)
    before = db.read_bytes()
    run_backup(sqlite_cfg(db), tmp_path / "backups")
    assert db.read_bytes() == before


def test_missing_sqlite_file_creates_nothing(tmp_path):
    out = tmp_path / "backups"
    with pytest.raises(BackupError, match="file not found"):
        run_backup(sqlite_cfg(tmp_path / "nope.db"), out)
    assert not out.exists()
    assert not (tmp_path / "nope.db").exists()


def test_file_that_is_not_a_database_leaves_no_backup(tmp_path):
    db = tmp_path / "notes.db"
    db.write_text("this is just text, not a database " * 10)
    out = tmp_path / "backups"
    with pytest.raises(BackupError, match="SQLite backup failed"):
        run_backup(sqlite_cfg(db), out)
    assert list(out.iterdir()) == []
