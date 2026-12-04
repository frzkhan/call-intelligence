export type JobStatus =
  | "queued" | "validating" | "preparing_audio" | "transcribing" | "diarizing" | "aligning" | "analyzing" | "evaluating"
  | "completed" | "failed" | "cancelled";

export type Role = "agent" | "customer" | "other" | "unknown";

export interface Job {
  id: number;
  call_id: number;
  kind: "transcribe" | "analyze" | "evaluate";
  source_job_id: number | null;
  scorecard_version_id: number | null;
  reason: string;
  status: JobStatus;
  progress: number | null;
  attempts: number;
  error: string | null;
  cancel_requested: boolean;
  stage_log: { stage: string; started_at?: string; ended_at?: string | null; at?: string; note?: string }[];
  config: { asr: Record<string, unknown>; diarization: Record<string, unknown>; analysis?: Record<string, unknown> } | null;
  result_meta: Record<string, number | string> | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export type Severity = "low" | "medium" | "high";
export interface Flag {
  id: number; type: string; label?: string; severity: Severity; explanation: string; evidence: number[];
  confidence: "high" | "medium" | "low"; source: "rule" | "llm" | "manual";
  status: "open" | "confirmed" | "dismissed"; note: string | null;
  reviewed_by: string | null; reviewed_at: string | null; created_at: string;
}
export interface ReviewItem {
  id: number; filename: string; imported_at: string; agent_ref: string | null; team_ref: string | null;
  duration_s: number | null; severity: Severity | null; reasons: string[]; flags: Flag[];
}
export interface ReviewQueue { window: WindowInfo; total: number; items: ReviewItem[] }
export interface CoachingTask {
  id: number; agent_ref: string; call_id: number | null; scorecard_id: number | null;
  criterion_key: string | null; criterion_name: string | null; note: string | null;
  status: "open" | "done" | "cancelled"; created_by: string | null; created_at: string; done_at: string | null;
  session_id?: number | null;
}
export interface CalibrationRow { name: string; reviews: number; ai_agreement_pct: number | null }
export interface Calibration { window: WindowInfo; reviews: number; ai_agreement_pct: number | null; criteria: CalibrationRow[] }
export interface ReportCell { judged: number; pass_pct: number | null; missed_pct: number | null }
export interface ReportCriterion { scorecard: string; key: string; name: string; agents: Record<string, ReportCell> }
export interface Reports {
  criteria: { window: WindowInfo; agents: string[]; criteria: ReportCriterion[] };
  intents: { window: WindowInfo; rows: { intent: string; total: number; outcomes: Record<string, number> }[] };
}
export interface SearchHit {
  kind: "line" | "call";
  call_id: number; idx: number | null; start: number | null; end: number | null;
  text: string | null; snippet: string | null;
  filename?: string; agent_ref?: string | null; imported_at?: string | null;
}
export interface SearchResult {
  query: string; total: number; items: SearchHit[];
  expanded?: string[];  // absent on servers from before query expansion existed
  indexed?: { calls: number; lines: number };
}
export interface Policies {
  retention: { audio_days: number | null; transcript_days: number | null };
  flags: {
    enabled: boolean; cancel_terms: string[]; supervisor_terms: string[]; promise_terms: string[];
    required_phrases: string[]; max_agent_talk_pct: number; max_monologue_s: number;
  };
  privacy: { mask_for: "nobody" | "agents" | "everyone" };
  cases: { repeat_window_days: number };
}

export interface Dispute {
  id: number; call_id: number; item_id: number; agent_ref: string | null; raised_by: string | null; reason: string;
  status: "open" | "upheld" | "rejected"; resolution_note: string | null; resolved_by: string | null;
  resolved_at: string | null; created_at: string;
  criterion?: string; call?: { id: number; original_filename: string; agent_ref: string | null; imported_at: string };
}
export interface EvalAck { username: string | null; comment: string | null; at: string }
export interface Moment {
  id: number; name: string; description: string | null; phrases: string[]; speaker: "any" | "agent" | "customer";
  enabled: boolean; created_by: string | null; updated_at: string; calls: number; share: number | null; trend: number[];
}
export interface MomentInput { name: string; description?: string | null; phrases: string[]; speaker: Moment["speaker"]; enabled: boolean }
export interface MomentPreview {
  checked: number; matched: number;
  examples: { call_id: number; original_filename: string; agent_ref: string | null; line: number; text: string }[];
}
export interface CallMoment { id: number; name: string; evidence: number[]; hits: number }
export interface CaseBrief {
  id: number; customer_ref: string | null; status: "open" | "closed"; title: string | null;
  calls: { id: number; imported_at: string; agent_ref: string | null; current: boolean }[];
}
export interface CaseRow {
  id: number; customer_ref: string | null; title: string | null; status: "open" | "closed"; created_at: string;
  last_call_at: string | null; closed_at: string | null; closed_by: string | null; calls: number;
  issue?: string | null; latest_resolution?: Resolution | null;
  timeline?: {
    id: number; original_filename: string; imported_at: string; agent_ref: string | null; team_ref: string | null;
    duration_s: number | null; summary: string | null; reason: string | null; resolution_status: Resolution | null;
    sentiment: string | null;
  }[];
}
export interface CaseList { window: string; cases: number; repeat_cases: number; repeat_rate: number | null; items: CaseRow[] }
interface SessionCallBrief { id: number; original_filename: string; imported_at: string; duration_s: number | null; summary: string | null }
export interface CoachingSession {
  id: number; agent_ref: string; title: string; scheduled_for: string | null; status: "planned" | "completed" | "cancelled";
  notes: string | null; agent_ack_at: string | null; agent_comment: string | null; created_by: string | null;
  created_at: string; completed_at: string | null; task_count: number; call_count: number;
  tasks?: { id: number; criterion_name: string | null; note: string | null; status: string; call: SessionCallBrief | null }[];
  calls?: { id: number; note: string | null; start: number | null; call: SessionCallBrief | null }[];
}

export interface CallSummary {
  id: number;
  original_filename: string;
  file_size: number;
  duration_s: number | null;
  sample_rate: number | null;
  channels: number | null;
  codec: string | null;
  imported_at: string;
  import_method: string;
  external_call_id: string | null;
  agent_ref: string | null;
  team_ref: string | null;
  direction: string | null;
  customer_ref: string | null;
  case_id: number | null;
  status: JobStatus | "not_processed";
  current_job_id: number | null;
  latest_job: Job | null;
  speaker_count: number;
  roles_assigned: boolean;
  roles_state: "none" | "partial" | "suggested" | "confirmed";
  analysis_job: Job | null;
  intent: string | null;
  category: string | null;
  sentiment: string | null;
  escalation: "yes" | "no" | "unknown" | null;
  resolution_status: Resolution | null;
  qa_summary?: { scorecard_id: number; name: string; pct: number | null; auto: boolean }[];
  flags?: Flag[];
  flag_count?: number;
  max_severity?: Severity | null;
  needs_review?: boolean;
}

export interface CallStats {
  total: number; processing: number; failed: number; roles_to_confirm: number;
  qa: { scorecard_id: number; name: string; auto: boolean; calls: number; avg_pct: number }[];
}

export type QaStatus = "pass" | "partial" | "fail" | "not_applicable" | "uncertain";
export interface QaScore { points: number; max: number; total_weight: number; pct: number | null; coverage_pct: number; counts: Record<QaStatus, number> }
export interface EvalItem {
  id: number; key: string | null; name: string; weight: number; instructions: string | null;
  ai: { status: QaStatus; points: number | null; explanation: string | null; confidence: "high" | "medium" | "low" };
  evidence: number[]; quote: string | null; start: number | null; end: number | null;
  override: { status: QaStatus; score: number | null; reason: string; at: string } | null;
  status: QaStatus; points: number | null;
  disputes?: Dispute[];
}
export interface Evaluation {
  id: number; job_id: number; scorecard_id: number; scorecard_name: string; version: number; version_id: number;
  model: string; created_at: string; stale: boolean; ai_score: QaScore; score: QaScore; items: EvalItem[];
  acks?: EvalAck[];
}
export interface QaEntry { scorecard_id: number; scorecard_name: string; archived: boolean; job: Job | null; evaluation: Evaluation | null }

export interface InsightExample {
  call_id: number; filename: string; imported_at: string; agent_ref: string | null; text: string | null;
  start: number | null; status?: QaStatus;
}
export interface InsightTheme { name: string; description: string; calls: number; mentions: number; pct_of_covered: number | null; examples: InsightExample[] }
export interface InsightRow {
  agent?: string | null; key?: string; name?: string; evaluations?: number; judged: number;
  counts: Record<QaStatus, number>; fail_or_partial_pct: number | null; calls: InsightExample[];
}
export interface InsightResult {
  kind: "themes" | "agents" | "criteria" | "unsupported"; topic?: string; topic_label?: string;
  headline: string; narrative: string | null; warning?: string; themes?: InsightTheme[]; rows?: InsightRow[];
  criterion?: { key: string; name: string };
  coverage?: Record<string, number>;
  window?: { key: string; label: string; from: string | null; to: string; basis: string };
}
export interface InsightRun {
  id: number; question: string; topic: string | null;
  params: { window?: string; criterion_key?: string | null; plan_note?: string; agent?: string | null; team?: string | null; direction?: string | null };
  status: "queued" | "running" | "completed" | "failed"; stage: string | null; error: string | null; model: string | null;
  unchecked_names?: string[];
  calls_covered: number | null; headline: string | null; created_at: string; finished_at: string | null; result?: InsightResult | null;
}
export interface InsightOptions {
  presets: { question: string; topic: string; window: string }[];
  windows: { key: string; label: string }[];
  topics: { key: string; label: string }[];
  criteria: { key: string; name: string; scorecards: string[] }[];
  analysis: { transcribed: number; outdated: number; not_analysed: number };
}

export interface CriterionDef {
  id?: number; key?: string | null; name: string; weight: number; instructions: string | null;
  kind?: "llm" | "rule"; rule?: Record<string, unknown> | null;
}
export interface ScorecardTarget { teams: string[]; directions: string[] }
export interface Scorecard {
  id: number; name: string; enabled: boolean; archived: boolean; version: number | null; version_id: number | null;
  description: string | null; target: ScorecardTarget; criteria: CriterionDef[]; total_weight: number;
  evaluations: number; updated_at: string;
}
export interface ScorecardInput {
  name: string; description: string | null; enabled: boolean; target: ScorecardTarget; criteria: CriterionDef[];
}
export interface ScorecardTemplate extends ScorecardInput { id: string }

export type Answered = "yes" | "no" | "partly" | "unknown";
export type Resolution = "resolved" | "partially_resolved" | "unresolved" | "unknown" | "not_applicable";
export interface Statement { value: string | null; basis: "explicit" | "inferred" | "unknown"; evidence: number[] }
export interface Finding { text: string; evidence: number[] }

export interface AnalysisResult {
  summary: string | null;
  speaker_roles: { speaker: string; role: Role; evidence: number[] }[];
  customer_intent: Statement;
  reason_for_contact: Statement;
  questions: (Finding & { asked_by: string; answered: Answered })[];
  objections: (Finding & { raised_by: string; handled: Answered })[];
  unresolved_issues: Finding[];
  resolution_status: Resolution;
  call_category?: { value: string | null; evidence: number[] };
  sentiment?: { customer: "positive" | "neutral" | "negative" | "frustrated" | "unknown"; agent: string; evidence: number[] };
  next_steps?: Finding[];
  commitments?: Finding[];
  escalation?: { needed: "yes" | "no" | "unknown"; reason: string | null; evidence: number[] };
}

export interface CallNote { id: number; text: string; username: string | null; created_at: string }

export interface Analysis {
  id: number;
  job_id: number;
  transcript_job_id: number;
  model: string;
  created_at: string;
  stale: boolean;
  result: AnalysisResult;
}

export interface TalkStats {
  duration_s: number;
  speech_s: number;
  silence_s: number;
  silence_pct: number;
  longest_silence_s: number;
  overlap_s: number | null;
  speaker_switches: number;
  speakers: { speaker_id: number | null; talk_s: number; share_pct: number; pct_of_call: number; turns: number; longest_turn_s: number }[];
}

export interface Speaker {
  id: number;
  label: string;
  display_name: string | null;
  role: Role;
  role_source: string;
  speech_seconds: number | null;
}

export interface Segment {
  id: number;
  idx: number;
  start: number;
  end: number;
  text: string;
  confidence: number | null;
  speaker_id: number | null;
  speaker_id_original: number | null;
  edited: boolean;
  words?: [number, number, number | null, string][];
}

export interface CallDetail extends CallSummary {
  transcript_job_id: number | null;
  jobs: Job[];
  speakers: Speaker[];
  segments: Segment[];
  analysis: Analysis | null;
  talk_stats: TalkStats | null;
  qa: QaEntry[];
  flags: Flag[];
  legal_hold: boolean;
  notes: CallNote[];
  moments?: CallMoment[];
  case?: CaseBrief | null;
  masked?: boolean;
  can_reveal?: boolean;
}

export interface AnalysisSettings {
  enabled: boolean; backend: "ollama"; base_url: string; model: string; output_language: "en" | "ur"; max_context: number; timeout_s: number;
}

export interface AnalysisStatus { enabled: boolean; base_url: string; model: string; reachable: boolean; installed: boolean; available: string[] }

export interface ProcessingSettings {
  asr: { backend: "mlx" | "faster"; model: string; language: string; initial_prompt: string | null; device: string; compute_type: string };
  diarization: { enabled: boolean; pipeline: string; num_speakers: number | null; min_speakers: number | null; max_speakers: number | null; device: string; channel_roles: boolean };
  analysis: AnalysisSettings;
}

export interface SystemStatus {
  version: string;
  data_dir: string;
  offline_processing: boolean;
  worker: { managed: boolean; running: boolean | null; pid?: number | null; restarts?: number };
  backends: Record<string, boolean>;
  models: Record<string, { repo: string; cached: boolean }>;
  analysis: AnalysisStatus;
}

export interface Source {
  id: number;
  type: string;
  name: string;
  config: Record<string, unknown>;
  enabled: boolean;
  last_scan_at: string | null;
  last_error: string | null;
  items: Record<string, number>;
}

export interface SourceType {
  type: string;
  label: string;
  description: string;
}

export interface UploadResult {
  filename: string;
  ok: boolean;
  created: boolean;
  call_id: number | null;
  message: string;
}

export interface ScoreAvg { avg_pct: number | null; calls: number }
export interface WindowInfo { key: string; label: string; from: string | null; to: string; basis: string }
export interface ScorecardRef { id: number; name: string; auto: boolean; calls: number }
export interface AgentRow {
  agent: string; team: string | null; calls: number; talk_s: number;
  scores: Record<string, ScoreAvg>; team_scores: Record<string, ScoreAvg>;
  weakest: { name: string; missed_pct: number; judged: number } | null; last_call_at: string;
}
export interface AgentsOverview {
  window: WindowInfo; scorecards: ScorecardRef[]; agents: AgentRow[]; everyone: Record<string, ScoreAvg>; few_calls: number;
  teams: { team: string; agents: number; calls: number; scores: Record<string, ScoreAvg> }[];
  no_agent: { calls: number; scored: number }; total_calls: number;
}
export interface TrendPoint { week: string; avg_pct: number | null; calls: number }
export interface AgentCriterion {
  key: string; name: string; counts: Record<QaStatus, number>; judged: number;
  pass_pct: number | null; missed_pct: number | null; peer_pass_pct: number | null; peer_judged: number;
}
export interface AgentScorecard extends ScorecardRef {
  agent: ScoreAvg | undefined; peers: ScoreAvg | undefined; everyone: ScoreAvg | undefined;
  trend: TrendPoint[]; peer_trend: TrendPoint[]; criteria: AgentCriterion[];
}
export interface AgentDetail {
  agent: string; team: string | null; window: WindowInfo; few_calls: number; compare_label: string;
  calls: number; scored_calls: number; talk_s: number; avg_call_s: number | null; resolution: Record<string, number>;
  scorecards: AgentScorecard[];
  recent: { id: number; filename: string; imported_at: string; duration_s: number | null; intent: string | null;
    resolution_status: Resolution | null; scores: { scorecard_id: number; name: string; pct: number | null }[] }[];
  coaching: CoachingTask[];
  flags: { type: string; label: string; count: number }[];
}
export interface People {
  agent_ref?: string | null;
  team_ref?: string | null;
  direction?: "inbound" | "outbound" | null;
  legal_hold?: boolean | null;
}

export interface OverviewTotals {
  calls: number; duration_s: number; avg_duration_s: number | null;
  scored: number; avg_pct: number | null; scorecard: { id: number; name: string } | null;
  analysed: number; resolved_pct: number | null; to_review: number; high_flags: number; failed: number;
}
export interface Overview {
  window: WindowInfo;
  totals: OverviewTotals;
  trend: TrendPoint[];
  categories: { key: string; calls: number }[];
  sentiments: Record<string, number>;
  teams: { team: string; calls: number; agents: number; avg_pct: number | null; scorecard?: string | null }[];
  recent: { id: number; filename: string; imported_at: string; agent_ref: string | null; team_ref: string | null;
    category: string | null; sentiment: string | null; pct: number | null; flags: number; needs_review: boolean }[];
}

export type UserRole = "admin" | "manager" | "agent";
export interface AppUser {
  id: number; username: string; display_name: string; role: UserRole; agent_name: string | null; active: boolean;
  created_at: string; last_login_at: string | null;
}
export interface AuthState { setup_required: boolean; user: AppUser | null }
export interface AuditEntry {
  id: number; at: string; username: string | null; action: string; target: string | null; detail: Record<string, unknown>; ip: string | null;
}

/** Fired when the server says the session is gone, so the app can show the sign-in screen. */
export const SIGNED_OUT_EVENT = "callintel:signed-out";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (res.status === 401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") msg = body.detail;
      else if (Array.isArray(body.detail)) msg = body.detail.map((d: { msg: string }) => d.msg).join("; ");
    } catch {
      /* not JSON */
    }
    throw new Error(msg);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  authState: () => request<AuthState>("/api/auth/state"),
  setup: (b: { username: string; display_name: string; password: string }) => request<{ user: AppUser }>("/api/auth/setup", json("POST", b)),
  login: (username: string, password: string) => request<{ user: AppUser }>("/api/auth/login", json("POST", { username, password })),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) =>
    request<{ ok: boolean }>("/api/auth/password", json("POST", { current_password, new_password })),
  users: () => request<AppUser[]>("/api/users"),
  createUser: (b: { username: string; display_name: string; role: UserRole; agent_name: string | null; password: string }) =>
    request<AppUser>("/api/users", json("POST", b)),
  updateUser: (id: number, b: Partial<Pick<AppUser, "display_name" | "role" | "agent_name" | "active">>) =>
    request<AppUser>(`/api/users/${id}`, json("PATCH", b)),
  resetPassword: (id: number, password: string) => request<{ ok: boolean }>(`/api/users/${id}/password`, json("POST", { password })),
  audit: (p: { before_id?: number; action?: string; username?: string }) => {
    const qs = new URLSearchParams(Object.entries(p).filter(([, v]) => v != null && v !== "").map(([k, v]) => [k, String(v)]));
    return request<AuditEntry[]>(`/api/audit?${qs}`);
  },
  calls: (params: Record<string, string | number | boolean | null | undefined>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") qs.set(k, String(v)); });
    return request<{ total: number; items: CallSummary[] }>(`/api/calls?${qs}`);
  },
  callStats: () => request<CallStats>("/api/calls/stats"),
  setCallPeople: (id: number, body: People) => request<{ id: number } & People>(`/api/calls/${id}`, json("PATCH", body)),
  assignPeople: (callIds: number[], body: People) => request<{ updated: number }>("/api/calls/assign", json("POST", { call_ids: callIds, ...body })),
  agents: (window: string) => request<AgentsOverview>(`/api/agents?window=${encodeURIComponent(window)}`),
  agentDetail: (name: string, window: string) =>
    request<AgentDetail>(`/api/agents/detail?name=${encodeURIComponent(name)}&window=${encodeURIComponent(window)}`),
  agentNames: () => request<{ agents: string[]; teams: string[] }>("/api/agents/names"),
  call: (id: number, words = false, reveal = false) => {
    const qs = new URLSearchParams();
    if (words) qs.set("words", "true");
    if (reveal) qs.set("reveal", "true");
    return request<CallDetail>(`/api/calls/${id}${qs.size ? `?${qs}` : ""}`);
  },
  upload: (files: File[], meta: Record<string, string> = {}) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    Object.entries(meta).forEach(([k, v]) => { if (v.trim()) fd.append(k, v.trim()); });
    return request<{ results: UploadResult[] }>("/api/calls", { method: "POST", body: fd });
  },
  audioUrl: (id: number) => `/api/calls/${id}/audio`,
  setRole: (speakerId: number, role: Role) => request<Speaker>(`/api/speakers/${speakerId}`, json("PATCH", { role })),
  setSegmentSpeaker: (segmentId: number, speakerId: number) =>
    request<Segment>(`/api/segments/${segmentId}`, json("PATCH", { speaker_id: speakerId })),
  retry: (jobId: number) => request<Job>(`/api/jobs/${jobId}/retry`, { method: "POST" }),
  cancel: (jobId: number) => request<Job>(`/api/jobs/${jobId}/cancel`, { method: "POST" }),
  reprocess: (callId: number) => request<Job>(`/api/calls/${callId}/reprocess`, { method: "POST" }),
  evaluate: (callId: number, scorecardId: number) =>
    request<Job>(`/api/calls/${callId}/evaluate`, json("POST", { scorecard_id: scorecardId })),
  overrideCriterion: (itemId: number, body: { status: QaStatus | null; score?: number | null; reason?: string | null }) =>
    request<{ score: QaScore }>(`/api/criterion-evaluations/${itemId}`, json("PATCH", body)),
  scorecards: () => request<Scorecard[]>("/api/scorecards"),
  scorecardTemplates: () => request<ScorecardTemplate[]>("/api/scorecard-templates"),
  createScorecard: (s: ScorecardInput) => request<Scorecard>("/api/scorecards", json("POST", s)),
  updateScorecard: (id: number, s: ScorecardInput) => request<Scorecard>(`/api/scorecards/${id}`, json("PUT", s)),
  toggleScorecard: (id: number, enabled: boolean) => request<Scorecard>(`/api/scorecards/${id}`, json("PATCH", { enabled })),
  archiveScorecard: (id: number) => request<void>(`/api/scorecards/${id}`, { method: "DELETE" }),
  insightOptions: () => request<InsightOptions>("/api/insights/options"),
  insights: () => request<InsightRun[]>("/api/insights"),
  insight: (id: number) => request<InsightRun>(`/api/insights/${id}`),
  ask: (body: { question: string; window: string; topic?: string | null; criterion_key?: string | null; agent?: string | null; team?: string | null; direction?: string | null }) =>
    request<InsightRun>("/api/insights", json("POST", body)),
  deleteInsight: (id: number) => request<void>(`/api/insights/${id}`, { method: "DELETE" }),
  refreshAnalyses: () => request<{ queued: number; skipped: number }>("/api/analysis/refresh", { method: "POST" }),
  analyze: (callId: number) => request<Job>(`/api/calls/${callId}/analyze`, { method: "POST" }),
  analysisModels: (baseUrl: string) =>
    request<AnalysisStatus>(`/api/analysis/models?${new URLSearchParams({ base_url: baseUrl })}`),
  settings: () => request<ProcessingSettings>("/api/settings"),
  saveSettings: (s: ProcessingSettings) => request<ProcessingSettings>("/api/settings", json("PUT", s)),
  system: () => request<SystemStatus>("/api/system"),
  sources: () => request<Source[]>("/api/sources"),
  sourceTypes: () => request<SourceType[]>("/api/source-types"),
  createSource: (s: { type: string; name: string; config: Record<string, unknown>; enabled?: boolean }) =>
    request<Source>("/api/sources", json("POST", s)),
  updateSource: (id: number, s: Partial<Pick<Source, "name" | "config" | "enabled">>) =>
    request<Source>(`/api/sources/${id}`, json("PATCH", s)),
  deleteSource: (id: number) => request<void>(`/api/sources/${id}`, { method: "DELETE" }),
  scanSource: (id: number) =>
    request<{ scan: Record<string, number>; source: Source }>(`/api/sources/${id}/scan`, { method: "POST" }),

  // Review, flags and coaching
  review: (window: string) => request<ReviewQueue>(`/api/review?window=${encodeURIComponent(window)}`),
  reviewFlag: (id: number, body: { status: "open" | "confirmed" | "dismissed"; note?: string | null }) =>
    request<Flag>(`/api/flags/${id}`, json("PATCH", body)),
  refreshFlags: (callId: number) => request<{ flags: Flag[] }>(`/api/calls/${callId}/flags/refresh`, { method: "POST" }),
  coaching: (params: { agent?: string | null; status?: string | null } = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v) qs.set(k, v); });
    return request<CoachingTask[]>(`/api/coaching?${qs}`);
  },
  createCoaching: (body: { agent_ref: string; call_id?: number | null; scorecard_id?: number | null; criterion_key?: string | null; criterion_name?: string | null; note?: string | null }) =>
    request<CoachingTask>("/api/coaching", json("POST", body)),
  updateCoaching: (id: number, status: "open" | "done" | "cancelled") =>
    request<CoachingTask>(`/api/coaching/${id}`, json("PATCH", { status })),
  reviewCriterion: (itemId: number, body: { status: QaStatus; note?: string | null }) =>
    request<{ id: number }>(`/api/criterion-evaluations/${itemId}/review`, json("POST", body)),
  calibration: (window: string) => request<Calibration>(`/api/calibration?window=${encodeURIComponent(window)}`),
  reports: (window: string) => request<Reports>(`/api/reports/overview?window=${encodeURIComponent(window)}`),
  overview: (window: string) => request<Overview>(`/api/overview?window=${encodeURIComponent(window)}`),
  addNote: (callId: number, text: string) => request<CallNote>(`/api/calls/${callId}/notes`, json("POST", { text })),
  deleteNote: (noteId: number) => request<void>(`/api/notes/${noteId}`, { method: "DELETE" }),
  search: (q: string, expand = false) =>
    request<SearchResult>(`/api/search?q=${encodeURIComponent(q)}${expand ? "&expand=true" : ""}`),

  // Disputes, acknowledgements, moments, coaching sessions, cases
  navCounts: () => request<{ disputes?: number; sessions?: number; feedback?: number }>("/api/nav-counts"),
  dispute: (itemId: number, reason: string) =>
    request<Dispute>(`/api/criterion-evaluations/${itemId}/dispute`, json("POST", { reason })),
  disputes: (status: string | null = "open") => request<Dispute[]>(`/api/disputes${status ? `?status=${status}` : ""}`),
  decideDispute: (id: number, body: { decision: "upheld" | "rejected"; note?: string | null; status?: QaStatus | null }) =>
    request<Dispute>(`/api/disputes/${id}`, json("PATCH", body)),
  acknowledge: (evaluationId: number, comment?: string | null) =>
    request<{ acks: EvalAck[] }>(`/api/evaluations/${evaluationId}/acknowledge`, json("POST", { comment })),
  myFeedback: () => request<{ evaluations: { evaluation_id: number; call_id: number; original_filename: string; imported_at: string; score: number | null; acknowledged: boolean }[]; unacknowledged: number }>("/api/my/feedback"),
  moments: (window: string) => request<{ window: string; calls: number; moments: Moment[] }>(`/api/moments?window=${window}`),
  createMoment: (b: MomentInput) => request<Moment>("/api/moments", json("POST", b)),
  updateMoment: (id: number, b: MomentInput) => request<Moment>(`/api/moments/${id}`, json("PUT", b)),
  deleteMoment: (id: number) => request<void>(`/api/moments/${id}`, { method: "DELETE" }),
  previewMoment: (b: MomentInput) => request<MomentPreview>("/api/moments/preview", json("POST", b)),
  sessions: (params: { agent?: string; status?: string } = {}) =>
    request<CoachingSession[]>(`/api/coaching/sessions?${new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][])}`),
  session: (id: number) => request<CoachingSession>(`/api/coaching/sessions/${id}`),
  createSession: (b: { agent_ref: string; title: string; scheduled_for?: string | null; notes?: string | null; task_ids?: number[]; call_ids?: number[] }) =>
    request<CoachingSession>("/api/coaching/sessions", json("POST", b)),
  updateSession: (id: number, b: { title?: string; scheduled_for?: string | null; notes?: string | null; status?: CoachingSession["status"]; add_task_ids?: number[]; add_call_ids?: number[]; remove_call_ids?: number[] }) =>
    request<CoachingSession>(`/api/coaching/sessions/${id}`, json("PATCH", b)),
  ackSession: (id: number, comment?: string | null) =>
    request<CoachingSession>(`/api/coaching/sessions/${id}/acknowledge`, json("POST", { comment })),
  cases: (p: { window?: string; status?: string; q?: string; repeat_only?: boolean } = {}) =>
    request<CaseList>(`/api/cases?${new URLSearchParams(Object.entries(p).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]))}`),
  case: (id: number) => request<CaseRow>(`/api/cases/${id}`),
  updateCase: (id: number, b: { status?: "open" | "closed"; title?: string | null }) => request<CaseRow>(`/api/cases/${id}`, json("PATCH", b)),
  linkCall: (callId: number, otherCallId: number) => request<CaseBrief>(`/api/calls/${callId}/case`, json("POST", { other_call_id: otherCallId })),
  unlinkCall: (callId: number) => request<null>(`/api/calls/${callId}/case`, { method: "DELETE" }),
  setCustomer: (callId: number, customer_ref: string | null) =>
    request<CaseBrief | null>(`/api/calls/${callId}/customer`, json("PATCH", { customer_ref })),

  // Policies, exports and downloads
  policies: () => request<Policies>("/api/policies"),
  savePolicies: (p: Policies) => request<Policies>("/api/policies", json("PUT", p)),
  setSpeakerName: (speakerId: number, display_name: string | null) =>
    request<Speaker>(`/api/speakers/${speakerId}`, json("PATCH", { display_name })),
  transcriptUrl: (id: number, fmt: "txt" | "srt" | "vtt" | "json", redactPii = true) =>
    `/api/calls/${id}/transcript.${fmt}?redact_pii=${redactPii}`,
  downloadAudioUrl: (id: number) => `/api/calls/${id}/audio/download`,
  exportCallsUrl: "/api/export/calls.csv",
  exportEvaluationsUrl: "/api/export/evaluations.csv",
  exportAuditUrl: "/api/export/audit.csv",
  backupUrl: "/api/system/backup",
};
