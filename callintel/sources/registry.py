from __future__ import annotations

from callintel.sources.base import AudioSourceConnector
from callintel.sources.local_folder import LocalFolderSource

CONNECTORS: dict[str, type[AudioSourceConnector]] = {c.type: c for c in (LocalFolderSource,)}


def get_connector(type_: str) -> type[AudioSourceConnector]:
    try:
        return CONNECTORS[type_]
    except KeyError:
        raise KeyError(f"Unknown source type {type_!r}") from None
