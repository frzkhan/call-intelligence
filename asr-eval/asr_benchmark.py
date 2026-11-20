"""Urdu ASR accuracy benchmark on short utterances with reference transcripts.

Default dataset: FLEURS Urdu test (read speech, wideband). Each utterance is
scored twice: as-is ("clean") and pushed through a simulated 8 kHz mu-law
telephone channel ("phone") to estimate the hit from call-center audio.

Any folder of <id>.wav + <id>.txt pairs also works (--dir), e.g. your own
short clips with hand-checked transcripts.

  python asr_benchmark.py --models large-v3 large-v3-turbo --limit 100
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

from asr import Transcriber
from common import cer_counts, duration, normalize, prepare_audio, script_stats, wer_counts

HERE = Path(__file__).parent


def load_fleurs(root: Path) -> list[tuple[str, Path, str]]:
    items = []
    with open(root / "test.tsv", encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            wav = root / "test" / p[1]
            if wav.exists():
                items.append((p[1].removesuffix(".wav"), wav, p[2]))  # raw transcription
    return items


def load_dir(root: Path) -> list[tuple[str, Path, str]]:
    items = []
    for txt in sorted(root.glob("*.txt")):
        for ext in (".wav", ".mp3", ".m4a", ".flac"):
            a = txt.with_suffix(ext)
            if a.exists():
                items.append((txt.stem, a, txt.read_text(encoding="utf-8").strip()))
                break
    return items


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path, help="folder of <id>.wav + <id>.txt (default: FLEURS Urdu)")
    ap.add_argument("--backend", default="mlx", choices=["mlx", "faster"])
    ap.add_argument("--models", nargs="+", default=["large-v3-turbo"])
    ap.add_argument("--conditions", nargs="+", default=["clean", "phone"], choices=["clean", "phone"])
    ap.add_argument("--language", default="ur", help="'ur' to force Urdu, 'auto' to let Whisper detect")
    ap.add_argument("--limit", type=int, default=100, help="random subset size (0 = all)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=HERE / "results" / "asr")
    args = ap.parse_args()

    items = load_dir(args.dir) if args.dir else load_fleurs(HERE / "data" / "fleurs_ur")
    if not items:
        raise SystemExit("no test items found")
    if args.limit and len(items) > args.limit:
        items = random.Random(args.seed).sample(items, args.limit)
    lang = None if args.language == "auto" else args.language
    total_audio = sum(duration(w) if w.suffix == ".wav" else 0 for _, w, _ in items)
    print(f"{len(items)} utterances, {total_audio/60:.1f} min of audio")

    cache = HERE / "work" / "prepared"
    prepared = {}
    for cond in args.conditions:
        for uid, wav, _ in items:
            dst = cache / cond / f"{uid}.wav"
            if not dst.exists():
                prepare_audio(wav, dst, phone=(cond == "phone"))
            prepared[cond, uid] = dst

    args.out.mkdir(parents=True, exist_ok=True)
    summary = []
    for model in args.models:
        asr = Transcriber(args.backend, model, language=lang)
        for cond in args.conditions:
            tag = f"{args.backend}_{model}_{cond}_{args.language}"
            rows, we, wn, ce, cn, secs, aud = [], 0, 0, 0, 0, 0.0, 0.0
            lang_hits = {}
            scripts = {"urdu": 0.0, "latin": 0.0, "devanagari": 0.0}
            for i, (uid, _, ref) in enumerate(items):
                wav = prepared[cond, uid]
                res = asr.transcribe(wav, word_timestamps=False)
                e1, n1 = wer_counts(ref, res.text)
                e2, n2 = cer_counts(ref, res.text)
                we, wn, ce, cn = we + e1, wn + n1, ce + e2, cn + n2
                secs += res.seconds
                aud += duration(wav)
                lang_hits[res.language] = lang_hits.get(res.language, 0) + 1
                ss = script_stats(res.text)
                for k in scripts:
                    scripts[k] += ss[k] / len(items)
                rows.append({"id": uid, "wer": e1 / max(n1, 1), "cer": e2 / max(n2, 1), "lang": res.language,
                             "ref": normalize(ref), "hyp": normalize(res.text), "raw_hyp": res.text})
                print(f"\r{tag}: {i+1}/{len(items)}  WER {we/max(wn,1):.1%}  CER {ce/max(cn,1):.1%}", end="", flush=True)
            print()
            rows.sort(key=lambda r: -r["wer"])
            with open(args.out / f"{tag}.jsonl", "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            summary.append({
                "backend": args.backend, "model": model, "condition": cond, "language": args.language,
                "n": len(items), "WER": round(we / max(wn, 1), 4), "CER_nospace": round(ce / max(cn, 1), 4),
                "RTF": round(secs / max(aud, 1e-9), 3),
                "detected_lang": json.dumps(lang_hits),
                "script_urdu": round(scripts["urdu"], 3), "script_latin": round(scripts["latin"], 3),
                "script_devanagari": round(scripts["devanagari"], 3),
            })

    out_csv = args.out / "summary.csv"
    new = not out_csv.exists()
    with open(out_csv, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0]))
        if new:
            w.writeheader()
        w.writerows(summary)

    print(f"\n{'model':<16}{'cond':<7}{'WER':>7}{'CER':>7}{'RTF':>7}  detected  devanagari")
    for s in summary:
        print(f"{s['model']:<16}{s['condition']:<7}{s['WER']:>7.1%}{s['CER_nospace']:>7.1%}{s['RTF']:>7.2f}  "
              f"{s['detected_lang']}  {s['script_devanagari']:.1%}")
    print(f"\nper-utterance results (worst first): {args.out}/<tag>.jsonl\nsummary appended to {out_csv}")


if __name__ == "__main__":
    main()
