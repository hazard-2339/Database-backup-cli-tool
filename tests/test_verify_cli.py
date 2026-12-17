from typer.testing import CliRunner

from dbbackup.cli import app
from dbbackup.config import DbType
from dbbackup.manifest import write_manifest

runner = CliRunner()


def make_backup(folder, name, content=b"good data"):
    path = folder / name
    path.write_bytes(content)
    write_manifest(path, db_type=DbType.postgres, database="shop")
    return path


def test_intact_backups_pass(tmp_path):
    make_backup(tmp_path, "shop_full_1.dump")
    make_backup(tmp_path, "shop_full_2.dump")
    result = runner.invoke(app, ["verify", "--folder", str(tmp_path)])
    assert result.exit_code == 0
    assert result.output.count("OK") == 2
    assert "2 checked, 0 with problems." in result.output


def test_damaged_backup_is_reported_and_exits_1(tmp_path):
    make_backup(tmp_path, "shop_full_1.dump")
    bad = make_backup(tmp_path, "shop_full_2.dump")
    bad.write_bytes(b"bad! data")
    result = runner.invoke(app, ["verify", "--folder", str(tmp_path)])
    assert result.exit_code == 1
    assert "OK       shop_full_1.dump" in result.output
    assert "DAMAGED  shop_full_2.dump is damaged" in result.output
    assert "2 checked, 1 with problems." in result.output


def test_missing_backup_file_is_reported(tmp_path):
    gone = make_backup(tmp_path, "shop_full_1.dump")
    gone.unlink()
    result = runner.invoke(app, ["verify", "--folder", str(tmp_path)])
    assert result.exit_code == 1
    assert "MISSING  shop_full_1.dump" in result.output


def test_no_manifests(tmp_path):
    (tmp_path / "old.dump").write_bytes(b"x")
    result = runner.invoke(app, ["verify", "--folder", str(tmp_path)])
    assert result.exit_code == 0
    assert "No backups with a manifest found." in result.output


def test_missing_folder_fails(tmp_path):
    result = runner.invoke(app, ["verify", "--folder", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "Folder not found" in result.output