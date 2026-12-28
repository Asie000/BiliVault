"""Global configuration for BiliVault backend."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("BILIVAULT_DATA_DIR", str(BASE_DIR / "data")))
TMP_DIR = DATA_DIR / "tmp"
EXPORT_DIR = DATA_DIR / "exports"
DB_PATH = Path(os.environ.get("BILIVAULT_DB_PATH", str(DATA_DIR / "bilivault.db")))
COOKIE_JSON_PATH = DATA_DIR / "cookies.json"
COOKIE_NETSCAPE_PATH = TMP_DIR / "cookies.txt"

HOST = os.environ.get("BILIVAULT_HOST", "127.0.0.1")
PORT = int(os.environ.get("BILIVAULT_PORT", "8765"))

# Whisper / ASR
WHISPER_MODEL = os.environ.get("BILIVAULT_WHISPER_MODEL", "small")
WHISPER_DEVICE = os.environ.get("BILIVAULT_WHISPER_DEVICE", "auto")  # auto | cuda | cpu
# Empty string = auto-detect spoken language per audio file.
WHISPER_LANGUAGE = os.environ.get("BILIVAULT_WHISPER_LANGUAGE", "")

# Anti-risk throttle & concurrency
FETCH_CONCURRENCY = int(os.environ.get("BILIVAULT_FETCH_CONCURRENCY", "2"))
WORKER_CONCURRENCY = int(os.environ.get("BILIVAULT_WORKER_CONCURRENCY", "2"))
REQUEST_INTERVAL_MIN = float(os.environ.get("BILIVAULT_REQ_INTERVAL_MIN", "1.5"))
REQUEST_INTERVAL_MAX = float(os.environ.get("BILIVAULT_REQ_INTERVAL_MAX", "3.0"))

# Audio download limits (Whisper fallback)
MAX_AUDIO_DURATION_SEC = int(os.environ.get("BILIVAULT_MAX_AUDIO_DURATION_SEC", "7200"))
MAX_AUDIO_SIZE_MB = int(os.environ.get("BILIVAULT_MAX_AUDIO_SIZE_MB", "500"))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def ensure_dirs() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
