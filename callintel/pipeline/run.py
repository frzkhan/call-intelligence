"""Run the speech pipeline on one recording, independent of the database.

The worker calls run_pipeline() and persists the result; it can also be run by hand:
    python -m callintel.pipeline.run "Charsadda Road.m4a" /tmp/out
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from callintel.pipeline import audio
from callintel.pipeline.align import Utterance, assign_speakers, speech_seconds
from callintel.pipeline.asr import AsrResult, Transcriber
from callintel.pipeline.diarize import Diarizer, Turn

StageCallback = Callable[[str], None]          # called when a stage starts
ProgressCallback = Callable[[float], None]     # 0..1 within the current stage


@dataclass
class PipelineResult:
    info: audio.AudioInfo
    asr: AsrResult
    turns_full: list[Turn]
    turns_exclusive: list[Turn]
    utterances: list[Utterance]
    speech_seconds: dict[str, float]
    meta: dict[str, Any] = field(default_factory=dict)
    # label -> how the speaker was established ("channel" for one-party-per-channel recordings).
    speaker_sources: dict[str, str] = field(default_factory=dict)


class ModelCache:
    """Keeps loaded models between jobs so the worker doesn't reload multi-GB weights per call."""

    def __init__(self) -> None:
        self._asr: tuple[tuple, Transcriber] | None = None
        self._diar: tuple[tuple, Diarizer] | None = None

    def transcriber(self, cfg: dict) -> Transcriber:
        key = (cfg["backend"], cfg["model"], cfg.get("language"), cfg.get("initial_prompt"),
               cfg.get("device", "auto"), cfg.get("compute_type", "default"))
        if not self._asr or self._asr[0] != key:
            lang = cfg.get("language")
            self._asr = (key, Transcriber(cfg["backend"], cfg["model"], None if lang in (None, "", "auto") else lang,
                                          cfg.get("initial_prompt") or None, cfg.get("device", "auto"),
                                          cfg.get("compute_type", "default")))
        return self._asr[1]

    def diarizer(self, cfg: dict) -> Diarizer:
        key = (cfg["pipeline"], cfg.get("device", "auto"))
        if not self._diar or self._diar[0] != key:
            self._diar = (key, Diarizer(cfg["pipeline"], cfg.get("device", "auto")))
        return self._diar[1]


def run_pipeline(original: Path, speech_wav: Path, cfg: dict, models: ModelCache,
                 on_stage: StageCallback = lambda s: None,
                 on_progress: ProgressCallback = lambda p: None) -> PipelineResult:
    """cfg = {"asr": {...}, "diarization": {...}} as in settings.py."""
    on_stage("validating")
    info = audio.probe(original)

    on_stage("preparing_audio")
    audio.prepare_speech(original, speech_wav)

    dcfg = cfg["diarization"]
    # Two channels, one party on each: attribution from the channel is exact, so skip diarization.
    if info.channels and info.channels >= 2 and dcfg.get("channel_roles", True):
        chans = [audio.prepare_speech(original, speech_wav.with_name(f"speech_ch{i}.wav"), channel=i)
                 for i in range(min(2, info.channels))]
        if _channels_distinct(chans):
            on_stage("transcribing")

            def channel_progress(i: int):
                return lambda x: on_progress(min(1.0, (i + x) / len(chans)))

            per_channel = [models.transcriber(cfg["asr"]).transcribe(p, info.duration_s, channel_progress(i))
                           for i, p in enumerate(chans)]
            return _channel_result(info, per_channel, chans, dcfg)

    on_stage("transcribing")
    asr = models.transcriber(cfg["asr"]).transcribe(speech_wav, info.duration_s, on_progress)

    turns_full: list[Turn] = []
    turns_excl: list[Turn] = []
    meta: dict[str, Any] = {"asr_seconds": asr.seconds, "detected_language": asr.language,
                            "rtf_asr": asr.seconds / info.duration_s}
    if dcfg.get("enabled", True):
        on_stage("diarizing")
        diar = models.diarizer(dcfg)
        turns_full, turns_excl, dsec = diar(speech_wav, dcfg.get("num_speakers"), dcfg.get("min_speakers"),
                                            dcfg.get("max_speakers"))
        meta.update(diarization_seconds=dsec, rtf_diarization=dsec / info.duration_s)

    on_stage("aligning")
    utts = assign_speakers(asr, turns_excl)
    return PipelineResult(info, asr, turns_full, turns_excl, utts, speech_seconds(turns_excl), meta)


def _channels_distinct(paths: list[Path]) -> bool:
    """True when the channels carry different, separately active speech (not dual-mono or a mixed bus)."""
    if len(paths) < 2:
        return False
    try:
        import numpy as np
        import soundfile as sf

        a, _ = sf.read(paths[0], dtype="float32")
        b, _ = sf.read(paths[1], dtype="float32")
        n = min(len(a), len(b))
        if n < 1600:
            return False
        frame = 800  # 50 ms at 16 kHz
        a, b = a[: n - n % frame], b[: n - n % frame]
        ea = np.sqrt(np.mean(a.reshape(-1, frame) ** 2, axis=1))
        eb = np.sqrt(np.mean(b.reshape(-1, frame) ** 2, axis=1))
        if ea.size < 2 or ea.std() == 0 or eb.std() == 0:
            return False
        # Both sides must actually be speaking on their own channel at least sometimes.
        active = lambda e: float(np.mean(e > max(e.max() * 0.02, 1e-4)))  # noqa: E731
        if active(ea) < 0.03 or active(eb) < 0.03:
            return False
        corr = float(np.corrcoef(ea, eb)[0, 1])
        return corr < 0.5
    except Exception:
        return False


def _channel_result(info: audio.AudioInfo, results: list[AsrResult], paths: list[Path],
                    dcfg: dict) -> PipelineResult:
    """Merge per-channel transcripts into one time-ordered transcript with exact speaker labels."""
    from callintel.pipeline.asr import Segment, Word

    turns_full: list[Turn] = []
    utterances: list[Utterance] = []
    seconds: dict[str, float] = {}
    segments: list[Segment] = []
    sources: dict[str, str] = {}
    for i, res in enumerate(results):
        label = f"CHANNEL_{i}"
        sources[label] = "channel"
        for s in res.segments:
            words = s.words or [Word(s.start, s.end, " " + s.text)]
            u = Utterance(s.start, s.end, label, words)
            if u.text:
                utterances.append(u)
                seconds[label] = seconds.get(label, 0.0) + max(0.0, s.end - s.start)
            turns_full.append(Turn(start=s.start, end=s.end, speaker=label))
            segments.append(Segment(s.start, s.end, s.text, s.avg_logprob, words))
    utterances.sort(key=lambda u: u.start)
    segments.sort(key=lambda s: s.start)
    turns_full.sort(key=lambda t: t.start)
    total = sum(r.seconds for r in results)
    language = next((r.language for r in results if r.language), None)
    asr = AsrResult(" ".join(s.text for s in segments).strip(), language, segments, total)
    meta = {"asr_seconds": round(total, 2), "detected_language": language,
            "rtf_asr": total / info.duration_s if info.duration_s else None,
            "channel_roles": True, "channels_used": len(paths)}
    # No diarization to run; keep the flag off in the metadata so the job page is honest.
    meta["diarization_skipped"] = "separate channels" if dcfg.get("enabled", True) else None
    return PipelineResult(info, asr, turns_full, turns_full, utterances, seconds, meta, sources)


def write_raw_outputs(res: PipelineResult, out_dir: Path) -> None:
    """Keep the unprocessed model outputs on disk for audit and debugging."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "asr.json").write_text(json.dumps(asdict(res.asr), ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out_dir / "diarization.rttm", "w", encoding="utf-8") as f:
        f.writelines(f"SPEAKER call 1 {t.start:.3f} {t.end - t.start:.3f} <NA> <NA> {t.speaker} <NA> <NA>\n"
                     for t in res.turns_full)
    (out_dir / "meta.json").write_text(json.dumps({**res.meta, "audio": asdict(res.info)}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    import os
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from callintel.settings import DEFAULTS
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    r = run_pipeline(src, out / "speech_16k.wav", DEFAULTS, ModelCache(), on_stage=lambda s: print("stage:", s))
    write_raw_outputs(r, out)
    print(r.meta)
    for u in r.utterances:
        print(f"[{u.start:6.1f}-{u.end:6.1f}] {u.speaker}: {u.text}")
