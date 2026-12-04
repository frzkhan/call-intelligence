import { useEffect, useState } from "react";
import { Navigate, NavLink, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderOpen, Plug, Plus, RefreshCw } from "lucide-react";
import { api, type Policies, type ProcessingSettings, type Source } from "../api";
import { ErrorText, PageHeader } from "../components";
import { dateTime } from "../format";
import { ActivitySection, UsersSection } from "./Users";

const TABS = [
  { id: "sources", label: "Audio sources" },
  { id: "processing", label: "Processing" },
  { id: "policies", label: "Policies" },
  { id: "users", label: "Users" },
  { id: "activity", label: "Activity" },
  { id: "system", label: "System" },
] as const;

export default function SettingsPage() {
  const { tab } = useParams();
  if (!TABS.some((t) => t.id === tab)) return <Navigate to="/settings/sources" replace />;
  return (
    <div className="page settings">
      <PageHeader title="Settings" description="Where recordings come from, how they're processed, and who can sign in. Scoring criteria live under Scorecards." />
      <nav className="tabs" role="tablist" aria-label="Settings sections">
        {TABS.map((t) => (
          <NavLink key={t.id} to={`/settings/${t.id}`} role="tab" aria-selected={tab === t.id} className={({ isActive }) => (isActive ? "active" : "")}>
            {t.label}
          </NavLink>
        ))}
      </nav>
      {tab === "sources" && <SourcesSection />}
      {tab === "processing" && <ProcessingSection />}
      {tab === "policies" && <PoliciesSection />}
      {tab === "users" && <UsersSection />}
      {tab === "activity" && <ActivitySection />}
      {tab === "system" && <SystemSection />}
    </div>
  );
}

// --- Audio sources ------------------------------------------------------------------------------

function SourcesSection() {
  const qc = useQueryClient();
  const sources = useQuery({ queryKey: ["sources"], queryFn: api.sources, refetchInterval: 10000 });
  const refresh = () => qc.invalidateQueries({ queryKey: ["sources"] });
  const [adding, setAdding] = useState(false);

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Audio sources</h2>
          <p>Folders and systems recordings are imported from. Files can also be uploaded by hand on the Calls page.</p>
        </div>
        {!adding && <button onClick={() => setAdding(true)}><Plus size={15} /> Add source</button>}
      </div>
      <div className="card-body">
        {adding && <AddSource onDone={() => { setAdding(false); refresh(); }} />}
        <ErrorText error={sources.error} />
        {sources.data?.length === 0 && !adding && (
          <div className="empty-state">
            <FolderOpen size={28} />
            <strong>No sources connected</strong>
            <span>Connect a folder your phone system saves recordings to, and new calls are imported automatically.</span>
          </div>
        )}
        <ul className="sources">
          {sources.data?.map((s) => <SourceRow key={s.id} source={s} onChange={refresh} />)}
        </ul>
      </div>
    </section>
  );
}

function AddSource({ onDone }: { onDone: () => void }) {
  const types = useQuery({ queryKey: ["source-types"], queryFn: api.sourceTypes });
  const [type, setType] = useState("local_folder");
  const [name, setName] = useState("Recordings folder");
  const [path, setPath] = useState("");
  const [recursive, setRecursive] = useState(true);
  const [poll, setPoll] = useState(15);
  const [bySubfolder, setBySubfolder] = useState(false);
  const [team, setTeam] = useState("");
  const create = useMutation({
    mutationFn: () => api.createSource({ type, name, config: { path, recursive, poll_seconds: poll, agent_from_subfolder: bySubfolder, team: team.trim() || null } }),
    onSuccess: onDone,
  });

  return (
    <form className="add-source" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <div className="source-types">
        {types.data?.map((t) => (
          <label key={t.type} className={`type-card ${type === t.type ? "selected" : ""}`}>
            <input type="radio" name="type" value={t.type} checked={type === t.type} onChange={() => setType(t.type)} />
            <strong>{t.label}</strong>
            <span className="muted small">{t.description}</span>
          </label>
        ))}
        <div className="type-card disabled" aria-disabled>
          <strong><Plug size={14} /> PBX / call-recording API</strong>
          <span className="muted small">Not built yet: pull recordings and agent metadata from your phone system.</span>
        </div>
      </div>
      <label>Name<input value={name} onChange={(e) => setName(e.target.value)} required /></label>
      <label>
        Folder path
        <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="e.g. D:\Recordings or /Users/me/Recordings" required />
        <span className="hint">Files are copied in. Nothing in this folder is moved or deleted.</span>
      </label>
      <div className="row">
        <label className="check"><input type="checkbox" checked={recursive} onChange={(e) => setRecursive(e.target.checked)} /> Include subfolders</label>
        <label className="inline">Check every <input type="number" min={5} max={3600} value={poll} onChange={(e) => setPoll(Number(e.target.value))} /> seconds</label>
      </div>
      <label className="check">
        <input type="checkbox" checked={bySubfolder} onChange={(e) => { setBySubfolder(e.target.checked); if (e.target.checked) setRecursive(true); }} />
        Each agent has their own subfolder
      </label>
      {bySubfolder && <span className="hint">The subfolder name becomes the agent, e.g. <code>Recordings/Ayesha/0312.wav</code> is recorded as Ayesha.</span>}
      <label>Team <span className="muted small">(optional)</span>
        <input value={team} onChange={(e) => setTeam(e.target.value)} placeholder="e.g. Support" maxLength={200} />
        <span className="hint">Every call from this folder is recorded under this team.</span>
      </label>
      <ErrorText error={create.error} />
      <div className="row">
        <button type="submit" disabled={create.isPending}>Connect folder</button>
        <button type="button" className="quiet" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

function SourceRow({ source: s, onChange }: { source: Source; onChange: () => void }) {
  const qc = useQueryClient();
  const toggle = useMutation({ mutationFn: () => api.updateSource(s.id, { enabled: !s.enabled }), onSuccess: onChange });
  const del = useMutation({ mutationFn: () => api.deleteSource(s.id), onSuccess: onChange });
  const scan = useMutation({
    mutationFn: () => api.scanSource(s.id),
    onSuccess: () => { onChange(); qc.invalidateQueries({ queryKey: ["calls"] }); },
  });
  const it = s.items;
  return (
    <li className="source">
      <div className="source-main">
        <div>
          <strong>{s.name}</strong> <span className={`badge ${s.enabled ? "ok" : "muted"}`}>{s.enabled ? "Watching" : "Paused"}</span>
          <div className="muted small mono">{String(s.config.path)}{s.config.recursive ? " (incl. subfolders)" : ""}</div>
          {!!(s.config.agent_from_subfolder || s.config.team) && (
            <div className="muted small">
              {s.config.agent_from_subfolder ? "Agent from subfolder name" : ""}
              {s.config.agent_from_subfolder && s.config.team ? " · " : ""}
              {s.config.team ? `Team ${String(s.config.team)}` : ""}
            </div>
          )}
          <div className="muted small">
            Last checked {dateTime(s.last_scan_at)} · {it.imported ?? 0} imported
            {it.duplicate ? ` · ${it.duplicate} duplicates skipped` : ""}
            {it.waiting ? ` · ${it.waiting} waiting for copy to finish` : ""}
            {it.error ? ` · ${it.error} rejected` : ""}
          </div>
          {s.last_error && <div className="error-text small">{s.last_error}</div>}
          {scan.data && <div className="small">Scan: {scan.data.scan.seen} files seen, {scan.data.scan.imported} new imported.</div>}
        </div>
        <div className="row">
          <button className="quiet" onClick={() => scan.mutate()} disabled={scan.isPending}><RefreshCw size={14} className={scan.isPending ? "spin" : ""} /> {scan.isPending ? "Scanning…" : "Scan now"}</button>
          <button className="quiet" onClick={() => toggle.mutate()}>{s.enabled ? "Pause" : "Resume"}</button>
          <button className="quiet danger" onClick={() => { if (confirm(`Disconnect "${s.name}"? Calls already imported are kept.`)) del.mutate(); }}>Remove</button>
        </div>
      </div>
      <ErrorText error={scan.error || toggle.error || del.error} />
    </li>
  );
}

// --- Processing settings ------------------------------------------------------------------------

const LANGUAGES = [
  { v: "ur", l: "Urdu (incl. Urdu–English mixing)" },
  { v: "en", l: "English" },
  { v: "auto", l: "Detect automatically (not recommended for Urdu)" },
];
const MODELS = ["large-v3-turbo", "large-v3", "medium", "small"];

function ProcessingSection() {
  const qc = useQueryClient();
  const saved = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [s, setS] = useState<ProcessingSettings | null>(null);
  useEffect(() => { if (saved.data) setS(saved.data); }, [saved.data]);
  const save = useMutation({
    mutationFn: api.saveSettings,
    onSuccess: (d) => { qc.setQueryData(["settings"], d); qc.invalidateQueries({ queryKey: ["system"] }); },
  });
  if (!s) return <section className="card"><div className="card-body"><ErrorText error={saved.error} /></div></section>;

  const asr = (patch: Partial<ProcessingSettings["asr"]>) => setS({ ...s, asr: { ...s.asr, ...patch } });
  const dia = (patch: Partial<ProcessingSettings["diarization"]>) => setS({ ...s, diarization: { ...s.diarization, ...patch } });
  const ana = (patch: Partial<ProcessingSettings["analysis"]>) => setS({ ...s, analysis: { ...s.analysis, ...patch } });
  const num = (v: string) => (v === "" ? null : Number(v));
  const dirty = JSON.stringify(s) !== JSON.stringify(saved.data);

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Processing</h2>
          <p>Applies to calls processed from now on. Use “Reprocess” on a call to run it again with new settings.</p>
        </div>
      </div>
      <form className="card-body form-stack" onSubmit={(e) => { e.preventDefault(); save.mutate(s); }}>
        <fieldset>
          <legend>Transcription</legend>
          <div className="grid2">
            <label>Language
              <select value={s.asr.language} onChange={(e) => asr({ language: e.target.value })}>
                {LANGUAGES.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
              </select>
              {s.asr.language === "auto" && <span className="hint warn">In testing, automatic detection wrote most Urdu calls in Hindi script. Choose Urdu for Urdu calls.</span>}
            </label>
            <label>Model
              <select value={s.asr.model} onChange={(e) => asr({ model: e.target.value })}>
                {MODELS.map((m) => <option key={m} value={m}>{m}{m === "large-v3-turbo" ? " (recommended)" : ""}</option>)}
              </select>
            </label>
            <label>Engine
              <select value={s.asr.backend} onChange={(e) => asr({ backend: e.target.value as "mlx" | "faster" })}>
                <option value="mlx">MLX Whisper (Apple Silicon)</option>
                <option value="faster">faster-whisper (Windows / NVIDIA / CPU)</option>
              </select>
            </label>
          </div>
          <label>Vocabulary hint <span className="muted small">(optional)</span>
            <textarea rows={2} value={s.asr.initial_prompt ?? ""} placeholder="Product and place names the calls often mention, e.g. Jazz 4G, Charsadda Road, refund"
              onChange={(e) => asr({ initial_prompt: e.target.value || null })} />
          </label>
        </fieldset>
        <fieldset>
          <legend>Speaker separation</legend>
          <label className="check"><input type="checkbox" checked={s.diarization.enabled} onChange={(e) => dia({ enabled: e.target.checked })} /> Separate speakers</label>
          <div className="grid3">
            <label>Exact number of speakers<input type="number" min={1} max={10} placeholder="auto" value={s.diarization.num_speakers ?? ""} onChange={(e) => dia({ num_speakers: num(e.target.value) })} /></label>
            <label>At least<input type="number" min={1} max={10} placeholder="auto" value={s.diarization.min_speakers ?? ""} onChange={(e) => dia({ min_speakers: num(e.target.value) })} /></label>
            <label>At most<input type="number" min={1} max={10} placeholder="auto" value={s.diarization.max_speakers ?? ""} onChange={(e) => dia({ max_speakers: num(e.target.value) })} /></label>
          </div>
          <span className="hint">Leave blank to detect. Setting “exact” to 2 helps when every call is one agent and one customer.</span>
          <label className="check">
            <input type="checkbox" checked={s.diarization.channel_roles} onChange={(e) => dia({ channel_roles: e.target.checked })} />
            Use recording channels when a call has two
          </label>
          <span className="hint">Stereo call recordings usually put the agent on one channel and the customer on the other. When the two channels really are separate, each voice is attributed exactly and speaker separation is skipped. Turn this off if your stereo files duplicate the same mix.</span>
        </fieldset>
        <AnalysisFields a={s.analysis} set={ana} />
        <ErrorText error={save.error} />
        <div className="form-actions">
          {save.isSuccess && !dirty && <span className="muted small">Saved</span>}
          {dirty && <button type="button" className="quiet" onClick={() => setS(saved.data!)}>Discard changes</button>}
          <button type="submit" disabled={!dirty || save.isPending}>Save changes</button>
        </div>
      </form>
    </section>
  );
}

function AnalysisFields({ a, set }: { a: ProcessingSettings["analysis"]; set: (p: Partial<ProcessingSettings["analysis"]>) => void }) {
  const status = useQuery({
    queryKey: ["analysis-models", a.base_url],
    queryFn: () => api.analysisModels(a.base_url),
    enabled: /^https?:\/\/.+/.test(a.base_url),
    retry: false,
  });
  const models = status.data?.available ?? [];
  const options = models.includes(a.model) || !a.model ? models : [a.model, ...models];
  return (
    <fieldset>
      <legend>Conversation analysis</legend>
      <label className="check"><input type="checkbox" checked={a.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Analyse every call after transcription</label>
      <span className="hint">A local language model writes the summary, customer intent, reason for calling, questions, objections and unresolved issues. It runs in Ollama on this computer or your office network, never in the cloud.</span>
      <div className="grid2">
        <label>Ollama address
          <input value={a.base_url} onChange={(e) => set({ base_url: e.target.value })} placeholder="http://127.0.0.1:11434" />
          {status.data && !status.data.reachable && <span className="hint warn">Ollama isn't answering at this address. Start Ollama, or check the address.</span>}
          {status.error && <span className="hint warn">{(status.error as Error).message}</span>}
        </label>
        <label>Model
          <select value={a.model} onChange={(e) => set({ model: e.target.value })}>
            {options.map((m) => <option key={m} value={m}>{m}{status.data?.reachable && !models.includes(m) ? " (not installed)" : ""}</option>)}
          </select>
          <span className="hint">Models installed in Ollama. A Qwen instruct model of 7–8B works well. Install others with <code>ollama pull</code>.</span>
        </label>
        <label>Write the analysis in
          <select value={a.output_language} onChange={(e) => set({ output_language: e.target.value as "en" | "ur" })}>
            <option value="en">English</option>
            <option value="ur">Urdu</option>
          </select>
        </label>
        <label>Max context (tokens)
          <input type="number" min={8192} max={262144} step={4096} value={a.max_context} onChange={(e) => set({ max_context: Number(e.target.value) })} />
          <span className="hint">Longer calls need more memory. 32,768 fits about 30 minutes of Urdu speech; longer calls are refused rather than cut short.</span>
        </label>
      </div>
    </fieldset>
  );
}

function PoliciesSection() {
  const qc = useQueryClient();
  const saved = useQuery({ queryKey: ["policies"], queryFn: api.policies });
  const [p, setP] = useState<Policies | null>(null);
  useEffect(() => { if (saved.data) setP(saved.data); }, [saved.data]);
  const save = useMutation({
    mutationFn: api.savePolicies,
    onSuccess: (d) => { qc.setQueryData(["policies"], d); },
  });
  if (!p) return <section className="card"><div className="card-body"><ErrorText error={saved.error} /></div></section>;

  const ret = (patch: Partial<Policies["retention"]>) => setP({ ...p, retention: { ...p.retention, ...patch } });
  const fl = (patch: Partial<Policies["flags"]>) => setP({ ...p, flags: { ...p.flags, ...patch } });
  const dirty = JSON.stringify(p) !== JSON.stringify(saved.data);
  const day = (v: string) => (v === "" ? null : Number(v));
  const terms = (v: string) => v.split(",").map((x) => x.trim()).filter(Boolean);

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Policies</h2>
          <p>Who sees personal details, how long recordings are kept, how repeat contacts are grouped, and the words the risk checks look for.</p>
        </div>
      </div>
      <form className="card-body form-stack" onSubmit={(e) => { e.preventDefault(); save.mutate(p); }}>
        <fieldset>
          <legend>Privacy</legend>
          <span className="hint">Phone numbers, account and card numbers, CNICs and emails in transcripts, summaries and scores. The recording itself is not altered.</span>
          <div className="choice-list" role="radiogroup" aria-label="Hide personal details from">
            {([
              ["nobody", "Show to everyone", "Everyone who can open a call sees the full transcript."],
              ["agents", "Hide from agents", "Agents see masked details on their own calls. Managers and admins see everything."],
              ["everyone", "Hide from everyone", "Masked for all roles. Managers and admins can reveal a call; each reveal is recorded in the activity log."],
            ] as const).map(([v, label, help]) => (
              <label key={v} className={`choice ${p.privacy.mask_for === v ? "on" : ""}`}>
                <input type="radio" name="mask_for" checked={p.privacy.mask_for === v} onChange={() => setP({ ...p, privacy: { mask_for: v } })} />
                <span><strong>{label}</strong><span className="muted small">{help}</span></span>
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset>
          <legend>Repeat contacts</legend>
          <div className="grid2">
            <label>Group a customer's calls into one case when they call back within (days)
              <input type="number" min={1} max={180} value={p.cases.repeat_window_days} onChange={(e) => setP({ ...p, cases: { repeat_window_days: Number(e.target.value) } })} />
            </label>
          </div>
          <span className="hint">Only calls with a customer reference (account or phone number) are grouped. Changing this affects new calls.</span>
        </fieldset>
        <fieldset>
          <legend>Retention</legend>
          <span className="hint">Leave blank to keep everything. Purges run hourly. Calls marked “keep for legal” are never deleted.</span>
          <div className="grid2">
            <label>Delete audio after (days)
              <input type="number" min={1} max={3650} placeholder="keep everything" value={p.retention.audio_days ?? ""} onChange={(e) => ret({ audio_days: day(e.target.value) })} />
            </label>
            <label>Delete transcripts and scores after (days)
              <input type="number" min={1} max={3650} placeholder="keep everything" value={p.retention.transcript_days ?? ""} onChange={(e) => ret({ transcript_days: day(e.target.value) })} />
            </label>
          </div>
        </fieldset>
        <fieldset>
          <legend>Risk flags</legend>
          <label className="check"><input type="checkbox" checked={p.flags.enabled} onChange={(e) => fl({ enabled: e.target.checked })} /> Run the code checks on new calls and after analysis</label>
          <label>Customer cancellation words <span className="muted small">(comma separated)</span>
            <textarea rows={2} value={p.flags.cancel_terms.join(", ")} onChange={(e) => fl({ cancel_terms: terms(e.target.value) })} />
          </label>
          <label>Supervisor / escalation words
            <textarea rows={2} value={p.flags.supervisor_terms.join(", ")} onChange={(e) => fl({ supervisor_terms: terms(e.target.value) })} />
          </label>
          <label>Promise, discount and refund words <span className="muted small">(agent side)</span>
            <textarea rows={2} value={p.flags.promise_terms.join(", ")} onChange={(e) => fl({ promise_terms: terms(e.target.value) })} />
          </label>
          <label>Required phrases <span className="muted small">(optional; a call flags if none are heard, e.g. a recording disclosure)</span>
            <textarea rows={2} value={p.flags.required_phrases.join(", ")} onChange={(e) => fl({ required_phrases: terms(e.target.value) })} />
          </label>
          <div className="grid2">
            <label>Flag when the agent talks more than (%)
              <input type="number" min={20} max={95} value={p.flags.max_agent_talk_pct} onChange={(e) => fl({ max_agent_talk_pct: Number(e.target.value) })} />
            </label>
            <label>Flag a turn longer than (seconds)
              <input type="number" min={30} max={1800} value={p.flags.max_monologue_s} onChange={(e) => fl({ max_monologue_s: Number(e.target.value) })} />
            </label>
          </div>
        </fieldset>
        <ErrorText error={save.error} />
        <div className="form-actions">
          {save.isSuccess && !dirty && <span className="muted small">Saved</span>}
          {dirty && <button type="button" className="quiet" onClick={() => setP(saved.data!)}>Discard changes</button>}
          <button type="submit" disabled={!dirty || save.isPending}>Save policies</button>
        </div>
      </form>
    </section>
  );
}

function SystemSection() {
  const sys = useQuery({ queryKey: ["system"], queryFn: api.system });
  const d = sys.data;
  if (!d) return null;
  return (
    <section className="card">
      <div className="card-head"><div><h2>System</h2><p>Models and services this installation uses. Nothing here sends call data off this computer.</p></div></div>
      <dl className="kv card-body">
        <dt>Processing</dt><dd>{d.offline_processing ? "Fully offline: models load from this computer only" : "Model downloads allowed"}</dd>
        <dt>Worker</dt><dd>{d.worker.running ? <span title={`Process id ${d.worker.pid}`}>Running</span> : d.worker.managed ? "Not running" : "Not managed by this server"}</dd>
        {Object.entries(d.models).map(([k, m]) => (
          <div key={k} className="kv-row"><dt>{k === "asr" ? "Speech model" : "Speaker model"}</dt>
            <dd className="mono small">{m.repo} {m.cached ? <span className="badge ok">installed</span> : <span className="badge bad">not downloaded</span>}</dd></div>
        ))}
        <dt>Analysis model</dt>
        <dd className="mono small">
          {d.analysis.model}{" "}
          {!d.analysis.enabled ? <span className="badge muted">off</span>
            : !d.analysis.reachable ? <span className="badge bad">Ollama not running</span>
            : d.analysis.installed ? <span className="badge ok">installed</span> : <span className="badge bad">not installed</span>}
        </dd>
        <dt>Data folder</dt><dd className="mono small">{d.data_dir}</dd>
        <dt>Version</dt><dd>{d.version}</dd>
        <dt>Backup</dt>
        <dd className="row">
          <a className="button-like quiet" href={api.backupUrl} download>Download backup (zip)</a>
          <span className="muted small">Database snapshot, recordings and job outputs.</span>
        </dd>
        <dt>Exports</dt>
        <dd className="row">
          <a className="button-like quiet" href={api.exportCallsUrl} download>Calls CSV</a>
          <a className="button-like quiet" href={api.exportEvaluationsUrl} download>Evaluations CSV</a>
          <a className="button-like quiet" href={api.exportAuditUrl} download>Activity CSV</a>
        </dd>
      </dl>
    </section>
  );
}
