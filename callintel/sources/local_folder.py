from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from callintel.config import SUPPORTED_EXTENSIONS
from callintel.sources.base import AudioSourceConnector, DiscoveredRecording, SourceError


class LocalFolderConfig(BaseModel):
    path: str = Field(description="Folder to watch, e.g. D:\\Recordings or \\\\pbx\\exports")
    recursive: bool = True
    poll_seconds: int = Field(default=15, ge=5, le=3600)
    # e.g. Recordings/Ali/0312.wav -> agent "Ali". Only the first folder level below `path` counts.
    agent_from_subfolder: bool = False
    team: str | None = Field(default=None, max_length=200, description="Team for every call from this folder")

    @field_validator("team")
    @classmethod
    def _team(cls, v: str | None) -> str | None:
        return (v or "").strip() or None

    @field_validator("path")
    @classmethod
    def _expand(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Folder path is required.")
        return str(Path(os.path.expanduser(v)))


class LocalFolderSource(AudioSourceConnector):
    """Watches a local or network folder. Files are copied in; the folder is never modified."""

    type = "local_folder"
    label = "Local or network folder"
    description = "Imports new recordings placed in a folder (e.g. a PBX export folder)."
    config_model = LocalFolderConfig

    @classmethod
    def validate_config(cls, config):
        cfg = LocalFolderConfig.model_validate(config)
        p = Path(cfg.path)
        if not p.is_dir():
            raise SourceError(f"Folder not found or not accessible: {p}")
        return cfg.model_dump()

    def scan(self) -> Iterator[DiscoveredRecording]:
        root = Path(self.config.path)
        if not root.is_dir():
            raise SourceError(f"Folder not found or not accessible: {root}")
        it = root.rglob("*") if self.config.recursive else root.iterdir()
        for p in it:
            if p.name.startswith(".") or p.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if p.is_file():
                yield DiscoveredRecording(external_id=str(p), filename=p.name, size=st.st_size, mtime=st.st_mtime,
                                          metadata=self._people(root, p))

    def _people(self, root: Path, p: Path) -> dict[str, str]:
        meta: dict[str, str] = {}
        parts = p.relative_to(root).parts
        if self.config.agent_from_subfolder and len(parts) > 1:
            meta["agent_ref"] = parts[0]
        if self.config.team:
            meta["team_ref"] = self.config.team
        return meta

    @contextmanager
    def open_local(self, rec: DiscoveredRecording) -> Iterator[Path]:
        yield Path(rec.external_id)
