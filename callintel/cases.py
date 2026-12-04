"""Cases: one customer's issue across several calls.

A call with a customer reference (account or phone number, given at import or set by hand) joins that
customer's open case if their last call was within the repeat window; otherwise it starts a new case.
Customers are never inferred from what was said on the call.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from callintel.models import Call, Case, utcnow
from callintel.settings import get_policies


def attach(db: Session, call: Call) -> Case | None:
    """Put the call in its customer's current case (or a new one). No customer reference, no case."""
    ref = (call.customer_ref or "").strip()
    if not ref:
        call.case_id = None
        return None
    window = timedelta(days=get_policies(db).cases.repeat_window_days)
    case = db.scalars(select(Case).where(Case.customer_ref == ref, Case.status == "open")
                      .order_by(Case.last_call_at.desc())).first()
    if case and case.last_call_at and call.imported_at - case.last_call_at > window:
        case = None
    if case is None:
        case = Case(customer_ref=ref, status="open", created_at=call.imported_at, last_call_at=call.imported_at)
        db.add(case)
        db.flush()
    call.case_id = case.id
    if not case.last_call_at or call.imported_at > case.last_call_at:
        case.last_call_at = call.imported_at
    db.flush()
    return case


def link(db: Session, call: Call, other: Call) -> Case:
    """Manually put `call` in the same case as `other` (creating one for `other` if needed)."""
    case = db.get(Case, other.case_id) if other.case_id else None
    if case is None:
        case = Case(customer_ref=other.customer_ref or call.customer_ref, status="open",
                    created_at=min(call.imported_at, other.imported_at),
                    last_call_at=max(call.imported_at, other.imported_at))
        db.add(case)
        db.flush()
        other.case_id = case.id
    call.case_id = case.id
    case.last_call_at = max(case.last_call_at or call.imported_at, call.imported_at)
    db.flush()
    return case


def close(case: Case, username: str | None) -> None:
    case.status, case.closed_at, case.closed_by = "closed", utcnow(), username


def call_counts(db: Session, case_ids: list[int]) -> dict[int, int]:
    if not case_ids:
        return {}
    rows = db.execute(select(Call.case_id, func.count(Call.id)).where(Call.case_id.in_(case_ids))
                      .group_by(Call.case_id)).all()
    return {cid: n for cid, n in rows}


def summary(db: Session, call: Call) -> dict[str, Any] | None:
    """The case a call belongs to, with its other calls in order, for the call page."""
    if not call.case_id:
        return None
    case = db.get(Case, call.case_id)
    if not case:
        return None
    calls = db.scalars(select(Call).where(Call.case_id == case.id).order_by(Call.imported_at)).all()
    return {"id": case.id, "customer_ref": case.customer_ref, "status": case.status, "title": case.title,
            "calls": [{"id": c.id, "imported_at": c.imported_at.isoformat(timespec="seconds") + "Z",
                       "agent_ref": c.agent_ref, "current": c.id == call.id} for c in calls]}
