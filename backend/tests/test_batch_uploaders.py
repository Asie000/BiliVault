"""Tests for batch UP主 import (fan-out expansion, filtering, dedupe, SSE)."""
from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app.db import database as db
from app.main import app
from app.services import bili_service, uploader_expander
from app.services.worker import worker


def test_extract_mids_dedupe():
    items = [
        "https://space.bilibili.com/123456",
        "123456",
        "space.bilibili.com/789012?from=search",
        "https://space.bilibili.com/123456/video",
        "bad-input",
    ]
    assert uploader_expander.extract_mids(items) == [123456, 789012]


@pytest.mark.asyncio
async def test_expansion_filter_and_sse(tmp_path, monkeypatch):
    db_file = tmp_path / "exp.db"
    monkeypatch.setattr(db, "DB_PATH", db_file)
    await db.init_db(db_file)

    # Avoid real sleeps during unit test
    monkeypatch.setattr(uploader_expander, "REQUEST_INTERVAL_MIN", 0.0)
    monkeypatch.setattr(uploader_expander, "REQUEST_INTERVAL_MAX", 0.0)

    now = int(time.time())
    pages = {
        # mid=111: p1 has 3 videos (one too old beyond 10 days)
        111: {
            1: (
                [
                    {"bvid": "BV1110000001", "title": "深度学习课程 第一讲", "pubdate": now - 86400},
                    {"bvid": "BV1110000002", "title": "闲聊日常 vlog", "pubdate": now - 2 * 86400},
                    {"bvid": "BV1110000003", "title": "深度学习课程 第二讲", "pubdate": now - 40 * 86400},
                ],
                True,
            )
        }
    }

    calls: list[tuple[int, int]] = []

    async def fake_page(mid: int, pn: int = 1, ps: int = 50):
        calls.append((mid, pn))
        return pages.get(mid, {}).get(pn, ([], False))

    monkeypatch.setattr(uploader_expander, "fetch_uploader_videos_page", fake_page)

    # Stub worker.process so enqueued tasks stay pending and don't trigger real Bilibili fetches
    async def noop_process(task_id: int):
        return

    monkeypatch.setattr(worker, "_process_task", noop_process)
    worker.queue = asyncio.Queue()
    worker._enqueued.clear()

    q = worker.subscribe()
    try:
        batch_id = f"BTEST_{now}"
        b = await db.create_batch(batch_id, "uploaders", 1)
        task = asyncio.create_task(
            uploader_expander._run_expansion(
                batch_id=batch_id, mids=[111, 222], limit_per_uploader=20,
                since_days=10, keyword="深度学习", enable_asr_fallback=True,
            )
        )
        sse_types = []
        while not task.done() or not q.empty():
            try:
                msg = await asyncio.wait_for(q.get(), timeout=0.2)
                if msg["type"] == "batch_progress":
                    sse_types.append(msg["data"])
            except asyncio.TimeoutError:
                break
        await task

        # Final batch record
        final = await db.get_batch(batch_id)
        # Keyword filter removed vlog; since_days=10 cutoff stopped before the 40-day-old video on p1
        assert final["enqueued_videos"] == 1
        assert final["processed_uploaders"] == 2
        assert final["status"] == "completed"
        assert (111, 1) in calls and (111, 2) not in calls  # stopped pagination on since_days cutoff
        assert len(sse_types) >= 3  # progress pushed after each uploader + final

        tasks = await db.list_tasks(batch_id=batch_id)
        assert len(tasks) == 1 and tasks[0]["bvid"] == "BV1110000001" and tasks[0]["batch_id"] == batch_id

        # Second run: candidate is already active in tasks -> skipped_videos increments, enqueued 0
        batch_id2 = f"BTEST2_{now}"
        await db.create_batch(batch_id2, "uploaders", 1)
        await uploader_expander._run_expansion(
            batch_id=batch_id2, mids=[111], limit_per_uploader=20,
            since_days=10, keyword="深度学习", enable_asr_fallback=True,
        )
        final2 = await db.get_batch(batch_id2)
        assert final2["enqueued_videos"] == 0 and final2["skipped_videos"] == 1
    finally:
        worker.unsubscribe(q)


def test_batch_uploader_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "api_exp.db")

    async def fake_page(mid: int, pn: int = 1, ps: int = 50):
        return ([{"bvid": "BVbatch00001", "title": "测试视频", "pubdate": int(time.time())}], False)

    monkeypatch.setattr(uploader_expander, "fetch_uploader_videos_page", fake_page)
    monkeypatch.setattr(uploader_expander, "REQUEST_INTERVAL_MIN", 0.0)
    monkeypatch.setattr(uploader_expander, "REQUEST_INTERVAL_MAX", 0.0)

    async def noop_process(task_id: int):
        return

    monkeypatch.setattr(worker, "_process_task", noop_process)
    worker.queue = asyncio.Queue()
    worker.subscribers.clear()
    worker._enqueued.clear()

    with TestClient(app) as client:
        r = client.post("/api/tasks/batch-uploaders", json={
            "uploaders": ["https://space.bilibili.com/123456", "123456"],
            "limit_per_uploader": 5,
        })
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["status"] == "expanding" and data["batch_id"].startswith("B")

        bid = data["batch_id"]
        deadline = time.time() + 5
        b = None
        while time.time() < deadline:
            b = client.get(f"/api/batches/{bid}").json()
            if b["status"] != "expanding":
                break
            time.sleep(0.05)

        assert b["status"] == "completed"
        assert b["total_uploaders"] == 1  # duplicate MID deduped
        assert b["enqueued_videos"] == 1

        tlist = client.get(f"/api/tasks?batch_id={bid}").json()["items"]
        assert len(tlist) == 1 and tlist[0]["batch_id"] == bid


def test_normal_tasks_endpoint_accepts_uploader_homepage(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "mixed.db")

    async def fake_page(mid: int, pn: int = 1, ps: int = 50):
        return ([{"bvid": f"BVup{mid:07d}", "title": "UP主视频", "pubdate": int(time.time())}], False)

    monkeypatch.setattr(uploader_expander, "fetch_uploader_videos_page", fake_page)
    monkeypatch.setattr(uploader_expander, "REQUEST_INTERVAL_MIN", 0.0)
    monkeypatch.setattr(uploader_expander, "REQUEST_INTERVAL_MAX", 0.0)

    async def fake_resolve(items):
        import re
        found = [m.group(0) for s in items if (m := re.search(r"BV[0-9A-Za-z]{10}", s))]
        return {"bvids": list(dict.fromkeys(found)), "errors": []}

    monkeypatch.setattr(bili_service, "resolve_items_to_bvids", fake_resolve)

    async def noop_process(task_id: int):
        return

    monkeypatch.setattr(worker, "_process_task", noop_process)
    worker.queue = asyncio.Queue()
    worker.subscribers.clear()
    worker._enqueued.clear()

    with TestClient(app) as client:
        r = client.post("/api/tasks", json={
            "items": [
                "BV1abc123456",
                "https://space.bilibili.com/111222/video",
                "https://space.bilibili.com/333444",
                "111222",
            ],
            "limit_per_uploader": 5,
            "enable_asr_fallback": False,
        })
        assert r.status_code == 200, r.text
        data = r.json()
        assert len(data["created"]) == 1  # the single explicit BV
        # Two distinct UP主主页 (111222 deduped from URL+MID, 333444 separate) -> 1 batch with 2 uploaders
        assert len(data["batches"]) == 1
        bid = data["batches"][0]["batch_id"]
        assert data["batches"][0]["uploaders"] == [111222, 333444]

        deadline = time.time() + 5
        b = None
        while time.time() < deadline:
            b = client.get(f"/api/batches/{bid}").json()
            if b["status"] != "expanding":
                break
            time.sleep(0.05)
        assert b["status"] == "completed"
        assert b["enqueued_videos"] == 2
