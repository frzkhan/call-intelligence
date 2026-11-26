import pytest
from fastapi.testclient import TestClient

from callintel import jobs
from callintel import models as m
from callintel.api.app import create_app
from callintel.ingest import ingest_file
from callintel.metrics import talk_stats
from callintel.models import CallAnalysis, ProcessingJob, Speaker, TranscriptSegment
from callintel.pipeline import analyze as an
from callintel.pipeline.analyze import AnalysisError, AnalysisRun, OllamaAnalyzer, validate

LABELS = {"SPEAKER_00", "SPEAKER_01"}


def test_validate_keeps_only_supported_points():
    raw = {
        "summary": " Customer reports slow internet. ",
        "speaker_roles": [{"speaker": "speaker_01", "role": "agent", "evidence_lines": [1]},
                          {"speaker": "SPEAKER_09", "role": "customer", "evidence_lines": [2]}],
        "customer_intent": {"value": "Fix slow internet", "basis": "explicit", "evidence_lines": [2, 2, 0, 99, 1.5]},
        "reason_for_contact": {"value": "unknown", "basis": "explicit", "evidence_lines": [2]},
        "questions": [{"text": "Where are you?", "asked_by": "SPEAKER_01", "answered": "maybe", "evidence_lines": [3]},
                      {"text": "  ", "asked_by": "SPEAKER_01", "answered": "yes", "evidence_lines": [3]}],
        "objections": "none",
        "unresolved_issues": [{"text": "Night slowdown", "evidence_lines": [True, 4]}],
        "resolution_status": "fixed",
    }
    r = validate(raw, n_lines=4, labels=LABELS)
    assert r["summary"] == "Customer reports slow internet."
    assert r["speaker_roles"] == [{"speaker": "SPEAKER_01", "role": "agent", "evidence": [0]}]  # unknown label dropped
    assert r["customer_intent"] == {"value": "Fix slow internet", "basis": "explicit", "evidence": [1]}
    assert r["reason_for_contact"] == {"value": None, "basis": "unknown", "evidence": []}
    assert r["questions"] == [{"text": "Where are you?", "evidence": [2], "asked_by": "SPEAKER_01", "answered": "unknown"}]
    assert r["objections"] == []
    assert r["unresolved_issues"] == [{"text": "Night slowdown", "evidence": [3]}]
    assert r["resolution_status"] == "unknown"


def test_context_is_sized_from_transcript_and_refuses_overflow():
    assert an.context_for(1000, 32768) == 10240
    assert an.context_for(20000, 32768) >= 20000 + an.OUTPUT_TOKENS
    with pytest.raises(AnalysisError, match="too long"):
        an.context_for(40000, 32768)


def test_unreachable_server_gives_actionable_error():
    a = OllamaAnalyzer("http://127.0.0.1:9", "x", timeout_s=2)
    with pytest.raises(AnalysisError, match="Can't reach the analysis server"):
        a.analyze([an.Line("SPEAKER_00", text="hello")], {})
    assert an.list_models("http://127.0.0.1:9", timeout=1) is None


def test_settings_reject_remote_analysis_server():
    from callintel.settings import AnalysisSettings

    assert AnalysisSettings(base_url="http://192.168.1.20:11434/").base_url == "http://192.168.1.20:11434"
    for bad in ("http://api.example.com", "http://8.8.8.8:11434", "ftp://127.0.0.1"):
        with pytest.raises(ValueError):
            AnalysisSettings(base_url=bad)


def test_talk_stats():
    # A talks 0-10, B 12-17, A 17-20; diarization has 1 s of overlap; call is 25 s.
    segs = [(1, 0.0, 10.0), (2, 12.0, 17.0), (1, 17.0, 20.0)]
    t = talk_stats(25.0, segs, turns=[(1, 0, 10), (2, 9, 17), (1, 17, 20)])
    assert t["speech_s"] == 18.0 and t["silence_s"] == 7.0 and t["longest_silence_s"] == 5.0
    assert t["overlap_s"] == 1.0 and t["speaker_switches"] == 2
    a, b = t["speakers"]
    assert (a["speaker_id"], a["talk_s"], a["turns"], a["longest_turn_s"]) == (1, 13.0, 2, 10.0)
    assert round(a["share_pct"] + b["share_pct"]) == 100
    assert talk_stats(None, segs) is None


# -- job flow ---------------------------------------------------------------------------------------

def _transcribed_call(db, tone):
    call = ingest_file(db, tone(), "a.wav", import_method="upload").call
    job = call.jobs[0]
    job.status = m.COMPLETED
    a = Speaker(job_id=job.id, call_id=call.id, label="SPEAKER_00")
    b = Speaker(job_id=job.id, call_id=call.id, label="SPEAKER_01")
    db.add_all([a, b])
    db.flush()
    for i, (spk, text) in enumerate([(b, "کیا مسئلہ ہے"), (a, "نیٹ سلو ہے"), (b, "ٹھیک ہے")]):
        db.add(TranscriptSegment(job_id=job.id, call_id=call.id, idx=i, start=i * 2, end=i * 2 + 1.5, text=text,
                                 speaker_id=spk.id, speaker_id_original=spk.id))
    call.current_job_id = job.id
    db.commit()
    return call, a, b


def _fake_run(roles):
    result = validate({"summary": "s", "speaker_roles": [{"speaker": k, "role": v, "evidence_lines": [1]}
                                                          for k, v in roles.items()],
                       "customer_intent": {"value": "fix internet", "basis": "explicit", "evidence_lines": [2]},
                       "resolution_status": "unresolved"}, 3, LABELS)
    return AnalysisRun(result=result, raw="{}", messages=[], stats={"seconds": 1.0, "prompt_tokens": 10})


def test_analysis_job_runs_separately_and_suggests_roles(db, tone, monkeypatch):
    from callintel.worker import Worker

    call, a, b = _transcribed_call(db, tone)
    a.role, a.role_source = "customer", "manual"  # reviewer already set one voice
    db.commit()
    seen = {}

    def fake(self, lines, meta):
        seen["lines"] = lines
        return _fake_run({"SPEAKER_00": "agent", "SPEAKER_01": "customer"})

    monkeypatch.setattr(OllamaAnalyzer, "analyze", fake)
    job = jobs.enqueue_analysis(db, call)
    db.commit()
    assert job.kind == m.ANALYZE and job.source_job_id == call.current_job_id
    assert jobs.claim_next(db) == job.id
    Worker().process(job.id)

    db.expire_all()
    assert db.get(ProcessingJob, job.id).status == m.COMPLETED
    assert seen["lines"][1].role == "customer" and seen["lines"][1].role_source == "manual"
    # A manual role is never overwritten; with two voices, a split that contradicts it isn't applied.
    assert (db.get(Speaker, a.id).role, db.get(Speaker, b.id).role) == ("customer", "unknown")
    assert db.query(CallAnalysis).one().transcript_job_id == call.current_job_id
    assert jobs.call_status(db.get(m.Call, call.id)) == m.COMPLETED


def test_role_suggestions_fill_unknowns_and_staleness(db, tone, monkeypatch):
    from callintel.worker import Worker

    call, a, b = _transcribed_call(db, tone)
    monkeypatch.setattr(OllamaAnalyzer, "analyze",
                        lambda self, lines, meta: _fake_run({"SPEAKER_00": "customer", "SPEAKER_01": "agent"}))
    job = jobs.enqueue_analysis(db, call)
    db.commit()
    jobs.claim_next(db)
    Worker().process(job.id)

    client = TestClient(create_app())
    d = client.get(f"/api/calls/{call.id}").json()
    assert {s["label"]: (s["role"], s["role_source"]) for s in d["speakers"]} == {
        "SPEAKER_00": ("customer", "heuristic"), "SPEAKER_01": ("agent", "heuristic")}
    assert d["roles_state"] == "suggested" and d["analysis"]["stale"] is False
    assert d["intent"] == "fix internet" and d["talk_stats"]["speakers"]
    assert client.get("/api/calls").json()["items"][0]["intent"] == "fix internet"

    # Confirming a suggestion doesn't make the analysis stale; swapping roles does.
    client.patch(f"/api/speakers/{a.id}", json={"role": "customer"})
    assert client.get(f"/api/calls/{call.id}").json()["analysis"]["stale"] is False
    client.patch(f"/api/speakers/{a.id}", json={"role": "agent"})
    assert client.get(f"/api/calls/{call.id}").json()["analysis"]["stale"] is True

    # Analyse again keeps the earlier analysis.
    assert client.post(f"/api/calls/{call.id}/analyze").status_code == 200
    assert client.post(f"/api/calls/{call.id}/analyze").status_code == 409


def test_failed_analysis_does_not_fail_the_call(db, tone, monkeypatch):
    from callintel.worker import Worker

    call, _, _ = _transcribed_call(db, tone)

    def boom(self, lines, meta):
        raise AnalysisError("Can't reach the analysis server (Ollama)")

    monkeypatch.setattr(OllamaAnalyzer, "analyze", boom)
    job = jobs.enqueue_analysis(db, call)
    db.commit()
    jobs.claim_next(db)
    Worker().process(job.id)
    db.expire_all()
    call = db.get(m.Call, call.id)
    assert jobs.latest_job(call, m.ANALYZE).status == m.FAILED
    assert jobs.call_status(call) == m.COMPLETED
    # retry re-targets the transcript currently shown
    jobs.retry(db, jobs.latest_job(call, m.ANALYZE))
    assert jobs.latest_job(call, m.ANALYZE).status == m.QUEUED


def test_no_analysis_without_transcript(db, tone):
    call = ingest_file(db, tone(), "a.wav", import_method="upload").call
    with pytest.raises(jobs.JobStateError):
        jobs.enqueue_analysis(db, call)


def test_validate_new_fields_require_evidence():
    raw = {
        "call_category": {"value": "billing", "evidence_lines": [2]},
        "sentiment": {"customer": "frustrated", "agent": "neutral", "evidence_lines": [3]},
        "next_steps": [{"text": "Callback tomorrow", "evidence_lines": [4]}],
        "commitments": [{"text": "Free month", "evidence_lines": [4]}],
        "escalation": {"needed": "yes", "reason": "policy exception", "evidence_lines": [5]},
    }
    r = validate(raw, n_lines=6, labels=LABELS)
    assert r["call_category"] == {"value": "billing", "evidence": [1]}
    assert r["sentiment"] == {"customer": "frustrated", "agent": "neutral", "evidence": [2]}
    assert r["next_steps"] == [{"text": "Callback tomorrow", "evidence": [3]}]
    assert r["commitments"] == [{"text": "Free month", "evidence": [3]}]
    assert r["escalation"] == {"needed": "yes", "reason": "policy exception", "evidence": [4]}

    bare = validate({"call_category": {"value": "billing"}, "sentiment": {"customer": "frustrated"},
                     "escalation": {"needed": "yes"}}, n_lines=6, labels=LABELS)
    assert bare["call_category"]["value"] is None
    assert bare["sentiment"]["customer"] == "unknown"
    assert bare["escalation"]["needed"] == "unknown"
