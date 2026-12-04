"""Plain-dict serializers for API responses."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from callintel import jobs as jobs_mod
from callintel import models as m
from callintel.models import AudioSource, Call, CallAnalysis, ProcessingJob, Speaker, TranscriptSegment


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def job_dict(j: ProcessingJob | None, include_config: bool = True) -> dict[str, Any] | None:
    if j is None:
        return None
    return {
        "id": j.id, "call_id": j.call_id, "kind": j.kind, "source_job_id": j.source_job_id, "reason": j.reason,
        "status": j.status, "progress": j.progress,
        "attempts": j.attempts, "error": j.error, "cancel_requested": j.cancel_requested,
        "stage_log": j.stage_log or [], "config": j.config if include_config else None,
        "result_meta": j.result_meta,
        "created_at": iso(j.created_at), "started_at": iso(j.started_at), "finished_at": iso(j.finished_at),
        "updated_at": iso(j.updated_at),
    }


def roles_state(speakers: list[Speaker]) -> str:
    """none: nothing set · suggested: every voice has a role, some only suggested by the AI · confirmed."""
    if not speakers or any(s.role == "unknown" for s in speakers):
        return "none" if all(s.role == "unknown" for s in speakers) else "partial"
    return "confirmed" if all(s.role_source == "manual" for s in speakers) else "suggested"


def call_summary(c: Call, speakers: list[Speaker] | None = None,
                 analysis: CallAnalysis | None = None) -> dict[str, Any]:
    latest = jobs_mod.latest_job(c)
    speakers = speakers or []
    result = analysis.result or {} if analysis else {}
    intent = (result.get("customer_intent") or {}).get("value")
    category = (result.get("call_category") or {}).get("value")
    sentiment = (result.get("sentiment") or {}).get("customer")
    escalation = (result.get("escalation") or {}).get("needed")
    return {
        "id": c.id, "original_filename": c.original_filename, "file_size": c.file_size,
        "duration_s": c.duration_s, "sample_rate": c.sample_rate, "channels": c.channels, "codec": c.codec,
        "imported_at": iso(c.imported_at), "import_method": c.import_method, "source_id": c.source_id,
        "external_call_id": c.external_call_id, "agent_ref": c.agent_ref, "team_ref": c.team_ref,
        "direction": c.direction, "customer_ref": c.customer_ref, "case_id": c.case_id,
        "status": jobs_mod.call_status(c), "current_job_id": c.current_job_id,
        "latest_job": job_dict(latest),
        "speaker_count": len(speakers),
        "roles_assigned": bool(speakers) and all(s.role != "unknown" for s in speakers),
        "roles_state": roles_state(speakers),
        "analysis_job": job_dict(jobs_mod.latest_job(c, m.ANALYZE)),
        "intent": intent,
        "category": category,
        "sentiment": sentiment,
        "escalation": escalation,
        "resolution_status": result.get("resolution_status"),
    }


def analysis_dict(a: CallAnalysis, current_basis: str | None) -> dict[str, Any]:
    return {"id": a.id, "job_id": a.job_id, "transcript_job_id": a.transcript_job_id, "model": a.model,
            "prompt_version": a.prompt_version, "created_at": iso(a.created_at), "result": a.result,
            "stale": current_basis is not None and current_basis != a.basis}


def speaker_dict(s: Speaker) -> dict[str, Any]:
    return {"id": s.id, "label": s.label, "display_name": s.display_name, "role": s.role,
            "role_source": s.role_source, "speech_seconds": s.speech_seconds}


def segment_dict(s: TranscriptSegment, words: list | None = None) -> dict[str, Any]:
    out = {"id": s.id, "idx": s.idx, "start": s.start, "end": s.end, "text": s.text,
           "confidence": s.confidence, "speaker_id": s.speaker_id,
           "speaker_id_original": s.speaker_id_original, "edited": s.speaker_id != s.speaker_id_original}
    if words is not None:
        # Compact [start, end, probability, text] tuples, for word-level confidence highlighting.
        out["words"] = [[w.start, w.end, w.probability, w.text] for w in words]
    return out


def flag_label(kind: str) -> str:
    """Readable name for a flag type, including ones the model invents (e.g. "unsanctioned_promises")."""
    from callintel.rules import FLAG_LABELS
    return FLAG_LABELS.get(kind) or kind.replace("_", " ").strip().capitalize()


def flag_dict(f: Any) -> dict[str, Any]:
    return {"id": f.id, "type": f.type, "label": flag_label(f.type), "severity": f.severity,
            "explanation": f.explanation,
            "evidence": f.evidence or [], "confidence": f.confidence, "source": f.source,
            "status": f.review_status, "note": f.review_note, "reviewed_by": f.reviewed_by,
            "reviewed_at": iso(f.reviewed_at), "created_at": iso(f.created_at)}


def source_dict(s: AudioSource, counts: dict[str, int] | None = None) -> dict[str, Any]:
    return {"id": s.id, "type": s.type, "name": s.name, "config": s.config, "enabled": s.enabled,
            "last_scan_at": iso(s.last_scan_at), "last_error": s.last_error, "items": counts or {},
            "created_at": iso(s.created_at)}
