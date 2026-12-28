"""End-to-end and unit tests for BiliVault backend."""
from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import TMP_DIR
from app.db import database as db
from app.main import app
from app.services import asr_service, bili_service, exporter
from app.services.formatter import (
    build_merged_text,
    merge_paragraphs,
    render_markdown,
    render_srt,
)


def test_formatter_merging_and_links():
    segs = [
        {"from": 0.2, "to": 1.0, "content": "大家好"},
        {"from": 1.1, "to": 2.0, "content": "今天我们来讲字幕提取。"},
        {"from": 2.2, "to": 3.0, "content": "第二句开始"},
        # gap of 3s > 1.5s -> new paragraph
        {"from": 6.0, "to": 7.0, "content": "间隔超过一点五秒了"},
    ]
    paras = merge_paragraphs(segs)
    assert len(paras) == 3
    assert paras[0]["text"] == "大家好今天我们来讲字幕提取。"
    assert paras[2]["start"] == 6.0

    md = render_markdown(
        bvid="BV1xx411c7mD",
        cid=123,
        page_num=2,
        part_title="分P测试",
        title="测试标题",
        uploader_name="测试UP",
        pubdate=1700000000,
        subtitle_source="bilibili_api",
        tags=["字幕", "测试"],
        segments=segs,
    )
    assert "source: bilibili" in md
    assert 'bvid: "BV1xx411c7mD"' in md
    assert 'subtitle_source: "bilibili_api"' in md
    assert "[00:00](https://www.bilibili.com/video/BV1xx411c7mD?p=2&t=0)" in md
    assert "[00:06](https://www.bilibili.com/video/BV1xx411c7mD?p=2&t=6)" in md

    srt = render_srt(segs)
    assert srt.startswith("1\n00:00:00,200 --> 00:00:01,000\n大家好")


@pytest.mark.asyncio
async def test_db_fts_chinese(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    monkeypatch.setattr(db, "DB_PATH", db_file)
    await db.init_db(db_file)
    await db.upsert_video({
        "bvid": "BV1test00001", "aid": 1, "title": "人工智能入门教程", "uploader_name": "老师",
        "uploader_mid": 2, "pubdate": 1700000000, "duration": 100, "tags_json": '["AI"]',
    })
    segs = [{"from": 12.3, "to": 15.0, "content": "今天我们来学习深度学习与神经网络的基础知识"}]
    await db.upsert_episode(
        cid=999, bvid="BV1test00001", page_num=1, part_title="第一讲", duration=100,
        subtitle_source="bilibili_api", language="zh-CN", raw_subtitles=segs,
        merged_text=build_merged_text(segs), video_title="人工智能入门教程", uploader_name="老师",
    )

    # >= 3 chars -> trigram FTS5 path
    r1 = await db.search_subtitles("神经网络")
    assert len(r1) == 1
    assert "<mark>神经网络</mark>" in r1[0]["highlight"]
    assert r1[0]["jump_seconds"] is not None and int(r1[0]["jump_seconds"]) == 12

    # 2 chars -> LIKE fallback path
    r2 = await db.search_subtitles("神经")
    assert len(r2) == 1 and "<mark>神经</mark>" in r2[0]["highlight"]


def test_exporter_naming_and_structure(tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, "EXPORT_DIR", tmp_path)
    videos = [{
        "bvid": "BV1abc123456",
        "title": '含非法字符/\\:*?"<>|的标题以及超过三十个字的额外部分用来测试截断功能',
        "uploader_name": "UP/主*测试",
        "pubdate": 1700000000,
        "tags_json": '["a","b"]',
        "episodes": [
            {
                "cid": 1, "page_num": 1, "part_title": "开篇/介绍", "subtitle_source": "bilibili_api",
                "subtitles": [{"from": 0, "to": 2, "content": "第一句字幕。"}],
            }
        ],
    }]
    res1 = exporter.export_videos_zip(videos)
    assert res1["filename"].startswith("BiliVault_")
    assert "_UP_主_测试_" in res1["filename"]
    assert res1["filename"].endswith("_BV1abc123456.zip")
    assert "/\\" not in res1["filename"]

    with zipfile.ZipFile(res1["path"]) as zf:
        names = zf.namelist()
        assert "index.md" in names
        assert any(n.endswith(".md") and n.startswith("UP_主_测试_BV1abc123456/P1_") for n in names)
        assert any(n.endswith(".srt") for n in names)
        md_content = [zf.read(n).decode("utf-8") for n in names if n.endswith(".md") and n != "index.md"][0]
        assert "第一句字幕。" in md_content

    videos.append({**videos[0], "bvid": "BV1def789012"})
    res2 = exporter.export_videos_zip(videos)
    assert "_2videos.zip" in res2["filename"] and "BiliVault_Batch_" in res2["filename"]


def test_api_pipeline_dual_channel(tmp_path, monkeypatch):
    db_file = tmp_path / "api.db"
    monkeypatch.setattr(db, "DB_PATH", db_file)
    monkeypatch.setattr(exporter, "EXPORT_DIR", tmp_path / "exports")
    import app.api.routes_videos as rv
    monkeypatch.setattr(rv, "EXPORT_DIR", tmp_path / "exports")

    # Create tmp dir override for audio cleanup verification
    audio_tmp = tmp_path / "tmp"
    audio_tmp.mkdir()
    monkeypatch.setattr(asr_service, "TMP_DIR", audio_tmp)
    import app.services.worker as wmod
    monkeypatch.setattr(wmod.asr_service, "TMP_DIR", audio_tmp)

    async def fake_info(bvid: str):
        cid = 555 if bvid == "BVhasSub0001" else 666
        return (
            {
                "bvid": bvid, "aid": 100, "title": f"视频{bvid}", "uploader_name": "测试UP",
                "uploader_mid": 1, "pubdate": 1700000000, "duration": 60, "tags_json": "[]",
            },
            [{"cid": cid, "page_num": 1, "part_title": "正片", "duration": 60}],
        )

    async def fake_sub(aid: int, cid: int, bvid: str | None = None):
        if cid == 555:
            return [{"from": 0.0, "to": 2.0, "content": "这是官方提供的字幕内容测试。"}], "bilibili_api", "zh-CN"
        return [], "none", "zh-CN"

    async def fake_download(bvid: str, cid: int, url: str, progress_cb=None, cancel_check=None):
        if progress_cb:
            progress_cb(50)
        p = audio_tmp / f"{bvid}_{cid}.m4a"
        p.write_bytes(b"fake-audio")
        return p

    async def fake_transcribe(audio_path, progress_cb=None):
        assert audio_path.exists()
        if progress_cb:
            progress_cb(50)
        return [
            {"from": 1.0, "to": 3.5, "content": "本地语音识别结果第一句"},
            {"from": 3.6, "to": 5.0, "content": "包含独特词阿尔卑斯山脉。"},
        ], "zh"

    last_mode = {"bvid": "BVhasSub0001"}
    monkeypatch.setattr(bili_service, "get_video_info_and_pages", fake_info)
    monkeypatch.setattr(bili_service, "fetch_official_subtitle", fake_sub)
    monkeypatch.setattr(asr_service, "download_audio", fake_download)
    monkeypatch.setattr(asr_service, "transcribe_audio", fake_transcribe)
    # Patch async resolve to avoid network for pure BV input
    async def fake_resolve(items):
        import re
        found = [m.group(0) for s in items if (m := re.search(r"BV[0-9A-Za-z]{10}", s))]
        return {"bvids": list(dict.fromkeys(found)), "errors": []}

    monkeypatch.setattr(bili_service, "resolve_items_to_bvids", fake_resolve)

    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"

        # 1) Official subtitle video
        r = client.post("/api/tasks", json={"items": ["BVhasSub0001"], "enable_asr_fallback": True})
        assert r.status_code == 200, r.text
        t1 = r.json()["created"][0]
        _wait_task(client, t1["id"], "completed")

        # 2) ASR fallback video
        last_mode["bvid"] = "BVnoSub00002"
        r2 = client.post("/api/tasks", json={"items": ["BVnoSub00002"], "enable_asr_fallback": True})
        t2 = r2.json()["created"][0]
        _wait_task(client, t2["id"], "completed")

        # Temp audio deleted immediately after transcription
        assert not (audio_tmp / "BVnoSub00002_666.m4a").exists()
        assert not list(audio_tmp.glob("*.m4a"))

        d1 = client.get("/api/videos/BVhasSub0001").json()
        assert d1["episodes"][0]["subtitle_source"] == "bilibili_api"

        # Re-submitting with ASR disabled and no official subtitle must NOT wipe existing text
        async def empty_sub(aid, cid, bvid=None):
            return [], "none", "zh-CN"
        monkeypatch.setattr(bili_service, "fetch_official_subtitle", empty_sub)
        r_again = client.post("/api/tasks", json={"items": ["BVhasSub0001"], "enable_asr_fallback": False})
        _wait_task(client, r_again.json()["created"][0]["id"], "completed")
        d1_after = client.get("/api/videos/BVhasSub0001").json()
        assert d1_after["episodes"][0]["subtitle_source"] == "bilibili_api"
        assert len(d1_after["episodes"][0]["subtitles"]) > 0
        d2 = client.get("/api/videos/BVnoSub00002").json()
        assert d2["episodes"][0]["subtitle_source"] == "local_asr"

        # Search local ASR text
        s = client.get("/api/search", params={"q": "阿尔卑斯"}).json()
        assert len(s["results"]) == 1
        assert "BVnoSub00002" in s["results"][0]["jump_url"]
        assert "&t=3" in s["results"][0]["jump_url"]

        # Export single and batch ZIP, then download
        e1 = client.post("/api/exports/zip", json={"bvids": ["BVhasSub0001"]}).json()
        assert e1["filename"].endswith(".zip") and "_BVhasSub0001.zip" in e1["filename"]
        dl = client.get(e1["download_url"])
        assert dl.status_code == 200 and dl.content[:2] == b"PK"

        eb = client.post("/api/exports/zip", json={"bvids": ["BVhasSub0001", "BVnoSub00002"]}).json()
        assert "2videos.zip" in eb["filename"]

        # SSE endpoint responds with headers
        with client.stream("GET", "/api/events") as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]


def _wait_task(client: TestClient, task_id: int, expected: str, timeout: float = 15.0):
    start = time.time()
    while time.time() - start < timeout:
        tasks = client.get("/api/tasks").json()["items"]
        t = next(x for x in tasks if x["id"] == task_id)
        if t["status"] in ("completed", "failed"):
            assert t["status"] == expected, f"task {task_id} failed: {t.get('error_msg')}"
            return t
        time.sleep(0.1)
    raise AssertionError(f"task {task_id} timed out")
