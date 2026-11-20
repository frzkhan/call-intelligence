"""Speaker diarization (pyannote) plus helpers to merge it with ASR words."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from asr import AsrResult
from common import SR, Turn, hf_token, load_wav

DEFAULT_PIPELINE = "pyannote/speaker-diarization-community-1"

ACCESS_HELP = """\
Could not load {name}. The pyannote models are gated: sign in to huggingface.co
with the account that owns your token and click "Agree and access repository" on
  https://huggingface.co/{name}
(for pyannote/speaker-diarization-3.1 also accept pyannote/segmentation-3.0).
After the first download the models are cached and run fully offline."""


class Diarizer:
    def __init__(self, name: str = DEFAULT_PIPELINE, device: str = "auto"):
        import torch
        from pyannote.audio import Pipeline
        try:
            self.pipeline = Pipeline.from_pretrained(name, token=hf_token())
        except TypeError:  # pyannote.audio 3.x
            self.pipeline = Pipeline.from_pretrained(name, use_auth_token=hf_token())
        except Exception as e:
            raise SystemExit(ACCESS_HELP.format(name=name) + f"\n\n({type(e).__name__}: {e})")
        if self.pipeline is None:
            raise SystemExit(ACCESS_HELP.format(name=name))
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.pipeline.to(torch.device(device))
        self.name = name

    def __call__(self, wav: Path, num_speakers: int | None = None, min_speakers: int | None = None,
                 max_speakers: int | None = None) -> tuple[list[Turn], list[Turn], float]:
        """Returns (full diarization incl. overlaps, exclusive/non-overlapping version, seconds)."""
        import torch
        audio = torch.from_numpy(load_wav(wav)).unsqueeze(0)
        kw = {k: v for k, v in dict(num_speakers=num_speakers, min_speakers=min_speakers,
                                    max_speakers=max_speakers).items() if v}
        t0 = time.perf_counter()
        out = self.pipeline({"waveform": audio, "sample_rate": SR}, **kw)
        secs = time.perf_counter() - t0
        full = getattr(out, "speaker_diarization", out)
        excl = getattr(out, "exclusive_speaker_diarization", None)
        return _turns(full), (_turns(excl) if excl is not None else _turns(full)), secs


def _turns(annotation) -> list[Turn]:
    return sorted((Turn(s.start, s.end, str(spk)) for s, _, spk in annotation.itertracks(yield_label=True)),
                  key=lambda t: t.start)


def speakers_for_words(asr: AsrResult, turns: list[Turn], max_gap: float = 2.0) -> list[Turn]:
    """Give every ASR word the speaker it overlaps most (or the nearest turn),
    then join consecutive same-speaker words into utterances."""
    words = [w for s in asr.segments for w in s.words]
    if not words:  # no word timestamps: fall back to whole segments
        from asr import Word
        words = [Word(s.start, s.end, " " + s.text) for s in asr.segments]
    if not turns:
        return [Turn(words[0].start, words[-1].end, "SPEAKER_??", "".join(w.text for w in words).strip())] if words else []

    starts = np.array([t.start for t in turns])
    ends = np.array([t.end for t in turns])
    labels = [t.speaker for t in turns]

    out: list[Turn] = []
    for w in words:
        ov = np.minimum(ends, w.end) - np.maximum(starts, w.start)
        if ov.max() > 0:
            spk = labels[int(ov.argmax())]
        else:
            mid = (w.start + w.end) / 2
            dist = np.maximum(starts - mid, 0) + np.maximum(mid - ends, 0)
            spk = labels[int(dist.argmin())]
        if out and out[-1].speaker == spk and w.start - out[-1].end <= max_gap:
            out[-1].end = w.end
            out[-1].text += w.text
        else:
            out.append(Turn(w.start, w.end, spk, w.text))
    for t in out:
        t.text = t.text.strip()
    return out


def reference_from_stereo(path: Path, frame: float = 0.03, hop: float = 0.01) -> list[Turn]:
    """Approximate speaker turns for a 2-channel call where each party is on its own channel.

    A channel is "speaking" when its energy is well above its own noise floor and
    not just echo/bleed of the other channel. Good enough as a free reference for
    DER on stereo PBX recordings; spot-check it by ear.
    """
    import subprocess
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-ac", "2", "-ar", str(SR),
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T
    fl, hp = int(frame * SR), int(hop * SR)
    n = max(0, (x.shape[1] - fl) // hp + 1)
    idx = np.arange(fl)[None, :] + hp * np.arange(n)[:, None]
    db = np.stack([10 * np.log10(np.mean(ch[idx] ** 2, axis=1) + 1e-10) for ch in x])  # (2, n)
    floor = np.percentile(db, 10, axis=1, keepdims=True)
    active = (db > floor + 12) & (db > db[::-1] - 6)

    turns: list[Turn] = []
    for c in range(2):
        a = _smooth(active[c], fill=int(0.3 / hop), min_len=int(0.25 / hop))
        on = np.flatnonzero(np.diff(np.r_[0, a.astype(int), 0]))
        for s, e in zip(on[::2], on[1::2]):
            turns.append(Turn(s * hop, (e - 1) * hop + frame, f"CH{c}"))
    return sorted(turns, key=lambda t: t.start)


def _smooth(a: np.ndarray, fill: int, min_len: int) -> np.ndarray:
    a = a.copy()
    edges = np.flatnonzero(np.diff(np.r_[0, a.astype(int), 0]))
    starts, ends = edges[::2], edges[1::2]
    for e, s in zip(ends[:-1], starts[1:]):  # close short gaps
        if s - e <= fill:
            a[e:s] = True
    edges = np.flatnonzero(np.diff(np.r_[0, a.astype(int), 0]))
    for s, e in zip(edges[::2], edges[1::2]):  # drop blips
        if e - s < min_len:
            a[s:e] = False
    return a
