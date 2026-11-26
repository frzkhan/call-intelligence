import hashlib

import pytest
from fastapi.testclient import TestClient

from callintel import auth
from callintel.api.app import create_app
from callintel.models import AuditEvent, Call, User

pytestmark = pytest.mark.real_auth


def _calls(db):
    for i, agent in enumerate(["ayesha", "bilal", None]):
        db.add(Call(original_filename=f"c{i}.wav", file_size=1, sha256=hashlib.sha256(str(i).encode()).hexdigest(),
                    import_method="upload", agent_ref=agent))
    db.commit()
    return {c.agent_ref: c.id for c in db.query(Call)}


def _client(db, username, role, agent_name=None, password="password123"):
    db.add(User(username=username, display_name=username.title(), role=role, agent_name=agent_name, active=True,
                password_hash=auth.hash_password(password)))
    db.commit()
    c = TestClient(create_app())
    assert c.post("/api/auth/login", json={"username": username, "password": password}).status_code == 200
    return c


def test_first_run_setup_then_sign_in_and_out(db):
    c = TestClient(create_app())
    assert c.get("/api/auth/state").json() == {"setup_required": True, "user": None}
    assert c.get("/api/calls").status_code == 401
    assert c.post("/api/auth/setup", json={"username": "Owner", "display_name": "Owner", "password": "short"}).status_code == 422
    r = c.post("/api/auth/setup", json={"username": "Owner", "display_name": "The Owner", "password": "correct horse"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin" and r.json()["user"]["username"] == "owner"
    assert c.get("/api/calls").status_code == 200  # setup signs you in
    assert TestClient(create_app()).post("/api/auth/setup", json={
        "username": "x2", "display_name": "x", "password": "another one"}).status_code == 409

    c.post("/api/auth/logout")
    assert c.get("/api/calls").status_code == 401
    fresh = TestClient(create_app())
    assert fresh.post("/api/auth/login", json={"username": "owner", "password": "nope nope"}).status_code == 401
    assert fresh.post("/api/auth/login", json={"username": "OWNER", "password": "correct horse"}).status_code == 200
    assert fresh.get("/api/auth/state").json()["user"]["display_name"] == "The Owner"
    actions = [e.action for e in db.query(AuditEvent).order_by(AuditEvent.id)]
    assert actions == ["setup", "logout", "login_failed", "login"]
    # only a hash of the cookie is stored
    token = fresh.cookies.get(auth.COOKIE)
    assert token and all(s.token_hash != token for s in db.query(auth.UserSession))


def test_wrong_passwords_lock_the_account_briefly(db):
    db.add(User(username="sam", display_name="Sam", role="manager", active=True,
                password_hash=auth.hash_password("rightpassword")))
    db.commit()
    c = TestClient(create_app())
    for _ in range(auth.MAX_FAILURES):
        assert c.post("/api/auth/login", json={"username": "sam", "password": "wrong"}).status_code == 401
    r = c.post("/api/auth/login", json={"username": "sam", "password": "rightpassword"})
    assert r.status_code == 429 and "Try again" in r.json()["detail"]
    auth.clear_failures("sam")


def test_roles(db):
    ids = _calls(db)
    admin = _client(db, "boss", "admin")
    manager = _client(db, "mona", "manager")
    agent = _client(db, "ayesha", "agent", agent_name="ayesha")

    # agent: only their own calls, everywhere
    assert [c["id"] for c in agent.get("/api/calls").json()["items"]] == [ids["ayesha"]]
    assert agent.get("/api/calls/stats").json()["total"] == 1
    assert agent.get(f"/api/calls/{ids['bilal']}").status_code == 404
    assert agent.get(f"/api/calls/{ids['bilal']}/audio").status_code == 404
    assert agent.get(f"/api/calls/{ids['ayesha']}").status_code == 200
    denied = db.query(AuditEvent).filter_by(action="access_denied").all()
    assert {e.target for e in denied} == {f"call:{ids['bilal']}"} and {e.username for e in denied} == {"ayesha"}
    assert agent.get("/api/agents/detail", params={"name": "bilal"}).status_code == 403
    assert agent.get("/api/agents/detail", params={"name": "ayesha"}).status_code == 200
    assert agent.get("/api/agents").status_code == 403
    assert agent.get("/api/insights").status_code == 403
    assert agent.patch(f"/api/calls/{ids['ayesha']}", json={"agent_ref": "someone"}).status_code == 403
    assert agent.get("/api/scorecards").status_code == 200  # may read what they're scored on
    assert "data_dir" not in agent.get("/api/system").json()

    # manager: review work, no settings or users
    assert manager.get("/api/calls").json()["total"] == 3
    assert manager.patch(f"/api/calls/{ids[None]}", json={"agent_ref": "bilal"}).status_code == 200
    assert manager.get("/api/insights").status_code == 200
    assert manager.get("/api/sources").status_code == 403
    assert manager.put("/api/settings", json=manager.get("/api/settings").json()).status_code == 403
    assert manager.post("/api/scorecards", json={"name": "x", "criteria": [{"name": "a", "weight": 1}]}).status_code == 403
    assert manager.get("/api/users").status_code == 403

    # admin: everything, and every change is in the activity log
    assert admin.get("/api/sources").status_code == 200
    assert admin.put("/api/settings", json=admin.get("/api/settings").json()).status_code == 200
    log = admin.get("/api/audit").json()
    assert {"settings_changed", "call_agent_set", "call_viewed"} <= {e["action"] for e in log}
    assert any(e["action"] == "call_agent_set" and e["username"] == "mona" for e in log)


def test_admin_manages_users_and_cannot_remove_the_last_admin(db):
    admin = _client(db, "boss", "admin")
    me = admin.get("/api/auth/state").json()["user"]
    r = admin.post("/api/users", json={"username": "new.agent", "display_name": "New", "role": "agent",
                                       "password": "password123"})
    assert r.status_code == 422  # agents need an agent name
    r = admin.post("/api/users", json={"username": "new.agent", "display_name": "New", "role": "agent",
                                       "agent_name": "Ayesha", "password": "password123"})
    assert r.status_code == 201
    uid = r.json()["id"]
    assert admin.post("/api/users", json={"username": "new.agent", "display_name": "x", "role": "manager",
                                          "password": "password123"}).status_code == 409
    assert admin.patch(f"/api/users/{me['id']}", json={"role": "manager"}).status_code == 409
    assert admin.patch(f"/api/users/{me['id']}", json={"active": False}).status_code == 409

    # the new user signs in; changing their role signs them out
    them = TestClient(create_app())
    assert them.post("/api/auth/login", json={"username": "new.agent", "password": "password123"}).status_code == 200
    assert admin.patch(f"/api/users/{uid}", json={"role": "manager"}).json()["agent_name"] is None
    assert them.get("/api/calls").status_code == 401
    # an admin password reset also signs them out; the old password stops working
    assert them.post("/api/auth/login", json={"username": "new.agent", "password": "password123"}).status_code == 200
    assert admin.post(f"/api/users/{uid}/password", json={"password": "brand-new-pass"}).status_code == 200
    assert them.get("/api/calls").status_code == 401
    assert them.post("/api/auth/login", json={"username": "new.agent", "password": "password123"}).status_code == 401
    # deactivated users can't sign in
    admin.patch(f"/api/users/{uid}", json={"active": False})
    assert them.post("/api/auth/login", json={"username": "new.agent", "password": "brand-new-pass"}).status_code == 401


def test_own_password_change_keeps_this_browser_signed_in(db):
    c = _client(db, "boss", "admin")
    second = TestClient(create_app())
    assert second.post("/api/auth/login", json={"username": "boss", "password": "password123"}).status_code == 200
    assert c.post("/api/auth/password", json={"current_password": "wrong-one", "new_password": "x" * 10}).status_code == 403
    assert c.post("/api/auth/password", json={"current_password": "password123", "new_password": "x" * 10}).status_code == 200
    assert c.get("/api/calls").status_code == 200
    assert second.get("/api/calls").status_code == 401


def test_writes_from_another_site_are_refused(db):
    c = _client(db, "boss", "admin")
    r = c.patch("/api/calls/1", json={"agent_ref": "x"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert c.get("/api/calls", headers={"Origin": "http://evil.example"}).status_code == 200  # reads are fine
