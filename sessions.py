"""Creates private Daily rooms and tracks the one voice session this server runs at a time."""
import asyncio
import logging
import os
import re
import time
from collections import OrderedDict
from urllib.parse import quote

import aiohttp

logger = logging.getLogger("voiceforge")

DAILY_API = "https://api.daily.co/v1"
STOP_SECONDS = 10


class SessionError(Exception):
    """An error whose message is safe to show to the user."""

    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def max_seconds():
    try:
        value = int(os.getenv("SESSION_MAX_SECONDS", "900"))
    except ValueError:
        value = 900
    return min(max(value, 60), 3600)


async def daily_request(method, path, payload=None):
    headers = {"Authorization": f"Bearer {os.environ['DAILY_API_KEY']}"}
    timeout = aiohttp.ClientTimeout(total=20)
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as http:
            async with http.request(method, DAILY_API + path, json=payload) as response:
                if response.status < 400:
                    return await response.json(content_type=None)
                logger.warning("Daily %s %s returned %s", method, path.split("/")[1], response.status)
                if response.status in (401, 403):
                    raise SessionError("Daily rejected the server's DAILY_API_KEY.", 503)
                raise SessionError("Daily could not prepare a voice room. Its free allowance may be used up.")
    except (aiohttp.ClientError, TimeoutError) as exc:
        logger.warning("Daily request failed: %s", type(exc).__name__)
        raise SessionError("Could not reach Daily. Try again in a moment.") from None


async def delete_room(name):
    try:
        await daily_request("DELETE", f"/rooms/{quote(name, safe='')}")
    except SessionError:
        logger.warning("Could not delete a room. Daily removes it when it expires.")


def load_agent_factory():
    # Pipecat takes a while to import, so the page and health check do not wait for it.
    from bot import create_agent
    return create_agent


class SessionManager:
    def __init__(self):
        self._lock = asyncio.Lock()
        self._name = self._agent = self._task = None
        self._outcomes = OrderedDict()

    @property
    def active(self):
        return self._task is not None

    async def start(self, display_name):
        # No await between this check and taking the lock, so a second request fails at once.
        if self._lock.locked() or self.active:
            raise SessionError("A conversation is already running. End it before you start another.", 409)
        async with self._lock:
            create_agent = await asyncio.to_thread(load_agent_factory)
            seconds = max_seconds()
            expiry = int(time.time()) + seconds + 60
            room = await daily_request("POST", "/rooms", {"privacy": "private", "properties": {
                "exp": expiry, "eject_at_room_exp": True, "max_participants": 2,
                "enable_chat": False, "enable_screenshare": False, "start_video_off": True}})
            name = room["name"]
            try:
                guest = re.sub(r"[^\w -]", "", display_name).strip() or "Guest"
                bot_token = await self._token(name, "VoiceForge", True, expiry)
                guest_token = await self._token(name, guest, False, expiry)
                self._agent = create_agent(room["url"], bot_token, seconds)
            except BaseException:
                await delete_room(name)
                raise
            self._name = name
            self._task = asyncio.create_task(self._run(name, self._agent))
            return {"room_url": room["url"], "token": guest_token, "room_name": name, "expires_in": seconds}

    @staticmethod
    async def _token(room, user, owner, expiry):
        data = await daily_request("POST", "/meeting-tokens", {"properties": {
            "room_name": room, "user_name": user, "is_owner": owner, "exp": expiry}})
        return data["token"]

    async def _run(self, name, agent):
        failed = True
        try:
            await agent.run()
            failed = agent.failed
        except Exception:
            logger.exception("The voice agent stopped unexpectedly")
        finally:
            self._outcomes[name] = "failed" if failed else "ended"
            while len(self._outcomes) > 20:
                self._outcomes.popitem(last=False)
            await delete_room(name)
            self._name = self._agent = self._task = None

    def status(self, name):
        if self.active and name == self._name:
            return "active"
        return self._outcomes.get(name, "unknown")

    async def end(self, name=None):
        task = self._task
        if not task or (name is not None and name != self._name):
            return
        try:
            await self._agent.stop()
            await asyncio.wait_for(asyncio.shield(task), STOP_SECONDS)
        except Exception:
            logger.warning("The voice agent did not stop in time, cancelling it")
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
