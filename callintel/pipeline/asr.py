"""Replaceable ASR backends returning a common word-level result.

backends:
  mlx     - mlx-whisper, fast on Apple Silicon (dev Macs)
  faster  - faster-whisper / CTranslate2, the engine for Windows/Linux workstations
Both run the same Whisper weights; accuracy should be close, speed differs.

Measured (asr-eval, FLEURS Urdu): large-v3-turbo WER ~23% / CER ~9%, also through an
8 kHz phone line. With language auto-detect most Urdu was written as Hindi, so the
language must be configured, not detected.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

MLX_MODELS = {
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "medium": "mlx-community/whisper-medium-mlx",
    "small": "mlx-community/whisper-small-mlx",
}
# Hugging Face repos faster-whisper downloads for each short name.
FASTER_MODELS = {
    "large-v3": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "medium": "Systran/faster-whisper-medium",
    "small": "Systran/faster-whisper-small",
}


def model_repo(backend: str, model: str) -> str:
    return (MLX_MODELS if backend == "mlx" else FASTER_MODELS).get(model, model)


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float | None = None


@dataclass
class Segment:
    start: float
    end: float
    text: str
    avg_logprob: float | None = None
    words: list[Word] = field(default_factory=list)


@dataclass
class AsrResult:
    text: str
    language: str | None
    segments: list[Segment]
    seconds: float  # wall-clock processing time


class Transcriber:
    def __init__(self, backend: str, model: str, language: str | None = "ur", prompt: str | None = None,
                 device: str = "auto", compute_type: str = "default"):
        self.backend, self.model, self.language, self.prompt = backend, model, language, prompt
        if backend == "faster":
            from faster_whisper import WhisperModel
            if device == "auto":
                try:
                    import ctranslate2
                    device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
                except Exception:
                    device = "cpu"
            if compute_type == "default":
                compute_type = "float16" if device == "cuda" else "int8"
            self._fw = WhisperModel(model_repo("faster", model), device=device, compute_type=compute_type)
        elif backend == "mlx":
            self._repo = model_repo("mlx", model)
        else:
            raise ValueError(f"unknown ASR backend {backend!r}")

    def transcribe(self, wav: Path, duration: float | None = None,
                   on_progress: Callable[[float], None] | None = None) -> AsrResult:
        t0 = time.perf_counter()
        segs: list[Segment] = []
        if self.backend == "faster":
            it, info = self._fw.transcribe(
                str(wav), language=self.language, beam_size=5, word_timestamps=True,
                vad_filter=True, condition_on_previous_text=False, initial_prompt=self.prompt)
            total = duration or info.duration
            for s in it:
                words = [Word(w.start, w.end, w.word, w.probability) for w in (s.words or [])]
                segs.append(Segment(s.start, s.end, s.text.strip(), s.avg_logprob, words))
                if on_progress and total:
                    on_progress(min(s.end / total, 1.0))
            lang = info.language
        else:
            import mlx_whisper
            res = mlx_whisper.transcribe(
                str(wav), path_or_hf_repo=self._repo, language=self.language,
                word_timestamps=True, condition_on_previous_text=False,
                initial_prompt=self.prompt, verbose=None,
                hallucination_silence_threshold=2.0)  # skip hallucinated text over long silences
            for s in res["segments"]:
                words = [Word(w["start"], w["end"], w["word"], w.get("probability")) for w in s.get("words", [])]
                segs.append(Segment(s["start"], s["end"], s["text"].strip(), s.get("avg_logprob"), words))
            lang = res.get("language")
        text = " ".join(s.text for s in segs).strip()
        return AsrResult(text, lang, segs, time.perf_counter() - t0)
