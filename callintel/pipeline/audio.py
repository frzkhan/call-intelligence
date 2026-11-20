"""FFmpeg-based probing and preparation. Originals are never modified."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from callintel.config import SPEECH_SAMPLE_RATE


class AudioError(Exception):
    """A problem with the recording itself, phrased for the person who imported it."""


@dataclass
class AudioInfo:
    format: str | None
    codec: str | None
    duration_s: float
    sample_rate: int | None
    channels: int | None


def _require(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise RuntimeError(f"{tool} is not installed or not on PATH; it is required to read audio files.")
    return path


def probe(path: Path) -> AudioInfo:
    """Read basic facts about a recording, or raise AudioError with an understandable reason."""
    if not path.exists():
        raise AudioError("The file could not be found.")
    if path.stat().st_size == 0:
        raise AudioError("The file is empty (0 bytes).")
    proc = subprocess.run(
        [_require("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise AudioError("The file could not be read as audio. It may be corrupt, incomplete, or not an audio file.")
    data = json.loads(proc.stdout or "{}")
    streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if not streams:
        raise AudioError("The file contains no audio track.")
    st = streams[0]
    fmt = data.get("format", {})
    dur = _float(st.get("duration")) or _float(fmt.get("duration"))
    if not dur or dur <= 0.05:
        raise AudioError("The file has no playable audio. It may be empty, truncated, or not really an audio file.")
    return AudioInfo(
        format=fmt.get("format_name"), codec=st.get("codec_name"), duration_s=dur,
        sample_rate=int(st["sample_rate"]) if st.get("sample_rate") else None,
        channels=st.get("channels"))


def prepare_speech(src: Path, dst: Path, channel: int | None = None) -> Path:
    """Decode to 16 kHz mono 16-bit WAV for the speech models (a derived copy; src is untouched).

    channel selects one channel of a multi-channel file instead of downmixing.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".partial.wav")
    pan = [] if channel is None else ["-af", f"pan=mono|c0=c{channel}"]
    proc = subprocess.run(
        [_require("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), *pan,
         "-ac", "1", "-ar", str(SPEECH_SAMPLE_RATE), "-c:a", "pcm_s16le", str(tmp)],
        capture_output=True, text=True)
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise AudioError("The audio could not be decoded: " + (proc.stderr.strip().splitlines() or ["unknown error"])[-1])
    tmp.replace(dst)
    return dst


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
