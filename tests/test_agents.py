from fastapi.testclient import TestClient

from callintel.api.app import create_app
from callintel.models import AudioSource, Call
from callintel.sources.scanner import scan_source
from tests.synthetic import build


def test_overview_lists_agents_alphabetically_with_their_weak_spot(db):
    truth = build(db)
    client = TestClient(create_app())
    o = client.get("/api/agents", params={"window": "all"}).json()
    assert [a["agent"] for a in o["agents"]] == ["agent_a", "agent_b", "agent_c"]
    sid = str(o["scorecards"][0]["id"])
    a, b, c = o["agents"]
    assert a["calls"] == 16 and b["calls"] == 8 and c["calls"] == 8 and o["no_agent"]["calls"] == 8
    assert a["scores"][sid]["avg_pct"] == 100 and a["weakest"] is None
    assert b["weakest"]["missed_pct"] == 100 and "los" in b["weakest"]["name"].lower()
    assert c["scores"][sid]["avg_pct"] < 100
    assert b["scores"][sid]["avg_pct"] < c["scores"][sid]["avg_pct"]  # partial earns more than fail
    assert truth["closing_key"]
    assert client.get("/api/agents", params={"window": "nope"}).status_code == 422


def test_assign_team_then_compare_agent_with_team(db):
    build(db)
    client = TestClient(create_app())
    ids = [c.id for c in db.query(Call).filter(Call.agent_ref.in_(["agent_a", "agent_b"]))]
    assert client.post("/api/calls/assign", json={"call_ids": ids, "team_ref": " Sales "}).json()["updated"] == 24

    d = client.get("/api/agents/detail", params={"name": "agent_b", "window": "all"}).json()
    assert d["team"] == "Sales" and d["compare_label"] == "Team Sales" and d["calls"] == 8
    card = d["scorecards"][0]
    weakest = card["criteria"][0]  # weakest first
    assert "los" in weakest["name"].lower() and weakest["pass_pct"] == 0
    assert weakest["peer_pass_pct"] == round(100 * 16 / 24, 1)  # team = agent_a (pass) + agent_b (fail)
    assert card["agent"]["calls"] == 8 and card["trend"] and len(d["recent"]) == 8
    o = client.get("/api/agents", params={"window": "all"}).json()
    assert o["teams"][0]["team"] == "Sales" and o["teams"][0]["agents"] == 2

    # PATCH changes only the fields sent; an empty name clears it
    cid = ids[0]
    r = client.patch(f"/api/calls/{cid}", json={"agent_ref": ""}).json()
    assert r["agent_ref"] is None and r["team_ref"] == "Sales"
    assert client.get("/api/agents/detail", params={"name": "nobody"}).status_code == 404
    assert "agent_c" in client.get("/api/agents/names").json()["agents"]


def test_folder_source_names_agent_from_subfolder_and_sets_team(db, tmp_path, tone):
    import os
    import time
    for rel in ("inbox/Ali/one.wav", "inbox/top.wav"):
        p = tone(rel, freq=300 + len(rel))
        os.utime(p, (time.time() - 120, time.time() - 120))
    src = AudioSource(type="local_folder", name="PBX", config={"path": str(tmp_path / "inbox"), "recursive": True,
                                                               "agent_from_subfolder": True, "team": "Support"})
    db.add(src)
    db.commit()
    scan_source(db, src)
    got = {c.original_filename: (c.agent_ref, c.team_ref) for c in db.query(Call)}
    assert got == {"one.wav": ("Ali", "Support"), "top.wav": (None, "Support")}
