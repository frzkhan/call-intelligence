"""Long-lived processing worker: claims queued jobs and runs the speech pipeline on them.

Runs as its own process (started by `callintel serve`, or alone with `callintel worker`) so model
inference never blocks the API, and models stay loaded between calls.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import threading
import traceback
from pathlib import Path

from callintel import config

# Before any model library is imported: processing must never reach the internet.
if not config.ALLOW_MODEL_DOWNLOADS:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from sqlalchemy import delete, select, update

from callintel import jobs, rules, scorecards
from callintel import models as m
from callintel.db import SessionLocal
from callintel.metrics import talk_stats
from callintel.models import (
    AudioAsset,
    CallAnalysis,
    CallEvaluation,
    CallFlag,
    CriterionEvaluation,
    ProcessingJob,
    ScorecardVersion,
    Speaker,
    SpeakerTurn,
    TranscriptSegment,
    TranscriptWord,
    utcnow,
)
from callintel.pipeline.analyze import PROMPT_VERSION, AnalysisError, Line, OllamaAnalyzer, basis_fingerprint
from callintel.pipeline.audio import AudioError
from callintel.pipeline.evaluate import PROMPT_VERSION as EVAL_PROMPT_VERSION
from callintel.pipeline.evaluate import Criterion, EvalRun, OllamaEvaluator
from callintel.pipeline.run import ModelCache, PipelineResult, run_pipeline, write_raw_outputs
from callintel.settings import AnalysisSettings, get_policies, get_processing

log = logging.getLogger("callintel.worker")
HEARTBEAT_SECONDS = 10


class Cancelled(Exception):
    pass


class Worker:
    def __init__(self, poll_seconds: float = 1.5):
        self.poll_seconds = poll_seconds
        self.models = ModelCache()
        self.stop = threading.Event()

    def run(self, once: bool = False, force_recover: bool = False) -> None:
        with SessionLocal() as db:
            requeued = jobs.recover_interrupted(db, force=force_recover)
        if requeued:
            log.info("requeued interrupted jobs: %s", requeued)
        log.info("worker ready (pid %s, offline=%s)", os.getpid(), not config.ALLOW_MODEL_DOWNLOADS)
        while not self.stop.is_set():
            with SessionLocal() as db:
                job_id = jobs.claim_next(db)
            if job_id is None:
                if once:
                    return
                self.stop.wait(self.poll_seconds)
                continue
            self.process(job_id)

    # ------------------------------------------------------------------
    def process(self, job_id: int) -> None:
        db = SessionLocal()
        job = db.get(ProcessingJob, job_id)
        call = job.call
        original = next(a for a in call.assets if a.kind == "original")
        log.info("job %s: call %s (%s), attempt %s", job.id, call.id, call.original_filename, job.attempts)

        progress: dict[str, float | None] = {"value": None}
        cancel = threading.Event()
        done = threading.Event()

        def beat() -> None:
            with SessionLocal() as hb:
                while not done.wait(HEARTBEAT_SECONDS):
                    try:
                        if jobs.heartbeat(hb, job_id, progress["value"]):
                            cancel.set()
                    except Exception:  # never let the heartbeat kill the job
                        log.exception("heartbeat failed")

        hb_thread = threading.Thread(target=beat, daemon=True)
        hb_thread.start()

        def on_stage(stage: str) -> None:
            db.refresh(job)
            if cancel.is_set() or job.cancel_requested:
                raise Cancelled()
            _log_stage(job, stage)
            job.status, job.progress, job.heartbeat_at = stage, None, utcnow()
            progress["value"] = None
            db.commit()
            log.info("job %s: %s", job_id, stage)

        def on_progress(p: float) -> None:
            progress["value"] = round(p, 3)

        out_dir = config.job_dir(job_id)
        try:
            if job.kind == m.TRANSCRIBE:
                self._transcribe(db, job, original, on_stage, on_progress, out_dir)
            elif job.kind == m.ANALYZE:
                self._analyze(db, job, on_stage, out_dir)
            elif job.kind == m.EVALUATE:
                self._evaluate(db, job, on_stage, out_dir)
            else:
                raise AnalysisError(f"Unknown job type “{job.kind}”.")
        except Cancelled:
            db.rollback()
            _finish(db, job_id, m.CANCELLED, "Cancelled by user.")
            log.info("job %s: cancelled", job_id)
        except (AudioError, AnalysisError) as e:
            db.rollback()
            _finish(db, job_id, m.FAILED, str(e))
            log.warning("job %s failed: %s", job_id, e)
        except Exception as e:  # model/runtime errors: keep details for the admin
            db.rollback()
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
            _finish(db, job_id, m.FAILED, _explain(e, job.config))
            log.exception("job %s failed", job_id)
        finally:
            done.set()
            hb_thread.join(timeout=2)
            db.close()

    def _transcribe(self, db, job: ProcessingJob, original: AudioAsset, on_stage, on_progress, out_dir: Path) -> None:
        call = job.call
        speech_wav = config.audio_dir(call.id) / "speech_16k.wav"
        res = run_pipeline(config.DATA_DIR / original.path, speech_wav, job.config, self.models,
                           on_stage, on_progress)
        db.refresh(job)
        if job.cancel_requested:
            raise Cancelled()
        write_raw_outputs(res, out_dir)
        _persist(db, job, res, speech_wav)
        log.info("job %s: completed, %d utterances, %d speakers", job.id, len(res.utterances),
                 len(res.speech_seconds))

    def _analyze(self, db, job: ProcessingJob, on_stage, out_dir: Path) -> None:
        """LLM analysis of the transcript produced by job.source_job_id."""
        on_stage(m.ANALYZING)
        cfg = AnalysisSettings.model_validate((job.config or {}).get("analysis") or {})
        src = job.source_job_id
        speakers, lines = _transcript(db, job)
        if not lines:
            _skip(db, job, "There is no speech in the transcript to analyse.")
            return
        call = job.call
        analyzer = OllamaAnalyzer(cfg.base_url, cfg.model, cfg.output_language, cfg.max_context, cfg.timeout_s)
        run = analyzer.analyze(lines, {"duration_s": call.duration_s, "direction": call.direction})
        db.refresh(job)
        if job.cancel_requested:
            raise Cancelled()

        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "analysis_request.json").write_text(
            json.dumps({"model": cfg.model, "messages": run.messages}, ensure_ascii=False, indent=1), encoding="utf-8")
        (out_dir / "analysis_raw.json").write_text(run.raw, encoding="utf-8")
        (out_dir / "analysis.json").write_text(json.dumps(run.result, ensure_ascii=False, indent=1), encoding="utf-8")

        roles = _apply_role_suggestions(db, list(speakers.values()), run.result["speaker_roles"])
        basis = basis_fingerprint(roles, [ln.speaker for ln in lines])
        db.add(CallAnalysis(job_id=job.id, call_id=call.id, transcript_job_id=src, model=cfg.model,
                            prompt_version=PROMPT_VERSION, result=run.result, basis=basis))
        _refresh_flags(db, job, call, list(speakers.values()), _segments(db, src), analysis=run.result)
        _close_stage(job)
        job.status, job.progress, job.finished_at, job.worker_pid = m.COMPLETED, 1.0, utcnow(), None
        job.result_meta = run.stats
        db.commit()
        log.info("job %s: analysis done in %ss (%s prompt tokens)", job.id, run.stats["seconds"],
                 run.stats["prompt_tokens"])

    def _evaluate(self, db, job: ProcessingJob, on_stage, out_dir: Path) -> None:
        """Score the transcript of job.source_job_id against one scorecard version."""
        on_stage(m.EVALUATING)
        cfg = AnalysisSettings.model_validate((job.config or {}).get("analysis") or {})
        version = db.get(ScorecardVersion, job.scorecard_version_id) if job.scorecard_version_id else None
        if version is None:
            raise AnalysisError("The scorecard for this evaluation no longer exists.")
        speakers, lines = _transcript(db, job)
        if not lines:
            _skip(db, job, "There is no speech in the transcript to score.")
            return
        criteria = [Criterion(c.key, c.name, c.weight, c.instructions) for c in version.criteria
                    if c.kind != "rule"]
        llm_criteria = criteria
        call = job.call
        segs = _segments(db, job.source_job_id)
        stats = talk_stats(call.duration_s, [(s.speaker_id, s.start, s.end) for s in segs], None)
        rule_lines = _rule_lines(segs, speakers)
        computed = {c.id: rules.evaluate_rule(c.rule, rule_lines, call.duration_s, stats)
                    for c in version.criteria if c.kind == "rule"}
        if llm_criteria:
            evaluator = OllamaEvaluator(cfg.base_url, cfg.model, cfg.output_language, cfg.max_context, cfg.timeout_s)
            run = evaluator.evaluate(lines, {"duration_s": call.duration_s, "direction": call.direction},
                                     llm_criteria)
        else:
            # Every criterion is a code rule: no model needed at all.
            run = EvalRun(items=[], raw="{}", messages=[], stats={"model": "rules", "seconds": 0.0,
                                                                  "prompt_tokens": 0, "output_tokens": 0})
        by_key = {it["key"]: it for it in run.items}
        ordered = []
        for c in version.criteria:
            if c.kind == "rule":
                ordered.append({"key": c.key, **computed[c.id]})
            else:
                ordered.append(by_key.get(c.key) or {
                    "key": c.key, "status": "uncertain", "confidence": "low", "evidence": [],
                    "explanation": "The model gave no judgment for this criterion."})
        run.items = ordered
        db.refresh(job)
        if job.cancel_requested:
            raise Cancelled()

        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "evaluation_request.json").write_text(
            json.dumps({"model": cfg.model, "scorecard_version_id": version.id, "messages": run.messages},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        (out_dir / "evaluation_raw.json").write_text(run.raw, encoding="utf-8")
        (out_dir / "evaluation.json").write_text(json.dumps(run.items, ensure_ascii=False, indent=1), encoding="utf-8")

        basis = basis_fingerprint({s.label: s.role for s in speakers.values()}, [ln.speaker for ln in lines])
        ev = CallEvaluation(job_id=job.id, call_id=call.id, transcript_job_id=job.source_job_id,
                            scorecard_version_id=version.id,
                            model=cfg.model if llm_criteria else "rules",
                            prompt_version=EVAL_PROMPT_VERSION, basis=basis)
        db.add(ev)
        db.flush()
        for pos, (c, it) in enumerate(zip(version.criteria, run.items, strict=True)):
            db.add(CriterionEvaluation(evaluation_id=ev.id, criterion_id=c.id, position=pos, weight=c.weight,
                                       status=it["status"], explanation=it["explanation"], evidence=it["evidence"],
                                       confidence=it["confidence"]))
        _close_stage(job)
        job.status, job.progress, job.finished_at, job.worker_pid = m.COMPLETED, 1.0, utcnow(), None
        job.result_meta = run.stats
        db.commit()
        log.info("job %s: evaluation done in %ss", job.id, run.stats["seconds"])


def _transcript(db, job: ProcessingJob) -> tuple[dict[int, Speaker], list[Line]]:
    src = job.source_job_id
    if src is None:
        raise AnalysisError("The transcript for this job no longer exists. Run it again from the call page.")
    speakers = {s.id: s for s in db.scalars(select(Speaker).where(Speaker.job_id == src))}
    segs = db.scalars(select(TranscriptSegment).where(TranscriptSegment.job_id == src)
                      .order_by(TranscriptSegment.idx)).all()

    def line(seg: TranscriptSegment) -> Line:
        spk = speakers.get(seg.speaker_id)
        return Line(speaker=spk.label if spk else "UNKNOWN", role=spk.role if spk else "unknown",
                    role_source=spk.role_source if spk else "none", text=seg.text)

    return speakers, [line(sg) for sg in segs]


def _segments(db, job_id: int | None) -> list[TranscriptSegment]:
    if job_id is None:
        return []
    return list(db.scalars(select(TranscriptSegment).where(TranscriptSegment.job_id == job_id)
                           .order_by(TranscriptSegment.idx)))


def _rule_lines(segments: list[TranscriptSegment],
                speakers: dict[int, Speaker] | list[Speaker]) -> list[rules.Line]:
    by_id = dict(speakers) if isinstance(speakers, dict) else {s.id: s for s in speakers}
    out = []
    for seg in segments:
        spk = by_id.get(seg.speaker_id) if seg.speaker_id is not None else None
        out.append(rules.Line(idx=seg.idx, start=seg.start, end=seg.end, text=seg.text,
                              role=spk.role if spk else "unknown",
                              speaker=spk.label if spk else "UNKNOWN",
                              speaker_id=seg.speaker_id))
    return out


def _refresh_flags(db, job: ProcessingJob, call, speakers, segments: list[TranscriptSegment],
                   resolution_status: str | None = None, analysis: dict | None = None) -> None:
    """Recompute deterministic flags. Reviewed flags are kept; open rule flags are replaced."""
    from callintel import moments
    moments.refresh_call(db, call)
    pol = get_policies(db).flags
    db.execute(delete(CallFlag).where(CallFlag.call_id == call.id, CallFlag.source == "rule",
                                      CallFlag.review_status == "open"))
    if not pol.enabled or not segments:
        return
    stats = talk_stats(call.duration_s, [(s.speaker_id, s.start, s.end) for s in segments], None)
    findings = rules.detect_flags(_rule_lines(segments, speakers), call.duration_s, stats, pol,
                                  resolution_status, analysis)
    for f in findings:
        db.add(CallFlag(call_id=call.id, job_id=job.id, type=f.type, severity=f.severity,
                        explanation=f.explanation, evidence=f.evidence, confidence=f.confidence,
                        source=f.source))
    db.flush()


def _skip(db, job: ProcessingJob, why: str) -> None:
    _close_stage(job)
    job.status, job.progress, job.finished_at, job.worker_pid = m.COMPLETED, 1.0, utcnow(), None
    job.result_meta = {"skipped": why}
    db.commit()


def _apply_role_suggestions(db, speakers: list[Speaker], suggestions: list[dict]) -> dict[str, str]:
    """Fill in roles nobody has set yet with the model's suggestion (role_source 'heuristic').
    Never touches a role a reviewer set, even one set while the analysis was running.
    Returns label -> role as it stands afterwards (for the out-of-date fingerprint)."""
    by_label = {s.label: s for s in speakers}
    sugg = {x["speaker"]: x["role"] for x in suggestions if x["speaker"] in by_label and x["role"] != "unknown"}
    sugg = {k: v for k, v in sugg.items() if by_label[k].role == "unknown"}
    if len(speakers) == 2:
        # With two voices, only suggest if the result (with any roles already set) is one agent, one customer.
        final = {s.label: sugg.get(s.label, s.role) for s in speakers}
        if sorted(final.values()) != ["agent", "customer"]:
            sugg = {}
    for label, role in sugg.items():
        db.execute(update(Speaker).where(Speaker.id == by_label[label].id, Speaker.role == "unknown")
                   .values(role=role, role_source="heuristic", updated_at=utcnow()))
    db.flush()
    for s in speakers:
        db.refresh(s)
    return {s.label: s.role for s in speakers}


def _explain(e: Exception, cfg: dict) -> str:
    """Turn common runtime failures into a message a manager can act on."""
    text = f"{type(e).__name__}: {e}"
    missing_model = type(e).__name__ in ("LocalEntryNotFoundError", "RepositoryNotFoundError", "GatedRepoError") \
        or "outgoing traffic has been disabled" in str(e) or "Could not load the diarization model" in str(e)
    if missing_model:
        asr = cfg.get("asr", {})
        return (f"A required model is not installed on this computer (speech model '{asr.get('model')}' via "
                f"{asr.get('backend')}, or the speaker model). Check Settings → System, pick an installed model, "
                f"or ask an administrator to download it once. Details: {text[:300]}")
    return text


def _log_stage(job: ProcessingJob, stage: str) -> None:
    now = utcnow().isoformat()
    log_ = [dict(e) for e in (job.stage_log or [])]
    if log_ and "ended_at" in log_[-1] and log_[-1]["ended_at"] is None:
        log_[-1]["ended_at"] = now
    log_.append({"stage": stage, "started_at": now, "ended_at": None})
    job.stage_log = log_


def _finish(db, job_id: int, status: str, error: str | None) -> None:
    job = db.get(ProcessingJob, job_id)
    _close_stage(job)
    job.status, job.error, job.finished_at, job.worker_pid = status, error, utcnow(), None
    db.commit()


def _close_stage(job: ProcessingJob) -> None:
    log_ = [dict(e) for e in (job.stage_log or [])]
    if log_ and log_[-1].get("ended_at", "x") is None:
        log_[-1]["ended_at"] = utcnow().isoformat()
    job.stage_log = log_


def _persist(db, job: ProcessingJob, res: PipelineResult, speech_wav: Path) -> None:
    """Write all derived rows for this job in one transaction."""
    call = job.call
    labels = sorted({t.speaker for t in res.turns_full} | {u.speaker for u in res.utterances})
    speakers = {lab: Speaker(job_id=job.id, call_id=call.id, label=lab,
                             role_source=res.speaker_sources.get(lab, "none"),
                             speech_seconds=round(res.speech_seconds.get(lab, 0.0), 2)) for lab in labels}
    db.add_all(speakers.values())
    db.flush()

    for t in res.turns_full:
        db.add(SpeakerTurn(job_id=job.id, speaker_id=speakers[t.speaker].id, start=t.start, end=t.end))

    segs = []
    for i, u in enumerate(res.utterances):
        sid = speakers[u.speaker].id
        segs.append(TranscriptSegment(job_id=job.id, call_id=call.id, idx=i, start=round(u.start, 3),
                                      end=round(u.end, 3), text=u.text, confidence=u.confidence,
                                      speaker_id_original=sid, speaker_id=sid))
    db.add_all(segs)
    db.flush()
    for seg, u in zip(segs, res.utterances, strict=True):
        for wi, w in enumerate(u.words):
            db.add(TranscriptWord(job_id=job.id, segment_id=seg.id, idx=wi, start=round(w.start, 3),
                                  end=round(w.end, 3), text=w.text, probability=w.prob))

    _refresh_flags(db, job, call, list(speakers.values()), segs)

    asset = db.scalar(select(AudioAsset).where(AudioAsset.call_id == call.id, AudioAsset.kind == "speech_16k"))
    rel = str(speech_wav.relative_to(config.DATA_DIR))
    if asset is None:
        db.add(AudioAsset(call_id=call.id, kind="speech_16k", path=rel, format="wav",
                          sample_rate=config.SPEECH_SAMPLE_RATE, channels=1, size=speech_wav.stat().st_size))
    else:
        asset.size = speech_wav.stat().st_size

    _close_stage(job)
    job.status, job.progress, job.finished_at, job.worker_pid = m.COMPLETED, 1.0, utcnow(), None
    job.result_meta = {**res.meta, "speakers": len(labels), "utterances": len(res.utterances)}
    call.current_job_id = job.id
    if res.utterances:
        # Same transaction: a transcript is never left without its follow-up jobs queued.
        # Analysis first: its agent/customer suggestion is in place before scorecards are applied.
        if get_processing(db).analysis.enabled:
            with contextlib.suppress(jobs.JobStateError):
                jobs.enqueue_analysis(db, call, reason="auto")
        for version_id in scorecards.auto_versions(db, call):
            with contextlib.suppress(jobs.JobStateError):
                jobs.enqueue_evaluation(db, call, version_id, reason="auto")
    db.commit()


def main(once: bool = False, force_recover: bool = False) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s worker %(levelname)s %(message)s")
    w = Worker()

    def _stop(*_):
        log.info("stopping after the current job")
        w.stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    w.run(once=once, force_recover=force_recover)
