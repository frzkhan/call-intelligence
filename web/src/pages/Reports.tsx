import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Gauge } from "lucide-react";
import { api } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";

const WINDOWS = [
  { key: "this_month", label: "This month" },
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];

const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v)}%`);
const tone = (v: number | null | undefined) => (v == null ? "muted" : v >= 80 ? "ok" : v >= 60 ? "warn" : "bad");

export default function ReportsPage() {
  const [window, setWindow] = useState("last_90");
  const reports = useQuery({ queryKey: ["reports", window], queryFn: () => api.reports(window) });
  const cal = useQuery({ queryKey: ["calibration", window], queryFn: () => api.calibration(window) });
  const m = reports.data?.criteria;
  const intents = reports.data?.intents;

  return (
    <div className="page">
      <PageHeader
        title="Reports"
        description="Where the misses cluster: each criterion by agent, outcomes by reason for calling, and how far reviewers agree with the AI."
        actions={
          <select className="window-select" value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
            {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
          </select>
        }
      />
      <ErrorText error={reports.error || cal.error} />

      <div className="stat-grid">
        <Stat label="Agents with scored calls" value={m ? String(m.agents.length) : "–"} hint={m?.window.label} />
        <Stat label="Criteria tracked" value={m ? String(m.criteria.length) : "–"} hint="across the scorecards used" />
        <Stat label="Reviewer agreement with AI" value={cal.data?.ai_agreement_pct != null ? pct(cal.data.ai_agreement_pct) : "–"}
          tone={cal.data?.ai_agreement_pct != null ? tone(cal.data.ai_agreement_pct) : undefined}
          hint={cal.data?.reviews ? `${cal.data.reviews} independent reviews` : "no calibration reviews yet"} />
      </div>

      {m && m.criteria.length === 0 ? (
        <div className="card empty-state"><Gauge size={28} /><strong>No scored calls in this period</strong><span>Scores appear once calls have been evaluated.</span></div>
      ) : (
        <section className="card table-card">
          <div className="card-head compact"><h2>Pass rate by criterion and agent</h2></div>
          <p className="note flush">Share of judged calls where the criterion was fully met. Blank means that agent has no judged calls for it.</p>
          <div className="table-wrap">
            <table className="data-table matrix">
              <thead>
                <tr>
                  <th>Criterion</th>
                  <th className="hide-sm">Scorecard</th>
                  {m?.agents.map((a) => <th key={a} className="num">{a}</th>)}
                </tr>
              </thead>
              <tbody>
                {m?.criteria.map((row) => (
                  <tr key={`${row.scorecard}-${row.key}`}>
                    <td>{row.name}</td>
                    <td className="hide-sm muted small">{row.scorecard}</td>
                    {m.agents.map((a) => {
                      const cell = row.agents[a];
                      return (
                        <td key={a} className="num">
                          {cell?.pass_pct == null ? <span className="muted">–</span>
                            : <span className={`cell ${tone(cell.pass_pct)}`} title={`${cell.judged} judged calls`}>{pct(cell.pass_pct)}</span>}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="card table-card">
        <div className="card-head compact"><h2>Outcomes by reason for calling</h2></div>
        {intents && intents.rows.length === 0 ? <p className="empty">No analysed calls in this period.</p> : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Reason for calling</th><th className="num">Calls</th>
                  {outcomeKeys(intents?.rows ?? []).map((o) => <th key={o} className="num">{o.replace(/_/g, " ")}</th>)}
                </tr>
              </thead>
              <tbody>
                {intents?.rows.map((r) => (
                  <tr key={r.intent}>
                    <td>{r.intent}</td>
                    <td className="num">{r.total}</td>
                    {outcomeKeys(intents.rows).map((o) => <td key={o} className="num">{r.outcomes[o] ?? 0}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card table-card">
        <div className="card-head compact"><h2>Calibration · reviewers against the AI</h2></div>
        <p className="note flush">Each criterion can get an independent reviewer judgment on the call page. This is how often that judgment matches the AI's (after any override).</p>
        {cal.data && cal.data.criteria.length === 0 ? <p className="empty">No independent reviews yet. On a call's quality score, use “Review independently” on a criterion.</p> : (
          <div className="table-wrap">
            <table className="data-table">
              <thead><tr><th>Criterion</th><th className="num">Reviews</th><th className="num">Agree with AI</th></tr></thead>
              <tbody>
                {cal.data?.criteria.map((r) => (
                  <tr key={r.name}>
                    <td>{r.name}</td>
                    <td className="num">{r.reviews}</td>
                    <td className="num"><span className={`cell ${tone(r.ai_agreement_pct)}`}>{pct(r.ai_agreement_pct)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function outcomeKeys(rows: { outcomes: Record<string, number> }[]): string[] {
  const keys = new Set<string>();
  rows.forEach((r) => Object.keys(r.outcomes).forEach((k) => keys.add(k)));
  return [...keys].sort();
}
