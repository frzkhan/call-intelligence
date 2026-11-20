"""Shared helpers: audio prep, Urdu text normalization, metrics, file formats."""
from __future__ import annotations

import csv
import itertools
import os
import re
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 16000

# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def prepare_audio(src: Path, dst: Path, phone: bool = False, channel: int | None = None) -> Path:
    """Decode any format to 16 kHz mono PCM WAV.

    phone=True first squeezes the audio through a narrowband telephone channel
    (300-3400 Hz band-pass, 8 kHz, G.711 mu-law) to mimic a PSTN/PBX recording.
    channel selects one channel of a multi-channel file instead of downmixing.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    pan = [] if channel is None else ["-af", f"pan=mono|c0=c{channel}"]
    if not phone:
        ffmpeg("-i", str(src), *pan, "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(dst))
        return dst
    with tempfile.TemporaryDirectory() as td:
        tel = Path(td) / "tel.wav"
        filt = "highpass=f=300,lowpass=f=3400"
        if channel is not None:
            filt = f"pan=mono|c0=c{channel}," + filt
        ffmpeg("-i", str(src), "-af", filt, "-ac", "1", "-ar", "8000", "-c:a", "pcm_mulaw", str(tel))
        ffmpeg("-i", str(tel), "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(dst))
    return dst


def load_wav(path: Path) -> np.ndarray:
    audio, sr = sf.read(str(path), dtype="float32", always_2d=False)
    assert sr == SR, f"{path} is {sr} Hz, expected {SR}"
    return audio


def probe_channels(path: Path) -> int:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return int(out.stdout.strip() or 1)


def duration(path: Path) -> float:
    info = sf.info(str(path))
    return info.frames / info.samplerate


# ---------------------------------------------------------------------------
# Urdu / mixed-script normalization
# ---------------------------------------------------------------------------

_CHAR_MAP = str.maketrans({
    "ي": "ی",  # Arabic yeh -> Farsi/Urdu yeh
    "ى": "ی",  # alef maksura -> Urdu yeh
    "ك": "ک",  # Arabic kaf -> keheh
    "ه": "ہ",  # Arabic heh -> heh goal
    "ۂ": "ہ",  # heh goal with hamza -> heh goal
    "ۃ": "ہ",  # teh marbuta goal -> heh goal
    "ة": "ہ",  # teh marbuta -> heh goal
    "أ": "ا",  # alef with hamza above -> alef
    "إ": "ا",  # alef with hamza below -> alef
    "ٱ": "ا",  # alef wasla -> alef
    "ۓ": "ے",  # yeh barree with hamza -> yeh barree
    "ـ": None,      # tatweel
    "‌": None, "‍": None, "‎": None, "‏": None, "﻿": None,
    **{chr(0x06F0 + i): str(i) for i in range(10)},  # Urdu/Persian digits
    **{chr(0x0660 + i): str(i) for i in range(10)},  # Arabic-Indic digits
})
# harakat, superscript alef, Quranic marks
_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭ]")
# anything that is not a letter, digit, or whitespace (covers ۔ ، ؟ ؛ and ASCII punctuation)
_PUNCT = re.compile(r"[^\w\s]|_", re.UNICODE)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)  # also folds Arabic presentation forms
    text = unicodedata.normalize("NFC", text)   # alef + madda -> آ before stripping marks
    text = text.translate(_CHAR_MAP)
    text = _DIACRITICS.sub("", text)
    text = _PUNCT.sub(" ", text)
    text = text.lower()
    return re.sub(r"\s+", " ", text).strip()


def script_stats(text: str) -> dict[str, float]:
    """Share of letters in Arabic (Urdu), Latin and Devanagari script.

    Whisper sometimes answers Urdu audio in Hindi (Devanagari) or writes English
    loanwords in Latin script; both hurt WER against an all-Urdu reference.
    """
    counts = {"urdu": 0, "latin": 0, "devanagari": 0, "other": 0}
    for ch in text:
        if not ch.isalpha():
            continue
        cp = ord(ch)
        if 0x0600 <= cp <= 0x06FF or 0x0750 <= cp <= 0x077F or 0xFB50 <= cp <= 0xFEFF:
            counts["urdu"] += 1
        elif ch.isascii():
            counts["latin"] += 1
        elif 0x0900 <= cp <= 0x097F:
            counts["devanagari"] += 1
        else:
            counts["other"] += 1
    total = sum(counts.values()) or 1
    return {k: v / total for k, v in counts.items()}


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def wer_counts(ref: str, hyp: str) -> tuple[int, int]:
    """(edit errors, reference words) on normalized text."""
    import jiwer
    r, h = normalize(ref), normalize(hyp)
    if not r:
        return len(h.split()), 0
    if not h:
        return len(r.split()), len(r.split())
    o = jiwer.process_words(r, h)
    return o.substitutions + o.deletions + o.insertions, len(r.split())


def cer_counts(ref: str, hyp: str) -> tuple[int, int]:
    """(edit errors, reference chars) on normalized text with spaces removed.

    Urdu word spacing is inconsistent ("کرلیا" vs "کر لیا"), which inflates WER
    without changing meaning; space-free CER is the more robust signal.
    """
    import jiwer
    r = normalize(ref).replace(" ", "")
    h = normalize(hyp).replace(" ", "")
    if not r:
        return len(h), 0
    if not h:
        return len(r), len(r)
    o = jiwer.process_characters(r, h)
    return o.substitutions + o.deletions + o.insertions, len(r)


def cpwer(ref_by_spk: dict[str, str], hyp_by_spk: dict[str, str]) -> tuple[float, dict[str, str]]:
    """Concatenated minimum-permutation WER: who-said-what accuracy.

    Each speaker's words are concatenated, hypothesis speakers are matched to
    reference speakers by the permutation that minimises total errors.
    Unmatched speakers count as pure insertions/deletions.
    """
    refs, hyps = list(ref_by_spk), list(hyp_by_spk)
    n = max(len(refs), len(hyps))
    refs += [f"__none_r{i}" for i in range(n - len(refs))]
    hyps += [f"__none_h{i}" for i in range(n - len(hyps))]
    total_ref = sum(len(normalize(t).split()) for t in ref_by_spk.values()) or 1
    best_err, best_map = None, {}
    for perm in itertools.permutations(hyps):
        err = 0
        for r, h in zip(refs, perm):
            err += wer_counts(ref_by_spk.get(r, ""), hyp_by_spk.get(h, ""))[0]
        if best_err is None or err < best_err:
            best_err = err
            best_map = {h: r for r, h in zip(refs, perm) if not h.startswith("__") and not r.startswith("__")}
    return best_err / total_ref, best_map


# ---------------------------------------------------------------------------
# Transcript / speaker formats
# ---------------------------------------------------------------------------


@dataclass
class Turn:
    start: float
    end: float
    speaker: str
    text: str = ""


def write_tsv(turns: list[Turn], path: Path) -> None:
    """Editable segment file: start, end, speaker, text.

    The pipeline writes one of these per call. Correct the text and speaker
    columns by ear and save it as <name>.ref.tsv to make a reference.
    """
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["start", "end", "speaker", "text"])
        for t in turns:
            w.writerow([f"{t.start:.2f}", f"{t.end:.2f}", t.speaker, t.text])


def read_tsv(path: Path) -> list[Turn]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    return [Turn(float(r["start"]), float(r["end"]), r["speaker"].strip(), (r.get("text") or "").strip()) for r in rows]


def write_rttm(turns: list[Turn], uri: str, path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for t in turns:
            f.write(f"SPEAKER {uri} 1 {t.start:.3f} {t.end - t.start:.3f} <NA> <NA> {t.speaker} <NA> <NA>\n")


def read_rttm(path: Path) -> list[Turn]:
    turns = []
    for line in open(path, encoding="utf-8"):
        p = line.split()
        if len(p) >= 8 and p[0] == "SPEAKER":
            s, d = float(p[3]), float(p[4])
            turns.append(Turn(s, s + d, p[7]))
    return turns


def to_annotation(turns: list[Turn], uri: str):
    from pyannote.core import Annotation, Segment
    ann = Annotation(uri=uri)
    for i, t in enumerate(turns):
        if t.end > t.start:
            ann[Segment(t.start, t.end), i] = t.speaker
    return ann


def hf_token() -> str | None:
    tok = os.environ.get("HF_TOKEN")
    if tok:
        return tok
    p = Path.home() / ".cache" / "huggingface" / "token"
    return p.read_text().strip() if p.exists() else None
