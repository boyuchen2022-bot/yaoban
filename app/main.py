from contextlib import asynccontextmanager
from fastapi import FastAPI
from . import db


@asynccontextmanager
async def lifespan(app):
    db.initialize()
    yield


app = FastAPI(title="药伴 · 家庭用药记录", lifespan=lifespan)
app.include_router(db.router)


@app.get("/api/health")
def health():
    with db.connect() as conn:
        conn.execute("SELECT 1 FROM users LIMIT 1")
    return {"service": "yaoban", "status": "ok", "database": "ok"}
