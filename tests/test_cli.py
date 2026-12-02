from typer.testing import CliRunner

from dbbackup.cli import app

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in ("backup", "restore", "test-connection"):
        assert name in result.output

def test_backup_runs_with_valid_input(monkeypatch, tmp_path):
    fake_file = tmp_path / "shop_full.dump"
    fake_file.write_bytes(b"data")
    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_backup", lambda cfg, out: fake_file)
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 0
    assert "Backing up 'shop' (postgres)" in result.output
    assert "Backup complete" in result.output


def test_backup_failure_exits_with_1(monkeypatch):
    from dbbackup.backup import BackupError

    def boom(cfg, out):
        raise BackupError("disk full")

    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_backup", boom)
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 1

def test_invalid_db_type_is_rejected():
    result = runner.invoke(app, ["backup", "--db-type", "oracle", "--database", "shop"])
    assert result.exit_code != 0


def test_missing_database_is_rejected():
    result = runner.invoke(app, ["backup", "--db-type", "mysql"])
    assert result.exit_code != 0

def test_test_connection_success(monkeypatch):
    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    result = runner.invoke(app, ["test-connection", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 0
    assert "Connection OK" in result.output


def test_test_connection_failure_exits_with_1(monkeypatch):
    from dbbackup.connection import ConnectionTestError

    def boom(cfg):
        raise ConnectionTestError("nope")

    monkeypatch.setattr("dbbackup.cli.check_connection", boom)
    result = runner.invoke(app, ["test-connection", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 1

def test_restore_dry_run_prints_items(monkeypatch):
    monkeypatch.setattr("dbbackup.cli.run_restore", lambda cfg, f, t, d: ["216; 1259 1 TABLE public customers postgres"])
    result = runner.invoke(
        app, ["restore", "--db-type", "postgres", "--database", "shop", "--file", "x.dump", "--dry-run"]
    )
    assert result.exit_code == 0
    assert "Dry run: 1 items" in result.output


def test_restore_failure_exits_with_1(monkeypatch):
    from dbbackup.restore import RestoreError

    def boom(cfg, f, t, d):
        raise RestoreError("bad file")

    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_restore", boom)
    result = runner.invoke(app, ["restore", "--db-type", "postgres", "--database", "shop", "--file", "x.dump"])
    assert result.exit_code == 1    