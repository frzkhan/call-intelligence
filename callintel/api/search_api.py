"""Full-text search across transcripts, plus call metadata.

Transcripts from this app are usually written in Urdu script even when the caller speaks English
loanwords ("internet" is stored as انٹرنیٹ). So search is literal: it matches the words that were
actually transcribed. To soften that:
- multi-word queries try AND first, then OR;
- the FTS index is the fast path, with a normalised scan as a fallback (Urdu/Arabic spelling variants:
  ی/ي, ک/ك, ہ/ه, diacritics, and a stale/empty index);
- file names, external call IDs and agent names are matched too;
- `expand=true` asks the local model for Urdu equivalents of the query when nothing matched
  (offline; only when analysis is enabled).
"""
from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import bindparam, func, or_, select, text
from sqlalchemy.orm import Session

from callintel import auth
from callintel.auth import AnyUser
from callintel.db import get_db
from callintel.insight_runner import make_llm
from callintel.models import Call, TranscriptSegment
from callintel.redact import masked_for, redact
from callintel.settings import get_policies
from callintel.textnorm import FOLD as _FOLD  # noqa: F401  (re-exported for callers)
from callintel.textnorm import normalize

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]

_WORD = re.compile(r"[^\w\u0600-\u06FF]+")
SCAN_LIMIT = 50_000  # segments; local installs, so a bounded full scan is acceptable




def _fts_query(q: str, op: str) -> str:
    """Quote each word so user punctuation can't break the MATCH expression."""
    words = [w for w in _WORD.split(q) if len(w) >= 2][:8]
    return f" {op} ".join(f'"{w}"' for w in words)


def _visible_ids(db: Session, user) -> list[int]:
    return list(db.scalars(auth.scope_calls(select(Call.id), user)))


def _row(seg: TranscriptSegment, call: Call, snippet: str | None = None) -> dict[str, Any]:
    return {"kind": "line", "call_id": seg.call_id, "idx": seg.idx, "start": seg.start, "end": seg.end,
            "text": seg.text, "snippet": snippet if snippet is not None else seg.text[:200],
            "filename": call.original_filename, "agent_ref": call.agent_ref,
            "imported_at": call.imported_at.isoformat(timespec="seconds") + "Z"}


def _call_row(c: Call) -> dict[str, Any]:
    return {"kind": "call", "call_id": c.id, "idx": None, "start": None, "end": None, "text": None,
            "snippet": None, "filename": c.original_filename, "agent_ref": c.agent_ref,
            "imported_at": c.imported_at.isoformat(timespec="seconds") + "Z"}


def _fts(db: Session, q: str, ids: list[int], limit: int, op: str = "AND") -> list[dict] | None:
    expr = _fts_query(q, op)
    if not expr:
        return None
    sql = text(
        "SELECT s.call_id, s.idx, s.start, s.end, s.text, "
        "snippet(segment_fts, 0, '\u0002', '\u0003', '…', 16) AS snip "
        "FROM segment_fts f JOIN transcript_segments s ON s.id = f.rowid "
        "JOIN calls c ON c.id = s.call_id AND c.current_job_id = s.job_id "
        "WHERE segment_fts MATCH :expr AND s.call_id IN :ids "
        "ORDER BY rank LIMIT :limit").bindparams(bindparam("ids", expanding=True))
    try:
        rows = db.execute(sql, {"expr": expr, "ids": ids, "limit": limit}).all()
    except Exception:  # noqa: BLE001 - FTS5 missing, stale, or the expression was rejected
        return None
    calls = {c.id: c for c in db.scalars(select(Call).where(Call.id.in_({r.call_id for r in rows})))}
    out = []
    for r in rows:
        c = calls.get(r.call_id)
        if not c:
            continue
        out.append({"kind": "line", "call_id": r.call_id, "idx": r.idx, "start": r.start, "end": r.end,
                    "text": r.text, "snippet": (r.snip or "").replace("\u0002", "").replace("\u0003", ""),
                    "filename": c.original_filename, "agent_ref": c.agent_ref,
                    "imported_at": c.imported_at.isoformat(timespec="seconds") + "Z"})
    return out


def _scan(db: Session, q: str, ids: list[int], limit: int) -> list[dict]:
    """Normalised substring scan. Handles spelling variants and an empty/stale FTS index."""
    needle = normalize(q)
    if not needle:
        return []
    rows = db.execute(
        select(TranscriptSegment, Call)
        .join(Call, Call.id == TranscriptSegment.call_id)
        .where(TranscriptSegment.call_id.in_(ids), Call.current_job_id == TranscriptSegment.job_id)
        .order_by(TranscriptSegment.start.desc()).limit(SCAN_LIMIT)).all()
    out = []
    for seg, call in rows:
        if needle in normalize(seg.text):
            out.append(_row(seg, call))
            if len(out) >= limit:
                break
    return out


def _call_matches(db: Session, q: str, ids: list[int], limit: int) -> list[dict]:
    like = f"%{q}%"
    rows = db.scalars(select(Call).where(
        Call.id.in_(ids),
        or_(Call.original_filename.ilike(like), Call.external_call_id.ilike(like), Call.agent_ref.ilike(like)),
    ).order_by(Call.imported_at.desc()).limit(limit)).all()
    return [_call_row(c) for c in rows]


def _expand_terms(db: Session, q: str) -> list[str]:
    """Ask the local model for Urdu words that would appear in a call about this query."""
    llm, _settings = make_llm(db)
    if llm is None:
        return []
    schema = {"type": "object", "properties": {"terms": {"type": "array", "items": {"type": "string"}}},
              "required": ["terms"]}
    try:
        obj = llm([
            {"role": "system", "content":
                "You help search customer-call transcripts that are written in Urdu script, often with "
                "English loanwords spelled in Urdu. Given a search phrase, return up to 6 short Urdu "
                "words or phrases that would appear in such a call. JSON only."},
            {"role": "user", "content": q},
        ], schema)
    except Exception:  # noqa: BLE001 - expansion is a bonus; a failed model must not fail the search
        return []
    terms = obj.get("terms") if isinstance(obj, dict) else None
    return [str(t).strip()[:40] for t in (terms or []) if isinstance(t, str) and t.strip()][:6]


def _search_terms(db: Session, terms: list[str], ids: list[int], limit: int) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[int, int | None]] = set()
    for term in terms:
        hits = _fts(db, term, ids, limit, "OR") or []
        if not hits:
            hits = _scan(db, term, ids, limit)
        for hit in hits:
            key = (hit["call_id"], hit["idx"])
            if key not in seen:
                seen.add(key)
                out.append(hit)
        if len(out) >= limit:
            break
    return out[:limit]


def _indexed(db: Session, ids: list[int]) -> dict[str, int]:
    lines = 0
    if ids:
        lines = db.scalar(select(func.count()).select_from(TranscriptSegment)
                          .join(Call, Call.id == TranscriptSegment.call_id)
                          .where(Call.id.in_(ids), Call.current_job_id == TranscriptSegment.job_id)) or 0
    return {"calls": len(ids), "lines": int(lines)}


@router.get("/search")
def search(q: str, db: DB, user: AnyUser, limit: int = 50, expand: bool = False):
    q = q.strip()
    ids = _visible_ids(db, user)
    limit = max(1, min(limit, 200))
    if len(q) < 2:
        return {"query": q, "total": 0, "items": [], "expanded": [], "indexed": _indexed(db, ids)}

    items = _fts(db, q, ids, limit, "AND") or []
    if not items:
        items = _fts(db, q, ids, limit, "OR") or []
    if not items:
        items = _scan(db, q, ids, limit)

    calls = _call_matches(db, q, ids, min(limit, 20))
    items = items[:limit] + calls
    expanded: list[str] = []
    if expand and not items:
        expanded = _expand_terms(db, q)
        if expanded:
            items = _search_terms(db, expanded, ids, limit) + calls
    if masked_for(user.role, get_policies(db).privacy.mask_for):
        for it in items:
            it["text"] = redact(it["text"]) if it.get("text") else it.get("text")
            it["snippet"] = redact(it["snippet"]) if it.get("snippet") else it.get("snippet")
    return {"query": q, "total": len(items), "items": items, "expanded": expanded,
            "indexed": _indexed(db, ids)}
