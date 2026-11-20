"""Call metrics computed in application code (never by the LLM)."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def _union(intervals: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[list[float]] = []
    for s, e in sorted(intervals):
        if e <= s:
            continue
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def _overlap_seconds(turns: list[tuple[int, float, float]]) -> float:
    """Seconds where two or more speakers talk at once (sweep over raw diarization turns)."""
    events = sorted([(s, 1) for _, s, e in turns if e > s] + [(e, -1) for _, s, e in turns if e > s])
    total, active, last = 0.0, 0, 0.0
    for t, d in events:
        if active >= 2:
            total += t - last
        active += d
        last = t
    return total


def talk_stats(duration: float | None, segments: list[tuple[int | None, float, float]],
               turns: list[tuple[int, float, float]] | None = None) -> dict[str, Any] | None:
    """Speaking-time distribution.

    segments: (speaker_id, start, end) for each transcript line, after manual corrections, so the
              figures follow what a reviewer fixed.
    turns:    raw diarization (speaker_id, start, end), used only for overlapping speech.
    """
    if not duration or duration <= 0:
        return None
    per: dict[int | None, float] = {}
    turns_by: dict[int | None, int] = {}
    longest: dict[int | None, float] = {}
    prev, run_start, run_end = object(), 0.0, 0.0
    for spk, s, e in sorted(segments, key=lambda x: x[1]):
        d = max(0.0, e - s)
        per[spk] = per.get(spk, 0.0) + d
        if spk != prev:
            turns_by[spk] = turns_by.get(spk, 0) + 1
            prev, run_start = spk, s
        run_end = e
        longest[spk] = max(longest.get(spk, 0.0), run_end - run_start)

    speech = sum(e - s for s, e in _union((s, e) for _, s, e in segments))
    speech = min(speech, duration)
    gaps, cursor = [], 0.0
    for s, e in _union((s, e) for _, s, e in segments):
        gaps.append(s - cursor)
        cursor = max(cursor, e)
    gaps.append(duration - cursor)
    talk_total = sum(per.values()) or 1.0
    return {
        "duration_s": round(duration, 2),
        "speech_s": round(speech, 2),
        "silence_s": round(max(0.0, duration - speech), 2),
        "silence_pct": round(100 * max(0.0, duration - speech) / duration, 1),
        "longest_silence_s": round(max(gaps, default=0.0), 2),
        "overlap_s": round(_overlap_seconds(turns), 2) if turns else None,
        "speaker_switches": max(0, sum(turns_by.values()) - 1),
        "speakers": [
            {"speaker_id": spk, "talk_s": round(t, 2), "share_pct": round(100 * t / talk_total, 1),
             "pct_of_call": round(100 * t / duration, 1), "turns": turns_by.get(spk, 0),
             "longest_turn_s": round(longest.get(spk, 0.0), 2)}
            for spk, t in sorted(per.items(), key=lambda kv: -kv[1])
        ],
    }
