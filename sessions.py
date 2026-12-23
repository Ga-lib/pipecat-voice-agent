"""Runs one voice conversation at a time, to protect the free quotas."""
import asyncio
import logging
import os

logger = logging.getLogger("voiceforge")

STOP_SECONDS = 10


class SessionError(Exception):
    """An error whose message is safe to show to the user."""


def max_seconds():
    try:
        value = int(os.getenv("SESSION_MAX_SECONDS", "900"))
    except ValueError:
        value = 900
    return min(max(value, 60), 3600)


def load_agent():
    # Pipecat takes a while to import, so the page and health check do not wait for it.
    from bot import VoiceAgent
    return VoiceAgent


class SessionManager:
    def __init__(self):
        self.active = self.demo = False
        self._agent = self._task = None

    def check_free(self):
        if self.active:
            raise SessionError("A conversation is already running. Try again in a minute.")

    async def talk(self, websocket, timezone, demo_seconds=None):
        """Run a conversation on an accepted WebSocket until it ends. Returns the reason."""
        if self.demo and not demo_seconds:
            await self._end_demo()
        self.check_free()
        self.active, self.demo = True, bool(demo_seconds)
        try:
            agent_class = await asyncio.to_thread(load_agent)
            seconds = demo_seconds or max_seconds()
            self._agent = agent_class(websocket, seconds, timezone)
            await websocket.send_json({"type": "ready", "expires_in": seconds})
            self._task = asyncio.create_task(self._agent.run())
            await asyncio.wait([self._task])
            if self._task.cancelled():
                return "ended"
            if self._task.exception():
                logger.error("The voice agent stopped unexpectedly", exc_info=self._task.exception())
                raise SessionError("The agent stopped unexpectedly. Try again.")
            return self._agent.reason
        finally:
            if self._task and not self._task.done():
                self._task.cancel()
            self.active = self.demo = False
            self._agent = self._task = None

    async def _end_demo(self):
        """The owner does not have to wait for a demo visitor."""
        await self.close()
        for _ in range(20):
            if not self.active:
                return
            await asyncio.sleep(0.1)

    async def close(self):
        """End the running conversation when the server shuts down."""
        task = self._task
        if not task:
            return
        try:
            await self._agent.stop()
            await asyncio.wait_for(asyncio.shield(task), STOP_SECONDS)
        except Exception:
            logger.warning("The voice agent did not stop in time, cancelling it")
            task.cancel()
