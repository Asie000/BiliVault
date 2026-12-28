"""Shared test fixtures: inject the local API token into TestClient by default."""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.db import database as db
from app.security import get_api_token


@pytest.fixture(autouse=True)
def _close_shared_db_after_test():
    yield
    # aiosqlite connection worker threads are non-daemon; close leaked test connections.
    try:
        asyncio.run(db.close_db())
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _inject_token(monkeypatch):
    orig_init = TestClient.__init__

    def new_init(self, app, *args, **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        headers.setdefault("X-BiliVault-Token", get_api_token())
        kwargs["headers"] = headers
        orig_init(self, app, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", new_init)
