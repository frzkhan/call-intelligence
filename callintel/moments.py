"""Moments: manager-defined phrases spotted in every call ("mentions a competitor", "recording disclosure").

Deterministic, like risk flags: the same transcript always gives the same answer, no model is involved,
and every hit points at the transcript lines it came from. Urdu/Arabic spelling variants are folded the
same way search folds them, so "منیجر" and "مينيجر" match each other.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from callintel.models import Call, CallMoment, Moment, Speaker, TranscriptSegment
from callintel.textnorm import normalize


def clean_phrases(phrases: Iterable[str]) -> list[str]:
    out, seen = [], set()
    for p in phrases:
        p = " ".join(str(p).split())[:200]
        if p and normalize(p) not in seen:
            seen.add(normalize(p))
            out.append(p)
    return out[:100]


def match(moment: Moment, lines: list[tuple[int, str, str]]) -> list[int]:
    """Line indexes (0-based) where the moment occurs. lines: (idx, role, text)."""
    terms = [normalize(p) for p in moment.phrases or [] if p.strip()]
    if not terms:
        return []
    return [idx for idx, role, text in lines
            if (moment.speaker == "any" or role == moment.speaker)
            and any(t in normalize(text) for t in terms)]


def _lines(db: Session, call: Call) -> list[tuple[int, str, str]]:
    if not call.current_job_id:
        return []
    roles = {s.id: s.role for s in db.scalars(select(Speaker).where(Speaker.job_id == call.current_job_id))}
    segs = db.scalars(select(TranscriptSegment).where(TranscriptSegment.job_id == call.current_job_id)
                      .order_by(TranscriptSegment.idx))
    return [(s.idx, roles.get(s.speaker_id, "unknown"), s.text) for s in segs]


def refresh_call(db: Session, call: Call, moments: list[Moment] | None = None) -> int:
    """Recompute every enabled moment for one call. Returns how many matched."""
    moments = moments if moments is not None else list(db.scalars(select(Moment).where(Moment.enabled.is_(True))))
    ids = [m.id for m in moments]
    if ids:
        db.execute(delete(CallMoment).where(CallMoment.call_id == call.id, CallMoment.moment_id.in_(ids)))
    lines = _lines(db, call)
    found = 0
    for mo in moments:
        hits = match(mo, lines)
        if hits:
            db.add(CallMoment(moment_id=mo.id, call_id=call.id, evidence=hits[:12], hits=len(hits)))
            found += 1
    db.flush()
    return found


def backfill(db: Session, moment: Moment) -> int:
    """Apply one moment to every call with a transcript (after it is created or edited)."""
    db.execute(delete(CallMoment).where(CallMoment.moment_id == moment.id))
    if not moment.enabled:
        db.flush()
        return 0
    n = 0
    for call in db.scalars(select(Call).where(Call.current_job_id.is_not(None))):
        hits = match(moment, _lines(db, call))
        if hits:
            db.add(CallMoment(moment_id=moment.id, call_id=call.id, evidence=hits[:12], hits=len(hits)))
            n += 1
    db.flush()
    return n


def for_call(db: Session, call_id: int) -> list[dict[str, Any]]:
    rows = db.execute(select(CallMoment, Moment).join(Moment, Moment.id == CallMoment.moment_id)
                      .where(CallMoment.call_id == call_id).order_by(Moment.name)).all()
    return [{"id": mo.id, "name": mo.name, "evidence": cm.evidence or [], "hits": cm.hits} for cm, mo in rows]


DEFAULTS = [
    {"name": "Competitor mentioned", "speaker": "customer",
     "description": "The customer brings up another provider or a better offer elsewhere.",
     "phrases": ["other network", "another network", "other company", "competitor", "better offer", "doosri company"]},
    {"name": "Refund or credit discussed", "speaker": "any",
     "description": "Money back, credit or a refund comes up on the call.",
     "phrases": ["refund", "credit", "money back", "paise wapas", "واپس"]},
    {"name": "Technician visit", "speaker": "agent",
     "description": "The agent books or mentions a technician visit.",
     "phrases": ["technician", "visit", "engineer"]},
]
