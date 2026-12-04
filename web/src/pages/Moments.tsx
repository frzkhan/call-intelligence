import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Sparkles, Trash2 } from "lucide-react";
import { api, type Moment, type MomentInput, type MomentPreview } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { useAccess } from "../auth";

const WINDOWS = [
  { key: "last_7", label: "Last 7 days" },
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];
const SPEAKER_LABEL: Record<Moment["speaker"], string> = { any: "Anyone", agent: "Agent", customer: "Customer" };

export default function MomentsPage() {
  const { manage } = useAccess();
  const [window, setWindow] = useState("last_30");
  const [editing, setEditing] = useState<Moment | "new" | null>(null);
  const q = useQuery({ queryKey: ["moments", window], queryFn: () => api.moments(window) });
  const d = q.data;
  const active = d?.moments.filter((m) => m.enabled) ?? [];
  const top = [...active].sort((a, b) => b.calls - a.calls)[0];

  return (
    <div className="page">
      <PageHeader
        title="Moments"
        description="Phrases you care about, spotted on every call: competitor mentions, refund talk, required disclosures. Matching is exact and repeatable, and each hit links to the line it came from."
        actions={<>
          <select className="window-select" value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
            {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
          </select>
          {manage && <button onClick={() => setEditing("new")}><Plus size={15} /> New moment</button>}
        </>}
      />
      <ErrorText error={q.error} />
      <div className="stat-grid">
        <Stat label="Calls checked" value={d ? String(d.calls) : "–"} hint={WINDOWS.find((w) => w.key === window)?.label.toLowerCase()} />
        <Stat label="Active moments" value={d ? String(active.length) : "–"} hint={d && d.moments.length > active.length ? `${d.moments.length - active.length} paused` : "all running"} />
        <Stat label="Most frequent" value={top && top.calls ? top.name : "–"} hint={top?.share != null ? `${pct(top.share)} of calls` : undefined} />
      </div>

      {editing && <MomentEditor initial={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}

      {d && d.moments.length === 0 ? (
        <div className="card empty-state">
          <Sparkles size={28} />
          <strong>No moments yet</strong>
          <span>Add the phrases your team listens for, in English, Urdu or Roman Urdu. Existing calls are checked straight away.</span>
          {manage && <button onClick={() => setEditing("new")}><Plus size={15} /> New moment</button>}
        </div>
      ) : (
        <section className="card table-card">
          <div className="table-wrap">
            <table className="data-table moments-table">
              <thead><tr><th>Moment</th><th>Listens to</th><th className="num">Calls</th><th className="num">Share</th><th>Last 8 weeks</th>{manage && <th />}</tr></thead>
              <tbody>
                {d?.moments.map((m) => (
                  <tr key={m.id} className={m.enabled ? "" : "inactive"}>
                    <td>
                      <div className="moment-title">
                        <Link to={`/?moment=${m.id}`}>{m.name}</Link>
                        {!m.enabled && <span className="badge muted">Paused</span>}
                      </div>
                      {m.description && <div className="muted small">{m.description}</div>}
                      <div className="phrase-list">{m.phrases.slice(0, 6).map((p) => <span key={p} className="phrase" dir="auto">{p}</span>)}
                        {m.phrases.length > 6 && <span className="muted small">+{m.phrases.length - 6} more</span>}</div>
                    </td>
                    <td className="nowrap">{SPEAKER_LABEL[m.speaker]}</td>
                    <td className="num">{m.calls}</td>
                    <td className="num">{m.share == null ? "–" : pct(m.share)}</td>
                    <td><Spark values={m.trend} /></td>
                    {manage && <td className="nowrap"><button className="icon-btn" title="Edit" onClick={() => setEditing(m)}><Pencil size={15} /></button></td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function pct(v: number) {
  return `${v < 0.1 ? (v * 100).toFixed(1) : Math.round(v * 100)}%`;
}

/** Eight weekly bars, oldest first. */
function Spark({ values }: { values: number[] }) {
  const max = Math.max(1, ...values);
  return (
    <span className="spark" role="img" aria-label={`Calls per week: ${values.join(", ")}`}>
      {values.map((v, i) => <span key={i} style={{ height: `${Math.max(v ? 12 : 4, (100 * v) / max)}%` }} className={v ? "" : "zero"} />)}
    </span>
  );
}

function MomentEditor({ initial, onClose }: { initial: Moment | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [phrases, setPhrases] = useState((initial?.phrases ?? []).join("\n"));
  const [speaker, setSpeaker] = useState<Moment["speaker"]>(initial?.speaker ?? "any");
  const [enabled, setEnabled] = useState(initial?.enabled ?? true);
  const [preview, setPreview] = useState<MomentPreview | null>(null);
  const body = (): MomentInput => ({
    name: name.trim(), description: description.trim() || null, speaker, enabled,
    phrases: phrases.split("\n").map((p) => p.trim()).filter(Boolean),
  });
  const done = () => { qc.invalidateQueries({ queryKey: ["moments"] }); qc.invalidateQueries({ queryKey: ["calls"] }); onClose(); };
  const save = useMutation({ mutationFn: () => (initial ? api.updateMoment(initial.id, body()) : api.createMoment(body())), onSuccess: done });
  const del = useMutation({ mutationFn: () => api.deleteMoment(initial!.id), onSuccess: done });
  const test = useMutation({ mutationFn: () => api.previewMoment(body()), onSuccess: setPreview });
  const hasPhrases = body().phrases.length > 0;

  return (
    <section className="card editor-card">
      <div className="card-head compact"><h2>{initial ? `Edit “${initial.name}”` : "New moment"}</h2></div>
      <form className="card-pad moment-form" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <div className="moment-form-grid">
          <div className="stack">
            <label>Name<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} placeholder="e.g. Competitor mentioned" /></label>
            <label><span>Description <span className="muted">(optional)</span></span><input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this tells a manager" /></label>
            <label>Who says it
              <select value={speaker} onChange={(e) => setSpeaker(e.target.value as Moment["speaker"])}>
                <option value="any">Anyone on the call</option><option value="agent">The agent</option><option value="customer">The customer</option>
              </select>
            </label>
            <label className="switch"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /><span className="track" />Check new calls for this moment</label>
          </div>
          <label className="phrases-field">Phrases, one per line
            <textarea rows={8} value={phrases} onChange={(e) => { setPhrases(e.target.value); setPreview(null); }} dir="auto"
              placeholder={"other network\nbetter offer\ndoosri company"} />
            <span className="hint">Matches anywhere in a line, ignoring case and Urdu spelling variants.</span>
          </label>
        </div>
        {preview && (
          <div className="preview-box">
            <p><strong>{preview.matched}</strong> of the latest {preview.checked} calls would match.</p>
            {preview.examples.length > 0 && (
              <ul>
                {preview.examples.map((x) => (
                  <li key={`${x.call_id}-${x.line}`}>
                    <Link to={`/calls/${x.call_id}`} target="_blank">#{x.call_id}</Link>
                    <span className="muted small">{x.agent_ref ?? "no agent"}</span>
                    <span className="sample-line" dir="auto">{x.text}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        <ErrorText error={save.error || del.error || test.error} />
        <div className="form-actions">
          <button type="submit" disabled={save.isPending || !name.trim() || !hasPhrases}>{initial ? "Save and re-check calls" : "Create and check calls"}</button>
          <button type="button" className="quiet" disabled={!hasPhrases || test.isPending} onClick={() => test.mutate()}>{test.isPending ? "Checking…" : "Test on recent calls"}</button>
          <button type="button" className="quiet" onClick={onClose}>Cancel</button>
          {initial && <button type="button" className="quiet danger ml-auto" onClick={() => { if (confirm(`Delete “${initial.name}”? Its matches are removed from every call.`)) del.mutate(); }}><Trash2 size={14} /> Delete</button>}
        </div>
      </form>
    </section>
  );
}
