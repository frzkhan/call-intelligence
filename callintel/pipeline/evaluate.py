"""QA scorecard evaluation with a local LLM.

The model returns, per criterion: a status, a short explanation, transcript line numbers and a
confidence level. It returns no points. Code validates every judgment (a pass/partial/fail without
a real evidence line becomes 'uncertain') and computes the score (callintel.scorecards.score).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from callintel.pipeline.analyze import (
    LANG_NAME,
    AnalysisError,
    Line,
    _evidence,
    _text,
    chat_json,
    format_transcript,
)

PROMPT_VERSION = "3"  # v4 (an "applies" field before status) tested worse with qwen3-vl 8B
STATUSES = ("pass", "partial", "fail", "not_applicable", "uncertain")
JUDGED = ("pass", "partial", "fail")
CONFIDENCE = ("high", "medium", "low")
APPLIES = ("yes", "no", "cannot_tell")


@dataclass
class Criterion:
    key: str
    name: str
    weight: int
    instructions: str | None = None


@dataclass
class EvalRun:
    items: list[dict[str, Any]]  # one per criterion, in scorecard order
    raw: str
    messages: list[dict[str, str]]
    stats: dict[str, Any] = field(default_factory=dict)


def system_prompt(output_language: str) -> str:
    lang = LANG_NAME.get(output_language, "English")
    return f"""You are a quality-assurance reviewer for a contact centre. You score one recorded call
against the company's scorecard. The transcript comes from speech recognition of Urdu, English or
mixed speech: expect misspellings and misheard words, and never mark the agent down for them.
The agent is the company representative; judge the agent unless a criterion says otherwise.

For every criterion, first cite the transcript lines that matter and explain what they show, then
choose exactly one status:
- "pass": the transcript shows the criterion was fully met.
- "partial": it was partly met.
- "fail": the transcript shows it was NOT met: the situation clearly arose and the agent didn't do
  what the criterion asks, or did it wrongly. Cite the lines that show this.
- "not_applicable": the situation the criterion is about did not come up in this call (for example
  "handled objections" when the customer raised no objection). This is not a failure.
- "uncertain": the transcript can't show it either way: the part of the call it concerns isn't in
  the recording (it starts or ends partway through), the relevant speech is garbled, or the
  evidence is ambiguous.
A missing mention is not a failure unless the criterion explicitly requires it AND the part of the
call where it should happen is in the transcript.

Judge strictly and literally:
- "pass" only when the cited lines actually contain the behaviour the criterion names. For example,
  asking "what is your problem?" is not a greeting; a greeting is words like salaam, hello, welcome,
  "thank you for calling", or the agent introducing themselves or the company.
- An objection is the customer pushing back on, disagreeing with or refusing something the agent
  offers or says (price, product, process, proposed solution). Describing their problem, answering
  a question or adding details is NOT an objection. If there was no objection, criteria about
  handling objections are "not_applicable".
- Recordings are sometimes clipped. If line 1 already sounds mid-conversation (no opening exchange),
  criteria about the opening are "uncertain", not "pass" or "fail". If the last lines don't sound
  like the end of a call (no goodbye, thanks or wrap-up), criteria about the closing are "uncertain".
- A criterion's own instructions override these general rules.

Also give:
- evidence_lines: the transcript line numbers your judgment rests on. Required for pass, partial
  and fail.
- explanation: one or two sentences in {lang}: what those lines show, and why that is the status.
- confidence: "high" if the lines clearly show it, "medium" if it is a reasonable reading,
  "low" if it is a weak or indirect signal.
Return JSON only, following the schema, with one entry for every criterion id."""


def format_criteria(criteria: list[Criterion]) -> str:
    out = ["Scorecard criteria:"]
    for i, c in enumerate(criteria, 1):
        out.append(f"C{i}. {c.name}" + (f": {c.instructions}" if c.instructions else ""))
    return "\n".join(out)


def schema(n: int) -> dict[str, Any]:
    # Field order matters: the model writes evidence and reasoning before it commits to a status.
    item = {"type": "object", "properties": {
        "id": {"type": "string", "enum": [f"C{i}" for i in range(1, n + 1)]},
        "evidence_lines": {"type": "array", "items": {"type": "integer"}},
        "explanation": {"type": "string"},
        "status": {"type": "string", "enum": list(STATUSES)},
        "confidence": {"type": "string", "enum": list(CONFIDENCE)},
    }, "required": ["id", "evidence_lines", "explanation", "status", "confidence"]}
    return {"type": "object", "properties": {"criteria": {"type": "array", "items": item}},
            "required": ["criteria"]}


def validate(obj: Any, criteria: list[Criterion], n_lines: int) -> list[dict[str, Any]]:
    """One checked judgment per criterion, in order. Missing or unsupported judgments become 'uncertain'."""
    raw_items = obj.get("criteria") if isinstance(obj, dict) else None
    by_id: dict[str, dict[str, Any]] = {}
    for it in raw_items if isinstance(raw_items, list) else []:
        if isinstance(it, dict) and isinstance(it.get("id"), str):
            by_id.setdefault(it["id"].strip().upper(), it)
    out = []
    for i, c in enumerate(criteria, 1):
        it = by_id.get(f"C{i}")
        if it is None:
            out.append({"key": c.key, "status": "uncertain", "confidence": "low", "evidence": [],
                        "explanation": "The model gave no judgment for this criterion."})
            continue
        status = it.get("status") if it.get("status") in STATUSES else "uncertain"
        evidence = _evidence(it.get("evidence_lines"), n_lines)
        explanation = _text(it.get("explanation")) or None
        confidence = it.get("confidence") if it.get("confidence") in CONFIDENCE else "low"
        applies = it.get("applies")  # optional; honoured if a model/schema provides it
        if applies == "no" and status != "not_applicable":
            # The model itself said the situation never came up: that is not a pass or a failure.
            status = "not_applicable"
        elif applies == "cannot_tell" and status in JUDGED:
            status, confidence = "uncertain", "low"
        if status in JUDGED and not evidence:
            # Never award or deduct points without transcript evidence.
            explanation = f"Marked uncertain: the model said “{status}” but cited no transcript line. " + (
                explanation or "")
            status, confidence = "uncertain", "low"
        out.append({"key": c.key, "status": status, "confidence": confidence, "evidence": evidence,
                    "explanation": explanation, "applies": applies if applies in APPLIES else None})
    return out


class OllamaEvaluator:
    def __init__(self, base_url: str, model: str, output_language: str = "en", max_context: int = 32768,
                 timeout_s: float = 900):
        self.base_url, self.model = base_url.rstrip("/"), model
        self.output_language, self.max_context, self.timeout_s = output_language, max_context, timeout_s

    def evaluate(self, lines: list[Line], meta: dict[str, Any], criteria: list[Criterion]) -> EvalRun:
        if not lines:
            raise AnalysisError("There is no speech in the transcript to score.")
        if not criteria:
            raise AnalysisError("This scorecard has no criteria.")
        user = format_criteria(criteria) + "\n\n" + format_transcript(lines, meta)
        messages = [{"role": "system", "content": system_prompt(self.output_language)},
                    {"role": "user", "content": user}]
        r = chat_json(self.base_url, self.model, messages, schema(len(criteria)), self.max_context, self.timeout_s)
        items = validate(r.obj, criteria, len(lines))
        stats = {"model": self.model, "prompt_tokens": r.prompt_tokens, "output_tokens": r.output_tokens,
                 "num_ctx": r.num_ctx, "seconds": r.seconds}
        return EvalRun(items=items, raw=r.raw, messages=messages, stats=stats)
