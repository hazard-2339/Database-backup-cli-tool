from typer.testing import CliRunner

from dbbackup.cli import app

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in ("backup", "restore", "test-connection"):
        assert name in result.output


def test_backup_runs_with_valid_input():
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 0
    assert "Backing up 'shop' (postgres)" in result.output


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