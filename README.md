# Call Intelligence (local-first)

Import customer-call recordings, transcribe them (Urdu, English, mixed), separate the speakers,
and review them with click-to-seek playback. Everything runs and is stored on this computer;
processing never contacts the internet. Product brief: `local_first_call_intelligence_mvp.md`.

![Manager overview: calls, average QA, weekly score trend, what calls are about, teams and recent calls](docs/manager-overview.png)

*Manager overview (demo data).*

**Status:** import (upload and watched folder), queue, transcription, diarization, alignment,
transcript review with click-to-seek, speaker roles and names, and conversation analysis by a local LLM
(summary, customer intent, reason for calling, questions, objections, unresolved issues, outcome,
sentiment, call category, next steps, commitments, escalation)
with clickable evidence, plus talk-time distribution, and QA scorecards (your own weighted
criteria, scored per call by the local LLM with evidence, confidence, "not applicable", and
manager overrides), and agent/team reports (score per scorecard against the team, weekly trend, criteria
most often missed, calls). Agents and teams are set at import, by a watched folder (agent per subfolder,
team per folder), or by hand on a call or several calls at once.

Around that: **risk flags** from deterministic rules (cancellation, supervisor request, promise/discount
language, missing required disclosure, customer frustration, escalation, no clear next step, commitment
made, talk-time and monologue limits) with a **review queue** of flagged calls and unidentified voices;
**scorecard targeting** by team and call direction; **code-rule criteria**
(phrases present/absent, talk ratio, turn length) that are scored without the LLM; **coaching tasks**
created from a failed criterion; **calibration** (an independent reviewer judgment per criterion and
agreement with the AI); **reviewer notes** on a call; **full-text transcript search** (Urdu/Arabic spelling variants folded; multi-word
queries fall back to either word; file and agent names matched too; an optional "try Urdu meanings" step
asks the local model for Urdu terms when an English query finds nothing); an **Overview** page (headline
numbers, score trend, what calls are about, teams, recent calls); **reports**
(criterion × agent pass rates, outcomes by reason for calling); **exports** (CSV for calls, evaluations
and activity; TXT/SRT/VTT/JSON transcripts with personal data masked; original recordings); **retention**
policies with legal hold; a local **backup** download; and **stereo channel attribution** for two-channel
call recordings. Word-level timings are stored and can be shown as low-confidence highlighting in the
transcript.

For quality teams there is a full feedback loop: agents **dispute** a criterion score with a reason and
**acknowledge** each scorecard; managers uphold (the score is corrected with a visible override) or reject
(with a reason the agent sees) from the call or the review queue. **Coaching sessions** bundle an agent's
open coaching tasks with the calls to listen to; holding the session closes the tasks and the agent signs
off. **Moments** are manager-defined phrases (English, Urdu or Roman Urdu, spelling variants folded)
spotted on every call by code, with counts, share of calls, an 8-week trend, a preview before saving, and
a calls filter. **Repeat contacts** group a customer's calls into a case by account or phone number
(within a set number of days), with a repeat-contact rate and a timeline per customer. A **privacy**
policy masks personal details in transcripts, summaries, scores and search for agents or for everyone;
managers can reveal a call, and each reveal is logged. The recording itself is not altered.

Sign-in with three roles (admin, manager, agent) and an activity log of sign-ins, call and recording
access, exports, and every administrative change. Not yet built: PBX/recording-API connectors (the
extension point exists), and anything the brief puts out of scope (live monitoring, telephony, CRM
write-back, voice biometrics).

## Run it

Needs Python 3.11, `uv`, `pnpm` and FFmpeg on PATH.

```bash
uv venv -p 3.11 .venv
uv pip install -p .venv/bin/python -e ".[ai,dev]"
pnpm -C web install && pnpm -C web build
.venv/bin/python -m callintel serve        # http://127.0.0.1:8600
```

`serve` applies database migrations, starts the API and dashboard, starts the processing worker
(restarting it if it crashes), and polls the configured audio sources.

The first time the dashboard is opened it asks for the admin account. The admin adds everyone else
under Settings → Users. If nobody can sign in as admin any more:

```bash
.venv/bin/python -m callintel user reset-password USERNAME   # or: user add NAME --role admin
```

### Roles

| | Admin | Manager | Agent |
|---|---|---|---|
| Calls | all | all | only calls recorded under their agent name |
| Upload, process again, speaker roles, set agent, score, override | yes | yes | no (read-only) |
| Agents, Insights | yes | yes | own report only |
| Scorecards | edit | view | view |
| Settings, audio sources, users, activity log | yes | no | no |

The server enforces these on every request; the dashboard hides what a role can't use. Agents asking
for someone else's call get "not found", and the attempt is logged.

For UI development, run `pnpm -C web dev` (http://localhost:5173). Vite proxies `/api` to `:8600`.

To try the product without real recordings, build a demo database in a separate folder (the script
refuses the real data folder and any folder that already has data):

```bash
CALLINTEL_DATA_DIR=demo-data .venv/bin/python scripts/demo_seed.py
CALLINTEL_DATA_DIR=demo-data .venv/bin/python -m callintel serve
```

It creates 84 synthetic calls (English, Urdu, Roman Urdu) across three teams, with analyses, scores,
flags, moments, repeat customers, disputes and coaching sessions. The sign-in names and password are
printed at the end and written in the script.

### Models (one-time, admin)

Processing runs with `HF_HUB_OFFLINE=1`, so models must already be in the Hugging Face cache:

- ASR: `mlx-community/whisper-large-v3-turbo` (Mac) or `mobiuslabsgmbh/faster-whisper-large-v3-turbo` (Windows/Linux)
- Diarization: `pyannote/speaker-diarization-community-1` (gated: accept the terms on Hugging Face first)

```bash
CALLINTEL_ALLOW_MODEL_DOWNLOADS=1 HF_TOKEN=hf_... .venv/bin/python -m callintel worker --once
```

Conversation analysis uses [Ollama](https://ollama.com) on this computer (or a machine on the
office network). Install a Qwen instruct model once, e.g. `ollama pull qwen3-vl:8b-instruct`
(the default; pick another in Settings). Models are never pulled by the app.

The Settings page shows whether each model is installed.

## How it fits together

```
 upload ─┐                                    ┌─ worker process (long-lived, models stay loaded)
 folder ─┼─> ingest.py ─> SQLite job queue ───┤   transcribe job: validate → prepare 16 kHz →
 (API)  ─┘   hash dedupe,     (data/*.db)     │     transcribe → diarize → align → save
             ffprobe check,                   │   analyze job (queued after it): local LLM via
             original copied untouched        │     Ollama → validated JSON with line evidence
                                              └─ raw outputs kept in data/jobs/<id>/
 FastAPI ── REST + SSE ── React dashboard (web/)
```

- `callintel/pipeline/`: replaceable stages (`asr.py` with mlx and faster-whisper backends, `diarize.py`, `align.py`).
  `python -m callintel.pipeline.run FILE OUTDIR` runs them without the app.
- `callintel/sources/`: audio source connectors. To add one (PBX, call-recording API, SFTP),
  subclass `AudioSourceConnector` (`scan()` + `open_local()`) and register it in `registry.py`.
  Every source goes through the same `ingest_file()`.
- `callintel/pipeline/analyze.py`: the LLM step. It cites transcript line numbers; code drops
  anything that doesn't point at a real line. Output includes summary, intent, reason, questions,
  objections, unresolved issues, products, complaints, unmet requests, cancellation, call category,
  customer/agent sentiment, next steps, commitments and escalation. Category and frustrated sentiment
  are dropped without a cited line because they drive filters and flags.
  The context window is sized from the transcript and
  a call that doesn't fit is refused (Ollama would otherwise silently drop part of it).
  Analysis is a separate job kind, so an LLM failure never marks a good transcript as failed.
  When nobody has set roles, its agent/customer guess is applied as a suggestion to confirm.
- `callintel/scorecards.py` + `callintel/pipeline/evaluate.py`: QA. Scorecards are versioned (an edit
  makes a new version; evaluations keep theirs). The model returns only a status per criterion
  (pass / partial / fail / not_applicable / uncertain), cited lines, an explanation and a confidence.
  Code turns statuses into points (pass = weight, partial = half, fail = 0; N/A and uncertain are left
  out of the total), downgrades any pass/partial/fail without a real cited line to uncertain, and takes
  quotes and timestamps from the stored transcript. Overrides sit next to the AI judgment.
  Each enabled scorecard is one more LLM pass per call.
- `callintel/agents.py`: agent and team reports, computed in code from each call's latest evaluation per
  scorecard (overrides applied). Scorecards are never blended, agents are listed alphabetically rather than
  ranked, and "coach on this" tags only appear with enough scored calls.
- `callintel/auth.py` + `callintel/api/auth_api.py`: passwords (scrypt, standard library), sessions
  (random cookie, only its SHA-256 stored; 12 h idle / 7 day limit; HttpOnly, SameSite=Lax), role checks,
  and the activity log. Every `/api` router requires a signed-in user; stricter checks sit on endpoints.
  Writes whose `Origin` is another site are refused. Five wrong passwords lock a username for a minute.
  Changing someone's role or password signs them out everywhere.
- `callintel/metrics.py`: talk time, silence, overlap and turns, computed in code (never by the LLM)
  from the current speaker assignments, so manual fixes count.
- `callintel/rules.py`: deterministic flags and rule criteria over the stored transcript. Runs with the
  LLM switched off; its terms and limits are edited in Settings → Policies.
- `callintel/redact.py`: masks emails, phone/card/ID numbers in text exports (a safety net, not a
  guarantee — check an export before sending it outside the company).
- `callintel/overview.py`: the Overview page's aggregates (headline score, trend, categories, teams,
  review count), computed in code from stored calls, evaluations and analyses.
- `callintel/api/export_api.py`, `search_api.py`, `review_api.py`, `reports_api.py`: CSV/transcript/audio
  exports, FTS5 transcript search, flags + review queue + notes + coaching + calibration, and the report
  breakdowns. Exports use the same call scoping as the rest of the API and are written to the activity log.
- `callintel/api/quality_api.py`: disputes and acknowledgements, moments, coaching sessions, cases and
  the sidebar counts. Every change is written to the activity log.
- `callintel/moments.py`: phrase matching for moments, recomputed with the flags whenever a transcript or
  its speakers change, and backfilled over every call when a moment is created or edited.
- `callintel/cases.py`: groups calls into a customer's case by `customer_ref` and the repeat window.
  Customers are never inferred from what was said.
- Privacy masking (`redact.redact_deep`, `redact.masked_for`) is applied when a call, search result or
  moment preview is served, according to Settings → Policies → Privacy; nothing stored is rewritten.
- `web/src/pages/Overview.tsx`, `Review.tsx`, `Search.tsx`, `Reports.tsx`, `Coaching.tsx`, `Moments.tsx`,
  `Cases.tsx`: the manager surfaces. The visual rules are in `docs/design-system.md`.
- `callintel/maintenance.py`: hourly retention purge (audio first, then transcripts), never touching a
  call on legal hold; every purge is audited.
- `callintel/jobs.py`: explicit job states. Restart-safe: interrupted jobs are requeued on start.
  Retry uses the current settings. Reprocess makes a new job and keeps the earlier output.
- AI output is stored per job. Manual fixes (segment speaker, roles) never overwrite the original AI values.
  An analysis is flagged out of date if roles or line speakers change after it ran.
- Migrations run with SQLite foreign keys off: batch-mode table rebuilds would otherwise cascade-delete data.

## Configuration (environment)

| variable | default |
|---|---|
| `CALLINTEL_DATA_DIR` | `./data` (database, audio, raw outputs) |
| `CALLINTEL_HOST` / `CALLINTEL_PORT` | `127.0.0.1` / `8600`. Set `0.0.0.0` to let other office PCs sign in. The app serves plain http, so on a shared network put it behind HTTPS (a reverse proxy) before relying on passwords. |
| `CALLINTEL_ALLOW_MODEL_DOWNLOADS` | unset (processing fully offline) |

Language, model and speaker-count settings are set in the dashboard (Settings). Settings → Policies
holds retention days, the phrases the risk checks look for, required disclosures, and the talk-time and
monologue limits. Both policy types can be left at their defaults (keep everything, checks on).

## Tests

```bash
.venv/bin/python -m pytest
```

`asr-eval/` is the separate accuracy test bench (WER/CER/DER) used to choose models. The API tests
(`tests/test_governance.py`) cover flags, the review queue, CSV/transcript exports and redaction,
transcript search, retention with legal hold, scorecard targeting, rule criteria, coaching and
calibration. `tests/test_enterprise.py` covers disputes and acknowledgements, moments, coaching sessions,
cases and privacy masking.
