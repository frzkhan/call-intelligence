"""Mask personal data in transcripts before they leave the system (exports, shares, reports).

Regex on purpose: it runs offline, has no model, and is predictable. It is a safety net, not a
guarantee: a reviewer should still glance at an export before sending it outside the company.
"""
from __future__ import annotations

import re

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
CNIC = re.compile(r"\b\d{5}-\d{7}-\d\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
PHONE = re.compile(r"(?<!\d)(?:\+?92|0)[\d\s\-()]{8,14}\d(?!\d)")
LONG_NUMBER = re.compile(r"(?<!\d)\d{9,}(?!\d)")


def redact(text: str) -> str:
    """Replace emails, phone numbers, card/ID numbers with a short marker. Text is otherwise untouched."""
    if not text:
        return text
    text = EMAIL.sub("[email]", text)
    text = CNIC.sub("[id]", text)
    text = IBAN.sub("[account]", text)
    text = CARD.sub("[number]", text)
    text = PHONE.sub("[phone]", text)
    text = LONG_NUMBER.sub("[number]", text)
    return text


def redact_deep(value):
    """Mask every string inside a JSON-like value (an analysis result, a list of quotes)."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_deep(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_deep(v) for k, v in value.items()}
    return value


def mask_ref(ref: str | None) -> str | None:
    """A customer reference (account or phone number) as someone under masking sees it: the last four characters."""
    if not ref:
        return ref
    return f"•••• {ref[-4:]}" if len(ref) > 4 else "••••"


def viewer_masked(db, user) -> bool:
    """Whether this signed-in person sees masked personal data under the current privacy policy."""
    from callintel.settings import get_policies
    return masked_for(user.role, get_policies(db).privacy.mask_for)


def masked_for(role: str, mask_for: str) -> bool:
    """Whether transcripts are shown masked to someone with this role under the privacy policy."""
    return mask_for == "everyone" or (mask_for == "agents" and role == "agent")
