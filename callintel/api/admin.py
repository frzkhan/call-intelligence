"""Settings, audio sources and system status."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from callintel import __version__, auth, config
from callintel.api.serialize import source_dict
from callintel.auth import Admin, AnyUser, Manager
from callintel.db import get_db
from callintel.models import AudioSource, AudioSourceItem
from callintel.pipeline.analyze import list_models
from callintel.pipeline.asr import model_repo
from callintel.settings import PoliciesSettings, ProcessingSettings, get_policies, get_processing, put_policies, put_processing
from callintel.sources.base import SourceError
from callintel.sources.registry import CONNECTORS, get_connector
from callintel.sources.scanner import scan_source

router = APIRouter(prefix="/api")
DB = Annotated[Session, Depends(get_db)]


# --- processing settings -------------------------------------------------------------------------

@router.get("/settings")
def read_settings(db: DB, _: Manager):
    return get_processing(db).model_dump()


@router.put("/settings")
def write_settings(body: ProcessingSettings, db: DB, _: Admin, request: Request):
    """Applies to jobs queued from now on; each job keeps a snapshot of the settings it ran with."""
    before = get_processing(db).model_dump()
    out = put_processing(db, body).model_dump()
    changed = sorted(f"{k}.{f}" for k, v in out.items() if isinstance(v, dict)
                     for f in v if before.get(k, {}).get(f) != v[f])
    auth.record(db, request, "settings_changed", fields=changed)
    db.commit()
    return out


# --- retention, flags and required phrases -------------------------------------------------------

@router.get("/policies")
def read_policies(db: DB, _: Manager):
    return get_policies(db).model_dump()


@router.put("/policies")
def write_policies(body: PoliciesSettings, db: DB, _: Admin, request: Request):
    before = get_policies(db).model_dump()
    out = put_policies(db, body).model_dump()
    changed = sorted(f"{k}.{f}" for k, v in out.items() if isinstance(v, dict)
                     for f in v if before.get(k, {}).get(f) != v[f])
    auth.record(db, request, "policies_changed", fields=changed)
    db.commit()
    return out


# --- system status -------------------------------------------------------------------------------

def _hf_cached(repo: str) -> bool:
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    return (hub / f"models--{repo.replace('/', '--')}").is_dir()


@router.get("/system")
def system_status(request: Request, db: DB, user: AnyUser):
    s = get_processing(db)
    if user.role != "admin":  # the sidebar only needs to know whether processing is running
        sup = getattr(request.app.state, "worker", None)
        return {"version": __version__, "worker": sup.status() if sup else {"managed": False, "running": None}}
    sup = getattr(request.app.state, "worker", None)
    asr_repo = model_repo(s.asr.backend, s.asr.model)
    return {
        "version": __version__,
        "data_dir": str(config.DATA_DIR),
        "offline_processing": not config.ALLOW_MODEL_DOWNLOADS,
        "worker": sup.status() if sup else {"managed": False, "running": None},
        "backends": {name: importlib.util.find_spec(mod) is not None for name, mod in
                     (("mlx", "mlx_whisper"), ("faster", "faster_whisper"), ("pyannote", "pyannote.audio"))},
        "models": {"asr": {"repo": asr_repo, "cached": _hf_cached(asr_repo)},
                   "diarization": {"repo": s.diarization.pipeline, "cached": _hf_cached(s.diarization.pipeline)}},
        "analysis": analysis_status(s.analysis.base_url, s.analysis.model, s.analysis.enabled),
    }


def analysis_status(base_url: str, model: str, enabled: bool) -> dict[str, Any]:
    installed = list_models(base_url)
    return {"enabled": enabled, "base_url": base_url, "model": model, "reachable": installed is not None,
            "installed": installed is not None and model in installed, "available": installed or []}


@router.get("/analysis/models")
def analysis_models(base_url: str, _: Admin):
    """Models installed in an Ollama server (for the Settings model picker). Local addresses only."""
    from callintel.settings import is_local_url

    if not is_local_url(base_url):
        raise HTTPException(400, "Only servers on this computer or the local network are allowed.")
    return analysis_status(base_url.rstrip("/"), "", True)


# --- audio sources -------------------------------------------------------------------------------

@router.get("/source-types")
def source_types(_: Admin):
    return [{"type": c.type, "label": c.label, "description": c.description,
             "config_schema": c.config_model.model_json_schema()} for c in CONNECTORS.values()]


def _counts(db: Session, source_id: int) -> dict[str, int]:
    rows = db.execute(select(AudioSourceItem.status, func.count()).where(AudioSourceItem.source_id == source_id)
                      .group_by(AudioSourceItem.status)).all()
    return {status: n for status, n in rows}


@router.get("/sources")
def list_sources(db: DB, _: Admin):
    return [source_dict(s, _counts(db, s.id)) for s in db.scalars(select(AudioSource).order_by(AudioSource.id))]


class SourceIn(BaseModel):
    type: str
    name: str = Field(min_length=1, max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class SourcePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: dict[str, Any] | None = None
    enabled: bool | None = None


def _validated(type_: str, cfg: dict[str, Any]) -> dict[str, Any]:
    try:
        return get_connector(type_).validate_config(cfg)
    except KeyError as e:
        raise HTTPException(400, str(e)) from e
    except SourceError as e:
        raise HTTPException(400, str(e)) from e
    except ValidationError as e:
        raise HTTPException(400, "; ".join(err["msg"] for err in e.errors())) from e


@router.post("/sources", status_code=201)
def create_source(body: SourceIn, db: DB, _: Admin, request: Request):
    src = AudioSource(type=body.type, name=body.name.strip(), config=_validated(body.type, body.config),
                      enabled=body.enabled)
    db.add(src)
    db.flush()
    auth.record(db, request, "source_added", target=f"source:{src.id}", name=src.name, config=src.config)
    db.commit()
    return source_dict(src)


def _source_or_404(db: Session, source_id: int) -> AudioSource:
    s = db.get(AudioSource, source_id)
    if not s:
        raise HTTPException(404, "Source not found")
    return s


@router.patch("/sources/{source_id}")
def update_source(source_id: int, body: SourcePatch, db: DB, _: Admin, request: Request):
    s = _source_or_404(db, source_id)
    if body.name is not None:
        s.name = body.name.strip()
    if body.config is not None:
        s.config = _validated(s.type, {**s.config, **body.config})
    if body.enabled is not None:
        s.enabled = body.enabled
    auth.record(db, request, "source_changed", target=f"source:{s.id}", name=s.name, enabled=s.enabled)
    db.commit()
    return source_dict(s, _counts(db, s.id))


@router.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: int, db: DB, _: Admin, request: Request):
    """Removes the source configuration only. Imported calls and the folder's files are kept."""
    s = _source_or_404(db, source_id)
    auth.record(db, request, "source_removed", target=f"source:{s.id}", name=s.name)
    db.delete(s)
    db.commit()


@router.post("/sources/{source_id}/scan")
def scan_now(source_id: int, request: Request, db: DB, _: Admin):
    s = _source_or_404(db, source_id)
    scanner = getattr(request.app.state, "scanner", None)
    lock = scanner.lock if scanner else None
    try:
        if lock:
            with lock:
                counts = scan_source(db, s)
        else:
            counts = scan_source(db, s)
    except SourceError as e:
        raise HTTPException(400, str(e)) from e
    return {"scan": counts, "source": source_dict(s, _counts(db, s.id))}
