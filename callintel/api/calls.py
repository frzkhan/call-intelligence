from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from callintel import config, jobs, scorecards
from callintel.api.qa import latest_evaluations, qa_for_call
from callintel.api.serialize import analysis_dict, call_summary, job_dict, segment_dict, speaker_dict
from callintel.db import get_db
from callintel.ingest import IngestError, ingest_file
from callintel.metrics import talk_stats
from callintel.models import (
    ROLES,
    Call,
    CallAnalysis,
    ProcessingJob,
    ScorecardVersion,
    Speaker,
    SpeakerTurn,
    TranscriptSegment,
    utcnow,
)
from callintel.pipeline.analyze import basis_fingerprint

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]

MEDIA_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac"}


def _call_or_404(db: Session, call_id: int) -> Call:
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(404, "Call not found")
    return call


def _speakers_by_job(db: Session, job_ids: list[int]) -> dict[int, list[Speaker]]:
    out: dict[int, list[Speaker]] = {}
    if job_ids:
        for s in db.scalars(select(Speaker).where(Speaker.job_id.in_(job_ids)).order_by(Speaker.label)):
            out.setdefault(s.job_id, []).append(s)
    return out


def _latest_analyses(db: Session, transcript_job_ids: list[int]) -> dict[int, CallAnalysis]:
    """Newest analysis of each transcript."""
    out: dict[int, CallAnalysis] = {}
    if transcript_job_ids:
        for a in db.scalars(select(CallAnalysis).where(CallAnalysis.transcript_job_id.in_(transcript_job_ids))
                            .order_by(CallAnalysis.id)):
            out[a.transcript_job_id] = a
    return out


@router.get("/calls")
def list_calls(db: DB, status: str | None = None, q: str | None = None, limit: int = 200, offset: int = 0):
    stmt = select(Call).options(selectinload(Call.jobs)).order_by(Call.imported_at.desc(), Call.id.desc())
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Call.original_filename.ilike(like) | Call.external_call_id.ilike(like)
                          | Call.agent_ref.ilike(like))
    calls = db.scalars(stmt).all()
    if status:
        calls = [c for c in calls if jobs.call_status(c) == status]
    total = len(calls)
    calls = calls[offset:offset + limit]
    current = [c.current_job_id for c in calls if c.current_job_id]
    spk, ana = _speakers_by_job(db, current), _latest_analyses(db, current)
    evals = latest_evaluations(db, current)
    version_ids = {ev.scorecard_version_id for by_sc in evals.values() for ev in by_sc.values()}
    ev_names = dict(db.execute(select(ScorecardVersion.id, ScorecardVersion.name)
                               .where(ScorecardVersion.id.in_(version_ids))).all()) if version_ids else {}
    items = []
    for c in calls:
        row = call_summary(c, spk.get(c.current_job_id), ana.get(c.current_job_id))
        row["qa_summary"] = [{"scorecard_id": sid, "name": ev_names.get(ev.scorecard_version_id, "?"),
                              "pct": scorecards.score(ev.items)["pct"]}
                     for sid, ev in sorted(evals.get(c.current_job_id, {}).items())]
        items.append(row)
    return {"total": total, "items": items}


@router.post("/calls")
def upload_calls(
    db: DB,
    files: Annotated[list[UploadFile], File(description="One or more recordings")],
    external_call_id: Annotated[str | None, Form()] = None,
    agent_ref: Annotated[str | None, Form()] = None,
    team_ref: Annotated[str | None, Form()] = None,
    direction: Annotated[str | None, Form()] = None,
):
    meta = {"external_call_id": external_call_id, "agent_ref": agent_ref, "team_ref": team_ref,
            "direction": direction or None}
    results = []
    for f in files:
        name = Path(f.filename or "recording").name
        tmp = config.tmp_dir() / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
        try:
            with open(tmp, "wb") as out:
                shutil.copyfileobj(f.file, out, length=1 << 20)
            res = ingest_file(db, tmp, name, import_method="upload",
                              meta=meta if len(files) == 1 else {**meta, "external_call_id": None},
                              move=True)
            results.append({"filename": name, "ok": True, "created": res.created, "call_id": res.call.id,
                            "message": res.message})
        except IngestError as e:
            results.append({"filename": name, "ok": False, "created": False, "call_id": None, "message": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    return {"results": results}


@router.get("/calls/{call_id}")
def get_call(call_id: int, db: DB, job_id: int | None = None):
    """Call with the transcript of its current job (or a specific job via ?job_id=)."""
    call = _call_or_404(db, call_id)
    jid = job_id or call.current_job_id
    speakers: list[Speaker] = []
    segments: list[TranscriptSegment] = []
    analysis, stats = None, None
    if jid:
        speakers = db.scalars(select(Speaker).where(Speaker.job_id == jid).order_by(Speaker.label)).all()
        segments = db.scalars(select(TranscriptSegment).where(TranscriptSegment.job_id == jid)
                              .order_by(TranscriptSegment.idx)).all()
        turns = db.execute(select(SpeakerTurn.speaker_id, SpeakerTurn.start, SpeakerTurn.end)
                           .where(SpeakerTurn.job_id == jid)).all()
        stats = talk_stats(call.duration_s, [(s.speaker_id, s.start, s.end) for s in segments],
                           [tuple(t) for t in turns])
        analysis = _latest_analyses(db, [jid]).get(jid)
    basis = None
    if jid:
        label = {s.id: s.label for s in speakers}
        basis = basis_fingerprint({s.label: s.role for s in speakers},
                                  [label.get(s.speaker_id, "UNKNOWN") for s in segments])
    return {
        **call_summary(call, list(speakers) if jid == call.current_job_id else None, analysis),
        "transcript_job_id": jid,
        "analysis": analysis_dict(analysis, basis) if analysis else None,
        "qa": qa_for_call(db, call, list(segments), basis) if jid == call.current_job_id else [],
        "talk_stats": stats,
        "jobs": [job_dict(j) for j in reversed(call.jobs)],
        "assets": [{"kind": a.kind, "format": a.format, "sample_rate": a.sample_rate, "channels": a.channels,
                    "size": a.size} for a in call.assets],
        "speakers": [speaker_dict(s) for s in speakers],
        "segments": [segment_dict(s) for s in segments],
    }


@router.get("/calls/{call_id}/audio")
def call_audio(call_id: int, db: DB):
    """The original recording, with HTTP Range support for seeking."""
    call = _call_or_404(db, call_id)
    asset = next((a for a in call.assets if a.kind == "original"), None)
    if not asset:
        raise HTTPException(404, "No audio stored for this call")
    path = config.DATA_DIR / asset.path
    if not path.exists():
        raise HTTPException(410, "The audio file is missing from storage")
    return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
                        filename=call.original_filename, content_disposition_type="inline")


@router.post("/calls/{call_id}/reprocess")
def reprocess(call_id: int, db: DB):
    """Run the pipeline again with the current settings. Earlier results are kept."""
    call = _call_or_404(db, call_id)
    try:
        job = jobs.enqueue(db, call, reason="reprocess")
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(job)


@router.post("/calls/{call_id}/analyze")
def analyze(call_id: int, db: DB):
    """Run the conversation analysis again on the current transcript (e.g. after fixing roles)."""
    call = _call_or_404(db, call_id)
    try:
        job = jobs.enqueue_analysis(db, call, reason="manual")
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(job)


class SpeakerPatch(BaseModel):
    role: Literal["agent", "customer", "other", "unknown"]


@router.patch("/speakers/{speaker_id}")
def set_speaker_role(speaker_id: int, body: SpeakerPatch, db: DB):
    s = db.get(Speaker, speaker_id)
    if not s:
        raise HTTPException(404, "Speaker not found")
    assert body.role in ROLES
    s.role = body.role
    s.role_source = "manual" if body.role != "unknown" else "none"
    db.commit()
    return speaker_dict(s)


class SegmentPatch(BaseModel):
    speaker_id: int


@router.patch("/segments/{segment_id}")
def set_segment_speaker(segment_id: int, body: SegmentPatch, db: DB):
    seg = db.get(TranscriptSegment, segment_id)
    if not seg:
        raise HTTPException(404, "Segment not found")
    spk = db.get(Speaker, body.speaker_id)
    if not spk or spk.job_id != seg.job_id:
        raise HTTPException(400, "That speaker does not belong to this transcript")
    seg.speaker_id = spk.id
    seg.edited_at = utcnow() if seg.speaker_id != seg.speaker_id_original else None
    db.commit()
    return segment_dict(seg)


def _job_or_404(db: Session, job_id: int) -> ProcessingJob:
    j = db.get(ProcessingJob, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    return j


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: int, db: DB):
    j = _job_or_404(db, job_id)
    try:
        jobs.retry(db, j)
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(j)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int, db: DB):
    j = _job_or_404(db, job_id)
    try:
        jobs.request_cancel(db, j)
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(j)
