"""Live smoke test against real Bilibili (no mocks).

Usage (from backend/):
  .venv/Scripts/python.exe scripts/smoke_live.py [BV号]
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import database as db
from app.services import exporter, uploader_expander
from app.services.worker import SubtitleWorker


async def find_video_with_subtitle() -> str:
    # Pull a batch of real videos from a knowledge uploader and find one with CC subtitles.
    import httpx
    from app.config import USER_AGENT
    from app.services import bili_service

    uploader, _ = await uploader_expander.fetch_uploader_videos_page(546195, pn=1, ps=20)
    # Also try well-known creator 老师好我叫何同学 (uid 163637592)
    uploader2, _ = await uploader_expander.fetch_uploader_videos_page(163637592, pn=1, ps=10)
    candidates = [x["bvid"] for x in (uploader2 + uploader) if x.get("bvid")]
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"}, cookies=bili_service.load_cookies()) as c:
        for bvid in candidates[:10]:
            info, pages = await bili_service.get_video_info_and_pages(bvid)
            r = await c.get("https://api.bilibili.com/x/player/v2", params={"aid": info["aid"], "cid": pages[0]["cid"]})
            subs = ((r.json().get("data") or {}).get("subtitle") or {}).get("subtitles") or []
            if subs:
                print(f"[smoke] Found video with {len(subs)} subtitles: {bvid} {info['title'][:40]}")
                return bvid
    # Fallback to known classic BV even if no sub -> tests no-subtitle path without ASR
    return candidates[0] if candidates else "BV1GJ411x7h7"


async def main() -> None:
    await db.init_db()
    bvid = sys.argv[1] if len(sys.argv) > 1 else await find_video_with_subtitle()

    w = SubtitleWorker()
    await w.start()
    try:
        t = await db.create_task(bvid=bvid, enable_asr_fallback=False)  # keep smoke fast (no Whisper model download)
        await w.enqueue(t["id"])
        for _ in range(120):
            await asyncio.sleep(0.5)
            cur = await db.get_task(t["id"])
            if cur and cur["status"] in ("completed", "failed"):
                print(f"[smoke] Task #{cur['id']} -> {cur['status']} (progress={cur['progress']}%, err={cur['error_msg']})")
                break
        detail = await db.get_video_detail(bvid)
        if not detail:
            raise SystemExit("Video detail not saved")
        eps = [e for e in detail["episodes"] if e.get("subtitles")]
        print(f"[smoke] Episodes in DB: {len(detail['episodes'])}, with subtitles: {len(eps)}")
        if eps:
            sample_text = eps[0]["subtitles"][len(eps[0]["subtitles"]) // 2]["content"]
            kw = sample_text[:4] if len(sample_text) >= 4 else sample_text[:2]
            hits = await db.search_subtitles(kw)
            print(f"[smoke] FTS search '{kw}' -> {len(hits)} hit(s)")
            res = exporter.export_videos_zip([detail])
            print(f"[smoke] Exported ZIP: {res['path']}")
    finally:
        await w.stop()


if __name__ == "__main__":
    asyncio.run(main())
