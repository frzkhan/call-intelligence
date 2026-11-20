# Local-First Call Intelligence

## Product and MVP Implementation Brief

## 1. Product overview

Build a local-first AI call intelligence and quality-assurance
application for businesses with sales or customer-support teams.

The product processes customer-call recordings on a company's own
Windows workstation or local office PC. It transcribes conversations,
separates speakers, evaluates agent performance against configurable
scorecards, identifies risks and recurring customer issues, and presents
actionable analytics to managers.

**Core promise:** Review and understand customer conversations at scale
without sending recordings or transcripts to external AI services.

This is a working product brief for a coding agent. Prioritize a
functional, testable MVP over speculative features.

## 2. Target customers

The product should be industry-agnostic at its core and initially target
businesses with sales or support teams, including:

-   BPO and call-center operators
-   Retail and service businesses
-   Real-estate sales teams
-   Insurance companies
-   Healthcare appointment and support teams
-   Banks and financial services (subject to stricter security and
    compliance requirements)
-   Telecom and subscription businesses

Do not hard-code industry-specific assumptions into the processing
engine. Use configurable evaluation templates.

## 3. Deployment and privacy principles

### Initial deployment

-   Single Windows workstation or small local office PC.
-   Local web dashboard accessible from the workstation.
-   Design the architecture so multiple authorized users on the same LAN
    can access the dashboard later.
-   All audio processing, transcription, diarization, LLM analysis and
    storage should run locally by default.
-   No mandatory cloud API calls.
-   Internet may be used by an administrator for initial model downloads
    and software updates, but the application must support offline
    operation after setup.

### Privacy and security

-   Store audio and derived data locally.
-   Provide role-based access control.
-   Encrypt sensitive data at rest where practical.
-   Support configurable audio and transcript retention periods.
-   Record administrative and user access events.
-   Never use customer recordings to train models.
-   Do not expose raw recordings or transcripts to unauthorized users.
-   Make it clear that local deployment does not by itself guarantee
    legal or regulatory compliance.

## 4. MVP scope

### Must-have features

1.  Import audio recordings manually and through a watched local folder.
2.  Batch processing queue with progress and error states.
3.  Speech-to-text transcription.
4.  Word- or segment-level timestamps.
5.  Speaker diarization.
6.  Agent/customer role assignment.
7.  Call summary and structured extraction.
8.  Configurable quality-assurance scorecards.
9.  Evidence-backed AI evaluation.
10. Flagged-call review queue.
11. Agent and team performance dashboards.
12. Search and filter calls.
13. Local user authentication and basic roles.
14. Export reports to CSV.

### Explicitly out of scope for the first MVP

-   Live call monitoring and real-time coaching
-   Outbound or inbound telephony infrastructure
-   Automatic CRM write-back
-   Voice biometrics or identifying people by voice across calls
-   Automated disciplinary decisions
-   Fully autonomous actions based on call analysis
-   Cloud-hosted multi-tenant SaaS
-   Native mobile applications

## 5. Main user workflow

1.  An administrator installs the application and downloads/caches the
    required local AI models.
2.  The administrator creates teams, agents and evaluation scorecards.
3.  A user imports recordings or places them in a watched folder.
4.  The system validates the audio and creates processing jobs.
5.  Local workers transcribe the audio, align timestamps and diarize
    speakers.
6.  The system assigns agent/customer roles using trusted metadata where
    available, or requests manual confirmation.
7.  The analysis engine generates a summary, call categories, outcomes,
    sentiment indicators and QA scores.
8.  A manager reviews the call, evidence and flagged moments.
9.  Managers view trends across agents, teams and time periods.

## 6. Audio processing pipeline

Use a modular pipeline so components can be replaced independently.

### Stage 1: Ingestion

Support initially:

-   WAV
-   MP3
-   M4A
-   FLAC

Capture:

-   Original filename
-   File size
-   Duration
-   Sample rate
-   Channel count
-   Import time
-   Optional external call ID
-   Optional agent ID
-   Optional team ID
-   Optional call direction
-   Processing status

Validate files and provide understandable errors for corrupt,
unsupported or empty recordings.

Preserve the original recording. Generate normalized working audio as a
separate derived asset.

### Stage 2: Audio preparation

-   Use FFmpeg for decoding and normalization.
-   Preserve original audio.
-   Create a speech-processing copy at the sample rate expected by the
    selected models.
-   Handle stereo and mono audio.
-   If the two speakers are recorded on separate channels, preserve
    channel information and use it to improve role assignment.
-   Do not discard channel metadata.

### Stage 3: Transcription

Recommended starting options:

-   Faster-Whisper for efficient local Whisper inference.
-   WhisperX where word-level alignment and integration with diarization
    are useful.

Requirements:

-   Detect or configure language.
-   Support English and Urdu as initial target languages.
-   Expect Urdu-English code-switching in the same sentence.
-   Store segment text, start time, end time and confidence where
    available.
-   Store word-level timestamps when available.
-   Make the ASR implementation replaceable.
-   Do not assume Urdu-English accuracy is sufficient without testing
    against real telephone recordings.

### Stage 4: Speaker diarization

Original OpenAI Whisper does **not** provide native speaker diarization.

Use pyannote.audio or a compatible diarization pipeline. WhisperX can
integrate transcription, alignment and diarization workflows.

Requirements:

-   Identify speaker turns.
-   Assign stable speaker labels within each recording,
    e.g. `SPEAKER_00`, `SPEAKER_01`.
-   Store start and end times for each speaker turn.
-   Support overlapping speech where the selected model provides it.
-   Preserve uncertainty and model confidence where available.
-   Do not claim that diarization identifies a real person's identity.
-   Do not assume `SPEAKER_00` is always the agent.
-   Support manual correction of speaker labels and roles.

### Stage 5: Speaker role assignment

Diarization separates voices; it does not inherently know who is the
agent or customer.

Use the following priority order:

1.  Trusted PBX metadata or separate recording channels.
2.  Explicit metadata supplied during import.
3.  Manual assignment in the review interface.
4.  Optional heuristic suggestions, clearly marked as suggestions and
    never treated as certain.

Store both the diarization speaker ID and the assigned business role
separately.

Example:

-   `SPEAKER_00` -\> `agent`
-   `SPEAKER_01` -\> `customer`

### Stage 6: Conversation analysis

Pass the transcript and relevant metadata to a local
instruction-following LLM.

Generate structured output for:

-   Short call summary
-   Customer intent
-   Reason for contact
-   Product or service discussed
-   Questions asked
-   Objections raised
-   Customer complaints
-   Commitments or promises made
-   Next steps
-   Resolution status
-   Call outcome/category
-   Escalation requirement
-   Sentiment indicators

The model must distinguish between explicit evidence and inference. If
the transcript does not support a conclusion, return `unknown` or
`not_applicable` rather than inventing details.

## 7. Quality assurance scorecards

This is a core differentiator.

Allow administrators to create, edit, activate and version scorecards. A
scorecard contains criteria, descriptions, weights and evaluation
instructions.

Example sales scorecard:

  Criterion                             Weight
  ---------------------------------- ---------
  Proper greeting                           10
  Understood customer requirements          20
  Explained product correctly               20
  Handled objections                        20
  Professional communication                15
  Clear closing or next step                15
  **Total**                            **100**

Example support scorecard:

  Criterion                                  Weight
  --------------------------------------- ---------
  Proper greeting and verification               15
  Understood the issue                           20
  Accuracy of information                        20
  Empathy and professionalism                    15
  Followed required procedure                    15
  Resolved issue or explained next step          15
  **Total**                                 **100**

These are examples, not universal rules. Each business must configure
its own criteria.

### Evaluation output

For every criterion, return:

-   Criterion ID
-   Status: `pass`, `partial`, `fail`, `not_applicable`, or `uncertain`
-   Score
-   Maximum score
-   Explanation
-   Supporting transcript quotation
-   Supporting timestamp range
-   Confidence or evidence strength
-   Reviewer override, if any

### Scoring rules

-   Never award or deduct points without transcript evidence.
-   Do not treat a missing mention as a failure unless the criterion
    explicitly requires it.
-   Allow `not_applicable`.
-   Distinguish an actual failure from insufficient evidence.
-   Validate score totals in application code.
-   Use deterministic scoring logic after the model returns
    criterion-level judgments.
-   Keep the model's raw evaluation response for debugging and audit.
-   Allow managers to override scores with a reason.
-   Preserve original AI scores and human overrides separately.

Do not use an LLM's overall score without criterion-level evidence.

## 8. Risk detection and flagged calls

Create configurable detection rules for events such as:

-   Customer threatens to cancel.
-   Customer requests a supervisor.
-   Repeated unresolved complaint.
-   Agent makes an unsupported promise.
-   Unauthorized discount or commitment.
-   Required disclosure appears to be missing.
-   Customer expresses strong frustration.
-   Sales opportunity or follow-up may have been missed.
-   Call ends without a clear resolution or next step.

Each flag should include:

-   Flag type
-   Severity
-   Explanation
-   Evidence quotation
-   Timestamp
-   Confidence
-   Review status

Flags are review recommendations, not automatic findings of misconduct.

## 9. Dashboard and application screens

### A. Overview

Display:

-   Total calls processed
-   Calls awaiting review
-   Average QA score
-   Calls flagged for review
-   Average call duration
-   Score trends over time
-   Common customer issues
-   Team-level performance

### B. Calls

Searchable table with:

-   Date/time
-   Agent
-   Team
-   Duration
-   Call category
-   QA score
-   Processing status
-   Flag count

Filters:

-   Date range
-   Agent
-   Team
-   Score range
-   Call outcome
-   Flag severity
-   Processing status

### C. Call detail

Show:

-   Audio player with waveform or progress bar
-   Transcript with timestamps
-   Speaker labels and roles
-   Clickable transcript segments that seek the audio player
-   Summary
-   Extracted information
-   QA scorecard and evidence
-   Flags and review status
-   Reviewer notes and score overrides

### D. Agents

Show:

-   Agent profile
-   Calls processed
-   Average QA score
-   QA trend
-   Criterion-level strengths and weaknesses
-   Common flags
-   Comparison with team averages

Avoid simplistic rankings that fail to account for call difficulty, call
type or volume.

### E. Scorecards

Allow administrators to:

-   Create scorecards
-   Add and remove criteria
-   Set weights
-   Define evaluation instructions
-   Select applicable teams or call types
-   Preview the scorecard
-   Version and activate scorecards

### F. Insights

Provide basic queries and aggregate reporting, such as:

-   What are the most common customer complaints this month?
-   What objections are preventing sales?
-   Which issues are most frequently unresolved?
-   Which QA criteria are most often failed?
-   What products generate the most complaints?

Answers must be grounded in stored call data and link to supporting
calls. Do not allow an LLM to invent aggregate statistics. Calculate
counts and averages using database queries.

## 10. Suggested technology stack

Use a modular architecture.

### Desktop and user interface

-   Tauri or Electron
-   React
-   TypeScript
-   Local web dashboard
-   Audio player with timestamp seeking

### Application backend

-   NestJS
-   REST API initially
-   Background job orchestration
-   WebSocket or server-sent events for processing progress

### AI workers

-   Python
-   Faster-Whisper
-   WhisperX where appropriate
-   pyannote.audio for diarization
-   FFmpeg for audio processing
-   Ollama or llama.cpp for local LLM inference

### Local models

Evaluate a Qwen-family instruction model for structured conversation
analysis. Select model size based on workstation hardware and measured
quality.

Do not hard-code a single model. Make model configuration replaceable.

### Data

-   PostgreSQL for application data
-   Local filesystem for original and derived audio
-   Optional vector search later, only if needed for semantic retrieval

### Architecture guideline

Keep the AI pipeline in Python and the business application/API in
NestJS. Communicate through a well-defined job interface or local queue.
Avoid tightly coupling the frontend to a specific AI model.

## 11. Suggested data model

Create entities/tables for:

-   `users`
-   `roles`
-   `teams`
-   `agents`
-   `calls`
-   `audio_assets`
-   `processing_jobs`
-   `transcript_segments`
-   `transcript_words` (optional if word-level output is retained)
-   `speakers`
-   `speaker_turns`
-   `scorecards`
-   `scorecard_versions`
-   `scorecard_criteria`
-   `call_evaluations`
-   `criterion_evaluations`
-   `call_flags`
-   `review_notes`
-   `audit_events`
-   `system_settings`

Important relationships:

-   A call can have multiple audio assets.
-   A call has many transcript segments.
-   A call has multiple speakers and speaker turns.
-   A call can have one or more evaluations over time.
-   An evaluation references a specific scorecard version.
-   A criterion evaluation references its criterion and includes
    evidence.
-   Human overrides must not overwrite the original AI evaluation.

## 12. Processing job states

Use explicit job states:

-   `queued`
-   `validating`
-   `preparing_audio`
-   `transcribing`
-   `aligning`
-   `diarizing`
-   `analyzing`
-   `evaluating`
-   `completed`
-   `failed`
-   `cancelled`

Store stage-level progress, timestamps, retry count and error details.

Make jobs restartable. Avoid processing the same recording twice
accidentally. Use file hashes or another reliable idempotency key, while
allowing an administrator to intentionally reprocess a call with a
different model or scorecard version.

## 13. Hardware targets

Initial workstation profiles to test:

### Standard workstation

-   Intel Core i7 or AMD Ryzen 7 class CPU
-   32 GB RAM
-   1 TB NVMe storage
-   CPU inference or supported integrated acceleration

### GPU workstation

-   Intel Core i9 or AMD Ryzen 9 class CPU
-   64 GB RAM
-   NVIDIA GPU with approximately 12-16 GB VRAM
-   2 TB NVMe storage

These are starting test profiles, not guaranteed minimum requirements.
Benchmark real throughput and memory use with the chosen models.

The application should:

-   Detect available CPU, RAM and GPU.
-   Select suitable model configurations.
-   Limit concurrent jobs based on available resources.
-   Expose queue and processing estimates where possible.
-   Avoid freezing the UI during inference.

## 14. Testing and acceptance criteria

Build a test dataset with permissioned, representative recordings.
Include:

-   English calls
-   Urdu calls
-   Urdu-English code-switching
-   Different accents
-   Telephone-bandwidth audio
-   Background noise
-   Short and long calls
-   Overlapping speech
-   Calls with more than two speakers
-   Calls with silence or very low volume

### MVP acceptance tests

1.  User can import supported audio formats.
2.  Invalid files produce clear errors.
3.  Jobs run locally without external AI API calls.
4.  Transcripts contain usable timestamps.
5.  Diarization creates speaker turns.
6.  Users can manually correct speaker roles.
7.  Call detail transcript segments seek to the correct audio position.
8.  QA evaluations contain evidence and timestamps.
9.  Score totals are calculated and validated by application code.
10. `not_applicable` and `uncertain` are supported.
11. Managers can filter calls and review flags.
12. Agent metrics are calculated from stored evaluations.
13. Failed jobs can be retried.
14. The application can restart without losing job state.
15. No recording or transcript is transmitted externally by default.

### Quality validation

Compare AI evaluations against human reviewers on a representative
sample. Track:

-   Transcription error rate, including code-switching
-   Speaker diarization error rate
-   Agreement between AI and human QA judgments
-   False-positive and false-negative rates for flags
-   Processing time per minute of audio
-   Memory and GPU usage

Do not market accuracy claims until measured on representative customer
data.

## 15. Development milestones

### Milestone 1: Audio pipeline

-   Project scaffolding
-   Audio import
-   Audio validation and preparation
-   Faster-Whisper transcription
-   Timestamp storage
-   Basic processing queue

### Milestone 2: Speaker diarization

-   Integrate pyannote.audio
-   Integrate WhisperX alignment if useful
-   Store speaker turns
-   Manual speaker-role assignment
-   Transcript/audio synchronized review

### Milestone 3: Conversation analysis

-   Local LLM integration
-   Structured summaries
-   Intent and outcome extraction
-   Sentiment indicators
-   Evidence-linked outputs

### Milestone 4: Quality assurance

-   Scorecard management
-   Criterion-level evaluation
-   Evidence and timestamp validation
-   Deterministic score calculation
-   Human review and overrides

### Milestone 5: Management dashboard

-   Overview
-   Call search and detail
-   Agent analytics
-   Flagged-call queue
-   CSV export
-   Basic business insights

### Milestone 6: Pilot hardening

-   Install and update workflow
-   Hardware detection
-   Security and retention controls
-   Performance benchmarks
-   Testing with a real business
-   Fix issues based on reviewer feedback

A 10-week schedule is an initial planning estimate, not a commitment.
Model quality, hardware and integration work may change it.

## 16. Product principles for the coding agent

1.  Build a working vertical slice before implementing every screen.
2.  Keep transcription, diarization, LLM analysis and scoring as
    replaceable modules.
3.  Keep all AI inference local by default.
4.  Never confuse speaker labels with real-world identity.
5.  Never infer agent identity from speaker order alone.
6.  Every QA judgment must have supporting evidence or be marked
    uncertain.
7.  Calculate metrics and scores in normal application code, not through
    free-form LLM responses.
8.  Preserve original recordings and original AI outputs.
9.  Make human review and correction first-class workflows.
10. Prefer reliability, traceability and clear failure states over
    impressive but unverified AI features.

## 17. First implementation task

Start by building a vertical slice:

1.  Create a local application shell and backend.
2.  Import one audio recording.
3.  Run local transcription.
4.  Run speaker diarization.
5.  Align transcript segments with speaker turns.
6.  Display the audio player and timestamped transcript.
7.  Let a user assign agent/customer roles.
8.  Persist the result locally.

Do not start with the full analytics dashboard. First prove that the
audio pipeline works reliably on real Urdu-English telephone recordings.

**Definition of the first milestone:** A user can import a call
recording, see an accurate-enough timestamped transcript with speaker
separation, listen to any transcript segment, and manually identify the
agent and customer - entirely on the local workstation.
