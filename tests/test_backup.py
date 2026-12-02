import subprocess
from pathlib import Path

import pytest

from dbbackup import backup
from dbbackup.backup import BackupError, format_size, run_backup
from dbbackup.config import ConnectionConfig, DbType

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