import pytest

from dbbackup import tracking
from dbbackup.logger import log_file_path, setup_logging
from dbbackup.tracking import fmt, tracked


@pytest.fixture
def log():
    setup_logging()
    return lambda: log_file_path().read_text(encoding="utf-8")


def test_success_is_logged_with_times_duration_and_details(log):
    with tracked("backup", database="shop", port=5432) as op:
        op.details["size"] = "2.7 KB"
    text = log()
    assert "backup started" in text and "backup finished" in text
    for expected in ("status=success", "started=", "ended=", "duration=", "database=shop",
                     "port=5432", 'size="2.7 KB"'):
        assert expected in text
    assert "| INFO |" in text and "ERROR" not in text


def test_failure_is_logged_at_error_level_and_reraised(log):
    with pytest.raises(ValueError, match="boom"):
        with tracked("backup", database="shop"):
            raise ValueError("boom")
    text = log()
    assert "| ERROR |" in text
    assert "status=failed" in text and 'error="ValueError: boom"' in text


def test_multiline_errors_become_one_log_line(log):
    with pytest.raises(RuntimeError):
        with tracked("restore"):
            raise RuntimeError("first line\nsecond line")
    finished = [line for line in log().splitlines() if "finished" in line]
    assert len(finished) == 1 and "first line / second line" in finished[0]


def test_values_with_spaces_are_quoted():
    assert fmt("backups/my backup.dump") == '"backups/my backup.dump"'
    assert fmt("shop") == "shop"
    assert fmt("") == '""'


def test_slack_is_not_called_without_a_webhook(monkeypatch):
    calls = []
    monkeypatch.setattr(tracking, "send_slack", lambda url, text: calls.append(text))
    with tracked("backup"):
        pass
    assert calls == []


def test_slack_gets_a_success_message(monkeypatch, log):
    calls = []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/abc")
    monkeypatch.setattr(tracking, "send_slack", lambda url, text: calls.append((url, text)))
    with tracked("backup", database="shop"):
        pass
    (url, text), = calls
    assert url == "https://hooks.example/abc"
    assert "Backup succeeded" in text and "database: shop" in text and "duration:" in text
    assert "slack notification sent" in log()


def test_slack_gets_a_failure_message(monkeypatch):
    calls = []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/abc")
    monkeypatch.setattr(tracking, "send_slack", lambda url, text: calls.append(text))
    with pytest.raises(ValueError):
        with tracked("backup", database="shop"):
            raise ValueError("disk full")
    assert "Backup FAILED" in calls[0] and "error: disk full" in calls[0]


def test_slack_failure_never_breaks_the_operation(monkeypatch, log, capsys):
    from dbbackup.notify import NotificationError

    def broken(url, text):
        raise NotificationError("Could not reach Slack.")

    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/secret-token")
    monkeypatch.setattr(tracking, "send_slack", broken)
    with tracked("backup") as op:  # must not raise
        pass
    assert op.status == "success"
    assert "Slack notification failed: Could not reach Slack." in capsys.readouterr().err
    text = log()
    assert "slack notification failed" in text and "secret-token" not in text


def test_unexpected_notification_errors_do_not_leak_the_webhook(monkeypatch, log, capsys):
    def broken(url, text):
        raise ValueError(f"bad url {url}")

    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/secret-token")
    monkeypatch.setattr(tracking, "send_slack", broken)
    with tracked("backup"):
        pass
    assert "secret-token" not in capsys.readouterr().err
    assert "secret-token" not in log()