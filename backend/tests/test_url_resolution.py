"""Offline tests for bili_service.resolve_items_to_bvids URL types (no network)."""
from __future__ import annotations

import pytest

from app.services import bili_service

B1 = "BV" + "a" * 10   # 12 chars
B2 = "BV" + "b" * 10
B3 = "BV" + "c" * 10
B4 = "BV" + "d" * 10
B5 = "BV" + "e" * 10


class _FakeResp:
    def __init__(self, payload=None, url: str = "", status_code: int = 200, headers: dict | None = None):
        self._payload = payload or {}
        self._url_str = url
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._payload

    @property
    def url(self):
        return self._url_str


import httpx as _real_httpx


class _FakeClient:
    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def head(self, s, follow_redirects=False):
        return _FakeResp(url=f"https://www.bilibili.com/video/{B4}")

    async def get(self, url, params=None):
        if "fav/resource/list" in url:
            return _FakeResp({"code": 0, "data": {"has_more": False, "medias": [{"bvid": B2}, {"bvid": B3}]}})
        if "seasons_archives_list" in url:
            return _FakeResp({"code": 0, "data": {"archives": [{"bvid": B5}], "page": {"total": 1}}})
        return _FakeResp({})


class _FakeHttpxNamespace:
    AsyncClient = _FakeClient
    Cookies = _real_httpx.Cookies


async def _no_sleep():
    return None


@pytest.mark.asyncio
async def test_resolve_mixed_url_types(monkeypatch):
    assert all(len(x) == 12 for x in (B1, B2, B3, B4, B5))
    monkeypatch.setattr(bili_service, "httpx", _FakeHttpxNamespace)
    monkeypatch.setattr(bili_service, "throttle", _no_sleep)
    monkeypatch.setattr(bili_service, "load_cookies", lambda: {})

    items = [
        B1,
        "https://b23.tv/abcdef",
        "https://space.bilibili.com/123/favlist?fid=555",
        "https://space.bilibili.com/123?season_id=888",
        f"https://www.bilibili.com/video/{B2}?p=2",  # duplicate must dedupe
        "not-a-link",
    ]
    res = await bili_service.resolve_items_to_bvids(items)
    assert res["bvids"] == [B1, B4, B2, B3, B5]
    assert len(res["errors"]) == 1
