"""VoiceForge web API."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import demo
from security import client_id, password_problem
from sessions import SessionError, SessionManager, load_agent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("voiceforge")

STATIC = Path(__file__).parent / "static"
SIGN_IN_SECONDS = 10
DEMO_SECONDS = 60
SECRETS = ("APP_PASSWORD", "GOOGLE_API_KEY")
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Strict-Transport-Security": "max-age=31536000",
    "Cache-Control": "no-store",
}


async def warm_up():
    try:
        await asyncio.to_thread(load_agent)
    except Exception:
        logger.exception("The voice pipeline could not be loaded")


@asynccontextmanager
async def lifespan(app):
    app.state.sessions = SessionManager()
    warming = asyncio.create_task(warm_up())
    yield
    warming.cancel()
    await app.state.sessions.close()


app = FastAPI(title="VoiceForge", version="1.2.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def add_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(HEADERS)
    return response


@app.api_route("/health", methods=["GET", "HEAD"])
def health(request: Request):
    return {"status": "ok", "service": "voiceforge", "version": app.version,
            "configured": all(os.getenv(name) for name in SECRETS),
            "demo": demo.demo_limit() > 0,
            "active_sessions": int(request.app.state.sessions.active)}


def same_site(websocket):
    """Browsers let any page open a WebSocket, so only accept our own page."""
    return urlsplit(websocket.headers.get("origin", "")).netloc == websocket.headers.get("host")


async def sign_in(websocket):
    """Check the first message. Return the user's time zone and whether this is the demo.

    The password is not part of the address, because it would end up in logs there.
    """
    try:
        message = await asyncio.wait_for(websocket.receive_json(), SIGN_IN_SECONDS)
        is_demo = message.get("demo") is True
        password = "" if is_demo else message["password"]
    except (TimeoutError, ValueError, KeyError, TypeError, AttributeError):
        raise SessionError("Sign in first.") from None
    if not is_demo and (problem := password_problem(websocket, str(password))):
        raise SessionError(problem)
    if missing := [name for name in SECRETS if not os.getenv(name)]:
        raise SessionError(f"The server still needs: {', '.join(missing)}.")
    try:
        return ZoneInfo(str(message.get("timezone"))).key, is_demo
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return "UTC", is_demo


@app.websocket("/api/talk")
async def talk(websocket: WebSocket):
    if not same_site(websocket):
        await websocket.close(1008)
        return
    await websocket.accept()
    try:
        timezone, is_demo = await sign_in(websocket)
        sessions = websocket.app.state.sessions
        if is_demo:
            sessions.check_free()  # A visitor who has to wait keeps their turn.
            if problem := demo.counter.refuse(client_id(websocket)):
                raise SessionError(problem)
        reason = await sessions.talk(websocket, timezone, DEMO_SECONDS if is_demo else None)
        ending = {"type": "ended", "reason": reason}
    except SessionError as exc:
        ending = {"type": "error", "detail": str(exc)}
    except WebSocketDisconnect:
        return
    try:
        await websocket.send_json(ending)
        await websocket.close()
    except (RuntimeError, WebSocketDisconnect):
        pass  # The browser has already gone.


@app.api_route("/", methods=["GET", "HEAD"])
def home():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
