import asyncio
import hmac
import os
import time
import aiohttp
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from bot import run_agent

app = FastAPI(title="VoiceForge", version="0.1.0")
sessions = {}

def require_password(value):
    expected = os.getenv("APP_PASSWORD")
    if not expected:
        raise HTTPException(503, "APP_PASSWORD is not configured on the server.")
    if not value or not hmac.compare_digest(value, expected):
        raise HTTPException(401, "Invalid app password.")

async def daily_post(path, payload):
    key = os.getenv("DAILY_API_KEY")
    if not key:
        raise RuntimeError("DAILY_API_KEY is not configured on the server.")
    async with aiohttp.ClientSession() as session:
        async with session.post("https://api.daily.co/v1" + path,
            headers={"Authorization": "Bearer " + key},
            json=payload, timeout=aiohttp.ClientTimeout(total=20)) as response:
            data = await response.json()
            if response.status >= 400:
                raise RuntimeError(data.get("info") or data.get("error") or "Daily API request failed")
            return data

class SessionRequest(BaseModel):
    display_name: str = "Guest"

@app.get("/health")
def health():
    return {"status": "ok", "service": "voiceforge",
            "active_sessions": sum(not t.done() for t in sessions.values())}

@app.post("/api/session")
async def create_session(body: SessionRequest, x_app_password: str = Header(default="")):
    require_password(x_app_password)
    if any(not task.done() for task in sessions.values()):
        raise HTTPException(429, "A voice session is already active. End it before starting another.")
    if not os.getenv("GOOGLE_API_KEY") or not os.getenv("DAILY_API_KEY"):
        raise HTTPException(503, "Server setup incomplete: add GOOGLE_API_KEY and DAILY_API_KEY as hosting secrets.")
    try:
        room = await daily_post("/rooms", {"properties": {
            "exp": int(time.time()) + 3600, "enable_chat": False,
            "enable_screenshare": False}})
        room_name = room["name"]
        bot = await daily_post("/meeting-tokens", {"properties": {
            "room_name": room_name, "is_owner": True, "exp": int(time.time()) + 3600}})
        guest = await daily_post("/meeting-tokens", {"properties": {
            "room_name": room_name, "is_owner": False, "exp": int(time.time()) + 3600}})
        task = asyncio.create_task(run_agent(room["url"], bot["token"]))
        sessions[room_name] = task
        task.add_done_callback(lambda _task: sessions.pop(room_name, None))
        return {"room_url": room["url"], "token": guest["token"],
                "room_name": room_name, "expires_in": 3600}
    except Exception as exc:
        raise HTTPException(502, str(exc))

@app.get("/", response_class=HTMLResponse)
def home():
    with open("static/index.html", encoding="utf-8") as f:
        return f.read()
