from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from callintel import overview
from callintel.auth import Manager
from callintel.db import get_db

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]


@router.get("/overview")
def get_overview(db: DB, user: Manager, window: str = "last_90"):
    return overview.summary(db, user, window)
