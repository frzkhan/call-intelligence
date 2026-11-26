import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, CircleDot, FileAudio, Search, Upload, UserPlus, X } from "lucide-react";
import { api, type CallSummary, type People, type UploadResult } from "../api";
import { ErrorText, PageHeader, StatusBadge } from "../components";
import { PeopleForm } from "../people";
import { useAccess } from "../auth";
import { clock, dateTime, isActive, RESOLUTION_LABEL, resolutionTone, scoreTone, STAGE_LABEL } from "../format";

const ACCEPT = ".wav,.mp3,.m4a,.flac";
const ROLES_TEXT = { none: "Assign roles", partial: "Assign roles", suggested: "Confirm roles", confirmed: "Roles set" };

export default function CallsPage() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const { manage, agent } = useAccess();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [drag, setDrag] = useState(0);
  const [results, setResults] = useState<UploadResult[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const calls = useQuery({ queryKey: ["calls", status, q], queryFn: () => api.calls({ status, q }) });
  // Headline numbers come from the server over every call, so they don't change while searching.
  const stats = useQuery({ queryKey: ["calls", "stats"], queryFn: api.callStats });

  const upload = useMutation({
    mutationFn: api.upload,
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
        <Stat label="Total calls" value={st ? String(st.total) : "–"} />
        <Stat label="Processing" value={st ? String(st.processing) : "–"} hint={st?.processing ? "in the queue or running" : "queue is empty"} />
        <Stat
          label="Average QA score"
          value={qaMain ? `${Math.round(qaMain.avg_pct)}%` : "–"}
          tone={scoreTone(qaMain?.avg_pct)}
          hint={qaMain ? [`${qaMain.name}${qaMain.auto ? "" : " (manual)"}, ${qaMain.calls} ${qaMain.calls === 1 ? "call" : "calls"}`, ...qaOthers.map((x) => `${x.name} ${Math.round(x.avg_pct)}%`)].join(" · ") : "no calls scored yet"}
        />
        {manage && <Stat label="Roles to confirm" value={st ? String(st.roles_to_confirm) : "–"} tone={st?.roles_to_confirm ? "warn" : undefined}
          hint={st?.roles_to_confirm ? "say which voice is the agent" : "all set"} />}
        {manage && <Stat label="Failed" value={st ? String(st.failed) : "–"} tone={st?.failed ? "bad" : undefined}
          hint={st?.failed ? "open the call to retry" : "nothing failed"} />}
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
            <input type="search" placeholder="Search by file name, call ID or agent" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search calls" />
          </div>
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Processing status">
            <option value="">All statuses</option>
            {["queued", "transcribing", "diarizing", "completed", "failed", "cancelled"].map((s) => (
              <option key={s} value={s}>{STAGE_LABEL[s]}</option>
            ))}
          </select>
          {selected.size > 0 ? (
            <div className="bulk-bar">
              <span className="small"><strong>{selected.size}</strong> selected</span>
              <button className="sm" onClick={() => setAssigning(true)}><UserPlus size={14} /> Set agent</button>
              <button className="quiet sm" onClick={() => setSelected(new Set())}>Clear</button>
            </div>
          ) : calls.data && <span className="muted small toolbar-count">{calls.data.total} {calls.data.total === 1 ? "call" : "calls"}</span>}
        </div>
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
                <th>Recording</th>
                {!agent && <th>Agent</th>}
                <th>Status</th>
                <th>Reason for call</th>
                <th className="num">QA score</th>
                <th>Speakers</th>
                <th className="num">Duration</th>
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
                          <div className="sub muted">
                            #{c.id} · {dateTime(c.imported_at)}
                            {c.external_call_id && ` · ${c.external_call_id}`}
                            {c.import_method === "source" && " · from folder"}
                          </div>
                          {c.status === "failed" && job?.error && <div className="sub error-text">{job.error.split(" Details:")[0]}</div>}
                        </div>
                      </div>
                    </td>
                    {!agent && (
                      <td className="nowrap-cell">
                        {c.agent_ref ? <><div>{c.agent_ref}</div>{c.team_ref && <div className="sub muted small">{c.team_ref}</div>}</> : <span className="muted small">No agent</span>}
                      </td>
                    )}
                    <td className="nowrap-cell"><StatusBadge status={c.status} progress={job?.progress} /></td>
                    <td className="intent-cell"><IntentCell call={c} /></td>
                    <td className="num">
                      {c.qa_summary?.length ? c.qa_summary.map((s) => (
                        <div key={s.scorecard_id} className={`qa-cell ${s.auto ? "" : "manual"}`}
                          title={s.auto ? s.name : `${s.name}: scored by hand with a scorecard that isn't used for new calls`}>
                          <span className="muted small">{s.name}{!s.auto && " (manual)"}</span> <span className={`score small-score ${s.auto ? scoreTone(s.pct) : "muted"}`}>{s.pct == null ? "–" : `${Math.round(s.pct)}%`}</span>
                        </div>
                      )) : <span className="muted">–</span>}
                    </td>
                    <td>
                      {c.speaker_count > 0 ? (
                        <span className={`roles ${c.roles_state === "confirmed" ? "" : "needs"}`}>
                          {c.speaker_count} · {ROLES_TEXT[c.roles_state]}
                        </span>
                      ) : <span className="muted">–</span>}
                    </td>
                    <td className="num muted">{clock(c.duration_s)}</td>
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
            {q || status ? <><strong>No matching calls</strong><span>Try a different search or status.</span></> : agent ? (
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

function Stat({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: string }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className={`stat-value ${tone ?? ""}`}>{value}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </div>
  );
}

function IntentCell({ call: c }: { call: CallSummary }) {
  const aj = c.analysis_job;
  if (c.intent || c.resolution_status) {
    return (
      <>
        {c.intent && <div className="intent">{c.intent}</div>}
        {c.resolution_status && <span className={`badge ${resolutionTone(c.resolution_status)}`}><span className="badge-dot" />{RESOLUTION_LABEL[c.resolution_status]}</span>}
        {aj && isActive(aj.status) && <span className="muted small"> · updating…</span>}
      </>
    );
  }
  if (aj && isActive(aj.status)) return <span className="muted small"><span className="spinner" /> {aj.status === "queued" ? "Analysis queued" : "Analysing…"}</span>;
  if (aj?.status === "failed") return <span className="error-text small" title={aj.error ?? ""}>Analysis failed</span>;
  return <span className="muted">–</span>;
}
