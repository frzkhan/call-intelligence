"""Deterministic checks: risk flags and rule-based scorecard criteria.

These run in plain Python over the stored transcript, so they work with the LLM switched off,
are cheap, and always produce the same answer for the same call. The LLM may add semantic flags,
but manageers can audit and reproduce everything here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from callintel.settings import FlagSettings


@dataclass
class Line:
    idx: int
    start: float
    end: float
    text: str
    role: str = "unknown"
    speaker: str = "UNKNOWN"
    speaker_id: int | None = None


@dataclass
class Finding:
    type: str
    severity: str
    explanation: str
    evidence: list[int] = field(default_factory=list)
    confidence: str = "medium"
    source: str = "rule"

    def dict(self) -> dict[str, Any]:
        return {"type": self.type, "severity": self.severity, "explanation": self.explanation,
                "evidence": self.evidence[:12], "confidence": self.confidence, "source": self.source}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold()).strip()


def _hits(lines: list[Line], terms: list[str], role: str | None = None) -> list[Line]:
    terms = [t.casefold() for t in terms if t.strip()]
    if not terms:
        return []
    return [ln for ln in lines
            if (role is None or role == "any" or ln.role == role)
            and any(t in _norm(ln.text) for t in terms)]


def _agent_ids(lines: list[Line]) -> set[int]:
    return {ln.speaker_id for ln in lines if ln.role == "agent" and ln.speaker_id is not None}


def detect_flags(lines: list[Line], duration_s: float | None, talk_stats: dict[str, Any] | None,
                 policies: FlagSettings, resolution_status: str | None = None,
                 analysis: dict[str, Any] | None = None) -> list[Finding]:
    """Risk/compliance flags for one call. Never a finding of misconduct: a review prompt."""
    if not policies.enabled or not lines:
        return []
    analysis = analysis or {}
    resolution_status = resolution_status or analysis.get("resolution_status")
    out: list[Finding] = []

    cancel = _hits(lines, policies.cancel_terms, "customer")
    if cancel:
        out.append(Finding("cancellation", "high",
                           "The customer talks about cancelling, leaving or switching away.",
                           [ln.idx for ln in cancel]))

    sup = _hits(lines, policies.supervisor_terms, "customer")
    if sup:
        out.append(Finding("supervisor_request", "high",
                           "The customer asks for a supervisor, manager or escalation.",
                           [ln.idx for ln in sup]))

    promise = _hits(lines, policies.promise_terms, "agent")
    if promise:
        out.append(Finding("unauthorised_promise", "medium",
                           "The agent uses guarantee, discount or refund language. Check it was authorised.",
                           [ln.idx for ln in promise]))

    if policies.required_phrases:
        said = _norm(" ".join(ln.text for ln in lines if ln.role in ("agent", "unknown")))
        missing = [p for p in policies.required_phrases if p.casefold() not in said]
        if missing and (duration_s or 0) >= 30:
            out.append(Finding("missing_disclosure", "high",
                               "A required phrase was not heard: " + ", ".join(missing[:4]) + ".",
                               [], "medium"))

    if resolution_status == "unresolved":
        out.append(Finding("unresolved", "medium",
                           "The AI summary marks this call as unresolved.", [], "medium"))

    sentiment = analysis.get("sentiment") or {}
    if sentiment.get("customer") == "frustrated":
        out.append(Finding("customer_frustration", "high",
                           "The customer sounds frustrated (anger, threats to leave, repeated complaints).",
                           sentiment.get("evidence") or [], "medium"))

    escalation = analysis.get("escalation") or {}
    if escalation.get("needed") == "yes":
        why = escalation.get("reason") or "This call looks like it needed a supervisor or another team."
        out.append(Finding("escalation_needed", "high", str(why),
                           escalation.get("evidence") or [], "medium"))

    if resolution_status in ("unresolved", "partially_resolved") and not analysis.get("next_steps"):
        out.append(Finding("no_next_step", "medium",
                           "The call ends without a concrete next step (callback, visit or follow-up).",
                           [], "medium"))

    commitments = analysis.get("commitments") or []
    if commitments:
        first = commitments[0]
        out.append(Finding("commitment_made", "low",
                           "The agent made a commitment; check it was authorised: " + str(first.get("text", ""))[:160],
                           first.get("evidence") or [], "medium"))

    if talk_stats and duration_s and duration_s >= 60:
        agents = _agent_ids(lines)
        for sp in talk_stats.get("speakers", []):
            if sp.get("speaker_id") in agents and sp.get("share_pct", 0) > policies.max_agent_talk_pct:
                out.append(Finding("agent_talk_ratio", "medium",
                                   f"The agent did {sp['share_pct']:.0f}% of the talking "
                                   f"(threshold {policies.max_agent_talk_pct}%).", [], "high"))
                break
        longest = [ln for ln in lines if ln.role in ("agent", "unknown")
                   and (ln.end - ln.start) >= policies.max_monologue_s]
        if longest:
            worst = max(longest, key=lambda ln: ln.end - ln.start)
            out.append(Finding("long_monologue", "low",
                               f"One turn lasted {int(worst.end - worst.start)}s without the other person speaking.",
                               [worst.idx], "high"))

    # One flag per type, first (earliest) evidence wins.
    seen: set[str] = set()
    unique = []
    for f in out:
        if f.type not in seen:
            seen.add(f.type)
            unique.append(f)
    return unique


RULE_TYPES = ("keyword_present", "keyword_absent", "talk_ratio_max", "monologue_max")

FLAG_LABELS = {
    "cancellation": "Customer may cancel",
    "supervisor_request": "Supervisor requested",
    "unauthorised_promise": "Possible unauthorised promise",
    "missing_disclosure": "Required phrase not heard",
    "unresolved": "Left unresolved",
    "agent_talk_ratio": "Agent talked too much",
    "long_monologue": "Long monologue",
    "customer_frustration": "Customer sounded frustrated",
    "escalation_needed": "Should be escalated",
    "no_next_step": "No clear next step",
    "commitment_made": "Commitment made",
}


def evaluate_rule(rule: dict[str, Any] | None, lines: list[Line], duration_s: float | None,
                  talk_stats: dict[str, Any] | None) -> dict[str, Any]:
    """One code-computed criterion judgment in the same shape pipeline.evaluate.validate returns."""
    rule = rule or {}
    kind = rule.get("type")
    role = rule.get("role", "any")
    terms = rule.get("terms") or []
    if kind in ("keyword_present", "keyword_absent"):
        if not terms:
            return _unknown("This rule has no phrases to look for.")
        hits = _hits(lines, terms, role)
        present = bool(hits)
        status = ("pass" if present else "fail") if kind == "keyword_present" else ("pass" if not present else "fail")
        if kind == "keyword_present":
            why = ("Heard: " + ", ".join(dict.fromkeys(ln.text.strip()[:80] for ln in hits[:2]))) if present \
                else "None of the required phrases were heard."
        else:
            why = ("Heard a forbidden phrase." if present else "No forbidden phrase was heard.")
        return {"status": status, "confidence": "high", "evidence": [ln.idx for ln in hits[:6]],
                "explanation": why}

    if kind == "talk_ratio_max":
        if not talk_stats:
            return _unknown("Talk time could not be measured for this call.")
        limit = float(rule.get("max_pct", 65))
        agents = _agent_ids(lines)
        shares = [s.get("share_pct", 0) for s in talk_stats.get("speakers", []) if s.get("speaker_id") in agents]
        if not shares:
            return _unknown("No agent speaker is set on this call, so talk time can't be attributed.")
        share = max(shares)
        return {"status": "pass" if share <= limit else "fail", "confidence": "high", "evidence": [],
                "explanation": f"The agent did {share:.0f}% of the talking; the limit is {limit:.0f}%."}

    if kind == "monologue_max":
        limit = float(rule.get("max_s", 120))
        candidates = [ln for ln in lines if role in ("any", ln.role)]
        if not candidates:
            return _unknown("No lines to measure.")
        worst = max(candidates, key=lambda ln: ln.end - ln.start)
        longest = worst.end - worst.start
        return {"status": "pass" if longest <= limit else "fail", "confidence": "high",
                "evidence": [worst.idx] if longest > limit else [],
                "explanation": f"The longest turn was {longest:.0f}s; the limit is {limit:.0f}s."}

    return _unknown("Unknown rule type; this criterion was not checked.")


def _unknown(why: str) -> dict[str, Any]:
    return {"status": "uncertain", "confidence": "low", "evidence": [], "explanation": why}
