import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from dbbackup.notify import NotificationError, send_slack, webhook_from_env


@pytest.fixture
def slack_server():
    """A tiny local web server that behaves like a Slack webhook."""
    received = []
    state = {"status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            received.append((self.headers["Content-Type"], json.loads(self.rfile.read(length))))
            self.send_response(state["status"])
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/services/T000/B000/XXXX", received, state
    server.shutdown()
    server.server_close()


def test_message_is_posted_as_json(slack_server):
    url, received, _ = slack_server
    send_slack(url, "hello Slack")
    assert received == [("application/json", {"text": "hello Slack"})]


def test_rejected_message_gives_a_clear_error(slack_server):
    url, _, state = slack_server
    state["status"] = 404
    with pytest.raises(NotificationError, match="HTTP 404"):
        send_slack(url, "x")


def test_unreachable_server_gives_a_clear_error():
    with pytest.raises(NotificationError, match="Could not reach Slack"):
        send_slack("http://127.0.0.1:9/hook", "x")


@pytest.mark.parametrize("bad", ["file:///etc/passwd", "ftp://host/x", "not-a-url", ""])
def test_only_http_addresses_are_accepted(bad):
    with pytest.raises(NotificationError, match="must start with https"):
        send_slack(bad, "x")


def test_error_messages_never_contain_the_webhook_address(slack_server):
    url, _, state = slack_server
    state["status"] = 500
    with pytest.raises(NotificationError) as info:
        send_slack(url, "x")
    assert "XXXX" not in str(info.value)


def test_webhook_is_read_from_the_environment(monkeypatch):
    assert webhook_from_env() == ""
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "  https://hooks.example/abc \n")
    assert webhook_from_env() == "https://hooks.example/abc"