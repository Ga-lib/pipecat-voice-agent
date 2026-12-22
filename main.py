import asyncio
import hmac
import logging
import os
import re
import time
from urllib.parse import quote
import aiohttp
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from bot import run_agent

logger = logging.getLogger("voiceforge")
app = FastAPI(title="VoiceForge", version="0.2.0")
sessions = {}
session_lock = asyncio.Lock()


def require_password(value):
    expected = os.getenv("APP_PASSWORD")
    if not expected:
        raise HTTPException(503, "APP_PASSWORD is not configured on the server.")
    if not value or not hmac.compare_digest(value, expected):
        raise HTTPException(401, "Invalid app password.")


async def daily_request(method, path, payload=None):
    key = os.getenv("DAILY_API_KEY")
    if not key:
        raise RuntimeError("DAILY_API_KEY is not configured on the server.")
    async with aiohttp.ClientSession() as session:
        async with session.request(method, "https://api.daily.co/v1" + path,
            headers={"Authorization": "Bearer " + key},
            json=payload if payload is not None else None,
            timeout=aiohttp.ClientTimeout(total=20)) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                raise RuntimeError(data.get("info") or data.get("error") or "Daily API request failed")
            return data


async def delete_room(room_name):
    try:
        await daily_request("DELETE", "/rooms/" + quote(room_name, safe=""))
    except Exception:
        pass


class SessionRequest(BaseModel):
    display_name: str = Field(default="Guest", max_length=40)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    return {"status": "ok", "service": "voiceforge",
            "active_sessions": sum(not task.done() for task in sessions.values())}


@app.post("/api/session")
async def create_session(body: SessionRequest, x_app_password: str = Header(default="")):
    require_password(x_app_password)
    if not os.getenv("GOOGLE_API_KEY") or not os.getenv("DAILY_API_KEY"):
        raise HTTPException(503, "Server setup incomplete: add GOOGLE_API_KEY and DAILY_API_KEY as hosting secrets.")
    async with session_lock:
        if any(not task.done() for task in sessions.values()):
            raise HTTPException(429, "A voice session is already active. End it before starting another.")
        room_name = None
        try:
            room = await daily_request("POST", "/rooms", {"properties": {
                "exp": int(time.time()) + 3600, "enable_chat": False,
                "enable_screenshare": False}})
            room_name = room["name"]
            expiry = int(time.time()) + 3600
            bot = await daily_request("POST", "/meeting-tokens", {"properties": {
                "room_name": room_name, "is_owner": True, "user_name": "VoiceForge", "exp": expiry}})
            guest_name = re.sub(r"[^A-Za-z0-9 _-]", "", body.display_name).strip()[:40] or "Guest"
            guest = await daily_request("POST", "/meeting-tokens", {"properties": {
                "room_name": room_name, "is_owner": False, "user_name": guest_name, "exp": expiry}})
            task = asyncio.create_task(run_agent(room["url"], bot["token"]))
            sessions[room_name] = task
            def finished(done_task):
                sessions.pop(room_name, None)
                asyncio.create_task(delete_room(room_name))
                if not done_task.cancelled() and done_task.exception():
                    logger.error("Voice agent task failed for room %s: %s", room_name, done_task.exception())
            task.add_done_callback(finished)
            return {"room_url": room["url"], "token": guest["token"],
                    "room_name": room_name, "expires_in": 3600}
        except HTTPException:
            if room_name:
                await delete_room(room_name)
            raise
        except Exception as exc:
            if room_name:
                await delete_room(room_name)
            raise HTTPException(502, str(exc)[:300])
        

@app.get("/", response_class=HTMLResponse)
def home():
    with open("static/index.html", encoding="utf-8") as f:
        return f.read()
