"""Server-sent events: pushes job progress to the dashboard.

Jobs are updated by the worker process, so this polls the database (cheap: one indexed
query per second per open dashboard) rather than relying on in-process signals.
"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from callintel.api.serialize import job_dict
from callintel.db import SessionLocal
from callintel.models import Call, ProcessingJob, utcnow

router = APIRouter(prefix="/api")


def _changed_since(cursor, agent_name: str | None, is_agent: bool):
    with SessionLocal() as db:
        stmt = select(ProcessingJob).where(ProcessingJob.updated_at > cursor).order_by(ProcessingJob.updated_at)
        if is_agent:  # agents only hear about their own calls
            stmt = stmt.join(Call, Call.id == ProcessingJob.call_id).where(Call.agent_ref == agent_name)
        rows = db.scalars(stmt).all()
        return [job_dict(j) for j in rows], (rows[-1].updated_at if rows else cursor)


@router.get("/events")
async def events(request: Request):
    user = request.state.user  # set by the router's sign-in check
    agent_name, is_agent = user.agent_name, user.role == "agent"

    async def stream():
        cursor = utcnow()
        yield "retry: 3000\n\n"
        idle = 0
        while not await request.is_disconnected():
            changed, cursor = await run_in_threadpool(_changed_since, cursor, agent_name, is_agent)
            for j in changed:
                yield f"event: job\ndata: {json.dumps(j)}\n\n"
            idle = 0 if changed else idle + 1
            if idle >= 15:
                yield ": keepalive\n\n"
                idle = 0
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
