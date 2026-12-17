from typer.testing import CliRunner

from dbbackup.cli import app
from dbbackup.config import DbType
from dbbackup.manifest import write_manifest

runner = CliRunner()


def make_backup(folder, name, database="shop", content=b"x" * 2048):
    path = folder / name
    path.write_bytes(content)
    write_manifest(path, db_type=DbType.postgres, database=database)


def test_lists_backups_oldest_first(tmp_path):
    make_backup(tmp_path, "shop_full_1.dump")
    make_backup(tmp_path, "shop_full_2.dump")
    result = runner.invoke(app, ["list", "--folder", str(tmp_path)])
    assert result.exit_code == 0
    assert result.output.index("shop_full_1.dump") < result.output.index("shop_full_2.dump")
    assert "full" in result.output and "2.0 KB" in result.output
    assert "2 backups, 4.0 KB in total." in result.output
P

def test_database_filter(tmp_path):
    make_backup(tmp_path, "shop_full_1.dump")
    make_backup(tmp_path, "crm_full_1.dump", database="crm")
    result = runner.invoke(app, ["list", "--folder", str(tmp_path), "--database", "crm"])
    assert "crm_full_1.dump" in result.output
    assert "shop_full_1.dump" not in result.output


def test_backup_without_manifest_is_not_listed(tmp_path):
    (tmp_path / "old.dump").write_bytes(b"x")
    result = runner.invoke(app, ["list", "--folder", str(tmp_path)])
    assert result.exit_code == 0
    assert "No backups with a manifest found." in result.output


def test_missing_folder_fails(tmp_path):
    result = runner.invoke(app, ["list", "--folder", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "Folder not found" in result.output