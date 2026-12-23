import pytest
from fastapi.testclient import TestClient

import main
from sessions import SessionError

AUTH = {"X-App-Password": "test-password"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "load_agent_factory", lambda: None)
    with TestClient(main.app) as test_client:
        yield test_client


def test_health_is_public_and_reports_setup(client, monkeypatch):
    data = client.get("/health").json()
    assert (data["service"], data["configured"], data["active_sessions"]) == ("voiceforge", True, 0)
    monkeypatch.delenv("DAILY_API_KEY")
    assert client.get("/health").json()["configured"] is False


def test_page_has_strict_headers_and_no_inline_code(client):
    response = client.get("/")
    policy = response.headers["content-security-policy"]
    assert "unsafe" not in policy and "wss://*.daily.co" in policy
    assert "microphone=(self)" in response.headers["permissions-policy"]
    assert "<style" not in response.text and "<script>" not in response.text
    for asset in ("app.js", "styles.css", "vendor/daily.js"):
        assert f"/static/{asset}" in response.text
        assert client.get(f"/static/{asset}").status_code == 200


@pytest.mark.parametrize("method,path", [
    ("post", "/api/session"), ("get", "/api/session/room"), ("post", "/api/session/room/end")])
def test_api_needs_the_password(client, monkeypatch, method, path):
    body = {} if method == "post" else None
    assert client.request(method, path, json=body).status_code == 401
    monkeypatch.delenv("APP_PASSWORD")
    assert client.request(method, path, json=body, headers=AUTH).status_code == 503


def test_repeated_wrong_passwords_are_blocked(client):
    codes = [client.post("/api/session", json={}, headers={"X-App-Password": "x"}).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]


def test_missing_keys_are_named(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY")
    response = client.post("/api/session", headers=AUTH, json={})
    assert response.status_code == 503 and "GOOGLE_API_KEY" in response.json()["detail"]


def test_session_routes(client, monkeypatch):
    async def start(name):
        return {"room_name": name}
    monkeypatch.setattr(main.app.state.sessions, "start", start)
    assert client.post("/api/session", headers=AUTH, json={"display_name": "W"}).json() == {"room_name": "W"}
    assert client.get("/api/session/room", headers=AUTH).json() == {"status": "unknown"}
    assert client.post("/api/session/room/end", headers=AUTH).status_code == 200

    async def busy(name):
        raise SessionError("Busy", 409)
    monkeypatch.setattr(main.app.state.sessions, "start", busy)
    response = client.post("/api/session", headers=AUTH, json={})
    assert (response.status_code, response.json()["detail"]) == (409, "Busy")


def test_large_bodies_are_refused(client):
    assert client.post("/api/session", headers=AUTH, content=b"x" * 10_001).status_code == 413
    assert client.post("/api/session", headers=AUTH, content=iter([b"x"])).status_code == 413
