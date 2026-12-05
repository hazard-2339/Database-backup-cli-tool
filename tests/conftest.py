import logging

import pytest


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path_factory):
    """Keep tests away from real logs and real Slack, and release the log file afterwards."""
    log_dir = tmp_path_factory.mktemp("logs")
    monkeypatch.setenv("DBBACKUP_LOG_FILE", str(log_dir / "test.log"))
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    yield
    logger = logging.getLogger("dbbackup")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)