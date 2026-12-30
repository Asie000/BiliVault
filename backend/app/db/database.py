"""SQLite WAL + FTS5 persistence layer (aiosqlite)."""
from __future__ import annotations

import asyncio
import json
import re
import weakref
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

import aiosqlite

from app.config import DB_PATH, ensure_dirs

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS videos (
    bvid TEXT PRIMARY KEY,
    aid INTEGER,
    title TEXT NOT NULL,
    uploader_name TEXT,
    uploader_mid INTEGER,
    pubdate INTEGER,
    duration INTEGER,
    cover_url TEXT,
    description TEXT,
    tags_json TEXT,
    source_url TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS episodes (
    cid INTEGER PRIMARY KEY,
    bvid TEXT NOT NULL REFERENCES videos(bvid) ON DELETE CASCADE,
    page_num INTEGER NOT NULL DEFAULT 1,
    part_title TEXT,
    duration INTEGER,
    subtitle_source TEXT,            -- 'bilibili_api' | 'ai_subtitle' | 'local_asr' | 'none'
    language TEXT DEFAULT 'zh-CN',
    raw_subtitles_json TEXT,
    merged_text TEXT,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_episodes_bvid ON episodes(bvid);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bvid TEXT NOT NULL,
    cid INTEGER,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | fetching | downloading_audio | transcribing | completed | failed
    progress INTEGER DEFAULT 0,
    error_msg TEXT,
    enable_asr_fallback INTEGER NOT NULL DEFAULT 1,
    requested_page INTEGER,
    batch_id TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    total_uploaders INTEGER DEFAULT 0,
    processed_uploaders INTEGER DEFAULT 0,
    enqueued_videos INTEGER DEFAULT 0,
    skipped_videos INTEGER DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'expanding',
    error_msg TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE VIRTUAL TABLE IF NOT EXISTS subtitles_fts USING fts5(
    bvid UNINDEXED,
    cid UNINDEXED,
    title,
    uploader_name,
    merged_text,
    tokenize='trigram'
);
"""


_shared_conn: aiosqlite.Connection | None = None
_shared_conn_path: str | None = None
_loop_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _loop_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if loop not in _loop_locks:
        _loop_locks[loop] = asyncio.Lock()
    return _loop_locks[loop]


@asynccontextmanager
async def get_db(db_path: Path | None = None) -> AsyncIterator[aiosqlite.Connection]:
    """Reuse a single aiosqlite connection (aiosqlite serializes on its worker thread)
    guarded by a per-event-loop lock to avoid connection churn and WAL lock contention.
    """
    global _shared_conn, _shared_conn_path
    ensure_dirs()
    path = str(db_path or DB_PATH)
    lock = _loop_lock()
    await lock.acquire()
    try:
        if _shared_conn is None or _shared_conn_path != path:
            if _shared_conn is not None:
                await _shared_conn.close()
            conn = await aiosqlite.connect(path, timeout=30)
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode = WAL")
            await conn.execute("PRAGMA foreign_keys = ON")
            await conn.execute("PRAGMA busy_timeout = 10000")
            _shared_conn = conn
            _shared_conn_path = path
        assert _shared_conn is not None
        yield _shared_conn
    finally:
        lock.release()


async def close_db() -> None:
    global _shared_conn, _shared_conn_path
    lock = _loop_lock()
    async with lock:
        if _shared_conn is not None:
            try:
                await _shared_conn.close()
            finally:
                _shared_conn = None
                _shared_conn_path = None


async def init_db(db_path: Path | None = None) -> None:
    async with get_db(db_path) as db:
        await db.executescript(SCHEMA_SQL)
        # Idempotent migrations for databases created by earlier versions
        for col, ddl in [
            ("enable_asr_fallback", "ALTER TABLE tasks ADD COLUMN enable_asr_fallback INTEGER NOT NULL DEFAULT 1"),
            ("requested_page", "ALTER TABLE tasks ADD COLUMN requested_page INTEGER"),
            ("batch_id", "ALTER TABLE tasks ADD COLUMN batch_id TEXT"),
        ]:
            try:
                await db.execute(ddl)
            except aiosqlite.OperationalError:
                pass
        await db.execute("CREATE INDEX IF NOT EXISTS idx_tasks_batch_id ON tasks(batch_id)")
        await db.commit()


# ---------------- Video & episode helpers ----------------

async def upsert_video(video: dict[str, Any]) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO videos (bvid, aid, title, uploader_name, uploader_mid, pubdate, duration, cover_url, description, tags_json, source_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(bvid) DO UPDATE SET
                aid=excluded.aid, title=excluded.title, uploader_name=excluded.uploader_name,
                uploader_mid=excluded.uploader_mid, pubdate=excluded.pubdate, duration=excluded.duration,
                cover_url=excluded.cover_url, description=excluded.description,
                tags_json=excluded.tags_json, source_url=excluded.source_url
            """,
            (
                video["bvid"], video.get("aid"), video["title"], video.get("uploader_name"),
                video.get("uploader_mid"), video.get("pubdate"), video.get("duration"),
                video.get("cover_url"), video.get("description"), video.get("tags_json"),
                video.get("source_url") or f"https://www.bilibili.com/video/{video['bvid']}",
            ),
        )
        await db.commit()


async def upsert_episode(
    *,
    cid: int,
    bvid: str,
    page_num: int,
    part_title: str,
    duration: int | None,
    subtitle_source: str,
    language: str,
    raw_subtitles: list[dict] | None,
    merged_text: str | None,
    video_title: str,
    uploader_name: str,
) -> None:
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO episodes (cid, bvid, page_num, part_title, duration, subtitle_source, language, raw_subtitles_json, merged_text, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(cid) DO UPDATE SET
                bvid=excluded.bvid, page_num=excluded.page_num, part_title=excluded.part_title,
                duration=excluded.duration, subtitle_source=excluded.subtitle_source,
                language=excluded.language, raw_subtitles_json=excluded.raw_subtitles_json,
                merged_text=excluded.merged_text, updated_at=CURRENT_TIMESTAMP
            """,
            (
                cid, bvid, page_num, part_title, duration, subtitle_source, language,
                json.dumps(raw_subtitles, ensure_ascii=False) if raw_subtitles is not None else None,
                merged_text,
            ),
        )
        await db.execute("DELETE FROM subtitles_fts WHERE bvid = ? AND cid = ?", (bvid, str(cid)))
        if merged_text:
            await db.execute(
                "INSERT INTO subtitles_fts (bvid, cid, title, uploader_name, merged_text) VALUES (?, ?, ?, ?, ?)",
                (bvid, str(cid), f"{video_title} {part_title or ''}".strip(), uploader_name or "", merged_text),
            )
        await db.commit()


# ---------------- Task helpers ----------------

async def create_task(bvid: str, cid: int | None = None, enable_asr_fallback: bool = True, requested_page: int | None = None, batch_id: str | None = None) -> dict[str, Any]:
    async with get_db() as db:
        cur = await db.execute(
            "INSERT INTO tasks (bvid, cid, status, progress, enable_asr_fallback, requested_page, batch_id) VALUES (?, ?, 'pending', 0, ?, ?, ?)",
            (bvid, cid, 1 if enable_asr_fallback else 0, requested_page, batch_id),
        )
        await db.commit()
        task_id = cur.lastrowid
    return await get_task(task_id)  # type: ignore[return-value]


async def create_tasks_bulk(
    bvids: list[str], enable_asr_fallback: bool = True, batch_id: str | None = None
) -> list[dict[str, Any]]:
    if not bvids:
        return []
    created_ids: list[int] = []
    async with get_db() as db:
        for bvid in bvids:
            cur = await db.execute(
                "INSERT INTO tasks (bvid, cid, status, progress, enable_asr_fallback, batch_id) VALUES (?, NULL, 'pending', 0, ?, ?)",
                (bvid, 1 if enable_asr_fallback else 0, batch_id),
            )
            created_ids.append(cur.lastrowid)
        await db.commit()
        placeholders = ",".join("?" for _ in created_ids)
        cur = await db.execute(f"SELECT * FROM tasks WHERE id IN ({placeholders})", created_ids)
        return [dict(r) for r in await cur.fetchall()]


async def get_existing_or_active_bvids(bvids: list[str], only_with_subtitles: bool = False) -> set[str]:
    """Return subset of bvids already extracted OR active in tasks queue.

    When only_with_subtitles=True (e.g. batch import with ASR enabled), a video row that
    previously produced no subtitles is NOT treated as duplicate so it can be retried.
    """
    if not bvids:
        return set()
    existing: set[str] = set()
    active_states = ("pending", "fetching", "downloading_audio", "transcribing")
    async with get_db() as db:
        for i in range(0, len(bvids), 400):
            chunk = bvids[i : i + 400]
            ph = ",".join("?" for _ in chunk)
            if only_with_subtitles:
                cur = await db.execute(
                    f"SELECT bvid FROM videos WHERE bvid IN ({ph}) "
                    "AND EXISTS (SELECT 1 FROM episodes e WHERE e.bvid = videos.bvid "
                    "AND e.merged_text IS NOT NULL AND e.merged_text != '')",
                    chunk,
                )
            else:
                cur = await db.execute(f"SELECT bvid FROM videos WHERE bvid IN ({ph})", chunk)
            for r in await cur.fetchall():
                existing.add(r[0])
            sph = ",".join("?" for _ in active_states)
            cur = await db.execute(
                f"SELECT DISTINCT bvid FROM tasks WHERE status IN ({sph}) AND bvid IN ({ph})",
                list(active_states) + chunk,
            )
            for r in await cur.fetchall():
                existing.add(r[0])
    return existing


async def get_task(task_id: int) -> dict[str, Any] | None:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def update_task(task_id: int, **fields: Any) -> dict[str, Any] | None:
    if fields:
        fields["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [task_id]
        async with get_db() as db:
            await db.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)
            await db.commit()
    return await get_task(task_id)


async def list_tasks(limit: int = 100, offset: int = 0, batch_id: str | None = None) -> list[dict[str, Any]]:
    async with get_db() as db:
        where = "WHERE t.batch_id = ?" if batch_id else ""
        params: tuple = (batch_id, limit, offset) if batch_id else (limit, offset)
        cur = await db.execute(
            f"SELECT t.*, v.title AS video_title FROM tasks t LEFT JOIN videos v ON t.bvid = v.bvid "
            f"{where} ORDER BY t.id DESC LIMIT ? OFFSET ?",
            params,
        )
        return [dict(r) for r in await cur.fetchall()]


# ---------------- Batch helpers ----------------

async def create_batch(batch_id: str, source_type: str, total_uploaders: int) -> dict[str, Any]:
    async with get_db() as db:
        await db.execute(
            "INSERT INTO batches (id, source_type, total_uploaders, status) VALUES (?, ?, ?, 'expanding')",
            (batch_id, source_type, total_uploaders),
        )
        await db.commit()
    return await get_batch(batch_id)  # type: ignore[return-value]


async def get_batch(batch_id: str) -> dict[str, Any] | None:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM batches WHERE id = ?", (batch_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def update_batch(batch_id: str, **fields: Any) -> dict[str, Any] | None:
    if fields:
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [batch_id]
        async with get_db() as db:
            await db.execute(f"UPDATE batches SET {cols} WHERE id = ?", vals)
            await db.commit()
    return await get_batch(batch_id)


async def list_batches(limit: int = 20) -> list[dict[str, Any]]:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM batches ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [dict(r) for r in await cur.fetchall()]


async def fail_stale_expanding_batches() -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE batches SET status = 'failed', error_msg = '服务重启，批量展开中断' WHERE status = 'expanding'"
        )
        await db.commit()


async def find_active_task(bvid: str, cid: int | None) -> dict[str, Any] | None:
    async with get_db() as db:
        cur = await db.execute(
            "SELECT * FROM tasks WHERE bvid = ? AND ((cid IS NULL AND ? IS NULL) OR cid = ?) "
            "AND status IN ('pending', 'fetching', 'downloading_audio', 'transcribing') ORDER BY id DESC LIMIT 1",
            (bvid, cid, cid),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def reset_stale_tasks() -> list[int]:
    async with get_db() as db:
        cur = await db.execute("SELECT id FROM tasks WHERE status = 'pending' OR status IN ('fetching', 'downloading_audio', 'transcribing')")
        ids = [r[0] for r in await cur.fetchall()]
        await db.execute(
            "UPDATE tasks SET status = 'pending', progress = 0 WHERE status IN ('fetching', 'downloading_audio', 'transcribing')"
        )
        await db.commit()
        return ids


# ---------------- Query & search ----------------

def _parse_episode_row(row: aiosqlite.Row) -> dict[str, Any]:
    d = dict(row)
    raw = d.get("raw_subtitles_json")
    d["subtitles"] = json.loads(raw) if raw else []
    return d


async def list_videos(page: int = 1, page_size: int = 20, q: str | None = None) -> dict[str, Any]:
    offset = max(0, (page - 1) * page_size)
    async with get_db() as db:
        where = "WHERE v.title LIKE ? OR v.uploader_name LIKE ?" if q else ""
        params: tuple = (f"%{q}%", f"%{q}%") if q else ()
        cur = await db.execute(f"SELECT COUNT(*) AS c FROM videos v {where}", params)
        total = (await cur.fetchone())["c"]
        cur = await db.execute(
            f"""
            SELECT v.*, COUNT(e.cid) AS episode_count,
                   SUM(CASE WHEN e.merged_text IS NOT NULL AND e.merged_text != '' THEN 1 ELSE 0 END) AS subtitle_count
            FROM videos v LEFT JOIN episodes e ON v.bvid = e.bvid
            {where}
            GROUP BY v.bvid ORDER BY v.created_at DESC, v.rowid DESC LIMIT ? OFFSET ?
            """,
            params + (page_size, offset),
        )
        items = [dict(r) for r in await cur.fetchall()]
        return {"total": total, "page": page, "page_size": page_size, "items": items}


async def get_episode(cid: int) -> dict[str, Any] | None:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM episodes WHERE cid = ?", (cid,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def delete_video(bvid: str) -> bool:
    async with get_db() as db:
        cur = await db.execute("SELECT 1 FROM videos WHERE bvid = ?", (bvid,))
        if not await cur.fetchone():
            return False
        await db.execute("DELETE FROM episodes WHERE bvid = ?", (bvid,))
        await db.execute("DELETE FROM subtitles_fts WHERE bvid = ?", (bvid,))
        await db.execute("DELETE FROM videos WHERE bvid = ?", (bvid,))
        await db.commit()
        return True


async def get_video_detail(bvid: str) -> dict[str, Any] | None:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM videos WHERE bvid = ?", (bvid,))
        v = await cur.fetchone()
        if not v:
            return None
        cur = await db.execute("SELECT * FROM episodes WHERE bvid = ? ORDER BY page_num ASC", (bvid,))
        episodes = [_parse_episode_row(r) for r in await cur.fetchall()]
        return {**dict(v), "episodes": episodes}


def _highlight_fallback(text: str, terms: list[str], width: int = 60) -> str:
    lower = text.lower()
    first_pos = -1
    matched_len = 0
    for t in terms:
        pos = lower.find(t.lower())
        if pos != -1 and (first_pos == -1 or pos < first_pos):
            first_pos, matched_len = pos, len(t)
    if first_pos == -1:
        return text[: width * 2] + ("…" if len(text) > width * 2 else "")
    start = max(0, first_pos - width)
    end = min(len(text), first_pos + matched_len + width)
    snippet = text[start:end]
    for t in sorted(terms, key=len, reverse=True):
        if not t:
            continue
        snippet = re.sub(re.escape(t), lambda m: f"<mark>{m.group(0)}</mark>", snippet, flags=re.IGNORECASE)
    return ("…" if start > 0 else "") + snippet + ("…" if end < len(text) else "")


def _find_match_time(raw_json: str | None, terms: list[str]) -> float | None:
    if not raw_json:
        return None
    try:
        subs = json.loads(raw_json)
    except Exception:
        return None
    for s in subs:
        c = (s.get("content") or "").lower()
        if any(t.lower() in c for t in terms if t):
            return float(s.get("from", 0))
    return None


async def search_subtitles(q: str, limit: int = 50, uploader: str | None = None, source: str | None = None) -> list[dict[str, Any]]:
    fetch_limit = max(limit, min(limit * 4, 200)) if (uploader or source) else limit
    terms = [t.strip() for t in re.split(r"\s+", q.strip()) if t.strip()]
    results: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()

    # Trigram tokenizer needs >= 3 characters per token.
    use_fts = bool(terms) and all(len(t) >= 3 for t in terms)
    if use_fts:
        fts_query = " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)
        async with get_db() as db:
            try:
                cur = await db.execute(
                    """
                    SELECT f.bvid, f.cid, f.title, f.uploader_name,
                           snippet(subtitles_fts, 4, '<mark>', '</mark>', '…', 32) AS snippet,
                           v.cover_url, v.duration, e.page_num, e.part_title, e.subtitle_source, e.raw_subtitles_json
                    FROM subtitles_fts f
                    JOIN videos v ON v.bvid = f.bvid
                    LEFT JOIN episodes e ON e.bvid = f.bvid AND CAST(f.cid AS INTEGER) = e.cid
                    WHERE subtitles_fts MATCH ?
                    ORDER BY bm25(subtitles_fts) LIMIT ?
                    """,
                    (fts_query, fetch_limit),
                )
                for r in await cur.fetchall():
                    d = dict(r)
                    seen.add((d["bvid"], int(d["cid"] or 0)))
                    d["highlight"] = d.pop("snippet") or ""
                    d["jump_seconds"] = _find_match_time(d.pop("raw_subtitles_json", None), terms)
                    d["jump_url"] = f"https://www.bilibili.com/video/{d['bvid']}?p={d.get('page_num') or 1}" + (
                        f"&t={int(d['jump_seconds'])}" if d["jump_seconds"] is not None else ""
                    )
                    results.append(d)
            except aiosqlite.OperationalError:
                results = []

    # Short terms (1-2 chars, e.g. Chinese words): trigram MATCH requires >=3 chars, but
    # column-qualified LIKE on the trigram FTS5 table uses the trigram index (no episodes table scan).
    short_terms = [t for t in terms if len(t) < 3]
    if short_terms and len(results) < fetch_limit:
        async with get_db() as db:
            clauses: list[str] = []
            params: list[Any] = []
            for t in short_terms:
                clauses.append("(f.merged_text LIKE ? OR f.title LIKE ?)")
                params.extend([f"%{t}%", f"%{t}%"])
            # Also require any >=3-char terms via FTS MATCH if mixed-length query
            long_terms = [t for t in terms if len(t) >= 3]
            where_extra = ""
            if long_terms:
                long_q = " AND ".join('"' + t.replace('"', '""') + '"' for t in long_terms)
                where_extra = " AND subtitles_fts MATCH ?"
                params.append(long_q)
            params.append(fetch_limit * 2)
            try:
                cur = await db.execute(
                    f"""
                    SELECT f.bvid, f.cid, f.title, f.uploader_name, f.merged_text,
                           v.cover_url, v.duration, e.page_num, e.part_title, e.subtitle_source, e.raw_subtitles_json
                    FROM subtitles_fts f
                    JOIN videos v ON v.bvid = f.bvid
                    LEFT JOIN episodes e ON e.bvid = f.bvid AND CAST(f.cid AS INTEGER) = e.cid
                    WHERE {' AND '.join(clauses)}{where_extra}
                    LIMIT ?
                    """,
                    params,
                )
                for r in await cur.fetchall():
                    d = dict(r)
                    key = (d["bvid"], int(d["cid"] or 0))
                    if key in seen:
                        continue
                    seen.add(key)
                    text = d.pop("merged_text") or ""
                    # Only highlight if ALL query terms are present (AND semantics)
                    if not all(t.lower() in text.lower() or t.lower() in (d["title"] or "").lower() for t in terms):
                        continue
                    d["highlight"] = _highlight_fallback(text, terms)
                    d["jump_seconds"] = _find_match_time(d.pop("raw_subtitles_json", None), terms)
                    d["jump_url"] = f"https://www.bilibili.com/video/{d['bvid']}?p={d.get('page_num') or 1}" + (
                        f"&t={int(d['jump_seconds'])}" if d["jump_seconds"] is not None else ""
                    )
                    results.append(d)
                    if len(results) >= fetch_limit:
                        break
            except aiosqlite.OperationalError:
                pass

    # Last-resort fallback on episodes table (only if FTS path failed and we have few results)
    if len(results) < fetch_limit and not use_fts and not short_terms:
        async with get_db() as db:
            where = " AND ".join(["(e.merged_text LIKE ? OR v.title LIKE ?)"] * len(terms))
            params: list[Any] = []
            for t in terms:
                params.extend([f"%{t}%", f"%{t}%"])
            params.append(fetch_limit * 2)
            cur = await db.execute(
                f"""
                SELECT v.bvid, e.cid, v.title, v.uploader_name, v.cover_url, v.duration,
                       e.page_num, e.part_title, e.subtitle_source, e.merged_text, e.raw_subtitles_json
                FROM episodes e JOIN videos v ON v.bvid = e.bvid
                WHERE {where} LIMIT ?
                """,
                params,
            )
            for r in await cur.fetchall():
                d = dict(r)
                key = (d["bvid"], int(d["cid"] or 0))
                if key in seen:
                    continue
                seen.add(key)
                d["highlight"] = _highlight_fallback(d.pop("merged_text") or "", terms)
                d["jump_seconds"] = _find_match_time(d.pop("raw_subtitles_json", None), terms)
                d["jump_url"] = f"https://www.bilibili.com/video/{d['bvid']}?p={d.get('page_num') or 1}" + (
                    f"&t={int(d['jump_seconds'])}" if d["jump_seconds"] is not None else ""
                )
                results.append(d)
                if len(results) >= fetch_limit:
                    break

    if uploader and uploader.strip():
        up_kw = uploader.strip().lower()
        results = [r for r in results if up_kw in (r.get("uploader_name") or "").lower()]
    if source and source.strip():
        src_val = source.strip()
        results = [r for r in results if (r.get("subtitle_source") or "none") == src_val]
    return results[:limit]


async def get_library_stats() -> dict[str, Any]:
    async with get_db() as db:
        cur = await db.execute(
            """
            SELECT COUNT(*) AS video_count,
                   COALESCE(SUM(duration), 0) AS total_duration_sec
            FROM videos
            """
        )
        vrow = await cur.fetchone()
        cur = await db.execute(
            """
            SELECT COUNT(*) AS episode_count,
                   SUM(CASE WHEN merged_text IS NOT NULL AND merged_text != '' THEN 1 ELSE 0 END) AS subtitle_episode_count,
                   COALESCE(SUM(LENGTH(COALESCE(merged_text, ''))), 0) AS total_chars
            FROM episodes
            """
        )
        erow = await cur.fetchone()
        cur = await db.execute(
            """
            SELECT COALESCE(subtitle_source, 'none') AS source, COUNT(*) AS count
            FROM episodes
            GROUP BY COALESCE(subtitle_source, 'none')
            ORDER BY count DESC
            """
        )
        by_source = {r["source"]: r["count"] for r in await cur.fetchall()}
        cur = await db.execute(
            """
            SELECT COALESCE(NULLIF(uploader_name, ''), '未知UP主') AS uploader_name, COUNT(*) AS count
            FROM videos
            GROUP BY COALESCE(NULLIF(uploader_name, ''), '未知UP主')
            ORDER BY count DESC
            LIMIT 5
            """
        )
        top_uploaders = [{"name": r["uploader_name"], "count": r["count"]} for r in await cur.fetchall()]
        cur = await db.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM tasks
            GROUP BY status
            """
        )
        tasks_by_status = {r["status"]: r["count"] for r in await cur.fetchall()}
        return {
            "video_count": vrow["video_count"] or 0,
            "episode_count": erow["episode_count"] or 0,
            "subtitle_episode_count": erow["subtitle_episode_count"] or 0,
            "total_duration_sec": vrow["total_duration_sec"] or 0,
            "total_chars": erow["total_chars"] or 0,
            "by_source": by_source,
            "top_uploaders": top_uploaders,
            "tasks_by_status": tasks_by_status,
        }
