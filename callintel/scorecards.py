"""QA scorecards: company-defined criteria and weights, immutable versions, and score maths.

Scores are always computed here from criterion-level statuses, never taken from the model:
pass = full weight, partial = half, fail = 0; not_applicable and uncertain are left out of the
total, so a criterion that didn't arise (or can't be judged) never counts as a failure.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel import models as m
from callintel.models import QA_CREDIT, Scorecard, ScorecardCriterion, ScorecardVersion

MAX_CRITERIA = 30


class ScorecardTarget(BaseModel):
    """Which calls a scorecard applies to automatically. Empty lists mean "any call"."""

    teams: list[str] = Field(default_factory=list)
    directions: list[str] = Field(default_factory=list)  # inbound | outbound

    @field_validator("teams", "directions")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        return sorted({x.strip().lower() for x in v if x.strip()})


class CriterionIn(BaseModel):
    key: str | None = None  # keep when editing so a criterion is tracked across versions
    name: str = Field(min_length=1, max_length=200)
    weight: int = Field(ge=1, le=100)
    instructions: str | None = Field(default=None, max_length=2000)
    kind: Literal["llm", "rule"] = "llm"
    # For rule criteria: {"type": "keyword_present", "terms": [...], "role": "agent"} etc.
    rule: dict[str, Any] | None = None

    @field_validator("name", "instructions")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() or None if isinstance(v, str) else v

    @model_validator(mode="after")
    def _rule_shape(self) -> CriterionIn:
        if self.kind == "rule":
            from callintel.rules import RULE_TYPES

            if not self.rule or self.rule.get("type") not in RULE_TYPES:
                raise ValueError("A rule criterion needs a rule type (keyword_present, keyword_absent, "
                                 "talk_ratio_max or monologue_max)")
        return self


class ScorecardIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool = True
    target: ScorecardTarget = Field(default_factory=ScorecardTarget)
    criteria: list[CriterionIn] = Field(min_length=1, max_length=MAX_CRITERIA)

    @model_validator(mode="after")
    def _check(self) -> ScorecardIn:
        names = [c.name.lower() for c in self.criteria if c.name]
        if len(names) != len(self.criteria):
            raise ValueError("Every criterion needs a name")
        if len(set(names)) != len(names):
            raise ValueError("Two criteria have the same name")
        return self


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] or "criterion"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    taken.add(key)
    return key


def _content(name: str, description: str | None, criteria: Iterable[CriterionIn]) -> tuple:
    return (name, description or None,
            tuple((c.name, c.weight, c.instructions, c.kind, json.dumps(c.rule or {}, sort_keys=True))
                  for c in criteria))


def _version_content(v: ScorecardVersion) -> tuple:
    return (v.name, v.description,
            tuple((c.name, c.weight, c.instructions, c.kind, json.dumps(c.rule or {}, sort_keys=True))
                  for c in v.criteria))


def _add_version(db: Session, sc: Scorecard, body: ScorecardIn, number: int,
                 previous: ScorecardVersion | None) -> ScorecardVersion:
    v = ScorecardVersion(scorecard_id=sc.id, version=number, name=body.name, description=body.description)
    db.add(v)
    db.flush()
    known = {c.key for c in previous.criteria} if previous else set()
    taken: set[str] = set()
    for i, c in enumerate(body.criteria):
        key = c.key if c.key and c.key in known and c.key not in taken else _slug(c.name, taken | known)
        taken.add(key)
        db.add(ScorecardCriterion(version_id=v.id, key=key, position=i, name=c.name, weight=c.weight,
                                  instructions=c.instructions, kind=c.kind, rule=c.rule))
    db.flush()
    db.refresh(v)
    sc.current_version_id = v.id
    return v


def create(db: Session, body: ScorecardIn) -> Scorecard:
    sc = Scorecard(name=body.name, enabled=body.enabled, target=body.target.model_dump())
    db.add(sc)
    db.flush()
    _add_version(db, sc, body, 1, None)
    return sc


def update(db: Session, sc: Scorecard, body: ScorecardIn) -> Scorecard:
    """Versions are never edited: changed content becomes a new version. Evaluations keep theirs."""
    current = db.get(ScorecardVersion, sc.current_version_id) if sc.current_version_id else None
    sc.name, sc.enabled = body.name, body.enabled
    sc.target = body.target.model_dump()
    new = _content(body.name, body.description, body.criteria)
    if current is None or _version_content(current) != new:
        last = db.scalar(select(ScorecardVersion.version).where(ScorecardVersion.scorecard_id == sc.id)
                         .order_by(ScorecardVersion.version.desc()).limit(1)) or 0
        _add_version(db, sc, body, last + 1, current)
    return sc


def applies_to(target: dict[str, Any] | None, call: m.Call | None) -> bool:
    """Does this scorecard's targeting include the call? No target or no call means "yes"."""
    if not target or call is None:
        return True
    teams = [str(t).lower() for t in target.get("teams") or []]
    directions = [str(d).lower() for d in target.get("directions") or []]
    if teams and (call.team_ref or "").lower() not in teams:
        return False
    return not (directions and (call.direction or "").lower() not in directions)


def auto_versions(db: Session, call: m.Call | None = None) -> list[int]:
    """Scorecard versions applied automatically to newly transcribed calls (optionally for one call)."""
    rows = db.execute(select(Scorecard.current_version_id, Scorecard.target).where(
        Scorecard.enabled.is_(True), Scorecard.archived.is_(False),
        Scorecard.current_version_id.is_not(None)).order_by(Scorecard.id)).all()
    return [vid for vid, target in rows if applies_to(target, call)]


# -- scoring ----------------------------------------------------------------------------------------

def effective(item: m.CriterionEvaluation) -> tuple[str, float | None]:
    """(status, points) after any reviewer override. points is None when the criterion isn't scored."""
    status = item.override_status or item.status
    if status not in QA_CREDIT:
        return status, None
    if item.override_status and item.override_score is not None:
        return status, float(item.override_score)
    return status, QA_CREDIT[status] * item.weight


def score(items: list[m.CriterionEvaluation], use_overrides: bool = True) -> dict[str, Any]:
    points = scored_weight = 0.0
    counts = dict.fromkeys(m.QA_STATUSES, 0)
    for it in items:
        if use_overrides:
            status, pts = effective(it)
        else:
            status = it.status
            pts = QA_CREDIT[status] * it.weight if status in QA_CREDIT else None
        counts[status] = counts.get(status, 0) + 1
        if pts is not None:
            points += pts
            scored_weight += it.weight
    total = sum(it.weight for it in items)
    return {
        "points": round(points, 2), "max": scored_weight, "total_weight": total,
        # None, not 0 or 100, when nothing could be judged
        "pct": round(100 * points / scored_weight, 1) if scored_weight else None,
        "coverage_pct": round(100 * scored_weight / total, 1) if total else 0.0,
        "counts": counts,
    }


# -- templates (examples from the product brief; every business sets its own) -------------------------

TEMPLATES: dict[str, dict[str, Any]] = {
    "sales": {
        "name": "Sales call",
        "description": "Inbound or outbound sales conversations.",
        "criteria": [
            {"name": "Proper greeting", "weight": 10, "instructions":
                "Agent greets the customer politely (e.g. salaam, hello, welcome) and introduces themselves or "
                "the company at the start. Asking about the problem alone is not a greeting."},
            {"name": "Understood customer requirements", "weight": 20, "instructions":
                "Agent asks questions to understand what the customer needs before recommending anything."},
            {"name": "Explained product correctly", "weight": 20, "instructions":
                "Agent explains the relevant product or offer clearly and without contradicting themselves."},
            {"name": "Handled objections", "weight": 20, "instructions":
                "When the customer pushes back on or disagrees with an offer, price or proposed solution, the agent "
                "acknowledges and addresses it. Describing a problem is not an objection. Not applicable if the "
                "customer raised no objection."},
            {"name": "Professional communication", "weight": 15, "instructions":
                "Polite, respectful and clear throughout; no rudeness, interrupting or pressure."},
            {"name": "Clear closing / next step", "weight": 15, "instructions":
                "Agent ends with a clear outcome or next step (order, follow-up, callback) and a polite close."},
        ],
    },
    "support": {
        "name": "Customer support",
        "description": "Support and complaint calls.",
        "criteria": [
            {"name": "Proper greeting and verification", "weight": 15, "instructions":
                "Agent greets the customer (e.g. salaam, hello, welcome) and, where needed, confirms who they are "
                "or their account. Asking about the problem alone is not a greeting."},
            {"name": "Understood the issue", "weight": 20, "instructions":
                "Agent asks the right questions and restates or confirms the customer's problem."},
            {"name": "Accuracy of information", "weight": 20, "instructions":
                "Information and instructions given are consistent and plausible for the problem."},
            {"name": "Empathy and professionalism", "weight": 15, "instructions":
                "Agent is courteous, patient and acknowledges the customer's frustration where relevant."},
            {"name": "Followed required procedure", "weight": 15, "instructions":
                "Agent follows the expected troubleshooting or escalation steps for this kind of issue."},
            {"name": "Resolved issue or explained next step", "weight": 15, "instructions":
                "The issue is fixed on the call, or the agent clearly explains what happens next."},
        ],
    },
}
