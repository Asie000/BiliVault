"""Cookie sync & login status endpoints."""
from __future__ import annotations

from fastapi import APIRouter

from app.db.models import CookieSyncRequest
from app.services import asr_service, bili_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/cookies")
async def sync_cookies(body: CookieSyncRequest):
    cookies = bili_service.load_cookies()
    if body.cookie:
        cookies.update(bili_service.parse_cookie_header(body.cookie))
    if body.sessdata:
        cookies["SESSDATA"] = body.sessdata
    if body.bili_jct:
        cookies["bili_jct"] = body.bili_jct
    if body.buvid3:
        cookies["buvid3"] = body.buvid3

    bili_service.save_cookies(cookies, body.cookie_details)
    status = await bili_service.check_login()
    return {"ok": True, "saved_keys": sorted(cookies.keys()), "login": status}


@router.delete("/cookies")
async def clear_cookies():
    bili_service.clear_cookies()
    return {"ok": True}


@router.get("/status")
async def auth_status():
    return {"login": await bili_service.check_login(), "asr": asr_service.get_model_status()}
