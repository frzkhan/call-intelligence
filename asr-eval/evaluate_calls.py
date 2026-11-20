"""Score pipeline output for whole calls against references.

  python evaluate_calls.py --refs data/calls

For each results/calls/<name>/ it looks in --refs for any of:
  <name>.ref.tsv   start/end/speaker/text  -> WER, CER, DER, cpWER (full check)
  <name>.ref.rttm  speaker turns only      -> DER
  <name>.ref.txt   plain transcript        -> WER, CER
and also uses results/calls/<name>/channels.ref.rttm (stereo calls) for DER.

Metrics
  WER / CER  transcription errors, speakers ignored (CER ignores spaces)
  DER        share of speech time with the wrong/missing/extra speaker
             strict = no forgiveness collar; collar = +-0.25 s around each boundary
  cpWER      WER after grouping words by speaker: the "who said what" error
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

from common import cer_counts, cpwer, read_rttm, read_tsv, to_annotation, wer_counts

HERE = Path(__file__).parent


def der(ref_turns, hyp_turns, uri, collar):
    from pyannote.metrics.diarization import DiarizationErrorRate
    m = DiarizationErrorRate(collar=collar, skip_overlap=False)
    d = m(to_annotation(ref_turns, uri), to_annotation(hyp_turns, uri), detailed=True)
    tot = d["total"] or 1
    return d["diarization error rate"], d["missed detection"] / tot, d["false alarm"] / tot, d["confusion"] / tot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refs", type=Path, default=HERE / "data" / "calls")
    ap.add_argument("--pred", type=Path, default=HERE / "results" / "calls")
    args = ap.parse_args()

    rows = []
    for d in sorted(p for p in args.pred.iterdir() if (p / "segments.tsv").exists()):
        name = d.name
        hyp = read_tsv(d / "segments.tsv")
        hyp_text = " ".join(t.text for t in hyp)
        hyp_spk = read_rttm(d / "diarization.rttm") if (d / "diarization.rttm").exists() else []
        r = {"call": name}

        ref_tsv, ref_rttm, ref_txt = (args.refs / f"{name}.ref.{e}" for e in ("tsv", "rttm", "txt"))
        ref_turns = read_tsv(ref_tsv) if ref_tsv.exists() else None
        ref_text = (" ".join(t.text for t in sorted(ref_turns, key=lambda t: t.start)) if ref_turns
                    else ref_txt.read_text(encoding="utf-8") if ref_txt.exists() else None)
        if ref_text:
            e, n = wer_counts(ref_text, hyp_text)
            c, m = cer_counts(ref_text, hyp_text)
            r.update(WER=e / max(n, 1), CER=c / max(m, 1), ref_words=n)

        spk_ref, src = None, None
        for cand, label in ((ref_tsv, "ref.tsv"), (ref_rttm, "ref.rttm"), (d / "channels.ref.rttm", "stereo channels")):
            if cand.exists():
                spk_ref, src = (read_tsv(cand) if cand.suffix == ".tsv" else read_rttm(cand)), label
                break
        if spk_ref and hyp_spk:
            strict = der(spk_ref, hyp_spk, name, 0.0)
            loose = der(spk_ref, hyp_spk, name, 0.5)
            r.update(DER_strict=strict[0], DER_collar=loose[0], miss=strict[1], false_alarm=strict[2],
                     confusion=strict[3], spk_ref=len({t.speaker for t in spk_ref}),
                     spk_found=len({t.speaker for t in hyp_spk}), speaker_ref_source=src)

        if ref_turns and any(t.text for t in ref_turns):
            by = lambda ts: {s: " ".join(t.text for t in ts if t.speaker == s) for s in {t.speaker for t in ts}}
            cp, mapping = cpwer(by(ref_turns), by(hyp))
            r.update(cpWER=cp, speaker_map=" ".join(f"{h}->{rf}" for h, rf in sorted(mapping.items())))
        rows.append(r)

    if not rows:
        raise SystemExit(f"nothing to evaluate in {args.pred}")
    cols = ["call", "WER", "CER", "DER_strict", "DER_collar", "miss", "false_alarm", "confusion", "cpWER",
            "spk_ref", "spk_found", "ref_words", "speaker_ref_source", "speaker_map"]
    pct = {"WER", "CER", "DER_strict", "DER_collar", "miss", "false_alarm", "confusion", "cpWER"}
    print(" ".join(f"{c:>11}" for c in cols[:11]))
    for r in rows:
        print(" ".join(f"{(f'{r[c]:.1%}' if c in pct else str(r[c])) if c in r else '-':>11}"[:11].rjust(11)
                       for c in cols[:11]))
    out = args.pred / "evaluation.csv"
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"\nwritten {out}")


if __name__ == "__main__":
    main()
