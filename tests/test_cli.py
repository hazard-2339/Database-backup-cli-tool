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
    assert "Dry run: 1 item would" in result.output


def test_restore_failure_exits_with_1(monkeypatch):
    from dbbackup.restore import RestoreError

    def boom(cfg, f, t, d):
        raise RestoreError("bad file")

    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_restore", boom)
    result = runner.invoke(app, ["restore", "--db-type", "postgres", "--database", "shop", "--file", "x.dump"])
    assert result.exit_code == 1


class FakeStorage:
    def __init__(self, fail_upload=False):
        self.fail_upload = fail_upload
        self.uploaded = []

    def check(self):
        pass

    def upload(self, path):
        from dbbackup.storage import StorageError

        if self.fail_upload:
            raise StorageError("network down")
        self.uploaded.append(path)
        return f"s3://bucket/{path.name}"


def _fake_backup(monkeypatch, tmp_path):
    fake_file = tmp_path / "shop_full.dump"
    fake_file.write_bytes(b"data")
    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_backup", lambda cfg, out: fake_file)


def test_backup_to_s3_requires_a_bucket():
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop", "--storage", "s3"])
    assert result.exit_code == 2


def test_backup_to_s3_uploads_the_file(monkeypatch, tmp_path):
    _fake_backup(monkeypatch, tmp_path)
    storage = FakeStorage()
    monkeypatch.setattr("dbbackup.cli.get_storage", lambda kind, bucket, prefix: storage)
    result = runner.invoke(
        app, ["backup", "--db-type", "postgres", "--database", "shop", "--storage", "s3", "--bucket", "b"]
    )
    assert result.exit_code == 0
    assert "Uploaded to s3://bucket/shop_full.dump" in result.output
    assert len(storage.uploaded) == 1


def test_failed_upload_keeps_local_backup_and_exits_1(monkeypatch, tmp_path):
    _fake_backup(monkeypatch, tmp_path)
    monkeypatch.setattr("dbbackup.cli.get_storage", lambda kind, bucket, prefix: FakeStorage(fail_upload=True))
    result = runner.invoke(
        app, ["backup", "--db-type", "postgres", "--database", "shop", "--storage", "s3", "--bucket", "b"]
    )
    assert result.exit_code == 1
    assert "still saved locally" in result.output


def _read_log():
    import os
    from pathlib import Path

    return Path(os.environ["DBBACKUP_LOG_FILE"]).read_text(encoding="utf-8")


def test_backup_is_logged_and_never_logs_the_password(monkeypatch, tmp_path):
    _fake_backup(monkeypatch, tmp_path)
    monkeypatch.setenv("DB_PASSWORD", "supersecret123")
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 0
    text = _read_log()
    assert "backup finished" in text and "status=success" in text and "database=shop" in text
    assert "supersecret123" not in text


def test_failed_backup_is_logged_as_an_error(monkeypatch):
    from dbbackup.backup import BackupError

    def boom(cfg, out):
        raise BackupError("disk full")

    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_backup", boom)
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 1
    text = _read_log()
    assert "| ERROR |" in text and "status=failed" in text and "BackupError: disk full" in text


def test_backup_sends_slack_messages(monkeypatch, tmp_path):
    _fake_backup(monkeypatch, tmp_path)
    sent = []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/abc")
    monkeypatch.setattr("dbbackup.tracking.send_slack", lambda url, text: sent.append(text))
    runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert len(sent) == 1 and "Backup succeeded" in sent[0] and "database: shop" in sent[0]


def test_slack_outage_does_not_change_the_exit_code(monkeypatch, tmp_path):
    from dbbackup.notify import NotificationError

    def down(url, text):
        raise NotificationError("Could not reach Slack.")

    _fake_backup(monkeypatch, tmp_path)
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/abc")
    monkeypatch.setattr("dbbackup.tracking.send_slack", down)
    result = runner.invoke(app, ["backup", "--db-type", "postgres", "--database", "shop"])
    assert result.exit_code == 0
    assert "Warning: Slack notification failed" in result.output


def test_real_restore_is_notified_but_a_dry_run_is_not(monkeypatch):
    sent = []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/abc")
    monkeypatch.setattr("dbbackup.tracking.send_slack", lambda url, text: sent.append(text))
    monkeypatch.setattr("dbbackup.cli.check_connection", lambda cfg: None)
    monkeypatch.setattr("dbbackup.cli.run_restore", lambda cfg, f, t, d: ["216; 1259 1 TABLE public customers postgres"])
    base = ["restore", "--db-type", "postgres", "--database", "shop", "--file", "x.dump"]
    runner.invoke(app, base + ["--dry-run"])
    assert sent == []
    runner.invoke(app, base)
    assert len(sent) == 1 and "Restore succeeded" in sent[0] and "items: 1" in sent[0]
