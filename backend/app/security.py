"""Local API token generation and verification.

Protects the localhost API against calls from other local web pages or rogue browser
extensions. Token is stored in data/api_token.txt (chmod 0600 on POSIX) or supplied via
the BILIVAULT_API_TOKEN environment variable.
"""
from __future__ import annotations

import hmac
import os
import secrets

from app.config import DATA_DIR, ensure_dirs

TOKEN_FILE = DATA_DIR / "api_token.txt"
_cached_token: str | None = None


def get_api_token() -> str:
    global _cached_token
    env_token = os.environ.get("BILIVAULT_API_TOKEN", "").strip()
    if env_token:
        return env_token
    if _cached_token:
        return _cached_token
    ensure_dirs()
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            _cached_token = tok
            return tok
    tok = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(tok + "\n", encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except Exception:
        pass
    _cached_token = tok
    return tok


def reset_token_cache() -> None:
    global _cached_token
    _cached_token = None


def verify_token(provided: str | None) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(provided.strip(), get_api_token())
