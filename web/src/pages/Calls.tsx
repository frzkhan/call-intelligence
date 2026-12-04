import { useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, CircleDot, FileAudio, Search, ShieldAlert, SlidersHorizontal, Upload, UserPlus, X } from "lucide-react";
import { api, type CallSummary, type People, type UploadResult } from "../api";
import { ErrorText, PageHeader, Stat, StatusBadge } from "../components";
import { PeopleForm } from "../people";
import { useAccess } from "../auth";
import { clock, dateTime, isActive, RESOLUTION_LABEL, resolutionTone, scoreTone, STAGE_LABEL, scriptLang } from "../format";

const ACCEPT = ".wav,.mp3,.m4a,.flac";
const ROLES_TEXT = { none: "Assign roles", partial: "Assign roles", suggested: "Confirm roles", confirmed: "Roles set" };
const SEVERITY_TONE = { high: "bad", medium: "warn", low: "muted" } as const;

export default function CallsPage() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const { manage, agent } = useAccess();
  const [params, setParams] = useSearchParams();
  const [drag, setDrag] = useState(0);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [showFilters, setShowFilters] = useState(params.toString().length > 1);
  const input = useRef<HTMLInputElement>(null);
  const get = (k: string) => params.get(k) ?? "";
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v); else next.delete(k);
    setParams(next, { replace: true });
  };
  const filters = Object.fromEntries(params.entries());

  const calls = useQuery({ queryKey: ["calls", params.toString()], queryFn: () => api.calls(filters) });
  const stats = useQuery({ queryKey: ["calls", "stats"], queryFn: api.callStats });
  const names = useQuery({ queryKey: ["agent-names"], queryFn: api.agentNames, enabled: manage });
  const review = useQuery({ queryKey: ["review", "last_90"], queryFn: () => api.review("last_90"), enabled: manage });
  const momentList = useQuery({ queryKey: ["moments", "all"], queryFn: () => api.moments("all") });

  const upload = useMutation({
    mutationFn: (files: File[]) => api.upload(files),
    onSuccess: (r) => {
      setResults(r.results);
      qc.invalidateQueries({ queryKey: ["calls"] });
    },
  });
  const retry = useMutation({ mutationFn: api.retry, onSettled: () => qc.invalidateQueries({ queryKey: ["calls"] }) });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: () => qc.invalidateQueries({ queryKey: ["calls"] }) });
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [assigning, setAssigning] = useState(false);
  const assign = useMutation({
    mutationFn: (p: People) => api.assignPeople([...selected], p),
    onSuccess: () => {
      setAssigning(false);
      setSelected(new Set());
      for (const k of ["calls", "agents", "agent-names"]) qc.invalidateQueries({ queryKey: [k] });
    },
  });
  const visible = calls.data?.items ?? [];
  const allChecked = visible.length > 0 && visible.every((c) => selected.has(c.id));
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const toggleAll = () => setSelected(allChecked ? new Set() : new Set(visible.map((c) => c.id)));

  const send = (files: FileList | null) => {
    if (files && files.length) upload.mutate(Array.from(files));
  };

  const st = stats.data;
  const qaMain = st?.qa.find((x) => x.auto) ?? st?.qa[0];
  const qaOthers = st?.qa.filter((x) => x !== qaMain && x.auto) ?? [];
  const filtered = [...params.keys()].some((k) => k !== "q");

  return (
    <div
      className="page"
      onDragEnter={(e) => { if (manage && e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDrag((n) => n + 1); } }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={() => setDrag((n) => Math.max(0, n - 1))}
      onDrop={(e) => { e.preventDefault(); setDrag(0); if (manage) send(e.dataTransfer.files); }}
    >
      {drag > 0 && <div className="drop-overlay"><Upload size={28} /><strong>Drop recordings to import</strong><span>WAV, MP3, M4A or FLAC</span></div>}
      <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => { send(e.target.files); e.target.value = ""; }} />

      <PageHeader
        title={agent ? "My calls" : "Calls"}
        description={agent ? "Your recorded calls, with the AI summary and scores. Listen back and see what went well." : "Recorded conversations, transcribed and analysed on this computer."}
        actions={manage &&
          <button onClick={() => input.current?.click()} disabled={upload.isPending}>
            {upload.isPending ? <span className="spinner" /> : <Upload size={15} />} {upload.isPending ? "Uploading…" : "Upload recordings"}
          </button>
        }
      />

      <div className="stat-grid">
        <Stat label="Calls" value={st ? String(st.total) : "–"} hint="all time" />
        <Stat label="In the queue" value={st ? String(st.processing) : "–"} tone={st?.failed ? "bad" : undefined}
          hint={st ? (st.failed ? `${st.failed} failed · open to retry` : "nothing failed") : ""} />
        <Stat
          label="Average QA"
          value={qaMain ? `${Math.round(qaMain.avg_pct)}%` : "–"}
          tone={scoreTone(qaMain?.avg_pct)}
          hint={qaMain ? `${qaMain.name}${qaMain.auto ? "" : " (manual)"} · ${qaMain.calls} ${qaMain.calls === 1 ? "call" : "calls"}${qaOthers.length ? " · " + qaOthers.map((x) => `${x.name} ${Math.round(x.avg_pct)}%`).join(" · ") : ""}` : "no calls scored yet"}
        />
        {manage && (
          <Link to="/review" className="stat stat-link">
            <span className="stat-label">To review</span>
            <span className={`stat-value ${review.data?.total ? "warn" : ""}`}>{review.data ? String(review.data.total) : "–"}</span>
            <span className="stat-hint">{st?.roles_to_confirm ? `${st.roles_to_confirm} with roles to confirm` : "flags and unidentified voices"}</span>
          </Link>
        )}
      </div>

      <ErrorText error={upload.error} />
      {results.length > 0 && (
        <div className="card upload-panel">
          <div className="card-head compact">
            <h2>Upload results</h2>
            <button className="icon-btn" onClick={() => setResults([])} aria-label="Dismiss"><X size={16} /></button>
          </div>
          <ul className="upload-results">
            {results.map((r, i) => (
              <li key={i} className={r.ok ? (r.created ? "ok" : "dup") : "bad"}>
                {r.ok ? (r.created ? <CheckCircle2 size={15} /> : <CircleDot size={15} />) : <CircleAlert size={15} />}
                <strong>{r.filename}</strong><span>{r.message}</span>
                {r.call_id && <button className="link" onClick={() => nav(`/calls/${r.call_id}`)}>Open</button>}
              </li>
            ))}
          </ul>
        </div>
      )}

      <section className="card table-card">
        <div className="toolbar">
          <div className="search">
            <Search size={15} aria-hidden />
            <input type="search" placeholder="Search by file name, call ID or agent" value={get("q")} onChange={(e) => set("q", e.target.value)} aria-label="Search calls" />
          </div>
          <select value={get("status")} onChange={(e) => set("status", e.target.value)} aria-label="Processing status">
            <option value="">All statuses</option>
            {["queued", "transcribing", "diarizing", "completed", "failed", "cancelled"].map((s) => (
              <option key={s} value={s}>{STAGE_LABEL[s]}</option>
            ))}
          </select>
          <button className={`quiet sm ${showFilters || filtered ? "active-filter" : ""}`} onClick={() => setShowFilters(!showFilters)} aria-expanded={showFilters}>
            <SlidersHorizontal size={14} /> Filters
          </button>
          {manage && <a className="button-like quiet sm" href={api.exportCallsUrl} download title="Every call you can see, as CSV">Export CSV</a>}
          {selected.size > 0 ? (
            <div className="bulk-bar">
              <span className="small"><strong>{selected.size}</strong> selected</span>
              <button className="sm" onClick={() => setAssigning(true)}><UserPlus size={14} /> Set agent</button>
              <button className="quiet sm" onClick={() => setSelected(new Set())}>Clear</button>
            </div>
          ) : calls.data && <span className="muted small toolbar-count">{calls.data.total} {calls.data.total === 1 ? "call" : "calls"}</span>}
        </div>

        {showFilters && (
          <div className="filters">
            <label className="inline small">Agent
              <select value={get("agent")} onChange={(e) => set("agent", e.target.value)}>
                <option value="">Any</option>
                {names.data?.agents.map((a) => <option key={a} value={a}>{a}</option>)}
              </select>
            </label>
            <label className="inline small">Team
              <select value={get("team")} onChange={(e) => set("team", e.target.value)}>
                <option value="">Any</option>
                {names.data?.teams.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
            <label className="inline small">Direction
              <select value={get("direction")} onChange={(e) => set("direction", e.target.value)}>
                <option value="">Any</option><option value="inbound">Inbound</option><option value="outbound">Outbound</option>
              </select>
            </label>
            <label className="inline small">Category
              <select value={get("category")} onChange={(e) => set("category", e.target.value)}>
                <option value="">Any</option>
                {["support", "complaint", "billing", "technical", "sales", "cancellation", "information", "other"].map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            </label>
            <label className="inline small">Customer mood
              <select value={get("sentiment")} onChange={(e) => set("sentiment", e.target.value)}>
                <option value="">Any</option>
                {["frustrated", "negative", "neutral", "positive", "unknown"].map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </label>
            <label className="inline small">Score
              <select value={get("max_score")} onChange={(e) => set("max_score", e.target.value)}>
                <option value="">Any</option><option value="50">Below 50%</option><option value="70">Below 70%</option><option value="85">Below 85%</option>
              </select>
            </label>
            <label className="inline small">Flag
              <select value={get("flag")} onChange={(e) => set("flag", e.target.value)}>
                <option value="">Any</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
              </select>
            </label>
            {(momentList.data?.moments.length ?? 0) > 0 && (
              <label className="inline small">Moment
                <select value={get("moment")} onChange={(e) => set("moment", e.target.value)}>
                  <option value="">Any</option>
                  {momentList.data!.moments.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                </select>
              </label>
            )}
            <label className="inline small">From<input type="date" value={get("date_from")} onChange={(e) => set("date_from", e.target.value)} /></label>
            <label className="inline small">To<input type="date" value={get("date_to")} onChange={(e) => set("date_to", e.target.value)} /></label>
            <label className="inline small">Sort
              <select value={get("sort")} onChange={(e) => set("sort", e.target.value)}>
                <option value="">Newest</option><option value="oldest">Oldest</option><option value="score">Lowest score</option><option value="duration">Longest</option><option value="flags">Most flags</option>
              </select>
            </label>
            <label className="check small">
              <input type="checkbox" checked={get("needs_review") === "true"} onChange={(e) => set("needs_review", e.target.checked ? "true" : "")} /> Needs review
            </label>
            {filtered && <button className="quiet sm" onClick={() => setParams(new URLSearchParams(), { replace: true })}>Clear filters</button>}
          </div>
        )}

        {assigning && selected.size > 0 && (
          <div className="bulk-form">
            <p className="small">Set the agent and team on {selected.size} {selected.size === 1 ? "call" : "calls"}. Leave team empty to clear it.</p>
            <PeopleForm onSave={(p) => assign.mutate(p)} onCancel={() => setAssigning(false)} saving={assign.isPending} error={assign.error}
              submitLabel={`Apply to ${selected.size} ${selected.size === 1 ? "call" : "calls"}`} />
          </div>
        )}
        <ErrorText error={calls.error} />
        <div className="table-wrap">
          <table className="data-table calls">
            <thead>
              <tr>
                {manage && <th className="check-col"><input type="checkbox" checked={allChecked} onChange={toggleAll} aria-label="Select all calls shown" /></th>}
                <th>Call</th>
                {!agent && <th>Agent</th>}
                <th>Reason for call</th>
                <th>Flags</th>
                <th className="num">Score</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {calls.data?.items.map((c) => {
                const job = c.latest_job;
                return (
                  <tr key={c.id} onClick={() => nav(`/calls/${c.id}`)} className={`clickable ${selected.has(c.id) ? "selected" : ""}`}>
                    {manage && (
                      <td className="check-col" onClick={(e) => { e.stopPropagation(); toggle(c.id); }}>
                        <input type="checkbox" checked={selected.has(c.id)} onChange={() => toggle(c.id)} onClick={(e) => e.stopPropagation()} aria-label={`Select ${c.original_filename}`} />
                      </td>
                    )}
                    <td className="rec-cell">
                      <div className="file-cell">
                        <span className="file-icon" aria-hidden><FileAudio size={16} /></span>
                        <div>
                          <div className="file">{c.original_filename}</div>
                          <div className="sub muted" title={[`Call #${c.id}`, c.external_call_id, c.import_method === "source" ? "imported from a folder" : null].filter(Boolean).join(" · ")}>
                            {dateTime(c.imported_at)} · {clock(c.duration_s)}
                            {c.direction && ` · ${c.direction === "inbound" ? "Inbound" : "Outbound"}`}
                          </div>
                          {c.status !== "completed" && <div className="sub"><StatusBadge status={c.status} progress={job?.progress} /></div>}
                          {c.speaker_count > 0 && c.roles_state !== "confirmed" && (
                            <div className="sub needs">{ROLES_TEXT[c.roles_state]}</div>
                          )}
                          {c.status === "failed" && job?.error && <div className="sub error-text">{job.error.split(" Details:")[0]}</div>}
                        </div>
                      </div>
                    </td>
                    {!agent && (
                      <td className="nowrap-cell">
                        {c.agent_ref ? <><div>{c.agent_ref}</div>{c.team_ref && <div className="sub muted small">{c.team_ref}</div>}</> : <span className="muted small">No agent</span>}
                      </td>
                    )}
                    <td className="intent-cell"><IntentCell call={c} /></td>
                    <td className="nowrap-cell">
                      {c.max_severity ? (
                        <FlagCell flags={c.flags ?? []} severity={c.max_severity} />
                      ) : <span className="muted small">–</span>}
                    </td>
                    <td className="num"><ScoreCell call={c} /></td>
                    <td className="actions" onClick={(e) => e.stopPropagation()}>
                      {manage && job && (c.status === "failed" || c.status === "cancelled") && (
                        <button className="quiet sm" onClick={() => retry.mutate(job.id)}>Retry</button>
                      )}
                      {manage && job && isActive(c.status) && !job.cancel_requested && (
                        <button className="quiet sm" onClick={() => cancel.mutate(job.id)}>Cancel</button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {calls.data && calls.data.items.length === 0 && (
          <div className="empty-state">
            <FileAudio size={28} />
            {q_filtered(filters) ? <><strong>No matching calls</strong><span>Try a different search or filter.</span></> : agent ? (
              <><strong>No calls yet</strong><span>Your calls appear here once they're recorded under your name.</span></>
            ) : (
              <><strong>No calls yet</strong><span>Upload recordings, drag them onto this page, or connect a folder in Settings.</span>
                <button onClick={() => input.current?.click()}><Upload size={15} /> Upload recordings</button></>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

const SEV_ORDER: Record<string, number> = { high: 0, medium: 1, low: 2 };
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The most serious flag by name, with the rest counted; hover lists them all. */
function FlagCell({ flags, severity }: { flags: { type: string; label?: string; severity: string }[]; severity: string }) {
  const sorted = [...flags].sort((a, b) => (SEV_ORDER[a.severity] ?? 3) - (SEV_ORDER[b.severity] ?? 3));
  const top = sorted[0];
  return (
    <span className="flag-cell" title={sorted.map((f) => f.label ?? f.type).join(" · ")}>
      <span className={`badge ${SEVERITY_TONE[severity as keyof typeof SEVERITY_TONE] ?? "muted"}`}><ShieldAlert size={12} /> {top?.label ?? top?.type ?? severity}</span>
      {sorted.length > 1 && <span className="muted small ml-6">+{sorted.length - 1}</span>}
    </span>
  );
}

function q_filtered(filters: Record<string, string>): boolean {
  return Object.values(filters).some(Boolean);
}

function IntentCell({ call: c }: { call: CallSummary }) {
  const aj = c.analysis_job;
  if (c.intent || c.resolution_status || c.category) {
    return (
      <>
        {c.intent && <div className="intent" dir="auto" lang={scriptLang(c.intent)}>{c.intent}</div>}
        <div className="intent-tags">
          {c.category && <span className="tag">{cap(c.category)}</span>}
          {c.sentiment === "frustrated" && <span className="tag bad">Frustrated</span>}
          {c.escalation === "yes" && <span className="tag warn">Escalation</span>}
        </div>
        {c.resolution_status && <span className={`badge ${resolutionTone(c.resolution_status)}`}><span className="badge-dot" />{RESOLUTION_LABEL[c.resolution_status]}</span>}
        {aj && isActive(aj.status) && <span className="muted small"> · updating…</span>}
      </>
    );
  }
  if (aj && isActive(aj.status)) return <span className="muted small"><span className="spinner" /> {aj.status === "queued" ? "Analysis queued" : "Analysing…"}</span>;
  if (aj?.status === "failed") return <span className="error-text small" title={aj.error ?? ""}>Analysis failed</span>;
  return <span className="muted">–</span>;
}

/** One score in the row: the auto scorecard if there is one, with the rest folded into a +N. */
function ScoreCell({ call: c }: { call: CallSummary }) {
  const list = c.qa_summary ?? [];
  if (!list.length) return <span className="muted">–</span>;
  const main = list.find((s) => s.auto) ?? list[0];
  const extra = list.filter((s) => s !== main);
  return (
    <span className="score-cell">
      <span className={`score small-score ${main.auto ? scoreTone(main.pct) : "muted"}`}
        title={main.auto ? main.name : `${main.name} (manual)`}>
        {main.pct == null ? "–" : `${Math.round(main.pct)}%`}
      </span>
      {extra.length > 0 && (
        <span className="muted small ml-6" title={extra.map((s) => `${s.name} ${s.pct == null ? "–" : `${Math.round(s.pct)}%`}`).join(" · ")}>+{extra.length}</span>
      )}
    </span>
  );
}
