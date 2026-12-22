from fastapi.testclient import TestClient
import main

client = TestClient(main.app)


def test_health_is_public():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "voiceforge"


def test_session_requires_password(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    response = client.post("/api/session", json={"display_name": "Guest"})
    assert response.status_code == 401


def test_session_reports_missing_credentials(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "secret")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("DAILY_API_KEY", raising=False)
    response = client.post("/api/session", headers={"X-App-Password": "secret"},
                           json={"display_name": "Guest"})
    assert response.status_code == 503
    assert "GOOGLE_API_KEY" in response.json()["detail"]


def test_home_serves_voice_interface():
    response = client.get("/")
    assert response.status_code == 200
    assert "VoiceForge" in response.text
