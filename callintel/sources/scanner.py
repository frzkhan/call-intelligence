"""Polls enabled sources and imports new, finished recordings."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from callintel.db import SessionLocal
from callintel.ingest import IngestError, ingest_file
from callintel.models import AudioSource, AudioSourceItem, utcnow
from callintel.sources.base import SourceError
from callintel.sources.registry import get_connector

log = logging.getLogger("callintel.sources")

# A file seen for the first time is imported straight away only if it hasn't changed for this
# long; otherwise we wait until a later scan finds the same size and mtime (still being copied).
SETTLED_AGE_SECONDS = 30


def scan_source(db: Session, source: AudioSource) -> dict[str, int]:
    """One pass over a source. Returns counts for display."""
    counts = {"seen": 0, "imported": 0, "duplicate": 0, "waiting": 0, "error": 0}
    try:
        conn = get_connector(source.type)(source.config)
        recs = list(conn.scan())
    except (SourceError, KeyError, ValueError, OSError) as e:
        source.last_error, source.last_scan_at = str(e), utcnow()
        db.commit()
        raise SourceError(str(e)) from e

    known = {i.external_id: i for i in db.scalars(select(AudioSourceItem).where(AudioSourceItem.source_id == source.id))}
    now = time.time()
    for rec in recs:
        counts["seen"] += 1
        item = known.get(rec.external_id)
        if item and item.status in ("imported", "duplicate", "error") and (item.size, item.mtime) == (rec.size, rec.mtime):
            continue  # nothing new
        unchanged = item is not None and (item.size, item.mtime) == (rec.size, rec.mtime)
        settled = rec.mtime is not None and now - rec.mtime >= SETTLED_AGE_SECONDS
        if item is None:
            item = AudioSourceItem(source_id=source.id, external_id=rec.external_id, size=rec.size,
                                   mtime=rec.mtime, status="waiting")
            db.add(item)
        elif not unchanged:
            item.size, item.mtime, item.status, item.error = rec.size, rec.mtime, "waiting", None
        if not (unchanged or settled):
            counts["waiting"] += 1
            db.commit()
            continue
        try:
            with conn.open_local(rec) as path:
                res = ingest_file(db, path, rec.filename, import_method="source", source_id=source.id,
                                  meta=rec.metadata)
            item.call_id = res.call.id
            item.status = "imported" if res.created else "duplicate"
            item.error = None
            counts[item.status] += 1
            if res.created:
                log.info("source %s: imported %s as call %s", source.name, rec.filename, res.call.id)
        except IngestError as e:
            item.status, item.error = "error", str(e)
            counts["error"] += 1
        except OSError as e:
            item.status, item.error = "waiting", f"Could not read file yet: {e}"
            counts["waiting"] += 1
        db.add(item)
        db.commit()

    source.last_error, source.last_scan_at = None, utcnow()
    db.commit()
    return counts


class SourceScanner:
    """Background thread in the API process; checks each enabled source on its own interval."""

    def __init__(self, tick_seconds: float = 2.0):
        self.tick = tick_seconds
        self.stop = threading.Event()
        self.lock = threading.Lock()  # serialise with manual "scan now"
        self._thread = threading.Thread(target=self._run, name="source-scanner", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self.stop.wait(self.tick):
            try:
                with SessionLocal() as db:
                    for src in db.scalars(select(AudioSource).where(AudioSource.enabled.is_(True))).all():
                        interval = int((src.config or {}).get("poll_seconds", 15))
                        if src.last_scan_at and utcnow() - src.last_scan_at < timedelta(seconds=interval):
                            continue
                        with self.lock:
                            try:
                                scan_source(db, src)
                            except SourceError as e:
                                log.warning("source %s: %s", src.name, e)
            except Exception:
                log.exception("source scanner error")
