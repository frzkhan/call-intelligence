"""Database schema.

Design rules from the brief:
- AI output is stored per processing job, so reprocessing never overwrites an earlier result.
- A diarization label (SPEAKER_00) and the business role (agent/customer) are separate fields.
- Manual corrections never overwrite the AI's original value (speaker_id_original vs speaker_id).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from callintel.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# Job states, in pipeline order. Stored as plain strings.
QUEUED = "queued"
VALIDATING = "validating"
PREPARING_AUDIO = "preparing_audio"
TRANSCRIBING = "transcribing"
DIARIZING = "diarizing"
ALIGNING = "aligning"
ANALYZING = "analyzing"
EVALUATING = "evaluating"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
RUNNING_STATES = (VALIDATING, PREPARING_AUDIO, TRANSCRIBING, DIARIZING, ALIGNING, ANALYZING, EVALUATING)
FINAL_STATES = (COMPLETED, FAILED, CANCELLED)

# Job kinds. A transcription job produces the transcript; an analysis job reads one (source_job_id)
# and asks the local LLM about it. Kept separate so an LLM failure never fails a good transcript.
TRANSCRIBE = "transcribe"
ANALYZE = "analyze"
EVALUATE = "evaluate"  # QA scorecard evaluation of a transcript (scorecard_version_id)
JOB_KINDS = (TRANSCRIBE, ANALYZE, EVALUATE)

# QA criterion outcomes. Points come from code, never from the model.
QA_STATUSES = ("pass", "partial", "fail", "not_applicable", "uncertain")
QA_CREDIT = {"pass": 1.0, "partial": 0.5, "fail": 0.0}  # not_applicable / uncertain are left out of the total

ROLES = ("agent", "customer", "other", "unknown")
ROLE_SOURCES = ("manual", "metadata", "channel", "heuristic", "none")

# Risk flags (product brief §8). Deterministic rules run without the LLM; an LLM may add more.
FLAG_SEVERITIES = ("low", "medium", "high")
FLAG_STATUSES = ("open", "confirmed", "dismissed")
FLAG_SOURCES = ("rule", "llm", "manual")

# Scorecard criteria are judged by the LLM, or computed from the transcript by code.
CRITERION_KINDS = ("llm", "rule")

COACHING_STATUSES = ("open", "done", "cancelled")


class AudioSource(Base):
    """A configured place recordings come from (local folder now; PBX/API connectors later)."""

    __tablename__ = "audio_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_scan_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AudioSourceItem(Base):
    """One file a source has seen. Lets the scanner skip known files and wait until a file stops changing."""

    __tablename__ = "audio_source_items"
    __table_args__ = (UniqueConstraint("source_id", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("audio_sources.id", ondelete="CASCADE"))
    external_id: Mapped[str] = mapped_column(String(1000))  # path for folders, recording id for APIs
    size: Mapped[int | None] = mapped_column(Integer)
    mtime: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20))  # waiting | imported | duplicate | error
    call_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Call(Base):
    __tablename__ = "calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    original_filename: Mapped[str] = mapped_column(String(500))
    file_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)  # idempotency key
    format: Mapped[str | None] = mapped_column(String(40))
    codec: Mapped[str | None] = mapped_column(String(40))
    duration_s: Mapped[float | None] = mapped_column(Float)
    sample_rate: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(default=utcnow)
    import_method: Mapped[str] = mapped_column(String(20))  # upload | source | cli
    source_id: Mapped[int | None] = mapped_column(ForeignKey("audio_sources.id", ondelete="SET NULL"))
    # Optional metadata supplied at import (trusted metadata outranks heuristics for role assignment).
    external_call_id: Mapped[str | None] = mapped_column(String(200))
    agent_ref: Mapped[str | None] = mapped_column(String(200))
    team_ref: Mapped[str | None] = mapped_column(String(200))
    direction: Mapped[str | None] = mapped_column(String(20))  # inbound | outbound
    # Who the customer is (account or phone number from the phone system). Links repeat calls into a case.
    customer_ref: Mapped[str | None] = mapped_column(String(200), index=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id", name="fk_calls_case", ondelete="SET NULL"),
                                                index=True)
    # Kept even when a retention policy would otherwise purge it (an open complaint, a legal request).
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Job whose transcript is shown (latest completed). Latest attempt is found via jobs.
    current_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("processing_jobs.id", use_alter=True, name="fk_calls_current_job", ondelete="SET NULL"))

    assets: Mapped[list[AudioAsset]] = relationship(back_populates="call", cascade="all, delete-orphan")
    jobs: Mapped[list[ProcessingJob]] = relationship(
        back_populates="call", foreign_keys="ProcessingJob.call_id", order_by="ProcessingJob.id",
        cascade="all, delete-orphan")


class AudioAsset(Base):
    __tablename__ = "audio_assets"
    __table_args__ = (UniqueConstraint("call_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))  # original | speech_16k
    path: Mapped[str] = mapped_column(String(1000))  # relative to DATA_DIR
    format: Mapped[str | None] = mapped_column(String(40))
    sample_rate: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)
    size: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    call: Mapped[Call] = relationship(back_populates="assets")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (Index("ix_jobs_status", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20), default=TRANSCRIBE, server_default=TRANSCRIBE)
    reason: Mapped[str] = mapped_column(String(20), default="import")  # import | reprocess | auto | manual
    # Analysis jobs: the transcription job whose transcript is analysed.
    source_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("processing_jobs.id", name="fk_jobs_source_job", ondelete="SET NULL"))
    # Evaluation jobs: the exact scorecard version to apply (kept apart from the settings snapshot,
    # which a retry refreshes).
    scorecard_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("scorecard_versions.id", name="fk_jobs_scorecard_version", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default=QUEUED)
    # [{"stage": "transcribing", "started_at": iso, "ended_at": iso|None}, ...]
    stage_log: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    progress: Mapped[float | None] = mapped_column(Float)  # 0..1 within the current stage, when known
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    worker_pid: Mapped[int | None] = mapped_column(Integer)
    heartbeat_at: Mapped[datetime | None]
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # settings snapshot used for this run
    result_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # timings, detected language, ...
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow, index=True)

    call: Mapped[Call] = relationship(back_populates="jobs", foreign_keys=[call_id])


class Speaker(Base):
    """A voice the diarizer found in one job's output. Not a person's identity."""

    __tablename__ = "speakers"
    __table_args__ = (UniqueConstraint("job_id", "label"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"))
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(40))  # SPEAKER_00 ...
    # Optional human-entered name ("Sara"). Never inferred from the audio: diarization knows voices,
    # not people.
    display_name: Mapped[str | None] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20), default="unknown")
    role_source: Mapped[str] = mapped_column(String(20), default="none")
    speech_seconds: Mapped[float | None] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class TranscriptSegment(Base):
    """A speaker-attributed utterance (what the transcript view shows)."""

    __tablename__ = "transcript_segments"
    __table_args__ = (Index("ix_segments_job_idx", "job_id", "idx"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"))
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)  # mean word probability
    speaker_id_original: Mapped[int | None] = mapped_column(ForeignKey("speakers.id", ondelete="SET NULL"))
    speaker_id: Mapped[int | None] = mapped_column(ForeignKey("speakers.id", ondelete="SET NULL"))
    edited_at: Mapped[datetime | None]


class TranscriptWord(Base):
    __tablename__ = "transcript_words"
    __table_args__ = (Index("ix_words_segment", "segment_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), index=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("transcript_segments.id", ondelete="CASCADE"))
    idx: Mapped[int] = mapped_column(Integer)
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(String(200))
    probability: Mapped[float | None] = mapped_column(Float)


class SpeakerTurn(Base):
    """Raw diarization output, including overlapping speech."""

    __tablename__ = "speaker_turns"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), index=True)
    speaker_id: Mapped[int] = mapped_column(ForeignKey("speakers.id", ondelete="CASCADE"))
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)


class CallAnalysis(Base):
    """One LLM analysis of one transcript. Never overwritten: re-analysis adds a row."""

    __tablename__ = "call_analyses"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), unique=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    transcript_job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), index=True)
    model: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(20))
    # Validated output: evidence is stored as 0-based transcript line indexes, speakers as labels.
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
    # Fingerprint of the speaker roles/attribution the model saw, to flag the analysis as out of date.
    basis: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Scorecard(Base):
    """A company's QA evaluation form. Its content lives in immutable versions; editing adds a version."""

    __tablename__ = "scorecards"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # evaluate new calls automatically
    archived: Mapped[bool] = mapped_column(Boolean, default=False)  # removed from use; evaluations kept
    # Which calls this scorecard applies to automatically: {"teams": [...], "directions": [...]}.
    # Empty lists mean "any". Also stops every enabled scorecard running one LLM pass on every call.
    target: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, server_default="{}")
    current_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("scorecard_versions.id", use_alter=True, name="fk_scorecards_current_version",
                   ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class ScorecardVersion(Base):
    __tablename__ = "scorecard_versions"
    __table_args__ = (UniqueConstraint("scorecard_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scorecard_id: Mapped[int] = mapped_column(ForeignKey("scorecards.id", name="fk_versions_scorecard"))
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    criteria: Mapped[list[ScorecardCriterion]] = relationship(order_by="ScorecardCriterion.position")


class ScorecardCriterion(Base):
    __tablename__ = "scorecard_criteria"
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("scorecard_versions.id", name="fk_criteria_version"),
                                            index=True)
    key: Mapped[str] = mapped_column(String(40))  # stable across versions, e.g. "greeting"
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    weight: Mapped[int] = mapped_column(Integer)
    instructions: Mapped[str | None] = mapped_column(Text)  # what pass / partial / fail mean
    # "llm": judged by the local model. "rule": computed in code from the transcript (disclosures,
    # forbidden phrases, talk ratio) so compliance checks are auditable and cost no inference.
    kind: Mapped[str] = mapped_column(String(10), default="llm", server_default="llm")
    rule: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class CallEvaluation(Base):
    """One AI evaluation of one transcript against one scorecard version. Never overwritten."""

    __tablename__ = "call_evaluations"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("processing_jobs.id", name="fk_evals_job", ondelete="CASCADE"),
                                        unique=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", name="fk_evals_call", ondelete="CASCADE"), index=True)
    transcript_job_id: Mapped[int] = mapped_column(
        ForeignKey("processing_jobs.id", name="fk_evals_transcript_job", ondelete="CASCADE"), index=True)
    scorecard_version_id: Mapped[int] = mapped_column(
        ForeignKey("scorecard_versions.id", name="fk_evals_version"), index=True)
    model: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(20))
    basis: Mapped[str] = mapped_column(String(64))  # roles/attribution fingerprint, for "out of date"
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    items: Mapped[list[CriterionEvaluation]] = relationship(order_by="CriterionEvaluation.position",
                                                           cascade="all, delete-orphan")


class CriterionEvaluation(Base):
    """The AI judgment for one criterion, and (separately) a reviewer's override of it."""

    __tablename__ = "criterion_evaluations"
    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("call_evaluations.id", name="fk_crit_evals_eval", ondelete="CASCADE"), index=True)
    criterion_id: Mapped[int] = mapped_column(ForeignKey("scorecard_criteria.id", name="fk_crit_evals_criterion"))
    position: Mapped[int] = mapped_column(Integer)
    weight: Mapped[int] = mapped_column(Integer)  # copied: the version is immutable, but keep rows self-contained
    status: Mapped[str] = mapped_column(String(20))  # AI: pass | partial | fail | not_applicable | uncertain
    explanation: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list[int]] = mapped_column(JSON, default=list)  # 0-based transcript line indexes
    confidence: Mapped[str] = mapped_column(String(10))  # high | medium | low
    override_status: Mapped[str | None] = mapped_column(String(20))
    override_score: Mapped[float | None] = mapped_column(Float)
    override_reason: Mapped[str | None] = mapped_column(Text)
    override_at: Mapped[datetime | None]


class CallFlag(Base):
    """A risk or compliance signal on one call. Flags are review suggestions, never findings."""

    __tablename__ = "call_flags"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("processing_jobs.id", ondelete="SET NULL"), index=True)
    type: Mapped[str] = mapped_column(String(60), index=True)  # cancellation | supervisor_request | ...
    severity: Mapped[str] = mapped_column(String(10), default="medium")  # low | medium | high
    explanation: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[int]] = mapped_column(JSON, default=list)  # 0-based transcript line indexes
    confidence: Mapped[str] = mapped_column(String(10), default="medium")  # high | medium | low
    source: Mapped[str] = mapped_column(String(10), default="rule")  # rule | llm | manual
    review_status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | confirmed | dismissed
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(80))
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CallNote(Base):
    """A reviewer's note on a call. Free text, with authorship, kept separate from AI output."""

    __tablename__ = "call_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    username: Mapped[str | None] = mapped_column(String(80))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class CoachingTask(Base):
    """A specific thing to work on with an agent, created from a failed criterion or by hand."""

    __tablename__ = "coaching_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_ref: Mapped[str] = mapped_column(String(200), index=True)
    call_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"))
    scorecard_id: Mapped[int | None] = mapped_column(ForeignKey("scorecards.id", ondelete="SET NULL"))
    criterion_key: Mapped[str | None] = mapped_column(String(40))
    criterion_name: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | done | cancelled
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    done_at: Mapped[datetime | None]
    session_id: Mapped[int | None] = mapped_column(
        ForeignKey("coaching_sessions.id", name="fk_coaching_session", ondelete="SET NULL"), index=True)


class CallReview(Base):
    """A second (or third) reviewer's judgment on one criterion, for calibration and agreement."""

    __tablename__ = "call_reviews"
    __table_args__ = (UniqueConstraint("criterion_evaluation_id", "reviewer_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    criterion_evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("criterion_evaluations.id", name="fk_reviews_item", ondelete="CASCADE"), index=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_reviews_user", ondelete="SET NULL"))
    reviewer: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))  # pass | partial | fail | not_applicable | uncertain
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class InsightRun(Base):
    """A management question answered from stored call analyses. Counts are computed in code."""

    __tablename__ = "insight_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    topic: Mapped[str | None] = mapped_column(String(40))  # chosen by preset, the user, or the planner
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # window, criterion_key
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # queued|running|completed|failed
    stage: Mapped[str | None] = mapped_column(String(40))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(200))
    calls_covered: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


# --- People and access ---------------------------------------------------------------------------------

USER_ROLES = ("admin", "manager", "agent")


class User(Base):
    """Someone who signs in. Agents are linked to calls by `agent_name` (the call's agent_ref)."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)  # stored lower-case
    display_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20))  # admin | manager | agent
    agent_name: Mapped[str | None] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_login_at: Mapped[datetime | None]


class UserSession(Base):
    """A signed-in browser. Only a hash of the cookie token is stored."""

    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", name="fk_sessions_user", ondelete="CASCADE"),
                                         index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


class AuditEvent(Base):
    """Who did what, when: sign-ins, access to recordings, and administrative changes. Append-only."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_audit_user", ondelete="SET NULL"))
    username: Mapped[str | None] = mapped_column(String(80))  # kept even if the user is later removed
    action: Mapped[str] = mapped_column(String(60), index=True)
    target: Mapped[str | None] = mapped_column(String(200))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))


# --- Agent feedback loop, moments, coaching sessions, cases -----------------------------------------

DISPUTE_STATUSES = ("open", "upheld", "rejected")


class QADispute(Base):
    """An agent (or reviewer) disagreeing with one scored criterion. A manager upholds or rejects it."""
    __tablename__ = "qa_disputes"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", name="fk_disputes_call", ondelete="CASCADE"), index=True)
    criterion_evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("criterion_evaluations.id", name="fk_disputes_item", ondelete="CASCADE"), index=True)
    agent_ref: Mapped[str | None] = mapped_column(String(200), index=True)
    raised_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_disputes_user", ondelete="SET NULL"))
    raised_by: Mapped[str | None] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | upheld | rejected
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(String(80))
    resolved_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class EvaluationAck(Base):
    """An agent confirming they have read a QA evaluation of their call."""
    __tablename__ = "evaluation_acks"
    __table_args__ = (UniqueConstraint("evaluation_id", "user_id", name="uq_ack_eval_user"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("call_evaluations.id", name="fk_acks_eval", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_acks_user", ondelete="SET NULL"))
    username: Mapped[str | None] = mapped_column(String(80))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Moment(Base):
    """A manager-defined thing to spot in calls ("mentions a competitor", "recording disclosure")."""
    __tablename__ = "moments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    phrases: Mapped[list[str]] = mapped_column(JSON, default=list)  # any of these, spelling-folded
    speaker: Mapped[str] = mapped_column(String(12), default="any")  # any | agent | customer
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class CallMoment(Base):
    """Where a moment was found in a call's current transcript."""
    __tablename__ = "call_moments"
    __table_args__ = (UniqueConstraint("moment_id", "call_id", name="uq_call_moment"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    moment_id: Mapped[int] = mapped_column(ForeignKey("moments.id", name="fk_cm_moment", ondelete="CASCADE"), index=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", name="fk_cm_call", ondelete="CASCADE"), index=True)
    evidence: Mapped[list[int]] = mapped_column(JSON, default=list)  # 0-based transcript line indexes
    hits: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


SESSION_STATUSES = ("planned", "completed", "cancelled")


class CoachingSession(Base):
    """A one-to-one with an agent: the tasks and calls to go through, notes, and the agent's sign-off."""
    __tablename__ = "coaching_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_ref: Mapped[str] = mapped_column(String(200), index=True)
    title: Mapped[str] = mapped_column(String(200))
    scheduled_for: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(12), default="planned", index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    agent_ack_at: Mapped[datetime | None]
    agent_comment: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    completed_at: Mapped[datetime | None]


class CoachingSessionCall(Base):
    """A call to listen to together in a session, optionally from a given moment."""
    __tablename__ = "coaching_session_calls"
    __table_args__ = (UniqueConstraint("session_id", "call_id", name="uq_session_call"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("coaching_sessions.id", name="fk_sc_session", ondelete="CASCADE"), index=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", name="fk_sc_call", ondelete="CASCADE"), index=True)
    start: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text)


CASE_STATUSES = ("open", "closed")


class Case(Base):
    """One customer issue across several calls (a repeat contact). Built from the customer reference."""
    __tablename__ = "cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_ref: Mapped[str | None] = mapped_column(String(200), index=True)
    title: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_call_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    closed_by: Mapped[str | None] = mapped_column(String(80))
