"""Tests for library stats, filtered search, and export deletion endpoints."""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app.api import routes_videos
from app.db import database as db
from app.main import app


def test_stats_search_filters_and_delete_export(tmp_path, monkeypatch):
    test_db = tmp_path / "test_features.db"
    export_dir = tmp_path / "exports"
    export_dir.mkdir()
    monkeypatch.setattr(db, "DB_PATH", test_db)
    monkeypatch.setattr(routes_videos, "EXPORT_DIR", export_dir)

    async def seed():
        await db.init_db(test_db)
        await db.upsert_video(
            {
                "bvid": "BV1STAT00001",
                "aid": 1,
                "title": "神经网络入门指南",
                "uploader_name": "科技阿明",
                "uploader_mid": 1001,
                "duration": 600,
            }
        )
        await db.upsert_episode(
            cid=101,
            bvid="BV1STAT00001",
            page_num=1,
            part_title="第一讲",
            duration=600,
            subtitle_source="bilibili_api",
            language="zh-CN",
            raw_subtitles=[{"from": 10.0, "to": 14.0, "content": "今天聊聊神经网络的反向传播"}],
            merged_text="今天聊聊神经网络的反向传播",
            video_title="神经网络入门指南",
            uploader_name="科技阿明",
        )
        await db.upsert_video(
            {
                "bvid": "BV1STAT00002",
                "aid": 2,
                "title": "深度学习与神经网络实战",
                "uploader_name": "算法小红",
                "uploader_mid": 1002,
                "duration": 1200,
            }
        )
        await db.upsert_episode(
            cid=102,
            bvid="BV1STAT00002",
            page_num=1,
            part_title="实战篇",
            duration=1200,
            subtitle_source="local_asr",
            language="zh-CN",
            raw_subtitles=[{"from": 20.0, "to": 25.0, "content": "本地转写的神经网络实战内容"}],
            merged_text="本地转写的神经网络实战内容",
            video_title="深度学习与神经网络实战",
            uploader_name="算法小红",
        )
        await db.close_db()

    asyncio.run(seed())

    sample_zip = export_dir / "sample_export.zip"
    sample_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    with TestClient(app) as client:
        stats = client.get("/api/stats")
        assert stats.status_code == 200
        s = stats.json()
        assert s["video_count"] == 2
        assert s["episode_count"] == 2
        assert s["subtitle_episode_count"] == 2
        assert s["total_duration_sec"] == 1800
        assert s["total_chars"] > 0
        assert s["by_source"]["bilibili_api"] == 1
        assert s["by_source"]["local_asr"] == 1

        # Search without filter matches both
        all_res = client.get("/api/search", params={"q": "神经网络"}).json()["results"]
        assert len(all_res) == 2

        # Filter by uploader
        up_res = client.get("/api/search", params={"q": "神经网络", "uploader": "阿明"}).json()["results"]
        assert [r["bvid"] for r in up_res] == ["BV1STAT00001"]

        # Filter by source
        src_res = client.get("/api/search", params={"q": "神经网络", "source": "local_asr"}).json()["results"]
        assert [r["bvid"] for r in src_res] == ["BV1STAT00002"]

        # Reject path traversal on export delete
        assert client.delete("/api/exports/..%5Cevil.zip").status_code in (400, 404)
        assert client.delete("/api/exports/not-a-zip.txt").status_code == 400

        # Delete valid export ZIP
        del_res = client.delete("/api/exports/sample_export.zip")
        assert del_res.status_code == 200
        assert not sample_zip.exists()
        assert client.delete("/api/exports/sample_export.zip").status_code == 404
