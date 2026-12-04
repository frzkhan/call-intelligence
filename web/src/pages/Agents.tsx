import { type MouseEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Users } from "lucide-react";
import { api, type AgentCriterion, type AgentScorecard, type AgentsOverview, type TrendPoint } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { useAccess } from "../auth";
import { clock, dateTime, RESOLUTION_LABEL, resolutionTone, scoreTone } from "../format";

const WINDOWS = [
  { key: "this_month", label: "This month" },
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];

function useWindow(): [string, (w: string) => void] {
  const [params, setParams] = useSearchParams();
  const w = params.get("window") ?? "last_90";
  return [w, (next) => setParams((p) => { p.set("window", next); return p; }, { replace: true })];
}

function WindowSelect({ value, onChange }: { value: string; onChange: (w: string) => void }) {
  return (
    <select className="window-select" value={value} onChange={(e) => onChange(e.target.value)} aria-label="Time period">
      {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
    </select>
  );
}

function hours(s: number) {
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m`;
}

const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v)}%`);

/** A score as a bar, with the comparison (team or everyone) as a thin marker on the same scale. */
function ScoreBar({ value, reference, refLabel }: { value: number | null | undefined; reference?: number | null; refLabel: string }) {
  if (value == null) return <span className="muted">–</span>;
  const tip = `${pct(value)}${reference != null ? ` · ${refLabel} ${pct(reference)}` : ""}`;
  return (
    <div className="scorebar" title={tip} aria-label={tip}>
      <span className="track">
        <span className="fill" style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
        {reference != null && <span className="ref" style={{ left: `calc(${Math.max(0, Math.min(100, reference))}% - 1px)` }} />}
      </span>
      <span className={`val ${scoreTone(value)}-t`}>{pct(value)}</span>
    </div>
  );
}

// --- Overview ---------------------------------------------------------------------------------------

export default function AgentsPage() {
  const [window, setWindow] = useWindow();
  const nav = useNavigate();
  const q = useQuery({ queryKey: ["agents", window], queryFn: () => api.agents(window) });
  const [pick, setPick] = useState<number | null>(null);
  const d = q.data;
  const card = d?.scorecards.find((s) => s.id === pick) ?? d?.scorecards[0];
  const sid = card ? String(card.id) : "";

  return (
    <div className="page">
      <PageHeader
        title="Agents"
        description="How each agent does on your scorecards. Agents take different kinds of calls, so use this to spot coaching needs, not to rank people."
        actions={<WindowSelect value={window} onChange={setWindow} />}
      />
      <ErrorText error={q.error} />
      {!d ? <div className="skeleton skeleton-h240" /> : (
        <>
          {d.no_agent.calls > 0 && (
            <div className="banner">
              {d.no_agent.calls} of {d.total_calls} calls in this period have no agent, so they aren't counted below.{" "}
              <Link to="/">Select them on the Calls page</Link> and choose “Set agent”, or have a watched folder name agents from its subfolders (Settings → Audio sources).
            </div>
          )}
          {d.agents.length === 0 ? (
            <div className="card empty-state">
              <Users size={28} />
              <strong>No agents yet</strong>
              <span>Agent reports appear once calls say who handled them. On the Calls page, tick the calls and choose “Set agent”.</span>
            </div>
          ) : (
            <>
              {d.teams.length > 0 && card && (
                <div className="team-strip">
                  {d.teams.map((t) => {
                    // A team not scored on the chosen scorecard shows the one it is scored on most.
                    const own = t.scores[sid]?.avg_pct != null ? card
                      : [...d.scorecards].filter((s) => t.scores[s.id]?.avg_pct != null).sort((a, b) => t.scores[b.id].calls - t.scores[a.id].calls)[0] ?? card;
                    const v = t.scores[own.id]?.avg_pct;
                    return (
                      <div key={t.team} className="stat">
                        <span className="stat-label">Team {t.team}</span>
                        <span className={`stat-value ${scoreTone(v)}`}>{pct(v)}</span>
                        <span className="stat-hint">{t.agents} {t.agents === 1 ? "agent" : "agents"} · {t.calls} calls · {own.name}</span>
                      </div>
                    );
                  })}
                </div>
              )}
              <section className="card table-card">
                <div className="toolbar">
                  {d.scorecards.length > 1 ? (
                    <label className="inline small">Score on
                      <select value={card?.id ?? ""} onChange={(e) => setPick(Number(e.target.value))} aria-label="Scorecard">
                        {d.scorecards.map((s) => <option key={s.id} value={s.id}>{s.name}{s.auto ? "" : " (manual)"}</option>)}
                      </select>
                    </label>
                  ) : card ? <span className="small">Score on <strong>{card.name}</strong></span> : <span className="muted small">No calls scored in this period</span>}
                  <span className="legend-inline toolbar-count">
                    <span><span className="sw" />Agent</span>
                    <span><span className="sw ref" />Their team (or all agents)</span>
                  </span>
                </div>
                <div className="table-wrap">
                  <table className="data-table agents-table">
                    <thead>
                      <tr>
                        <th>Agent</th><th>Team</th><th className="num">Calls</th><th>Average score</th>
                        <th>Most often missed</th><th className="hide-sm">Last call</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.agents.map((a) => {
                        const mine = a.scores[sid];
                        return (
                          <tr key={a.agent} className="clickable" onClick={() => nav(`/agents/${encodeURIComponent(a.agent)}?window=${window}`)}>
                            <td><span className="agent-name">{a.agent}</span></td>
                            <td>{a.team ?? <span className="muted">–</span>}</td>
                            <td className="num">{a.calls}<div className="muted small">{hours(a.talk_s)}</div></td>
                            <td>
                              <ScoreBar value={mine?.avg_pct} reference={a.team_scores[sid]?.avg_pct} refLabel={a.team ? `Team ${a.team}` : "All agents"} />
                              {mine && <div className="muted small">{mine.calls} scored{mine.calls < d.few_calls && <span className="early" title="Too few calls for a reliable average">early read</span>}</div>}
                            </td>
                            <td>{a.weakest ? <>{a.weakest.name}<div className="muted small">missed in {pct(a.weakest.missed_pct)} of {a.weakest.judged} calls</div></> : <span className="muted small">{mine?.calls ? "Nothing missed" : `Not scored on ${card?.name ?? "this scorecard"}`}</span>}</td>
                            <td className="hide-sm muted small">{dateTime(a.last_call_at)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </section>
              <Coverage d={d} />
            </>
          )}
        </>
      )}
    </div>
  );
}

function Coverage({ d }: { d: AgentsOverview }) {
  return (
    <p className="muted small">
      {d.window.label}, by import date. Scores use each call's latest scoring, including reviewer overrides.
      “Most often missed” counts fails and partial results on {d.scorecards[0]?.name ?? "the main scorecard"}.
    </p>
  );
}

// --- One agent --------------------------------------------------------------------------------------

export function AgentDetailPage() {
  const name = decodeURIComponent(useParams().name ?? "");
  const [window, setWindow] = useWindow();
  const nav = useNavigate();
  const { agent, user } = useAccess();
  const q = useQuery({ queryKey: ["agents", "detail", name, window], queryFn: () => api.agentDetail(name, window) });
  const [pick, setPick] = useState<number | null>(null);
  const d = q.data;
  const card = d?.scorecards.find((s) => s.id === pick) ?? d?.scorecards[0];
  const resolved = d ? Object.values(d.resolution).reduce((a, b) => a + b, 0) : 0;
  // An agent account can only open its own report (the server enforces this too).
  if (agent && user.agent_name && name !== user.agent_name) {
    return <Navigate to={`/agents/${encodeURIComponent(user.agent_name)}?window=${window}`} replace />;
  }

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to={`/agents?window=${window}`}>Agents</Link><ChevronRight size={14} aria-hidden /><span>{name}</span></nav>
      <PageHeader
        title={name}
        description={d ? <span className="agent-head-sub">{d.team ? `Team ${d.team}` : "No team set"} · compared with {d.compare_label.toLowerCase().startsWith("team") ? d.compare_label : "all agents"}</span> : undefined}
        actions={<WindowSelect value={window} onChange={setWindow} />}
      />
      <ErrorText error={q.error} />
      {!d ? (!q.error && <div className="skeleton skeleton-h240" />) : (
        <>
          <div className="stat-grid">
            <Stat label="Calls" value={String(d.calls)} hint={`${hours(d.talk_s)} on calls · avg ${clock(d.avg_call_s)}`} />
            <Stat label="Average score" value={pct(card?.agent?.avg_pct)} tone={scoreTone(card?.agent?.avg_pct)}
              hint={card ? `${card.name} · ${d.compare_label} ${pct(card.peers?.avg_pct)} · ${d.scored_calls} scored` : "no calls scored"} />
            <Stat label="Resolved" value={resolved ? pct((100 * (d.resolution.resolved ?? 0)) / resolved) : "–"}
              hint={resolved ? `${d.resolution.resolved ?? 0} of ${resolved} with an outcome` : "no AI summaries yet"} />
          </div>

          {d.scorecards.length > 1 && (
            <div className="row">
              <label className="inline small">Scorecard
                <select value={card?.id ?? ""} onChange={(e) => setPick(Number(e.target.value))}>
                  {d.scorecards.map((s) => <option key={s.id} value={s.id}>{s.name}{s.auto ? "" : " (manual)"}</option>)}
                </select>
              </label>
            </div>
          )}

          {card && (
            <>
              <section className="card card-pad">
                <div className="section-head">
                  <h2>Score over time · {card.name}</h2>
                  <span className="legend-inline">
                    <span><span className="sw" />{name}</span>
                    <span><span className="sw dash" />{d.compare_label}</span>
                  </span>
                </div>
                <TrendChart agent={card.trend} peers={card.peer_trend} agentName={name} peerName={d.compare_label} />
              </section>
              <CriteriaCard card={card} compare={d.compare_label} few={d.few_calls} />
            </>
          )}

          {d.coaching.length > 0 && (
            <section className="card">
              <div className="card-head compact">
                <h2>Coaching focus</h2>
                <span className="muted small">{d.coaching.length} open</span>
              </div>
              <ul className="coaching-list">
                {d.coaching.map((t) => (
                  <li key={t.id}>
                    <div>
                      <strong>{t.criterion_name ?? "General coaching"}</strong>
                      {t.call_id && <> · <Link to={`/calls/${t.call_id}`}>open the call</Link></>}
                    </div>
                    {t.note && <p className="muted small">{t.note}</p>}
                    <span className="muted small">Added {dateTime(t.created_at)}{t.created_by ? ` by ${t.created_by}` : ""}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {d.flags.length > 0 && (
            <section className="card">
              <div className="card-head compact">
                <h2>Most common flags</h2>
                <span className="muted small">open flags in this period</span>
              </div>
              <ul className="flag-summary">
                {d.flags.map((f) => (
                  <li key={f.type}><span>{f.label}</span><span className="badge warn">{f.count}</span></li>
                ))}
              </ul>
            </section>
          )}

          <section className="card table-card">
            <div className="card-head compact"><h2>Calls</h2><span className="muted small">{d.recent.length} in {d.window.label.toLowerCase()}</span></div>
            <div className="table-wrap">
              <table className="data-table">
                <thead><tr><th>Date</th><th>Reason for call</th><th className="num">Score</th><th className="num">Length</th></tr></thead>
                <tbody>
                  {d.recent.map((c) => (
                    <tr key={c.id} className="clickable" onClick={() => nav(`/calls/${c.id}`)}>
                      <td className="nowrap">{dateTime(c.imported_at)}<div className="muted small">{c.filename}</div></td>
                      <td>
                        {c.intent ?? <span className="muted">–</span>}
                        {c.resolution_status && <div><span className={`badge ${resolutionTone(c.resolution_status)}`}><span className="badge-dot" />{RESOLUTION_LABEL[c.resolution_status]}</span></div>}
                      </td>
                      <td className="num">
                        {c.scores.length ? c.scores.map((s) => (
                          <div key={s.scorecard_id} className="qa-cell"><span className="muted small">{s.name}</span> <span className={`score small-score ${scoreTone(s.pct)}`}>{pct(s.pct)}</span></div>
                        )) : <span className="muted">–</span>}
                      </td>
                      <td className="num muted">{clock(c.duration_s)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}


function CriteriaCard({ card, compare, few }: { card: AgentScorecard; compare: string; few: number }) {
  return (
    <section className="card table-card">
      <div className="card-head compact">
        <h2>By criterion · {card.name}</h2>
        <span className="legend-inline">
          <span><span className="sw" />Passed fully</span>
          <span><span className="sw ref" />{compare}</span>
        </span>
      </div>
      <div className="table-wrap">
        <table className="data-table agents-table">
          <thead><tr><th>Criterion</th><th>Passed fully</th><th className="num">Pass</th><th className="num">Partly</th><th className="num">Fail</th><th className="num hide-sm">Didn't apply</th></tr></thead>
          <tbody>
            {card.criteria.map((r) => (
              <tr key={r.key}>
                <td>{r.name}<CritTag r={r} few={few} /></td>
                <td><ScoreBar value={r.pass_pct} reference={r.peer_pass_pct} refLabel={compare} /></td>
                <td className="num">{r.counts.pass}</td>
                <td className="num">{r.counts.partial}</td>
                <td className="num">{r.counts.fail}</td>
                <td className="num muted hide-sm">{r.counts.not_applicable + r.counts.uncertain}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="note flush">
        Weakest first. “Passed fully” is the share of calls where this criterion applied and was fully met. Partly met counts as not passed.
      </p>
    </section>
  );
}

function CritTag({ r, few }: { r: AgentCriterion; few: number }) {
  // No verdicts from a handful of calls: tags appear once there are enough to be fair to the agent.
  if (r.pass_pct == null || r.judged < few) return null;
  const gap = r.peer_pass_pct == null ? null : r.pass_pct - r.peer_pass_pct;
  if (gap != null && gap <= -10) return <span className="crit-tag coach">coach on this</span>;
  if (r.pass_pct >= 80 && (gap == null || gap >= 0)) return <span className="crit-tag strong">strength</span>;
  return null;
}

// --- Trend chart: weekly average, agent vs comparison. One y-scale (0–100%). -------------------------

function TrendChart(props: { agent: TrendPoint[]; peers: TrendPoint[]; agentName: string; peerName: string }) {
  const pts = props.agent.filter((p) => p.avg_pct != null);
  if (pts.length < 2) {
    return <p className="muted small trend-empty">A trend needs scored calls in at least two different weeks. {pts.length === 1 && `So far: ${pct(pts[0].avg_pct)} in the week of ${new Date(pts[0].week).toLocaleDateString(undefined, { day: "numeric", month: "short" })}.`}</p>;
  }
  return <TrendPlot {...props} />;
}

function TrendPlot({ agent, peers, agentName, peerName }: { agent: TrendPoint[]; peers: TrendPoint[]; agentName: string; peerName: string }) {
  const box = useRef<HTMLDivElement>(null);
  // Drawn at the container's real width so text and dots keep their size on any screen.
  const [W, setW] = useState(720);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const H = 220, L = 40, R = 104, T = 12, B = 26;
  const weeks = useMemo(() => [...new Set([...agent, ...peers].map((p) => p.week))].sort(), [agent, peers]);
  const [hover, setHover] = useState<number | null>(null);
  const x = (i: number) => L + (weeks.length === 1 ? 0 : (i * (W - L - R)) / (weeks.length - 1));
  const y = (v: number) => T + ((100 - v) * (H - T - B)) / 100;
  const series = (s: TrendPoint[]) => s.filter((p) => p.avg_pct != null).map((p) => ({ i: weeks.indexOf(p.week), v: p.avg_pct as number, n: p.calls }));
  const a = series(agent), b = series(peers);
  const path = (s: { i: number; v: number }[]) => s.map((p, k) => `${k ? "L" : "M"}${x(p.i)},${y(p.v)}`).join(" ");
  const fmt = (w: string) => new Date(w).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  const step = Math.max(1, Math.ceil(weeks.length / Math.max(2, Math.floor((W - L - R) / 90))));
  const lastA = a[a.length - 1], lastB = b[b.length - 1];
  // Keep the two end labels apart when the lines finish close together.
  let ya = y(lastA.v), yb = lastB ? y(lastB.v) : 0;
  if (lastB && Math.abs(ya - yb) < 14) { if (ya <= yb) { ya -= 7; yb += 7; } else { ya += 7; yb -= 7; } }
  const at = (s: { i: number; v: number; n: number }[], i: number) => s.find((p) => p.i === i);

  const onMove = (e: MouseEvent) => {
    const r = box.current?.getBoundingClientRect();
    if (!r) return;
    const px = ((e.clientX - r.left) / r.width) * W;
    let best = 0;
    weeks.forEach((_, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; });
    setHover(best);
  };
  const ha = hover != null ? at(a, hover) : undefined, hb = hover != null ? at(b, hover) : undefined;

  return (
    <div className="trend-chart" ref={box} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Weekly average score for ${agentName}, compared with ${peerName}`}>
        <g className="grid">{[0, 25, 50, 75, 100].map((v) => <line key={v} x1={L} x2={W - R} y1={y(v)} y2={y(v)} />)}</g>
        <g className="axis">
          {[0, 50, 100].map((v) => <text key={v} x={L - 8} y={y(v) + 4} textAnchor="end">{v}%</text>)}
          {weeks.map((w, i) => (i % step === 0 || i === weeks.length - 1) && <text key={w} x={x(i)} y={H - 6} textAnchor="middle">{fmt(w)}</text>)}
        </g>
        {hover != null && <line className="cross" x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} />}
        {b.length > 1 && <path className="line-peer" d={path(b)} />}
        <path className="line-agent" d={path(a)} />
        {b.map((p) => <circle key={`b${p.i}`} className="dot-peer" cx={x(p.i)} cy={y(p.v)} r={hover === p.i ? 4.5 : 3} />)}
        {a.map((p) => <circle key={`a${p.i}`} className="dot-agent" cx={x(p.i)} cy={y(p.v)} r={hover === p.i ? 5.5 : 4} />)}
        <text className="label" x={x(lastA.i) + 10} y={ya + 4}>{agentName.length > 12 ? "Agent" : agentName}</text>
        {lastB && <text className="label label-peer" x={x(lastB.i) + 10} y={yb + 4}>{peerName.length > 12 ? "Team" : peerName}</text>}
      </svg>
      {hover != null && (ha || hb) && (
        <div className="chart-tip" style={{ left: `${(x(hover) / W) * 100}%`, top: `${(y(Math.max(ha?.v ?? 0, hb?.v ?? 0)) / H) * 100}%` }}>
          <div className="muted">Week of {fmt(weeks[hover])}</div>
          {ha && <div><span>{agentName}</span><strong>{pct(ha.v)} · {ha.n} {ha.n === 1 ? "call" : "calls"}</strong></div>}
          {hb && <div><span>{peerName}</span><strong>{pct(hb.v)}</strong></div>}
        </div>
      )}
    </div>
  );
}

