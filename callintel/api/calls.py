from __future__ import annotations

import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from callintel import auth, config, jobs, scorecards
from callintel import cases as cases_mod
from callintel import models as m
from callintel import moments as moments_mod
from callintel.api.qa import latest_evaluations, qa_for_call
from callintel.api.serialize import analysis_dict, call_summary, flag_dict, iso, job_dict, roles_state, segment_dict, speaker_dict
from callintel.auth import AnyUser, Manager
from callintel.db import get_db
from callintel.ingest import IngestError, ingest_file
from callintel.metrics import talk_stats
from callintel.models import (
    ROLES,
    Call,
    CallAnalysis,
    CallFlag,
    CallMoment,
    CallNote,
    ProcessingJob,
    Scorecard,
    ScorecardVersion,
    Speaker,
    SpeakerTurn,
    TranscriptSegment,
    TranscriptWord,
    utcnow,
)
from callintel.pipeline.analyze import basis_fingerprint
from callintel.redact import mask_ref, masked_for, redact, redact_deep, viewer_masked
from callintel.settings import get_policies

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]

MEDIA_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac"}


def _call_or_404(db: Session, call_id: int) -> Call:
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(404, "Call not found")
    return call


def _visible_call(db: Session, call_id: int, user, request: Request) -> Call:
    """404 (not 403) for calls an agent may not see, so their existence isn't revealed. Attempts are logged."""
    call = db.get(Call, call_id)
    if call and not auth.can_see_call(user, call):
        auth.record(db, request, "access_denied", target=f"call:{call.id}", what=request.url.path)
        db.commit()
        call = None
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


FINISHED = (m.COMPLETED, m.FAILED, m.CANCELLED, "not_processed")


def _auto_scoring(db: Session, scorecard_ids: set[int]) -> dict[int, bool]:
    """Scorecard id -> scores new calls automatically. Manual-only results are labelled as such in lists."""
    if not scorecard_ids:
        return {}
    return {sid: bool(en and not arch) for sid, en, arch in db.execute(
        select(Scorecard.id, Scorecard.enabled, Scorecard.archived).where(Scorecard.id.in_(scorecard_ids))).all()}


def _flags_by_call(db: Session, call_ids: list[int]) -> dict[int, list[CallFlag]]:
    out: dict[int, list[CallFlag]] = {}
    if call_ids:
        for f in db.scalars(select(CallFlag).where(CallFlag.call_id.in_(call_ids))
                            .order_by(CallFlag.id)):
            out.setdefault(f.call_id, []).append(f)
    return out


def _parse_day(v: str | None, end: bool = False) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    if end and len(v) <= 10:
        d = d.replace(hour=23, minute=59, second=59)
    return d


@router.get("/calls")
def list_calls(db: DB, user: AnyUser, status: str | None = None, q: str | None = None,
               agent: str | None = None, team: str | None = None, direction: str | None = None,
               date_from: str | None = None, date_to: str | None = None,
               min_score: float | None = None, max_score: float | None = None,
               category: str | None = None, sentiment: str | None = None,
               flag: str | None = None, needs_review: bool = False, sort: str = "newest",
               moment: int | None = None, customer: str | None = None,
               limit: int = 200, offset: int = 0):
    stmt = select(Call).options(selectinload(Call.jobs)).order_by(Call.imported_at.desc(), Call.id.desc())
    stmt = auth.scope_calls(stmt, user)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Call.original_filename.ilike(like) | Call.external_call_id.ilike(like)
                          | Call.agent_ref.ilike(like))
    if agent:
        stmt = stmt.where(Call.agent_ref == agent)
    if team:
        stmt = stmt.where(Call.team_ref == team)
    if direction:
        stmt = stmt.where(Call.direction == direction)
    if moment:
        stmt = stmt.where(Call.id.in_(select(CallMoment.call_id).where(CallMoment.moment_id == moment)))
    if customer:
        stmt = stmt.where(Call.customer_ref == customer.strip())
    start, end = _parse_day(date_from), _parse_day(date_to, end=True)
    if start:
        stmt = stmt.where(Call.imported_at >= start)
    if end:
        stmt = stmt.where(Call.imported_at <= end)

    # Status, score and flags live outside the call row, so the rest is filtered in Python. Local
    # installs hold thousands of calls, not millions; this keeps one query and one code path.
    calls = list(db.scalars(stmt).all())
    current = [c.current_job_id for c in calls if c.current_job_id]
    spk, ana = _speakers_by_job(db, current), _latest_analyses(db, current)
    evals = latest_evaluations(db, current)
    flags = _flags_by_call(db, [c.id for c in calls])
    version_ids = {ev.scorecard_version_id for by_sc in evals.values() for ev in by_sc.values()}
    ev_names = dict(db.execute(select(ScorecardVersion.id, ScorecardVersion.name)
                               .where(ScorecardVersion.id.in_(version_ids))).all()) if version_ids else {}
    auto = _auto_scoring(db, {sid for by_sc in evals.values() for sid in by_sc})

    rows = []
    for c in calls:
        row = call_summary(c, spk.get(c.current_job_id), ana.get(c.current_job_id))
        row["qa_summary"] = [{"scorecard_id": sid, "name": ev_names.get(ev.scorecard_version_id, "?"),
                              "pct": scorecards.score(ev.items)["pct"], "auto": auto.get(sid, False)}
                             for sid, ev in sorted(evals.get(c.current_job_id, {}).items())]
        fl = flags.get(c.id, [])
        row["flags"] = [flag_dict(f) for f in fl if f.review_status == "open"]
        row["flag_count"] = len(row["flags"])
        row["max_severity"] = next((s for s in ("high", "medium", "low")
                                    if any(f["severity"] == s for f in row["flags"])), None)
        row["needs_review"] = bool(row["max_severity"] in ("high", "medium")
                                   or row["roles_state"] in ("none", "partial"))
        if user.role == "agent" and row.get("latest_job"):
            row["latest_job"]["config"] = None
            if row.get("analysis_job"):
                row["analysis_job"]["config"] = None
        rows.append(row)

    if status:
        rows = [r for r in rows if r["status"] == status]
    if category:
        rows = [r for r in rows if r["category"] == category]
    if sentiment:
        rows = [r for r in rows if r["sentiment"] == sentiment]
    if flag:
        rows = [r for r in rows if any(f["severity"] == flag for f in r["flags"])]
    if needs_review:
        rows = [r for r in rows if r["needs_review"]]
    if min_score is not None or max_score is not None:
        def pct_of(r):
            vals = [q["pct"] for q in r["qa_summary"] if q["pct"] is not None]
            return max(vals) if vals else None

        rows = [r for r in rows if pct_of(r) is not None
                and (min_score is None or pct_of(r) >= min_score)
                and (max_score is None or pct_of(r) <= max_score)]
    if sort == "oldest":
        rows.sort(key=lambda r: (r["imported_at"], r["id"]))
    elif sort == "score":
        rows.sort(key=lambda r: (next((q["pct"] for q in r["qa_summary"] if q["pct"] is not None), 101), r["id"]))
    elif sort == "duration":
        rows.sort(key=lambda r: -(r["duration_s"] or 0))
    elif sort == "flags":
        rows.sort(key=lambda r: (-(r["flag_count"] or 0), r["id"]))
    total = len(rows)
    page = rows[offset:offset + limit]
    if viewer_masked(db, user):
        for it in page:
            it["intent"] = redact(it["intent"]) if it.get("intent") else it.get("intent")
            it["customer_ref"] = mask_ref(it.get("customer_ref"))
    return {"total": total, "items": page}


@router.get("/calls/stats")
def call_stats(db: DB, user: AnyUser):
    """Headline numbers over every call this user can see, independent of search, filters and paging."""
    calls = db.scalars(auth.scope_calls(select(Call).options(selectinload(Call.jobs)), user)).all()
    current = [c.current_job_id for c in calls if c.current_job_id]
    spk = _speakers_by_job(db, current)
    processing = failed = roles = 0
    for c in calls:
        st = jobs.call_status(c)
        aj = jobs.latest_job(c, m.ANALYZE)
        if st not in FINISHED or (aj and aj.status not in FINISHED):
            processing += 1
        if st == m.FAILED:
            failed += 1
        speakers = spk.get(c.current_job_id, []) if c.current_job_id else []
        if speakers and roles_state(speakers) != "confirmed":
            roles += 1
    # Average per scorecard: different scorecards measure different things, so they're never blended.
    pcts: dict[int, list[float]] = {}
    for by_sc in latest_evaluations(db, current).values():
        for sid, ev in by_sc.items():
            p = scorecards.score(ev.items)["pct"]
            if p is not None:
                pcts.setdefault(sid, []).append(p)
    names = dict(db.execute(select(Scorecard.id, Scorecard.name).where(Scorecard.id.in_(pcts))).all()) if pcts else {}
    auto = _auto_scoring(db, set(pcts))
    qa = sorted(({"scorecard_id": sid, "name": names.get(sid, "?"), "auto": auto.get(sid, False),
                  "calls": len(v), "avg_pct": round(sum(v) / len(v), 1)} for sid, v in pcts.items()),
                key=lambda x: (not x["auto"], -x["calls"], x["name"]))
    return {"total": len(calls), "processing": processing, "failed": failed, "roles_to_confirm": roles, "qa": qa}


@router.post("/calls")
def upload_calls(
    db: DB,
    user: Manager,
    request: Request,
    files: Annotated[list[UploadFile], File(description="One or more recordings")],
    external_call_id: Annotated[str | None, Form()] = None,
    customer_ref: Annotated[str | None, Form()] = None,
    agent_ref: Annotated[str | None, Form()] = None,
    team_ref: Annotated[str | None, Form()] = None,
    direction: Annotated[str | None, Form()] = None,
):
    meta = {"external_call_id": external_call_id, "customer_ref": customer_ref, "agent_ref": agent_ref,
            "team_ref": team_ref, "direction": direction or None}
    results = []
    for f in files:
        name = Path(f.filename or "recording").name
        tmp = config.tmp_dir() / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
        try:
            with open(tmp, "wb") as out:
                shutil.copyfileobj(f.file, out, length=1 << 20)
            res = ingest_file(db, tmp, name, import_method="upload",
                              meta=meta if len(files) == 1 else {**meta, "external_call_id": None,
                                                                   "customer_ref": None},
                              move=True)
            results.append({"filename": name, "ok": True, "created": res.created, "call_id": res.call.id,
                            "message": res.message})
        except IngestError as e:
            results.append({"filename": name, "ok": False, "created": False, "call_id": None, "message": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    auth.record(db, request, "calls_uploaded", files=len(files), created=sum(1 for r in results if r["created"]))
    db.commit()
    return {"results": results}


@router.get("/calls/{call_id}")
def get_call(call_id: int, db: DB, user: AnyUser, request: Request, job_id: int | None = None,
             words: bool = False, reveal: bool = False):
    """Call with the transcript of its current job (or a specific job via ?job_id=).

    Under the privacy policy, personal data in the transcript and analysis is masked for some roles.
    Managers and admins may ask for the unmasked text (?reveal=true); that is logged."""
    call = _visible_call(db, call_id, user, request)
    mask = masked_for(user.role, get_policies(db).privacy.mask_for)
    if reveal and mask:
        if user.role == "agent":
            raise HTTPException(403, "Ask a manager to see personal data in this call.")
        auth.record(db, request, "transcript_revealed", target=f"call:{call.id}")
        mask = False
    auth.record(db, request, "call_viewed", target=f"call:{call.id}")
    db.commit()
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
    words_by_seg: dict[int, list[TranscriptWord]] = {}
    if words and jid:
        for w in db.scalars(select(TranscriptWord).where(TranscriptWord.job_id == jid)
                            .order_by(TranscriptWord.segment_id, TranscriptWord.idx)):
            words_by_seg.setdefault(w.segment_id, []).append(w)
    flags = db.scalars(select(CallFlag).where(CallFlag.call_id == call.id).order_by(CallFlag.id)).all()
    notes = db.scalars(select(CallNote).where(CallNote.call_id == call.id).order_by(CallNote.id)).all()
    full_cfg = user.role != "agent"
    out = {
        **call_summary(call, list(speakers) if jid == call.current_job_id else None, analysis),
        "legal_hold": call.legal_hold,
        "transcript_job_id": jid,
        "analysis": analysis_dict(analysis, basis) if analysis else None,
        "qa": qa_for_call(db, call, list(segments), basis, include_config=full_cfg) if jid == call.current_job_id else [],
        "talk_stats": stats,
        "jobs": [job_dict(j, include_config=full_cfg) for j in reversed(call.jobs)],
        "assets": [{"kind": a.kind, "format": a.format, "sample_rate": a.sample_rate, "channels": a.channels,
                    "size": a.size} for a in call.assets],
        "speakers": [speaker_dict(s) for s in speakers],
        "segments": [segment_dict(s, words_by_seg.get(s.id) if words else None) for s in segments],
        "flags": [flag_dict(f) for f in flags],
        "notes": [{"id": n.id, "text": n.text, "username": n.username, "created_at": iso(n.created_at)}
                  for n in notes],
        "moments": moments_mod.for_call(db, call.id),
        "case": cases_mod.summary(db, call),
        "masked": mask,
        "can_reveal": mask and user.role != "agent",
    }
    if mask:
        for seg in out["segments"]:
            seg["text"] = redact(seg["text"])
            if seg.get("words"):
                seg["words"] = None  # word-level text would leak what the masked line hides
        for sp in out["speakers"]:
            if sp.get("sample"):
                sp["sample"] = redact_deep(sp["sample"])
        if out["analysis"]:
            out["analysis"]["result"] = redact_deep(out["analysis"]["result"])
        for q in out["qa"]:
            for it in (q.get("evaluation") or {}).get("items", []):
                it["quote"] = redact(it["quote"]) if it.get("quote") else it.get("quote")
                it["ai"]["explanation"] = redact_deep(it["ai"].get("explanation"))
        for f in out["flags"]:
            f["explanation"] = redact(f["explanation"])
        out["customer_ref"] = mask_ref(out.get("customer_ref"))
        if out["case"]:
            out["case"]["customer_ref"] = mask_ref(out["case"].get("customer_ref"))
    return out


@router.get("/calls/{call_id}/audio")
def call_audio(call_id: int, db: DB, user: AnyUser, request: Request):
    """The original recording, with HTTP Range support for seeking."""
    call = _visible_call(db, call_id, user, request)
    rng = request.headers.get("range", "")
    # The player doesn't preload, so the first byte range is fetched when someone presses play
    # (once per playback, not on every seek).
    if not rng or rng.startswith("bytes=0-"):
        auth.record(db, request, "recording_played", target=f"call:{call.id}")
        db.commit()
    asset = next((a for a in call.assets if a.kind == "original"), None)
    if not asset:
        raise HTTPException(404, "No audio stored for this call")
    path = config.DATA_DIR / asset.path
    if not path.exists():
        raise HTTPException(410, "The audio file is missing from storage")
    return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
                        filename=call.original_filename, content_disposition_type="inline")


@router.post("/calls/{call_id}/reprocess")
def reprocess(call_id: int, db: DB, user: Manager, request: Request):
    """Run the pipeline again with the current settings. Earlier results are kept."""
    call = _call_or_404(db, call_id)
    try:
        job = jobs.enqueue(db, call, reason="reprocess")
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    auth.record(db, request, "call_reprocessed", target=f"call:{call.id}")
    db.commit()
    return job_dict(job)


@router.post("/calls/{call_id}/analyze")
def analyze(call_id: int, db: DB, user: Manager):
    """Run the conversation analysis again on the current transcript (e.g. after fixing roles)."""
    call = _call_or_404(db, call_id)
    try:
        job = jobs.enqueue_analysis(db, call, reason="manual")
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(job)


def _clean_name(v: str | None) -> str | None:
    v = (v or "").strip()
    return v[:200] or None


class PeoplePatch(BaseModel):
    """Who handled the call. Only the fields sent are changed; send null or "" to clear one."""
    agent_ref: str | None = None
    team_ref: str | None = None
    direction: Literal["inbound", "outbound"] | None = None
    legal_hold: bool | None = None


class BulkPeople(PeoplePatch):
    call_ids: list[int]


def _set_people(call: Call, body: PeoplePatch) -> None:
    for f in ("agent_ref", "team_ref", "direction"):
        if f in body.model_fields_set:
            setattr(call, f, _clean_name(getattr(body, f)))
    if "legal_hold" in body.model_fields_set and body.legal_hold is not None:
        call.legal_hold = body.legal_hold


@router.patch("/calls/{call_id}")
def set_call_people(call_id: int, body: PeoplePatch, db: DB, user: Manager, request: Request):
    call = _call_or_404(db, call_id)
    _set_people(call, body)
    auth.record(db, request, "call_agent_set", target=f"call:{call.id}", agent=call.agent_ref, team=call.team_ref,
                direction=call.direction, legal_hold=call.legal_hold)
    db.commit()
    return {"id": call.id, "agent_ref": call.agent_ref, "team_ref": call.team_ref, "direction": call.direction,
            "legal_hold": call.legal_hold}


@router.post("/calls/assign")
def assign_people(body: BulkPeople, db: DB, user: Manager, request: Request):
    """Set the agent and/or team on several calls at once."""
    if not body.call_ids or len(body.call_ids) > 1000:
        raise HTTPException(422, "Choose between 1 and 1000 calls.")
    calls = db.scalars(select(Call).where(Call.id.in_(body.call_ids))).all()
    for c in calls:
        _set_people(c, body)
    auth.record(db, request, "calls_agent_set", calls=len(calls),
                agent=_clean_name(body.agent_ref) if "agent_ref" in body.model_fields_set else None,
                team=_clean_name(body.team_ref) if "team_ref" in body.model_fields_set else None)
    db.commit()
    return {"updated": len(calls)}


class SpeakerPatch(BaseModel):
    role: Literal["agent", "customer", "other", "unknown"] | None = None
    display_name: str | None = Field(default=None, max_length=120)


@router.patch("/speakers/{speaker_id}")
def set_speaker_role(speaker_id: int, body: SpeakerPatch, db: DB, user: Manager):
    s = db.get(Speaker, speaker_id)
    if not s:
        raise HTTPException(404, "Speaker not found")
    if "role" in body.model_fields_set and body.role is not None:
        assert body.role in ROLES
        s.role = body.role
        s.role_source = "manual" if body.role != "unknown" else "none"
    if "display_name" in body.model_fields_set:
        # A name typed by a reviewer. Never guessed from the voice.
        s.display_name = (body.display_name or "").strip()[:120] or None
    db.commit()
    return speaker_dict(s)


class SegmentPatch(BaseModel):
    speaker_id: int


@router.patch("/segments/{segment_id}")
def set_segment_speaker(segment_id: int, body: SegmentPatch, db: DB, user: Manager):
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
def retry_job(job_id: int, db: DB, user: Manager):
    j = _job_or_404(db, job_id)
    try:
        jobs.retry(db, j)
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(j)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int, db: DB, user: Manager):
    j = _job_or_404(db, job_id)
    try:
        jobs.request_cancel(db, j)
    except jobs.JobStateError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return job_dict(j)
