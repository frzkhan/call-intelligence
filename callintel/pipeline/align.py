"""Merge ASR words with speaker turns into speaker-attributed utterances."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from callintel.pipeline.asr import AsrResult, Word
from callintel.pipeline.diarize import Turn

UNKNOWN_SPEAKER = "SPEAKER_UNKNOWN"


@dataclass
class Utterance:
    start: float
    end: float
    speaker: str
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(w.text for w in self.words).strip()

    @property
    def confidence(self) -> float | None:
        ps = [w.prob for w in self.words if w.prob is not None]
        return float(np.mean(ps)) if ps else None


def assign_speakers(asr: AsrResult, turns: list[Turn], max_gap: float = 2.0,
                    max_len: float = 20.0) -> list[Utterance]:
    """Give every ASR word the speaker turn it overlaps most (or the nearest one), then join
    consecutive same-speaker words into utterances.

    A new utterance starts on a speaker change, a pause longer than max_gap, or at an ASR
    segment boundary once the utterance is longer than max_len (keeps rows short enough to
    be useful for click-to-seek and evidence quotes).
    """
    seg_words: list[tuple[int, Word]] = []
    for si, s in enumerate(asr.segments):
        ws = s.words or [Word(s.start, s.end, " " + s.text)]  # no word timestamps: whole segment
        seg_words.extend((si, w) for w in ws)
    if not seg_words:
        return []

    if turns:
        starts = np.array([t.start for t in turns])
        ends = np.array([t.end for t in turns])
        labels = [t.speaker for t in turns]

    out: list[Utterance] = []
    last_seg = -1
    for si, w in seg_words:
        if not turns:
            spk = UNKNOWN_SPEAKER
        else:
            ov = np.minimum(ends, w.end) - np.maximum(starts, w.start)
            if ov.max() > 0:
                spk = labels[int(ov.argmax())]
            else:
                mid = (w.start + w.end) / 2
                dist = np.maximum(starts - mid, 0) + np.maximum(mid - ends, 0)
                spk = labels[int(dist.argmin())]
        cur = out[-1] if out else None
        split_long = cur is not None and si != last_seg and (w.end - cur.start) > max_len
        if cur and cur.speaker == spk and w.start - cur.end <= max_gap and not split_long:
            cur.end = max(cur.end, w.end)
            cur.words.append(w)
        else:
            out.append(Utterance(w.start, w.end, spk, [w]))
        last_seg = si
    return [u for u in out if u.text]


def speech_seconds(turns: list[Turn]) -> dict[str, float]:
    tot: dict[str, float] = {}
    for t in turns:
        tot[t.speaker] = tot.get(t.speaker, 0.0) + (t.end - t.start)
    return tot
