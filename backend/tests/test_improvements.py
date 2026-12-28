"""Tests for review-driven improvements: CORS, cancel, retry-skip, delete, paragraphs, stale batches."""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.db import database as db
from app.main import app
from app.services import asr_service, bili_service
from app.services.worker import worker


def _prep_client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "imp.db")
    worker.cancel_flags.clear()
    worker.force_tasks.clear()
    worker.subscribers.clear()
    return TestClient(app)


def _wait_done(client: TestClient, task_id: int, expected: str = "completed", timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = client.get("/api/tasks").json()["items"]
        cur = next(x for x in rows if x["id"] == task_id)
        if cur["status"] in ("completed", "failed", "cancelled"):
            assert cur["status"] == expected, f"task {task_id} got {cur['status']}: {cur.get('error_msg')}"
            return cur
        time.sleep(0.05)
    raise AssertionError(f"task {task_id} timed out")


def test_cors_restricted(tmp_path, monkeypatch):
    with _prep_client(tmp_path, monkeypatch) as client:
        bad = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
        assert bad.status_code == 200
        assert "access-control-allow-origin" not in bad.headers

        ext_origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        good_ext = client.get("/api/health", headers={"Origin": ext_origin})
        assert good_ext.headers.get("access-control-allow-origin") == ext_origin

        bad_ext = client.get("/api/health", headers={"Origin": "chrome-extension://not-a-valid-id"})
        assert "access-control-allow-origin" not in bad_ext.headers

        good_web = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
        assert good_web.headers.get("access-control-allow-origin") == "http://localhost:5173"

        preflight = client.options(
            "/api/auth/cookies",
            headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"},
        )
        assert preflight.status_code == 400
        assert "access-control-allow-origin" not in preflight.headers

        s = client.get("/api/settings").json()
        assert s["whisper_language"] == "auto"


def test_cancel_during_asr(tmp_path, monkeypatch):
    monkeypatch.setattr(asr_service, "TMP_DIR", tmp_path)

    async def fake_info(bvid: str):
        return (
            {
                "bvid": bvid, "aid": 1, "title": "可取消视频", "uploader_name": "U", "uploader_mid": 2,
                "pubdate": 1700000000, "duration": 100, "tags_json": "[]",
            },
            [{"cid": 10101, "page_num": 1, "part_title": "全片", "duration": 100}],
        )

    async def empty_sub(aid: int, cid: int, bvid: str | None = None):
        return [], "none", "zh-CN"

    async def fake_dl(bvid: str, cid: int, url: str, progress_cb=None, cancel_check=None):
        p = tmp_path / f"{bvid}_{cid}.m4a"
        p.write_bytes(b"audio")
        return p

    import asyncio

    async def slow_transcribe(audio_path, progress_cb=None):
        for i in range(40):
            await asyncio.sleep(0.05)
            if progress_cb:
                progress_cb((i + 1) * 2)
        return [{"from": 0, "to": 1, "content": "不应入库的内容"}], "zh"

    monkeypatch.setattr(bili_service, "get_video_info_and_pages", fake_info)
    monkeypatch.setattr(bili_service, "fetch_official_subtitle", empty_sub)
    monkeypatch.setattr(asr_service, "download_audio", fake_dl)
    monkeypatch.setattr(asr_service, "transcribe_audio", slow_transcribe)

    with _prep_client(tmp_path, monkeypatch) as client:
        t = client.post("/api/tasks", json={"items": ["BVcncl000001"], "enable_asr_fallback": True}).json()["created"][0]
        deadline = time.time() + 5
        while time.time() < deadline:
            cur = next(x for x in client.get("/api/tasks").json()["items"] if x["id"] == t["id"])
            if cur["status"] == "transcribing":
                break
            time.sleep(0.05)
        c_res = client.post(f"/api/tasks/{t['id']}/cancel")
        assert c_res.status_code == 200 and c_res.json()["status"] == "cancelled"

        _wait_done(client, t["id"], expected="cancelled")
        time.sleep(0.2)
        detail = client.get("/api/videos/BVcncl000001").json()
        assert all(e["subtitles"] == [] for e in detail["episodes"])  # cancelled ASR never saved

        # Cancel is idempotent on non-active tasks; retry after cancel is allowed
        assert client.post(f"/api/tasks/{t['id']}/cancel").json()["status"] == "cancelled"


def test_skip_done_paragraphs_and_delete_cleans_fts(tmp_path, monkeypatch):
    async def fake_info(bvid: str):
        return (
            {
                "bvid": bvid, "aid": 1, "title": "部分完成视频", "uploader_name": "UP主A", "uploader_mid": 9,
                "pubdate": 1700000000, "duration": 100, "tags_json": "[]",
            },
            [
                {"cid": 20001, "page_num": 1, "part_title": "P1", "duration": 50},
                {"cid": 20002, "page_num": 2, "part_title": "P2", "duration": 50},
            ],
        )

    fetched_cids: list[int] = []
    mode = {"p2_available": False}

    async def fake_sub(aid: int, cid: int, bvid: str | None = None):
        fetched_cids.append(cid)
        if cid == 20002 and not mode["p2_available"]:
            return [], "none", "zh-CN"
        return [{"from": 0, "to": 2, "content": f"银河铁道之夜独特句子编号{cid}。"}], "bilibili_api", "zh-CN"

    monkeypatch.setattr(bili_service, "get_video_info_and_pages", fake_info)
    monkeypatch.setattr(bili_service, "fetch_official_subtitle", fake_sub)

    with _prep_client(tmp_path, monkeypatch) as client:
        # First run: P1 has subtitle, P2 has none (ASR disabled)
        t1 = client.post("/api/tasks", json={"items": ["BVrty0000001"], "enable_asr_fallback": False}).json()["created"][0]
        t1_done = _wait_done(client, t1["id"])
        assert "未找到官方/AI 字幕" not in (t1_done.get("error_msg") or "")  # P1 succeeded

        detail = client.get("/api/videos/BVrty0000001").json()
        p1 = next(e for e in detail["episodes"] if e["cid"] == 20001)
        p2 = next(e for e in detail["episodes"] if e["cid"] == 20002)
        assert p1["paragraphs"] and p1["paragraphs"][0]["text"]
        assert p2["paragraphs"] == []

        # Second run skips already-extracted P1 and only fetches P2
        mode["p2_available"] = True
        fetched_cids.clear()
        t2 = client.post("/api/tasks", json={"items": ["BVrty0000001"], "enable_asr_fallback": False}).json()["created"][0]
        _wait_done(client, t2["id"])
        assert 20001 not in fetched_cids and 20002 in fetched_cids

        # Force retry re-fetches both pages
        mode["p2_available"] = True
        fetched_cids.clear()
        rr = client.post(f"/api/tasks/{t2['id']}/retry", json={"force": True})
        assert rr.status_code == 200, rr.text
        _wait_done(client, t2["id"])
        assert sorted(fetched_cids) == [20001, 20002]

        # Delete video cleans episodes and FTS rows
        s_before = client.get("/api/search", params={"q": "银河铁道"}).json()
        assert any(r["bvid"] == "BVrty0000001" for r in s_before["results"])
        d = client.delete("/api/videos/BVrty0000001")
        assert d.status_code == 200 and d.json()["ok"] is True
        assert client.get("/api/videos/BVrty0000001").status_code == 404
        s_after = client.get("/api/search", params={"q": "银河铁道"}).json()
        assert not any(r["bvid"] == "BVrty0000001" for r in s_after["results"])


def test_stale_expanding_batch_marked_failed_on_startup(tmp_path, monkeypatch):
    with _prep_client(tmp_path, monkeypatch) as client:
        async def seed():
            await db.create_batch("BSTALE001", "uploaders", 3)

        client.portal.call(seed)
        # Simulate restart: lifespan already ran, call start() recovery logic directly via db helper
        async def recover():
            await db.fail_stale_expanding_batches()

        client.portal.call(recover)
        b = client.get("/api/batches/BSTALE001").json()
        assert b["status"] == "failed" and "重启" in b["error_msg"]
