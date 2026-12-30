"""Video list/detail, FTS5 search & ZIP export endpoints."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.config import EXPORT_DIR
from app.db import database as db
from app.db.models import ExportZipRequest
from app.services import exporter
from app.services.formatter import merge_paragraphs, render_markdown, render_srt

router = APIRouter(prefix="/api", tags=["videos"])


@router.get("/videos")
async def list_videos(page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), q: str | None = None):
    return await db.list_videos(page=page, page_size=page_size, q=q)


@router.get("/videos/{bvid}")
async def get_video_detail(bvid: str):
    detail = await db.get_video_detail(bvid)
    if not detail:
        raise HTTPException(status_code=404, detail="视频不存在")
    # Pre-render convenient reading formats for each episode.
    for ep in detail["episodes"]:
        ep["markdown"] = render_markdown(
            bvid=detail["bvid"],
            cid=ep["cid"],
            page_num=ep["page_num"],
            part_title=ep.get("part_title") or "",
            title=detail["title"],
            uploader_name=detail.get("uploader_name") or "",
            pubdate=detail.get("pubdate"),
            subtitle_source=ep.get("subtitle_source") or "none",
            tags=json.loads(detail["tags_json"]) if detail.get("tags_json") else [],
            segments=ep.get("subtitles") or [],
        ) if ep.get("subtitles") else ""
        ep["srt"] = render_srt(ep.get("subtitles") or []) if ep.get("subtitles") else ""
        ep["paragraphs"] = merge_paragraphs(ep.get("subtitles") or []) if ep.get("subtitles") else []
    return detail


@router.delete("/videos/{bvid}")
async def delete_video(bvid: str):
    ok = await db.delete_video(bvid)
    if not ok:
        raise HTTPException(status_code=404, detail="视频不存在")
    return {"ok": True}


@router.get("/stats")
async def get_stats():
    return await db.get_library_stats()


@router.get("/search")
async def search(
    q: str = Query(..., min_length=1),
    limit: int = Query(default=50, ge=1, le=200),
    uploader: str | None = Query(default=None),
    source: str | None = Query(default=None),
):
    results = await db.search_subtitles(q, limit=limit, uploader=uploader, source=source)
    return {"query": q, "uploader": uploader, "source": source, "results": results}


@router.post("/exports/zip")
async def export_zip(body: ExportZipRequest):
    items = []
    for bvid in body.bvids:
        d = await db.get_video_detail(bvid)
        if d:
            items.append(d)
    if not items:
        raise HTTPException(status_code=404, detail="未找到可导出的视频记录")
    try:
        # Offload blocking zip compression to a thread so the event loop stays responsive.
        result = await asyncio.to_thread(exporter.export_videos_zip, items)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"打包失败: {e}")
    return result


@router.get("/exports/download/{filename}")
async def download_zip(filename: str):
    safe = Path(filename).name
    if safe != filename or not safe.endswith(".zip"):
        raise HTTPException(status_code=400, detail="非法文件名")
    path = EXPORT_DIR / safe
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(str(path), media_type="application/zip", filename=safe)


@router.delete("/exports/{filename}")
async def delete_export(filename: str):
    safe = Path(filename).name
    if safe != filename or not safe.endswith(".zip"):
        raise HTTPException(status_code=400, detail="非法文件名")
    path = EXPORT_DIR / safe
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    path.unlink()
    return {"ok": True, "filename": safe}


@router.get("/exports")
async def list_exports():
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(EXPORT_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "items": [
            {"filename": f.name, "size": f.stat().st_size, "download_url": f"/api/exports/download/{f.name}"}
            for f in files[:100]
        ]
    }
