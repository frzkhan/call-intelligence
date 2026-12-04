"""The agent feedback loop and the manager's tools around it.

- QA disputes: an agent disagrees with one scored criterion on their own call; a manager upholds (and
  the score changes through a normal override) or rejects it. Acknowledgements: an agent confirms
  they've read an evaluation.
- Moments: manager-defined phrases spotted in every call, with counts and the calls they're in.
- Coaching sessions: a one-to-one with an agent that gathers coaching tasks and calls, with notes and
  the agent's sign-off.
- Cases: repeat calls from the same customer, linked by the customer reference.

Every change is written to the activity log. Agents only ever reach their own calls and sessions.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from callintel import auth, cases, moments, scorecards
from callintel.api.serialize import iso
from callintel.auth import AnyUser, Manager
from callintel.db import get_db
from callintel.models import (
    Call,
    CallAnalysis,
    CallEvaluation,
    CallMoment,
    Case,
    CoachingSession,
    CoachingSessionCall,
    CoachingTask,
    CriterionEvaluation,
    EvaluationAck,
    Moment,
    QADispute,
    ScorecardCriterion,
    utcnow,
)
from callintel.redact import mask_ref, masked_for, redact, redact_deep, viewer_masked
from callintel.settings import get_policies

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]


def _visible_call(db: Session, call_id: int, user, request: Request | None = None) -> Call:
    call = db.get(Call, call_id)
    if not call or not auth.can_see_call(user, call):
        if call and request is not None:
            auth.record(db, request, "access_denied", target=f"call:{call_id}")
            db.commit()
        raise HTTPException(404, "Call not found")
    return call


# --- QA disputes and acknowledgements --------------------------------------------------------------

class DisputeIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class DisputeDecision(BaseModel):
    decision: Literal["upheld", "rejected"]
    note: str | None = Field(default=None, max_length=2000)
    # When upholding: the score the reviewer gives instead (defaults to a pass).
    status: Literal["pass", "partial", "fail", "not_applicable"] | None = None


def dispute_dict(d: QADispute, crit_name: str | None = None, call: Call | None = None) -> dict[str, Any]:
    out = {"id": d.id, "call_id": d.call_id, "item_id": d.criterion_evaluation_id, "agent_ref": d.agent_ref,
           "raised_by": d.raised_by, "reason": d.reason, "status": d.status, "resolution_note": d.resolution_note,
           "resolved_by": d.resolved_by, "resolved_at": iso(d.resolved_at), "created_at": iso(d.created_at)}
    if crit_name is not None:
        out["criterion"] = crit_name
    if call is not None:
        out["call"] = {"id": call.id, "original_filename": call.original_filename, "agent_ref": call.agent_ref,
                       "imported_at": iso(call.imported_at)}
    return out


def disputes_by_item(db: Session, item_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    if item_ids:
        for d in db.scalars(select(QADispute).where(QADispute.criterion_evaluation_id.in_(item_ids))
                            .order_by(QADispute.id)):
            out.setdefault(d.criterion_evaluation_id, []).append(dispute_dict(d))
    return out


def acks_for(db: Session, evaluation_id: int) -> list[dict[str, Any]]:
    return [{"username": a.username, "comment": a.comment, "at": iso(a.created_at)}
            for a in db.scalars(select(EvaluationAck).where(EvaluationAck.evaluation_id == evaluation_id)
                                .order_by(EvaluationAck.id))]


@router.post("/criterion-evaluations/{item_id}/dispute", status_code=201)
def raise_dispute(item_id: int, body: DisputeIn, db: DB, user: AnyUser, request: Request):
    it = db.get(CriterionEvaluation, item_id)
    ev = db.get(CallEvaluation, it.evaluation_id) if it else None
    if not it or not ev:
        raise HTTPException(404, "Not found")
    call = _visible_call(db, ev.call_id, user, request)
    if db.scalar(select(QADispute.id).where(QADispute.criterion_evaluation_id == item_id, QADispute.status == "open")):
        raise HTTPException(409, "This score already has an open dispute.")
    d = QADispute(call_id=call.id, criterion_evaluation_id=item_id, agent_ref=call.agent_ref, raised_by_id=user.id,
                  raised_by=user.username, reason=body.reason.strip())
    db.add(d)
    db.flush()
    auth.record(db, request, "score_disputed", target=f"call:{call.id}", criterion_item=item_id, dispute=d.id)
    db.commit()
    return dispute_dict(d)


@router.get("/disputes")
def list_disputes(db: DB, user: AnyUser, status: str | None = "open", limit: int = 200):
    stmt = (select(QADispute, ScorecardCriterion.name, Call)
            .join(CriterionEvaluation, CriterionEvaluation.id == QADispute.criterion_evaluation_id)
            .join(ScorecardCriterion, ScorecardCriterion.id == CriterionEvaluation.criterion_id)
            .join(Call, Call.id == QADispute.call_id).order_by(QADispute.id.desc()).limit(min(limit, 500)))
    if status:
        stmt = stmt.where(QADispute.status == status)
    if auth.is_agent(user):
        stmt = stmt.where(Call.agent_ref == (user.agent_name or ""))
    return [dispute_dict(d, name, call) for d, name, call in db.execute(stmt)]


@router.patch("/disputes/{dispute_id}")
def decide_dispute(dispute_id: int, body: DisputeDecision, db: DB, user: Manager, request: Request):
    d = db.get(QADispute, dispute_id)
    if not d:
        raise HTTPException(404, "Dispute not found")
    if d.status != "open":
        raise HTTPException(409, "This dispute has already been decided.")
    note = (body.note or "").strip() or None
    if body.decision == "rejected" and not note:
        raise HTTPException(422, "Say why the score stands, so the agent can see it.")
    d.status, d.resolution_note, d.resolved_by, d.resolved_at = body.decision, note, user.username, utcnow()
    if body.decision == "upheld":
        it = db.get(CriterionEvaluation, d.criterion_evaluation_id)
        status = body.status or "pass"
        it.override_status, it.override_score = status, None
        it.override_reason = f"Dispute upheld: {note}" if note else "Dispute upheld."
        it.override_at = utcnow()
    auth.record(db, request, f"dispute_{body.decision}", target=f"call:{d.call_id}", dispute=d.id,
                criterion_item=d.criterion_evaluation_id)
    db.commit()
    return dispute_dict(d)


class AckIn(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/evaluations/{evaluation_id}/acknowledge", status_code=201)
def acknowledge(evaluation_id: int, body: AckIn, db: DB, user: AnyUser, request: Request):
    ev = db.get(CallEvaluation, evaluation_id)
    if not ev:
        raise HTTPException(404, "Not found")
    call = _visible_call(db, ev.call_id, user, request)
    if db.scalar(select(EvaluationAck.id).where(EvaluationAck.evaluation_id == ev.id, EvaluationAck.user_id == user.id)):
        raise HTTPException(409, "You've already acknowledged this evaluation.")
    db.add(EvaluationAck(evaluation_id=ev.id, user_id=user.id, username=user.username,
                         comment=(body.comment or "").strip() or None))
    auth.record(db, request, "evaluation_acknowledged", target=f"call:{call.id}", evaluation=ev.id)
    db.commit()
    return {"acks": acks_for(db, ev.id)}


# --- moments ---------------------------------------------------------------------------------------

class MomentIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    phrases: list[str] = Field(min_length=1, max_length=100)
    speaker: Literal["any", "agent", "customer"] = "any"
    enabled: bool = True


def _window(window: str) -> datetime | None:
    days = {"last_7": 7, "last_30": 30, "last_90": 90}.get(window)
    return utcnow() - timedelta(days=days) if days else None


def _moment_dict(mo: Moment, count: int = 0, total: int = 0, trend: list[int] | None = None) -> dict[str, Any]:
    return {"id": mo.id, "name": mo.name, "description": mo.description, "phrases": mo.phrases or [],
            "speaker": mo.speaker, "enabled": mo.enabled, "created_by": mo.created_by,
            "updated_at": iso(mo.updated_at), "calls": count, "share": (count / total) if total else None,
            "trend": trend or []}


@router.get("/moments")
def list_moments(db: DB, user: AnyUser, window: str = "last_30"):
    """Counts for the chosen window; the trend always covers the last 8 weeks, so it reads the same everywhere."""
    since = _window(window)
    now = utcnow()
    trend_since = now - timedelta(weeks=8)
    base = auth.scope_calls(select(Call.id, Call.imported_at).where(Call.current_job_id.is_not(None)), user)
    floor = min(since, trend_since) if since else None
    calls = db.execute(base.where(Call.imported_at >= floor) if floor else base).all()
    in_window = {cid for cid, at in calls if not since or at >= since}
    total = len(in_window)
    counts: Counter[int] = Counter()
    weekly: dict[int, Counter[int]] = {}
    if calls:
        at_of = dict(calls)
        for mid, cid in db.execute(select(CallMoment.moment_id, CallMoment.call_id)
                                   .where(CallMoment.call_id.in_(list(at_of)))).all():
            if cid in in_window:
                counts[mid] += 1
            age = (now - at_of[cid]).days // 7
            if age < 8:
                weekly.setdefault(mid, Counter())[age] += 1
    out = []
    for mo in db.scalars(select(Moment).order_by(Moment.name)):
        w = weekly.get(mo.id, Counter())
        out.append(_moment_dict(mo, counts[mo.id], total, [w[i] for i in range(7, -1, -1)]))
    return {"window": window, "calls": total, "moments": out}


@router.post("/moments", status_code=201)
def create_moment(body: MomentIn, db: DB, user: Manager, request: Request):
    phrases = moments.clean_phrases(body.phrases)
    if not phrases:
        raise HTTPException(422, "Add at least one phrase to look for.")
    mo = Moment(name=body.name.strip(), description=(body.description or "").strip() or None, phrases=phrases,
                speaker=body.speaker, enabled=body.enabled, created_by=user.username)
    db.add(mo)
    db.flush()
    n = moments.backfill(db, mo)
    auth.record(db, request, "moment_created", target=f"moment:{mo.id}", name=mo.name, matched=n)
    db.commit()
    return _moment_dict(mo, n)


@router.put("/moments/{moment_id}")
def update_moment(moment_id: int, body: MomentIn, db: DB, user: Manager, request: Request):
    mo = db.get(Moment, moment_id)
    if not mo:
        raise HTTPException(404, "Moment not found")
    phrases = moments.clean_phrases(body.phrases)
    if not phrases:
        raise HTTPException(422, "Add at least one phrase to look for.")
    mo.name, mo.description = body.name.strip(), (body.description or "").strip() or None
    mo.phrases, mo.speaker, mo.enabled, mo.updated_at = phrases, body.speaker, body.enabled, utcnow()
    n = moments.backfill(db, mo)
    auth.record(db, request, "moment_changed", target=f"moment:{mo.id}", name=mo.name, matched=n)
    db.commit()
    return _moment_dict(mo, n)


@router.delete("/moments/{moment_id}", status_code=204)
def delete_moment(moment_id: int, db: DB, user: Manager, request: Request):
    mo = db.get(Moment, moment_id)
    if not mo:
        raise HTTPException(404, "Moment not found")
    auth.record(db, request, "moment_deleted", target=f"moment:{mo.id}", name=mo.name)
    db.delete(mo)
    db.commit()


@router.post("/moments/preview")
def preview_moment(body: MomentIn, db: DB, user: Manager, limit: int = 8):
    """How a draft moment would match, on recent calls, before saving it."""
    draft = Moment(name=body.name, phrases=moments.clean_phrases(body.phrases), speaker=body.speaker)
    recent = db.scalars(select(Call).where(Call.current_job_id.is_not(None))
                        .order_by(Call.imported_at.desc()).limit(500)).all()
    hits, examples = 0, []
    for call in recent:
        lines = moments._lines(db, call)
        idx = moments.match(draft, lines)
        if idx:
            hits += 1
            if len(examples) < limit:
                text = next(t for i, _, t in lines if i == idx[0])
                examples.append({"call_id": call.id, "original_filename": call.original_filename,
                                 "agent_ref": call.agent_ref, "line": idx[0], "text": text[:240]})
    if masked_for(user.role, get_policies(db).privacy.mask_for):
        for ex in examples:
            ex["text"] = redact(ex["text"])
    return {"checked": len(recent), "matched": hits, "examples": examples}


# --- coaching sessions -----------------------------------------------------------------------------

class SessionIn(BaseModel):
    agent_ref: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    scheduled_for: datetime | None = None
    notes: str | None = Field(default=None, max_length=5000)
    task_ids: list[int] = Field(default_factory=list)
    call_ids: list[int] = Field(default_factory=list)


class SessionPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    scheduled_for: datetime | None = None
    notes: str | None = Field(default=None, max_length=5000)
    status: Literal["planned", "completed", "cancelled"] | None = None
    add_task_ids: list[int] = Field(default_factory=list)
    add_call_ids: list[int] = Field(default_factory=list)
    remove_call_ids: list[int] = Field(default_factory=list)


class SessionAck(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


def _session_dict(db: Session, s: CoachingSession, full: bool = False, mask: bool = False) -> dict[str, Any]:
    tasks = db.scalars(select(CoachingTask).where(CoachingTask.session_id == s.id).order_by(CoachingTask.id)).all()
    links = db.scalars(select(CoachingSessionCall).where(CoachingSessionCall.session_id == s.id)
                       .order_by(CoachingSessionCall.id)).all()
    out = {"id": s.id, "agent_ref": s.agent_ref, "title": s.title, "scheduled_for": iso(s.scheduled_for),
           "status": s.status, "notes": s.notes, "agent_ack_at": iso(s.agent_ack_at),
           "agent_comment": s.agent_comment, "created_by": s.created_by, "created_at": iso(s.created_at),
           "completed_at": iso(s.completed_at), "task_count": len(tasks), "call_count": len(links)}
    if full:
        call_ids = [ln.call_id for ln in links] + [t.call_id for t in tasks if t.call_id]
        calls = {c.id: c for c in db.scalars(select(Call).where(Call.id.in_(call_ids)))} if call_ids else {}
        summaries = {}
        if calls:
            for a in db.scalars(select(CallAnalysis).where(CallAnalysis.call_id.in_(list(calls)))
                                .order_by(CallAnalysis.id)):
                summaries[a.call_id] = (a.result or {}).get("summary")

        def call_brief(cid: int | None) -> dict[str, Any] | None:
            c = calls.get(cid) if cid else None
            return {"id": c.id, "original_filename": c.original_filename, "imported_at": iso(c.imported_at),
                    "duration_s": c.duration_s,
                    "summary": redact_deep(summaries.get(c.id)) if mask else summaries.get(c.id)} if c else None

        out["tasks"] = [{"id": t.id, "criterion_name": t.criterion_name, "note": t.note, "status": t.status,
                         "call": call_brief(t.call_id)} for t in tasks]
        out["calls"] = [{"id": ln.id, "note": ln.note, "start": ln.start, "call": call_brief(ln.call_id)}
                        for ln in links if ln.call_id in calls]
    return out


def _session_or_404(db: Session, sid: int, user) -> CoachingSession:
    s = db.get(CoachingSession, sid)
    if not s or (auth.is_agent(user) and s.agent_ref != (user.agent_name or "")):
        raise HTTPException(404, "Session not found")
    return s


def _attach(db: Session, s: CoachingSession, task_ids: list[int], call_ids: list[int]) -> None:
    for t in db.scalars(select(CoachingTask).where(CoachingTask.id.in_(task_ids or [-1]))):
        if t.agent_ref == s.agent_ref:
            t.session_id = s.id
    have = set(db.scalars(select(CoachingSessionCall.call_id).where(CoachingSessionCall.session_id == s.id)))
    for cid in call_ids:
        if cid not in have and db.get(Call, cid):
            db.add(CoachingSessionCall(session_id=s.id, call_id=cid))
            have.add(cid)


@router.get("/coaching/sessions")
def list_sessions(db: DB, user: AnyUser, agent: str | None = None, status: str | None = None):
    stmt = select(CoachingSession).order_by(CoachingSession.status != "planned",
                                            CoachingSession.scheduled_for.desc(), CoachingSession.id.desc())
    if auth.is_agent(user):
        agent = user.agent_name or ""
    if agent:
        stmt = stmt.where(CoachingSession.agent_ref == agent)
    if status:
        stmt = stmt.where(CoachingSession.status == status)
    return [_session_dict(db, s) for s in db.scalars(stmt)]


@router.get("/coaching/sessions/{sid}")
def get_session(sid: int, db: DB, user: AnyUser):
    return _session_dict(db, _session_or_404(db, sid, user), full=True, mask=viewer_masked(db, user))


@router.post("/coaching/sessions", status_code=201)
def create_session(body: SessionIn, db: DB, user: Manager, request: Request):
    s = CoachingSession(agent_ref=body.agent_ref.strip(), title=body.title.strip(), scheduled_for=body.scheduled_for,
                        notes=(body.notes or "").strip() or None, created_by=user.username)
    db.add(s)
    db.flush()
    _attach(db, s, body.task_ids, body.call_ids)
    auth.record(db, request, "coaching_session_created", target=f"agent:{s.agent_ref}", session=s.id)
    db.commit()
    return _session_dict(db, s, full=True, mask=viewer_masked(db, user))


@router.patch("/coaching/sessions/{sid}")
def update_session(sid: int, body: SessionPatch, db: DB, user: Manager, request: Request):
    s = _session_or_404(db, sid, user)
    fields = body.model_fields_set
    if "title" in fields and body.title:
        s.title = body.title.strip()
    if "scheduled_for" in fields:
        s.scheduled_for = body.scheduled_for
    if "notes" in fields:
        s.notes = (body.notes or "").strip() or None
    if body.status and body.status != s.status:
        s.status = body.status
        s.completed_at = utcnow() if body.status == "completed" else None
        if body.status == "completed":  # the session covered its tasks
            for t in db.scalars(select(CoachingTask).where(CoachingTask.session_id == s.id,
                                                           CoachingTask.status == "open")):
                t.status, t.done_at = "done", utcnow()
    _attach(db, s, body.add_task_ids, body.add_call_ids)
    if body.remove_call_ids:
        for ln in db.scalars(select(CoachingSessionCall).where(CoachingSessionCall.session_id == s.id,
                                                               CoachingSessionCall.call_id.in_(body.remove_call_ids))):
            db.delete(ln)
    auth.record(db, request, "coaching_session_changed", target=f"agent:{s.agent_ref}", session=s.id,
                status=s.status)
    db.commit()
    return _session_dict(db, s, full=True, mask=viewer_masked(db, user))


@router.post("/coaching/sessions/{sid}/acknowledge")
def acknowledge_session(sid: int, body: SessionAck, db: DB, user: AnyUser, request: Request):
    s = _session_or_404(db, sid, user)
    if not auth.is_agent(user):
        raise HTTPException(403, "Only the agent signs off their own coaching session.")
    s.agent_ack_at, s.agent_comment = utcnow(), (body.comment or "").strip() or None
    auth.record(db, request, "coaching_session_acknowledged", target=f"agent:{s.agent_ref}", session=s.id)
    db.commit()
    return _session_dict(db, s, full=True, mask=viewer_masked(db, user))


# --- cases -----------------------------------------------------------------------------------------

class CaseLink(BaseModel):
    other_call_id: int


class CasePatch(BaseModel):
    status: Literal["open", "closed"] | None = None
    title: str | None = Field(default=None, max_length=300)


class CustomerPatch(BaseModel):
    customer_ref: str | None = Field(default=None, max_length=200)


def _case_dict(db: Session, c: Case, n_calls: int | None = None, full: bool = False,
               mask: bool = False) -> dict[str, Any]:
    out = {"id": c.id, "customer_ref": c.customer_ref, "title": c.title, "status": c.status,
           "created_at": iso(c.created_at), "last_call_at": iso(c.last_call_at), "closed_at": iso(c.closed_at),
           "closed_by": c.closed_by, "calls": n_calls}
    if full:
        calls = db.scalars(select(Call).where(Call.case_id == c.id).order_by(Call.imported_at)).all()
        latest: dict[int, CallAnalysis] = {}
        for a in db.scalars(select(CallAnalysis).where(CallAnalysis.call_id.in_([x.id for x in calls] or [-1]))
                            .order_by(CallAnalysis.id)):
            latest[a.call_id] = a
        out["timeline"] = []
        for x in calls:
            r = latest[x.id].result if x.id in latest else {}
            out["timeline"].append({
                "id": x.id, "original_filename": x.original_filename, "imported_at": iso(x.imported_at),
                "agent_ref": x.agent_ref, "team_ref": x.team_ref, "duration_s": x.duration_s,
                "summary": r.get("summary"), "reason": (r.get("reason_for_contact") or {}).get("value"),
                "resolution_status": r.get("resolution_status"),
                "sentiment": (r.get("sentiment") or {}).get("customer")})
        out["calls"] = len(calls)
    if mask:
        out["customer_ref"] = mask_ref(out["customer_ref"])
        for t in out.get("timeline", []):
            t["summary"], t["reason"] = redact_deep(t["summary"]), redact_deep(t["reason"])
    return out


@router.get("/cases")
def list_cases(db: DB, user: Manager, status: str | None = None, repeat_only: bool = True, window: str = "last_90",
               q: str | None = None, limit: int = 200):
    since = _window(window)
    stmt = select(Case).order_by(Case.last_call_at.desc())
    if status:
        stmt = stmt.where(Case.status == status)
    if since:
        stmt = stmt.where(Case.last_call_at >= since)
    if q:
        stmt = stmt.where(Case.customer_ref.ilike(f"%{q.strip()}%"))
    rows = db.scalars(stmt).all()
    counts = cases.call_counts(db, [c.id for c in rows])
    items = [c for c in rows if not repeat_only or counts.get(c.id, 0) > 1][:min(limit, 500)]
    # Headline: of the customers who called in the window, how many had to call again about the same issue.
    in_window = [c for c in rows if counts.get(c.id, 0) >= 1]
    repeats = [c for c in in_window if counts.get(c.id, 0) > 1]
    issues = _case_issues(db, [c.id for c in items])
    mask = viewer_masked(db, user)
    return {"window": window, "cases": len(in_window), "repeat_cases": len(repeats),
            "repeat_rate": (len(repeats) / len(in_window)) if in_window else None,
            "items": [_masked_issue({**_case_dict(db, c, counts.get(c.id, 0), mask=mask), **issues.get(c.id, {})}, mask)
                      for c in items]}


def _masked_issue(row: dict[str, Any], mask: bool) -> dict[str, Any]:
    if mask and row.get("issue"):
        row["issue"] = redact(row["issue"])
    return row


def _case_issues(db: Session, case_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Why the customer first called, and how the latest call ended, from each call's AI summary."""
    if not case_ids:
        return {}
    calls = db.execute(select(Call.case_id, Call.id).where(Call.case_id.in_(case_ids))
                       .order_by(Call.imported_at)).all()
    results: dict[int, dict] = {}
    for a in db.scalars(select(CallAnalysis).where(CallAnalysis.call_id.in_([cid for _, cid in calls]))
                        .order_by(CallAnalysis.id)):
        results[a.call_id] = a.result or {}
    out: dict[int, dict[str, Any]] = {}
    for case_id, cid in calls:
        r = results.get(cid, {})
        o = out.setdefault(case_id, {"issue": None, "latest_resolution": None})
        if o["issue"] is None:
            o["issue"] = (r.get("reason_for_contact") or {}).get("value")
        o["latest_resolution"] = r.get("resolution_status") or o["latest_resolution"]
    return out


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: DB, user: Manager):
    c = db.get(Case, case_id)
    if not c:
        raise HTTPException(404, "Case not found")
    return _case_dict(db, c, full=True, mask=viewer_masked(db, user))


@router.patch("/cases/{case_id}")
def update_case(case_id: int, body: CasePatch, db: DB, user: Manager, request: Request):
    c = db.get(Case, case_id)
    if not c:
        raise HTTPException(404, "Case not found")
    if "title" in body.model_fields_set:
        c.title = (body.title or "").strip() or None
    if body.status == "closed" and c.status != "closed":
        cases.close(c, user.username)
    elif body.status == "open":
        c.status, c.closed_at, c.closed_by = "open", None, None
    auth.record(db, request, "case_changed", target=f"case:{c.id}", status=c.status)
    db.commit()
    return _case_dict(db, c, full=True, mask=viewer_masked(db, user))


@router.post("/calls/{call_id}/case")
def link_call(call_id: int, body: CaseLink, db: DB, user: Manager, request: Request):
    call, other = db.get(Call, call_id), db.get(Call, body.other_call_id)
    if not call or not other:
        raise HTTPException(404, "Call not found")
    if call.id == other.id:
        raise HTTPException(422, "Choose a different call to link to.")
    case = cases.link(db, call, other)
    auth.record(db, request, "call_linked", target=f"call:{call.id}", case=case.id, other=other.id)
    db.commit()
    return cases.summary(db, call)


@router.delete("/calls/{call_id}/case")
def unlink_call(call_id: int, db: DB, user: Manager, request: Request):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(404, "Call not found")
    old = call.case_id
    call.case_id = None
    auth.record(db, request, "call_unlinked", target=f"call:{call.id}", case=old)
    db.commit()
    return None


@router.patch("/calls/{call_id}/customer")
def set_customer(call_id: int, body: CustomerPatch, db: DB, user: Manager, request: Request):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(404, "Call not found")
    call.customer_ref = (body.customer_ref or "").strip()[:200] or None
    cases.attach(db, call)
    auth.record(db, request, "call_customer_set", target=f"call:{call.id}", customer=call.customer_ref)
    db.commit()
    return cases.summary(db, call)


# --- the agent's own feedback inbox ----------------------------------------------------------------

@router.get("/my/feedback")
def my_feedback(db: DB, user: AnyUser, limit: int = 30):
    """For an agent: recent evaluations of their calls, whether they've acknowledged each, and open disputes."""
    agent = user.agent_name if auth.is_agent(user) else None
    if not agent:
        return {"evaluations": [], "unacknowledged": 0}
    rows = db.execute(select(CallEvaluation, Call).join(Call, Call.id == CallEvaluation.call_id)
                      .where(Call.agent_ref == agent, CallEvaluation.transcript_job_id == Call.current_job_id)
                      .order_by(CallEvaluation.id.desc()).limit(min(limit, 100))).all()
    acked = set(db.scalars(select(EvaluationAck.evaluation_id).where(EvaluationAck.user_id == user.id)))
    out = []
    for ev, call in rows:
        sc = scorecards.score(ev.items)
        out.append({"evaluation_id": ev.id, "call_id": call.id, "original_filename": call.original_filename,
                    "imported_at": iso(call.imported_at), "score": sc.get("pct"), "acknowledged": ev.id in acked})
    return {"evaluations": out, "unacknowledged": sum(1 for e in out if not e["acknowledged"])}


def counts_for_nav(db: Session, user) -> dict[str, int]:
    """Small numbers for the sidebar: what is waiting on this person."""
    if auth.is_agent(user):
        agent = user.agent_name or ""
        sessions = db.scalar(select(func.count(CoachingSession.id)).where(
            CoachingSession.agent_ref == agent, CoachingSession.status == "completed",
            CoachingSession.agent_ack_at.is_(None))) or 0
        return {"sessions": sessions, "feedback": my_feedback(db, user)["unacknowledged"] if agent else 0}
    return {"disputes": db.scalar(select(func.count(QADispute.id)).where(QADispute.status == "open")) or 0}


@router.get("/nav-counts")
def nav_counts(db: DB, user: AnyUser):
    return counts_for_nav(db, user)
