import { Fragment, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, ChevronDown, Lightbulb, RefreshCw, Sparkles, Trash2 } from "lucide-react";
import { api, type InsightExample, type InsightOptions, type InsightResult, type InsightRow, type InsightRun, type InsightTheme } from "../api";
import { ErrorText, PageHeader } from "../components";
import { clock, dateTime, QA_LABEL, qaTone } from "../format";

const SMALL_SAMPLE = 5;

export default function InsightsPage() {
  const { runId } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const opts = useQuery({ queryKey: ["insight-options"], queryFn: api.insightOptions, refetchInterval: 8000 });
  const history = useQuery({
    queryKey: ["insights"], queryFn: api.insights,
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "queued" || r.status === "running") ? 2000 : false),
  });
  const [question, setQuestion] = useState("");
  const [window, setWindow] = useState("last_90");
  const [agent, setAgent] = useState("");
  const [team, setTeam] = useState("");
  const [direction, setDirection] = useState("");
  const names = useQuery({ queryKey: ["agent-names"], queryFn: api.agentNames });
  const filters = { agent: agent || null, team: team || null, direction: direction || null };
  const ask = useMutation({
    mutationFn: (b: { question: string; window: string; topic?: string | null; criterion_key?: string | null; agent?: string | null; team?: string | null; direction?: string | null }) => api.ask(b),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["insights"] }); setQuestion(""); nav(`/insights/${r.id}`); },
  });
  const refresh = useMutation({ mutationFn: api.refreshAnalyses, onSuccess: () => qc.invalidateQueries({ queryKey: ["insight-options"] }) });
  const selected = runId ? Number(runId) : history.data?.[0]?.id;
  const a = opts.data?.analysis;

  return (
    <div className="page insights">
      <PageHeader title="Insights" description="Ask about patterns across your calls. Counts come straight from the database; the AI only groups findings into themes and names them." />

      <section className="card ask-card">
        <form className="ask-form" onSubmit={(e) => { e.preventDefault(); if (question.trim()) ask.mutate({ question, window, ...filters }); }}>
          <div className="ask-row">
            <Sparkles size={18} className="ask-icon" aria-hidden />
            <input value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask a question, e.g. Why are customers cancelling?" aria-label="Question" maxLength={500} />
            <select value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
              {opts.data?.windows.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
            </select>
            <button type="submit" disabled={!question.trim() || ask.isPending}>Ask</button>
          </div>
          <div className="ask-filters">
            <select value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Filter by agent">
              <option value="">All agents</option>
              {names.data?.agents.map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
            <select value={team} onChange={(e) => setTeam(e.target.value)} aria-label="Filter by team">
              <option value="">All teams</option>
              {names.data?.teams.map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
            <select value={direction} onChange={(e) => setDirection(e.target.value)} aria-label="Filter by call direction">
              <option value="">Any direction</option><option value="inbound">Inbound</option><option value="outbound">Outbound</option>
            </select>
            <span className="muted small">Optional: narrow the calls before anything is counted.</span>
          </div>
          <div className="chips" aria-label="Suggested questions">
            {opts.data?.presets.map((p) => (
              <button type="button" key={p.question} className="chip" onClick={() => ask.mutate({ question: p.question, window: p.window, ...filters })} disabled={ask.isPending}>
                {p.question}
              </button>
            ))}
          </div>
        </form>
        <ErrorText error={ask.error} />
      </section>

      {a && (a.outdated > 0 || a.not_analysed > 0) && (
        <div className="banner info-banner">
          <span>
            {a.outdated > 0 && `${a.outdated} of ${a.transcribed} calls were analysed before the current fields (sentiment, call category, next steps) were tracked`}
            {a.outdated > 0 && a.not_analysed > 0 && "; "}
            {a.not_analysed > 0 && `${a.not_analysed} calls have no analysis yet`}. Those calls are left out of answers that need these details.
          </span>
          <button className="quiet sm" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
            <RefreshCw size={13} className={refresh.isPending ? "spin" : ""} /> {refresh.isSuccess ? "Updating…" : "Update analyses"}
          </button>
        </div>
      )}

      <div className="insights-grid">
        <aside className="card history-list" aria-label="Previous questions">
          <div className="card-head compact"><h2>Recent questions</h2></div>
          {history.data?.length === 0 && <p className="muted small history-empty">Questions you ask appear here.</p>}
          <ul>
            {history.data?.map((r) => (
              <li key={r.id}>
                <Link to={`/insights/${r.id}`} className={r.id === selected ? "active" : ""}>
                  <span className="hq">{r.question}</span>
                  <span className="hm">
                    {r.status === "completed" ? dateTime(r.created_at) : r.status === "failed" ? <span className="error-text">Failed</span> : <><span className="spinner" /> {r.stage ?? "Waiting"}…</>}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </aside>
        <div className="insight-main">
          {selected ? <RunView id={selected} opts={opts.data} onRerun={(b) => ask.mutate(b)} /> : (
            <div className="card empty-state"><Lightbulb size={28} /><strong>Ask your first question</strong><span>Pick a suggestion above or type your own. Answers link to the calls they come from.</span></div>
          )}
        </div>
      </div>
    </div>
  );
}

const STAGE_TEXT: Record<string, string> = { planning: "Working out which data answers this", grouping: "Grouping findings from calls into themes", writing: "Writing the summary" };

function RunView({ id, opts, onRerun }: { id: number; opts?: InsightOptions; onRerun: (b: { question: string; window: string; topic?: string | null; criterion_key?: string | null }) => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const run = useQuery({
    queryKey: ["insight", id], queryFn: () => api.insight(id),
    refetchInterval: (q) => (q.state.data && (q.state.data.status === "queued" || q.state.data.status === "running") ? 1500 : false),
  });
  const del = useMutation({ mutationFn: () => api.deleteInsight(id), onSuccess: () => { qc.invalidateQueries({ queryKey: ["insights"] }); nav("/insights"); } });
  const r = run.data;
  if (!r) return <div className="skeleton skeleton-h280" />;
  const res = r.result;
  const busy = r.status === "queued" || r.status === "running";

  return (
    <section className="card insight-card">
      <div className="card-head">
        <div>
          <h2 className="insight-q">{r.question}</h2>
          <p>
            {res?.topic_label ?? (r.topic === "unsupported" ? "Not in stored data" : opts?.topics.find((t) => t.key === r.topic)?.label) ?? "Choosing data…"}
            {res?.window && ` · ${res.window.label} (by import date)`}
            {res?.criterion && ` · ${res.criterion.name}`}
            {r.model && res?.kind === "themes" && <span title={`Model: ${r.model}`}> · grouped by the AI</span>}
          </p>
        </div>
        <div className="row">
          {!busy && <Refine run={r} opts={opts} onRerun={onRerun} />}
          <button className="quiet danger icon-only" title="Delete" aria-label="Delete this question" onClick={() => del.mutate()} disabled={busy}><Trash2 size={14} /></button>
        </div>
      </div>
      <div className="card-body">
        {busy && <p className="muted progress-line"><span className="spinner" /> {STAGE_TEXT[r.stage ?? ""] ?? "Waiting to start"}… this usually takes about a minute.</p>}
        {r.status === "failed" && <div className="banner error">Couldn't answer: {r.error}</div>}
        {!!r.unchecked_names?.length && (
          <div className="banner">
            This answer was saved before the app checked questions for names like “{r.unchecked_names.join(", ")}”. It covers
            every call in the period, not only those about {r.unchecked_names.length === 1 ? "it" : "them"}.{" "}
            <button className="link" onClick={() => onRerun({ question: r.question, window: r.params.window ?? "last_90" })}>Ask again</button>
          </div>
        )}
        {res && <Result res={res} />}
      </div>
    </section>
  );
}

function Refine({ run, opts, onRerun }: { run: InsightRun; opts?: InsightOptions; onRerun: (b: { question: string; window: string; topic?: string | null; criterion_key?: string | null; agent?: string | null; team?: string | null; direction?: string | null }) => void }) {
  const [open, setOpen] = useState(false);
  const [topic, setTopic] = useState(run.topic && run.topic !== "unsupported" ? run.topic : "complaints");
  const [window, setWindow] = useState(run.params.window ?? "last_90");
  const [crit, setCrit] = useState(run.params.criterion_key ?? opts?.criteria[0]?.key ?? "");
  const scope = [run.params.agent, run.params.team, run.params.direction].filter(Boolean).join(" · ");
  if (!open) return <button className="quiet sm" onClick={() => setOpen(true)}>Adjust <ChevronDown size={13} /></button>;
  return (
    <div className="refine">
      <select value={topic} onChange={(e) => setTopic(e.target.value)} aria-label="Answer from">
        {opts?.topics.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
      </select>
      {topic === "agent_criterion" && (
        <select value={crit} onChange={(e) => setCrit(e.target.value)} aria-label="QA criterion">
          {opts?.criteria.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
        </select>
      )}
      <select value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
        {opts?.windows.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
      </select>
      {scope && <span className="muted small">Scope: {scope}</span>}
      <button className="sm" onClick={() => onRerun({
        question: run.question, window, topic,
        criterion_key: topic === "agent_criterion" ? crit : null,
        agent: run.params.agent ?? null, team: run.params.team ?? null, direction: run.params.direction ?? null,
      })}>Run again</button>
      <button className="quiet sm" onClick={() => setOpen(false)}>Cancel</button>
    </div>
  );
}

function Result({ res }: { res: InsightResult }) {
  const cov = res.coverage ?? {};
  return (
    <div className="result">
      {res.warning && <div className="banner">{res.warning}</div>}
      <p className="headline">{res.headline}</p>
      {res.narrative && <p className="narrative">{res.kind !== "unsupported" && <span className="tag ai">AI summary</span>} {res.narrative}</p>}
      {res.kind === "themes" && res.themes && res.themes.length > 0 && (
        <ol className="themes">{res.themes.map((t, i) => <Theme key={t.name} t={t} rank={i + 1} max={res.themes![0].calls} />)}</ol>
      )}
      {(res.kind === "agents" || res.kind === "criteria") && res.rows && res.rows.length > 0 && <RowsTable res={res} />}
      {res.kind !== "unsupported" && (
        <p className="coverage">
          {res.kind === "themes"
            ? <>Based on {cov.covered} analysed call{cov.covered === 1 ? "" : "s"} out of {cov.calls_in_window} imported in this period{cov.outdated ? `; ${cov.outdated} analysed before this was tracked` : ""}{cov.not_analysed ? `; ${cov.not_analysed} not analysed` : ""}. Each call counts once per theme.</>
            : <>Based on {cov.evaluations} scored result{cov.evaluations === 1 ? "" : "s"} from {cov.calls_in_window} calls imported in this period. Reviewer overrides are applied.</>}
        </p>
      )}
    </div>
  );
}

function Theme({ t, rank, max }: { t: InsightTheme; rank: number; max: number }) {
  const [open, setOpen] = useState(rank === 1);
  return (
    <li className={`theme ${t.name === "Other" ? "other" : ""}`}>
      <button className="theme-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="theme-rank">{rank}</span>
        <span className="theme-title">
          <strong>{t.name}</strong>
          {t.description && <span className="muted small">{t.description}</span>}
        </span>
        <span className="theme-stat">
          <span className="theme-bar" aria-hidden><span style={{ width: `${(100 * t.calls) / Math.max(1, max)}%` }} /></span>
          <span className="num"><strong>{t.calls}</strong> call{t.calls === 1 ? "" : "s"}{t.pct_of_covered != null && <span className="muted"> · {Math.round(t.pct_of_covered)}%</span>}</span>
        </span>
        <ChevronDown size={16} className="chev" aria-hidden />
      </button>
      {open && <Examples items={t.examples} />}
    </li>
  );
}

function Examples({ items }: { items: InsightExample[] }) {
  return (
    <ul className="examples">
      {items.map((e, i) => (
        <li key={i}>
          <Link to={`/calls/${e.call_id}${e.start != null ? `?t=${e.start}` : ""}`} className="ex-link" title="Open the call at this moment">
            <span className="ex-text">{e.text ?? "–"}</span>
            <span className="ex-meta">
              {e.status && <span className={`badge ${qaTone(e.status)}`}>{QA_LABEL[e.status]}</span>}
              <span>{e.filename}</span>
              <span className="muted">{dateTime(e.imported_at)}{e.agent_ref ? ` · ${e.agent_ref}` : ""}</span>
              {e.start != null && <span className="ev">{clock(e.start)}</span>}
              <ArrowUpRight size={14} className="muted" />
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function RowsTable({ res }: { res: InsightResult }) {
  const [open, setOpen] = useState<number | null>(null);
  const agents = res.kind === "agents";
  return (
    <div className="table-wrap rows-table">
      <table className="data-table">
        <thead>
          <tr>
            <th>{agents ? "Agent" : "Criterion"}</th>
            <th className="num">Judged</th>
            <th>Pass · Partial · Fail</th>
            <th>Fail or partial</th>
            <th className="num">Not applicable / uncertain</th>
          </tr>
        </thead>
        <tbody>
          {res.rows!.map((r: InsightRow, i) => (
            <Fragment key={i}>
              <tr className="clickable" onClick={() => setOpen(open === i ? null : i)}>
                <td>
                  <strong>{agents ? (r.agent ?? <span className="muted">No agent recorded</span>) : r.name}</strong>
                  {r.judged < SMALL_SAMPLE && r.judged > 0 && <span className="tag warn" title="Too few calls to compare fairly">small sample</span>}
                </td>
                <td className="num">{r.judged}</td>
                <td className="nowrap"><span className="ok-t">{r.counts.pass}</span> · <span className="warn-t">{r.counts.partial}</span> · <span className="bad-t">{r.counts.fail}</span></td>
                <td>
                  {r.fail_or_partial_pct == null ? <span className="muted">–</span> : (
                    <span className="rate"><span className="theme-bar" aria-hidden><span className="bad" style={{ width: `${r.fail_or_partial_pct}%` }} /></span>{Math.round(r.fail_or_partial_pct)}%</span>
                  )}
                </td>
                <td className="num muted">{r.counts.not_applicable + r.counts.uncertain}</td>
              </tr>
              {open === i && (
                <tr className="expand"><td colSpan={5}>{r.calls.length ? <Examples items={r.calls} /> : <span className="muted small">No failing calls.</span>}</td></tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}
