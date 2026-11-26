"""Segment-level reporting: criterion × agent and intent × outcome.

Blended averages hide risk. These two tables show where the misses cluster, from stored
evaluations and analyses. All numbers are computed in code.
"""
from __future__ import annotations

from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel import auth, scorecards
from callintel.auth import Manager
from callintel.db import get_db
from callintel.insights import WINDOWS, window_bounds
from callintel.models import Call, CallAnalysis, CallEvaluation, ScorecardCriterion, ScorecardVersion

router = APIRouter(prefix="/api/reports")
DB = Annotated[Session, Depends(get_db)]


def _window(window: str):
    key = window if window in WINDOWS else "last_90"
    start, end, label = window_bounds(key)
    return key, start, end, {"key": key, "label": label}


def _calls(db: Session, user, start, end) -> list[Call]:
    stmt = select(Call).where(Call.imported_at <= end)
    if start is not None:
        stmt = stmt.where(Call.imported_at >= start)
    return list(db.scalars(auth.scope_calls(stmt, user)))


@router.get("/criteria")
def criterion_matrix(db: DB, user: Manager, window: str = "last_90"):
    key, start, end, win = _window(window)
    calls = _calls(db, user, start, end)
    by_job = {c.current_job_id: c for c in calls if c.current_job_id}
    agents = sorted({c.agent_ref for c in calls if c.agent_ref}, key=str.lower)
    latest: dict[tuple[int, int], CallEvaluation] = {}
    if by_job:
        for ev, sid in db.execute(select(CallEvaluation, ScorecardVersion.scorecard_id).join(ScorecardVersion)
                                  .where(CallEvaluation.transcript_job_id.in_(by_job))
                                  .order_by(CallEvaluation.id)):
            latest[(ev.transcript_job_id, sid)] = ev
    crit_ids = {it.criterion_id for ev in latest.values() for it in ev.items}
    crits = {c.id: c for c in db.scalars(select(ScorecardCriterion).where(ScorecardCriterion.id.in_(crit_ids)))} \
        if crit_ids else {}
    names = {v.id: (v.scorecard_id, v.name) for v in db.scalars(select(ScorecardVersion))} if latest else {}

    cells: dict[tuple[int, str], dict[str, Counter]] = {}
    labels: dict[tuple[int, str], str] = {}
    for (jid, sid), ev in latest.items():
        agent = by_job[jid].agent_ref
        if not agent:
            continue
        for it in ev.items:
            c = crits.get(it.criterion_id)
            if not c:
                continue
            status = scorecards.effective(it)[0]
            cell = cells.setdefault((sid, c.key), {})
            labels[(sid, c.key)] = c.name
            cell.setdefault(agent, Counter())[status] += 1

    rows = []
    for sid, ckey in sorted(cells, key=lambda k: (names.get(k[0], (0, ""))[1], k[1])):
        per = {}
        for agent, counts in cells[(sid, ckey)].items():
            judged = counts["pass"] + counts["partial"] + counts["fail"]
            per[agent] = {"judged": judged,
                          "pass_pct": round(100 * counts["pass"] / judged, 1) if judged else None,
                          "missed_pct": round(100 * (counts["fail"] + counts["partial"]) / judged, 1)
                          if judged else None}
        rows.append({"scorecard": names.get(sid, (0, "?"))[1], "key": ckey, "name": labels[(sid, ckey)],
                     "agents": per})
    return {"window": win, "agents": agents, "criteria": rows}


@router.get("/intents")
def intent_outcomes(db: DB, user: Manager, window: str = "last_90"):
    key, start, end, win = _window(window)
    calls = _calls(db, user, start, end)
    by_job = {c.current_job_id: c for c in calls if c.current_job_id}
    latest: dict[int, CallAnalysis] = {}
    if by_job:
        for a in db.scalars(select(CallAnalysis).where(CallAnalysis.transcript_job_id.in_(by_job))
                            .order_by(CallAnalysis.id)):
            latest[a.transcript_job_id] = a
    table: dict[str, Counter] = {}
    for a in latest.values():
        r = a.result or {}
        intent = ((r.get("customer_intent") or {}).get("value") or "Not stated").strip()[:80]
        outcome = r.get("resolution_status") or "unknown"
        table.setdefault(intent, Counter())[outcome] += 1
    rows = [{"intent": intent, "total": sum(c.values()), "outcomes": dict(c)}
            for intent, c in sorted(table.items(), key=lambda kv: -sum(kv[1].values()))]
    return {"window": win, "rows": rows}


@router.get("/overview")
def overview(db: DB, user: Manager, window: str = "last_90"):
    """One request for the Reports page."""
    return {"criteria": criterion_matrix(db, user, window), "intents": intent_outcomes(db, user, window)}
