"""Audio source connectors: where recordings come from.

A connector only discovers recordings and makes each one available as a local file.
Validation, de-duplication and queueing always go through callintel.ingest, so every
source behaves the same way. To add a source (PBX export, call-recording API, SFTP):
subclass AudioSourceConnector and register it in registry.py.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel


@dataclass
class DiscoveredRecording:
    external_id: str           # stable id within the source (file path, provider recording id)
    filename: str              # original filename incl. extension
    size: int | None = None    # used to detect files still being written
    mtime: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)  # agent_ref, external_call_id, direction...


class SourceError(Exception):
    """Configuration or connectivity problem, shown on the Settings page."""


class AudioSourceConnector(ABC):
    type: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]

    def __init__(self, config: dict[str, Any]):
        self.config = self.config_model.model_validate(config)

    @classmethod
    def validate_config(cls, config: dict[str, Any]) -> dict[str, Any]:
        """Return the normalized config or raise SourceError/ValidationError."""
        return cls.config_model.model_validate(config).model_dump()

    @abstractmethod
    def scan(self) -> Iterator[DiscoveredRecording]:
        """List recordings currently available. Must be cheap to call repeatedly."""

    @contextmanager
    @abstractmethod
    def open_local(self, rec: DiscoveredRecording) -> Iterator[Path]:
        """Yield a local file path for the recording (download to a temp file if needed)."""
