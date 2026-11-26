"""Flags, review queue, exports, search, retention, targeting, coaching and calibration."""
from __future__ import annotations

import hashlib
import os
from datetime import timedelta

from fastapi.testclient import TestClient

from callintel import maintenance, rules, scorecards
from callintel import models as m
from callintel.api.app import create_app
from callintel.models import Call, CallEvaluation, CriterionEvaluation, ProcessingJob, Speaker, TranscriptSegment, utcnow
from callintel.scorecards import ScorecardIn
from callintel.settings import PoliciesSettings, RetentionSettings, put_policies


def _call(db, texts, agent="Ayesha", team="Support", direction="inbound", imported_at=None):
    call = Call(original_filename=f"c{os.urandom(2).hex()}.wav", file_size=1000,
                sha256=hashlib.sha256(os.urandom(8)).hexdigest(), duration_s=120.0,
                imported_at=imported_at or utcnow(), import_method="upload", agent_ref=agent, team_ref=team,
                direction=direction)
    db.add(call)
    db.flush()
    job = ProcessingJob(call_id=call.id, kind=m.TRANSCRIBE, status=m.COMPLETED, config={}, stage_log=[])
    db.add(job)
    db.flush()
    call.current_job_id = job.id
    a = Speaker(job_id=job.id, call_id=call.id, label="SPEAKER_00", role="agent", role_source="manual")
    c = Speaker(job_id=job.id, call_id=call.id, label="SPEAKER_01", role="customer", role_source="manual")
    db.add_all([a, c])
    db.flush()
    for i, (who, text) in enumerate(texts):
        spk = a if who == "agent" else c
        db.add(TranscriptSegment(job_id=job.id, call_id=call.id, idx=i, start=i * 10.0, end=i * 10.0 + 8,
                                 text=text, speaker_id=spk.id, speaker_id_original=spk.id))
    db.commit()
    return call


def test_flags_review_queue_and_review_status(db):
    client = TestClient(create_app())
    call = _call(db, [("agent", "Assalam o alaikum, how can I help?"),
                      ("customer", "I want to cancel my subscription and speak to your supervisor on 03001234567")])
    r = client.post(f"/api/calls/{call.id}/flags/refresh")
    assert r.status_code == 200
    types = {f["type"] for f in r.json()["flags"]}
    assert {"cancellation", "supervisor_request"} <= types

    detail = client.get(f"/api/calls/{call.id}").json()
    assert detail["flags"] and detail["legal_hold"] is False
    assert client.get("/api/calls?needs_review=true").json()["total"] == 1
    queue = client.get("/api/review").json()
    assert queue["total"] == 1 and queue["items"][0]["severity"] == "high"

    flag = detail["flags"][0]
    r = client.patch(f"/api/flags/{flag['id']}", json={"status": "dismissed", "note": "checked"})
    assert r.json()["status"] == "dismissed"
    for other in detail["flags"][1:]:
        client.patch(f"/api/flags/{other['id']}", json={"status": "dismissed"})
    assert client.get("/api/calls?needs_review=true").json()["total"] == 0


def test_rule_criteria_evaluate_without_a_model(db):
    lines = [rules.Line(0, 0, 8, "Hello and welcome to the company", "agent", "A", 1),
             rules.Line(1, 9, 17, "I am not interested", "customer", "B", 2)]
    crit = {"type": "keyword_present", "terms": ["welcome"], "role": "agent"}
    assert rules.evaluate_rule(crit, lines, 120, None)["status"] == "pass"
    forbidden = {"type": "keyword_absent", "terms": ["not interested"], "role": "customer"}
    assert rules.evaluate_rule(forbidden, lines, 120, None)["status"] == "fail"

    body = {"name": "Rules only", "description": None, "enabled": True,
            "criteria": [{"name": "Said welcome", "weight": 50, "kind": "rule",
                          "rule": {"type": "keyword_present", "terms": ["welcome"], "role": "agent"}},
                         {"name": "No refusal", "weight": 50, "kind": "rule",
                          "rule": {"type": "keyword_absent", "terms": ["not interested"], "role": "customer"}}]}
    sc = scorecards.create(db, ScorecardIn(**body))
    db.commit()
    assert sc.current_version_id
    assert all(c.kind == "rule" for c in db.get(m.ScorecardVersion, sc.current_version_id).criteria)


def test_csv_and_transcript_exports_are_scoped_and_audited(db):
    client = TestClient(create_app())
    call = _call(db, [("agent", "Hello, this is Ayesha"), ("customer", "My number is 03001234567")])

    r = client.get("/api/export/calls.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert call.original_filename in r.text and "open_flags" in r.text

    r = client.get(f"/api/calls/{call.id}/transcript.txt")
    assert r.status_code == 200 and "[00:00] Agent" in r.text
    assert "03001234567" not in r.text and "[phone]" in r.text
    raw = client.get(f"/api/calls/{call.id}/transcript.txt?redact_pii=false")
    assert "03001234567" in raw.text

    srt = client.get(f"/api/calls/{call.id}/transcript.srt")
    assert "-->" in srt.text and "00:00:00,000" in srt.text
    vtt = client.get(f"/api/calls/{call.id}/transcript.vtt")
    assert vtt.text.startswith("WEBVTT")
    js = client.get(f"/api/calls/{call.id}/transcript.json").json()
    assert js["segments"][0]["speaker"] == "Agent"

    actions = {e["action"] for e in client.get("/api/audit").json()}
    assert "export" in actions and "transcript_exported" in actions


def test_transcript_search_finds_a_line(db):
    client = TestClient(create_app())
    call = _call(db, [("agent", "How can I help?"), ("customer", "Internet is very slow at night")])
    r = client.get("/api/search", params={"q": "internet slow"}).json()
    assert r["total"] >= 1
    hit = next(i for i in r["items"] if i["call_id"] == call.id)
    assert hit["start"] == 10.0 and "slow" in hit["snippet"].lower()


def test_retention_purges_old_transcripts_but_respects_legal_hold(db):
    old = _call(db, [("agent", "hello")], imported_at=utcnow() - timedelta(days=90))
    held = _call(db, [("agent", "hello")], imported_at=utcnow() - timedelta(days=90))
    held.legal_hold = True
    db.commit()
    put_policies(db, PoliciesSettings(retention=RetentionSettings(audio_days=None, transcript_days=30)))
    out = maintenance.purge_expired(db)
    assert out["transcripts"] == 1
    db.expire_all()
    assert db.get(Call, old.id).current_job_id is None
    assert db.get(Call, held.id).current_job_id is not None
    assert db.query(TranscriptSegment).filter_by(call_id=held.id).count() == 1
    assert db.query(TranscriptSegment).filter_by(call_id=old.id).count() == 0


def test_job_settings_are_hidden_from_agents(db):
    from callintel.api.qa import qa_for_call

    client = TestClient(create_app())
    sc = client.post("/api/scorecards", json={
        "name": "X", "enabled": True, "target": {"teams": [], "directions": []},
        "criteria": [{"name": "C", "weight": 10}],
    }).json()
    call = _call(db, [("agent", "hello")])
    db.add(ProcessingJob(call_id=call.id, kind=m.EVALUATE, status=m.COMPLETED,
                         source_job_id=call.current_job_id, scorecard_version_id=sc["version_id"],
                         config={"analysis": {"base_url": "http://127.0.0.1:11434"}}, stage_log=[]))
    db.commit()
    out = qa_for_call(db, call, [], None, include_config=False)
    assert out and out[0]["job"]["config"] is None
    assert qa_for_call(db, call, [], None)[0]["job"]["config"]["analysis"]["base_url"].startswith("http")


def test_scorecard_targeting_and_coaching_and_calibration(db):
    client = TestClient(create_app())
    body = {"name": "Sales only", "enabled": True, "target": {"teams": ["sales"], "directions": ["outbound"]},
            "criteria": [{"name": "Greeting", "weight": 100}]}
    sc = client.post("/api/scorecards", json=body).json()
    assert sc["target"] == {"teams": ["sales"], "directions": ["outbound"]}

    sales = _call(db, [("agent", "hello")], team="sales", direction="outbound")
    support = _call(db, [("agent", "hello")], team="support", direction="inbound")
    assert sc["version_id"] in scorecards.auto_versions(db, sales)
    assert sc["version_id"] not in scorecards.auto_versions(db, support)

    task = client.post("/api/coaching", json={"agent_ref": "Ayesha", "call_id": sales.id,
                                             "criterion_name": "Greeting", "note": "Practise the opening"}).json()
    assert task["status"] == "open"
    assert client.get("/api/coaching", params={"agent": "Ayesha"}).json()[0]["id"] == task["id"]
    assert client.patch(f"/api/coaching/{task['id']}", json={"status": "done"}).json()["status"] == "done"

    # a scored criterion + an independent reviewer judgment
    version = db.get(m.ScorecardVersion, sc["version_id"])
    crit = version.criteria[0]
    job = db.query(ProcessingJob).filter_by(call_id=sales.id).one()
    evjob = ProcessingJob(call_id=sales.id, kind=m.EVALUATE, status=m.COMPLETED, source_job_id=job.id,
                          scorecard_version_id=version.id, config={}, stage_log=[])
    db.add(evjob)
    db.flush()
    ev = CallEvaluation(job_id=evjob.id, call_id=sales.id, transcript_job_id=job.id,
                        scorecard_version_id=version.id, model="synthetic", prompt_version="3", basis="b")
    db.add(ev)
    db.flush()
    item = CriterionEvaluation(evaluation_id=ev.id, criterion_id=crit.id, position=0, weight=crit.weight,
                               status="fail", explanation="x", evidence=[0], confidence="high")
    db.add(item)
    ajon = ProcessingJob(call_id=sales.id, kind=m.ANALYZE, status=m.COMPLETED, source_job_id=job.id, config={},
                         stage_log=[])
    db.add(ajon)
    db.flush()
    db.add(m.CallAnalysis(job_id=ajon.id, call_id=sales.id, transcript_job_id=job.id, model="synthetic",
                          prompt_version="5", basis="b",
                          result={"customer_intent": {"value": "billing"}, "resolution_status": "unresolved"}))
    db.commit()
    assert client.post(f"/api/criterion-evaluations/{item.id}/review", json={"status": "pass"}).status_code == 201
    cal = client.get("/api/calibration").json()
    assert cal["reviews"] == 1 and cal["ai_agreement_pct"] == 0.0 and cal["criteria"][0]["name"] == "Greeting"

    reports = client.get("/api/reports/overview").json()
    assert reports["criteria"]["agents"] and reports["intents"]["rows"]


def test_search_matches_file_names_and_either_word(db):
    client = TestClient(create_app())
    call = _call(db, [("agent", "hello"), ("customer", "internet is down")])
    stem = call.original_filename.rsplit(".", 1)[0]
    r = client.get("/api/search", params={"q": stem}).json()
    assert any(i["kind"] == "call" and i["call_id"] == call.id for i in r["items"])

    other = _call(db, [("customer", "the line is slow")])
    r = client.get("/api/search", params={"q": "internet slow"}).json()
    line_calls = {i["call_id"] for i in r["items"] if i["kind"] == "line"}
    assert {call.id, other.id} <= line_calls


def test_search_folds_urdu_spelling_variants(db):
    client = TestClient(create_app())
    call = _call(db, [("customer", "میں پشاور میں ہوں")])
    r = client.get("/api/search", params={"q": "ميں"}).json()  # Arabic yeh on the keyboard
    assert any(i["call_id"] == call.id and i["kind"] == "line" for i in r["items"])


def test_search_expands_an_english_query_to_urdu(db, monkeypatch):
    from callintel.api import search_api

    call = _call(db, [("customer", "میں سروس منسوخ کرنا چاہتا ہوں")])
    monkeypatch.setattr(search_api, "make_llm",
                        lambda db: (lambda messages, schema: {"terms": ["منسوخ"]}, None))
    client = TestClient(create_app())
    r = client.get("/api/search", params={"q": "cancel", "expand": "true"}).json()
    assert r["expanded"] == ["منسوخ"]
    assert any(i["call_id"] == call.id and i["kind"] == "line" for i in r["items"])


def test_new_analysis_flags():
    from callintel.settings import FlagSettings

    lines = [rules.Line(0, 0, 8, "I am fed up with this service", "customer", "B", 2)]
    analysis = {"resolution_status": "unresolved", "next_steps": [],
                "sentiment": {"customer": "frustrated", "evidence": [0]},
                "escalation": {"needed": "yes", "reason": "policy exception", "evidence": [0]},
                "commitments": [{"text": "free month", "evidence": [0]}]}
    found = {f.type: f.severity for f in rules.detect_flags(lines, 120, None, FlagSettings(), analysis=analysis)}
    assert found["customer_frustration"] == "high"
    assert found["escalation_needed"] == "high"
    assert found["no_next_step"] == "medium"
    assert found["commitment_made"] == "low"


def test_call_notes_are_scoped_and_audited(db):
    client = TestClient(create_app())
    call = _call(db, [("agent", "hello")])
    assert client.post(f"/api/calls/{call.id}/notes", json={"text": "Refund approved by supervisor"}).status_code == 201
    notes = client.get(f"/api/calls/{call.id}").json()["notes"]
    assert notes[0]["text"] == "Refund approved by supervisor" and notes[0]["username"] == "test-admin"
    assert client.delete(f"/api/notes/{notes[0]['id']}").status_code == 204
    assert client.get(f"/api/calls/{call.id}/notes").json() == []
    assert "note_added" in {e["action"] for e in client.get("/api/audit").json()}


def test_overview_category_filter_and_agent_flags(db):
    from tests.synthetic import build

    build(db)
    client = TestClient(create_app())
    o = client.get("/api/overview", params={"window": "all"}).json()
    assert o["totals"]["calls"] == 40 and o["totals"]["scored"] > 0
    assert o["totals"]["scorecard"] and o["trend"]
    assert any(c["key"] == "technical" for c in o["categories"])

    r = client.get("/api/calls", params={"category": "technical"}).json()
    assert r["total"] > 0 and all(i["category"] == "technical" for i in r["items"])
    assert client.get("/api/calls", params={"sort": "flags"}).status_code == 200

    call = _call(db, [("agent", "hello"), ("customer", "I want to cancel")])
    client.post(f"/api/calls/{call.id}/flags/refresh")
    d = client.get("/api/agents/detail", params={"name": call.agent_ref, "window": "all"}).json()
    assert any(f["type"] == "cancellation" for f in d["flags"])
