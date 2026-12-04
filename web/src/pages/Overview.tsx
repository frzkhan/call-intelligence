import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ShieldAlert } from "lucide-react";
import { api, type TrendPoint } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { clock, dateTime, scoreTone } from "../format";

const WINDOWS = [
  { key: "this_month", label: "This month" },
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];

const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v)}%`);

export default function OverviewPage() {
  const [window, setWindow] = useState("last_90");
  const q = useQuery({ queryKey: ["overview", window], queryFn: () => api.overview(window) });
  const d = q.data;

  return (
    <div className="page">
      <PageHeader
        title="Overview"
        description="How the team is doing this period and what needs a manager's attention."
        actions={
          <select className="window-select" value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
            {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
          </select>
        }
      />
      <ErrorText error={q.error} />
      {!d ? <div className="skeleton skeleton-h240" /> : (
        <>
          <div className="stat-grid">
            <Stat label="Calls" value={String(d.totals.calls)}
              hint={d.totals.duration_s ? `${Math.round(d.totals.duration_s / 3600)}h of conversation` : d.window.label.toLowerCase()} />
            <Stat label="Average QA" value={pct(d.totals.avg_pct)} tone={scoreTone(d.totals.avg_pct)}
              hint={d.totals.scorecard ? `${d.totals.scorecard.name} · ${d.totals.scored} scored` : "no calls scored"} />
            <Link to="/review" className="stat stat-link">
              <span className="stat-label">To review</span>
              <span className={`stat-value ${d.totals.to_review ? "warn" : ""}`}>{d.totals.to_review}</span>
              <span className="stat-hint">{d.totals.high_flags ? `${d.totals.high_flags} with a high flag` : "flags and unidentified voices"}</span>
            </Link>
            <Stat label="Average call" value={clock(d.totals.avg_duration_s)} hint={`${d.totals.analysed} analysed`} />
            <Stat label="Resolved" value={pct(d.totals.resolved_pct)}
              hint={d.totals.resolved_pct == null ? "no AI summaries yet" : "of analysed calls"} />
          </div>

          <section className="card overview-trend">
            <div className="card-head compact">
              <h2>Score over time{d.totals.scorecard ? ` · ${d.totals.scorecard.name}` : ""}</h2>
              <span className="muted small">weekly average</span>
            </div>
            <MiniTrend points={d.trend} />
          </section>

          <div className="overview-columns">
            <section className="card">
              <div className="card-head compact"><h2>What calls are about</h2><span className="muted small">{d.totals.analysed} analysed</span></div>
              {d.categories.length === 0 ? <p className="empty">No analysed calls in this period.</p> : (
                <ul className="cat-list">
                  {d.categories.map((c) => (
                    <li key={c.key}>
                      <span className="cat-name">{c.key.replace(/_/g, " ")}</span>
                      <span className="cat-track"><span style={{ width: `${100 * c.calls / d.categories[0].calls}%` }} /></span>
                      <span className="cat-count">{c.calls}</span>
                    </li>
                  ))}
                </ul>
              )}
              {Object.keys(d.sentiments).length > 0 && (
                <p className="muted small sentiment-line">
                  Customer tone: {Object.entries(d.sentiments).filter(([k]) => k !== "unknown")
                    .map(([k, n]) => `${k} ${n}`).join(" · ") || "not known"}
                </p>
              )}
            </section>

            <section className="card table-card">
              <div className="card-head compact"><h2>Teams</h2></div>
              {d.teams.length === 0 ? <p className="empty">No teams set on calls in this period.</p> : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead><tr><th>Team</th><th className="num">Agents</th><th className="num">Calls</th><th className="num">Average QA</th></tr></thead>
                    <tbody>
                      {d.teams.map((t) => (
                        <tr key={t.team}>
                          <td>{t.team}</td>
                          <td className="num">{t.agents}</td>
                          <td className="num">{t.calls}</td>
                          <td className="num"><span className={`score small-score ${scoreTone(t.avg_pct)}`}>{pct(t.avg_pct)}</span>{t.scorecard && <div className="muted small">{t.scorecard}</div>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>

          <section className="card table-card">
            <div className="card-head compact"><h2>Recent calls</h2><Link to="/" className="link small">All calls</Link></div>
            {d.recent.length === 0 ? <p className="empty">No calls in this period.</p> : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead><tr><th>Call</th><th>Agent</th><th>About</th><th className="num">Score</th><th>Flags</th><th>Review</th></tr></thead>
                  <tbody>
                    {d.recent.map((c) => (
                      <tr key={c.id}>
                        <td>
                          <Link to={`/calls/${c.id}`} className="file">{c.filename}</Link>
                          <div className="muted small">#{c.id} · {dateTime(c.imported_at)}</div>
                        </td>
                        <td className="small">{c.agent_ref ?? <span className="muted">–</span>}{c.team_ref && <div className="muted small">{c.team_ref}</div>}</td>
                        <td className="small">
                          {c.category ?? <span className="muted">–</span>}
                          {c.sentiment === "frustrated" && <div><span className="badge warn"><AlertTriangle size={11} /> frustrated</span></div>}
                        </td>
                        <td className={`num ${scoreTone(c.pct)}`}>{pct(c.pct)}</td>
                        <td>{c.flags ? <span className="badge warn"><ShieldAlert size={11} /> {c.flags}</span> : <span className="muted small">–</span>}</td>
                        <td>{c.needs_review ? <span className="badge warn">review</span> : <span className="muted small">ok</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

/** A small weekly line, 0–100%. */
function MiniTrend({ points }: { points: TrendPoint[] }) {
  const pts = points.filter((p) => p.avg_pct != null);
  if (pts.length < 2) {
    return <p className="empty">{pts.length === 1 ? `One week so far: ${pct(pts[0].avg_pct)} with ${pts[0].calls} calls.` : "A trend needs scored calls in at least two weeks."}</p>;
  }
  const W = 720, H = 120, P = 10;
  const x = (i: number) => P + (i * (W - 2 * P)) / (pts.length - 1);
  const y = (v: number) => P + ((100 - v) * (H - 2 * P)) / 100;
  const path = pts.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.avg_pct as number)}`).join(" ");
  const fmt = (w: string) => new Date(w).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return (
    <div className="mini-trend">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Weekly average score">
        <g className="grid">{[0, 50, 100].map((v) => <line key={v} x1={P} x2={W - P} y1={y(v)} y2={y(v)} />)}</g>
        <path className="line-agent" d={path} />
        {pts.map((p, i) => <circle key={p.week} className="dot-agent" cx={x(i)} cy={y(p.avg_pct as number)} r={3} />)}
      </svg>
      <div className="mini-trend-labels">
        <span>{fmt(pts[0].week)} · {pct(pts[0].avg_pct)}</span>
        <span>{fmt(pts[pts.length - 1].week)} · {pct(pts[pts.length - 1].avg_pct)}</span>
      </div>
    </div>
  );
}
