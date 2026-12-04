"""Business settings stored in the database and edited from the dashboard."""
from __future__ import annotations

import copy
import ipaddress
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from callintel.config import default_asr_backend
from callintel.models import SystemSetting
from callintel.pipeline.diarize import DEFAULT_PIPELINE


class AsrSettings(BaseModel):
    backend: Literal["mlx", "faster"] = Field(default_factory=default_asr_backend)
    model: str = "large-v3-turbo"
    # "auto" is allowed but discouraged: Whisper writes most Urdu audio as Hindi when detecting.
    language: str = "ur"
    initial_prompt: str | None = None
    device: str = "auto"
    compute_type: str = "default"


class DiarizationSettings(BaseModel):
    enabled: bool = True
    pipeline: str = DEFAULT_PIPELINE
    num_speakers: int | None = Field(default=None, ge=1, le=10)
    min_speakers: int | None = Field(default=None, ge=1, le=10)
    max_speakers: int | None = Field(default=None, ge=1, le=10)
    device: str = "cpu"  # pyannote on Apple MPS is unreliable; CUDA is used when set to "auto"
    # Two-channel recordings (one party per channel) get exact speaker attribution instead of
    # diarization. Turn off if your stereo files are dual-mono or both sides are mixed.
    channel_roles: bool = True

    @model_validator(mode="after")
    def _check(self) -> DiarizationSettings:
        if self.min_speakers and self.max_speakers and self.min_speakers > self.max_speakers:
            raise ValueError("min_speakers cannot be larger than max_speakers")
        return self


def is_local_url(url: str) -> bool:
    """True for this computer or a private-network address: call content must not leave the office."""
    host = urlparse(url).hostname or ""
    if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


class AnalysisSettings(BaseModel):
    """Conversation analysis by a local LLM served by Ollama (summary, intent, questions, ...)."""

    enabled: bool = True
    backend: Literal["ollama"] = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3-vl:8b-instruct"
    output_language: Literal["en", "ur"] = "en"
    max_context: int = Field(default=32768, ge=8192, le=262144)  # tokens; bounds memory use
    timeout_s: int = Field(default=900, ge=30, le=7200)

    @field_validator("base_url")
    @classmethod
    def _local_only(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if urlparse(v).scheme not in ("http", "https"):
            raise ValueError("Analysis server must be an http:// address, e.g. http://127.0.0.1:11434")
        if not is_local_url(v):
            raise ValueError("Analysis server must be on this computer or your local network "
                             "(localhost or a private IP address), so call content never leaves the office.")
        return v

    @field_validator("model")
    @classmethod
    def _model(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Choose an analysis model")
        return v.strip()


class ProcessingSettings(BaseModel):
    asr: AsrSettings = Field(default_factory=AsrSettings)
    diarization: DiarizationSettings = Field(default_factory=DiarizationSettings)
    analysis: AnalysisSettings = Field(default_factory=AnalysisSettings)


KEY = "processing"
DEFAULTS: dict[str, Any] = ProcessingSettings().model_dump()


def get_processing(db: Session) -> ProcessingSettings:
    row = db.get(SystemSetting, KEY)
    merged = copy.deepcopy(DEFAULTS)
    if row and isinstance(row.value, dict):
        for section, vals in row.value.items():
            if isinstance(vals, dict) and section in merged:
                merged[section].update(vals)
    return ProcessingSettings.model_validate(merged)


def put_processing(db: Session, new: ProcessingSettings) -> ProcessingSettings:
    row = db.get(SystemSetting, KEY)
    if row:
        row.value = new.model_dump()
    else:
        db.add(SystemSetting(key=KEY, value=new.model_dump()))
    db.commit()
    return new


# --- retention, flags and phrases ---------------------------------------------------------------

DEFAULT_CANCEL_TERMS = [
    "cancel", "cancellation", "disconnect", "terminate", "switch to", "leave you", "close my account",
    "band kar", "band karna", "mansookh", "منسوخ", "بند کر",
]
DEFAULT_SUPERVISOR_TERMS = [
    "supervisor", "manager", "senior", "escalate", "speak to your boss", "complaint department",
    "incharge", "انچارج", "منیجر",
]
DEFAULT_PROMISE_TERMS = [
    "guarantee", "promise", "definitely free", "100% free", "no charge", "discount", "waiver",
    "refund", "ضمانت", "مفت",
]


class RetentionSettings(BaseModel):
    """Delete old audio/transcripts automatically. Off (None) means keep everything."""

    audio_days: int | None = Field(default=None, ge=1, le=3650)
    transcript_days: int | None = Field(default=None, ge=1, le=3650)


class FlagSettings(BaseModel):
    enabled: bool = True
    cancel_terms: list[str] = Field(default_factory=lambda: list(DEFAULT_CANCEL_TERMS))
    supervisor_terms: list[str] = Field(default_factory=lambda: list(DEFAULT_SUPERVISOR_TERMS))
    promise_terms: list[str] = Field(default_factory=lambda: list(DEFAULT_PROMISE_TERMS))
    # Phrases an agent must say (e.g. a recording disclosure). Empty means the rule is off.
    required_phrases: list[str] = Field(default_factory=list)
    max_agent_talk_pct: int = Field(default=65, ge=20, le=95)
    max_monologue_s: int = Field(default=120, ge=30, le=1800)

    @field_validator("cancel_terms", "supervisor_terms", "promise_terms", "required_phrases")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        return [x.strip() for x in v if x.strip()]


class PrivacySettings(BaseModel):
    """Mask personal data (phone, email, card and ID numbers) when transcripts are shown.

    Stored transcripts are never changed: search, re-analysis and word timings depend on them.
    Managers and admins can reveal a masked transcript; every reveal is logged."""

    mask_for: Literal["nobody", "agents", "everyone"] = "nobody"


class CaseSettings(BaseModel):
    """Calls from the same customer within this many days are linked into one case (a repeat contact)."""

    repeat_window_days: int = Field(default=14, ge=1, le=180)


class PoliciesSettings(BaseModel):
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    flags: FlagSettings = Field(default_factory=FlagSettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    cases: CaseSettings = Field(default_factory=CaseSettings)


POLICY_KEY = "policies"


def get_policies(db: Session) -> PoliciesSettings:
    row = db.get(SystemSetting, POLICY_KEY)
    merged = PoliciesSettings().model_dump()
    if row and isinstance(row.value, dict):
        for section, vals in row.value.items():
            if isinstance(vals, dict) and section in merged:
                merged[section].update(vals)
    return PoliciesSettings.model_validate(merged)


def put_policies(db: Session, new: PoliciesSettings) -> PoliciesSettings:
    row = db.get(SystemSetting, POLICY_KEY)
    if row:
        row.value = new.model_dump()
    else:
        db.add(SystemSetting(key=POLICY_KEY, value=new.model_dump()))
    db.commit()
    return new
