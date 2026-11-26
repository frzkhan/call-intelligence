import pytest
from fastapi.testclient import TestClient

from callintel import jobs, scorecards
from callintel import models as m
from callintel.api.app import create_app
from callintel.ingest import ingest_file
from callintel.models import CriterionEvaluation, ScorecardVersion
from callintel.pipeline.analyze import AnalysisError
from callintel.pipeline.evaluate import Criterion, EvalRun, OllamaEvaluator, validate
from callintel.scorecards import ScorecardIn
from tests.test_analysis import _transcribed_call

CRIT = [Criterion("greeting", "Greeting", 10), Criterion("objections", "Handled objections", 20),
        Criterion("closing", "Closing", 15)]


def test_validate_never_scores_without_evidence():
    raw = {"criteria": [
        {"id": "C1", "status": "pass", "explanation": "Greeted", "evidence_lines": [], "confidence": "high"},
        {"id": "c2", "status": "not_applicable", "explanation": "No objection", "evidence_lines": [], "confidence": "x"},
        {"id": "C9", "status": "fail", "explanation": "?", "evidence_lines": [1], "confidence": "high"},
    ]}
    a, b, c = validate(raw, CRIT, n_lines=5)
    assert a["status"] == "uncertain" and "cited no transcript line" in a["explanation"]
    assert (b["status"], b["confidence"]) == ("not_applicable", "low")
    assert c["status"] == "uncertain" and "no judgment" in c["explanation"]  # C3 missing, C9 ignored


def _items(*rows):
    return [CriterionEvaluation(weight=w, status=s, override_status=os, override_score=osc)
            for w, s, os, osc in rows]


def test_score_excludes_not_applicable_and_applies_overrides():
    items = _items((10, "pass", None, None), (20, "not_applicable", None, None), (15, "partial", None, None),
                   (5, "uncertain", None, None))
    s = scorecards.score(items)
    assert (s["points"], s["max"], s["total_weight"], s["pct"]) == (17.5, 25, 50, 70.0)
    assert s["coverage_pct"] == 50.0
    items[2].override_status, items[2].override_score = "pass", None
    assert scorecards.score(items)["pct"] == 100.0
    assert scorecards.score(items, use_overrides=False)["pct"] == 70.0  # AI score kept apart
    items[0].override_status, items[0].override_score = "fail", 2  # custom points
    assert scorecards.score(items)["points"] == 17.0
    assert scorecards.score(_items((10, "not_applicable", None, None)))["pct"] is None


def _sales():
    return ScorecardIn(**scorecards.TEMPLATES["sales"])


def test_editing_creates_versions_only_when_content_changes(db):
    sc = scorecards.create(db, _sales())
    db.commit()
    v1 = sc.current_version_id
    scorecards.update(db, sc, _sales())
    assert sc.current_version_id == v1  # nothing changed
    body = _sales()
    keys = [c.key for c in db.get(ScorecardVersion, v1).criteria]
    for c, k in zip(body.criteria, keys, strict=True):
        c.key = k
    body.criteria[0].weight = 5
    body.criteria.append(scorecards.CriterionIn(name="Upsell", weight=5))
    scorecards.update(db, sc, body)
    db.commit()
    v2 = db.get(ScorecardVersion, sc.current_version_id)
    assert v2.version == 2 and [c.key for c in v2.criteria][:6] == keys and v2.criteria[-1].key == "upsell"
    assert db.get(ScorecardVersion, v1).criteria[0].weight == 10  # old version untouched
    with pytest.raises(ValueError):
        ScorecardIn(name="x", criteria=[{"name": "A", "weight": 1}, {"name": "a", "weight": 2}])


def test_queue_rules_for_reader_jobs(db, tone):
    call, _, _ = _transcribed_call(db, tone)
    sc = scorecards.create(db, _sales())
    db.commit()
    jobs.enqueue_analysis(db, call)
    ev = jobs.enqueue_evaluation(db, call, sc.current_version_id)  # alongside analysis
    with pytest.raises(jobs.JobStateError):
        jobs.enqueue_evaluation(db, call, sc.current_version_id)  # same scorecard twice
    with pytest.raises(jobs.JobStateError):
        jobs.enqueue(db, call, reason="reprocess")  # transcript can't change under them
    ev.status = m.FAILED
    db.flush()
    jobs.retry(db, ev)
    assert ev.scorecard_version_id == sc.current_version_id and ev.config["asr"]


def _fake(statuses):
    def run(self, lines, meta, criteria):
        items = [{"key": c.key, "status": statuses[i % len(statuses)], "confidence": "high",
                  "evidence": [0] if statuses[i % len(statuses)] in ("pass", "partial", "fail") else [],
                  "explanation": "because"} for i, c in enumerate(criteria)]
        return EvalRun(items=items, raw="{}", messages=[], stats={"seconds": 1.0})
    return run


def test_evaluation_end_to_end_with_override(db, tone, monkeypatch):
    from callintel.worker import Worker

    call, a, b = _transcribed_call(db, tone)
    client = TestClient(create_app())
    sc = client.post("/api/scorecards", json=scorecards.TEMPLATES["sales"]).json()
    assert sc["version"] == 1 and sc["total_weight"] == 100

    monkeypatch.setattr(OllamaEvaluator, "evaluate", _fake(["pass", "partial", "fail", "not_applicable"]))
    job = client.post(f"/api/calls/{call.id}/evaluate", json={"scorecard_id": sc["id"]}).json()
    assert job["kind"] == "evaluate"
    assert jobs.claim_next(db) == job["id"]
    Worker().process(job["id"])

    d = client.get(f"/api/calls/{call.id}").json()
    (qa,) = d["qa"]
    ev = qa["evaluation"]
    # pass 10 + partial 20*0.5 + fail 0 (of 20) + N/A + pass 15 + partial 15*0.5 = 42.5 / 80
    assert ev["score"]["points"] == 42.5 and ev["score"]["max"] == 80 and ev["score"]["pct"] == 53.1
    item = ev["items"][2]
    assert item["status"] == "fail" and item["quote"] == "کیا مسئلہ ہے" and item["start"] == 0
    assert client.get("/api/calls").json()["items"][0]["qa_summary"][0]["pct"] == 53.1

    assert client.patch(f"/api/criterion-evaluations/{item['id']}", json={"status": "pass"}).status_code == 422
    r = client.patch(f"/api/criterion-evaluations/{item['id']}", json={"status": "pass", "reason": "Asked on line 1"})
    assert r.json()["score"]["points"] == 62.5
    ev = client.get(f"/api/calls/{call.id}").json()["qa"][0]["evaluation"]
    assert ev["items"][2]["ai"]["status"] == "fail" and ev["items"][2]["override"]["status"] == "pass"
    assert ev["ai_score"]["pct"] == 53.1 and ev["score"]["pct"] == 78.1

    # Editing the scorecard makes version 2; this evaluation still shows version 1.
    body = {**scorecards.TEMPLATES["sales"], "name": "Sales v2"}
    assert client.put(f"/api/scorecards/{sc['id']}", json=body).json()["version"] == 2
    assert client.get(f"/api/calls/{call.id}").json()["qa"][0]["evaluation"]["version"] == 1
    # Archiving keeps results.
    assert client.delete(f"/api/scorecards/{sc['id']}").status_code == 204
    assert client.get("/api/scorecards").json() == []
    assert client.get(f"/api/calls/{call.id}").json()["qa"][0]["evaluation"]["id"] == ev["id"]


def test_failed_evaluation_leaves_call_ready(db, tone, monkeypatch):
    from callintel.worker import Worker

    call, _, _ = _transcribed_call(db, tone)
    sc = scorecards.create(db, _sales())
    db.commit()

    def boom(self, lines, meta, criteria):
        raise AnalysisError("Can't reach the analysis server (Ollama)")

    monkeypatch.setattr(OllamaEvaluator, "evaluate", boom)
    job = jobs.enqueue_evaluation(db, call, sc.current_version_id)
    db.commit()
    jobs.claim_next(db)
    Worker().process(job.id)
    db.expire_all()
    call = db.get(m.Call, call.id)
    assert jobs.latest_job(call, m.EVALUATE).status == m.FAILED
    assert jobs.call_status(call) == m.COMPLETED


def test_auto_versions_only_enabled(db):
    a = scorecards.create(db, _sales())
    b = scorecards.create(db, ScorecardIn(**scorecards.TEMPLATES["support"]))
    b.enabled = False
    db.commit()
    assert scorecards.auto_versions(db) == [a.current_version_id]


def test_new_transcript_queues_analysis_then_evaluations(db, tone):
    sc = scorecards.create(db, _sales())
    db.commit()
    call = ingest_file(db, tone(), "a.wav", import_method="upload").call
    job = call.jobs[0]
    call.current_job_id = job.id
    job.status = m.COMPLETED
    jobs.enqueue_analysis(db, call, reason="auto")
    for v in scorecards.auto_versions(db):
        jobs.enqueue_evaluation(db, call, v, reason="auto")
    db.commit()
    kinds = [j.kind for j in db.query(m.ProcessingJob).filter_by(call_id=call.id).order_by(m.ProcessingJob.id)]
    assert kinds == ["transcribe", "analyze", "evaluate"] and sc.current_version_id


def test_unknown_fields_are_ignored():
    # The old "applies" experiment is gone: an extra field must not silently change a judgment.
    raw = {"criteria": [
        {"id": "C1", "applies": "cannot_tell", "status": "fail", "explanation": "x", "evidence_lines": [5], "confidence": "high"},
        {"id": "C2", "applies": "no", "status": "pass", "explanation": "x", "evidence_lines": [2], "confidence": "high"},
        {"id": "C3", "applies": "yes", "status": "pass", "explanation": "x", "evidence_lines": [5], "confidence": "high"},
    ]}
    a, b, c = validate(raw, CRIT, n_lines=5)
    assert (a["status"], a["confidence"]) == ("fail", "high")
    assert b["status"] == "pass" and c["status"] == "pass"
