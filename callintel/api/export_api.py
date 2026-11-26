"""Exports: CSV reports, transcript files, original recordings, and a local backup.

Everything is scoped the same way the rest of the API is (an agent only gets their own calls) and
every export is written to the activity log. Text exports redact personal data by default.
"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel import auth, config, jobs, scorecards
from callintel import models as m
from callintel.auth import Admin, AnyUser
from callintel.db import get_db
from callintel.models import (
    AuditEvent,
    Call,
    CallEvaluation,
    CallFlag,
    ScorecardCriterion,
    ScorecardVersion,
    Speaker,
    TranscriptSegment,
)
from callintel.redact import redact

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]


def _csv(rows: list[list[Any]], header: list[str]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="export.csv"'})


def _pct(v: float | None) -> str:
    return "" if v is None else f"{v:.1f}"


@router.get("/export/calls.csv")
def export_calls(db: DB, user: AnyUser, request: Request):
    calls = list(db.scalars(auth.scope_calls(select(Call).order_by(Call.imported_at.desc()), user)))
    ids = [c.id for c in calls]
    flags: dict[int, list[CallFlag]] = {}
    if ids:
        for f in db.scalars(select(CallFlag).where(CallFlag.call_id.in_(ids), CallFlag.review_status == "open")):
            flags.setdefault(f.call_id, []).append(f)
    rows = []
    for c in calls:
        rows.append([c.id, c.original_filename, c.imported_at.isoformat(timespec="seconds"), c.agent_ref or "",
                     c.team_ref or "", c.direction or "", f"{c.duration_s or 0:.1f}",
                     jobs.call_status(c), len(flags.get(c.id, [])),
                     "yes" if c.legal_hold else ""])
    auth.record(db, request, "export", what="calls.csv", rows=len(rows))
    db.commit()
    return _csv(rows, ["id", "filename", "imported_at", "agent", "team", "direction", "duration_s", "status",
                       "open_flags", "legal_hold"])


@router.get("/export/evaluations.csv")
def export_evaluations(db: DB, user: AnyUser, request: Request):
    calls = {c.id: c for c in db.scalars(auth.scope_calls(select(Call), user))}
    rows = []
    if calls:
        data = db.execute(select(CallEvaluation, ScorecardVersion.name, ScorecardVersion.version,
                                 ScorecardCriterion, m.CriterionEvaluation)
                          .join(ScorecardVersion, CallEvaluation.scorecard_version_id == ScorecardVersion.id)
                          .join(m.CriterionEvaluation, m.CriterionEvaluation.evaluation_id == CallEvaluation.id)
                          .join(ScorecardCriterion, m.CriterionEvaluation.criterion_id == ScorecardCriterion.id)
                          .where(CallEvaluation.call_id.in_(calls))
                          .order_by(CallEvaluation.call_id, CallEvaluation.id, m.CriterionEvaluation.position)).all()
        for ev, sc_name, ver, crit, item in data:
            status, points = scorecards.effective(item)
            call = calls[ev.call_id]
            rows.append([call.id, call.original_filename, call.agent_ref or "", sc_name, ver,
                         ev.created_at.isoformat(timespec="seconds"), crit.name, item.weight,
                         item.status, item.override_status or "", _pct(points),
                         (item.explanation or "")[:500], item.evidence or []])
    auth.record(db, request, "export", what="evaluations.csv", rows=len(rows))
    db.commit()
    return _csv(rows, ["call_id", "filename", "agent", "scorecard", "version", "scored_at", "criterion", "weight",
                       "ai_status", "reviewer_status", "points", "explanation", "evidence_lines"])


@router.get("/export/audit.csv")
def export_audit(db: DB, _: Admin, request: Request):
    rows = [[e.at.isoformat(timespec="seconds"), e.username or "", e.action, e.target or "",
             json.dumps(e.detail or {}, ensure_ascii=False), e.ip or ""]
            for e in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]
    auth.record(db, request, "export", what="audit.csv", rows=len(rows))
    db.commit()
    return _csv(rows, ["at", "user", "action", "target", "detail", "ip"])


# --- one call's transcript -----------------------------------------------------------------------

def _visible(db: Session, call_id: int, user, request: Request) -> Call:
    call = db.get(Call, call_id)
    if not call or not auth.can_see_call(user, call):
        raise HTTPException(404, "Call not found")
    return call


def _transcript_rows(db: Session, call: Call):
    jid = call.current_job_id
    if not jid:
        raise HTTPException(409, "This call has no transcript yet.")
    speakers = {s.id: s for s in db.scalars(select(Speaker).where(Speaker.job_id == jid))}
    segs = list(db.scalars(select(TranscriptSegment).where(TranscriptSegment.job_id == jid)
                           .order_by(TranscriptSegment.idx)))
    return speakers, segs


def _name(spk: Speaker | None) -> str:
    if not spk:
        return "Unknown"
    return spk.display_name or (spk.role.capitalize() if spk.role != "unknown" else spk.label)


def _srt_time(t: float) -> str:
    h, rem = divmod(max(0.0, t), 3600)
    mnt, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(mnt):02d}:{s:06.3f}".replace(".", ",")


def _vtt_time(t: float) -> str:
    return _srt_time(t).replace(",", ".")


@router.get("/calls/{call_id}/transcript.{fmt}")
def export_transcript(call_id: int, fmt: str, db: DB, user: AnyUser, request: Request, redact_pii: bool = True):
    call = _visible(db, call_id, user, request)
    speakers, segs = _transcript_rows(db, call)
    if fmt not in ("txt", "srt", "vtt", "json"):
        raise HTTPException(404, "Unknown format")
    auth.record(db, request, "transcript_exported", target=f"call:{call.id}", format=fmt, redacted=redact_pii)
    db.commit()

    def text(s: TranscriptSegment) -> str:
        return redact(s.text) if redact_pii else s.text

    if fmt == "json":
        payload = {"call_id": call.id, "filename": call.original_filename,
                   "agent": call.agent_ref, "team": call.team_ref, "duration_s": call.duration_s,
                   "speakers": [{"label": s.label, "name": _name(s), "role": s.role,
                                 "display_name": s.display_name} for s in speakers.values()],
                   "segments": [{"idx": s.idx, "start": s.start, "end": s.end, "speaker": _name(speakers.get(s.speaker_id)),
                                 "text": text(s)} for s in segs]}
        return Response(json.dumps(payload, ensure_ascii=False, indent=1), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="call-{call.id}.json"'})
    if fmt == "txt":
        body = "\n".join(f"[{int(s.start // 60):02d}:{int(s.start % 60):02d}] "
                         f"{_name(speakers.get(s.speaker_id))}: {text(s)}" for s in segs)
        return Response(body, media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="call-{call.id}.txt"'})
    if fmt == "srt":
        blocks = [f"{i}\n{_srt_time(s.start)} --> {_srt_time(s.end)}\n{_name(speakers.get(s.speaker_id))}: {text(s)}\n"
                  for i, s in enumerate(segs, 1)]
        return Response("\n".join(blocks), media_type="application/x-subrip",
                        headers={"Content-Disposition": f'attachment; filename="call-{call.id}.srt"'})
    blocks = ["WEBVTT\n"] + [f"{i}\n{_vtt_time(s.start)} --> {_vtt_time(s.end)}\n"
                             f"<v {_name(speakers.get(s.speaker_id))}>{text(s)}\n"
                             for i, s in enumerate(segs, 1)]
    return Response("\n".join(blocks), media_type="text/vtt",
                    headers={"Content-Disposition": f'attachment; filename="call-{call.id}.vtt"'})


@router.get("/calls/{call_id}/audio/download")
def download_audio(call_id: int, db: DB, user: AnyUser, request: Request):
    call = _visible(db, call_id, user, request)
    asset = next((a for a in call.assets if a.kind == "original"), None)
    if not asset:
        raise HTTPException(404, "No audio stored for this call")
    path = config.DATA_DIR / asset.path
    if not path.exists():
        raise HTTPException(410, "The audio file is missing from storage")
    auth.record(db, request, "recording_downloaded", target=f"call:{call.id}")
    db.commit()
    return FileResponse(path, media_type="application/octet-stream", filename=call.original_filename)


# --- backup --------------------------------------------------------------------------------------

@router.get("/system/backup")
def backup(db: DB, _: Admin, request: Request):
    """A zip of the database (consistent snapshot), recordings and job outputs, for safekeeping."""
    if not config.DB_URL.startswith("sqlite"):
        raise HTTPException(400, "Backup is only available for the local SQLite database.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    work = config.tmp_dir() / f"backup-{stamp}"
    work.mkdir(parents=True, exist_ok=True)
    db_path = Path(config.DB_URL.replace("sqlite:///", ""))
    snap = work / "callintel.db"
    with sqlite3.connect(db_path) as src, sqlite3.connect(snap) as dst:
        src.backup(dst)
    out = config.tmp_dir() / f"callintel-backup-{stamp}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(snap, "callintel.db")
        for sub in ("audio", "jobs"):
            base = config.DATA_DIR / sub
            if not base.exists():
                continue
            for p in base.rglob("*"):
                if p.is_file():
                    z.write(p, str(p.relative_to(config.DATA_DIR)))
    auth.record(db, request, "backup_created", bytes=out.stat().st_size)
    db.commit()
    return FileResponse(out, media_type="application/zip", filename=out.name)
