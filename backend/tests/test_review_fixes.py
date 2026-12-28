"""Regression tests for the second-round security & reliability review."""
from __future__ import annotations

import asyncio
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import FETCH_CONCURRENCY
from app.db import database as db
from app.main import app
from app.security import get_api_token
from app.services import asr_service, bili_service, exporter, uploader_expander
from app.services.worker import worker


def test_token_auth_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "auth.db")
    tok = get_api_token()
    with TestClient(app) as raw_client:
        # TestClient from conftest injects token by default; pass explicit empty header override
        r = raw_client.get("/api/tasks", headers={"X-BiliVault-Token": ""})
        assert r.status_code == 401
        r2 = raw_client.post("/api/auth/cookies", json={"sessdata": "x"}, headers={"X-BiliVault-Token": "wrong"})
        assert r2.status_code == 401
        assert raw_client.get("/api/health").status_code == 200
        # Query token accepted (EventSource / <a download> support)
        with raw_client.stream("GET", f"/api/events?token={tok}", headers={"X-BiliVault-Token": ""}) as resp:
            assert resp.status_code == 200
        # Authenticated normal request works
        ok = raw_client.get("/api/tasks")
        assert ok.status_code == 200


@pytest.mark.asyncio
async def test_short_link_ssrf_and_redirect_guard(monkeypatch):
    requested: list[str] = []

    class _Resp:
        def __init__(self, status=200, url="", headers=None):
            self.status_code = status
            self.url = url
            self.headers = headers or {}

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def head(self, url, follow_redirects=False):
            requested.append(url)
            assert follow_redirects is False
            if url.startswith("https://b23.tv/evil"):
                return _Resp(302, url=url, headers={"location": "https://evil.example/steal"})
            return _Resp(200, url=url)

        async def get(self, *a, **kw):
            raise AssertionError("must not call get on non-B站 URL")

    class _NS:
        AsyncClient = _Client
        Cookies = bili_service.httpx.Cookies

    monkeypatch.setattr(bili_service, "httpx", _NS)

    res = await bili_service.resolve_items_to_bvids([
        "https://evil.example/?x=b23.tv",
        "https://b23.tv.evil.com/abc",
        "https://b23.tv/evil",
    ])
    assert res["bvids"] == []
    assert len(res["errors"]) == 3
    # Only the real b23.tv short link was HEAD-requested, never evil.example
    assert requested == ["https://b23.tv/evil"]


@pytest.mark.asyncio
async def test_subtitle_download_omits_cookies(monkeypatch):
    seen_clients: list[dict] = []

    class _Resp:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            return None

    class _Client:
        def __init__(self, **kw):
            self.kw = kw
            seen_clients.append(kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            if "player/v2" in url:
                return _Resp({
                    "code": 0,
                    "data": {"subtitle": {"subtitles": [{"lan": "zh-CN", "lan_doc": "中文", "subtitle_url": "https://aisubtitle.hdslb.com/bfs/subtitle/x.json"}]}},
                })
            assert "cookies" not in self.kw and "cookiefile" not in self.kw
            return _Resp({"body": [{"from": 0, "to": 1, "content": "hi"}]})

    monkeypatch.setattr(bili_service.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(bili_service, "throttle", lambda: _no_coro())
    monkeypatch.setattr(bili_service, "_bili_cookie_jar", lambda cookies=None: None)

    segs, source, lan = await bili_service.fetch_official_subtitle(1, 2, bvid="BV1xx411c7mD")
    assert len(segs) == 1
    assert len(seen_clients) == 2
    assert "cookies" not in seen_clients[1]


async def _no_coro():
    return None


@pytest.mark.asyncio
async def test_favlist_multi_page_and_error_code(monkeypatch):
    class _Resp:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None):
            if "favlist_ok" in url:
                pass
            pn = params["pn"]
            ps = params["ps"]
            assert ps == 20
            if pn == 1:
                medias = [{"bvid": f"BV1a{i:09d}"[:12]} for i in range(20)]
                # Use valid 12-char BVs
                medias = [{"bvid": f"BV{i:010d}"} for i in range(20)]
                return _Resp({"code": 0, "data": {"has_more": True, "medias": medias}})
            return _Resp({"code": 0, "data": {"has_more": False, "medias": []}})

    class _NS:
        AsyncClient = _Client
        Cookies = bili_service.httpx.Cookies

    monkeypatch.setattr(bili_service, "httpx", _NS)
    monkeypatch.setattr(bili_service, "throttle", _no_coro)
    monkeypatch.setattr(bili_service, "_bili_cookie_jar", lambda cookies=None: None)
    res = await bili_service.resolve_items_to_bvids(["https://space.bilibili.com/123/favlist?fid=1"])
    assert len(res["bvids"]) == 20
    assert res["errors"] == []

    class _ErrClient(_Client):
        async def get(self, url, params=None):
            return _Resp({"code": -403, "message": "无权限", "data": None})

    class _ErrNS(_NS):
        AsyncClient = _ErrClient

    monkeypatch.setattr(bili_service, "httpx", _ErrNS)
    res2 = await bili_service.resolve_items_to_bvids(["https://space.bilibili.com/123/favlist?fid=2"])
    assert res2["bvids"] == [] and len(res2["errors"]) == 1 and "-403" in res2["errors"][0]


def test_delete_and_cancel_clean_worker_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "mem.db")
    worker.force_tasks.clear()
    worker.cancel_flags.clear()
    assert worker.fetch_sem._value == FETCH_CONCURRENCY

    async def fake_resolve(items):
        return {"bvids": ["BV1mem000001"], "errors": []}

    monkeypatch.setattr(bili_service, "resolve_items_to_bvids", fake_resolve)

    async def slow_proc(task_id):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            raise

    monkeypatch.setattr(worker, "_process_task", slow_proc)

    with TestClient(app) as client:
        tid = client.post("/api/tasks", json={"items": ["BV1mem000001"]}).json()["created"][0]["id"]
        time.sleep(0.2)
        worker.force_tasks.add(tid)
        client.post(f"/api/tasks/{tid}/cancel")
        assert tid not in worker.force_tasks

        # Create another active task and delete it: cancel flag must be set
        worker.force_tasks.add(tid)
        client.post(f"/api/tasks/{tid}/retry", json={"force": False})
        worker.force_tasks.add(tid)
        # Ensure row marked active for delete logic
        client.portal.call(lambda: db.update_task(tid, status="fetching"))
        d = client.delete(f"/api/tasks/{tid}")
        assert d.status_code == 200 and d.json()["ok"] is True
        assert tid not in worker.force_tasks
        assert tid in worker.cancel_flags
    worker.cancel_flags.clear()
    worker.force_tasks.clear()


@pytest.mark.asyncio
async def test_short_keyword_uses_trigram_fts_table(tmp_path, monkeypatch):
    db_file = tmp_path / "short.db"
    monkeypatch.setattr(db, "DB_PATH", db_file)
    await db.init_db(db_file)
    await db.upsert_video({
        "bvid": "BVshort000001", "aid": 1, "title": "番剧评测", "uploader_name": "阿宅",
        "uploader_mid": 1, "pubdate": 1700000000, "duration": 60, "tags_json": "[]",
    })
    segs = [{"from": 5, "to": 8, "content": "这番的配乐真的很神，画质也棒"}]
    await db.upsert_episode(
        cid=888, bvid="BVshort000001", page_num=1, part_title="正片", duration=60,
        subtitle_source="bilibili_api", language="zh-CN", raw_subtitles=segs,
        merged_text="这番的配乐真的很神，画质也棒", video_title="番剧评测", uploader_name="阿宅",
    )
    r2 = await db.search_subtitles("配乐")
    assert len(r2) == 1 and "<mark>配乐</mark>" in r2[0]["highlight"]
    r1 = await db.search_subtitles("神")
    assert len(r1) == 1 and "<mark>神</mark>" in r1[0]["highlight"]


def test_export_zip_collision_and_markdown_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, "EXPORT_DIR", tmp_path)
    videos = [{
        "bvid": "BVesc0000001",
        "title": "标题含 | 竖线\n还有换行",
        "uploader_name": "UP|主\n二",
        "pubdate": 1700000000,
        "tags_json": "[]",
        "episodes": [{
            "cid": 1, "page_num": 1, "part_title": "P1", "subtitle_source": "bilibili_api",
            "subtitles": [{"from": 0, "to": 1, "content": "内容"}],
        }],
    }]
    r1 = exporter.export_videos_zip(videos)
    r2 = exporter.export_videos_zip(videos)
    assert r1["filename"] != r2["filename"]
    with zipfile.ZipFile(r2["path"]) as zf:
        index = zf.read("index.md").decode("utf-8")
        lines = [ln for ln in index.splitlines() if ln.startswith("| ")]
        # Header + separator + 1 data row (no broken newline rows)
        assert len(lines) == 3
        assert "\\|" in lines[2]


def test_uploader_mid_strict_and_status(tmp_path, monkeypatch):
    mids = uploader_expander.extract_mids([
        "端口 8080 年份 2024 aid 999999",
        "https://space.bilibili.com/163637592",
        "123456",
        "https://evil.com/?u=55555",
    ])
    assert mids == [163637592, 123456]

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "up.db")
    with TestClient(app) as client:
        r = client.post("/api/tasks/batch-uploaders", json={"uploaders": ["端口 8080 年份 2024"]})
        assert r.status_code == 400


@pytest.mark.asyncio
async def test_expansion_partial_and_cancel(tmp_path, monkeypatch):
    db_file = tmp_path / "exp2.db"
    monkeypatch.setattr(db, "DB_PATH", db_file)
    await db.init_db(db_file)

    async def fake_page(mid: int, pn: int = 1, ps: int = 30):
        assert ps == 30
        if mid == 222:
            raise RuntimeError("412 风控")
        return ([{"bvid": "BVpart000001", "title": "ok", "pubdate": int(time.time())}], False)

    monkeypatch.setattr(uploader_expander, "fetch_uploader_videos_page", fake_page)

    async def noop(tid):
        return None

    monkeypatch.setattr(worker, "_process_task", noop)
    worker.queue = asyncio.Queue()
    worker._enqueued.clear()

    await db.create_batch("BPARTIAL1", "uploaders", 2)
    await uploader_expander._run_expansion(
        batch_id="BPARTIAL1", mids=[111, 222], limit_per_uploader=5,
        since_days=None, keyword=None, enable_asr_fallback=True,
    )
    b = await db.get_batch("BPARTIAL1")
    assert b["status"] == "partial" and "222" in b["error_msg"]

    # Cancellation mid-expansion marks batch cancelled
    started = asyncio.Event()

    async def slow_page(mid: int, pn: int = 1, ps: int = 30):
        started.set()
        await asyncio.sleep(30)
        return ([], False)

    monkeypatch.setattr(uploader_expander, "fetch_uploader_videos_page", slow_page)
    await db.create_batch("BCANCEL1", "uploaders", 1)
    t = asyncio.create_task(uploader_expander._run_expansion(
        batch_id="BCANCEL1", mids=[333], limit_per_uploader=5,
        since_days=None, keyword=None, enable_asr_fallback=True,
    ))
    uploader_expander._expansion_tasks["BCANCEL1"] = t
    await asyncio.wait_for(started.wait(), timeout=2)
    uploader_expander.request_batch_cancel("BCANCEL1")
    await asyncio.wait_for(asyncio.gather(t, return_exceptions=True), timeout=5)
    b2 = await db.get_batch("BCANCEL1")
    assert b2["status"] == "cancelled"


@pytest.mark.asyncio
async def test_download_audio_cancel_and_opts(tmp_path, monkeypatch):
    monkeypatch.setattr(asr_service, "TMP_DIR", tmp_path)
    monkeypatch.setattr(asr_service, "get_cookie_netscape_path", lambda: tmp_path / "cookies.txt")
    captured_opts = {}

    class _FakeYDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def download(self, urls):
            hook = captured_opts["progress_hooks"][0]
            hook({"status": "downloading", "downloaded_bytes": 10, "total_bytes": 100})
            # Simulate partial file before cancel on next check
            (tmp_path / "BVdl00000001_1.m4a.part").write_bytes(b"partial")
            hook({"status": "downloading", "downloaded_bytes": 20, "total_bytes": 100})

    class _FakeYtDlp:
        YoutubeDL = _FakeYDL

    monkeypatch.setattr(asr_service, "yt_dlp", _FakeYtDlp)
    state = {"calls": 0}

    def cancel_check():
        state["calls"] += 1
        return state["calls"] >= 2

    pcts: list[int] = []
    with pytest.raises(asr_service.AudioDownloadCancelledError):
        await asr_service.download_audio(
            "BVdl00000001", 1, "https://www.bilibili.com/video/BVdl00000001",
            progress_cb=pcts.append, cancel_check=cancel_check,
        )
    assert pcts and pcts[0] == 10
    assert not list(tmp_path.glob("*.part"))  # partial files cleaned up
    assert captured_opts["max_filesize"] == asr_service.MAX_AUDIO_SIZE_MB * 1024 * 1024
    assert "match_filter" in captured_opts


def test_sse_overflow_closes_slow_subscriber():
    q = worker.subscribe()
    for i in range(600):
        worker.broadcast("task", {"id": i})
    msgs = []
    while not q.empty():
        msgs.append(q.get_nowait())
    assert q not in worker.subscribers  # evicted from broadcast set
    assert msgs[-1]["type"] == "__close__"
    worker.unsubscribe(q)
