"""Scheduled housekeeping: apply retention policy and keep the data folder from growing forever.

Retention is off by default. When set, old audio is deleted first (the cheapest thing to drop),
then old transcripts. Calls on legal hold are never touched. Every purge is written to the
activity log with counts.
"""
from __future__ import annotations

import logging
import shutil
import threading
from datetime import timedelta

from sqlalchemy import delete, select

from callintel import config
from callintel.db import SessionLocal
from callintel.models import AudioAsset, AuditEvent, Call, CallFlag, ProcessingJob, utcnow
from callintel.settings import get_policies

log = logging.getLogger("callintel.maintenance")
TICK_SECONDS = 3600


def purge_expired(db, now=None) -> dict[str, int]:
    """Delete audio/transcripts past the configured age. Returns counts for the audit log."""
    now = now or utcnow()
    pol = get_policies(db).retention
    out = {"audio": 0, "transcripts": 0}
    if pol.audio_days:
        cutoff = now - timedelta(days=pol.audio_days)
        calls = list(db.scalars(select(Call).where(Call.imported_at < cutoff, Call.legal_hold.is_(False))))
        for c in calls:
            folder = config.audio_dir(c.id)
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
            db.execute(delete(AudioAsset).where(AudioAsset.call_id == c.id))
            out["audio"] += 1
    if pol.transcript_days:
        cutoff = now - timedelta(days=pol.transcript_days)
        calls = list(db.scalars(select(Call).where(Call.imported_at < cutoff, Call.legal_hold.is_(False),
                                                 Call.current_job_id.is_not(None))))
        if calls:
            ids = [c.id for c in calls]
            # Deleting jobs cascades to speakers, segments, words, turns, analyses and evaluations.
            db.execute(delete(ProcessingJob).where(ProcessingJob.call_id.in_(ids)))
            db.execute(delete(CallFlag).where(CallFlag.call_id.in_(ids)))
            for c in calls:
                c.current_job_id = None
            out["transcripts"] = len(ids)
    if out["audio"] or out["transcripts"]:
        db.add(AuditEvent(at=now, username="system", action="retention_purged", detail=out))
        log.info("retention purged %s", out)
    db.commit()
    return out


class Maintenance(threading.Thread):
    """Runs a purge at startup and then hourly while the app is up."""

    def __init__(self) -> None:
        super().__init__(name="callintel-maintenance", daemon=True)
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                with SessionLocal() as db:
                    purge_expired(db)
            except Exception:  # never let housekeeping take the app down
                log.exception("retention run failed")
            self.stop.wait(TICK_SECONDS)


__all__ = ["Maintenance", "purge_expired", "TICK_SECONDS"]
