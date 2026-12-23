"""The voice agent: a Pipecat pipeline between a Daily room and Gemini Live."""
import asyncio
import os

from loguru import logger
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
from pipecat.transports.daily.transport import DailyParams, DailyTransport
from pipecat.workers.runner import WorkerRunner

IDLE_SECONDS = 120
SYSTEM = (
    "You are VoiceForge, a friendly voice assistant. Your words are spoken aloud, so use short, natural "
    "sentences and no lists or symbols. Ask one question at a time when something is unclear."
)
GREETING = "Greet the user in one short sentence and ask how you can help."


def create_transport(room_url, token):
    # Pipecat keeps both audio directions off unless they are enabled here.
    return DailyTransport(room_url, token, "VoiceForge",
                          DailyParams(audio_in_enabled=True, audio_out_enabled=True))


def create_llm(http_options=None):
    return GeminiLiveLLMService(
        api_key=os.environ["GOOGLE_API_KEY"],
        http_options=http_options,
        settings=GeminiLiveLLMService.Settings(
            model=os.getenv("GEMINI_LIVE_MODEL", "models/gemini-live-1"),
            voice=os.getenv("GEMINI_VOICE", "Aoede"),
            system_instruction=SYSTEM,
        ),
    )


class VoiceAgent:
    """One conversation. It ends when the user leaves, on silence, at the time limit or on stop()."""

    def __init__(self, transport, llm, max_seconds):
        self.failed = False
        self._stopped = False
        self._max_seconds = max_seconds
        context = LLMContext()
        user, assistant = LLMContextAggregatorPair(context)
        self._worker = PipelineWorker(
            Pipeline([transport.input(), user, llm, transport.output(), assistant]),
            params=PipelineParams(enable_metrics=True),
            enable_rtvi=False,
            idle_timeout_secs=IDLE_SECONDS,
            # Without this a bad key or used-up quota leaves the user in a silent room.
            processor_unusable_policy=ProcessorUnusablePolicy.CANCEL,
        )
        self._runner = WorkerRunner(handle_sigint=False)

        @transport.event_handler("on_client_connected")
        async def connected(_transport, _client):
            logger.info("The user joined")
            context.add_message({"role": "developer", "content": GREETING})
            await self._worker.queue_frames([LLMRunFrame()])

        @transport.event_handler("on_client_disconnected")
        async def disconnected(_transport, _client):
            logger.info("The user left")
            await self.stop()

        @self._worker.event_handler("on_pipeline_error")
        async def pipeline_error(_worker, frame):
            logger.error("Pipeline error: {}", frame.error)
            self.failed = True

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
        logger.info("The session reached its time limit")
        await self.stop()


def create_agent(room_url, token, max_seconds):
    return VoiceAgent(create_transport(room_url, token), create_llm(), max_seconds)
