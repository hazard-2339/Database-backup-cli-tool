import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

LOGGER_NAME = "dbbackup"
DEFAULT_LOG_FILE = "logs/dbbackup.log"


def log_file_path() -> Path:
    return Path(os.environ.get("DBBACKUP_LOG_FILE", DEFAULT_LOG_FILE))


def setup_logging() -> Optional[str]:
    """Send log records to a rotating file. Returns a problem description, or None if all is well."""
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    path = log_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    except OSError as error:
        logger.addHandler(logging.NullHandler())  # a broken log file must never stop a backup
        return f"{path}: {error.strerror or error}"
    handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
    logger.addHandler(handler)
    return None