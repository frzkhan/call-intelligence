"""Conversation analysis with a local LLM (Ollama): summary, intent, questions, objections, issues.

Replaceable module: the worker only uses `OllamaAnalyzer.analyze()` and `AnalysisError`.
Rules from the brief:
- The model cites transcript line numbers; the code validates them, and anything it can't
  support is 'unknown' / an empty list.
- Numbers (talk time, durations) are computed in code (callintel.metrics), never by the model.
- Inference stays local: the server URL is validated as local in settings, and models are never pulled.
"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

PROMPT_VERSION = "6"  # v6 adds sentiment, category, next steps, commitments and escalation
OUTPUT_TOKENS = 7168
CHARS_PER_TOKEN_FLOOR = 1.0  # measured ~1.4 chars/token for Urdu, ~4 for English: 1.0 never underestimates
PROMPT_OVERHEAD_TOKENS = 1000
MAX_ITEMS = 25
MAX_TEXT = 1000

ROLES = ("agent", "customer", "other", "unknown")
BASIS = ("explicit", "inferred", "unknown")
ANSWERED = ("yes", "no", "partly", "unknown")
RESOLUTION = ("resolved", "partially_resolved", "unresolved", "unknown", "not_applicable")
SENTIMENT = ("positive", "neutral", "negative", "frustrated", "unknown")
AGENT_SENTIMENT = ("positive", "neutral", "negative", "unknown")
CATEGORIES = ("support", "complaint", "billing", "technical", "sales", "cancellation", "information", "other", "unknown")
ESCALATION = ("yes", "no", "unknown")


class AnalysisError(Exception):
    """A failure with a message a manager can act on."""


@dataclass
class Line:
    speaker: str             # diarization label, e.g. SPEAKER_01
    role: str = "unknown"    # agent | customer | other | unknown
    role_source: str = "none"
    text: str = ""


@dataclass
class AnalysisRun:
    result: dict[str, Any]
    raw: str
    messages: list[dict[str, str]]
    stats: dict[str, Any] = field(default_factory=dict)


_EVIDENCE = {"type": "array", "items": {"type": "integer"},
             "description": "transcript line numbers that support this"}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props)}


def _finding(**extra: Any) -> dict[str, Any]:
    return _obj({"text": {"type": "string"}, **extra, "evidence_lines": _EVIDENCE})


SCHEMA: dict[str, Any] = _obj({
    "summary": {"type": "string"},
    "speaker_roles": {"type": "array", "items": _obj({
        "speaker": {"type": "string"}, "role": {"type": "string", "enum": list(ROLES)},
        "evidence_lines": _EVIDENCE})},
    "customer_intent": _obj({"value": {"type": "string"}, "basis": {"type": "string", "enum": list(BASIS)},
                             "evidence_lines": _EVIDENCE}),
    "reason_for_contact": _obj({"value": {"type": "string"}, "basis": {"type": "string", "enum": list(BASIS)},
                                "evidence_lines": _EVIDENCE}),
    "questions": {"type": "array", "items": _finding(
        asked_by={"type": "string"}, answered={"type": "string", "enum": list(ANSWERED)})},
    "objections": {"type": "array", "items": _finding(
        raised_by={"type": "string"}, handled={"type": "string", "enum": list(ANSWERED)})},
    "unresolved_issues": {"type": "array", "items": _finding()},
    "resolution_status": {"type": "string", "enum": list(RESOLUTION)},
    "products": {"type": "array", "items": _obj({"name": {"type": "string"}, "evidence_lines": _EVIDENCE})},
    "complaints": {"type": "array", "items": _finding(product={"type": "string"})},
    "unmet_requests": {"type": "array", "items": _finding()},
    "cancellation": _obj({"wants_to_cancel": {"type": "string", "enum": ["yes", "no", "unknown"]},
                          "reason": {"type": "string"}, "evidence_lines": _EVIDENCE}),
    "call_category": _obj({"value": {"type": "string", "enum": list(CATEGORIES)},
                           "evidence_lines": _EVIDENCE}),
    "sentiment": _obj({"customer": {"type": "string", "enum": list(SENTIMENT)},
                       "agent": {"type": "string", "enum": list(AGENT_SENTIMENT)},
                       "evidence_lines": _EVIDENCE}),
    "next_steps": {"type": "array", "items": _finding()},
    "commitments": {"type": "array", "items": _finding()},
    "escalation": _obj({"needed": {"type": "string", "enum": list(ESCALATION)},
                        "reason": {"type": "string"}, "evidence_lines": _EVIDENCE}),
})
CANCEL = ("yes", "no", "unknown")

LANG_NAME = {"en": "English", "ur": "Urdu (Urdu script)"}


def system_prompt(output_language: str) -> str:
    lang = LANG_NAME.get(output_language, "English")
    return f"""You analyse recorded customer calls for a contact-centre quality team.
The transcript comes from speech recognition of Urdu, English or mixed Urdu-English speech, so
expect misspellings and misheard words. Each line is numbered and labelled with a speaker label
(a voice, not a person's identity) and, when known, that voice's role.

Return JSON only, following the schema. Write every free-text value in {lang}, including
questions, objections and issues: paraphrase them briefly in {lang}, don't copy the transcript text.
- summary: 2-5 plain sentences: who called about what, what the agent did, how it ended.
- speaker_roles: for each speaker label, whether it is the agent (company representative) or the
  customer, judged from what they say (greeting on behalf of the company, asking for account
  details, offering solutions vs. describing a problem). Use "unknown" if the content does not show it.
- customer_intent: what the customer wants to achieve on this call (e.g. "get slow internet fixed").
- reason_for_contact: the problem or event that made them call (e.g. "internet slow at night in Peshawar").
  For both: basis "explicit" if the customer says it, "inferred" if you deduce it, "unknown" if unclear.
- questions: substantive questions asked by either side (not greetings). asked_by is the speaker
  label. answered: whether the other side answered it.
- objections: the customer pushing back, disagreeing, refusing, or raising a concern about an offer,
  price, process or solution. handled: whether the agent addressed it. Empty list if none.
- unresolved_issues: problems or requests still open when the call ends: not fixed, deferred,
  escalated, or the agent only gave steps to try and the fix was not confirmed during the call.
  Empty list only if the customer's issue was clearly fixed or answered on the call.
- resolution_status of the customer's issue at the end of the call:
  "resolved" = fixed or fully answered during the call, and confirmed;
  "partially_resolved" = some help given (e.g. troubleshooting steps or a workaround to try) but not
  confirmed fixed, or only some of several issues were dealt with;
  "unresolved" = not fixed, refused, or escalated/pending;
  "not_applicable" = the customer raised no problem or request at all (e.g. a wrong number);
  "unknown" = the transcript doesn't show the outcome.
  If resolution_status is "partially_resolved" or "unresolved", unresolved_issues must list what is
  still open; if it is "resolved", unresolved_issues must be empty.
- products: products, packages, plans or services the call is about (e.g. "4G data", "monthly
  bundle", "SIM replacement"), named briefly. Empty list if none.
- complaints: things the customer is unhappy about (a fault, a charge, poor service, a policy).
  product: the product or service it concerns, or "" if not clear. Empty list if no complaint.
- unmet_requests: things the customer asked for that the company doesn't offer or the agent said
  isn't available. Empty list if none.
- cancellation: wants_to_cancel "yes" only if the customer says they want to cancel, close, port
  out or stop using the service; reason: why, in a few words ("" if no).
- call_category: the customer's main reason for calling, one of support, complaint, billing,
  technical, sales, cancellation, information, other. Use "unknown" only if the transcript can't show it.
- sentiment: the customer's overall tone (positive, neutral, negative, frustrated) and the agent's
  tone (positive, neutral, negative). Use "unknown" when the transcript is too clipped or garbled to tell.
  "frustrated" means anger, raised-voice wording, threats to leave, or repeated complaints, not just a
  neutral description of a fault.
- next_steps: concrete actions agreed for after the call (callback, technician visit, follow-up,
  customer will try something). Empty list if there are none.
- commitments: promises the agent made (a discount, refund, free service, deadline, guarantee).
  Empty list if none.
- escalation: needed "yes" only if this call should go to a supervisor or another team (unresolved
  serious issue, policy exception, repeated failure); reason in a few words. Otherwise "no", or
  "unknown" if the outcome is unclear.
- evidence_lines: the line numbers that show each point. Every point needs at least one.

Never invent facts, names, numbers or outcomes that are not in the transcript. If the transcript
does not support something, use "unknown" or an empty list."""


def format_transcript(lines: list[Line], meta: dict[str, Any]) -> str:
    head = []
    if meta.get("duration_s"):
        d = int(meta["duration_s"])
        head.append(f"Call length: {d // 60}m {d % 60}s")
    if meta.get("direction"):
        head.append(f"Direction: {meta['direction']}")
    known = sorted({(ln.speaker, ln.role, ln.role_source) for ln in lines if ln.role != "unknown"})
    for spk, role, src in known:
        how = "set by a reviewer" if src == "manual" else "suggested earlier, may be wrong"
        head.append(f"{spk} is the {role} ({how})")
    body = "\n".join(f"[{i}] {ln.speaker}: {ln.text}" for i, ln in enumerate(lines, 1))
    return ("\n".join(head) + "\n\n" if head else "") + "Transcript:\n" + body


# -- validation -------------------------------------------------------------------------------------

def _text(v: Any) -> str:
    return str(v).strip()[:MAX_TEXT] if isinstance(v, str | int | float) else ""


def _enum(v: Any, allowed: tuple[str, ...]) -> str:
    return v if isinstance(v, str) and v in allowed else "unknown"


def _evidence(v: Any, n_lines: int) -> list[int]:
    """Line numbers (1-based, as shown to the model) -> sorted 0-based indexes that exist."""
    out = set()
    for x in v if isinstance(v, list) else []:
        if isinstance(x, bool):
            continue
        if isinstance(x, int | float) and float(x).is_integer() and 1 <= int(x) <= n_lines:
            out.add(int(x) - 1)
    return sorted(out)[:12]


def _speaker(v: Any, labels: set[str]) -> str:
    s = _text(v).upper().replace(" ", "_")
    return s if s in labels else "unknown"


def validate(obj: Any, n_lines: int, labels: set[str]) -> dict[str, Any]:
    """Keep only what fits the schema and points at real transcript lines."""
    if not isinstance(obj, dict):
        raise AnalysisError("The analysis model returned an unexpected response.")

    def items(key: str) -> list[dict[str, Any]]:
        raw = obj.get(key)
        return [x for x in raw if isinstance(x, dict)][:MAX_ITEMS] if isinstance(raw, list) else []

    def statement(key: str) -> dict[str, Any]:
        raw = obj.get(key) if isinstance(obj.get(key), dict) else {}
        value, ev = _text(raw.get("value")), _evidence(raw.get("evidence_lines"), n_lines)
        basis = _enum(raw.get("basis"), BASIS)
        if not value or value.lower() in ("unknown", "n/a", "none", "not_applicable"):
            return {"value": None, "basis": "unknown", "evidence": []}
        return {"value": value, "basis": basis, "evidence": ev}

    roles: dict[str, dict[str, Any]] = {}
    for r in items("speaker_roles"):
        spk = _speaker(r.get("speaker"), labels)
        if spk != "unknown" and spk not in roles:
            roles[spk] = {"speaker": spk, "role": _enum(r.get("role"), ROLES),
                          "evidence": _evidence(r.get("evidence_lines"), n_lines)}

    def findings(key: str, **fields: tuple[str, Any]) -> list[dict[str, Any]]:
        out = []
        for it in items(key):
            text = _text(it.get("text"))
            if not text:
                continue
            row: dict[str, Any] = {"text": text, "evidence": _evidence(it.get("evidence_lines"), n_lines)}
            for name, (src, kind) in fields.items():
                row[name] = _speaker(it.get(src), labels) if kind == "speaker" else _enum(it.get(src), kind)
            out.append(row)
        return out

    return {
        "summary": _text(obj.get("summary")) or None,
        "speaker_roles": list(roles.values()),
        "customer_intent": statement("customer_intent"),
        "reason_for_contact": statement("reason_for_contact"),
        "questions": findings("questions", asked_by=("asked_by", "speaker"), answered=("answered", ANSWERED)),
        "objections": findings("objections", raised_by=("raised_by", "speaker"), handled=("handled", ANSWERED)),
        "unresolved_issues": findings("unresolved_issues"),
        "resolution_status": _enum(obj.get("resolution_status"), RESOLUTION),
        "products": [{"name": n, "evidence": _evidence(p.get("evidence_lines"), n_lines)}
                     for p in items("products") if (n := _text(p.get("name"))[:120])],
        "complaints": [{**f, "product": _text(it.get("product"))[:120] or None}
                       for it in items("complaints") if (f := _one_finding(it, n_lines))],
        "unmet_requests": [f for it in items("unmet_requests") if (f := _one_finding(it, n_lines))],
        "cancellation": _cancellation(obj.get("cancellation"), n_lines),
        "call_category": _category(obj.get("call_category"), n_lines),
        "sentiment": _sentiment(obj.get("sentiment"), n_lines),
        "next_steps": [f for it in items("next_steps") if (f := _one_finding(it, n_lines))],
        "commitments": [f for it in items("commitments") if (f := _one_finding(it, n_lines))],
        "escalation": _escalation(obj.get("escalation"), n_lines),
    }


def _one_finding(it: dict[str, Any], n_lines: int) -> dict[str, Any] | None:
    text = _text(it.get("text"))
    return {"text": text, "evidence": _evidence(it.get("evidence_lines"), n_lines)} if text else None


def _cancellation(raw: Any, n_lines: int) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    wants = _enum(raw.get("wants_to_cancel"), CANCEL)
    reason = _text(raw.get("reason")) or None
    ev = _evidence(raw.get("evidence_lines"), n_lines)
    if wants == "yes" and not ev:
        wants = "unknown"  # a cancellation claim must point at a line
    return {"wants_to_cancel": wants, "reason": reason if wants == "yes" else None, "evidence": ev}


def _category(raw: Any, n_lines: int) -> dict[str, Any]:
    """Category drives filters, so it is dropped unless the model cited a line for it."""
    raw = raw if isinstance(raw, dict) else {}
    value = _enum(raw.get("value"), CATEGORIES)
    ev = _evidence(raw.get("evidence_lines"), n_lines)
    return {"value": value if value != "unknown" and ev else None, "evidence": ev}


def _sentiment(raw: Any, n_lines: int) -> dict[str, Any]:
    """Customer tone. 'frustrated' is only kept with a cited line, because it raises a flag."""
    raw = raw if isinstance(raw, dict) else {}
    ev = _evidence(raw.get("evidence_lines"), n_lines)
    customer = _enum(raw.get("customer"), SENTIMENT)
    if customer == "frustrated" and not ev:
        customer = "unknown"
    return {"customer": customer, "agent": _enum(raw.get("agent"), AGENT_SENTIMENT), "evidence": ev}


def _escalation(raw: Any, n_lines: int) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    needed = _enum(raw.get("needed"), ESCALATION)
    ev = _evidence(raw.get("evidence_lines"), n_lines)
    if needed == "yes" and not ev:
        needed = "unknown"
    reason = _text(raw.get("reason")) or None
    return {"needed": needed, "reason": reason if needed == "yes" else None, "evidence": ev}


# -- Ollama -----------------------------------------------------------------------------------------

def context_for(prompt_chars: int, max_context: int) -> int:
    """Context window to request. Ollama silently drops prompt text that doesn't fit, so size it
    from a deliberately high token estimate and refuse calls that can't fit at all."""
    needed = int(prompt_chars / CHARS_PER_TOKEN_FLOOR) + PROMPT_OVERHEAD_TOKENS + OUTPUT_TOKENS
    num_ctx = max(8192, math.ceil(needed / 2048) * 2048)
    if num_ctx > max_context:
        raise AnalysisError(
            f"This call's transcript is too long for the analysis model's context window (needs about "
            f"{needed:,} tokens; the limit in Settings is {max_context:,}). Raise 'Max context' in "
            f"Settings → Processing → Analysis if this computer has memory to spare.")
    return num_ctx


def _request(url: str, payload: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (URL validated as local)
        return json.load(r)


def list_models(base_url: str, timeout: float = 2.0) -> list[str] | None:
    """Model names installed in Ollama, or None if it can't be reached."""
    try:
        return sorted(m["name"] for m in _request(f"{base_url}/api/tags", None, timeout).get("models", []))
    except (OSError, ValueError, KeyError):
        return None


@dataclass
class ChatResult:
    obj: Any
    raw: str
    prompt_tokens: int
    output_tokens: int
    num_ctx: int
    seconds: float


def chat_json(base_url: str, model: str, messages: list[dict[str, str]], schema: dict[str, Any],
              max_context: int, timeout_s: float) -> ChatResult:
    """One structured-output request to a local Ollama server, with errors a manager can act on."""
    num_ctx = context_for(sum(len(m["content"]) for m in messages), max_context)
    payload = {"model": model, "messages": messages, "stream": False, "format": schema,
               "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": OUTPUT_TOKENS}}
    t0 = time.time()
    try:
        r = _request(f"{base_url}/api/chat", payload, timeout_s)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        if e.code == 404 and "not found" in body:
            raise AnalysisError(
                f"The analysis model '{model}' is not installed in Ollama. Pick an installed model "
                f"in Settings → Processing → Analysis, or an administrator can install it once with "
                f"`ollama pull {model}`.") from e
        raise AnalysisError(f"The analysis server returned an error ({e.code}): {body}") from e
    except TimeoutError as e:
        raise AnalysisError(f"The analysis model did not finish within {timeout_s:.0f} s. "
                            f"Try a smaller model or raise the timeout in Settings.") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise AnalysisError(f"The analysis model did not finish within {timeout_s:.0f} s.") from e
        raise AnalysisError(
            f"Can't reach the analysis server (Ollama) at {base_url}. Start Ollama on this computer, "
            f"or turn analysis off in Settings → Processing. Details: {e.reason}") from e

    raw = (r.get("message") or {}).get("content", "")
    prompt_tokens, output_tokens = r.get("prompt_eval_count") or 0, r.get("eval_count") or 0
    if r.get("done_reason") == "length" or prompt_tokens + output_tokens >= num_ctx:
        raise AnalysisError("The model's answer was cut off because the call is too long for its context. "
                            "Raise 'Max context' in Settings → Processing → Analysis.")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AnalysisError("The analysis model returned text that isn't valid JSON. Try again, or choose "
                            "a different model in Settings.") from e
    return ChatResult(obj, raw, prompt_tokens, output_tokens, num_ctx, round(time.time() - t0, 1))


class OllamaAnalyzer:
    def __init__(self, base_url: str, model: str, output_language: str = "en", max_context: int = 32768,
                 timeout_s: float = 900):
        self.base_url, self.model = base_url.rstrip("/"), model
        self.output_language, self.max_context, self.timeout_s = output_language, max_context, timeout_s

    def analyze(self, lines: list[Line], meta: dict[str, Any]) -> AnalysisRun:
        if not lines:
            raise AnalysisError("There is no speech in the transcript to analyse.")
        messages = [{"role": "system", "content": system_prompt(self.output_language)},
                    {"role": "user", "content": format_transcript(lines, meta)}]
        r = chat_json(self.base_url, self.model, messages, SCHEMA, self.max_context, self.timeout_s)
        result = validate(r.obj, len(lines), {ln.speaker for ln in lines})
        stats = {"model": self.model, "prompt_tokens": r.prompt_tokens, "output_tokens": r.output_tokens,
                 "num_ctx": r.num_ctx, "seconds": r.seconds}
        return AnalysisRun(result=result, raw=r.raw, messages=messages, stats=stats)


def basis_fingerprint(roles: dict[str, str], line_speakers: list[str]) -> str:
    """What the analysis depended on besides the words: each voice's role and who said each line.
    If this changes later (a reviewer fixes roles or speakers), the analysis is marked out of date."""
    import hashlib

    key = json.dumps([sorted(roles.items()), line_speakers], separators=(",", ":"))
    return hashlib.sha256(key.encode()).hexdigest()[:32]
