"""FastAPI application entry point for BiliVault."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import DATA_DIR, EXPORT_DIR, FETCH_CONCURRENCY, HOST, MAX_AUDIO_DURATION_SEC, MAX_AUDIO_SIZE_MB, PORT, REQUEST_INTERVAL_MAX, REQUEST_INTERVAL_MIN, WHISPER_DEVICE, WHISPER_LANGUAGE, WHISPER_MODEL, WORKER_CONCURRENCY, ensure_dirs
from app.db.database import close_db, init_db
from app.api import routes_auth, routes_tasks, routes_videos
from app.security import get_api_token, verify_token
from app.services.worker import worker


def _setup_logging() -> None:
    ensure_dirs()
    log_dir = DATA_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        handler = RotatingFileHandler(log_dir / "backend.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _setup_logging()
    ensure_dirs()
    await init_db()
    await worker.start()
    token = get_api_token()
    print(f"[BiliVault] Local API token: {token}", flush=True)
    print(f"[BiliVault] Token file: {DATA_DIR / 'api_token.txt'}", flush=True)
    yield
    await worker.stop()
    await close_db()


app = FastAPI(title="BiliVault API", version="1.0.0", lifespan=lifespan)

# Auth middleware registered before CORS so CORS sits outermost and handles preflight OPTIONS first.
PUBLIC_PATHS = {"/api/health"}


@app.middleware("http")
async def require_local_token(request: Request, call_next):
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/") or path in PUBLIC_PATHS:
        return await call_next(request)
    token = request.headers.get("x-bilivault-token")
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    if not token:
        # Query param supports native EventSource and <a href> downloads (SSE token in URL query).
        token = request.query_params.get("token")
    if not verify_token(token):
        return JSONResponse(
            status_code=401,
            content={"detail": "未授权：缺少或无效的 BiliVault API Token（见 data/api_token.txt）"},
        )
    return await call_next(request)


# Local-only backend: allow real Chrome extension IDs (a-p, 32 chars) and local web frontends.
# Token auth above still guards every request regardless of Origin.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^chrome-extension://[a-p]{32}$|^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(routes_auth.router)
app.include_router(routes_tasks.router)
app.include_router(routes_videos.router)


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "BiliVault"}


@app.get("/api/settings")
async def get_settings_info():
    return {
        "whisper_model": WHISPER_MODEL,
        "whisper_device": WHISPER_DEVICE,
        "whisper_language": WHISPER_LANGUAGE or "auto",
        "fetch_concurrency": FETCH_CONCURRENCY,
        "worker_concurrency": WORKER_CONCURRENCY,
        "request_interval_min": REQUEST_INTERVAL_MIN,
        "request_interval_max": REQUEST_INTERVAL_MAX,
        "export_dir": str(EXPORT_DIR.resolve()),
        "max_audio_duration_sec": MAX_AUDIO_DURATION_SEC,
        "max_audio_size_mb": MAX_AUDIO_SIZE_MB,
        "note": "配置通过环境变量修改（BILIVAULT_WHISPER_MODEL / BILIVAULT_WHISPER_DEVICE / BILIVAULT_WHISPER_LANGUAGE 等），重启后端生效",
    }


def main() -> None:
    import uvicorn
    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=False)


if __name__ == "__main__":
    main()
