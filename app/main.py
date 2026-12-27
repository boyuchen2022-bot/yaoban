from fastapi import FastAPI

app = FastAPI(title="药伴 · 家庭用药记录")


@app.get("/api/health")
def health():
    return {"service": "yaoban", "status": "ok"}
