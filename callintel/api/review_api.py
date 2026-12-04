"""Risk flags, the review queue, coaching tasks and calibration.

Flags are review suggestions. Nothing here changes a call's score; it records what a person
confirmed or dismissed, and what to work on with the agent.
"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from callintel import auth, rules
from callintel.api.serialize import flag_dict, flag_label, iso, roles_state
from callintel.auth import AnyUser, Manager
from callintel.db import get_db
from callintel.insights import WINDOWS, window_bounds
from callintel.metrics import talk_stats
from callintel.models import (
    Call,
    CallAnalysis,
    CallEvaluation,
    CallFlag,
    CallNote,
    CallReview,
    CoachingTask,
    CriterionEvaluation,
    ScorecardCriterion,
    Speaker,
    TranscriptSegment,
    utcnow,
)
from callintel.redact import redact, viewer_masked
from callintel.settings import get_policies

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]

FLAG_LABEL = rules.FLAG_LABELS
SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}


@router.get("/flags")
def list_flags(db: DB, _: Manager, status: str = "open", severity: str | None = None, limit: int = 200):
    stmt = select(CallFlag).order_by(CallFlag.id.desc()).limit(min(limit, 1000))
    if status:
        stmt = stmt.where(CallFlag.review_status == status)
    if severity:
        stmt = stmt.where(CallFlag.severity == severity)
    return [flag_dict(f) for f in db.scalars(stmt)]


class FlagReview(BaseModel):
    status: Literal["open", "confirmed", "dismissed"]
    note: str | None = Field(default=None, max_length=2000)


@router.patch("/flags/{flag_id}")
def review_flag(flag_id: int, body: FlagReview, db: DB, user: Manager, request: Request):
    f = db.get(CallFlag, flag_id)
    if not f:
        raise HTTPException(404, "Flag not found")
    f.review_status = body.status
    f.review_note = (body.note or "").strip() or None
    f.reviewed_by = user.username
    f.reviewed_at = utcnow() if body.status != "open" else None
    auth.record(db, request, "flag_reviewed", target=f"call:{f.call_id}", flag=f.type, status=body.status)
    db.commit()
    return flag_dict(f)


@router.post("/calls/{call_id}/flags/refresh")
def refresh_flags(call_id: int, db: DB, _: Manager):
    """Re-run the code rules on the stored transcript (e.g. after changing phrases in Settings)."""
    call = db.get(Call, call_id)
    if not call or not call.current_job_id:
        raise HTTPException(404, "Call or transcript not found")
    speakers = list(db.scalars(select(Speaker).where(Speaker.job_id == call.current_job_id)))
    segments = list(db.scalars(select(TranscriptSegment).where(TranscriptSegment.job_id == call.current_job_id)
                               .order_by(TranscriptSegment.idx)))
    pol = get_policies(db).flags
    db.execute(delete(CallFlag).where(CallFlag.call_id == call.id, CallFlag.source == "rule",
                                        CallFlag.review_status == "open"))
    stats = talk_stats(call.duration_s, [(s.speaker_id, s.start, s.end) for s in segments], None)
    by_id = {s.id: s for s in speakers}
    lines = [rules.Line(idx=s.idx, start=s.start, end=s.end, text=s.text,
                        role=by_id[s.speaker_id].role if s.speaker_id in by_id else "unknown",
                        speaker=by_id[s.speaker_id].label if s.speaker_id in by_id else "UNKNOWN",
                        speaker_id=s.speaker_id) for s in segments]
    analysis = db.scalar(select(CallAnalysis).where(CallAnalysis.transcript_job_id == call.current_job_id)
                         .order_by(CallAnalysis.id.desc()).limit(1))
    for f in rules.detect_flags(lines, call.duration_s, stats, pol,
                                analysis=analysis.result if analysis else None):
        db.add(CallFlag(call_id=call.id, job_id=call.current_job_id, type=f.type, severity=f.severity,
                        explanation=f.explanation, evidence=f.evidence, confidence=f.confidence, source="rule"))
    db.commit()
    return {"flags": [flag_dict(f) for f in db.scalars(select(CallFlag).where(CallFlag.call_id == call.id))]}


@router.get("/review")
def review_queue(db: DB, user: Manager, window: str = "last_90", limit: int = 100):
    """Calls a manager should look at: open risk flags and voices nobody has identified."""
    start, end, label = window_bounds(window if window in WINDOWS else "last_90")
    stmt = select(Call).where(Call.imported_at <= end).order_by(Call.imported_at.desc())
    if start is not None:
        stmt = stmt.where(Call.imported_at >= start)
    calls = list(db.scalars(auth.scope_calls(stmt, user)))
    ids = [c.id for c in calls]
    flags: dict[int, list[CallFlag]] = {}
    if ids:
        for f in db.scalars(select(CallFlag).where(CallFlag.call_id.in_(ids), CallFlag.review_status == "open")
                            .order_by(CallFlag.id)):
            flags.setdefault(f.call_id, []).append(f)
    jids = [c.current_job_id for c in calls if c.current_job_id]
    speakers: dict[int, list[Speaker]] = {}
    if jids:
        for s in db.scalars(select(Speaker).where(Speaker.job_id.in_(jids)).order_by(Speaker.label)):
            speakers.setdefault(s.job_id, []).append(s)
    out = []
    for c in calls:
        reasons = [flag_label(f.type) for f in flags.get(c.id, [])]
        state = roles_state(speakers.get(c.current_job_id, [])) if c.current_job_id else "none"
        if state in ("none", "partial") and c.current_job_id:
            reasons.append("Voices not identified")
        if not reasons:
            continue
        sev = max((f.severity for f in flags.get(c.id, [])), key=lambda s: SEVERITY_RANK.get(s, 0), default=None)
        out.append({"id": c.id, "filename": c.original_filename, "imported_at": iso(c.imported_at),
                    "agent_ref": c.agent_ref, "team_ref": c.team_ref, "duration_s": c.duration_s,
                    "severity": sev, "reasons": reasons,
                    "flags": [flag_dict(f)
                              for f in flags.get(c.id, [])]})
    out.sort(key=lambda r: (-SEVERITY_RANK.get(r["severity"] or "", 0), "Voices not identified" not in r["reasons"],
                            r["imported_at"]))
    items = out[:limit]
    if viewer_masked(db, user):
        for it in items:
            for f in it["flags"]:
                f["explanation"] = redact(f["explanation"]) if f.get("explanation") else f.get("explanation")
    return {"window": {"key": window, "label": label}, "total": len(out), "items": items}


# --- call notes ----------------------------------------------------------------------------------

class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def _note_dict(n: CallNote) -> dict:
    return {"id": n.id, "call_id": n.call_id, "text": n.text, "username": n.username,
            "created_at": iso(n.created_at)}


def _visible_call(db: Session, call_id: int, user) -> Call:
    call = db.get(Call, call_id)
    if not call or not auth.can_see_call(user, call):
        raise HTTPException(404, "Call not found")
    return call


@router.get("/calls/{call_id}/notes")
def list_notes(call_id: int, db: DB, user: AnyUser):
    _visible_call(db, call_id, user)
    return [_note_dict(n) for n in db.scalars(select(CallNote).where(CallNote.call_id == call_id)
                                              .order_by(CallNote.id))]


@router.post("/calls/{call_id}/notes", status_code=201)
def add_note(call_id: int, body: NoteIn, db: DB, user: Manager, request: Request):
    call = _visible_call(db, call_id, user)
    note = CallNote(call_id=call.id, user_id=user.id, username=user.username, text=body.text.strip())
    db.add(note)
    db.flush()
    auth.record(db, request, "note_added", target=f"call:{call.id}", note=note.id)
    db.commit()
    return _note_dict(note)


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: int, db: DB, _: Manager, request: Request):
    note = db.get(CallNote, note_id)
    if not note:
        raise HTTPException(404, "Note not found")
    auth.record(db, request, "note_removed", target=f"call:{note.call_id}", note=note.id)
    db.delete(note)
    db.commit()


# --- coaching ------------------------------------------------------------------------------------

class CoachingIn(BaseModel):
    agent_ref: str = Field(min_length=1, max_length=200)
    call_id: int | None = None
    scorecard_id: int | None = None
    criterion_key: str | None = Field(default=None, max_length=40)
    criterion_name: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)


def _coaching_dict(t: CoachingTask) -> dict:
    return {"id": t.id, "agent_ref": t.agent_ref, "call_id": t.call_id, "scorecard_id": t.scorecard_id,
            "criterion_key": t.criterion_key, "criterion_name": t.criterion_name, "note": t.note,
            "status": t.status, "created_by": t.created_by, "created_at": iso(t.created_at),
            "done_at": iso(t.done_at), "session_id": t.session_id}


@router.post("/coaching", status_code=201)
def create_coaching(body: CoachingIn, db: DB, user: Manager, request: Request):
    if body.call_id is not None and not db.get(Call, body.call_id):
        raise HTTPException(404, "Call not found")
    t = CoachingTask(agent_ref=body.agent_ref.strip(), call_id=body.call_id, scorecard_id=body.scorecard_id,
                     criterion_key=body.criterion_key, criterion_name=body.criterion_name,
                     note=(body.note or "").strip() or None, created_by=user.username)
    db.add(t)
    db.flush()
    auth.record(db, request, "coaching_added", target=f"agent:{t.agent_ref}", call=t.call_id,
                criterion=t.criterion_name)
    db.commit()
    return _coaching_dict(t)


@router.get("/coaching")
def list_coaching(db: DB, user: AnyUser, agent: str | None = None, status: str | None = "open"):
    stmt = select(CoachingTask).order_by(CoachingTask.id.desc())
    if user.role == "agent":
        agent = user.agent_name or ""
    if agent is not None:
        stmt = stmt.where(CoachingTask.agent_ref == agent)
    if status:
        stmt = stmt.where(CoachingTask.status == status)
    return [_coaching_dict(t) for t in db.scalars(stmt)]


class CoachingPatch(BaseModel):
    status: Literal["open", "done", "cancelled"]


@router.patch("/coaching/{task_id}")
def update_coaching(task_id: int, body: CoachingPatch, db: DB, _: Manager, request: Request):
    t = db.get(CoachingTask, task_id)
    if not t:
        raise HTTPException(404, "Task not found")
    t.status = body.status
    t.done_at = utcnow() if body.status == "done" else None
    auth.record(db, request, "coaching_changed", target=f"agent:{t.agent_ref}", status=body.status)
    db.commit()
    return _coaching_dict(t)


# --- calibration ---------------------------------------------------------------------------------

class ReviewIn(BaseModel):
    status: Literal["pass", "partial", "fail", "not_applicable", "uncertain"]
    note: str | None = Field(default=None, max_length=2000)


@router.post("/criterion-evaluations/{item_id}/review", status_code=201)
def add_review(item_id: int, body: ReviewIn, db: DB, user: Manager, request: Request):
    """A reviewer's independent judgment, kept separately from the AI's and from any override."""
    it = db.get(CriterionEvaluation, item_id)
    if not it:
        raise HTTPException(404, "Criterion not found")
    r = db.scalar(select(CallReview).where(CallReview.criterion_evaluation_id == item_id,
                                           CallReview.reviewer_id == user.id))
    if r is None:
        r = CallReview(criterion_evaluation_id=item_id, reviewer_id=user.id, reviewer=user.username,
                       status=body.status, note=(body.note or "").strip() or None)
        db.add(r)
    else:
        r.status, r.note = body.status, (body.note or "").strip() or None
    auth.record(db, request, "criterion_reviewed", target=f"criterion:{item_id}", status=body.status)
    db.commit()
    return {"id": r.id, "status": r.status, "reviewer": r.reviewer, "note": r.note}


@router.get("/criterion-evaluations/{item_id}/reviews")
def list_reviews(item_id: int, db: DB, _: AnyUser):
    return [{"id": r.id, "reviewer": r.reviewer, "status": r.status, "note": r.note, "created_at": iso(r.created_at)}
            for r in db.scalars(select(CallReview).where(CallReview.criterion_evaluation_id == item_id)
                                .order_by(CallReview.id))]


@router.get("/calibration")
def calibration(db: DB, _: Manager, window: str = "last_90"):
    """How often reviewers agree with the AI, and with each other, per criterion."""
    start, end, label = window_bounds(window if window in WINDOWS else "last_90")
    stmt = (select(CallReview, CriterionEvaluation, ScorecardCriterion.name, Call.imported_at)
            .join(CriterionEvaluation, CallReview.criterion_evaluation_id == CriterionEvaluation.id)
            .join(ScorecardCriterion, CriterionEvaluation.criterion_id == ScorecardCriterion.id)
            .join(CallEvaluation, CriterionEvaluation.evaluation_id == CallEvaluation.id)
            .join(Call, CallEvaluation.call_id == Call.id)
            .where(Call.imported_at <= end))
    if start is not None:
        stmt = stmt.where(Call.imported_at >= start)
    rows = db.execute(stmt).all()
    by_name: dict[str, list[tuple[str, str]]] = {}
    for rev, item, name, _imported in rows:
        by_name.setdefault(name, []).append((rev.status, _ai_status(db, item.id)))
    out = []
    for name, pairs in sorted(by_name.items()):
        agree = sum(1 for human, ai in pairs if human == ai)
        out.append({"name": name, "reviews": len(pairs),
                    "ai_agreement_pct": round(100 * agree / len(pairs), 1)})
    total = sum(r["reviews"] for r in out)
    agree = sum(r["ai_agreement_pct"] * r["reviews"] / 100 for r in out)
    return {"window": {"key": window, "label": label}, "reviews": total,
            "ai_agreement_pct": round(100 * agree / total, 1) if total else None, "criteria": out}


def _ai_status(db: Session, item_id: int) -> str:
    """The model's own judgment. Reviewer overrides are a human decision and are compared separately."""
    it = db.get(CriterionEvaluation, item_id)
    return it.status if it else "unknown"
