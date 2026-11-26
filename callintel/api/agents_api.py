from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from callintel import agents
from callintel.auth import AnyUser, Manager
from callintel.db import get_db
from callintel.insights import InsightError

router = APIRouter(prefix="/api/agents")
DB = Annotated[Session, Depends(get_db)]


@router.get("")
def agent_overview(db: DB, _: Manager, window: str = "last_90"):
    try:
        return agents.overview(db, window)
    except InsightError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/names")
def agent_names(db: DB, _: Manager):
    return agents.names(db)


@router.get("/detail")
def agent_detail(name: str, db: DB, user: AnyUser, window: str = "last_90"):
    if user.role == "agent" and name != user.agent_name:
        raise HTTPException(403, "You can only see your own report.")
    try:
        d = agents.detail(db, name, window)
    except InsightError as e:
        raise HTTPException(422, str(e)) from e
    if d is None:
        raise HTTPException(404, f"No calls are recorded for agent “{name}”.")
    return d
