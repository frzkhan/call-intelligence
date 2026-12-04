"""QA disputes and acknowledgements, moments, coaching sessions, cases and masked transcripts."""
from __future__ import annotations

import hashlib
import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from callintel import auth, scorecards
from callintel import models as m
from callintel.api.app import create_app
from callintel.models import (
    AuditEvent,
    Call,
    CallEvaluation,
    CriterionEvaluation,
    ProcessingJob,
    Speaker,
    TranscriptSegment,
    User,
    utcnow,
)
from callintel.scorecards import ScorecardIn

pytestmark = pytest.mark.real_auth


def _call(db, texts, agent="ayesha", customer=None, imported_at=None):
    call = Call(original_filename=f"c{os.urandom(2).hex()}.wav", file_size=1000,
                sha256=hashlib.sha256(os.urandom(8)).hexdigest(), duration_s=60.0,
                imported_at=imported_at or utcnow(), import_method="upload", agent_ref=agent,
                customer_ref=customer)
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


def _evaluate(db, call, status="fail"):
    sc = scorecards.create(db, ScorecardIn(**scorecards.TEMPLATES["support"]))
    db.flush()
    v = db.get(m.ScorecardVersion, sc.current_version_id)
    job = ProcessingJob(call_id=call.id, kind=m.EVALUATE, status=m.COMPLETED, source_job_id=call.current_job_id,
                        scorecard_version_id=v.id, config={}, stage_log=[])
    db.add(job)
    db.flush()
    ev = CallEvaluation(job_id=job.id, call_id=call.id, transcript_job_id=call.current_job_id,
                        scorecard_version_id=v.id, model="t", prompt_version="3", basis="b")
    db.add(ev)
    db.flush()
    items = []
    for pos, c in enumerate(v.criteria):
        it = CriterionEvaluation(evaluation_id=ev.id, criterion_id=c.id, position=pos, weight=c.weight,
                                 status=status if pos == 0 else "pass", explanation="e", evidence=[0],
                                 confidence="high")
        db.add(it)
        items.append(it)
    db.commit()
    return ev, items


def _client(db, username, role, agent_name=None):
    db.add(User(username=username, display_name=username.title(), role=role, agent_name=agent_name, active=True,
                password_hash=auth.hash_password("password123")))
    db.commit()
    c = TestClient(create_app())
    assert c.post("/api/auth/login", json={"username": username, "password": "password123"}).status_code == 200
    return c


def test_agent_disputes_own_score_and_manager_upholds(db):
    mine = _call(db, [("agent", "hello"), ("customer", "hi")], agent="ayesha")
    theirs = _call(db, [("agent", "hello"), ("customer", "hi")], agent="bilal")
    ev, items = _evaluate(db, mine)
    _, other_items = _evaluate(db, theirs)
    agent = _client(db, "ayesha", "agent", agent_name="ayesha")
    manager = _client(db, "omar", "manager")

    # Not someone else's call, and not without a reason.
    assert agent.post(f"/api/criterion-evaluations/{other_items[0].id}/dispute",
                      json={"reason": "That's wrong"}).status_code == 404
    assert agent.post(f"/api/criterion-evaluations/{items[0].id}/dispute", json={"reason": ""}).status_code == 422

    r = agent.post(f"/api/criterion-evaluations/{items[0].id}/dispute",
                   json={"reason": "I did greet the customer at 0:01"})
    assert r.status_code == 201
    assert agent.post(f"/api/criterion-evaluations/{items[0].id}/dispute",
                      json={"reason": "again"}).status_code == 409
    dispute = r.json()

    # The agent sees only their own disputes; agents can't decide them.
    assert [d["id"] for d in agent.get("/api/disputes").json()] == [dispute["id"]]
    assert agent.patch(f"/api/disputes/{dispute['id']}", json={"decision": "upheld"}).status_code == 403
    queue = manager.get("/api/disputes").json()
    assert queue[0]["criterion"] and queue[0]["call"]["id"] == mine.id

    # Rejecting needs a reason; upholding changes the score through an override.
    assert manager.patch(f"/api/disputes/{dispute['id']}", json={"decision": "rejected"}).status_code == 422
    r = manager.patch(f"/api/disputes/{dispute['id']}", json={"decision": "upheld", "note": "Greeting is at 0:01"})
    assert r.json()["status"] == "upheld"
    db.expire_all()
    it = db.get(CriterionEvaluation, items[0].id)
    assert it.override_status == "pass" and "Dispute upheld" in it.override_reason
    detail = agent.get(f"/api/calls/{mine.id}").json()
    qa_item = detail["qa"][0]["evaluation"]["items"][0]
    assert qa_item["status"] == "pass" and qa_item["disputes"][0]["status"] == "upheld"

    # Acknowledge once.
    assert agent.post(f"/api/evaluations/{ev.id}/acknowledge", json={}).status_code == 201
    assert agent.post(f"/api/evaluations/{ev.id}/acknowledge", json={}).status_code == 409
    assert agent.get("/api/my/feedback").json()["unacknowledged"] == 0
    actions = {a.action for a in db.query(AuditEvent)}
    assert {"score_disputed", "dispute_upheld", "evaluation_acknowledged"} <= actions


def test_moments_backfill_filter_and_refresh(db):
    a = _call(db, [("agent", "Hello"), ("customer", "The other network gives more data")])
    b = _call(db, [("agent", "Other network? We match it."), ("customer", "ok")])
    _call(db, [("agent", "Hello"), ("customer", "My bill is wrong")])
    manager = _client(db, "omar", "manager")
    agent = _client(db, "ayesha", "agent", agent_name="ayesha")

    body = {"name": "Competitor mentioned", "phrases": ["other network", " OTHER NETWORK "], "speaker": "customer"}
    assert agent.post("/api/moments", json=body).status_code == 403
    preview = manager.post("/api/moments/preview", json=body).json()
    assert preview["matched"] == 1
    r = manager.post("/api/moments", json=body)
    assert r.status_code == 201 and r.json()["phrases"] == ["other network"] and r.json()["calls"] == 1
    mid = r.json()["id"]

    listed = manager.get("/api/moments").json()
    assert listed["moments"][0]["calls"] == 1 and listed["calls"] == 3
    assert [c["id"] for c in manager.get(f"/api/calls?moment={mid}").json()["items"]] == [a.id]
    assert manager.get(f"/api/calls/{a.id}").json()["moments"][0]["evidence"] == [1]

    # Either speaker: now the agent's line counts too.
    r = manager.put(f"/api/moments/{mid}", json={**body, "speaker": "any"})
    assert r.json()["calls"] == 2
    assert {c["id"] for c in manager.get(f"/api/calls?moment={mid}").json()["items"]} == {a.id, b.id}
    assert manager.delete(f"/api/moments/{mid}").status_code == 204
    assert manager.get(f"/api/calls/{a.id}").json()["moments"] == []


def test_coaching_session_lifecycle(db):
    call = _call(db, [("agent", "hello")], agent="ayesha")
    _call(db, [("agent", "hello")], agent="bilal")
    manager = _client(db, "omar", "manager")
    task = manager.post("/api/coaching", json={"agent_ref": "ayesha", "call_id": call.id,
                                               "criterion_name": "Greeting"}).json()
    r = manager.post("/api/coaching/sessions", json={"agent_ref": "ayesha", "title": "Weekly 1:1",
                                                     "task_ids": [task["id"]], "call_ids": [call.id]})
    assert r.status_code == 201
    s = r.json()
    assert s["task_count"] == 1 and s["calls"][0]["call"]["id"] == call.id

    agent = _client(db, "ayesha", "agent", agent_name="ayesha")
    other = _client(db, "bilal", "agent", agent_name="bilal")
    assert other.get(f"/api/coaching/sessions/{s['id']}").status_code == 404
    assert [x["id"] for x in agent.get("/api/coaching/sessions").json()] == [s["id"]]
    assert agent.patch(f"/api/coaching/sessions/{s['id']}", json={"status": "completed"}).status_code == 403

    r = manager.patch(f"/api/coaching/sessions/{s['id']}", json={"status": "completed", "notes": "Went well"})
    assert r.json()["status"] == "completed" and r.json()["tasks"][0]["status"] == "done"
    r = agent.post(f"/api/coaching/sessions/{s['id']}/acknowledge", json={"comment": "Thanks"})
    assert r.json()["agent_ack_at"] and r.json()["agent_comment"] == "Thanks"
    assert manager.post(f"/api/coaching/sessions/{s['id']}/acknowledge", json={}).status_code == 403


def test_cases_link_repeat_calls_by_customer(db):
    t0 = utcnow() - timedelta(days=30)
    first = _call(db, [("customer", "slow internet")], customer="0300-111", imported_at=t0)
    from callintel import cases
    cases.attach(db, first)
    second = _call(db, [("customer", "still slow")], customer="0300-111", imported_at=t0 + timedelta(days=3))
    cases.attach(db, second)
    much_later = _call(db, [("customer", "new issue")], customer="0300-111", imported_at=t0 + timedelta(days=25))
    cases.attach(db, much_later)
    db.commit()
    assert first.case_id == second.case_id != much_later.case_id

    manager = _client(db, "omar", "manager")
    listing = manager.get("/api/cases").json()
    assert listing["repeat_cases"] == 1 and listing["cases"] == 2 and listing["items"][0]["calls"] == 2
    detail = manager.get(f"/api/cases/{first.case_id}").json()
    assert [t["id"] for t in detail["timeline"]] == [first.id, second.id]
    assert manager.get(f"/api/calls/{second.id}").json()["case"]["calls"][0]["id"] == first.id

    # Manual link, unlink, and setting the customer later.
    lone = _call(db, [("customer", "hi")])
    r = manager.post(f"/api/calls/{lone.id}/case", json={"other_call_id": much_later.id})
    assert {c["id"] for c in r.json()["calls"]} == {lone.id, much_later.id}
    assert manager.delete(f"/api/calls/{lone.id}/case").status_code == 200
    r = manager.patch(f"/api/calls/{lone.id}/customer", json={"customer_ref": "0300-111"})
    assert r.json()["id"] == much_later.case_id
    assert manager.patch(f"/api/cases/{much_later.case_id}", json={"status": "closed"}).json()["status"] == "closed"
    agent = _client(db, "ayesha", "agent", agent_name="ayesha")
    assert agent.get("/api/cases").status_code == 403


def test_masked_transcripts_for_agents_with_logged_reveal(db):
    call = _call(db, [("agent", "Can I have your number?"), ("customer", "It's 0300 1234567, email a@b.com")])
    admin = _client(db, "boss", "admin")
    pol = admin.get("/api/policies").json()
    pol["privacy"]["mask_for"] = "agents"
    assert admin.put("/api/policies", json=pol).status_code == 200

    agent = _client(db, "ayesha", "agent", agent_name="ayesha")
    seen = agent.get(f"/api/calls/{call.id}").json()
    assert seen["masked"] and "1234567" not in seen["segments"][1]["text"] and "[phone]" in seen["segments"][1]["text"]
    assert agent.get(f"/api/calls/{call.id}?reveal=true").status_code == 403
    hits = agent.get("/api/search", params={"q": "email"}).json()["items"]
    assert hits and all("a@b.com" not in (h["snippet"] or "") for h in hits)

    # Managers see it plainly under "agents"; under "everyone" they reveal, and that's logged.
    assert "1234567" in admin.get(f"/api/calls/{call.id}").json()["segments"][1]["text"]
    pol["privacy"]["mask_for"] = "everyone"
    admin.put("/api/policies", json=pol)
    masked = admin.get(f"/api/calls/{call.id}").json()
    assert masked["masked"] and masked["can_reveal"]
    shown = admin.get(f"/api/calls/{call.id}?reveal=true").json()
    assert not shown["masked"] and "1234567" in shown["segments"][1]["text"]
    assert db.query(AuditEvent).filter_by(action="transcript_revealed").count() == 1
    # The stored transcript is untouched.
    db.expire_all()
    assert "1234567" in db.query(TranscriptSegment).filter_by(call_id=call.id, idx=1).one().text


def test_masking_covers_lists_sessions_and_cases(db):
    """Every surface that shows call text or the customer's number follows the privacy policy."""
    from callintel import cases
    t0 = utcnow() - timedelta(days=5)
    calls = [_call(db, [("customer", "Call me on 0300 7654321")], customer="03007654321", imported_at=t0 + timedelta(days=i))
             for i in range(2)]
    for c in calls:
        cases.attach(db, c)
        db.add(m.CallAnalysis(job_id=c.current_job_id, call_id=c.id, transcript_job_id=c.current_job_id, model="t",
                              prompt_version="1", basis="b",
                              result={"summary": "Customer gave 0300 7654321 for a callback.",
                                      "reason_for_contact": {"value": "Callback to 0300 7654321"},
                                      "customer_intent": {"value": "Callback on 0300 7654321"}}))
    db.commit()
    admin = _client(db, "boss", "admin")
    pol = admin.get("/api/policies").json()
    pol["privacy"]["mask_for"] = "agents"
    admin.put("/api/policies", json=pol)

    agent = _client(db, "ayesha", "agent", agent_name="ayesha")
    row = agent.get("/api/calls").json()["items"][0]
    assert "7654321" not in (row["intent"] or "") and row["customer_ref"].endswith("4321") and "765" not in row["customer_ref"]
    detail = agent.get(f"/api/calls/{calls[0].id}").json()
    assert "765" not in detail["customer_ref"] and "765" not in detail["case"]["customer_ref"]
    manager = _client(db, "omar", "manager")
    s = manager.post("/api/coaching/sessions", json={"agent_ref": "ayesha", "title": "Callbacks",
                                                     "call_ids": [calls[0].id]}).json()
    assert "7654321" in s["calls"][0]["call"]["summary"]  # managers see it under "agents"
    seen = agent.get(f"/api/coaching/sessions/{s['id']}").json()
    assert "7654321" not in seen["calls"][0]["call"]["summary"]

    pol["privacy"]["mask_for"] = "everyone"
    admin.put("/api/policies", json=pol)
    listing = manager.get("/api/cases").json()["items"][0]
    assert "7654321" not in listing["issue"] and "765" not in listing["customer_ref"]
    case = manager.get(f"/api/cases/{calls[0].case_id}").json()
    assert all("7654321" not in (t["summary"] or "") + (t["reason"] or "") for t in case["timeline"])
