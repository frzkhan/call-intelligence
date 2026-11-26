"""Business insights: management questions answered from stored call analyses and QA results.

Division of labour (from the product brief: "Do not allow an LLM to invent aggregate statistics"):
- code picks the calls (date window), gathers the stored facts, counts distinct calls per theme,
  computes percentages, and builds every link to a supporting call and moment;
- the local LLM only (1) routes a free-text question to a topic, (2) names themes and assigns facts
  to them, and (3) writes a short explanation, from which any sentence containing a digit is dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel import models as m
from callintel import scorecards
from callintel.models import (
    Call,
    CallAnalysis,
    CallEvaluation,
    ScorecardCriterion,
    ScorecardVersion,
    TranscriptSegment,
    utcnow,
)
from callintel.pipeline.analyze import PROMPT_VERSION as ANALYSIS_VERSION

# Analyses older than this lack products/complaints/unmet requests/cancellation and the v6 fields
# (sentiment, category, next steps, commitments, escalation).
FACTS_SINCE_VERSION = 6

# topic -> (label, what a fact is, needs analysis v5+)
TOPICS: dict[str, dict[str, Any]] = {
    "complaints": {"label": "Customer complaints", "noun": "complaint", "v5": True},
    "objections": {"label": "Objections raised", "noun": "objection", "v5": False},
    "unresolved": {"label": "Unresolved issues", "noun": "unresolved issue", "v5": False},
    "unmet_requests": {"label": "Requests we couldn't meet", "noun": "request", "v5": True},
    "cancellations": {"label": "Cancellation reasons", "noun": "cancellation", "v5": True},
    "contact_reasons": {"label": "Reasons for calling", "noun": "reason", "v5": False},
    "product_complaints": {"label": "Complaints by product", "noun": "complaint", "v5": True},
    "agent_criterion": {"label": "Agents on a QA criterion", "noun": "evaluation", "v5": False},
    "qa_failures": {"label": "Most-failed QA criteria", "noun": "evaluation", "v5": False},
}
# What the router sees for each topic.
ROUTING = {
    "complaints": "what customers complain about (faults, charges, service)",
    "objections": "objections customers raise to offers, prices or proposals (what stops sales)",
    "unresolved": "problems still open at the end of calls",
    "unmet_requests": "things customers asked for that the company doesn't offer",
    "cancellations": "why customers want to cancel, leave or switch",
    "contact_reasons": "why customers call in general",
    "product_complaints": "which products or services complaints are about",
    "agent_criterion": "compare AGENTS on one QA criterion (which agents struggle with or are good at something)",
    "qa_failures": "which QA criteria are failed most across all agents",
}

PRESETS: list[dict[str, Any]] = [
    {"question": "Why are customers complaining this month?", "topic": "complaints", "window": "this_month"},
    {"question": "What are the most common sales objections?", "topic": "objections", "window": "last_90"},
    {"question": "Which products generate the most complaints?", "topic": "product_complaints", "window": "last_90"},
    {"question": "Which agents struggle with closing sales?", "topic": "agent_criterion", "window": "last_90",
     "criterion_hint": "clos"},
    {"question": "What are customers asking for that we don't offer?", "topic": "unmet_requests", "window": "last_90"},
    {"question": "Why are customers cancelling?", "topic": "cancellations", "window": "last_90"},
    {"question": "Which issues are most often left unresolved?", "topic": "unresolved", "window": "last_90"},
    {"question": "Which QA criteria are most often failed?", "topic": "qa_failures", "window": "last_90"},
]

WINDOWS = {"this_month": "This month", "last_30": "Last 30 days", "last_90": "Last 90 days", "all": "All time"}

MAX_THEMES = 6
PROPOSE_CHARS = 9000
CLASSIFY_BATCH = 60
CLASSIFY_CHARS = 7000
OTHER = "Other"


class LLM(Protocol):
    def __call__(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> Any: ...


class InsightError(Exception):
    pass


# -- time window ------------------------------------------------------------------------------------

def window_bounds(window: str, now: datetime | None = None) -> tuple[datetime | None, datetime, str]:
    now = now or utcnow()
    if window == "this_month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elif window == "last_30":
        start = now - timedelta(days=30)
    elif window == "last_90":
        start = now - timedelta(days=90)
    elif window == "all":
        start = None
    else:
        raise InsightError(f"Unknown time window “{window}”.")
    return start, now, WINDOWS[window]


# -- gathering facts --------------------------------------------------------------------------------

@dataclass
class Fact:
    call_id: int
    text: str
    start: float | None = None  # seconds into the recording, for the link
    product: str | None = None


@dataclass
class Gathered:
    facts: list[Fact] = field(default_factory=list)
    calls_in_window: int = 0
    covered: int = 0          # calls whose stored analysis can answer this topic
    outdated: int = 0         # analysed, but before this topic's fields existed
    not_analysed: int = 0
    calls: dict[int, Call] = field(default_factory=dict)


def _calls_in_window(db: Session, start: datetime | None, end: datetime,
                     filters: dict[str, Any] | None = None) -> list[Call]:
    stmt = select(Call).where(Call.imported_at <= end)
    if start is not None:
        stmt = stmt.where(Call.imported_at >= start)
    f = filters or {}
    if f.get("agent"):
        stmt = stmt.where(Call.agent_ref == f["agent"])
    if f.get("team"):
        stmt = stmt.where(Call.team_ref == f["team"])
    if f.get("direction"):
        stmt = stmt.where(Call.direction == f["direction"])
    return list(db.scalars(stmt.order_by(Call.imported_at)))


def _starts(db: Session, job_ids: list[int]) -> dict[tuple[int, int], float]:
    out: dict[tuple[int, int], float] = {}
    if job_ids:
        for jid, idx, st in db.execute(select(TranscriptSegment.job_id, TranscriptSegment.idx, TranscriptSegment.start)
                                       .where(TranscriptSegment.job_id.in_(job_ids))):
            out[(jid, idx)] = st
    return out


def gather(db: Session, topic: str, start: datetime | None, end: datetime,
           filters: dict[str, Any] | None = None) -> Gathered:
    g = Gathered()
    calls = _calls_in_window(db, start, end, filters)
    g.calls_in_window = len(calls)
    g.calls = {c.id: c for c in calls}
    current = {c.current_job_id: c for c in calls if c.current_job_id}
    latest: dict[int, CallAnalysis] = {}
    if current:
        for a in db.scalars(select(CallAnalysis).where(CallAnalysis.transcript_job_id.in_(current))
                            .order_by(CallAnalysis.id)):
            latest[a.transcript_job_id] = a
    starts = _starts(db, list(latest))
    needs_v5 = TOPICS[topic]["v5"]
    for jid, c in current.items():
        a = latest.get(jid)
        if a is None:
            continue
        if needs_v5 and _version(a.prompt_version) < FACTS_SINCE_VERSION:
            g.outdated += 1
            continue
        g.covered += 1
        r = a.result or {}

        def add(text: str | None, ev: list[int] | None, product: str | None = None,
                _c: Call = c, _jid: int = jid) -> None:
            if text:
                first = (ev or [None])[0]
                g.facts.append(Fact(_c.id, text.strip(), starts.get((_jid, first)) if first is not None else None,
                                    product))

        if topic == "complaints":
            for f in r.get("complaints") or []:
                add(f.get("text"), f.get("evidence"))
        elif topic == "product_complaints":
            for f in r.get("complaints") or []:
                add(f.get("product") or "No product mentioned", f.get("evidence"), f.get("text"))
        elif topic in ("objections", "unresolved", "unmet_requests"):
            key = {"unresolved": "unresolved_issues"}.get(topic, topic)
            for f in r.get(key) or []:
                add(f.get("text"), f.get("evidence"))
        elif topic == "cancellations":
            cx = r.get("cancellation") or {}
            if cx.get("wants_to_cancel") == "yes":
                add(cx.get("reason") or "No reason given", cx.get("evidence"))
        elif topic == "contact_reasons":
            st = r.get("reason_for_contact") or {}
            add(st.get("value"), st.get("evidence"))
    g.not_analysed = g.calls_in_window - g.covered - g.outdated
    return g


def _version(v: str | None) -> int:
    try:
        return int(str(v).split()[0])
    except (TypeError, ValueError):
        return 0


# -- grouping (LLM names groups, code counts) --------------------------------------------------------

def _propose(llm: LLM, question: str, noun: str, texts: list[str]) -> list[dict[str, str]]:
    listing, size = [], 0
    for t in texts:
        if size + len(t) > PROPOSE_CHARS:
            break
        listing.append(f"- {t}")
        size += len(t) + 3
    schema = {"type": "object", "properties": {"themes": {"type": "array", "items": {
        "type": "object", "properties": {"name": {"type": "string"}, "description": {"type": "string"}},
        "required": ["name", "description"]}}}, "required": ["themes"]}
    obj = llm([
        {"role": "system", "content": "You group findings from customer calls into themes for a management "
                                      "report. Return JSON only."},
        {"role": "user", "content": (
            f"Management question: {question}\n\nPropose the fewest themes (at most {MAX_THEMES}) that keep "
            f"genuinely different {noun}s apart. Make themes broad enough for a manager to act on: findings "
            f"about the same underlying problem belong together even when worded differently or mentioning "
            f"different places or times. Theme names: 2-5 plain words that describe the findings, not guesses "
            f"about causes. Descriptions: one short sentence. Themes must not overlap.\n\nFindings:\n"
            + "\n".join(listing))},
    ], schema)
    out, seen = [], set()
    for t in (obj.get("themes") if isinstance(obj, dict) else None) or []:
        name = str(t.get("name", "")).strip()[:60] if isinstance(t, dict) else ""
        if name and name.lower() not in seen and name.lower() != OTHER.lower():
            seen.add(name.lower())
            out.append({"name": name, "description": str(t.get("description", "")).strip()[:200]})
    return out[:MAX_THEMES]


def _classify(llm: LLM, themes: list[dict[str, str]], texts: list[str]) -> list[str]:
    """Theme name for each text (OTHER when the model left it out or picked nothing that fits)."""
    names = [t["name"] for t in themes]
    out: list[str] = []
    batch: list[str] = []

    def flush() -> None:
        if not batch:
            return
        ids = [f"F{i + 1}" for i in range(len(batch))]
        schema = {"type": "object", "properties": {"items": {"type": "array", "items": {
            "type": "object", "properties": {"id": {"type": "string", "enum": ids},
                                             "theme": {"type": "string", "enum": [*names, OTHER]}},
            "required": ["id", "theme"]}}}, "required": ["items"]}
        obj = llm([
            {"role": "system", "content": "You sort findings from customer calls into given themes. Return JSON only."},
            {"role": "user", "content": (
                "Themes:\n" + "\n".join(f"- {t['name']}: {t['description']}" for t in themes)
                + f"\n\nAssign every finding to exactly one theme, or {OTHER} if none fits. "
                  "One entry per finding id.\n\n" + "\n".join(f"{i}: {t}" for i, t in zip(ids, batch, strict=True)))},
        ], schema)
        got: dict[str, str] = {}
        for it in (obj.get("items") if isinstance(obj, dict) else None) or []:
            if isinstance(it, dict) and it.get("id") in ids and it.get("theme") in (*names, OTHER):
                got.setdefault(it["id"], it["theme"])
        out.extend(got.get(i, OTHER) for i in ids)
        batch.clear()

    size = 0
    for t in texts:
        if batch and (len(batch) >= CLASSIFY_BATCH or size + len(t) > CLASSIFY_CHARS):
            flush()
            size = 0
        batch.append(t)
        size += len(t) + 6
    flush()
    return out


def group(llm: LLM | None, question: str, noun: str, facts: list[Fact]) -> list[dict[str, Any]]:
    """Themes with the facts in each. Every fact lands in exactly one theme (OTHER if unassigned)."""
    if not facts:
        return []
    unique = list(dict.fromkeys(f.text for f in facts))
    if len(unique) == 1 or llm is None:
        assigned = {t: t for t in unique}
        themes = [{"name": t[:60], "description": ""} for t in unique]
    else:
        themes = _propose(llm, question, noun, unique)
        if not themes:
            raise InsightError("The model didn't propose any themes. Try again or choose another model.")
        # No automatic merging of themes afterwards: tested with an 8B model it merged unrelated themes
        # (SIM activation into billing), which is worse than a theme occasionally split in two.
        assigned = dict(zip(unique, _classify(llm, themes, unique), strict=True))
    by_name: dict[str, dict[str, Any]] = {t["name"]: {**t, "facts": []} for t in themes}
    by_name.setdefault(OTHER, {"name": OTHER, "description": "Didn't fit any theme above.", "facts": []})
    for f in facts:
        by_name[assigned.get(f.text, OTHER)]["facts"].append(f)
    return [t for t in by_name.values() if t["facts"]]


# -- answer text ------------------------------------------------------------------------------------

def _no_digits(text: str) -> str | None:
    """Keep only sentences without digits: numbers in the answer must come from code."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept = [s for s in sentences if s and not re.search(r"\d", s)]
    return " ".join(kept) or None


RANKS = ["Most common", "Second", "Third"]


def explain(llm: LLM | None, question: str, themes: list[dict[str, Any]], language: str = "en") -> str | None:
    """Short explanation of the top themes, in rank order. Sentences with digits are dropped."""
    top = [t for t in themes if t["name"] != OTHER][:3]
    if llm is None or len(top) < 2:
        return None
    lang = "Urdu (Urdu script)" if language == "ur" else "English"
    listing = "\n".join(f"{RANKS[i]}: {t['name']}. {t['description']} Examples: "
                        + "; ".join(f.text for f in t["facts"][:4]) for i, t in enumerate(top))
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    obj = llm([
        {"role": "system", "content": "You write short management summaries from grouped call findings. "
                                      "Return JSON only."},
        {"role": "user", "content": (
            f"Question: {question}\nThemes in order of how many calls they appear in:\n{listing}\n\n"
            f"Write 2-3 sentences in {lang} answering the question. Mention the themes in exactly this order, "
            "starting with the most common one. Do not use any numbers, counts or percentages, and do not "
            "invent causes that aren't in the examples.")},
    ], schema)
    return _no_digits(str(obj.get("answer", ""))) if isinstance(obj, dict) else None


# -- assembling results -----------------------------------------------------------------------------

def _call_ref(c: Call) -> dict[str, Any]:
    return {"call_id": c.id, "filename": c.original_filename, "imported_at": c.imported_at.isoformat() + "Z",
            "agent_ref": c.agent_ref}


def _pct(n: int, d: int) -> float | None:
    return round(100 * n / d, 1) if d else None


def _ranked(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(groups, key=lambda t: (t["name"] == OTHER, -len({f.call_id for f in t["facts"]}), -len(t["facts"])))


def _a(noun: str) -> str:
    return ("an " if noun[0] in "aeiou" else "a ") + noun


def theme_answer(db: Session, llm: LLM | None, question: str, topic: str, start: datetime | None, end: datetime,
                 window_label: str, language: str = "en", filters: dict[str, Any] | None = None) -> dict[str, Any]:
    g = gather(db, topic, start, end, filters)
    noun = TOPICS[topic]["noun"]
    groups = group(llm, question, noun, g.facts)
    themes = []
    for t in groups:
        call_ids = sorted({f.call_id for f in t["facts"]})
        themes.append({
            "name": t["name"], "description": t["description"], "calls": len(call_ids),
            "mentions": len(t["facts"]), "pct_of_covered": _pct(len(call_ids), g.covered),
            "examples": [{**_call_ref(g.calls[f.call_id]), "text": f.product if topic == "product_complaints" else f.text,
                          "start": f.start} for f in t["facts"]],
        })
    themes.sort(key=lambda t: (t["name"] == OTHER, -t["calls"], -t["mentions"]))
    calls_with = len({f.call_id for f in g.facts})
    if not themes:
        headline = f"No {noun}s found in {g.covered} analysed call{'s' if g.covered != 1 else ''} ({window_label.lower()})."
    else:
        top = themes[0]
        headline = (f"{calls_with} of {g.covered} analysed calls ({_pct(calls_with, g.covered)}%) had {_a(noun)}. "
                    f"Most common: “{top['name']}” in {top['calls']} call{'s' if top['calls'] != 1 else ''}.")
    return {
        "kind": "themes", "topic": topic, "headline": headline,
        "narrative": explain(llm, question, _ranked(groups), language),
        "themes": themes,
        "coverage": {"calls_in_window": g.calls_in_window, "covered": g.covered, "outdated": g.outdated,
                     "not_analysed": g.not_analysed, "calls_with_finding": calls_with, "facts": len(g.facts)},
    }


def _evaluated_items(db: Session, calls: list[Call]) -> list[tuple[Call, m.CriterionEvaluation, ScorecardCriterion]]:
    """Criterion results from the newest evaluation per (call, scorecard) of each call's current transcript."""
    by_job = {c.current_job_id: c for c in calls if c.current_job_id}
    if not by_job:
        return []
    latest: dict[tuple[int, int], CallEvaluation] = {}
    for ev, sid in db.execute(select(CallEvaluation, ScorecardVersion.scorecard_id).join(ScorecardVersion)
                              .where(CallEvaluation.transcript_job_id.in_(by_job)).order_by(CallEvaluation.id)):
        latest[(ev.transcript_job_id, sid)] = ev
    out = []
    for (jid, _sid), ev in latest.items():
        for it in ev.items:
            crit = db.get(ScorecardCriterion, it.criterion_id)
            if crit:
                out.append((by_job[jid], it, crit))
    return out


def criteria_options(db: Session) -> list[dict[str, Any]]:
    """Criteria of the scorecards in use, by stable key (latest name wins)."""
    rows = db.execute(select(ScorecardCriterion.key, ScorecardCriterion.name, m.Scorecard.name)
                      .join(ScorecardVersion, ScorecardVersion.id == ScorecardCriterion.version_id)
                      .join(m.Scorecard, m.Scorecard.current_version_id == ScorecardVersion.id)
                      .where(m.Scorecard.archived.is_(False))).all()
    seen: dict[str, dict[str, Any]] = {}
    for key, name, sc in rows:
        seen.setdefault(key, {"key": key, "name": name, "scorecards": []})["scorecards"].append(sc)
    return sorted(seen.values(), key=lambda x: x["name"])


def _start_of(db: Session, call: Call, it: m.CriterionEvaluation) -> float | None:
    if not it.evidence or not call.current_job_id:
        return None
    return db.scalar(select(TranscriptSegment.start).where(TranscriptSegment.job_id == call.current_job_id,
                                                           TranscriptSegment.idx == it.evidence[0]))


def agent_answer(db: Session, criterion_key: str | None, start: datetime | None, end: datetime,
                 window_label: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    if not criterion_key:
        raise InsightError("Choose the QA criterion to compare agents on.")
    calls = _calls_in_window(db, start, end, filters)
    rows: dict[str, dict[str, Any]] = {}
    name = criterion_key
    for call, it, crit in _evaluated_items(db, calls):
        if crit.key != criterion_key:
            continue
        name = crit.name
        status, _ = scorecards.effective(it)
        agent = call.agent_ref or ""
        r = rows.setdefault(agent, {"agent": agent or None, "evaluations": 0,
                                    "counts": dict.fromkeys(m.QA_STATUSES, 0), "calls": []})
        r["evaluations"] += 1
        r["counts"][status] += 1
        r["calls"].append({**_call_ref(call), "status": status, "start": _start_of(db, call, it),
                           "text": it.explanation})
    table = []
    for r in rows.values():
        judged = r["counts"]["pass"] + r["counts"]["partial"] + r["counts"]["fail"]
        r["judged"] = judged
        r["fail_or_partial_pct"] = _pct(r["counts"]["fail"] + r["counts"]["partial"], judged)
        table.append(r)
    # Named agents first, weakest first; small samples are flagged in the UI, not hidden.
    table.sort(key=lambda r: (r["agent"] is None, -(r["fail_or_partial_pct"] or -1), -r["judged"]))
    total = sum(r["evaluations"] for r in table)
    unnamed = rows.get("", {}).get("evaluations", 0)
    named = [r for r in table if r["agent"]]
    if not table:
        headline = f"No calls scored on “{name}” ({window_label.lower()})."
    elif not named:
        headline = (f"{total} calls were scored on “{name}”, but none has an agent recorded, so agents can't be "
                    "compared. Add the agent when importing calls.")
    elif len(named) == 1:
        only = named[0]
        headline = (f"Only one agent ({only['agent']}) has calls scored on “{name}”, so agents can't be compared yet. "
                    f"{only['agent']}: fail or partial in {only['fail_or_partial_pct'] or 0}% of {only['judged']} "
                    f"judged call{'s' if only['judged'] != 1 else ''}.")
    elif not (named[0]["fail_or_partial_pct"] or 0):
        headline = f"No agent had a fail or partial result on “{name}” across {sum(r['judged'] for r in named)} judged calls."
    else:
        worst = named[0]
        headline = (f"On “{name}”, {worst['agent']} had the highest share of fail or partial results "
                    f"({worst['fail_or_partial_pct']}% of {worst['judged']} judged calls).")
    if table and named and unnamed:
        headline += f" {unnamed} of {total} scored calls had no agent recorded and are listed separately."
    return {"kind": "agents", "topic": "agent_criterion", "criterion": {"key": criterion_key, "name": name},
            "headline": headline, "narrative": None, "rows": table,
            "coverage": {"calls_in_window": len(calls), "evaluations": total, "no_agent": unnamed}}


def qa_failure_answer(db: Session, start: datetime | None, end: datetime, window_label: str,
                      filters: dict[str, Any] | None = None) -> dict[str, Any]:
    calls = _calls_in_window(db, start, end, filters)
    rows: dict[str, dict[str, Any]] = {}
    for call, it, crit in _evaluated_items(db, calls):
        status, _ = scorecards.effective(it)
        r = rows.setdefault(crit.key, {"key": crit.key, "name": crit.name, "counts": dict.fromkeys(m.QA_STATUSES, 0),
                                       "calls": []})
        r["counts"][status] += 1
        if status in ("fail", "partial"):
            r["calls"].append({**_call_ref(call), "status": status, "start": _start_of(db, call, it),
                               "text": it.explanation})
    table = []
    for r in rows.values():
        judged = r["counts"]["pass"] + r["counts"]["partial"] + r["counts"]["fail"]
        r["judged"] = judged
        r["fail_or_partial_pct"] = _pct(r["counts"]["fail"] + r["counts"]["partial"], judged)
        table.append(r)
    table.sort(key=lambda r: (-(r["fail_or_partial_pct"] or -1), -r["judged"]))
    if not table:
        headline = f"No scored calls ({window_label.lower()})."
    else:
        top = table[0]
        headline = (f"“{top['name']}” is missed most often: fail or partial in {top['fail_or_partial_pct']}% "
                    f"of {top['judged']} judged calls.")
    return {"kind": "criteria", "topic": "qa_failures", "headline": headline, "narrative": None, "rows": table,
            "coverage": {"calls_in_window": len(calls), "evaluations": sum(r["judged"] for r in table)}}


# -- planning a free-text question -------------------------------------------------------------------

_NOT_NAMES = {"QA", "AI", "I", "OK", "SMS"}

# Questions the stored analyses structurally cannot answer, caught deterministically before the router
# gets a chance to pick the "closest" topic and answer something else. The router prompt also asks the
# model to refuse these, but a small local model drifts; this is the backstop.
_COLLECT = re.compile(r"\b(ask(?:s|ed|ing)?|collect(?:s|ed|ing)?|captur(?:e|es|ed|ing)|record(?:s|ed|ing)?|"
                      r"take|taking|verify|verif(?:y|ies|ied|ying)|confirm(?:s|ed|ing)?|"
                      r"request(?:s|ed|ing)?|get|getting)\b", re.I)
_DETAIL = re.compile(r"\b(names?|named|e-?mail|phone|numbers?|address(?:es)?|cnic|id|identification|"
                     r"date of birth|dob|account)\b", re.I)
_PROCESS = re.compile(r"\b(do|does|did|are|is|were|have|has|can|should|will)\s+"
                      r"(we|our|the (?:company|team|business)|agents?|staff|employees)\b", re.I)
_PROCESS_WORD = re.compile(r"\b(policy|policies|process(?:es)?|procedures?|training|trained|script(?:s)?|"
                           r"guidelines?|supposed to|required to|allowed to|permitted to)\b", re.I)
_TOPIC_HINT = re.compile(r"\b(complain\w*|cancel\w*|objection\w*|unresolved|request\w*|qa|criteri\w*|"
                         r"product\w*)\b", re.I)


def unanswerable_reason(question: str) -> str | None:
    """Why this question can't be answered from stored call analyses, or None if it might be.

    Deliberately narrow: it targets the two confident failures small models make most often — asking
    whether staff collect a customer detail, and asking whether the business or its agents do something
    (policy, process, practice). Real content questions (complaints, cancellations, agent performance)
    pass through to the router.
    """
    if _COLLECT.search(question) and _DETAIL.search(question):
        return ("asks whether a customer detail such as a name, number or address was collected, which the "
                "stored call analyses don't record")
    if _PROCESS.search(question) and _PROCESS_WORD.search(question) and not _TOPIC_HINT.search(question):
        return ("asks about company policy, process or how staff behave, which the stored call analyses "
                "can't answer")
    return None


def plan(llm: LLM, question: str, criteria: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the stored data that can answer the question, and note any restriction it can't apply."""
    topics = [*TOPICS, "unsupported"]
    keys = [c["key"] for c in criteria] + ["none"]
    # restriction comes first: the model states what the question is narrowed to before choosing.
    schema = {"type": "object", "properties": {
        "restriction": {"type": "string"},
        "topic": {"type": "string", "enum": topics}, "criterion_key": {"type": "string", "enum": keys},
        "why": {"type": "string"}}, "required": ["restriction", "topic", "criterion_key", "why"]}
    desc = "\n".join(f"- {k}: {v}" for k, v in ROUTING.items())
    crit = "\n".join(f"- {c['key']}: {c['name']}" for c in criteria) or "(no scorecards yet)"
    obj = llm([
        {"role": "system", "content": "You route a manager's question to the stored call data that can answer it. "
                                      "Return JSON only."},
        {"role": "user", "content": (
            f"Question: {question}\n\nFirst, restriction: if the question is limited to a specific place, named "
            f"product, event, campaign or person, write that limit in a few words; otherwise write none.\n\n"
            f"The stored data holds only what customers said in calls (summarised per call) plus QA scores per "
            f"criterion. It does not hold company policy, process, training, scripts, staffing or pricing "
            f"decisions, and it cannot answer whether the business or its agents did a specific thing. Choose a "
            f"topic only if one of the stored fields below literally contains the answer; otherwise choose "
            f"unsupported:\n{desc}\n- unsupported: the question asks about policy, process, practice, or "
            f"anything not listed above\n\n"
            f"Choose unsupported for questions like \"Do we ask customers for their name?\", \"What is our refund "
            f"policy?\", \"Are agents following the script?\" and \"How much revenue did we make?\". When unsure, "
            f"choose unsupported rather than the closest topic.\n\n"
            f"In why, name the stored field that contains the answer (for example reason_for_contact, complaints, "
            f"cancellation); if none does, choose unsupported.\n\n"
            f"QA criteria (choose one only for agent_criterion, otherwise none):\n{crit}")},
    ], schema)
    topic = obj.get("topic") if isinstance(obj, dict) and obj.get("topic") in topics else "unsupported"
    key = obj.get("criterion_key") if isinstance(obj, dict) and obj.get("criterion_key") in keys else "none"
    restriction = str(obj.get("restriction", "")).strip()[:120] if isinstance(obj, dict) else ""
    if restriction.lower().strip(" .") in ("", "none", "n/a", "no"):
        restriction = ""
    return {"topic": topic, "criterion_key": None if key == "none" else key, "restriction": restriction or None,
            "why": str(obj.get("why", ""))[:300] if isinstance(obj, dict) else ""}




def named_terms(question: str) -> list[str]:
    """Words that look like a specific place, product, event or person (capitalised, or containing digits),
    so the answer can say it wasn't narrowed to them. A deterministic backstop for the model's restriction."""
    words = re.findall(r"[A-Za-z0-9][\w'-]*", question)
    out = []
    for i, w in enumerate(words):
        if w.upper() in _NOT_NAMES:
            continue
        if re.search(r"\d", w) or (i > 0 and w[0].isupper()):
            out.append(w)
    return list(dict.fromkeys(out))


def preset_for(question: str) -> dict[str, Any] | None:
    q = question.strip().lower()
    return next((p for p in PRESETS if p["question"].lower() == q), None)


def criterion_from_hint(criteria: list[dict[str, Any]], hint: str | None) -> str | None:
    if not hint:
        return None
    return next((c["key"] for c in criteria if hint in c["key"] or hint in c["name"].lower()), None)


def answer(db: Session, llm: LLM | None, question: str, topic: str, window: str,
           criterion_key: str | None = None, language: str = "en", now: datetime | None = None,
           filters: dict[str, Any] | None = None) -> dict[str, Any]:
    if topic not in TOPICS:
        raise InsightError("This question can't be answered from the data stored for calls yet.")
    start, end, label = window_bounds(window, now)
    if topic == "agent_criterion":
        res = agent_answer(db, criterion_key, start, end, label, filters)
    elif topic == "qa_failures":
        res = qa_failure_answer(db, start, end, label, filters)
    else:
        res = theme_answer(db, llm, question, topic, start, end, label, language, filters)
    res["window"] = {"key": window, "label": label, "from": start.isoformat() + "Z" if start else None,
                     "to": end.isoformat() + "Z", "basis": "import date"}
    res["topic_label"] = TOPICS[topic]["label"]
    res["analysis_version"] = ANALYSIS_VERSION
    return res


# -- running saved questions ------------------------------------------------------------------------

def execute_run(db: Session, run: m.InsightRun, llm: LLM | None, language: str = "en",
                on_stage: Any = None) -> None:
    """Fill in run.result (or run.error). Commits."""
    def stage(s: str) -> None:
        run.stage = s
        db.commit()
        if on_stage:
            on_stage(s)

    params = dict(run.params or {})
    window = params.get("window") or "last_90"
    try:
        criteria = criteria_options(db)
        if not run.topic:
            preset = preset_for(run.question)
            if preset:
                run.topic = preset["topic"]
                params.setdefault("criterion_key", criterion_from_hint(criteria, preset.get("criterion_hint")))
            elif llm is None:
                raise InsightError("Turn on conversation analysis (Settings → Processing) to ask your own questions, "
                                   "or pick one of the suggested questions.")
            else:
                blocked = unanswerable_reason(run.question)
                if blocked:
                    run.topic = "unsupported"
                    params["plan_note"] = f"The question {blocked}."
                else:
                    stage("planning")
                    p = plan(llm, run.question, criteria)
                    run.topic = p["topic"]
                    params["plan_note"] = p["why"]
                    terms = named_terms(run.question)
                    params["restriction"] = p["restriction"] or (", ".join(terms) if terms else None)
                    if p["criterion_key"] and not params.get("criterion_key"):
                        params["criterion_key"] = p["criterion_key"]
        if "restriction" not in params and not preset_for(run.question):
            # Topic chosen by hand ("Adjust"): planning was skipped, but the answer still can't be narrowed
            # to a name in the question, so the same warning applies.
            terms = named_terms(run.question)
            params["restriction"] = ", ".join(terms) if terms else None
        if run.topic == "agent_criterion" and not params.get("criterion_key"):
            params["criterion_key"] = criterion_from_hint(criteria, "clos")
        run.params = params
        if run.topic == "unsupported":
            run.result = {"kind": "unsupported", "headline": (
                "This can't be answered from the data stored for calls yet. Answers can draw on: "
                + ", ".join(t["label"].lower() for t in TOPICS.values()) + "."), "narrative": params.get("plan_note")}
        else:
            stage("grouping")
            filters = {k: params.get(k) for k in ("agent", "team", "direction") if params.get(k)}
            run.result = answer(db, llm, run.question, run.topic, window, params.get("criterion_key"), language,
                                filters=filters or None)
            if params.get("restriction") and not filters:
                # Answers cover every call in the period; say so instead of implying a filter was applied.
                run.result["warning"] = (f"This question is about “{params['restriction']}”, but answers can't be "
                                         f"narrowed to that yet. The answer below covers all calls in the period. "
                                         "Use the agent or team filter to narrow by person or team.")
            cov = run.result.get("coverage", {})
            run.calls_covered = cov.get("covered", cov.get("calls_in_window"))
        run.status, run.error = "completed", None
    except Exception as e:  # noqa: BLE001 - shown to the user; details are in the server log
        db.rollback()
        run.status, run.error = "failed", str(e)[:1000]
    run.stage, run.finished_at = None, utcnow()
    db.commit()
