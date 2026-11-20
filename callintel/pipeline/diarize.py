"""Speaker diarization with pyannote. Labels voices within one recording; never identifies people."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PIPELINE = "pyannote/speaker-diarization-community-1"

ACCESS_HELP = (
    "Could not load the diarization model {name}. It must be downloaded once by an administrator: "
    "accept the model terms on https://huggingface.co/{name}, then run "
    "`CALLINTEL_ALLOW_MODEL_DOWNLOADS=1 HF_TOKEN=... callintel worker --once`. "
    "After that it runs fully offline.")


@dataclass
class Turn:
    start: float
    end: float
    speaker: str


def _hf_token() -> str | None:
    tok = os.environ.get("HF_TOKEN")
    if tok:
        return tok
    p = Path.home() / ".cache" / "huggingface" / "token"
    return p.read_text().strip() if p.exists() else None


class Diarizer:
    def __init__(self, name: str = DEFAULT_PIPELINE, device: str = "auto"):
        import torch
        from pyannote.audio import Pipeline
        try:
            self.pipeline = Pipeline.from_pretrained(name, token=_hf_token())
        except Exception as e:
            raise RuntimeError(ACCESS_HELP.format(name=name) + f" ({type(e).__name__}: {e})") from e
        if self.pipeline is None:
            raise RuntimeError(ACCESS_HELP.format(name=name))
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.pipeline.to(torch.device(device))
        self.name = name

    def __call__(self, wav: Path, num_speakers: int | None = None, min_speakers: int | None = None,
                 max_speakers: int | None = None) -> tuple[list[Turn], list[Turn], float]:
        """Returns (full diarization incl. overlaps, exclusive/non-overlapping version, seconds)."""
        import soundfile as sf
        import torch
        audio, sr = sf.read(str(wav), dtype="float32", always_2d=False)
        kw = {k: v for k, v in dict(num_speakers=num_speakers, min_speakers=min_speakers,
                                    max_speakers=max_speakers).items() if v}
        t0 = time.perf_counter()
        out = self.pipeline({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}, **kw)
        secs = time.perf_counter() - t0
        full = getattr(out, "speaker_diarization", out)
        excl = getattr(out, "exclusive_speaker_diarization", None)
        return _turns(full), (_turns(excl) if excl is not None else _turns(full)), secs


def _turns(annotation) -> list[Turn]:
    return sorted((Turn(s.start, s.end, str(spk)) for s, _, spk in annotation.itertracks(yield_label=True)),
                  key=lambda t: t.start)
