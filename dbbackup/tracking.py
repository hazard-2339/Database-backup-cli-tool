import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

import typer

from dbbackup.logger import LOGGER_NAME
from dbbackup.notify import send_slack, webhook_from_env


@dataclass
class Operation:
    name: str
    details: dict = field(default_factory=dict)
    status: str = "running"
    error: str = ""
    error_type: str = ""
    started: datetime = None
    ended: datetime = None
    duration: float = 0.0


def one_line(text) -> str:
    return " / ".join(part.strip() for part in str(text).splitlines() if part.strip())


def fmt(value) -> str:
    text = one_line(value)
    if not text or any(ch in text for ch in ' |"'):
        return json.dumps(text)
    return text


def describe(op: Operation) -> str:
    parts = [
        f"status={op.status}",
        f"started={op.started.isoformat(timespec='seconds')}",
        f"ended={op.ended.isoformat(timespec='seconds')}",
        f"duration={op.duration:.2f}s",
    ]
    parts += [f"{key}={fmt(value)}" for key, value in op.details.items()]
    if op.error:
        message = f"{op.error_type}: {op.error}"
        parts.append(f"error={fmt(message)}")
    return " | ".join(parts)


def format_message(op: Operation) -> str:
    ok = op.status == "success"
    icon = ":white_check_mark:" if ok else ":x:"
    verb = "succeeded" if ok else "FAILED"
    lines = [f"{icon} *{op.name.capitalize()} {verb}*"]
    lines += [f"• {key}: {one_line(value)}" for key, value in op.details.items()]
    lines.append(f"• duration: {op.duration:.2f}s")
    if not ok:
        lines.append(f"• error: {op.error}")
    return "\n".join(lines)


def _notify(op: Operation, logger: logging.Logger) -> None:
    webhook = webhook_from_env()
    if not webhook:
        return
    try:
        send_slack(webhook, format_message(op))
    except Exception as error:  # a failed notification must never turn a good backup into a failure
        problem = str(error) if type(error).__name__ == "NotificationError" else (
            f"unexpected error ({type(error).__name__})"
        )
        logger.warning("slack notification failed | %s", one_line(problem))
        typer.echo(f"Warning: Slack notification failed: {problem}", err=True)
    else:
        logger.info("slack notification sent")


@contextmanager
def tracked(name: str, **details):
    logger = logging.getLogger(LOGGER_NAME)
    op = Operation(name=name, details=dict(details), started=datetime.now().astimezone())
    began = time.monotonic()
    start_details = " | ".join(f"{key}={fmt(value)}" for key, value in op.details.items())
    logger.info("%s started | started=%s | %s", name, op.started.isoformat(timespec="seconds"), start_details)
    try:
        yield op
        op.status = "success"
    except BaseException as error:
        op.status = "failed"
        op.error = one_line(error) or type(error).__name__
        op.error_type = type(error).__name__
        raise
    finally:
        op.ended = datetime.now().astimezone()
        op.duration = time.monotonic() - began
        level = logging.INFO if op.status == "success" else logging.ERROR
        logger.log(level, "%s finished | %s", name, describe(op))
        _notify(op, logger)