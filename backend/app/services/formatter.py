"""Subtitle cleaning, paragraph merging, Markdown & SRT generation."""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

SENTENCE_END_RE = re.compile(r"[。！？!?；;\n…]$|\.(?:\s|$)")
TIMESTAMP_LINK_FMT = "https://www.bilibili.com/video/{bvid}?p={page_num}&t={seconds}"


def format_mmss(seconds: float | int) -> str:
    total = max(0, int(seconds))
    m, s = divmod(total, 60)
    return f"{m:02d}:{s:02d}"


def format_srt_time(seconds: float | int) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    h, rem = divmod(ms_total, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def clean_segments(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize raw subtitle items to [{'from': float, 'to': float, 'content': str}]."""
    cleaned: list[dict[str, Any]] = []
    for s in segments or []:
        text = (s.get("content") or "").strip()
        if not text:
            continue
        start = max(0.0, float(s.get("from", 0)))
        end = max(start, float(s.get("to", start)))
        cleaned.append({"from": start, "to": end, "content": text})
    cleaned.sort(key=lambda x: x["from"])
    return cleaned


def merge_paragraphs(segments: list[dict[str, Any]], max_gap: float = 1.5, max_chars: int = 160) -> list[dict[str, Any]]:
    """Merge fragmented subtitle cues into natural paragraphs.

    Break rules:
      - current text ends with sentence-ending punctuation, OR
      - gap between previous end and next start > max_gap seconds, OR
      - merged paragraph would exceed max_chars.
    """
    segs = clean_segments(segments)
    if not segs:
        return []

    paragraphs: list[dict[str, Any]] = []
    buf = segs[0]["content"]
    start = segs[0]["from"]
    last_end = segs[0]["to"]

    for cur in segs[1:]:
        gap = cur["from"] - last_end
        if SENTENCE_END_RE.search(buf) or gap > max_gap or len(buf) + len(cur["content"]) > max_chars:
            paragraphs.append({"start": start, "end": last_end, "text": buf.strip()})
            buf = cur["content"]
            start = cur["from"]
        else:
            sep = " " if (buf[-1:].isascii() and buf[-1:].isalnum() and cur["content"][:1].isascii() and cur["content"][:1].isalnum()) else ""
            buf = buf + sep + cur["content"]
        last_end = max(last_end, cur["to"])

    if buf.strip():
        paragraphs.append({"start": start, "end": last_end, "text": buf.strip()})
    return paragraphs


def build_merged_text(segments: list[dict[str, Any]]) -> str:
    return "\n".join(p["text"] for p in merge_paragraphs(segments))


def timestamp_link(bvid: str, page_num: int, seconds: float | int) -> str:
    return f"[{format_mmss(seconds)}]({TIMESTAMP_LINK_FMT.format(bvid=bvid, page_num=page_num, seconds=int(seconds))})"


def _yaml_str(val: Any) -> str:
    return json.dumps("" if val is None else str(val), ensure_ascii=False)


def render_markdown(
    *,
    bvid: str,
    cid: int,
    page_num: int,
    part_title: str,
    title: str,
    uploader_name: str,
    pubdate: int | None,
    subtitle_source: str,
    tags: list[str] | None,
    segments: list[dict[str, Any]],
) -> str:
    published = datetime.fromtimestamp(pubdate).strftime("%Y-%m-%d %H:%M:%S") if pubdate else ""
    url = f"https://www.bilibili.com/video/{bvid}?p={page_num}"
    fm_lines = [
        "---",
        "source: bilibili",
        f"bvid: {_yaml_str(bvid)}",
        f"cid: {cid}",
        f"page: {page_num}",
        f"title: {_yaml_str(title)}",
        f"part_title: {_yaml_str(part_title)}",
        f"author: {_yaml_str(uploader_name)}",
        f"url: {_yaml_str(url)}",
        f"published: {_yaml_str(published)}",
        f"subtitle_source: {_yaml_str(subtitle_source)}",
        f"tags: {json.dumps(tags or [], ensure_ascii=False)}",
        "---",
        "",
        f"# {title} — P{page_num} {part_title}".rstrip(" —"),
        "",
    ]
    paras = merge_paragraphs(segments)
    body = [f"{timestamp_link(bvid, page_num, p['start'])}\n\n{p['text']}\n" for p in paras]
    return "\n".join(fm_lines) + "\n" + "\n".join(body)


def render_srt(segments: list[dict[str, Any]]) -> str:
    segs = clean_segments(segments)
    blocks = []
    for idx, s in enumerate(segs, start=1):
        blocks.append(f"{idx}\n{format_srt_time(s['from'])} --> {format_srt_time(s['to'])}\n{s['content']}\n")
    return "\n".join(blocks)
