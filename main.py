"""VoiceForge web API."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from security import require_password
from sessions import SessionError, SessionManager, load_agent_factory

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("voiceforge")

STATIC = Path(__file__).parent / "static"
MAX_BODY_BYTES = 10_000
SECRETS = ("APP_PASSWORD", "GOOGLE_API_KEY", "DAILY_API_KEY")
DAILY = "https://*.daily.co https://*.dailywebrtc.com https://*.dailywebrtc.net"
HEADERS = {
    "Content-Security-Policy": f"default-src 'none'; script-src 'self' {DAILY}; style-src 'self'; "
                               "img-src 'self' data:; "
                               f"connect-src 'self' {DAILY} {DAILY.replace('https:', 'wss:')}; media-src 'self' blob:; "
                               "worker-src 'self' blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Strict-Transport-Security": "max-age=31536000",
    "Cache-Control": "no-store",
}


async def warm_up():
    try:
        await asyncio.to_thread(load_agent_factory)
    except Exception:
        logger.exception("The voice pipeline could not be loaded")


@asynccontextmanager
async def lifespan(app):
    app.state.sessions = SessionManager()
    warming = asyncio.create_task(warm_up())
    yield
    warming.cancel()
    await app.state.sessions.end()


app = FastAPI(title="VoiceForge", version="1.0.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


class SessionRequest(BaseModel):
    display_name: str = Field(default="Guest", max_length=40)


@app.middleware("http")
async def guard(request: Request, call_next):
    size = request.headers.get("content-length", "0")
    if not size.isdigit() or int(size) > MAX_BODY_BYTES or "transfer-encoding" in request.headers:
        response = JSONResponse({"detail": "The request is too large."}, 413)
    else:
        response = await call_next(request)
    response.headers.update(HEADERS)
    return response


@app.exception_handler(SessionError)
async def session_error(_request, exc: SessionError):
    return JSONResponse({"detail": str(exc)}, exc.status)


@app.api_route("/health", methods=["GET", "HEAD"])
def health(request: Request):
    return {"status": "ok", "service": "voiceforge", "version": app.version,
            "configured": all(os.getenv(name) for name in SECRETS),
            "active_sessions": int(request.app.state.sessions.active)}


@app.post("/api/session", dependencies=[Depends(require_password)])
async def create_session(body: SessionRequest, request: Request):
    missing = [name for name in SECRETS if not os.getenv(name)]
    if missing:
        raise HTTPException(503, f"The server still needs: {', '.join(missing)}.")
    return await request.app.state.sessions.start(body.display_name)


@app.get("/api/session/{room_name}", dependencies=[Depends(require_password)])
async def session_status(room_name: str, request: Request):
    return {"status": request.app.state.sessions.status(room_name)}


@app.post("/api/session/{room_name}/end", dependencies=[Depends(require_password)])
async def end_session(room_name: str, request: Request):
    await request.app.state.sessions.end(room_name)
    return {"status": "ended"}


@app.api_route("/", methods=["GET", "HEAD"])
def home():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
