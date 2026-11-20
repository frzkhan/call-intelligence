"""Run the full local pipeline on call recordings: prepare -> ASR -> diarize -> merge.

  python transcribe_call.py data/calls/*.wav
  python transcribe_call.py call.m4a --num-speakers 2 --model large-v3-turbo

For each call writes results/calls/<name>/:
  transcript.html   click a line to play that moment (RTL Urdu)
  transcript.txt    [mm:ss] SPEAKER_xx: text
  segments.tsv      start/end/speaker/text -- correct it and save as <name>.ref.tsv to make a reference
  diarization.rttm  raw speaker turns (with overlaps)
  asr.json          raw ASR output with word timestamps and probabilities
  meta.json         timings, detected language, speaker count
If the input is stereo, also writes channels.ref.rttm: an automatic speaker
reference from per-channel energy (useful for DER if each party has its own channel).
"""
from __future__ import annotations

import argparse
import html
import json
import shutil
from dataclasses import asdict
from pathlib import Path

from asr import Transcriber
from common import duration, prepare_audio, probe_channels, write_rttm, write_tsv
from diarize import DEFAULT_PIPELINE, Diarizer, reference_from_stereo, speakers_for_words

HERE = Path(__file__).parent


def fmt(t: float) -> str:
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def write_html(turns, audio_name: str, title: str, path: Path) -> None:
    colors = ["#2563eb", "#d97706", "#059669", "#db2777", "#7c3aed", "#0891b2"]
    spk = {s: colors[i % len(colors)] for i, s in enumerate(dict.fromkeys(t.speaker for t in turns))}
    rows = "\n".join(
        f'<tr data-t="{t.start:.2f}"><td class="ts">{fmt(t.start)}</td>'
        f'<td class="spk" style="color:{spk[t.speaker]}">{html.escape(t.speaker)}</td>'
        f'<td class="tx" dir="auto">{html.escape(t.text)}</td></tr>' for t in turns)
    path.write_text(f"""<!doctype html><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body{{font:15px system-ui,sans-serif;max-width:900px;margin:0 auto;padding:0 16px 60px;background:#fff;color:#111}}
audio{{position:sticky;top:0;width:100%;padding:12px 0;background:#fff}}
table{{border-collapse:collapse;width:100%}} tr{{cursor:pointer}} tr:hover{{background:#f3f4f6}}
tr.on{{background:#fef3c7}} td{{padding:6px 8px;vertical-align:top;border-bottom:1px solid #eee}}
.ts{{color:#6b7280;font-variant-numeric:tabular-nums;white-space:nowrap}} .spk{{font-weight:600;white-space:nowrap}}
.tx{{font-family:"Noto Nastaliq Urdu","Jameel Noori Nastaleeq",system-ui;font-size:18px;line-height:2}}
</style>
<h2>{html.escape(title)}</h2>
<audio id=a controls src="{html.escape(audio_name)}"></audio>
<table>{rows}</table>
<script>
const a=document.getElementById('a'),rs=[...document.querySelectorAll('tr')];
rs.forEach(r=>r.onclick=()=>{{a.currentTime=+r.dataset.t;a.play()}});
a.ontimeupdate=()=>{{let c=null;for(const r of rs){{if(+r.dataset.t<=a.currentTime)c=r}}
rs.forEach(r=>r.classList.toggle('on',r===c))}};
</script>""", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--backend", default="mlx", choices=["mlx", "faster"])
    ap.add_argument("--model", default="large-v3-turbo")
    ap.add_argument("--language", default="ur", help="'ur', 'en', or 'auto'")
    ap.add_argument("--prompt", help="optional Whisper initial prompt, e.g. product names / code-switched example")
    ap.add_argument("--diarization", default=DEFAULT_PIPELINE)
    ap.add_argument("--diar-device", default="auto", help="cpu | cuda | mps")
    ap.add_argument("--num-speakers", type=int)
    ap.add_argument("--min-speakers", type=int)
    ap.add_argument("--max-speakers", type=int)
    ap.add_argument("--phone", action="store_true", help="simulate an 8 kHz phone line first (for wideband test audio)")
    ap.add_argument("--no-diarization", action="store_true")
    ap.add_argument("--out", type=Path, default=HERE / "results" / "calls")
    args = ap.parse_args()

    asr = Transcriber(args.backend, args.model, language=None if args.language == "auto" else args.language,
                      prompt=args.prompt)
    diar = None if args.no_diarization else Diarizer(args.diarization, args.diar_device)

    for src in args.files:
        name = src.stem
        out = args.out / name
        out.mkdir(parents=True, exist_ok=True)
        wav = prepare_audio(src, out / "audio.wav", phone=args.phone)
        dur = duration(wav)
        print(f"\n== {src.name}  ({dur/60:.1f} min)")

        if probe_channels(src) == 2:
            write_rttm(reference_from_stereo(src), name, out / "channels.ref.rttm")
            print("   stereo input: wrote channels.ref.rttm (per-channel speaker reference)")

        res = asr.transcribe(wav, word_timestamps=True)
        print(f"   ASR {res.seconds:.0f}s (RTF {res.seconds/dur:.2f}), language={res.language}")
        (out / "asr.json").write_text(json.dumps(asdict(res), ensure_ascii=False, indent=1), encoding="utf-8")

        meta = {"source": str(src), "duration_s": dur, "asr_backend": args.backend, "asr_model": args.model,
                "language_setting": args.language, "detected_language": res.language,
                "asr_seconds": res.seconds, "phone_sim": args.phone}
        turns_full, turns_excl = [], []
        if diar:
            turns_full, turns_excl, dsec = diar(wav, args.num_speakers, args.min_speakers, args.max_speakers)
            write_rttm(turns_full, name, out / "diarization.rttm")
            spks = sorted({t.speaker for t in turns_full})
            print(f"   diarization {dsec:.0f}s (RTF {dsec/dur:.2f}), {len(spks)} speakers: {', '.join(spks)}")
            meta.update(diarization=diar.name, diarization_seconds=dsec, num_speakers_found=len(spks))

        merged = speakers_for_words(res, turns_excl)
        write_tsv(merged, out / "segments.tsv")
        (out / "transcript.txt").write_text(
            "\n".join(f"[{fmt(t.start)}] {t.speaker}: {t.text}" for t in merged) + "\n", encoding="utf-8")
        write_html(merged, "audio.wav", src.name, out / "transcript.html")
        (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        print(f"   -> {out/'transcript.html'}")
        for t in merged[:6]:
            print(f"   [{fmt(t.start)}] {t.speaker}: {t.text[:90]}")

    if shutil.which("open") and len(args.files) == 1:
        print("\nopen it with:  open", (args.out / args.files[0].stem / "transcript.html"))


if __name__ == "__main__":
    main()
