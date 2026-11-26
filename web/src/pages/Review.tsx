import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ShieldAlert, X } from "lucide-react";
import { api, type Flag } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { clock, dateTime } from "../format";

const WINDOWS = [
  { key: "this_month", label: "This month" },
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];

export default function ReviewPage() {
  const [window, setWindow] = useState("last_90");
  const q = useQuery({ queryKey: ["review", window], queryFn: () => api.review(window) });
  const d = q.data;
  const high = d?.items.filter((i) => i.severity === "high").length ?? 0;

  return (
    <div className="page">
      <PageHeader
        title="Review"
        description="Calls worth a manager's attention: risk flags from code rules, and voices nobody has identified yet. Flags are prompts to look, not findings."
        actions={
          <select className="window-select" value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
            {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
          </select>
        }
      />
      <ErrorText error={q.error} />
      <div className="stat-grid">
        <Stat label="To review" value={d ? String(d.total) : "–"} hint={d ? d.window.label.toLowerCase() : ""} />
        <Stat label="High severity" value={d ? String(high) : "–"} tone={high ? "bad" : undefined}
          hint={high ? "cancellation, supervisor request, disclosure" : "nothing urgent"} />
      </div>
      {d && d.items.length === 0 ? (
        <div className="card empty-state">
          <ShieldAlert size={28} />
          <strong>Nothing waiting</strong>
          <span>No open flags or unidentified voices in this period.</span>
        </div>
      ) : (
        <section className="card table-card">
          <div className="table-wrap">
            <table className="data-table">
              <thead><tr><th>Severity</th><th>Call</th><th>Why</th><th>Flags</th></tr></thead>
              <tbody>
                {d?.items.map((item) => (
                  <tr key={item.id}>
                    <td><SeverityBadge value={item.severity} /></td>
                    <td>
                      <Link to={`/calls/${item.id}`} className="file">{item.filename}</Link>
                      <div className="sub muted small">
                        #{item.id} · {clock(item.duration_s)} · {dateTime(item.imported_at)}
                        {item.agent_ref ? ` · ${item.agent_ref}` : " · no agent"}
                      </div>
                    </td>
                    <td className="small">{item.reasons.join(" · ")}</td>
                    <td><FlagList flags={item.flags} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <p className="muted small">Rules run on the stored transcript. Change the phrases, talk-time limit and required disclosures in Settings → Policies.</p>
    </div>
  );
}

function SeverityBadge({ value }: { value: string | null }) {
  if (!value) return <span className="badge muted">note</span>;
  const tone = value === "high" ? "bad" : value === "medium" ? "warn" : "muted";
  return <span className={`badge ${tone}`}><span className="badge-dot" />{value}</span>;
}

function FlagList({ flags }: { flags: Flag[] }) {
  return (
    <div className="flag-list">
      {flags.map((f) => <FlagRow key={f.id} flag={f} />)}
    </div>
  );
}

function FlagRow({ flag }: { flag: Flag }) {
  const qc = useQueryClient();
  const review = useMutation({
    mutationFn: (status: "confirmed" | "dismissed") => api.reviewFlag(flag.id, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["review"] }),
  });
  return (
    <div className={`flag ${flag.severity}`}>
      <div>
        <strong>{flag.label ?? flag.type}</strong>
        <span className="muted small"> · {flag.explanation}</span>
      </div>
      {flag.status === "open" ? (
        <div className="flag-actions">
          <button className="icon-btn" title="Confirm" onClick={() => review.mutate("confirmed")}><Check size={14} /></button>
          <button className="icon-btn" title="Dismiss" onClick={() => review.mutate("dismissed")}><X size={14} /></button>
        </div>
      ) : <span className="badge muted">{flag.status}</span>}
    </div>
  );
}
