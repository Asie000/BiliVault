"""ZIP archive packager with fixed naming rules -> data/exports/."""
from __future__ import annotations

import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import EXPORT_DIR
from app.services.formatter import render_markdown, render_srt

ILLEGAL_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def sanitize_filename(name: str, max_len: int = 60) -> str:
    s = ILLEGAL_CHARS_RE.sub("_", name or "").strip().rstrip(".")
    s = re.sub(r"\s+", " ", s)
    return s[:max_len].strip().rstrip(".") or "未命名"


def build_zip_filename(videos_count: int, uploader: str = "", title: str = "", bvid: str = "") -> str:
    now = datetime.now()
    if videos_count == 1 and bvid:
        up = sanitize_filename(uploader, 20)
        short_title = sanitize_filename(title, 30)
        return f"BiliVault_{now.strftime('%Y%m%d_%H%M%S')}_{up}_{short_title}_{bvid}.zip"
    ts = now.strftime("%Y%m%d_%H%M%S")
    return f"BiliVault_Batch_{ts}_{videos_count}videos.zip"


def _md_cell(value: Any) -> str:
    """Escape Markdown table cell text (pipes and newlines break table rows)."""
    return str(value or "").replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def export_videos_zip(videos_with_episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Pack videos (each with 'episodes' list containing raw 'subtitles') into a ZIP."""
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    videos_with_episodes = [v for v in videos_with_episodes if v]
    count = len(videos_with_episodes)
    if count == 0:
        raise ValueError("No videos to export")

    first = videos_with_episodes[0]
    filename = build_zip_filename(
        count,
        uploader=first.get("uploader_name") or "",
        title=first.get("title") or "",
        bvid=first.get("bvid") or "",
    )
    zip_path = EXPORT_DIR / filename
    suffix = 1
    while zip_path.exists():
        stem = Path(filename).stem
        zip_path = EXPORT_DIR / f"{stem}_{suffix}.zip"
        suffix += 1
    filename = zip_path.name

    index_lines = [
        "# BiliVault 字幕归档索引",
        "",
        f"- 导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 视频数量：{count}",
        "",
        "| # | 视频标题 | UP主 | 链接 | 字幕来源 | 分P数 |",
        "| - | --- | --- | --- | --- | --- |",
    ]

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for v in videos_with_episodes:
            bvid = v["bvid"]
            uploader = v.get("uploader_name") or "未知UP主"
            folder = f"{sanitize_filename(uploader, 30)}_{bvid}"
            tags = v.get("tags")
            if isinstance(tags, str):
                import json
                try:
                    tags = json.loads(tags)
                except Exception:
                    tags = []
            episodes = sorted(v.get("episodes") or [], key=lambda e: e.get("page_num", 1))
            sources = sorted({e.get("subtitle_source") or "none" for e in episodes if e.get("subtitle_source")})
            index_lines.append(
                f"| {len(index_lines) - 6} | {_md_cell(v.get('title', bvid))} | {_md_cell(uploader)} | "
                f"https://www.bilibili.com/video/{bvid} | {_md_cell(', '.join(sources) or '无')} | {len(episodes)} |"
            )

            for ep in episodes:
                if not ep.get("subtitles"):
                    continue
                page_num = ep.get("page_num") or 1
                part_title = ep.get("part_title") or f"第{page_num}P"
                base = f"P{page_num}_{sanitize_filename(part_title, 50)}"
                md = render_markdown(
                    bvid=bvid,
                    cid=ep.get("cid") or 0,
                    page_num=page_num,
                    part_title=part_title,
                    title=v.get("title") or "",
                    uploader_name=uploader,
                    pubdate=v.get("pubdate"),
                    subtitle_source=ep.get("subtitle_source") or "none",
                    tags=tags or [],
                    segments=ep["subtitles"],
                )
                srt = render_srt(ep["subtitles"])
                zf.writestr(f"{folder}/{base}.md", md.encode("utf-8"))
                zf.writestr(f"{folder}/{base}.srt", srt.encode("utf-8"))

        zf.writestr("index.md", "\n".join(index_lines) + "\n")

    return {
        "filename": filename,
        "path": str(zip_path.resolve()),
        "download_url": f"/api/exports/download/{filename}",
        "count": count,
    }
