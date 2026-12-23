"""Password check with a per-client limit on failed attempts."""
import hmac
import os
import time
from collections import defaultdict, deque

from fastapi.requests import HTTPConnection

MAX_FAILURES = 8
WINDOW_SECONDS = 300
MAX_CLIENTS = 5000

_failures = defaultdict(deque)


def client_id(connection: HTTPConnection):
    # Render sits behind Cloudflare, which always sets this header itself.
    return connection.headers.get("cf-connecting-ip") or (connection.client.host if connection.client else "unknown")


def _recent(client):
    attempts = _failures.get(client)
    if not attempts:
        return 0
    cutoff = time.monotonic() - WINDOW_SECONDS
    while attempts and attempts[0] < cutoff:
        attempts.popleft()
    if not attempts:
        del _failures[client]
        return 0
    return len(attempts)


def password_problem(connection: HTTPConnection, supplied: str):
    """Return why the password is refused, or None when it is right."""
    expected = os.getenv("APP_PASSWORD")
    if not expected:
        return "APP_PASSWORD is not configured on the server."
    client = client_id(connection)
    if _recent(client) >= MAX_FAILURES:
        return "Too many wrong passwords. Wait a few minutes."
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        if len(_failures) >= MAX_CLIENTS:
            _failures.clear()
        _failures[client].append(time.monotonic())
        return "Wrong app password."
    _failures.pop(client, None)
    return None
