"""Task enqueue, query, retry & SSE progress stream."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.db import database as db
from app.db.models import BatchUploaderRequest, RetryTaskRequest, TaskCreateRequest
from app.services import bili_service, uploader_expander
from app.services.worker import worker

router = APIRouter(prefix="/api", tags=["tasks"])


@router.post("/tasks")
async def create_tasks(body: TaskCreateRequest):
    raw_items = list(body.bvids) + list(body.urls) + list(body.items)
    if not raw_items:
        raise HTTPException(status_code=400, detail="请提供至少一个 BV 号、视频链接或 UP 主主页链接")

    uploader_inputs = [s for s in raw_items if bili_service.is_uploader_input(s)]
    other_inputs = [s for s in raw_items if not bili_service.is_uploader_input(s)]

    # UP主主页链接 / MID 自动走 Fan-out 展开器（每个 UP 主最多 limit_per_uploader 个视频）
    batches = []
    if uploader_inputs:
        if not uploader_expander.extract_mids(uploader_inputs):
            raise HTTPException(status_code=400, detail="未能识别有效的 UP 主 MID")
        try:
            res = await uploader_expander.start_expansion_and_get_batch(
                uploaders=uploader_inputs,
                limit_per_uploader=body.limit_per_uploader,
                since_days=body.since_days,
                keyword=body.keyword,
                enable_asr_fallback=body.enable_asr_fallback,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        batches.append({"batch_id": res["batch_id"], "status": res["status"], "uploaders": res["mids"]})

    resolved = await bili_service.resolve_items_to_bvids(other_inputs) if other_inputs else {"bvids": [], "errors": []}
    bvids = resolved["bvids"]
    if not bvids and not batches:
        raise HTTPException(status_code=400, detail=f"未能解析出有效的视频或 UP 主链接: {resolved['errors']}")

    created = []
    skipped = []
    for bvid in bvids:
        cid = None
        active = await db.find_active_task(bvid, cid)
        if active and body.page is None:
            skipped.append(active)
            continue
        t = await db.create_task(
            bvid=bvid, cid=cid, enable_asr_fallback=body.enable_asr_fallback, requested_page=body.page
        )
        await worker.enqueue(t["id"])
        created.append(t)

    return {
        "created": created,
        "skipped_existing": skipped,
        "resolved_bvids": bvids,
        "resolve_errors": resolved["errors"],
        "batches": batches,
    }


@router.post("/tasks/batch-uploaders")
async def batch_uploaders(body: BatchUploaderRequest):
    if not uploader_expander.extract_mids(body.uploaders):
        raise HTTPException(status_code=400, detail="未能从输入中识别出有效的 UP 主 MID（请提供主页链接或纯数字 MID）")
    try:
        result = await uploader_expander.start_expansion_and_get_batch(
            uploaders=body.uploaders,
            limit_per_uploader=body.limit_per_uploader,
            since_days=body.since_days,
            keyword=body.keyword,
            enable_asr_fallback=body.enable_asr_fallback,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"batch_id": result["batch_id"], "status": result["status"]}


@router.get("/tasks")
async def list_tasks(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    batch_id: str | None = None,
):
    return {"items": await db.list_tasks(limit=limit, offset=offset, batch_id=batch_id)}


@router.get("/batches")
async def list_batches(limit: int = Query(default=20, ge=1, le=100)):
    return {"items": await db.list_batches(limit=limit)}


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str):
    b = await db.get_batch(batch_id)
    if not b:
        raise HTTPException(status_code=404, detail="批次不存在")
    return b


@router.post("/batches/{batch_id}/cancel")
async def cancel_batch(batch_id: str):
    b = await db.get_batch(batch_id)
    if not b:
        raise HTTPException(status_code=404, detail="批次不存在")
    if b["status"] != "expanding":
        return b
    uploader_expander.request_batch_cancel(batch_id)
    t = uploader_expander._expansion_tasks.get(batch_id)
    if t is None or t.done():
        uploader_expander._batch_cancel_flags.discard(batch_id)
        b = await db.update_batch(batch_id, status="cancelled", error_msg="用户取消批量展开")
    return b




ACTIVE_STATUSES = ("pending", "fetching", "downloading_audio", "transcribing")


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: int, body: RetryTaskRequest = Body(default=RetryTaskRequest())):
    t = await db.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    if t["status"] in ACTIVE_STATUSES:
        raise HTTPException(status_code=400, detail="任务正在运行或排队中，无需重试")
    worker.cancel_flags.discard(task_id)
    if body.force:
        worker.force_tasks.add(task_id)
    else:
        worker.force_tasks.discard(task_id)
    t = await db.update_task(task_id, status="pending", progress=0, error_msg=None)
    await worker.enqueue(task_id)
    worker.broadcast("task", t)
    return t


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: int):
    t = await db.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    if t["status"] not in ACTIVE_STATUSES:
        return t
    worker.request_cancel(task_id)
    worker.force_tasks.discard(task_id)
    t = await db.update_task(task_id, status="cancelled", error_msg="用户取消")
    worker.broadcast("task", t)
    return t


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: int):
    # Signal running task to stop immediately, clear force flag, and remove DB row.
    # _run_loop's finally block discards cancel_flags once the task exits.
    t = await db.get_task(task_id)
    if t and t["status"] in ACTIVE_STATUSES:
        worker.request_cancel(task_id)
    else:
        worker.cancel_flags.discard(task_id)
    worker.force_tasks.discard(task_id)
    async with db.get_db() as conn:
        await conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        await conn.commit()
    t_snapshot = {"id": task_id, "status": "deleted"}
    worker.broadcast("task_deleted", t_snapshot)
    return {"ok": True}


@router.get("/events")
async def sse_events():
    q = worker.subscribe()

    async def gen():
        try:
            yield f"event: connected\ndata: {json.dumps({'ok': True}, ensure_ascii=False)}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    if msg["type"] == "__close__":
                        # Overflow recovery: end stream so EventSource reconnects & resyncs state.
                        yield f"event: resync\ndata: {json.dumps(msg['data'], ensure_ascii=False)}\n\n"
                        break
                    payload = json.dumps(msg["data"], ensure_ascii=False)
                    yield f"event: {msg['type']}\ndata: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield "event: heartbeat\ndata: {}\n\n"
        finally:
            worker.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )
