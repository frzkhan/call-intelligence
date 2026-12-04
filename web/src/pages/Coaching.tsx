import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, CheckCircle2, ChevronRight, GraduationCap, Plus } from "lucide-react";
import { api, type CoachingSession, type CoachingTask } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { useAccess } from "../auth";
import { clock, dateTime, scriptLang } from "../format";

const STATUS_LABEL: Record<CoachingSession["status"], string> = { planned: "Planned", completed: "Completed", cancelled: "Cancelled" };
const STATUS_TONE: Record<CoachingSession["status"], string> = { planned: "busy", completed: "ok", cancelled: "muted" };

export default function CoachingPage() {
  const { manage } = useAccess();
  const nav = useNavigate();
  const [planning, setPlanning] = useState<{ agent: string; taskIds: number[] } | null>(null);
  const [status, setStatus] = useState("");
  const sessions = useQuery({ queryKey: ["sessions", status], queryFn: () => api.sessions({ status }) });
  const tasks = useQuery({ queryKey: ["coaching", "open"], queryFn: () => api.coaching({ status: "open" }), enabled: manage });
  const all = sessions.data ?? [];
  const openTasks = tasks.data ?? [];
  const byAgent = useMemo(() => {
    const m = new Map<string, CoachingTask[]>();
    openTasks.filter((t) => !t.session_id).forEach((t) => m.set(t.agent_ref, [...(m.get(t.agent_ref) ?? []), t]));
    return [...m.entries()].sort((a, b) => b[1].length - a[1].length);
  }, [openTasks]);
  const planned = all.filter((s) => s.status === "planned");
  const awaiting = all.filter((s) => s.status === "completed" && !s.agent_ack_at);
  const month = all.filter((s) => s.status === "completed" && s.completed_at && Date.now() - Date.parse(s.completed_at) < 30 * 864e5);

  return (
    <div className="page">
      <PageHeader
        title={manage ? "Coaching" : "My coaching"}
        description={manage
          ? "Turn missed scorecard criteria into one-to-one sessions: pick the tasks, attach the calls to listen to together, and get the agent's sign-off afterwards."
          : "Sessions your manager has planned with you. Sign off once you've gone through one."}
        actions={manage && <button onClick={() => setPlanning({ agent: "", taskIds: [] })}><Plus size={15} /> Plan session</button>}
      />
      <ErrorText error={sessions.error || tasks.error} />
      {manage && (
        <div className="stat-grid">
          <Stat label="Planned sessions" value={sessions.data ? String(planned.length) : "–"} hint={planned[0]?.scheduled_for ? `next ${dateTime(planned[planned.length - 1].scheduled_for)}` : "none scheduled"} />
          <Stat label="Completed, 30 days" value={sessions.data ? String(month.length) : "–"} />
          <Stat label="Awaiting agent sign-off" value={sessions.data ? String(awaiting.length) : "–"} tone={awaiting.length ? "warn" : undefined} />
          <Stat label="Open coaching tasks" value={tasks.data ? String(openTasks.length) : "–"} hint={byAgent.length ? `across ${byAgent.length} agents` : undefined} />
        </div>
      )}

      {planning && <PlanForm initialAgent={planning.agent} initialTasks={planning.taskIds} onClose={() => setPlanning(null)} onCreated={(id) => nav(`/coaching/${id}`)} />}

      <section className="card table-card">
        <div className="toolbar">
          <h2 className="toolbar-title">Sessions</h2>
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status" className="ml-auto">
            <option value="">All statuses</option><option value="planned">Planned</option><option value="completed">Completed</option><option value="cancelled">Cancelled</option>
          </select>
        </div>
        {all.length === 0 ? (
          <div className="empty-state">
            <GraduationCap size={28} />
            <strong>{sessions.isLoading ? "Loading…" : "No sessions yet"}</strong>
            {!sessions.isLoading && <span>{manage ? "Plan one from an agent's open coaching tasks below, or start from scratch." : "Nothing planned with you yet."}</span>}
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead><tr><th>Session</th>{manage && <th>Agent</th>}<th>When</th><th>Status</th><th className="num">Tasks</th><th className="num">Calls</th><th>Agent sign-off</th><th /></tr></thead>
              <tbody>
                {all.map((s) => (
                  <tr key={s.id} className="row-link" onClick={() => nav(`/coaching/${s.id}`)}>
                    <td><Link to={`/coaching/${s.id}`} onClick={(e) => e.stopPropagation()} className="file">{s.title}</Link>
                      {s.created_by && <div className="muted small">by {s.created_by}</div>}</td>
                    {manage && <td><Link to={`/agents/${encodeURIComponent(s.agent_ref)}`} onClick={(e) => e.stopPropagation()}>{s.agent_ref}</Link></td>}
                    <td className="nowrap">{s.scheduled_for ? dateTime(s.scheduled_for) : <span className="muted">Not set</span>}</td>
                    <td><span className={`badge ${STATUS_TONE[s.status]}`}><span className="badge-dot" />{STATUS_LABEL[s.status]}</span></td>
                    <td className="num">{s.task_count}</td>
                    <td className="num">{s.call_count}</td>
                    <td>{s.agent_ack_at ? <span className="ok-t small nowrap"><CheckCircle2 size={13} /> {dateTime(s.agent_ack_at)}</span>
                      : s.status === "completed" ? <span className="warn-t small">Waiting</span> : <span className="muted small">–</span>}</td>
                    <td><ChevronRight size={16} className="muted" /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {manage && byAgent.length > 0 && (
        <section className="card">
          <div className="card-head compact"><h2>Open coaching tasks</h2><span className="muted small">Assigned from call scorecards, not yet covered in a session</span></div>
          <ul className="task-groups">
            {byAgent.map(([agent, ts]) => (
              <li key={agent}>
                <div className="task-group-head">
                  <Link to={`/agents/${encodeURIComponent(agent)}`} className="agent-name">{agent}</Link>
                  <span className="muted small">{ts.length} open</span>
                  <button className="sm quiet ml-auto" onClick={() => setPlanning({ agent, taskIds: ts.map((t) => t.id) })}><CalendarClock size={14} /> Plan session</button>
                </div>
                <ul className="task-items">
                  {ts.slice(0, 4).map((t) => (
                    <li key={t.id}><strong>{t.criterion_name ?? "General"}</strong>{t.note && <span className="muted"> · {t.note}</span>}
                      {t.call_id && <Link className="small" to={`/calls/${t.call_id}`}> call #{t.call_id}</Link>}</li>
                  ))}
                  {ts.length > 4 && <li className="muted small">+{ts.length - 4} more</li>}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function PlanForm({ initialAgent, initialTasks, onClose, onCreated }: {
  initialAgent: string; initialTasks: number[]; onClose: () => void; onCreated: (id: number) => void;
}) {
  const qc = useQueryClient();
  const names = useQuery({ queryKey: ["agent-names"], queryFn: api.agentNames });
  const [agent, setAgent] = useState(initialAgent);
  const tasks = useQuery({ queryKey: ["coaching", "open", agent], queryFn: () => api.coaching({ agent, status: "open" }), enabled: !!agent });
  const [picked, setPicked] = useState<Set<number>>(new Set(initialTasks));
  const [title, setTitle] = useState(initialAgent ? `Coaching with ${initialAgent}` : "");
  const [when, setWhen] = useState("");
  const [notes, setNotes] = useState("");
  const list = tasks.data ?? [];
  const create = useMutation({
    mutationFn: () => {
      const ids = list.filter((t) => picked.has(t.id));
      return api.createSession({
        agent_ref: agent, title: title.trim() || `Coaching with ${agent}`, notes: notes.trim() || null,
        scheduled_for: when ? new Date(when).toISOString() : null,
        task_ids: ids.map((t) => t.id), call_ids: [...new Set(ids.map((t) => t.call_id).filter((x): x is number => x != null))],
      });
    },
    onSuccess: (s) => { qc.invalidateQueries({ queryKey: ["sessions"] }); qc.invalidateQueries({ queryKey: ["coaching"] }); onCreated(s.id); },
  });
  return (
    <section className="card editor-card">
      <div className="card-head compact"><h2>Plan a coaching session</h2></div>
      <form className="card-pad stack" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
        <div className="grid3">
          <label>Agent
            <select value={agent} required onChange={(e) => { setAgent(e.target.value); setPicked(new Set()); if (!title || title.startsWith("Coaching with")) setTitle(e.target.value ? `Coaching with ${e.target.value}` : ""); }}>
              <option value="">Choose…</option>
              {(names.data?.agents ?? []).map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <label>Title<input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Handling cancellation requests" /></label>
          <label>When<input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} /></label>
        </div>
        {agent && (
          <fieldset className="plan-tasks">
            <legend>Tasks to cover</legend>
            {list.length === 0 ? <p className="muted small">{tasks.isLoading ? "Loading…" : `${agent} has no open coaching tasks. You can still plan a session and add notes.`}</p> : (
              list.map((t) => (
                <label key={t.id} className="check-row">
                  <input type="checkbox" checked={picked.has(t.id)} onChange={() => setPicked((s) => { const n = new Set(s); if (n.has(t.id)) n.delete(t.id); else n.add(t.id); return n; })} />
                  <span><strong>{t.criterion_name ?? "General"}</strong>{t.note && <span className="muted"> · {t.note}</span>}
                    {t.call_id && <span className="muted small"> · call #{t.call_id}</span>}</span>
                </label>
              ))
            )}
            {list.length > 0 && <span className="hint">The calls behind the chosen tasks are attached so you can listen to them together.</span>}
          </fieldset>
        )}
        <label><span>Agenda <span className="muted">(optional)</span></span><textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="What you want to go through" /></label>
        <ErrorText error={create.error} />
        <div className="form-actions">
          <button type="submit" disabled={!agent || create.isPending}>Create session</button>
          <button type="button" className="quiet" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </section>
  );
}

export function CoachingSessionPage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const { manage, agent } = useAccess();
  const q = useQuery({ queryKey: ["sessions", "one", id], queryFn: () => api.session(id) });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["sessions"] }); qc.invalidateQueries({ queryKey: ["coaching"] }); qc.invalidateQueries({ queryKey: ["nav-counts"] }); };
  const update = useMutation({ mutationFn: (b: Parameters<typeof api.updateSession>[1]) => api.updateSession(id, b), onSuccess: refresh });
  const [notes, setNotes] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const ack = useMutation({ mutationFn: () => api.ackSession(id, comment.trim() || null), onSuccess: refresh });
  if (q.isLoading) return <div className="page"><div className="skeleton skeleton-h64" /><div className="skeleton skeleton-h240" /></div>;
  if (q.error || !q.data) return <div className="page"><ErrorText error={q.error ?? "Not found"} /></div>;
  const s = q.data;

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/coaching">{manage ? "Coaching" : "My coaching"}</Link><ChevronRight size={14} aria-hidden /><span>{s.title}</span></nav>
      <PageHeader
        title={<span className="title-row">{s.title}<span className={`badge ${STATUS_TONE[s.status]}`}><span className="badge-dot" />{STATUS_LABEL[s.status]}</span></span>}
        description={<>With <Link to={`/agents/${encodeURIComponent(s.agent_ref)}`}>{s.agent_ref}</Link>
          {s.scheduled_for && <> · {dateTime(s.scheduled_for)}</>}{s.created_by && <> · planned by {s.created_by}</>}</>}
        actions={manage && s.status === "planned" && <>
          <button className="quiet" onClick={() => update.mutate({ status: "cancelled" })} disabled={update.isPending}>Cancel session</button>
          <button onClick={() => update.mutate({ status: "completed" })} disabled={update.isPending}><CheckCircle2 size={15} /> Mark as held</button>
        </>}
      />
      <ErrorText error={update.error || ack.error} />

      <div className="session-grid">
        <div className="stack">
          <section className="card">
            <div className="card-head compact"><h2>Tasks covered</h2><span className="muted small">{s.tasks?.length ?? 0}</span></div>
            {(s.tasks ?? []).length === 0 ? <p className="card-pad muted small">No scorecard tasks attached.</p> : (
              <ul className="session-list">
                {s.tasks!.map((t) => (
                  <li key={t.id}>
                    <div className="session-item-head"><strong>{t.criterion_name ?? "General"}</strong>
                      <span className={`badge ${t.status === "done" ? "ok" : t.status === "open" ? "warn" : "muted"}`}>{t.status === "done" ? "Done" : t.status === "open" ? "Open" : "Cancelled"}</span></div>
                    {t.note && <p className="small">{t.note}</p>}
                    {t.call && <Link className="small" to={`/calls/${t.call.id}`}>From call #{t.call.id} · {dateTime(t.call.imported_at)}</Link>}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="card">
            <div className="card-head compact"><h2>Calls to listen to</h2><span className="muted small">{s.calls?.length ?? 0}</span></div>
            {(s.calls ?? []).length === 0 ? <p className="card-pad muted small">No calls attached.</p> : (
              <ul className="session-list">
                {s.calls!.map((c) => c.call && (
                  <li key={c.id}>
                    <div className="session-item-head"><Link to={`/calls/${c.call.id}${c.start != null ? `?t=${c.start}` : ""}`} className="file">{c.call.original_filename}</Link>
                      <span className="muted small">{dateTime(c.call.imported_at)} · {clock(c.call.duration_s)}</span></div>
                    {c.call.summary && <p className="small muted" dir="auto" lang={scriptLang(c.call.summary)}>{c.call.summary}</p>}
                    {c.note && <p className="small">{c.note}</p>}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>

        <div className="stack">
          <section className="card">
            <div className="card-head compact"><h2>Agenda and notes</h2></div>
            <div className="card-pad">
              {manage && notes !== null ? (
                <form className="stack" onSubmit={(e) => { e.preventDefault(); update.mutate({ notes }, { onSuccess: () => setNotes(null) }); }}>
                  <textarea rows={6} value={notes} onChange={(e) => setNotes(e.target.value)} autoFocus />
                  <div className="row"><button type="submit" disabled={update.isPending}>Save notes</button><button type="button" className="quiet" onClick={() => setNotes(null)}>Cancel</button></div>
                </form>
              ) : (
                <>
                  {s.notes ? <p className="prewrap">{s.notes}</p> : <p className="muted small">No notes yet.</p>}
                  {manage && <button className="link small" onClick={() => setNotes(s.notes ?? "")}>{s.notes ? "Edit notes" : "Add notes"}</button>}
                </>
              )}
            </div>
          </section>
          <section className="card">
            <div className="card-head compact"><h2>Agent sign-off</h2></div>
            <div className="card-pad">
              {s.agent_ack_at ? (
                <div className="ack-line"><CheckCircle2 size={15} className="ok-t" /><span><strong>{s.agent_ref}</strong> signed off {dateTime(s.agent_ack_at)}
                  {s.agent_comment && <><br /><span className="muted">“{s.agent_comment}”</span></>}</span></div>
              ) : agent ? (
                <form className="stack" onSubmit={(e) => { e.preventDefault(); ack.mutate(); }}>
                  <p className="small">Confirm you've been through this session with your manager.</p>
                  <input placeholder="Optional comment" value={comment} onChange={(e) => setComment(e.target.value)} />
                  <div className="row"><button type="submit" disabled={ack.isPending}><CheckCircle2 size={15} /> Sign off</button></div>
                </form>
              ) : (
                <p className="muted small">{s.status === "completed" ? `Waiting for ${s.agent_ref} to sign off.` : `${s.agent_ref} signs off after the session is held.`}</p>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
