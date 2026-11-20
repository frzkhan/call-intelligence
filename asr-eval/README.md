# Urdu ASR + diarization test bench

Answers two questions before building the product (brief §6 stages 3–4, §14):

1. **How accurately does local Whisper transcribe Urdu, including on phone-quality audio?**
2. **How well does pyannote separate agent/customer speakers on real calls?**

Everything runs locally. The internet is only used for the first model download.

## Setup (once)

```bash
cd asr-eval
uv venv -p 3.11 .venv && uv pip install -p .venv/bin/python faster-whisper mlx-whisper "pyannote.audio>=4" pyannote.metrics jiwer soundfile numpy
source .venv/bin/activate
```

pyannote models are gated. Sign in on huggingface.co with the account that owns
`~/.cache/huggingface/token` and click **Agree and access repository** on
<https://huggingface.co/pyannote/speaker-diarization-community-1>.

## Test 1 — Urdu ASR accuracy (public data, no setup needed)

Uses the FLEURS Urdu test set (`data/fleurs_ur`, 299 read sentences, female speakers).
Each clip is scored as-is (`clean`) and after passing through a simulated
8 kHz μ-law phone line (`phone`).

```bash
python asr_benchmark.py --limit 100                     # large-v3-turbo by default
python asr_benchmark.py --language auto --conditions phone --limit 100   # Urdu-vs-Hindi detection risk
```

Outputs `results/asr/summary.csv` and per-clip `*.jsonl` (worst first, so you can read the failures).

**Limits:** FLEURS is read Wikipedia text by clear speakers. It gives you a ceiling,
not what real calls will look like. Real calls bring spontaneous speech,
Urdu–English code-switching, noise and cross-talk.

## Test 2 — real calls (the test that matters)

Put recordings in `data/calls/` (wav/mp3/m4a/flac). Then:

```bash
python transcribe_call.py data/calls/*.m4a --num-speakers 2
open results/calls/<name>/transcript.html     # click a line to hear it
```

To get numbers rather than impressions, make a reference for a few calls:

1. Copy `results/calls/<name>/segments.tsv` to `data/calls/<name>.ref.tsv`.
2. Listen and correct the `text` and `speaker` columns (fixing a draft is
   about 5× faster than typing from scratch). Use one consistent label per real
   person (e.g. `agent`, `customer`). Fix start/end times only where they are badly off.
3. Run `python evaluate_calls.py` to get WER, CER, DER and cpWER per call.

**Stereo calls get a free diarization reference.** If your PBX/recorder puts agent and
customer on separate channels, the pipeline writes `channels.ref.rttm`
automatically and `evaluate_calls.py` scores DER against it. No labelling is needed.
(The product should use those channels directly anyway; brief §6 stage 5.)

### Good first test set (10–15 calls)

- 3–5 mock support/sales calls you record yourself over a real phone/WhatsApp call, ideally with natural code-switching ("aap ka order cancel ho gaya hai").
- Real permissioned calls from a pilot business: short and long ones, noisy ones, a heated one, and one with a third speaker or a transfer.

## Metrics, in plain words

| metric | meaning | rough "usable for QA" target* |
|---|---|---|
| WER | % of words wrong (Urdu spacing quirks inflate it) | < 30% on calls |
| CER | % of characters wrong, spaces ignored; the more stable signal for Urdu | < 15% |
| DER | % of speech time given to the wrong / no speaker | < 15% (collar), 2-speaker calls |
| cpWER | WER after grouping by speaker: "who said what" | close to WER (gap = diarization damage) |

\*Targets are a starting point for discussion, not a standard. Check them against how
well the downstream LLM summaries/QA hold up on the same calls.

## Files

- `asr.py`: swappable ASR backends (`mlx` = fast on Mac; `faster` = faster-whisper, the planned Windows engine)
- `diarize.py`: pyannote wrapper, word→speaker merge, stereo-channel reference
- `common.py`: audio prep (ffmpeg, phone simulation), Urdu text normalization, metrics, TSV/RTTM I/O
- `asr_benchmark.py`, `transcribe_call.py`, `evaluate_calls.py`: the three entry points
