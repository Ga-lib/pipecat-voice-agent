import asyncio

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import main
import sessions

ORIGIN = {"Origin": "http://testserver"}


class FakeAgent:
    crash = stubborn = False
    reason = "ended"

    zones = []

    def __init__(self, websocket, max_seconds, timezone):
        self.zones.append(timezone)
        self.done = asyncio.Event()

    async def run(self):
        if self.crash:
            raise RuntimeError("raw detail")
        await self.done.wait()

    async def stop(self):
        if not self.stubborn:
            self.done.set()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "load_agent", lambda: FakeAgent)
    monkeypatch.setattr(sessions, "load_agent", lambda: FakeAgent)
    with TestClient(main.app) as test_client:
        yield test_client


def first_answer(client, message, headers=ORIGIN):
    with client.websocket_connect("/api/talk", headers=headers) as socket:
        socket.send_text(message)
        return socket.receive_json()


def test_health_is_public_and_reports_setup(client, monkeypatch):
    data = client.get("/health").json()
    assert (data["service"], data["configured"], data["active_sessions"]) == ("voiceforge", True, 0)
    monkeypatch.delenv("GOOGLE_API_KEY")
    assert client.get("/health").json()["configured"] is False


def test_page_has_strict_headers_and_no_inline_code(client):
    response = client.get("/")
    policy = response.headers["content-security-policy"]
    assert "unsafe" not in policy and "http" not in policy
    assert "microphone=(self)" in response.headers["permissions-policy"]
    assert "<style" not in response.text and "<script>" not in response.text
    for asset in ("app.js", "styles.css"):
        assert f"/static/{asset}" in response.text
    for asset in ("app.js", "styles.css", "capture.js", "icon.svg"):
        assert client.get(f"/static/{asset}").status_code == 200


@pytest.mark.parametrize("origin", [{}, {"Origin": "https://evil.test"}, {"Origin": "http://testserver.evil.test"}])
def test_other_websites_cannot_connect(client, origin):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/talk", headers=origin):
        pass


@pytest.mark.parametrize("message", ["{", "[]", "{}", '"text"'])
def test_malformed_sign_in(client, message):
    assert first_answer(client, message)["detail"] == "Sign in first."


def test_password_is_needed(client, monkeypatch):
    assert first_answer(client, '{"password": "wrong"}')["detail"] == "Wrong app password."
    assert first_answer(client, '{"password": "pässword"}')["detail"] == "Wrong app password."
    monkeypatch.delenv("APP_PASSWORD")
    assert "not configured" in first_answer(client, '{"password": ""}')["detail"]


def test_repeated_wrong_passwords_are_blocked_per_client(client):
    def attempt(password, address):
        return first_answer(client, f'{{"password": "{password}"}}', {**ORIGIN, "CF-Connecting-IP": address})
    for _ in range(8):
        attempt("wrong", "203.0.113.1")
    assert "Too many" in attempt("test-password", "203.0.113.1")["detail"]


def test_missing_key_is_named(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY")
    assert "GOOGLE_API_KEY" in first_answer(client, '{"password": "test-password"}')["detail"]


def test_crash_is_reported_safely_and_frees_the_slot(client, monkeypatch):
    monkeypatch.setattr(FakeAgent, "crash", True)
    with client.websocket_connect("/api/talk", headers=ORIGIN) as socket:
        socket.send_text('{"password": "test-password"}')
        assert socket.receive_json() == {"type": "ready", "expires_in": 900}
        assert "raw detail" not in socket.receive_json()["detail"]
    assert client.get("/health").json()["active_sessions"] == 0


@pytest.mark.parametrize("stubborn", [False, True])
async def test_shutdown_ends_the_conversation(monkeypatch, stubborn):
    class Socket:
        async def send_json(self, data):
            pass
    monkeypatch.setattr(sessions, "load_agent", lambda: FakeAgent)
    monkeypatch.setattr(sessions, "STOP_SECONDS", 0.05)
    monkeypatch.setattr(FakeAgent, "stubborn", stubborn)
    manager = sessions.SessionManager()
    await manager.close()
    talking = asyncio.create_task(manager.talk(Socket(), "UTC"))
    while manager._task is None:
        await asyncio.sleep(0.01)
    await manager.close()
    async with asyncio.timeout(2):
        assert await talking == "ended"
    assert not manager.active


@pytest.mark.parametrize("value,expected", [("30", 60), ("600", 600), ("99999", 3600), ("abc", 900)])
def test_time_limit_is_bounded(monkeypatch, value, expected):
    monkeypatch.setenv("SESSION_MAX_SECONDS", value)
    assert sessions.max_seconds() == expected


@pytest.mark.parametrize("sent,used", [
    ('"Asia/Dhaka"', "Asia/Dhaka"),
    ('"Mars/Base"', "UTC"),
    ('"../../etc/passwd"', "UTC"),
    ("null", "UTC"),
    ('""', "UTC"),
])
def test_time_zone_comes_from_the_browser(client, monkeypatch, sent, used):
    monkeypatch.setattr(FakeAgent, "crash", True)
    monkeypatch.setattr(FakeAgent, "zones", [])
    first_answer(client, f'{{"password": "test-password", "timezone": {sent}}}')
    assert FakeAgent.zones == [used]
