"""Runs the real pipeline and the real Gemini client against a local stand-in for Gemini Live."""
import asyncio
import base64
import json

import pytest
from google.genai import live
from google.genai.types import HttpOptions
from pipecat.frames.frames import InputAudioRawFrame, OutputAudioRawFrame
from pipecat.processors.frame_processor import FrameProcessor
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

import bot

REPLY = b"\x01\x02" * 2400


class FakeGeminiLive:
    def __init__(self, reject=False):
        self.setup, self.greeted, self.heard = None, asyncio.Event(), asyncio.Event()
        self.reject = reject

    async def __call__(self, socket):
        self.setup = json.loads(await socket.recv())["setup"]
        if self.reject:
            await socket.close(1008, "API key not valid")
            return
        await socket.send(json.dumps({"setupComplete": {}}))
        async for raw in socket:
            raw = raw if isinstance(raw, str) else raw.decode()
            message = json.loads(raw)
            media = message.get("realtimeInput", message.get("realtime_input", {}))
            if "audio" in media or "mediaChunks" in media:
                self.heard.set()
            elif not self.greeted.is_set() and "Greet the user" in raw:
                self.greeted.set()
                audio = {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(REPLY).decode()}}
                await socket.send(json.dumps({"serverContent": {"modelTurn": {"parts": [audio]}}}))
                await socket.send(json.dumps({"serverContent": {"turnComplete": True}}))


class Recorder(FrameProcessor):
    def __init__(self):
        super().__init__()
        self.audio, self.spoke = b"", asyncio.Event()

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, OutputAudioRawFrame):
            self.audio += frame.audio
            self.spoke.set()
        await self.push_frame(frame, direction)


class FakeRoom:
    """Stands in for DailyTransport: same handlers, no network."""

    def __init__(self):
        self.handlers, self.source, self.speaker = {}, Recorder(), Recorder()

    def input(self):
        return self.source

    def output(self):
        return self.speaker

    def event_handler(self, name):
        return lambda handler: self.handlers.setdefault(name, handler)


@pytest.fixture
async def gemini(monkeypatch):
    def connect_without_tls(uri, additional_headers, **_ssl):
        return connect(uri.replace("wss://", "ws://"), additional_headers=additional_headers)
    monkeypatch.setattr(live, "ws_connect", connect_without_tls)
    server = FakeGeminiLive()
    async with serve(server, "127.0.0.1", 0) as listener:
        server.options = HttpOptions(base_url=f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}")
        yield server


def test_daily_audio_is_enabled_in_both_directions():
    params = bot.create_transport("https://example.daily.co/room", "token")._params
    assert params.audio_in_enabled and params.audio_out_enabled
    assert not params.video_in_enabled and not params.video_out_enabled


async def test_conversation_greets_listens_and_ends_when_the_user_leaves(gemini):
    room = FakeRoom()
    agent = bot.VoiceAgent(room, bot.create_llm(gemini.options), max_seconds=60)
    running = asyncio.create_task(agent.run())
    async with asyncio.timeout(20):
        await asyncio.sleep(0.5)
        await room.handlers["on_client_connected"](room, {})
        await gemini.greeted.wait()
        await room.speaker.spoke.wait()
        while not gemini.heard.is_set():
            await room.source.push_frame(InputAudioRawFrame(audio=b"\0" * 640, sample_rate=16000, num_channels=1))
            await asyncio.sleep(0.02)
        await room.handlers["on_client_disconnected"](room, {})
        await running
    assert gemini.setup["model"] == "models/gemini-live-1"
    assert "VoiceForge" in json.dumps(gemini.setup)
    assert room.speaker.audio
    assert agent.failed is False


async def test_rejected_key_ends_the_session_as_failed(gemini):
    gemini.reject = True
    room = FakeRoom()
    agent = bot.VoiceAgent(room, bot.create_llm(gemini.options), max_seconds=60)
    async with asyncio.timeout(40):
        await agent.run()
    assert gemini.setup is not None
    assert agent.failed is True


async def test_time_limit_ends_the_session(gemini):
    agent = bot.VoiceAgent(FakeRoom(), bot.create_llm(gemini.options), max_seconds=0.5)
    async with asyncio.timeout(20):
        await agent.run()


async def test_stop_before_run_never_starts(gemini):
    agent = bot.VoiceAgent(FakeRoom(), bot.create_llm(gemini.options), max_seconds=60)
    await agent.stop()
    async with asyncio.timeout(5):
        await agent.run()
    assert gemini.setup is None
