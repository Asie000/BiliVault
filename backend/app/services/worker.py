"""Async queue worker: N concurrent consumers for network, global ASR lock, cancellation & SSE."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.config import FETCH_CONCURRENCY, TMP_DIR, WORKER_CONCURRENCY
from app.db import database as db
from app.services import asr_service, bili_service
from app.services.formatter import build_merged_text, clean_segments

logger = logging.getLogger("bilivault.worker")


class TaskCancelledError(Exception):
    """Raised inside a worker to abort the current task cleanly (user cancellation)."""


class SubtitleWorker:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self.fetch_sem = asyncio.Semaphore(FETCH_CONCURRENCY)
        self.subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._consumers: list[asyncio.Task] = []
        self._enqueued: set[int] = set()
        self._lock = asyncio.Lock()
        # In-memory thread-safe flags consulted from ASR progress callbacks
        self.cancel_flags: set[int] = set()
        self.force_tasks: set[int] = set()

    async def start(self) -> None:
        # Fresh loop-bound primitives per app lifespan (avoids cross-loop reuse in tests/reloads)
        self.queue = asyncio.Queue()
        self.fetch_sem = asyncio.Semaphore(FETCH_CONCURRENCY)
        self._lock = asyncio.Lock()
        self._consumers = []
        for i in range(max(0, WORKER_CONCURRENCY - len(self._consumers))):
            self._consumers.append(asyncio.create_task(self._run_loop(), name=f"bilivault-worker-{i}"))
        # Fail batches stuck in expanding state after a crash/restart
        await db.fail_stale_expanding_batches()
        # Clean orphaned temp audio (keep cookie jar)
        if TMP_DIR.exists():
            for p in TMP_DIR.iterdir():
                if p.is_file() and p.name != "cookies.txt" and p.suffix.lower() not in (".txt",):
                    try:
                        p.unlink()
                    except Exception:
                        pass
        # Recover tasks interrupted by a previous shutdown/crash.
        pending_ids = await db.reset_stale_tasks()
        for tid in pending_ids:
            self.cancel_flags.discard(tid)
            await self.enqueue(tid)

    async def stop(self) -> None:
        for c in self._consumers:
            if not c.done():
                c.cancel()
        for c in self._consumers:
            try:
                await c
            except (asyncio.CancelledError, Exception):
                pass
        self._consumers.clear()

    def request_cancel(self, task_id: int) -> None:
        self.cancel_flags.add(task_id)

    async def enqueue(self, task_id: int) -> None:
        async with self._lock:
            if task_id in self._enqueued:
                return
            self._enqueued.add(task_id)
        await self.queue.put(task_id)

    # ---------------- SSE pub/sub ----------------

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self.subscribers.discard(q)

    def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"type": event_type, "data": payload}
        for q in list(self.subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                # Slow consumer: never drop silently. Evict and signal close so the client
                # reconnects via SSE and performs a full state resync.
                self.subscribers.discard(q)
                try:
                    while True:
                        q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    q.put_nowait({"type": "__close__", "data": {"reason": "queue_overflow"}})
                except asyncio.QueueFull:
                    pass

    async def _update_task(self, task_id: int, **fields: Any) -> dict[str, Any] | None:
        t = await db.update_task(task_id, **fields)
        if t:
            self.broadcast("task", t)
        return t

    # ---------------- Main loop ----------------

    async def _run_loop(self) -> None:
        while True:
            task_id = await self.queue.get()
            async with self._lock:
                self._enqueued.discard(task_id)
            try:
                await self._process_task(task_id)
            except asyncio.CancelledError:
                raise
            except TaskCancelledError:
                await self._update_task(task_id, status="cancelled", error_msg="用户取消")
            except Exception as e:
                logger.exception("Task %s failed", task_id)
                cur = await db.get_task(task_id)
                if not cur or cur["status"] != "cancelled":
                    await self._update_task(task_id, status="failed", error_msg=str(e)[:500])
            finally:
                self.cancel_flags.discard(task_id)
                self.force_tasks.discard(task_id)
                self.queue.task_done()

    async def _process_task(self, task_id: int) -> None:
        task = await db.get_task(task_id)
        if not task or task["status"] != "pending" or task_id in self.cancel_flags:
            return

        bvid = task["bvid"]
        only_cid = task.get("cid")
        requested_page = task.get("requested_page")
        enable_asr = bool(task.get("enable_asr_fallback", 1))
        force_refresh = task_id in self.force_tasks

        await self._update_task(task_id, status="fetching", progress=2, error_msg=None)
        progress_state = {"last_overall": 2, "last_ts": 0.0, "last_pct": -1}

        def report_overall(overall: int, min_interval: float = 1.0, force: bool = False) -> None:
            now = time.monotonic()
            clamped = max(progress_state["last_overall"], min(99, int(overall)))
            if not force and (clamped - progress_state["last_pct"] < 2 or now - progress_state["last_ts"] < min_interval):
                return
            progress_state["last_overall"] = clamped
            progress_state["last_ts"] = now
            progress_state["last_pct"] = clamped
            asyncio.run_coroutine_threadsafe(self._update_task(task_id, progress=clamped), loop_ref)

        async with self.fetch_sem:
            video_info, pages = await bili_service.get_video_info_and_pages(bvid)
        await db.upsert_video(video_info)
        if task_id in self.cancel_flags:
            raise TaskCancelledError()

        if only_cid is not None:
            target_pages = [p for p in pages if p["cid"] == only_cid]
            if not target_pages:
                raise ValueError(f"视频 {bvid} 中不存在 cid={only_cid} 的分P")
        elif requested_page is not None:
            target_pages = [p for p in pages if p["page_num"] == requested_page]
            if not target_pages:
                raise ValueError(f"视频 {bvid} 中不存在 P{requested_page}")
        else:
            target_pages = pages

        # Retry skips episodes that already have non-empty subtitles unless forced.
        skipped_done = 0
        if not force_refresh:
            remaining_pages = []
            for p in target_pages:
                existing = await db.get_episode(p["cid"])
                if existing and existing.get("merged_text"):
                    skipped_done += 1
                else:
                    remaining_pages.append(p)
            target_pages = remaining_pages

        total_pages_all = max(1, len(target_pages) + skipped_done)
        loop_ref = asyncio.get_running_loop()
        errors: list[str] = []
        succeeded = skipped_done
        loop_pages = target_pages

        for idx, page in enumerate(loop_pages):
            if task_id in self.cancel_flags:
                raise TaskCancelledError()

            cid = page["cid"]
            part_title = page["part_title"]
            page_url = f"https://www.bilibili.com/video/{bvid}?p={page['page_num']}"
            done_units = skipped_done + idx
            base_progress = int(done_units / total_pages_all * 100)

            try:
                await self._update_task(task_id, status="fetching", progress=max(3, base_progress))

                segments: list[dict[str, Any]] = []
                source = "none"
                lang = "zh-CN"

                try:
                    async with self.fetch_sem:
                        segments, source, lang = await bili_service.fetch_official_subtitle(video_info["aid"], cid, bvid=bvid)
                except Exception as e:
                    errors.append(f"P{page['page_num']} 字幕接口异常: {str(e)[:120]}")

                segments = clean_segments(segments)
                if task_id in self.cancel_flags:
                    raise TaskCancelledError()

                if not segments and enable_asr:
                    # Channel 2: yt-dlp audio download + faster-whisper ASR
                    await self._update_task(task_id, status="downloading_audio", progress=max(5, base_progress))
                    audio_path = None
                    try:
                        def download_progress(pct: int) -> None:
                            report_overall(base_progress + int(pct / total_pages_all * 0.08))

                        audio_path = await asr_service.download_audio(
                            bvid,
                            cid,
                            page_url,
                            progress_cb=download_progress,
                            cancel_check=lambda: task_id in self.cancel_flags,
                        )
                        await self._update_task(task_id, status="transcribing", progress=max(progress_state["last_overall"], base_progress + 8))

                        def thread_safe_progress(pct: int) -> None:
                            if task_id in self.cancel_flags:
                                raise TaskCancelledError("任务已取消")
                            overall = min(99, base_progress + int(pct / total_pages_all * 0.95))
                            # Throttle DB writes & SSE broadcasts (at most ~1/sec and >=2% delta, plus final 100%).
                            report_overall(overall, min_interval=1.0, force=(pct >= 100))

                        segments, lang = await asr_service.transcribe_audio(audio_path, progress_cb=thread_safe_progress)
                        segments = clean_segments(segments)
                        source = "local_asr" if segments else "none"
                    finally:
                        if audio_path is not None:
                            for suffix_file in asr_service.TMP_DIR.glob(f"{bvid}_{cid}.*"):
                                if suffix_file.suffix.lower() != ".txt":
                                    try:
                                        suffix_file.unlink()
                                    except Exception:
                                        pass

                if task_id in self.cancel_flags:
                    raise TaskCancelledError()

                if segments:
                    succeeded += 1
                    merged_text = build_merged_text(segments)
                else:
                    merged_text = ""

                # Never clobber a previously extracted non-empty subtitle with an empty result.
                if not segments:
                    existing_ep = await db.get_episode(cid)
                    if existing_ep and existing_ep.get("merged_text"):
                        succeeded += 1
                        self.broadcast("episode", {"bvid": bvid, "cid": cid, "subtitle_source": existing_ep.get("subtitle_source")})
                        continue

                await db.upsert_episode(
                    cid=cid,
                    bvid=bvid,
                    page_num=page["page_num"],
                    part_title=part_title,
                    duration=page.get("duration"),
                    subtitle_source=source,
                    language=lang,
                    raw_subtitles=segments,
                    merged_text=merged_text,
                    video_title=video_info["title"],
                    uploader_name=video_info["uploader_name"],
                )
                self.broadcast("episode", {"bvid": bvid, "cid": cid, "subtitle_source": source})
            except TaskCancelledError:
                raise
            except asr_service.AudioDownloadCancelledError:
                raise TaskCancelledError("音频下载已取消")
            except Exception as e:
                if task_id in self.cancel_flags:
                    raise TaskCancelledError() from e
                errors.append(f"P{page['page_num']} 失败: {str(e)[:150]}")

            overall_done = min(99, int((done_units + 1) / total_pages_all * 100))
            await self._update_task(task_id, progress=overall_done)

        if succeeded == 0 and errors:
            await self._update_task(task_id, status="failed", error_msg="; ".join(errors)[:500])
        else:
            if errors:
                msg = "; ".join(errors)[:500]
            elif succeeded == 0 and not enable_asr:
                msg = "未找到官方/AI 字幕（未开启 Whisper 转写兜底）"
            else:
                msg = None
            await self._update_task(task_id, status="completed", progress=100, error_msg=msg)


worker = SubtitleWorker()
