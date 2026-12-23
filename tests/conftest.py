import pytest

import security


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    for name in ("GEMINI_LIVE_MODEL", "GEMINI_VOICE", "SESSION_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_PASSWORD", "test-password")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("DAILY_API_KEY", "test-daily-key")
    security._failures.clear()
