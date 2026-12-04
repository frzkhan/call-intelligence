"""One aggregation for the manager's overview page.

Everything is computed in code from stored calls, evaluations and analyses: no LLM calls and no
extra work at read time beyond the queries the other pages already make.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from callintel import auth, jobs, scorecards
from callintel.api.serialize import iso, roles_state
from callintel.insights import WINDOWS, window_bounds
from callintel.models import Call, CallAnalysis, CallEvaluation, CallFlag, Scorecard, ScorecardVersion, Speaker


def _week(dt: datetime) -> datetime:
    d = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return d - timedelta(days=d.weekday())


def _pct(v: float | None) -> float | None:
    return round(v, 1) if v is not None else None


def summary(db: Session, user, window: str = "last_90") -> dict[str, Any]:
    key = window if window in WINDOWS else "last_90"
    start, end, label = window_bounds(key)
    stmt = select(Call).options(selectinload(Call.jobs)).where(Call.imported_at <= end)
    if start is not None:
        stmt = stmt.where(Call.imported_at >= start)
    calls = list(db.scalars(auth.scope_calls(stmt.order_by(Call.imported_at.desc(), Call.id.desc()), user)))
    jids = [c.current_job_id for c in calls if c.current_job_id]

    latest_eval: dict[tuple[int, int], CallEvaluation] = {}
    if jids:
        for ev, sid in db.execute(select(CallEvaluation, ScorecardVersion.scorecard_id).join(ScorecardVersion)
                                  .where(CallEvaluation.transcript_job_id.in_(jids))
                                  .order_by(CallEvaluation.id)):
            latest_eval[(ev.transcript_job_id, sid)] = ev
    analyses: dict[int, CallAnalysis] = {}
    if jids:
        for a in db.scalars(select(CallAnalysis).where(CallAnalysis.transcript_job_id.in_(jids))
                            .order_by(CallAnalysis.id)):
            analyses[a.transcript_job_id] = a
    speakers: dict[int, list[Speaker]] = {}
    if jids:
        for s in db.scalars(select(Speaker).where(Speaker.job_id.in_(jids)).order_by(Speaker.label)):
            speakers.setdefault(s.job_id, []).append(s)
    flags: dict[int, list[CallFlag]] = {}
    if calls:
        for f in db.scalars(select(CallFlag).where(CallFlag.call_id.in_([c.id for c in calls]),
                                                    CallFlag.review_status == "open")):
            flags.setdefault(f.call_id, []).append(f)

    sids = {sid for (_, sid) in latest_eval}
    cards: dict[int, tuple[str, bool, bool]] = {}
    if sids:
        for sc in db.scalars(select(Scorecard).where(Scorecard.id.in_(sids))):
            cards[sc.id] = (sc.name, sc.enabled and not sc.archived, sc.archived)

    # Score each call per scorecard once, then pick the headline scorecard: the automatic one used
    # on the most calls (never blend scorecards).
    per_call: dict[int, dict[int, float | None]] = defaultdict(dict)
    by_job = {c.current_job_id: c for c in calls if c.current_job_id}
    for (jid, sid), ev in latest_eval.items():
        call = by_job.get(jid)
        if call:
            per_call[call.id][sid] = scorecards.score(ev.items)["pct"]
    counts = Counter(sid for by in per_call.values() for sid, p in by.items() if p is not None)
    allowed = {sid for sid, (_, enabled, archived) in cards.items() if enabled and not archived}
    counts = Counter({sid: n for sid, n in counts.items() if sid in allowed})
    headline = max(counts, key=lambda s: counts[s]) if counts else None

    def pct_for(c: Call) -> float | None:
        return per_call.get(c.id, {}).get(headline) if headline is not None else None

    durations = [c.duration_s for c in calls if c.duration_s]
    scored = [p for p in (pct_for(c) for c in calls) if p is not None]
    analysed = [analyses[c.current_job_id].result or {} for c in calls if c.current_job_id in analyses]
    resolved = sum(1 for r in analysed if r.get("resolution_status") == "resolved")

    trend_weeks: dict[datetime, list[float]] = defaultdict(list)
    for c in calls:
        p = pct_for(c)
        if p is not None:
            trend_weeks[_week(c.imported_at)].append(p)
    trend = [{"week": iso(w), "avg_pct": round(sum(v) / len(v), 1), "calls": len(v)}
             for w, v in sorted(trend_weeks.items())]

    categories = Counter((r.get("call_category") or {}).get("value") for r in analysed)
    sentiments = Counter((r.get("sentiment") or {}).get("customer") for r in analysed)

    teams: dict[str, list[Call]] = defaultdict(list)
    for c in calls:
        if c.team_ref:
            teams[c.team_ref].append(c)
    team_rows = []
    for team, tc in teams.items():
        # Each team on the scorecard it is mostly scored with (sales and support teams use different ones).
        used = Counter(sid for c in tc for sid, p in per_call.get(c.id, {}).items() if p is not None and sid in allowed)
        sid = max(used, key=lambda s: used[s]) if used else None
        vals = [p for c in tc if sid is not None and (p := per_call.get(c.id, {}).get(sid)) is not None]
        team_rows.append({"team": team, "calls": len(tc),
                          "agents": len({c.agent_ref for c in tc if c.agent_ref}),
                          "avg_pct": _pct(sum(vals) / len(vals)) if vals else None,
                          "scorecard": cards[sid][0] if sid is not None else None})

    def needs_review(c: Call) -> bool:
        fl = flags.get(c.id, [])
        high = any(f.severity in ("high", "medium") for f in fl)
        roles = roles_state(speakers.get(c.current_job_id, [])) if c.current_job_id else "none"
        return high or (bool(c.current_job_id) and roles in ("none", "partial"))

    recent = []
    for c in calls[:8]:
        r = analyses.get(c.current_job_id).result or {} if c.current_job_id in analyses else {}
        recent.append({
            "id": c.id, "filename": c.original_filename, "imported_at": iso(c.imported_at),
            "agent_ref": c.agent_ref, "team_ref": c.team_ref,
            "category": (r.get("call_category") or {}).get("value"),
            "sentiment": (r.get("sentiment") or {}).get("customer"),
            # The headline scorecard if the call has it, otherwise the call's own (e.g. a sales call).
            "pct": _pct(pct_for(c) if pct_for(c) is not None
                        else next((p for sid, p in per_call.get(c.id, {}).items() if p is not None and sid in allowed),
                                  None)),
            "flags": len(flags.get(c.id, [])),
            "needs_review": needs_review(c),
        })

    review_calls = [c for c in calls if needs_review(c)]
    return {
        "window": {"key": key, "label": label, "from": iso(start), "to": iso(end)},
        "totals": {
            "calls": len(calls),
            "duration_s": round(sum(durations)),
            "avg_duration_s": round(sum(durations) / len(durations)) if durations else None,
            "scored": len(scored),
            "avg_pct": _pct(sum(scored) / len(scored)) if scored else None,
            "scorecard": {"id": headline, "name": cards.get(headline, ("", False, False))[0]} if headline else None,
            "analysed": len(analysed),
            "resolved_pct": round(100 * resolved / len(analysed), 1) if analysed else None,
            "to_review": len(review_calls),
            "high_flags": sum(1 for c in calls if any(f.severity == "high" for f in flags.get(c.id, []))),
            "failed": sum(1 for c in calls if jobs.call_status(c) == "failed"),
        },
        "trend": trend,
        "categories": [{"key": k or "unknown", "calls": n}
                       for k, n in sorted(categories.items(), key=lambda kv: -kv[1])],
        "sentiments": dict(sentiments),
        "teams": sorted(team_rows, key=lambda t: (-t["calls"], t["team"].lower())),
        "recent": recent,
    }
