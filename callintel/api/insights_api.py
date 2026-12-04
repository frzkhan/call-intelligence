"""Business insights: ask a management question, get an answer grounded in stored calls."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel import insights, jobs
from callintel.api.serialize import iso
from callintel.auth import AnyUser
from callintel.db import get_db
from callintel.models import Call, CallAnalysis, InsightRun
from callintel.redact import redact_deep, viewer_masked

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]


def _analysis_state(db: Session) -> dict[str, int]:
    calls = db.scalars(select(Call).where(Call.current_job_id.is_not(None))).all()
    latest: dict[int, CallAnalysis] = {}
    for a in db.scalars(select(CallAnalysis).order_by(CallAnalysis.id)):
        latest[a.transcript_job_id] = a
    outdated = sum(1 for c in calls if c.current_job_id in latest
                   and insights._version(latest[c.current_job_id].prompt_version) < insights.FACTS_SINCE_VERSION)
    missing = sum(1 for c in calls if c.current_job_id not in latest)
    return {"transcribed": len(calls), "outdated": outdated, "not_analysed": missing}


@router.get("/insights/options")
def options(db: DB):
    return {"presets": insights.PRESETS, "windows": [{"key": k, "label": v} for k, v in insights.WINDOWS.items()],
            "topics": [{"key": k, "label": v["label"]} for k, v in insights.TOPICS.items()],
            "criteria": insights.criteria_options(db), "analysis": _analysis_state(db)}


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    window: Literal["this_month", "last_30", "last_90", "all"] = "last_90"
    topic: str | None = None
    criterion_key: str | None = None
    agent: str | None = None
    team: str | None = None
    direction: Literal["inbound", "outbound"] | None = None


def _unchecked_names(r: InsightRun) -> list[str]:
    """Names in the question of an answer saved before scope checks existed (no warning could be shown)."""
    if r.status != "completed" or "restriction" in (r.params or {}) or (r.result or {}).get("warning"):
        return []
    if insights.preset_for(r.question) or (r.result or {}).get("kind") == "unsupported":
        return []
    return insights.named_terms(r.question)


def run_summary(r: InsightRun) -> dict:
    return {"id": r.id, "question": r.question, "topic": r.topic, "params": r.params, "status": r.status,
            "unchecked_names": _unchecked_names(r),
            "stage": r.stage, "error": r.error, "model": r.model, "calls_covered": r.calls_covered,
            "headline": (r.result or {}).get("headline"), "created_at": iso(r.created_at),
            "finished_at": iso(r.finished_at)}


@router.post("/insights", status_code=201)
def ask(body: AskIn, db: DB, request: Request):
    if body.topic and body.topic not in insights.TOPICS:
        raise HTTPException(422, "Unknown topic")
    run = InsightRun(question=body.question.strip(), topic=body.topic, status="queued",
                     params={"window": body.window, "criterion_key": body.criterion_key,
                             "agent": body.agent, "team": body.team, "direction": body.direction})
    db.add(run)
    db.commit()
    runner = getattr(request.app.state, "insights", None)
    if runner:
        runner.wake.set()
    return run_summary(run)


@router.get("/insights")
def history(db: DB, limit: int = 30):
    return [run_summary(r) for r in db.scalars(select(InsightRun).order_by(InsightRun.id.desc()).limit(limit))]


@router.get("/insights/{run_id}")
def get_run(run_id: int, db: DB, user: AnyUser):
    r = db.get(InsightRun, run_id)
    if not r:
        raise HTTPException(404, "Not found")
    return {**run_summary(r), "result": redact_deep(r.result) if viewer_masked(db, user) else r.result}


@router.delete("/insights/{run_id}", status_code=204)
def delete_run(run_id: int, db: DB):
    r = db.get(InsightRun, run_id)
    if r and r.status != "running":
        db.delete(r)
        db.commit()


@router.post("/analysis/refresh")
def refresh_analyses(db: DB):
    """Re-analyse calls whose analysis is missing or predates the facts insights need."""
    latest: dict[int, CallAnalysis] = {}
    for a in db.scalars(select(CallAnalysis).order_by(CallAnalysis.id)):
        latest[a.transcript_job_id] = a
    queued = skipped = 0
    for c in db.scalars(select(Call).where(Call.current_job_id.is_not(None))):
        a = latest.get(c.current_job_id)
        if a and insights._version(a.prompt_version) >= insights.FACTS_SINCE_VERSION:
            continue
        try:
            jobs.enqueue_analysis(db, c, reason="refresh")
            queued += 1
        except jobs.JobStateError:
            skipped += 1
    db.commit()
    return {"queued": queued, "skipped": skipped}
