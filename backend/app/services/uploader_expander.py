"""UP 主视频列表异步展开器（Fan-out）：

串行遍历 mid -> 分页拉取投稿（按发布时间倒序）-> 节流防风控 ->
limit / since_days / keyword 过滤 -> 与 videos / 活跃 tasks 去重 ->
批量写入 tasks（带 batch_id）并入队 -> SSE 推送 batch_progress。
"""
from __future__ import annotations

import asyncio
import random
import re
import time
import uuid
from datetime import datetime
from typing import Any

from bilibili_api import user

from app.config import REQUEST_INTERVAL_MAX, REQUEST_INTERVAL_MIN
from app.db import database as db
from app.services import bili_service
from app.services.worker import worker

# Keep strong references to background tasks so they are not garbage-collected.
_running_expansions: set[asyncio.Task] = set()
_expansion_tasks: dict[str, asyncio.Task] = {}
_batch_cancel_flags: set[str] = set()


def request_batch_cancel(batch_id: str) -> bool:
    """Signal a running expansion to stop. Returns True if a flag/task was signalled."""
    _batch_cancel_flags.add(batch_id)
    t = _expansion_tasks.get(batch_id)
    if t and not t.done():
        t.cancel()
    return True


def extract_mids(uploaders: list[str]) -> list[int]:
    """Extract unique numeric MIDs ONLY from space.bilibili.com URLs or pure numeric MID strings.

    Never match arbitrary numbers inside arbitrary text (years, ports, aids).
    """
    mids: list[int] = []
    seen: set[int] = set()
    for raw in uploaders or []:
        s = (raw or "").strip()
        if not s:
            continue
        m = (
            re.search(r"(?:https?://)?(?:[\w-]+\.)?space\.bilibili\.com/(\d+)", s)
            or re.fullmatch(r"(\d{3,15})", s)
        )
        if m:
            mid = int(m.group(1))
            if mid not in seen:
                seen.add(mid)
                mids.append(mid)
    return mids


async def fetch_uploader_videos_page(mid: int, pn: int = 1, ps: int = 30) -> tuple[list[dict[str, Any]], bool]:
    """Fetch one page of an uploader's videos ordered by publish date desc.

    Bilibili space API page size is fixed at 30. Pacing is handled by bili_service.throttle().
    Returns (items[{bvid,title,pubdate}], has_more).
    """
    await bili_service.ensure_buvid3()
    order_val = getattr(getattr(user, "VideoOrder", None), "PUBDATE", "pubdate")
    ps_fixed = max(1, min(int(ps or 30), 30))

    data: dict[str, Any] | None = None
    last_err: Exception | None = None
    for attempt in range(3):
        await bili_service.throttle()
        cred = bili_service.get_credential()
        u = user.User(uid=mid, credential=cred)
        try:
            try:
                data = await u.get_videos(ps=ps_fixed, pn=pn, order=order_val)
            except TypeError:
                data = await u.get_videos(ps=ps_fixed, pn=pn)
            last_err = None
            break
        except Exception as e:
            last_err = e
            s = str(e)
            if "412" in s or "-352" in s or "-799" in s or "412" in type(e).__name__:
                # Risk control hit: back off strongly before retry (cancellable via task.cancel()).
                await asyncio.sleep(15.0 * (attempt + 1))
                continue
            raise
    if last_err is not None:
        raise RuntimeError(
            f"UP主 {mid} 投稿列表接口触发 B 站风控 (412/-352)，已重试 3 次仍失败。"
            "请通过浏览器扩展「同步 Cookie」后再重试。"
        ) from last_err

    vlist = ((data or {}).get("list") or {}).get("vlist") or []
    page_info = (data or {}).get("page") or {}
    total = int(page_info.get("count") or 0)

    items = [
        {
            "bvid": v.get("bvid"),
            "title": v.get("title") or "",
            "pubdate": int(v.get("created") or v.get("pubdate") or 0),
        }
        for v in vlist
        if v.get("bvid")
    ]
    has_more = len(vlist) > 0 and (pn * ps_fixed < total if total else len(vlist) >= ps_fixed)
    return items, has_more


async def start_expansion_and_get_batch(
    *,
    uploaders: list[str],
    limit_per_uploader: int = 20,
    since_days: int | None = None,
    keyword: str | None = None,
    enable_asr_fallback: bool = True,
) -> dict[str, Any]:
    """Create batch DB row immediately (awaited by endpoint) then launch background fan-out."""
    mids = extract_mids(uploaders)
    if not mids:
        raise ValueError("未能从输入中识别出有效的 UP 主 MID（请提供 space.bilibili.com/{mid} 链接或纯数字 MID）")
    batch_id = f"B{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    batch = await db.create_batch(batch_id, "uploaders", len(mids))

    task = asyncio.create_task(
        _run_expansion(
            batch_id=batch_id,
            mids=mids,
            limit_per_uploader=max(1, min(limit_per_uploader, 200)),
            since_days=since_days,
            keyword=(keyword or "").strip() or None,
            enable_asr_fallback=enable_asr_fallback,
        )
    )
    _running_expansions.add(task)
    _expansion_tasks[batch_id] = task
    task.add_done_callback(_running_expansions.discard)
    task.add_done_callback(lambda _t, bid=batch_id: _expansion_tasks.pop(bid, None))
    return {"batch_id": batch_id, "status": "expanding", "batch": batch, "mids": mids}


async def _broadcast_batch(batch_id: str) -> dict[str, Any] | None:
    batch = await db.get_batch(batch_id)
    if batch:
        worker.broadcast("batch_progress", batch)
    return batch


async def _run_expansion(
    *,
    batch_id: str,
    mids: list[int],
    limit_per_uploader: int,
    since_days: int | None,
    keyword: str | None,
    enable_asr_fallback: bool,
) -> None:
    errors: list[str] = []
    cutoff_ts = time.time() - since_days * 86400 if since_days and since_days > 0 else None
    processed = 0
    failed_uploaders = 0
    enqueued = 0
    skipped = 0

    def check_cancelled() -> None:
        if batch_id in _batch_cancel_flags:
            raise asyncio.CancelledError()

    try:
        for mid in mids:
            check_cancelled()
            try:
                kept: list[dict[str, Any]] = []
                pn = 1
                ps = 30
                while len(kept) < limit_per_uploader and pn <= 20:
                    check_cancelled()
                    items, has_more = await fetch_uploader_videos_page(mid, pn=pn, ps=ps)
                    if not items:
                        break

                    stop_page = False
                    for it in items:
                        if cutoff_ts is not None and it["pubdate"] and it["pubdate"] < cutoff_ts:
                            stop_page = True
                            break
                        if keyword and keyword.lower() not in it["title"].lower():
                            continue
                        kept.append(it)
                        if len(kept) >= limit_per_uploader:
                            break

                    if stop_page or not has_more:
                        break
                    pn += 1
                    # Per-request pacing is handled by bili_service.throttle() (no double sleep here).

                cand_bvids = list(dict.fromkeys(it["bvid"] for it in kept if it.get("bvid")))
                # When ASR is enabled, don't permanently skip videos previously stored without subtitles.
                existing = await db.get_existing_or_active_bvids(
                    cand_bvids, only_with_subtitles=enable_asr_fallback
                )
                new_bvids = [b for b in cand_bvids if b not in existing]
                dup_count = len(cand_bvids) - len(new_bvids)

                new_tasks = await db.create_tasks_bulk(new_bvids, enable_asr_fallback=enable_asr_fallback, batch_id=batch_id)
                for t in new_tasks:
                    await worker.enqueue(t["id"])

                enqueued += len(new_tasks)
                skipped += dup_count
            except asyncio.CancelledError:
                raise
            except Exception as e:
                failed_uploaders += 1
                errors.append(f"MID {mid} 展开失败: {str(e)[:160]}")

            processed += 1
            await db.update_batch(
                batch_id,
                processed_uploaders=processed,
                enqueued_videos=enqueued,
                skipped_videos=skipped,
                error_msg="; ".join(errors)[:500] or None,
            )
            await _broadcast_batch(batch_id)

        if not errors:
            final_status = "completed"
        elif failed_uploaders >= len(mids):
            final_status = "failed"
        else:
            final_status = "partial"
        await db.update_batch(batch_id, status=final_status, error_msg="; ".join(errors)[:500] or None)
        await _broadcast_batch(batch_id)
    except asyncio.CancelledError:
        await db.update_batch(batch_id, status="cancelled", error_msg="用户取消批量展开")
        await _broadcast_batch(batch_id)
    except Exception as e:
        await db.update_batch(batch_id, status="failed", error_msg=str(e)[:500])
        await _broadcast_batch(batch_id)
    finally:
        _batch_cancel_flags.discard(batch_id)
