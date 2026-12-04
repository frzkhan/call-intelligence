"""The one path every recording takes into the system (upload, folder source, CLI)."""
from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from callintel import config, jobs
from callintel.models import AudioAsset, Call
from callintel.pipeline.audio import AudioError, probe


class IngestError(Exception):
    """The recording was rejected; message is shown to the user as-is."""


@dataclass
class IngestResult:
    call: Call
    created: bool  # False = this exact recording was already imported

    @property
    def message(self) -> str:
        if self.created:
            return "Imported and queued for processing."
        return f"Already imported as call #{self.call.id} ({self.call.original_filename})."


ALLOWED_META = ("external_call_id", "agent_ref", "team_ref", "direction", "customer_ref")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ingest_file(db: Session, src: Path, original_filename: str, *, import_method: str,
                source_id: int | None = None, meta: dict[str, Any] | None = None,
                move: bool = False) -> IngestResult:
    """Validate, deduplicate, store the original untouched, and queue processing.

    move=True moves src (a temp upload) instead of copying it.
    """
    ext = Path(original_filename).suffix.lower()
    if ext not in config.SUPPORTED_EXTENSIONS:
        raise IngestError(f"'{ext or 'no extension'}' files are not supported. "
                          f"Supported formats: {', '.join(sorted(e[1:].upper() for e in config.SUPPORTED_EXTENSIONS))}.")
    if not src.exists() or src.stat().st_size == 0:
        raise IngestError("The file is empty (0 bytes).")

    digest = sha256_file(src)
    existing = db.scalar(select(Call).where(Call.sha256 == digest))
    if existing:
        if move:
            src.unlink(missing_ok=True)
        return IngestResult(existing, created=False)

    try:
        info = probe(src)
    except AudioError as e:
        raise IngestError(str(e)) from e

    meta = {k: (str(v).strip() or None) for k, v in (meta or {}).items() if k in ALLOWED_META and v is not None}
    if meta.get("direction") not in (None, "inbound", "outbound"):
        raise IngestError("direction must be 'inbound' or 'outbound'.")

    size = src.stat().st_size
    call = Call(original_filename=original_filename, file_size=size, sha256=digest, format=info.format,
                codec=info.codec, duration_s=info.duration_s, sample_rate=info.sample_rate, channels=info.channels,
                import_method=import_method, source_id=source_id, **meta)
    db.add(call)
    try:
        db.flush()
    except IntegrityError:  # same file imported concurrently by another path
        db.rollback()
        existing = db.scalar(select(Call).where(Call.sha256 == digest))
        if existing is None:
            raise
        return IngestResult(existing, created=False)
    if call.customer_ref:
        from callintel import cases
        cases.attach(db, call)

    dest_dir = config.audio_dir(call.id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"original{ext}"
    try:
        if move:
            shutil.move(str(src), dest)
        else:
            shutil.copy2(src, dest)
        db.add(AudioAsset(call_id=call.id, kind="original", path=str(dest.relative_to(config.DATA_DIR)),
                          format=info.format, sample_rate=info.sample_rate, channels=info.channels, size=size))
        jobs.enqueue(db, call, reason="import")
        db.commit()
    except BaseException:
        db.rollback()
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    db.refresh(call)
    return IngestResult(call, created=True)
