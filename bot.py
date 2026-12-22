"""Pipecat Gemini Live bot connected to a Daily room."""
import os
from loguru import logger
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
from pipecat.transports.daily.transport import DailyParams, DailyTransport


async def run_agent(room_url: str, bot_token: str):
    transport = DailyTransport(
        room_url,
        bot_token,
        "VoiceForge",
        DailyParams(audio_in_user_tracks=True, microphone_out_enabled=True),
    )
    llm = GeminiLiveLLMService(
        api_key=os.environ["GOOGLE_API_KEY"],
        settings=GeminiLiveLLMService.Settings(
            voice=os.getenv("GEMINI_VOICE", "Aoede"),
            model=os.getenv("GEMINI_LIVE_MODEL", "models/gemini-live-1"),
            system_instruction=(
                "You are VoiceForge, a concise and thoughtful voice assistant. "
                "Speak naturally, keep answers brief, and ask clarifying questions when needed."
            ),
        ),
    )
    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)
    pipeline = Pipeline([
        transport.input(),
        user_aggregator,
        llm,
        transport.output(),
        assistant_aggregator,
    ])
    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        enable_rtvi=False,
    )
    runner = PipelineRunner(handle_sigint=False, handle_sigterm=False)

    @transport.event_handler("on_client_connected")
    async def connected(_transport, client):
        logger.info("Browser participant connected: %s", client)
        context.add_message({
            "role": "developer",
            "content": "Greet the user briefly, then respond naturally to their speech.",
        })
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def disconnected(_transport, client):
        logger.info("Browser participant disconnected: %s", client)
        await runner.cancel()

    await runner.run(task)
