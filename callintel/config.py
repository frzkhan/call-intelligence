"""Process-wide configuration from environment variables.

Business settings (ASR model, language, diarization) live in the database
(`system_settings`) so they can be changed from the dashboard; see settings.py.
"""
from __future__ import annotations

import os
import platform
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CALLINTEL_DATA_DIR", ROOT / "data")).resolve()
DB_URL = os.environ.get("CALLINTEL_DB_URL", f"sqlite:///{DATA_DIR / 'callintel.db'}")
HOST = os.environ.get("CALLINTEL_HOST", "127.0.0.1")  # LAN access later = 0.0.0.0 + auth
PORT = int(os.environ.get("CALLINTEL_PORT", "8600"))
WEB_DIST = ROOT / "web" / "dist"

# Never let the model libraries reach the internet while processing calls.
# Set CALLINTEL_ALLOW_MODEL_DOWNLOADS=1 once, as an admin, to fetch models.
ALLOW_MODEL_DOWNLOADS = os.environ.get("CALLINTEL_ALLOW_MODEL_DOWNLOADS") == "1"

SUPPORTED_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac"}
SPEECH_SAMPLE_RATE = 16000


def audio_dir(call_id: int) -> Path:
    return DATA_DIR / "audio" / str(call_id)


def job_dir(job_id: int) -> Path:
    return DATA_DIR / "jobs" / str(job_id)


def tmp_dir() -> Path:
    p = DATA_DIR / "tmp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_asr_backend() -> str:
    """mlx-whisper on Apple Silicon (dev machines); faster-whisper everywhere else (Windows target)."""
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        return "mlx"
    return "faster"
