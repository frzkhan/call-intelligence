import { useState } from "react";
import { ClipboardCheck, Pencil, Plus, Trash2 } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type CriterionDef, type Scorecard, type ScorecardInput } from "../api";
import { ErrorText, PageHeader } from "../components";
import { dateTime } from "../format";
import { useAccess } from "../auth";

type Editing = { id: number | null; draft: ScorecardInput };

const BLANK: ScorecardInput = { name: "", description: null, enabled: true, criteria: [{ name: "", weight: 10, instructions: null }] };

export default function ScorecardsPage() {
  const { admin, agent } = useAccess();
  return (
    <div className="page settings">
      <PageHeader title="Scorecards" description={agent ? "What your calls are scored on, and how much each part counts."
        : admin ? "The checklist each call is scored against. Set what a good call looks like for your team."
        : "The checklist each call is scored against. Only admins can change scorecards."} />
      <ScorecardsList />
    </div>
  );
}

function ScorecardsList() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["scorecards"], queryFn: api.scorecards });
  const templates = useQuery({ queryKey: ["scorecard-templates"], queryFn: api.scorecardTemplates });
  const [editing, setEditing] = useState<Editing | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["scorecards"] });
  const { admin } = useAccess();

  const startNew = (tid: string) => {
    const t = templates.data?.find((x) => x.id === tid);
    const draft = t ? { name: t.name, description: t.description, enabled: true, criteria: t.criteria.map((c) => ({ ...c })) } : structuredClone(BLANK);
    setEditing({ id: null, draft });
  };

  return (
    <div className="stack scorecards">
      <div className="tab-intro">
        <p>Define your own quality criteria and weights. The AI judges each criterion with evidence from the transcript, and scores are added up in code. A criterion that didn't come up in a call is marked <em>not applicable</em> rather than failed.</p>
        {admin && !editing && (
          <div className="new-menu">
            <Plus size={15} aria-hidden />
            <select aria-label="New scorecard" defaultValue="" onChange={(e) => { if (e.target.value) startNew(e.target.value); e.target.value = ""; }}>
              <option value="" disabled>New scorecard</option>
              <option value="blank">Blank scorecard</option>
              {templates.data?.map((t) => <option key={t.id} value={t.id}>From template: {t.name}</option>)}
            </select>
          </div>
        )}
      </div>

      {editing && <Editor key={editing.id ?? "new"} editing={editing} onDone={() => { setEditing(null); refresh(); }} />}
      <ErrorText error={list.error} />
      {list.data?.length === 0 && !editing && (
        <div className="card empty-state"><ClipboardCheck size={28} /><strong>No scorecards yet</strong><span>Start from the sales or support template, or build your own.</span></div>
      )}
      {!editing && list.data && list.data.length > 0 && (
        <div className="card scorecards-list">
          {list.data.map((sc) => (
            <ScorecardCard key={sc.id} sc={sc} onEdit={() => setEditing({ id: sc.id, draft: toInput(sc) })} onChange={refresh} />
          ))}
        </div>
      )}
    </div>
  );
}

function toInput(sc: Scorecard): ScorecardInput {
  return { name: sc.name, description: sc.description, enabled: sc.enabled, criteria: sc.criteria.map(({ key, name, weight, instructions }) => ({ key, name, weight, instructions })) };
}

function ScorecardCard({ sc, onEdit, onChange }: { sc: Scorecard; onEdit: () => void; onChange: () => void }) {
  const { admin } = useAccess();
  const toggle = useMutation({ mutationFn: () => api.toggleScorecard(sc.id, !sc.enabled), onSuccess: onChange });
  const archive = useMutation({ mutationFn: () => api.archiveScorecard(sc.id), onSuccess: onChange });
  return (
    <section className="block">
      <div className="block-head">
        <div>
          <h2>{sc.name} <span className="badge">v{sc.version}</span> {sc.enabled ? <span className="badge ok">Auto-scoring</span> : <span className="badge" title="Not used for new calls. You can still score a call with it from the call page.">Manual only</span>}</h2>
          <p>{sc.description ?? "No description"} · {sc.criteria.length} criteria · {sc.evaluations} evaluations · updated {dateTime(sc.updated_at)}</p>
        </div>
        {admin && <div className="row">
          <label className="switch" title="Score every newly transcribed call with this scorecard">
            <input type="checkbox" role="switch" checked={sc.enabled} onChange={() => toggle.mutate()} />
            <span className="track" aria-hidden /> Score new calls
          </label>
          <button className="quiet" onClick={onEdit}><Pencil size={14} /> Edit</button>
          <button className="quiet danger icon-only" title="Remove scorecard" aria-label="Remove scorecard" onClick={() => { if (confirm(`Remove “${sc.name}”? Calls already scored keep their results.`)) archive.mutate(); }}><Trash2 size={14} /></button>
        </div>}
      </div>
      <table className="data-table criteria-table">
        <thead><tr><th>Criterion</th><th className="num">Weight</th></tr></thead>
        <tbody>
          {sc.criteria.map((c) => (
            <tr key={c.id}>
              <td><strong>{c.name}</strong>{c.instructions && <div className="muted small">{c.instructions}</div>}</td>
              <td className="num">{c.weight}</td>
            </tr>
          ))}
          <tr className="total"><td>Total</td><td className="num">{sc.total_weight}</td></tr>
        </tbody>
      </table>
      <ErrorText error={toggle.error || archive.error} />
    </section>
  );
}

function Editor({ editing, onDone }: { editing: Editing; onDone: () => void }) {
  const [d, setD] = useState<ScorecardInput>(editing.draft);
  const save = useMutation({
    mutationFn: () => (editing.id ? api.updateScorecard(editing.id, d) : api.createScorecard(d)),
    onSuccess: onDone,
  });
  const total = d.criteria.reduce((a, c) => a + (Number(c.weight) || 0), 0);
  const setC = (i: number, patch: Partial<CriterionDef>) => setD({ ...d, criteria: d.criteria.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const move = (i: number, by: number) => {
    const c = [...d.criteria];
    const [x] = c.splice(i, 1);
    c.splice(i + by, 0, x);
    setD({ ...d, criteria: c });
  };

  return (
    <form className="card editor" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <div className="card-head">
        <div>
          <h2>{editing.id ? `Edit “${editing.draft.name}”` : "New scorecard"}</h2>
          <p>{editing.id ? "Saving creates a new version. Calls already scored keep the version they were scored with." : "Add the criteria your team is evaluated on, with a weight for each."}</p>
        </div>
      </div>
      <div className="card-body form-stack">
      <div className="grid2">
        <label>Name<input value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} required maxLength={200} /></label>
        <label>Description <span className="muted small">(optional)</span><input value={d.description ?? ""} onChange={(e) => setD({ ...d, description: e.target.value || null })} /></label>
      </div>
      <fieldset>
        <legend>Criteria</legend>
        <ol className="crit-edit">
          {d.criteria.map((c, i) => (
            <li key={i}>
              <div className="crit-row">
                <input aria-label="Criterion name" placeholder="e.g. Proper greeting" value={c.name} onChange={(e) => setC(i, { name: e.target.value })} required />
                <label className="inline">Weight <input type="number" min={1} max={100} value={c.weight} onChange={(e) => setC(i, { weight: Number(e.target.value) })} required /></label>
                <div className="crit-tools">
                  <button type="button" className="quiet" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Move up">↑</button>
                  <button type="button" className="quiet" disabled={i === d.criteria.length - 1} onClick={() => move(i, 1)} aria-label="Move down">↓</button>
                  <button type="button" className="quiet danger" disabled={d.criteria.length === 1} onClick={() => setD({ ...d, criteria: d.criteria.filter((_, j) => j !== i) })} aria-label="Remove criterion">✕</button>
                </div>
              </div>
              <textarea rows={2} placeholder="What should the AI look for? What counts as pass, partial or fail? When is it not applicable?" value={c.instructions ?? ""} onChange={(e) => setC(i, { instructions: e.target.value || null })} />
            </li>
          ))}
        </ol>
        <div className="row">
          <button type="button" className="quiet" onClick={() => setD({ ...d, criteria: [...d.criteria, { name: "", weight: 10, instructions: null }] })} disabled={d.criteria.length >= 30}><Plus size={14} /> Add criterion</button>
          <span className={`small ${total === 100 ? "muted" : "warn-text"}`}>Total weight {total}{total !== 100 && " (scores are shown as a percentage, so it doesn't have to be 100)"}</span>
        </div>
      </fieldset>
      <label className="check"><input type="checkbox" checked={d.enabled} onChange={(e) => setD({ ...d, enabled: e.target.checked })} /> Score new calls automatically</label>
      <span className="hint">Each scorecard adds one more pass of the local AI per call (about as long as the analysis).</span>
      <ErrorText error={save.error} />
      <div className="form-actions">
        <button type="button" className="quiet" onClick={onDone}>Cancel</button>
        <button type="submit" disabled={save.isPending}>{editing.id ? "Save as new version" : "Create scorecard"}</button>
      </div>
      </div>
    </form>
  );
}
