import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlparse


class NotificationError(Exception):
    """A notification could not be sent. The message never contains the webhook address."""


def webhook_from_env() -> str:
    return os.environ.get("SLACK_WEBHOOK_URL", "").strip()


def send_slack(webhook_url: str, text: str) -> None:
    if urlparse(webhook_url).scheme not in ("http", "https"):
        raise NotificationError("The Slack webhook address must start with https://")
    request = urllib.request.Request(
        webhook_url,
        data=json.dumps({"text": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10):
            pass
    except urllib.error.HTTPError as error:
        raise NotificationError(
            f"Slack rejected the message (HTTP {error.code}). Check the webhook address."
        ) from None
    except ValueError:
        raise NotificationError("The Slack webhook address is not valid.") from None
    except OSError:
        raise NotificationError("Could not reach Slack. Check your internet connection.") from None