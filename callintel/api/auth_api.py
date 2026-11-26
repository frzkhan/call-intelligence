"""Signing in and out, first-run setup, users, and the activity log."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from callintel import auth
from callintel.auth import DB, Admin, AnyUser
from callintel.models import AuditEvent, User, UserSession

router = APIRouter(prefix="/api")

Role = Literal["admin", "manager", "agent"]


def _username(v: str) -> str:
    v = v.strip().lower()
    if not re.fullmatch(r"[a-z0-9._@-]{2,80}", v):
        raise ValueError("Use 2–80 letters, numbers, dots, dashes or underscores, without spaces.")
    return v


class Credentials(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=500)


class SetupIn(BaseModel):
    username: str
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(max_length=500)

    @field_validator("username")
    @classmethod
    def _u(cls, v: str) -> str:
        return _username(v)


@router.get("/auth/state")
def auth_state(request: Request, db: DB):
    """Public: who is signed in, or whether the first admin still has to be created."""
    if auth.user_count(db) == 0:
        return {"setup_required": True, "user": None}
    u = auth.session_user(request, db)
    return {"setup_required": False, "user": auth.user_dict(u) if u else None}


@router.post("/auth/setup")
def setup(body: SetupIn, request: Request, response: Response, db: DB):
    """Create the first admin. Only works while there are no users at all."""
    if auth.user_count(db) > 0:
        raise HTTPException(409, "Setup is already done. Sign in instead.")
    auth.check_password_rules(body.password)
    u = User(username=body.username, display_name=body.display_name.strip(),
             password_hash=auth.hash_password(body.password), role="admin", active=True)
    db.add(u)
    db.flush()
    token = auth.start_session(db, u, request)
    auth.record(db, request, "setup", user=u, target=f"user:{u.username}")
    db.commit()
    auth.set_cookie(response, token)
    return {"user": auth.user_dict(u)}


@router.post("/auth/login")
def login(body: Credentials, request: Request, response: Response, db: DB):
    name = body.username.strip().lower()
    wait = auth.locked_for(name)
    if wait:
        raise HTTPException(429, f"Too many wrong passwords. Try again in {wait} seconds.")
    u = db.scalar(select(User).where(User.username == name))
    if not u or not u.active or not auth.verify_password(body.password, u.password_hash):
        auth.note_failure(name)
        auth.record(db, request, "login_failed", username=name[:80],
                    reason="inactive" if u and not u.active else None)
        db.commit()
        raise HTTPException(401, "Wrong username or password.")
    auth.clear_failures(name)
    token = auth.start_session(db, u, request)
    auth.record(db, request, "login", user=u)
    db.commit()
    auth.set_cookie(response, token)
    return {"user": auth.user_dict(u)}


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: DB):
    u = auth.session_user(request, db)
    token = request.cookies.get(auth.COOKIE)
    if u and token:
        s = db.scalar(select(UserSession).where(UserSession.token_hash == auth._hash_token(token)))
        if s:
            db.delete(s)
        auth.record(db, request, "logout", user=u)
        db.commit()
    auth.clear_cookie(response)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=500)
    new_password: str = Field(max_length=500)


@router.post("/auth/password")
def change_own_password(body: PasswordChange, user: AnyUser, request: Request, db: DB):
    if not auth.verify_password(body.current_password, user.password_hash):
        raise HTTPException(403, "Your current password is wrong.")
    auth.check_password_rules(body.new_password)
    user.password_hash = auth.hash_password(body.new_password)
    auth.end_sessions(db, user.id, keep_token=request.cookies.get(auth.COOKIE))  # sign out other browsers
    auth.record(db, request, "password_changed", user=user)
    db.commit()
    return {"ok": True}


# --- users (admin) -----------------------------------------------------------------------------------

class UserIn(BaseModel):
    username: str
    display_name: str = Field(min_length=1, max_length=200)
    role: Role
    agent_name: str | None = Field(default=None, max_length=200)
    password: str = Field(max_length=500)

    @field_validator("username")
    @classmethod
    def _u(cls, v: str) -> str:
        return _username(v)


class UserPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: Role | None = None
    agent_name: str | None = Field(default=None, max_length=200)
    active: bool | None = None


class PasswordReset(BaseModel):
    password: str = Field(max_length=500)


def _agent_name(role: str, v: str | None) -> str | None:
    v = (v or "").strip() or None
    if role == "agent" and not v:
        raise HTTPException(422, "Agents need an agent name: the name their calls are recorded under.")
    return v if role == "agent" else None


@router.get("/users")
def list_users(_: Admin, db: DB):
    return [auth.user_dict(u) for u in db.scalars(select(User).order_by(User.active.desc(), User.display_name))]


@router.post("/users", status_code=201)
def create_user(body: UserIn, admin: Admin, request: Request, db: DB):
    if db.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, f"The username “{body.username}” is taken.")
    auth.check_password_rules(body.password)
    u = User(username=body.username, display_name=body.display_name.strip(), role=body.role,
             agent_name=_agent_name(body.role, body.agent_name), password_hash=auth.hash_password(body.password),
             active=True)
    db.add(u)
    db.flush()
    auth.record(db, request, "user_created", target=f"user:{u.username}", role=u.role, agent_name=u.agent_name)
    db.commit()
    return auth.user_dict(u)


def _user_or_404(db, uid: int) -> User:
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "User not found")
    return u


@router.patch("/users/{uid}")
def update_user(uid: int, body: UserPatch, admin: Admin, request: Request, db: DB):
    u = _user_or_404(db, uid)
    sent = body.model_fields_set
    role = body.role if "role" in sent and body.role else u.role
    active = body.active if "active" in sent and body.active is not None else u.active
    if u.role == "admin" and u.active and (role != "admin" or not active) and auth.active_admins(db) <= 1:
        raise HTTPException(409, "This is the only admin. Make someone else an admin first.")
    changes = {}
    if "display_name" in sent and body.display_name:
        u.display_name = body.display_name.strip()
    if role != u.role:
        changes["role"] = f"{u.role} → {role}"
        u.role = role
    if "agent_name" in sent or "role" in sent:
        new_agent = _agent_name(role, body.agent_name if "agent_name" in sent else u.agent_name)
        if new_agent != u.agent_name:
            changes["agent_name"] = new_agent
        u.agent_name = new_agent
    if active != u.active:
        changes["active"] = active
        u.active = active
    if "role" in changes or "agent_name" in changes or changes.get("active") is False:
        auth.end_sessions(db, u.id)  # access changed: sign them in again
    auth.record(db, request, "user_updated", target=f"user:{u.username}", **changes)
    db.commit()
    return auth.user_dict(u)


@router.post("/users/{uid}/password")
def reset_password(uid: int, body: PasswordReset, admin: Admin, request: Request, db: DB):
    u = _user_or_404(db, uid)
    auth.check_password_rules(body.password)
    u.password_hash = auth.hash_password(body.password)
    auth.end_sessions(db, u.id)
    auth.clear_failures(u.username)
    auth.record(db, request, "password_reset", target=f"user:{u.username}")
    db.commit()
    return {"ok": True}


# --- activity log (admin) ----------------------------------------------------------------------------

@router.get("/audit")
def activity(_: Admin, db: DB, limit: int = 100, before_id: int | None = None, action: str | None = None,
             username: str | None = None):
    stmt = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(max(1, min(limit, 500)))
    if before_id:
        stmt = stmt.where(AuditEvent.id < before_id)
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    if username:
        stmt = stmt.where(AuditEvent.username == username.strip().lower())
    iso = lambda d: d.isoformat(timespec="seconds") + "Z" if isinstance(d, datetime) else None  # noqa: E731
    return [{"id": e.id, "at": iso(e.at), "username": e.username, "action": e.action, "target": e.target,
             "detail": e.detail or {}, "ip": e.ip} for e in db.scalars(stmt)]
