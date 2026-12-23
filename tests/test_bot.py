"""Full conversations: a real WebSocket client, the real server and pipeline, and a stand-in for Gemini Live."""
import asyncio
import base64
import json
import socket as sockets
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import uvicorn
from google.genai import live
from google.genai.types import HttpOptions
from pipecat.frames.frames import InputAudioRawFrame, InterruptionFrame, OutputAudioRawFrame, TextFrame
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

import bot
import main
import sessions

REPLY = b"\x01\x02" * 12000
SILENCE = b"\0" * 1280


class FakeGeminiLive:
    def __init__(self):
        self.setup, self.heard, self.audio_mime = None, asyncio.Event(), None
        self.reject = self.interrupt = False

    async def __call__(self, socket):
        self.setup = json.loads(await socket.recv())["setup"]
        if self.reject:
            await socket.close(1008, "API key not valid")
            return
        await socket.send(json.dumps({"setupComplete": {}}))
        greeted = False
        async for raw in socket:
            raw = raw if isinstance(raw, str) else raw.decode()
            message = json.loads(raw)
            media = message.get("realtimeInput", message.get("realtime_input", {}))
            if "audio" in media:
                self.audio_mime = media["audio"].get("mimeType", media["audio"].get("mime_type"))
                self.heard.set()
            elif not greeted and "Greet the user" in raw:
                greeted = True
                audio = {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(REPLY).decode()}}
                await socket.send(json.dumps({"serverContent": {"modelTurn": {"parts": [audio]}}}))
                ending = {"interrupted": True} if self.interrupt else {"turnComplete": True}
                await socket.send(json.dumps({"serverContent": ending}))


@pytest.fixture
async def gemini(monkeypatch):
    def connect_without_tls(uri, additional_headers, **_ssl):
        return connect(uri.replace("wss://", "ws://"), additional_headers=additional_headers)
    monkeypatch.setattr(live, "ws_connect", connect_without_tls)
    server = FakeGeminiLive()
    async with serve(server, "127.0.0.1", 0) as listener:
        options = HttpOptions(base_url=f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}")
        original = bot.create_llm
        monkeypatch.setattr(bot, "create_llm", lambda timezone: original(timezone, options))
        yield server


@pytest.fixture
async def app_url():
    listener = sockets.socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(main.app, log_level="warning"))
    running = asyncio.create_task(server.serve(sockets=[listener]))
    while not server.started:
        await asyncio.sleep(0.02)
    yield f"127.0.0.1:{listener.getsockname()[1]}"
    server.should_exit = True
    await running


async def start(url):
    socket = await connect(f"ws://{url}/api/talk", origin=f"http://{url}")
    await socket.send(json.dumps({"password": "test-password", "timezone": "Asia/Dhaka"}))
    assert json.loads(await socket.recv())["type"] == "ready"
    return socket


async def wait_until_free():
    while main.app.state.sessions.active:
        await asyncio.sleep(0.02)


async def notice(socket):
    """Skip audio until the server sends a text message."""
    while isinstance(data := await socket.recv(), bytes):
        pass
    return json.loads(data)


async def test_conversation_greets_listens_and_ends_when_the_user_leaves(gemini, app_url):
    async with asyncio.timeout(25):
        socket = await start(app_url)
        audio = b""
        while len(audio) < 9600:
            data = await socket.recv()
            if isinstance(data, bytes):
                audio += data
        assert audio.strip(b"\0")[:4] in (b"\x01\x02\x01\x02", b"\x02\x01\x02\x01")
        while not gemini.heard.is_set():
            await socket.send(SILENCE)
            await asyncio.sleep(0.02)
        assert "16000" in gemini.audio_mime
        assert gemini.setup["model"] == "models/gemini-live-1" and "VoiceForge" in json.dumps(gemini.setup)
        assert datetime.now(ZoneInfo("Asia/Dhaka")).strftime("%d %B %Y") in json.dumps(gemini.setup)
        await socket.close()
        await wait_until_free()


async def test_interruption_is_passed_to_the_browser(gemini, app_url):
    gemini.interrupt = True
    async with asyncio.timeout(20):
        socket = await start(app_url)
        assert await notice(socket) == {"type": "interrupt"}
        await socket.close()
        await wait_until_free()


async def test_rejected_key_is_reported(gemini, app_url):
    gemini.reject = True
    async with asyncio.timeout(40):
        socket = await start(app_url)
        assert await notice(socket) == {"type": "ended", "reason": "failed"}
        await wait_until_free()
    assert gemini.setup is not None


async def test_time_limit_is_reported_and_the_next_user_can_start(gemini, app_url, monkeypatch):
    monkeypatch.setattr(sessions, "max_seconds", lambda: 1)
    async with asyncio.timeout(30):
        socket = await start(app_url)
        assert await notice(socket) == {"type": "ended", "reason": "limit"}
        await wait_until_free()
        socket = await start(app_url)
        await socket.close()
        await wait_until_free()


async def test_silence_is_reported(gemini, app_url, monkeypatch):
    monkeypatch.setattr(bot, "IDLE_SECONDS", 1.5)
    async with asyncio.timeout(20):
        socket = await start(app_url)
        assert await notice(socket) == {"type": "ended", "reason": "idle"}
        await wait_until_free()


async def test_only_one_conversation_at_a_time(gemini, app_url):
    async with asyncio.timeout(20):
        first = await start(app_url)
        second = await connect(f"ws://{app_url}/api/talk", origin=f"http://{app_url}")
        await second.send(json.dumps({"password": "test-password"}))
        assert "already running" in json.loads(await second.recv())["detail"]
        await first.close()
        await wait_until_free()


async def test_serializer_ignores_what_it_does_not_know():
    browser = bot.BrowserSerializer()
    [frame] = await browser.deserialize(b"\1\0")
    assert isinstance(frame, InputAudioRawFrame) and frame.sample_rate == 16000
    for data in ("text", b"", b"\1"):
        assert await browser.deserialize(data) == []
    assert await browser.serialize(OutputAudioRawFrame(b"\1\0", 24000, 1)) == [b"\1\0"]
    assert await browser.serialize(TextFrame("x")) == []
    assert json.loads((await browser.serialize(InterruptionFrame()))[0]) == {"type": "interrupt"}


def test_debug_messages_with_transcripts_are_not_logged():
    assert [handler.levelno for handler in bot.logger._core.handlers.values()] == [bot.logger.level("INFO").no]
