"""Run with python -m uvicorn app.main:app --port 8146."""

import secrets
from collections import deque
from contextlib import asynccontextmanager
from time import monotonic

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import GZipMiddleware

from . import assistant, db, medicine

STATIC = db.ROOT / "app" / "static"


def initialize():
    db.initialize()
    medicine.initialize()
    # Unreachable from registration/login forms, synthetic data only.
    with db.connect(write=True) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users(username,password_hash,role) VALUES(?,?,?)",
            ("[样例]", db.hasher.hash(secrets.token_urlsafe(24)), "viewer"),
        )
        uid = conn.execute("SELECT id FROM users WHERE username='[样例]'").fetchone()[0]
    with db.connect() as conn:
        ready = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='preview_initialized'"
        ).fetchone()
    if not ready:
        medicine.seed(uid)
        with db.connect(write=True) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS preview_initialized(done INTEGER)")
    return uid


@asynccontextmanager
async def lifespan(app):
    app.state.preview = initialize()
    yield


class Limit:
    """Single-process demo limits. Forwarded client addresses are untrusted."""

    def __init__(self, app):
        self.app = app
        self.events = {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        route = scope["path"].rstrip("/")

        async def respond(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["X-Content-Type-Options"] = "nosniff"
                h["Referrer-Policy"] = "no-referrer"
                h["X-Frame-Options"] = "DENY"
                if route.startswith("/api/"):
                    h["Cache-Control"] = "no-store"
                if route in ("", "/static/index.html"):
                    h["Content-Security-Policy"] = (
                        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
                    )
            await send(message)

        if scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            cap = {
                "/api/auth/login": 30,
                "/api/auth/register": 12,
                "/api/chat": 25,
            }.get(route)
            if cap:
                now = monotonic()
                q = self.events.setdefault(route, deque())
                while q and q[0] < now - 60:
                    q.popleft()
                if len(q) >= cap:
                    return await JSONResponse(
                        {"detail": "操作过于频繁，请稍后再试"}, 429
                    )(scope, receive, respond)
                q.append(now)
            max_bytes = (
                4 * 1024 * 1024
                if route == "/api/restore"
                else 1100000
                if route == "/api/chat"
                else 65536
            )
            expected = Headers(scope=scope).get("content-length", "0")
            if (
                not expected.isdigit()
                or len(expected) > 10
                or int(expected) > max_bytes
            ):
                return await JSONResponse({"detail": "提交内容过大"}, 413)(
                    scope, receive, respond
                )
            size = 0

            async def bounded():
                nonlocal size
                event = await receive()
                size += len(event.get("body", b""))
                if size > max_bytes:
                    raise HTTPException(413, "提交内容过大")
                return event

            return await self.app(scope, bounded, respond)
        return await self.app(scope, receive, respond)


app = FastAPI(title="药伴 · 家庭用药记录", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1200)
app.add_middleware(Limit)
app.include_router(db.router)
app.include_router(medicine.router)
app.include_router(assistant.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "请检查输入内容、日期和数字格式"}, 422)


@app.get("/api/health")
def health():
    with db.connect() as conn:
        conn.execute("SELECT 1 FROM users LIMIT 1")
    return {"service": "yaoban", "status": "ok", "database": "ok"}


@app.get("/api/showcase")
def sample(profile_id: int | None = None, date: str | None = None):
    return medicine.get_state(app.state.preview, profile_id, date)


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js", include_in_schema=False)
def worker():
    return FileResponse(
        STATIC / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )
