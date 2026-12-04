"""QA scorecards (create, version, activate) and evaluation results/overrides."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from callintel import auth, jobs, scorecards
from callintel import models as m
from callintel.api.serialize import iso, job_dict
from callintel.auth import Admin, Manager
from callintel.db import get_db
from callintel.models import (
    Call,
    CallEvaluation,
    CriterionEvaluation,
    ProcessingJob,
    Scorecard,
    ScorecardVersion,
    TranscriptSegment,
    utcnow,
)
from callintel.scorecards import ScorecardIn

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]


def _criterion_dict(c: m.ScorecardCriterion) -> dict[str, Any]:
    return {"id": c.id, "key": c.key, "name": c.name, "weight": c.weight, "instructions": c.instructions,
            "kind": c.kind, "rule": c.rule}


def scorecard_dict(db: Session, sc: Scorecard) -> dict[str, Any]:
    v = db.get(ScorecardVersion, sc.current_version_id) if sc.current_version_id else None
    evaluated = db.scalar(select(func.count(CallEvaluation.id)).join(ScorecardVersion)
                          .where(ScorecardVersion.scorecard_id == sc.id)) or 0
    return {"id": sc.id, "name": sc.name, "enabled": sc.enabled, "archived": sc.archived,
            "version": v.version if v else None, "version_id": v.id if v else None,
            "description": v.description if v else None,
            "target": sc.target or {},
            "criteria": [_criterion_dict(c) for c in v.criteria] if v else [],
            "total_weight": sum(c.weight for c in v.criteria) if v else 0,
            "evaluations": evaluated, "updated_at": iso(sc.updated_at)}


def _scorecard_or_404(db: Session, sid: int) -> Scorecard:
    sc = db.get(Scorecard, sid)
    if not sc or sc.archived:
        raise HTTPException(404, "Scorecard not found")
    return sc


@router.get("/scorecards")
def list_scorecards(db: DB):
    return [scorecard_dict(db, sc) for sc in
            db.scalars(select(Scorecard).where(Scorecard.archived.is_(False)).order_by(Scorecard.id))]


@router.get("/scorecard-templates")
def templates():
    return [{"id": k, **v} for k, v in scorecards.TEMPLATES.items()]


@router.post("/scorecards", status_code=201)
def create_scorecard(body: ScorecardIn, db: DB, _: Admin, request: Request):
    sc = scorecards.create(db, body)
    db.flush()
    auth.record(db, request, "scorecard_created", target=f"scorecard:{sc.id}", name=sc.name)
    db.commit()
    return scorecard_dict(db, sc)


@router.put("/scorecards/{sid}")
def update_scorecard(sid: int, body: ScorecardIn, db: DB, _: Admin, request: Request):
    """Changed content becomes a new version; calls already scored keep the version they used."""
    sc = scorecards.update(db, _scorecard_or_404(db, sid), body)
    auth.record(db, request, "scorecard_changed", target=f"scorecard:{sc.id}", name=sc.name)
    db.commit()
    return scorecard_dict(db, sc)


class ScorecardPatch(BaseModel):
    enabled: bool


@router.patch("/scorecards/{sid}")
def toggle_scorecard(sid: int, body: ScorecardPatch, db: DB, _: Admin, request: Request):
    sc = _scorecard_or_404(db, sid)
    sc.enabled = body.enabled
    auth.record(db, request, "scorecard_changed", target=f"scorecard:{sc.id}", name=sc.name, auto_scoring=sc.enabled)
    db.commit()
    return scorecard_dict(db, sc)


@router.delete("/scorecards/{sid}", status_code=204)
def archive_scorecard(sid: int, db: DB, _: Admin, request: Request):
    """Removed from use. Evaluations made with it are kept."""
    sc = _scorecard_or_404(db, sid)
    sc.archived, sc.enabled = True, False
    auth.record(db, request, "scorecard_removed", target=f"scorecard:{sc.id}", name=sc.name)
    db.commit()


class EvaluateIn(BaseModel):
    scorecard_id: int


@router.post("/calls/{call_id}/evaluate")
def evaluate_call(call_id: int, body: EvaluateIn, db: DB, _: Manager):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(404, "Call not found")
    sc = _scorecard_or_404(db, body.scorecard_id)
    if not sc.current_version_id:
        raise HTTPException(400, "This scorecard has no criteria yet")
    try:
        job = jobs.enqueue_evaluation(db, call, sc.current_version_id, reason="manual")
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(job)


class OverrideIn(BaseModel):
    """status None clears the override. score is optional points for pass/partial/fail."""

    status: Literal["pass", "partial", "fail", "not_applicable", "uncertain"] | None = None
    score: float | None = Field(default=None, ge=0)
    reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> OverrideIn:
        if self.status and not (self.reason or "").strip():
            raise ValueError("Give a reason for changing the AI's judgment")
        if self.score is not None and self.status not in m.QA_CREDIT:
            raise ValueError("Points can only be set for pass, partial or fail")
        return self


@router.patch("/criterion-evaluations/{item_id}")
def override_criterion(item_id: int, body: OverrideIn, db: DB, _: Manager, request: Request):
    """A reviewer's judgment, stored next to (never over) the AI's."""
    it = db.get(CriterionEvaluation, item_id)
    if not it:
        raise HTTPException(404, "Not found")
    if body.score is not None and body.score > it.weight:
        raise HTTPException(422, f"Points can't exceed this criterion's weight ({it.weight})")
    if body.status is None:
        it.override_status = it.override_score = it.override_reason = it.override_at = None
    else:
        it.override_status, it.override_score = body.status, body.score
        it.override_reason, it.override_at = body.reason.strip(), utcnow()
    ev = db.get(CallEvaluation, it.evaluation_id)
    auth.record(db, request, "score_overridden" if body.status else "override_removed", target=f"call:{ev.call_id}",
                criterion_item=it.id, status=body.status, reason=body.reason.strip() if body.reason else None)
    db.commit()
    ev = db.get(CallEvaluation, it.evaluation_id)
    return {"score": scorecards.score(ev.items), "item_id": it.id}


# -- results for the call page / list -----------------------------------------------------------------

def evaluation_dict(db: Session, ev: CallEvaluation, segments: list[TranscriptSegment],
                    current_basis: str | None) -> dict[str, Any]:
    v = db.get(ScorecardVersion, ev.scorecard_version_id)
    crit = {c.id: c for c in v.criteria}
    items = []
    for it in ev.items:
        c = crit.get(it.criterion_id)
        lines = [segments[i] for i in it.evidence if i < len(segments)]
        status, points = scorecards.effective(it)
        ai_points = m.QA_CREDIT[it.status] * it.weight if it.status in m.QA_CREDIT else None
        items.append({
            "id": it.id, "key": c.key if c else None, "name": c.name if c else "?", "weight": it.weight,
            "instructions": c.instructions if c else None,
            "ai": {"status": it.status, "points": ai_points, "explanation": it.explanation,
                   "confidence": it.confidence},
            "evidence": it.evidence,
            # Quotation and time range come from the stored transcript, not from model-written text.
            "quote": lines[0].text[:300] if lines else None,
            "start": lines[0].start if lines else None, "end": lines[0].end if lines else None,
            "override": ({"status": it.override_status, "score": it.override_score, "reason": it.override_reason,
                          "at": iso(it.override_at)} if it.override_status else None),
            "status": status, "points": points,
        })
    from callintel.api.quality_api import acks_for, disputes_by_item
    disputes = disputes_by_item(db, [it["id"] for it in items])
    for it in items:
        it["disputes"] = disputes.get(it["id"], [])
    return {"id": ev.id, "job_id": ev.job_id, "scorecard_id": v.scorecard_id, "scorecard_name": v.name,
            "acks": acks_for(db, ev.id),
            "version": v.version, "version_id": v.id, "model": ev.model, "created_at": iso(ev.created_at),
            "stale": current_basis is not None and current_basis != ev.basis,
            "ai_score": scorecards.score(ev.items, use_overrides=False), "score": scorecards.score(ev.items),
            "items": items}


def latest_evaluations(db: Session, transcript_job_ids: list[int]) -> dict[int, dict[int, CallEvaluation]]:
    """transcript job -> scorecard id -> newest evaluation."""
    out: dict[int, dict[int, CallEvaluation]] = {}
    if transcript_job_ids:
        rows = db.execute(select(CallEvaluation, ScorecardVersion.scorecard_id).join(ScorecardVersion)
                          .where(CallEvaluation.transcript_job_id.in_(transcript_job_ids))
                          .order_by(CallEvaluation.id)).all()
        for ev, sid in rows:
            out.setdefault(ev.transcript_job_id, {})[sid] = ev
    return out


def qa_for_call(db: Session, call: Call, segments: list[TranscriptSegment], basis: str | None,
                include_config: bool = True) -> list[dict]:
    """Per scorecard: the latest evaluation of the shown transcript and the latest evaluation job."""
    jid = call.current_job_id
    evals = latest_evaluations(db, [jid]).get(jid, {}) if jid else {}
    latest_job: dict[int, ProcessingJob] = {}
    for j in call.jobs:
        if j.kind == m.EVALUATE and j.scorecard_version_id:
            v = db.get(ScorecardVersion, j.scorecard_version_id)
            if v:
                latest_job[v.scorecard_id] = j
    out = []
    for sid in sorted(set(evals) | set(latest_job)):
        sc = db.get(Scorecard, sid)
        ev = evals.get(sid)
        out.append({"scorecard_id": sid, "scorecard_name": sc.name if sc else "?",
                    "archived": bool(sc and sc.archived),
                    "job": job_dict(latest_job.get(sid), include_config=include_config),
                    "evaluation": evaluation_dict(db, ev, segments, basis) if ev else None})
    return out
