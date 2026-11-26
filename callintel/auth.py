"""Sign-in, sessions, roles and the activity log.

Roles:
- admin:   everything, including users, settings, audio sources and scorecards.
- manager: reviews calls (roles, overrides, scoring, agents), agent reports and insights. No settings.
- agent:   read-only access to the calls recorded under their own agent name, and their own report.

Passwords are hashed with scrypt from the standard library, so offline installs need nothing extra.
The session cookie is random; only its SHA-256 is stored, so a copied database can't be used to sign in.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from callintel.db import get_db
from callintel.models import AuditEvent, Call, User, UserSession, utcnow

COOKIE = "callintel_session"
SESSION_DAYS = 7          # absolute lifetime
IDLE_HOURS = 12           # signed out after this long without using the app
TOUCH_SECONDS = 300       # how often last_seen_at is written
MIN_PASSWORD = 8
MAX_FAILURES, LOCK_SECONDS = 5, 60

DB = Annotated[Session, Depends(get_db)]


# --- passwords ---------------------------------------------------------------------------------------

_N, _R, _P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b(salt)}${b(h)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(base64.b64decode(h)))
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters for the password.")


# --- failed sign-in throttle (per username, in memory) ------------------------------------------------

_fails: dict[str, tuple[int, float]] = {}
_fails_lock = threading.Lock()


def locked_for(username: str) -> int:
    with _fails_lock:
        n, until = _fails.get(username, (0, 0.0))
    return max(0, int(until - time.monotonic())) if n >= MAX_FAILURES else 0


def note_failure(username: str) -> None:
    with _fails_lock:
        n, _ = _fails.get(username, (0, 0.0))
        n += 1
        _fails[username] = (n, time.monotonic() + LOCK_SECONDS if n >= MAX_FAILURES else 0.0)


def clear_failures(username: str) -> None:
    with _fails_lock:
        _fails.pop(username, None)


# --- sessions ----------------------------------------------------------------------------------------

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def start_session(db: Session, user: User, request: Request) -> str:
    token = secrets.token_urlsafe(32)
    now = utcnow()
    db.add(UserSession(token_hash=_hash_token(token), user_id=user.id, created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(days=SESSION_DAYS), ip=client_ip(request),
                       user_agent=(request.headers.get("user-agent") or "")[:300]))
    user.last_login_at = now
    return token


def end_sessions(db: Session, user_id: int, keep_token: str | None = None) -> None:
    keep = _hash_token(keep_token) if keep_token else None
    for s in db.scalars(select(UserSession).where(UserSession.user_id == user_id)):
        if s.token_hash != keep:
            db.delete(s)


def session_user(request: Request, db: Session) -> User | None:
    """The signed-in user for this request, or None. Expired and idle sessions are removed."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    s = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(token)))
    if not s:
        return None
    now = utcnow()
    if s.expires_at <= now or s.last_seen_at <= now - timedelta(hours=IDLE_HOURS):
        db.delete(s)
        db.commit()
        return None
    user = db.get(User, s.user_id)
    if not user or not user.active:
        return None
    if (now - s.last_seen_at).total_seconds() > TOUCH_SECONDS:
        s.last_seen_at = now
        db.commit()
    return user


def set_cookie(response, token: str) -> None:
    # HttpOnly: page scripts can't read it. SameSite=Lax: other sites can't post with it.
    # Not Secure-only, because office installs are usually plain http on the local network.
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", path="/")


def clear_cookie(response) -> None:
    response.delete_cookie(COOKIE, path="/")


# --- role checks (FastAPI dependencies) --------------------------------------------------------------

def require_user(request: Request, db: DB) -> User:
    user = session_user(request, db)
    if user is None:
        raise HTTPException(401, "Please sign in.")
    request.state.user = user
    return user


def require_manager(user: Annotated[User, Depends(require_user)]) -> User:
    if user.role not in ("admin", "manager"):
        raise HTTPException(403, "Only managers and admins can do this.")
    return user


def require_admin(user: Annotated[User, Depends(require_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Only admins can do this.")
    return user


AnyUser = Annotated[User, Depends(require_user)]
Manager = Annotated[User, Depends(require_manager)]
Admin = Annotated[User, Depends(require_admin)]


def is_agent(user: User) -> bool:
    return user.role == "agent"


def scope_calls(stmt, user: User):
    """Limit a Call query to what this user may see. Agents see only calls under their agent name."""
    if is_agent(user):
        return stmt.where(Call.agent_ref == user.agent_name) if user.agent_name else stmt.where(Call.id.is_(None))
    return stmt


def can_see_call(user: User, call: Call) -> bool:
    return not is_agent(user) or (bool(user.agent_name) and call.agent_ref == user.agent_name)


def user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


def active_admins(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True))) or 0


def user_dict(u: User) -> dict[str, Any]:
    iso = lambda d: d.isoformat(timespec="seconds") + "Z" if d else None  # noqa: E731
    return {"id": u.id, "username": u.username, "display_name": u.display_name, "role": u.role,
            "agent_name": u.agent_name, "active": u.active, "created_at": iso(u.created_at),
            "last_login_at": iso(u.last_login_at)}


# --- activity log ------------------------------------------------------------------------------------

def record(db: Session, request: Request | None, action: str, *, user: User | None = None, username: str | None = None,
           target: str | None = None, **detail: Any) -> None:
    """Add an activity entry. The caller commits (so the entry lands with the change it describes)."""
    u = user or (getattr(request.state, "user", None) if request is not None else None)
    db.add(AuditEvent(at=utcnow(), user_id=u.id if u else None, username=(u.username if u else username),
                      action=action, target=target, detail={k: v for k, v in detail.items() if v is not None},
                      ip=client_ip(request) if request is not None else None))
