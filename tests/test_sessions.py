import asyncio

import aiohttp
import pytest
from aiohttp import web

import sessions
from sessions import SessionError, SessionManager


class FakeAgent:
    def __init__(self, room_url, token, max_seconds):
        self.args, self.failed, self.done = (room_url, token, max_seconds), False, asyncio.Event()
        self.stubborn = self.crash = False

    async def run(self):
        await self.done.wait()
        if self.crash:
            raise RuntimeError("boom")

    async def stop(self):
        if not self.stubborn:
            self.done.set()


@pytest.fixture
def daily(monkeypatch):
    calls = []

    async def request(method, path, payload=None):
        calls.append((method, path, payload))
        if path == "/rooms":
            return {"name": f"room{len(calls)}", "url": "https://example.daily.co/room"}
        if path == "/meeting-tokens":
            return {"token": payload["properties"]["user_name"]}
        return {}
    monkeypatch.setattr(sessions, "daily_request", request)
    monkeypatch.setattr(sessions, "load_agent_factory", lambda: FakeAgent)
    return calls


async def test_room_is_private_and_limited(daily):
    manager = SessionManager()
    result = await manager.start("Wakib <b>")
    room = daily[0][2]
    assert room["privacy"] == "private"
    assert room["properties"]["max_participants"] == 2 and room["properties"]["eject_at_room_exp"]
    bot, guest = daily[1][2]["properties"], daily[2][2]["properties"]
    assert bot["is_owner"] is True and guest["is_owner"] is False
    assert result["token"] == "Wakib b" and result["expires_in"] == 900
    assert manager._agent.args == ("https://example.daily.co/room", "VoiceForge", 900)
    await manager.end()


async def test_only_one_session_and_cleanup_after_it(daily):
    manager = SessionManager()
    results = await asyncio.gather(manager.start("a"), manager.start("b"), return_exceptions=True)
    assert isinstance(results[1], SessionError) and results[1].status == 409
    name = results[0]["room_name"]
    assert manager.status(name) == "active"
    await manager.end("another-room")
    assert manager.active
    await manager.end(name)
    assert not manager.active and manager.status(name) == "ended"
    assert daily[-1][:2] == ("DELETE", f"/rooms/{name}")
    await manager.start("c")
    await manager.end()


async def test_crash_is_reported_as_failed_and_frees_the_slot(daily):
    manager = SessionManager()
    name = (await manager.start("a"))["room_name"]
    manager._agent.crash = True
    await manager.end(name)
    assert manager.status(name) == "failed" and not manager.active
    assert manager.status("nope") == "unknown"


async def test_stuck_agent_is_cancelled(daily, monkeypatch):
    monkeypatch.setattr(sessions, "STOP_SECONDS", 0.05)
    manager = SessionManager()
    await manager.start("a")
    manager._agent.stubborn = True
    await manager.end()
    assert not manager.active and daily[-1][0] == "DELETE"


async def test_room_is_deleted_when_setup_fails(daily, monkeypatch):
    def broken(*args):
        raise SessionError("no")
    monkeypatch.setattr(sessions, "load_agent_factory", lambda: broken)
    manager = SessionManager()
    with pytest.raises(SessionError):
        await manager.start("a")
    assert daily[-1][0] == "DELETE" and not manager.active


@pytest.mark.parametrize("value,expected", [("30", 60), ("600", 600), ("99999", 3600), ("abc", 900)])
def test_time_limit_is_bounded(monkeypatch, value, expected):
    monkeypatch.setenv("SESSION_MAX_SECONDS", value)
    assert sessions.max_seconds() == expected


@pytest.fixture
async def daily_server(monkeypatch):
    seen = {}

    async def handler(request):
        seen["auth"] = request.headers["Authorization"]
        return web.json_response({"info": "raw detail", "name": "r"}, status=int(request.match_info["status"]))
    app = web.Application()
    app.router.add_route("*", "/{status}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    monkeypatch.setattr(sessions, "DAILY_API", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
    yield seen
    await runner.cleanup()


async def test_daily_requests_and_errors(daily_server):
    assert (await sessions.daily_request("POST", "/200", {}))["name"] == "r"
    assert daily_server["auth"] == "Bearer test-daily-key"
    for path, status in (("/401", 503), ("/500", 502)):
        with pytest.raises(SessionError) as caught:
            await sessions.daily_request("POST", path)
        assert caught.value.status == status and "raw detail" not in str(caught.value)


async def test_unreachable_daily_is_reported_safely(monkeypatch):
    def broken(*args, **kwargs):
        raise aiohttp.ClientConnectionError("test-daily-key")
    monkeypatch.setattr(aiohttp.ClientSession, "request", broken)
    with pytest.raises(SessionError) as caught:
        await sessions.daily_request("GET", "/rooms")
    assert "test-daily-key" not in str(caught.value)
    await sessions.delete_room("room")
