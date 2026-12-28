"""Pydantic request / response schemas."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class CookieSyncRequest(BaseModel):
    sessdata: Optional[str] = None
    bili_jct: Optional[str] = None
    buvid3: Optional[str] = None
    cookie: Optional[str] = Field(default=None, description="Optional raw Cookie header string")
    cookie_details: Optional[list[dict[str, Any]]] = Field(default=None, description="Optional chrome.cookies Cookie objects for expiry/secure metadata")


class TaskCreateRequest(BaseModel):
    bvids: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    items: list[str] = Field(default_factory=list, description="Mixed BV ids, video/UP主主页/favlist URLs or MIDs")
    page: Optional[int] = Field(default=None, description="Optional 1-based page number to extract only one P")
    enable_asr_fallback: bool = True
    limit_per_uploader: int = Field(default=20, ge=1, le=200)
    since_days: Optional[int] = Field(default=None, ge=1)
    keyword: Optional[str] = None


class TaskOut(BaseModel):
    id: int
    bvid: str
    cid: Optional[int] = None
    status: str
    progress: int = 0
    error_msg: Optional[str] = None
    video_title: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class BatchUploaderRequest(BaseModel):
    uploaders: list[str] = Field(min_length=1)
    limit_per_uploader: int = Field(default=20, ge=1, le=200)
    since_days: Optional[int] = Field(default=None, ge=1)
    keyword: Optional[str] = None
    enable_asr_fallback: bool = True


class RetryTaskRequest(BaseModel):
    force: bool = Field(default=False, description="为 False 时跳过已提取字幕的分 P，仅重试未完成部分")


class ExportZipRequest(BaseModel):
    bvids: list[str] = Field(min_length=1)


class ExportZipResponse(BaseModel):
    filename: str
    path: str
    download_url: str
    count: int
