"""DB-backed processing queue shared by the API (enqueue/retry/cancel) and the worker (claim/advance)."""
from __future__ import annotations

import os
from datetime import timedelta

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from callintel import models as m
from callintel.models import ProcessingJob, utcnow
from callintel.settings import get_processing

STALE_AFTER = timedelta(minutes=2)  # worker heartbeats every ~10 s while busy


class JobStateError(Exception):
    pass


def _conflict(db: Session, call_id: int, kind: str, scorecard_version_id: int | None = None,
              exclude: int | None = None) -> ProcessingJob | None:
    """An active job that a new job of this kind would clash with.

    A transcription replaces the transcript, so it excludes every other job on the call. Analysis and
    evaluations only read the transcript: they can queue together, but not behind a transcription and
    not twice for the same thing.
    """
    stmt = select(ProcessingJob).where(ProcessingJob.call_id == call_id,
                                       ProcessingJob.status.in_((m.QUEUED, *m.RUNNING_STATES)))
    if exclude is not None:
        stmt = stmt.where(ProcessingJob.id != exclude)
    for job in db.scalars(stmt):
        if kind == m.TRANSCRIBE or job.kind == m.TRANSCRIBE:
            return job
        if job.kind == kind and (kind != m.EVALUATE or _same_scorecard(db, job.scorecard_version_id,
                                                                       scorecard_version_id)):
            return job
    return None


def _same_scorecard(db: Session, a: int | None, b: int | None) -> bool:
    if a is None or b is None:
        return a == b
    va, vb = db.get(m.ScorecardVersion, a), db.get(m.ScorecardVersion, b)
    return bool(va and vb and va.scorecard_id == vb.scorecard_id)


_BUSY = {m.TRANSCRIBE: "This call already has a job waiting or running.",
         m.ANALYZE: "This call is being transcribed or analysed already.",
         m.EVALUATE: "This call is being transcribed, or already being scored with this scorecard."}


def enqueue(db: Session, call: m.Call, reason: str = "import") -> ProcessingJob:
    """Queue a transcription run with a snapshot of the current settings."""
    if _conflict(db, call.id, m.TRANSCRIBE):
        raise JobStateError(_BUSY[m.TRANSCRIBE])
    job = ProcessingJob(call_id=call.id, kind=m.TRANSCRIBE, reason=reason, status=m.QUEUED,
                        config=get_processing(db).model_dump(), stage_log=[])
    db.add(job)
    db.flush()
    return job


def enqueue_analysis(db: Session, call: m.Call, reason: str = "manual") -> ProcessingJob:
    """Queue an LLM analysis of the call's current transcript."""
    return _enqueue_reader(db, call, m.ANALYZE, reason)


def enqueue_evaluation(db: Session, call: m.Call, scorecard_version_id: int, reason: str = "manual") -> ProcessingJob:
    """Queue a QA evaluation of the call's current transcript against one scorecard version."""
    return _enqueue_reader(db, call, m.EVALUATE, reason, scorecard_version_id)


def _enqueue_reader(db: Session, call: m.Call, kind: str, reason: str,
                    scorecard_version_id: int | None = None) -> ProcessingJob:
    if not call.current_job_id:
        raise JobStateError("This call has no transcript yet.")
    if _conflict(db, call.id, kind, scorecard_version_id):
        raise JobStateError(_BUSY[kind])
    job = ProcessingJob(call_id=call.id, kind=kind, reason=reason, status=m.QUEUED,
                        source_job_id=call.current_job_id, scorecard_version_id=scorecard_version_id,
                        config=get_processing(db).model_dump(), stage_log=[])
    db.add(job)
    db.flush()
    return job


def retry(db: Session, job: ProcessingJob) -> ProcessingJob:
    """Run a failed/cancelled job again, with the *current* settings (a failure is often a setting).
    An evaluation keeps its scorecard version."""
    if job.status not in (m.FAILED, m.CANCELLED):
        raise JobStateError("Only failed or cancelled jobs can be retried.")
    if _conflict(db, job.call_id, job.kind, job.scorecard_version_id, exclude=job.id):
        raise JobStateError(_BUSY[job.kind])
    if job.kind != m.TRANSCRIBE:
        if not job.call.current_job_id:
            raise JobStateError("This call has no transcript.")
        job.source_job_id = job.call.current_job_id  # work on the transcript shown now
    job.config = get_processing(db).model_dump()
    job.status, job.error, job.progress, job.cancel_requested = m.QUEUED, None, None, False
    job.started_at = job.finished_at = job.worker_pid = job.heartbeat_at = None
    job.stage_log = []
    return job


def request_cancel(db: Session, job: ProcessingJob) -> ProcessingJob:
    if job.status == m.QUEUED:
        job.status, job.finished_at = m.CANCELLED, utcnow()
    elif job.status in m.RUNNING_STATES:
        job.cancel_requested = True  # worker stops at the next stage boundary
    else:
        raise JobStateError(f"A {job.status} job cannot be cancelled.")
    return job


def claim_next(db: Session) -> int | None:
    """Atomically move the oldest queued job to 'validating' for this process. Returns its id."""
    now = utcnow()
    row = db.execute(text(
        "UPDATE processing_jobs SET status=:st, worker_pid=:pid, started_at=:now, heartbeat_at=:now, "
        "updated_at=:now, attempts=attempts+1, progress=NULL, error=NULL "
        "WHERE id = (SELECT id FROM processing_jobs WHERE status='queued' ORDER BY id LIMIT 1) "
        "AND status='queued' RETURNING id"), {"st": m.VALIDATING, "pid": os.getpid(), "now": now}).first()
    db.commit()
    return row[0] if row else None


def recover_interrupted(db: Session, force: bool = False) -> list[int]:
    """Put jobs that were running when a worker died back in the queue.

    force=True (used when the app starts its own worker) requeues every running job, since
    no other worker can own it. Otherwise only jobs whose worker is gone or silent are requeued.
    """
    stuck = db.scalars(select(ProcessingJob).where(ProcessingJob.status.in_(m.RUNNING_STATES))).all()
    requeued = []
    for job in stuck:
        stale = job.heartbeat_at is None or utcnow() - job.heartbeat_at > STALE_AFTER
        if force or stale or not _pid_alive(job.worker_pid):
            prior = job.status
            job.status, job.worker_pid, job.progress = m.QUEUED, None, None
            job.stage_log = [*job.stage_log, {"stage": "requeued", "at": utcnow().isoformat(),
                                              "note": f"interrupted during {prior}"}]
            if job.cancel_requested:
                job.status, job.finished_at = m.CANCELLED, utcnow()
            requeued.append(job.id)
    db.commit()
    return requeued


def heartbeat(db: Session, job_id: int, progress: float | None = None) -> bool:
    """Returns True if cancellation was requested."""
    vals = {"heartbeat_at": utcnow(), "updated_at": utcnow()}
    if progress is not None:
        vals["progress"] = progress
    db.execute(update(ProcessingJob).where(ProcessingJob.id == job_id).values(**vals))
    db.commit()
    return bool(db.scalar(select(ProcessingJob.cancel_requested).where(ProcessingJob.id == job_id)))


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:  # Windows raises OSError for unknown pids
        return False
    return True


def latest_job(call: m.Call, kind: str = m.TRANSCRIBE) -> ProcessingJob | None:
    return next((j for j in reversed(call.jobs) if j.kind == kind), None)


def call_status(call: m.Call) -> str:
    """Processing status for a call: its latest transcription job's state ('not_processed' if none).
    Analysis has its own status (latest_job(call, ANALYZE)), so a failed analysis never hides a transcript."""
    j = latest_job(call)
    return j.status if j else "not_processed"
