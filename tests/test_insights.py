from datetime import datetime

from fastapi.testclient import TestClient

from callintel import insights
from callintel.api.app import create_app
from callintel.models import InsightRun
from tests.synthetic import COMPLAINTS, build

NOW = datetime(2026, 11, 17, 12, 0)


def oracle_llm(groups: dict[str, list[str]], drop: set[str] = frozenset()):
    """A fake model that proposes the true groups and classifies by lookup (optionally 'forgetting' some)."""
    lookup = {t: g for g, ts in groups.items() for t in ts}

    def llm(messages, schema):
        props = schema["properties"]
        if "themes" in props:
            return {"themes": [{"name": g, "description": f"{g} issues"} for g in groups]}
        if "items" in props:
            body = messages[-1]["content"].split("\n\n")[-1]
            out = []
            for line in body.splitlines():
                fid, text = line.split(": ", 1)
                if text not in drop:
                    out.append({"id": fid, "theme": lookup.get(text, "Other")})
            out.append({"id": "F999", "theme": "made-up"})  # junk is ignored
            return {"items": out}
        if "answer" in props:
            return {"answer": "Night-time speed is the main problem. About 42% of calls mention it. Billing follows."}
        if "topic" in props:
            return {"topic": "cancellations", "criterion_key": "none", "why": "asks about cancelling"}
        raise AssertionError(schema)
    return llm


def test_themes_counts_are_distinct_calls_and_code_computed(db):
    truth = build(db, NOW)
    res = insights.answer(db, oracle_llm(COMPLAINTS), "Why are customers complaining?", "complaints", "all", now=NOW)
    by = {t["name"]: t for t in res["themes"]}
    expected = {g: sum(1 for v in truth["complaint_group"].values() if v == g) for g in COMPLAINTS}
    assert {g: by[g]["calls"] for g in COMPLAINTS} == expected
    assert res["coverage"]["covered"] == 40 and res["coverage"]["calls_with_finding"] == len(truth["complaint_group"])
    assert res["themes"][0]["calls"] == max(expected.values())
    ex = res["themes"][0]["examples"][0]
    assert ex["call_id"] and ex["start"] == 10.0  # evidence line 1 -> segment start
    # The model's sentence with a number is dropped; the others stay.
    assert res["narrative"] == "Night-time speed is the main problem. Billing follows."
    assert "%" in res["headline"] and str(res["coverage"]["covered"]) in res["headline"]


def test_unassigned_facts_go_to_visible_other(db):
    build(db, NOW)
    dropped = {COMPLAINTS["sim"][0]}
    res = insights.answer(db, oracle_llm(COMPLAINTS, drop=dropped), "q", "complaints", "all", now=NOW)
    other = next(t for t in res["themes"] if t["name"] == "Other")
    assert res["themes"][-1]["name"] == "Other" and {e["text"] for e in other["examples"]} == dropped
    assert sum(t["mentions"] for t in res["themes"]) == res["coverage"]["facts"]


def test_date_window_and_empty_answer(db):
    truth = build(db, NOW)
    res = insights.answer(db, oracle_llm(COMPLAINTS), "q", "complaints", "this_month", now=NOW)
    assert res["coverage"]["calls_in_window"] == len(truth["this_month"]) < 40
    empty = insights.answer(db, oracle_llm(COMPLAINTS), "q", "cancellations", "all",
                            now=datetime(2020, 1, 1))  # before any call
    assert empty["themes"] == [] and empty["headline"].startswith("No cancellations found in 0")


def test_cancellations_and_outdated_analyses(db):
    truth = build(db, NOW)
    from callintel.models import CallAnalysis
    a = db.query(CallAnalysis).first()
    a.prompt_version = "4"  # older analysis: has no cancellation field
    db.commit()
    res = insights.answer(db, None, "Why are customers cancelling?", "cancellations", "all", now=NOW)
    assert res["coverage"]["outdated"] == 1 and res["coverage"]["covered"] == 39
    assert sum(t["calls"] for t in res["themes"]) == len(truth["cancel"]) - (1 if a.call_id in truth["cancel"] else 0)


def test_agents_on_closing_with_missing_agents(db):
    truth = build(db, NOW)
    res = insights.answer(db, None, "Which agents struggle with closing?", "agent_criterion", "all",
                          criterion_key=truth["closing_key"], now=NOW)
    rows = {r["agent"]: r for r in res["rows"]}
    assert rows["agent_b"]["fail_or_partial_pct"] == 100.0 and rows["agent_a"]["fail_or_partial_pct"] == 0.0
    assert res["rows"][0]["agent"] == "agent_b" and res["rows"][-1]["agent"] is None
    assert res["coverage"]["no_agent"] == rows[None]["evaluations"] == 8
    assert "had no agent recorded" in res["headline"]
    qa = insights.answer(db, None, "q", "qa_failures", "all", now=NOW)
    assert qa["rows"][0]["key"] == truth["closing_key"]


def test_run_via_api_presets_and_planner(db):
    build(db, NOW)
    client = TestClient(create_app())
    opts = client.get("/api/insights/options").json()
    assert len(opts["presets"]) >= 6 and any("clos" in c["key"] for c in opts["criteria"])
    r = client.post("/api/insights", json={"question": "Which agents struggle with closing sales?", "window": "all"})
    run = db.get(InsightRun, r.json()["id"])
    insights.execute_run(db, run, oracle_llm(COMPLAINTS))
    d = client.get(f"/api/insights/{run.id}").json()
    assert d["status"] == "completed" and d["topic"] == "agent_criterion" and d["result"]["rows"]

    r = client.post("/api/insights", json={"question": "Why do people leave us?", "window": "all"})
    run = db.get(InsightRun, r.json()["id"])
    insights.execute_run(db, run, oracle_llm({"Competition": ["Moving to a competitor because of slow internet"]}))
    d = client.get(f"/api/insights/{run.id}").json()
    assert d["topic"] == "cancellations" and d["result"]["kind"] == "themes"
    assert len(client.get("/api/insights").json()) == 2


def test_free_question_without_llm_is_a_clear_failure(db):
    run = InsightRun(question="Something custom?", params={"window": "all"})
    db.add(run)
    db.commit()
    insights.execute_run(db, run, None)
    assert run.status == "failed" and "Turn on conversation analysis" in run.error


def test_unanswerable_guard_targets_process_and_detail_questions():
    # The reported bug: a yes/no about collecting names must not be routed to "reasons for calling".
    assert insights.unanswerable_reason("do we ask customer names?")
    assert insights.unanswerable_reason("Do we ask customers for their email address?")
    assert insights.unanswerable_reason("are our agents following the script?")
    assert insights.unanswerable_reason("what is our refund policy?")
    # Real content questions must still reach the router.
    assert insights.unanswerable_reason("why are customers cancelling?") is None
    assert insights.unanswerable_reason("which agents struggle with closing sales?") is None
    assert insights.unanswerable_reason("how are our agents doing on closing?") is None
    assert insights.unanswerable_reason("what are customers asking for that we don't offer?") is None
    assert insights.unanswerable_reason("do we have complaints about billing?") is None
    assert insights.unanswerable_reason("what do customers say about our refund policy?") is None


def test_unanswerable_question_is_refused_without_calling_the_router(db):
    def planner_should_not_run(messages, schema):
        raise AssertionError("the router must not run for an unanswerable question")

    run = InsightRun(question="do we ask customer names?", params={"window": "all"})
    db.add(run)
    db.commit()
    insights.execute_run(db, run, planner_should_not_run)
    assert run.status == "completed" and run.topic == "unsupported"
    assert run.result["kind"] == "unsupported"
    assert "name" in (run.result.get("narrative") or "").lower()



def test_named_terms_flag_restrictions():
    assert insights.named_terms("What do customers in Peshawar keep calling about?") == ["Peshawar"]
    assert insights.named_terms("How many mentioned our 5G launch?") == ["5G"]
    assert insights.named_terms("Which QA criteria are most often failed?") == []


def test_adjusted_topic_still_warns_and_old_answers_are_flagged(db):
    build(db, NOW)
    client = TestClient(create_app())
    # "Adjust" sends a topic, which skips planning; the answer must still say it isn't narrowed to 5G
    r = client.post("/api/insights", json={"question": "Did anyone mention 5G?", "window": "all", "topic": "complaints"})
    run = db.get(InsightRun, r.json()["id"])
    insights.execute_run(db, run, oracle_llm(COMPLAINTS))
    d = client.get(f"/api/insights/{run.id}").json()
    assert "5G" in d["result"]["warning"] and d["unchecked_names"] == []

    # an answer saved before scope checks existed: no restriction recorded, no warning
    old = InsightRun(question="Did anyone mention 5G?", topic="complaints", status="completed",
                     params={"window": "all"}, result={"kind": "themes", "headline": "x"})
    db.add(old)
    db.commit()
    assert client.get(f"/api/insights/{old.id}").json()["unchecked_names"] == ["5G"]
