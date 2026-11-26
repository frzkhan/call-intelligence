"""Agent and team performance, computed in code from stored evaluations (never by the LLM).

Agents and teams are the names recorded on each call (`agent_ref`, `team_ref`): set at import, by a folder
source, or by hand. Scores use each call's newest evaluation per scorecard on its current transcript,
with reviewer overrides applied. Scorecards are never blended: every number is per scorecard.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel import models as m
from callintel import rules, scorecards
from callintel.insights import WINDOWS, window_bounds
from callintel.models import (
    Call,
    CallAnalysis,
    CallEvaluation,
    CallFlag,
    CoachingTask,
    Scorecard,
    ScorecardCriterion,
    ScorecardVersion,
)

FEW_CALLS = 5  # below this many scored calls, numbers are shown but marked as an early read


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


@dataclass
class CallScores:
    """One call's newest result per scorecard."""
    pct: dict[int, float | None] = field(default_factory=dict)                  # scorecard -> score %
    items: dict[int, list[tuple[str, str, str]]] = field(default_factory=dict)  # scorecard -> (key, name, status)


def _calls(db: Session, start: datetime | None, end: datetime) -> list[Call]:
    stmt = select(Call).where(Call.imported_at <= end)
    if start is not None:
        stmt = stmt.where(Call.imported_at >= start)
    return list(db.scalars(stmt.order_by(Call.imported_at.desc(), Call.id.desc())))


def _scores(db: Session, calls: list[Call]) -> dict[int, CallScores]:
    by_job = {c.current_job_id: c.id for c in calls if c.current_job_id}
    out: dict[int, CallScores] = {}
    if not by_job:
        return out
    latest: dict[tuple[int, int], CallEvaluation] = {}
    for ev, sid in db.execute(select(CallEvaluation, ScorecardVersion.scorecard_id).join(ScorecardVersion)
                              .where(CallEvaluation.transcript_job_id.in_(by_job)).order_by(CallEvaluation.id)):
        latest[(ev.transcript_job_id, sid)] = ev
    crit_ids = {it.criterion_id for ev in latest.values() for it in ev.items}
    crits = {c.id: c for c in db.scalars(select(ScorecardCriterion).where(ScorecardCriterion.id.in_(crit_ids)))} \
        if crit_ids else {}
    for (jid, sid), ev in latest.items():
        cs = out.setdefault(by_job[jid], CallScores())
        cs.pct[sid] = scorecards.score(ev.items)["pct"]
        cs.items[sid] = [(crits[it.criterion_id].key, crits[it.criterion_id].name, scorecards.effective(it)[0])
                         for it in ev.items if it.criterion_id in crits]
    return out


def _scorecard_info(db: Session, sids: set[int], counts: Counter) -> list[dict[str, Any]]:
    if not sids:
        return []
    rows = db.execute(select(Scorecard.id, Scorecard.name, Scorecard.enabled, Scorecard.archived)
                      .where(Scorecard.id.in_(sids))).all()
    info = [{"id": i, "name": n, "auto": bool(en and not ar), "calls": counts[i]} for i, n, en, ar in rows]
    # The scorecard used on new calls (and most often) first: it's the headline number.
    return sorted(info, key=lambda x: (not x["auto"], -x["calls"], x["name"]))


def _avg(vals: list[float]) -> dict[str, Any]:
    return {"avg_pct": round(sum(vals) / len(vals), 1) if vals else None, "calls": len(vals)}


def _avg_by_scorecard(calls: list[Call], scores: dict[int, CallScores]) -> dict[int, dict[str, Any]]:
    vals: dict[int, list[float]] = {}
    for c in calls:
        for sid, p in scores.get(c.id, CallScores()).pct.items():
            if p is not None:
                vals.setdefault(sid, []).append(p)
    return {sid: _avg(v) for sid, v in vals.items()}


def _criteria(calls: list[Call], scores: dict[int, CallScores]) -> dict[tuple[int, str], dict[str, Any]]:
    """(scorecard, criterion key) -> name and status counts."""
    out: dict[tuple[int, str], dict[str, Any]] = {}
    for c in calls:
        for sid, items in scores.get(c.id, CallScores()).items.items():
            for key, name, status in items:
                r = out.setdefault((sid, key), {"name": name, "counts": dict.fromkeys(m.QA_STATUSES, 0)})
                r["counts"][status] += 1
    for r in out.values():
        k = r["counts"]
        r["judged"] = k["pass"] + k["partial"] + k["fail"]
        r["pass_pct"] = round(100 * k["pass"] / r["judged"], 1) if r["judged"] else None
        r["missed_pct"] = round(100 * (k["fail"] + k["partial"]) / r["judged"], 1) if r["judged"] else None
    return out


def _team_of(calls: list[Call]) -> str | None:
    teams = Counter(c.team_ref for c in calls if c.team_ref)
    return teams.most_common(1)[0][0] if teams else None


def _weakest(crit: dict[tuple[int, str], dict[str, Any]], sid: int | None) -> dict[str, Any] | None:
    """The criterion most often missed (fail or partial) on the headline scorecard, if any was missed."""
    rows = [r for (s, _), r in crit.items() if s == sid and r["judged"] and r["missed_pct"]]
    if not rows:
        return None
    w = max(rows, key=lambda r: (r["missed_pct"], r["judged"]))
    return {"name": w["name"], "missed_pct": w["missed_pct"], "judged": w["judged"]}


def window_info(window: str) -> tuple[datetime | None, datetime, dict[str, Any]]:
    start, end, label = window_bounds(window)
    return start, end, {"key": window, "label": label, "from": iso(start), "to": iso(end), "basis": "import date"}


def overview(db: Session, window: str = "last_90") -> dict[str, Any]:
    start, end, win = window_info(window)
    calls = _calls(db, start, end)
    scores = _scores(db, calls)
    used = Counter(sid for cs in scores.values() for sid, p in cs.pct.items() if p is not None)
    cards = _scorecard_info(db, set(used), used)
    head = cards[0]["id"] if cards else None

    groups: dict[str, list[Call]] = {}
    for c in calls:
        groups.setdefault(c.agent_ref or "", []).append(c)
    teams: dict[str, list[Call]] = {}
    for c in calls:
        if c.team_ref:
            teams.setdefault(c.team_ref, []).append(c)
    everyone = _avg_by_scorecard(calls, scores)

    agents = []
    for name, mine in groups.items():
        if not name:
            continue
        team = _team_of(mine)
        avg = _avg_by_scorecard(mine, scores)
        agents.append({
            "agent": name, "team": team, "calls": len(mine),
            "talk_s": round(sum(c.duration_s or 0 for c in mine)),
            "scores": {sid: avg.get(sid) for sid in avg},
            "team_scores": _avg_by_scorecard(teams.get(team, []), scores) if team else everyone,
            "weakest": _weakest(_criteria(mine, scores), head),
            "last_call_at": iso(max(c.imported_at for c in mine)),
        })
    # Alphabetical, not a ranking: call mix and volume differ between agents.
    agents.sort(key=lambda a: a["agent"].lower())
    no_agent = groups.get("", [])
    return {
        "window": win, "scorecards": cards, "agents": agents, "everyone": everyone, "few_calls": FEW_CALLS,
        "teams": sorted(({"team": t, "agents": len({c.agent_ref for c in tc if c.agent_ref}), "calls": len(tc),
                          "scores": _avg_by_scorecard(tc, scores)} for t, tc in teams.items()),
                        key=lambda t: t["team"].lower()),
        "no_agent": {"calls": len(no_agent), "scored": sum(1 for c in no_agent if scores.get(c.id))},
        "total_calls": len(calls),
    }


def _week(dt: datetime) -> datetime:
    d = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return d - timedelta(days=d.weekday())


def _trend(calls: list[Call], scores: dict[int, CallScores], sid: int) -> list[dict[str, Any]]:
    weeks: dict[datetime, list[float]] = {}
    for c in calls:
        p = scores.get(c.id, CallScores()).pct.get(sid)
        if p is not None:
            weeks.setdefault(_week(c.imported_at), []).append(p)
    return [{"week": iso(w), **_avg(v)} for w, v in sorted(weeks.items())]


def detail(db: Session, agent: str, window: str = "last_90") -> dict[str, Any] | None:
    if not db.scalar(select(Call.id).where(Call.agent_ref == agent).limit(1)):
        return None
    start, end, win = window_info(window)
    calls = _calls(db, start, end)
    mine = [c for c in calls if c.agent_ref == agent]
    team = _team_of(mine) or _team_of([c for c in db.scalars(select(Call).where(Call.agent_ref == agent))])
    peers = [c for c in calls if c.team_ref == team] if team else calls
    scores = _scores(db, calls)

    used = Counter(sid for c in mine for sid, p in scores.get(c.id, CallScores()).pct.items() if p is not None)
    cards = _scorecard_info(db, set(used), used)
    my_avg, peer_avg, all_avg = (_avg_by_scorecard(x, scores) for x in (mine, peers, calls))
    my_crit, peer_crit = _criteria(mine, scores), _criteria(peers, scores)

    by_card = []
    for sc in cards:
        sid = sc["id"]
        crit = [{"key": key, "name": r["name"], "counts": r["counts"], "judged": r["judged"],
                 "pass_pct": r["pass_pct"], "missed_pct": r["missed_pct"],
                 "peer_pass_pct": peer_crit.get((sid, key), {}).get("pass_pct"),
                 "peer_judged": peer_crit.get((sid, key), {}).get("judged", 0)}
                for (s, key), r in my_crit.items() if s == sid]
        # Weakest first: what to coach on.
        crit.sort(key=lambda r: (r["pass_pct"] is None, r["pass_pct"] if r["pass_pct"] is not None else 0,
                                 -r["judged"]))
        by_card.append({**sc, "agent": my_avg.get(sid), "peers": peer_avg.get(sid), "everyone": all_avg.get(sid),
                        "trend": _trend(mine, scores, sid), "peer_trend": _trend(peers, scores, sid),
                        "criteria": crit})

    analyses: dict[int, CallAnalysis] = {}
    jobs = [c.current_job_id for c in mine if c.current_job_id]
    if jobs:
        for a in db.scalars(select(CallAnalysis).where(CallAnalysis.transcript_job_id.in_(jobs))
                            .order_by(CallAnalysis.id)):
            analyses[a.transcript_job_id] = a
    names = {sc["id"]: sc["name"] for sc in cards}
    recent = []
    for c in mine[:100]:
        res = (analyses.get(c.current_job_id).result or {}) if c.current_job_id in analyses else {}
        recent.append({
            "id": c.id, "filename": c.original_filename, "imported_at": iso(c.imported_at), "duration_s": c.duration_s,
            "intent": (res.get("customer_intent") or {}).get("value"), "resolution_status": res.get("resolution_status"),
            "scores": [{"scorecard_id": sid, "name": names.get(sid, "?"), "pct": p}
                       for sid, p in sorted(scores.get(c.id, CallScores()).pct.items())],
        })
    durations = [c.duration_s for c in mine if c.duration_s]
    coaching = [{"id": t.id, "criterion_key": t.criterion_key, "criterion_name": t.criterion_name,
                 "note": t.note, "call_id": t.call_id, "created_at": iso(t.created_at)}
                for t in db.scalars(select(CoachingTask).where(CoachingTask.agent_ref == agent,
                                                               CoachingTask.status == "open")
                                    .order_by(CoachingTask.id.desc()).limit(50))]
    flag_counts: Counter[str] = Counter()
    if mine:
        for f in db.scalars(select(CallFlag).where(CallFlag.call_id.in_([c.id for c in mine]),
                                                   CallFlag.review_status == "open")):
            flag_counts[f.type] += 1
    flags = [{"type": k, "label": rules.FLAG_LABELS.get(k, k), "count": n}
             for k, n in flag_counts.most_common(8)]
    return {
        "agent": agent, "team": team, "window": win, "few_calls": FEW_CALLS,
        "compare_label": f"Team {team}" if team else "All agents",
        "calls": len(mine), "scored_calls": sum(1 for c in mine if scores.get(c.id)),
        "talk_s": round(sum(durations)), "avg_call_s": round(sum(durations) / len(durations)) if durations else None,
        "resolution": dict(Counter(r["resolution_status"] for r in recent if r["resolution_status"])),
        "scorecards": by_card, "recent": recent, "coaching": coaching, "flags": flags,
    }


def names(db: Session) -> dict[str, list[str]]:
    """Agent and team names already in use, for suggestions when assigning."""
    agents = db.scalars(select(Call.agent_ref).where(Call.agent_ref.is_not(None)).distinct()).all()
    teams = db.scalars(select(Call.team_ref).where(Call.team_ref.is_not(None)).distinct()).all()
    return {"agents": sorted(agents, key=str.lower), "teams": sorted(teams, key=str.lower)}


__all__ = ["WINDOWS", "detail", "names", "overview"]
