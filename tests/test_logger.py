import logging

from dbbackup.logger import LOGGER_NAME, log_file_path, setup_logging


def test_log_file_location_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("DBBACKUP_LOG_FILE", str(tmp_path / "custom.log"))
    assert log_file_path() == tmp_path / "custom.log"


def test_records_are_written_to_the_log_file(monkeypatch, tmp_path):
    target = tmp_path / "sub" / "app.log"
    monkeypatch.setenv("DBBACKUP_LOG_FILE", str(target))
    assert setup_logging() is None
    logging.getLogger(LOGGER_NAME).info("hello log")
    assert "| INFO | hello log" in target.read_text(encoding="utf-8")


def test_unwritable_log_location_does_not_crash(monkeypatch, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a folder")
    monkeypatch.setenv("DBBACKUP_LOG_FILE", str(blocker / "app.log"))
    problem = setup_logging()
    assert problem is not None and "blocker" in problem
    logging.getLogger(LOGGER_NAME).info("still fine")  # must not raise