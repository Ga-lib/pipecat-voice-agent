"""The voice agent: a Pipecat pipeline between the browser's WebSocket and Gemini Live."""
import asyncio
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from loguru import logger
from pipecat.frames.frames import (
    InputAudioRawFrame,
    InterruptionFrame,
    LLMRunFrame,
    OutputAudioRawFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.workers.runner import WorkerRunner

# Pipecat's debug messages contain everything the user says. Keep that out of the server logs.
logger.remove()
logger.add(sys.stderr, level="INFO")

MIC_RATE = 16000
SPEAKER_RATE = 24000
IDLE_SECONDS = 120
SYSTEM = (
    "You are VoiceForge, a friendly voice assistant. Your words are spoken aloud, so use short, natural "
    "sentences and no lists or symbols. Ask one question at a time when something is unclear. "
    "It is {now} where the user is."
)
GREETING = "Greet the user in one short sentence and ask how you can help."


class BrowserSerializer(FrameSerializer):
    """Raw 16-bit mono audio in both directions, plus a notice when the user interrupts."""

    async def serialize(self, frame):
        if isinstance(frame, OutputAudioRawFrame):
            return [frame.audio]
        if isinstance(frame, InterruptionFrame):
            return [json.dumps({"type": "interrupt"})]
        return []

    async def deserialize(self, data):
        if not isinstance(data, bytes) or not data or len(data) % 2:
            return []
        return [InputAudioRawFrame(audio=data, sample_rate=MIC_RATE, num_channels=1)]


class OpenSocket:
    """Lets the pipeline use the WebSocket but not close it, so the server can still say why it ended."""

    def __init__(self, websocket):
        self._websocket = websocket

    def __getattr__(self, name):
        return getattr(self._websocket, name)

    async def close(self, *_args, **_kwargs):
        pass


def create_llm(timezone, http_options=None):
    now = datetime.now(ZoneInfo(timezone)).strftime("%A, %d %B %Y, %H:%M")
    return GeminiLiveLLMService(
        api_key=os.environ["GOOGLE_API_KEY"],
        http_options=http_options,
        settings=GeminiLiveLLMService.Settings(
            model=os.getenv("GEMINI_LIVE_MODEL", "models/gemini-live-1"),
            voice=os.getenv("GEMINI_VOICE", "Aoede"),
            system_instruction=SYSTEM.format(now=now),
        ),
    )


class VoiceAgent:
    """One conversation. It ends when the user leaves, on silence, at the time limit or on stop()."""

    def __init__(self, websocket, max_seconds, timezone):
        self._stopped = False
        self._max_seconds = max_seconds
        self.reason = "ended"
        # Pipecat keeps both audio directions off unless they are enabled here.
        transport = FastAPIWebsocketTransport(OpenSocket(websocket), FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, serializer=BrowserSerializer()))
        context = LLMContext()
        user, assistant = LLMContextAggregatorPair(context)
        self._worker = PipelineWorker(
            Pipeline([transport.input(), user, create_llm(timezone), transport.output(), assistant]),
            params=PipelineParams(audio_in_sample_rate=MIC_RATE, audio_out_sample_rate=SPEAKER_RATE),
            enable_rtvi=False,
            idle_timeout_secs=IDLE_SECONDS,
            # Without this a bad key or used-up quota leaves the user in silence.
            processor_unusable_policy=ProcessorUnusablePolicy.CANCEL,
        )
        self._runner = WorkerRunner(handle_sigint=False)

        @transport.event_handler("on_client_connected")
        async def connected(_transport, _client):
            context.add_message({"role": "developer", "content": GREETING})
            await self._worker.queue_frames([LLMRunFrame()])

        @transport.event_handler("on_client_disconnected")
        async def disconnected(_transport, _client):
            await self.stop()

        @self._worker.event_handler("on_pipeline_error")
        async def pipeline_error(_worker, frame):
            logger.error("Pipeline error: {}", frame.error)
            self.reason = "failed"

        @self._worker.event_handler("on_idle_timeout")
        async def idle(_worker):
            self.reason = "idle"

    async def run(self):
        if self._stopped:
            return
        limit = asyncio.create_task(self._stop_at_limit())
        try:
            await self._runner.add_workers(self._worker)
            await self._runner.run()
        finally:
            limit.cancel()

    async def stop(self):
        self._stopped = True
        await self._runner.cancel()

    async def _stop_at_limit(self):
        await asyncio.sleep(self._max_seconds)
        self.reason = "limit"
        await self.stop()
