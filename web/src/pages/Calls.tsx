import { useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, CircleDot, FileAudio, Search, Upload, X } from "lucide-react";
import { api, type CallSummary, type UploadResult } from "../api";
import { ErrorText, PageHeader, StatusBadge } from "../components";
import { clock, dateTime, isActive, RESOLUTION_LABEL, resolutionTone, scoreTone, STAGE_LABEL } from "../format";

const ACCEPT = ".wav,.mp3,.m4a,.flac";
const ROLES_TEXT = { none: "Assign roles", partial: "Assign roles", suggested: "Confirm roles", confirmed: "Roles set" };

export default function CallsPage() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [drag, setDrag] = useState(0);
  const [results, setResults] = useState<UploadResult[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const calls = useQuery({ queryKey: ["calls", status, q], queryFn: () => api.calls({ status, q }) });
  const all = useQuery({ queryKey: ["calls", "", ""], queryFn: () => api.calls({}) });

  const upload = useMutation({
    mutationFn: api.upload,
    onSuccess: (r) => {
      setResults(r.results);
      qc.invalidateQueries({ queryKey: ["calls"] });
    },
  });
  const retry = useMutation({ mutationFn: api.retry, onSettled: () => qc.invalidateQueries({ queryKey: ["calls"] }) });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: () => qc.invalidateQueries({ queryKey: ["calls"] }) });

  const send = (files: FileList | null) => {
    if (files && files.length) upload.mutate(Array.from(files));
  };

  const stats = useMemo(() => {
    const items = all.data?.items ?? [];
    const scores = items.flatMap((c) => (c.qa_summary ?? []).map((x) => x.pct)).filter((x): x is number => x != null);
    return {
      total: items.length,
      processing: items.filter((c) => isActive(c.status) || (c.analysis_job && isActive(c.analysis_job.status))).length,
      avgQa: scores.length ? scores.reduce((a, b) => a + b, 0) / scores.length : null,
      review: items.filter((c) => c.status === "failed" || (c.speaker_count > 0 && c.roles_state !== "confirmed")).length,
    };
  }, [all.data]);
  const loaded = !!all.data;

  return (
    <div
      className="page"
      onDragEnter={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDrag((n) => n + 1); } }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={() => setDrag((n) => Math.max(0, n - 1))}
      onDrop={(e) => { e.preventDefault(); setDrag(0); send(e.dataTransfer.files); }}
    >
      {drag > 0 && <div className="drop-overlay"><Upload size={28} /><strong>Drop recordings to import</strong><span>WAV, MP3, M4A or FLAC</span></div>}
      <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => { send(e.target.files); e.target.value = ""; }} />

      <PageHeader
        title="Calls"
        description="Recorded conversations, transcribed and analysed on this computer."
        actions={
          <button onClick={() => input.current?.click()} disabled={upload.isPending}>
            {upload.isPending ? <span className="spinner" /> : <Upload size={15} />} {upload.isPending ? "Uploading…" : "Upload recordings"}
          </button>
        }
      />

      <div className="stat-grid">
        <Stat label="Total calls" value={loaded ? String(stats.total) : "–"} />
        <Stat label="Processing" value={loaded ? String(stats.processing) : "–"} hint={stats.processing ? "in the queue or running" : "queue is empty"} />
        <Stat label="Average QA score" value={stats.avgQa == null ? "–" : `${Math.round(stats.avgQa)}%`} tone={scoreTone(stats.avgQa)} />
        <Stat label="Needs review" value={loaded ? String(stats.review) : "–"} hint="roles to confirm or failed" tone={stats.review ? "warn" : undefined} />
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
          {calls.data && <span className="muted small toolbar-count">{calls.data.total} {calls.data.total === 1 ? "call" : "calls"}</span>}
        </div>
        <ErrorText error={calls.error} />
        <div className="table-wrap">
          <table className="data-table calls">
            <thead>
              <tr>
                <th>Recording</th>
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
                  <tr key={c.id} onClick={() => nav(`/calls/${c.id}`)} className="clickable">
                    <td>
                      <div className="file-cell">
                        <span className="file-icon" aria-hidden><FileAudio size={16} /></span>
                        <div>
                          <div className="file">{c.original_filename}</div>
                          <div className="sub muted">
                            #{c.id} · {dateTime(c.imported_at)}
                            {c.agent_ref && ` · ${c.agent_ref}`}
                            {c.external_call_id && ` · ${c.external_call_id}`}
                            {c.import_method === "source" && " · from folder"}
                          </div>
                          {c.status === "failed" && job?.error && <div className="sub error-text">{job.error.split(" Details:")[0]}</div>}
                        </div>
                      </div>
                    </td>
                    <td><StatusBadge status={c.status} progress={job?.progress} /></td>
                    <td className="intent-cell"><IntentCell call={c} /></td>
                    <td className="num">
                      {c.qa_summary?.length ? c.qa_summary.map((s) => (
                        <div key={s.scorecard_id} className="qa-cell" title={s.name}>
                          <span className="muted small">{s.name}</span> <span className={`score small-score ${scoreTone(s.pct)}`}>{s.pct == null ? "–" : `${Math.round(s.pct)}%`}</span>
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
                      {job && (c.status === "failed" || c.status === "cancelled") && (
                        <button className="quiet sm" onClick={() => retry.mutate(job.id)}>Retry</button>
                      )}
                      {job && isActive(c.status) && !job.cancel_requested && (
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
            {q || status ? <><strong>No matching calls</strong><span>Try a different search or status.</span></> : (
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
