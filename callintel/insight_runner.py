"""Answers saved insight questions one at a time, in a daemon thread of the server process.

The heavy work is HTTP calls to the local Ollama server, so no models are loaded here.
"""
from __future__ import annotations

import logging
import threading

from sqlalchemy import text, update

from callintel import insights
from callintel.db import SessionLocal
from callintel.models import InsightRun, utcnow
from callintel.pipeline.analyze import AnalysisError, chat_json
from callintel.settings import get_processing

log = logging.getLogger("callintel.insights")


def make_llm(db):
    s = get_processing(db).analysis
    if not s.enabled:
        return None, s

    def llm(messages, schema):
        return chat_json(s.base_url, s.model, messages, schema, s.max_context, s.timeout_s).obj

    return llm, s


class InsightRunner(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="insights", daemon=True)
        self.wake = threading.Event()
        self.stop = threading.Event()

    def run(self) -> None:
        with SessionLocal() as db:
            db.execute(update(InsightRun).where(InsightRun.status == "running").values(
                status="failed", error="Interrupted by a restart. Ask the question again.", finished_at=utcnow()))
            db.commit()
        while not self.stop.is_set():
            try:
                if not self._one():
                    self.wake.wait(2)
                    self.wake.clear()
            except Exception:  # keep the thread alive
                log.exception("insight runner error")
                self.stop.wait(5)

    def _one(self) -> bool:
        with SessionLocal() as db:
            row = db.execute(text(
                "UPDATE insight_runs SET status='running', started_at=:now, updated_at=:now "
                "WHERE id = (SELECT id FROM insight_runs WHERE status='queued' ORDER BY id LIMIT 1) "
                "AND status='queued' RETURNING id"), {"now": utcnow()}).first()
            db.commit()
            if not row:
                return False
            run = db.get(InsightRun, row[0])
            llm, s = make_llm(db)
            run.model = s.model if llm else None
            db.commit()
            log.info("insight %s: %s", run.id, run.question)
            try:
                insights.execute_run(db, run, llm, s.output_language)
            except AnalysisError as e:
                run.status, run.error = "failed", str(e)
                db.commit()
            return True
