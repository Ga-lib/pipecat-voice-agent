import pytest
from test_api import ORIGIN, FakeAgent, client, first_answer  # noqa: F401

import demo


@pytest.fixture(autouse=True)
def demo_on(monkeypatch):
    monkeypatch.setenv("DEMO_DAILY_LIMIT", "4")
    monkeypatch.setattr(FakeAgent, "zones", [])


def try_demo(client, address="203.0.113.1"):  # noqa: F811
    return first_answer(client, '{"demo": true}', {**ORIGIN, "CF-Connecting-IP": address})


def test_visitors_get_one_minute_without_a_password(client):  # noqa: F811
    assert client.get("/health").json()["demo"] is True
    assert try_demo(client) == {"type": "ready", "expires_in": 60}


@pytest.mark.parametrize("message", ['{"demo": false}', '{"demo": "true"}', '{"demo": 1}'])
def test_only_a_real_demo_request_skips_the_password(client, message):  # noqa: F811
    assert first_answer(client, message)["detail"] == "Sign in first."


@pytest.mark.parametrize("value", ["0", "-5", "abc"])
def test_demo_is_off_unless_it_is_set_up(client, monkeypatch, value):  # noqa: F811
    monkeypatch.setenv("DEMO_DAILY_LIMIT", value)
    assert client.get("/health").json()["demo"] is False
    assert "limit" in try_demo(client)["detail"]


def test_each_visitor_and_the_whole_day_have_a_limit(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(FakeAgent, "crash", True)
    assert [try_demo(client)["type"] for _ in range(4)] == ["ready"] * 3 + ["error"]
    assert [try_demo(client, "203.0.113.2")["type"] for _ in range(2)] == ["ready", "error"]
    monkeypatch.setattr(demo.time, "time", lambda: 86400 * 40000)
    assert try_demo(client)["type"] == "ready"


def test_the_owner_ends_a_running_demo_but_a_visitor_waits(client):  # noqa: F811
    with client.websocket_connect("/api/talk", headers=ORIGIN) as visitor:
        visitor.send_text('{"demo": true}')
        assert visitor.receive_json()["type"] == "ready"
        assert "already running" in try_demo(client)["detail"]
        with client.websocket_connect("/api/talk", headers=ORIGIN) as owner:
            owner.send_text('{"password": "test-password"}')
            assert owner.receive_json() == {"type": "ready", "expires_in": 900}
            assert visitor.receive_json() == {"type": "ended", "reason": "ended"}
            assert "already running" in try_demo(client)["detail"]
