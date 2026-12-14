import os
from pathlib import Path

from typer.testing import CliRunner

from dbbackup.cli import app
from dbbackup.config import DbType
from dbbackup.manifest import write_manifest

runner = CliRunner()


def make_full(folder, name, database="shop"):
    path = folder / name
    path.write_bytes(b"x" * 10)
    write_manifest(path, db_type=DbType.postgres, database=database)


def three_fulls(folder):
    for n in (1, 2, 3):
        make_full(folder, f"shop_full_{n}.dump")


def test_dry_run_is_the_default(tmp_path):
    three_fulls(tmp_path)
    result = runner.invoke(app, ["prune", "--keep-full", "1", "--folder", str(tmp_path)])
    assert result.exit_code == 0
    assert "Dry run: 2 backups" in result.output
    assert "Delete  shop_full_1.dump" in result.output
    assert (tmp_path / "shop_full_1.dump").exists()


def test_yes_deletes_and_is_logged(tmp_path):
    three_fulls(tmp_path)
    result = runner.invoke(app, ["prune", "--keep-full", "1", "--folder", str(tmp_path), "--yes"])
    assert result.exit_code == 0
    assert "Deleted 2 backups" in result.output
    left = sorted(p.name for p in tmp_path.glob("*.dump"))
    assert left == ["shop_full_3.dump"]
    log = Path(os.environ["DBBACKUP_LOG_FILE"]).read_text(encoding="utf-8")
    assert "prune finished" in log and "status=success" in log and "deleted=2" in log


def test_nothing_to_delete(tmp_path):
    three_fulls(tmp_path)
    result = runner.invoke(app, ["prune", "--keep-full", "5", "--folder", str(tmp_path)])
    assert result.exit_code == 0
    assert "Nothing to delete." in result.output


def test_database_filter(tmp_path):
    three_fulls(tmp_path)
    make_full(tmp_path, "crm_full_1.dump", database="crm")
    make_full(tmp_path, "crm_full_2.dump", database="crm")
    result = runner.invoke(
        app, ["prune", "--keep-full", "1", "--folder", str(tmp_path), "--database", "crm", "--yes"])
    assert result.exit_code == 0
    assert not (tmp_path / "crm_full_1.dump").exists()
    assert (tmp_path / "shop_full_1.dump").exists()


def test_keep_zero_fails(tmp_path):
    result = runner.invoke(app, ["prune", "--keep-full", "0", "--folder", str(tmp_path)])
    assert result.exit_code == 2
    assert "--keep-full" in result.output


def test_missing_folder_fails(tmp_path):
    result = runner.invoke(app, ["prune", "--keep-full", "1", "--folder", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "Folder not found" in result.output