import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, MessageSquareWarning, ShieldAlert, X } from "lucide-react";
import { api, type Dispute, type Flag } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { clock, dateTime } from "../format";

const WINDOWS = [
  { key: "this_month", label: "This month" },
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];

export default function ReviewPage() {
  const [tab, setTab] = useState<"flags" | "disputes">("flags");
  const disputes = useQuery({ queryKey: ["disputes", "open"], queryFn: () => api.disputes("open") });
  const nDisputes = disputes.data?.length ?? 0;
  return (
    <div className="page">
      <PageHeader
        title="Review queue"
        description="What needs a manager: risk flags raised by code rules, unidentified voices, and scores agents have disputed."
      />
      <nav className="tabs" role="tablist" aria-label="Review sections">
        <button role="tab" aria-selected={tab === "flags"} className={`tab ${tab === "flags" ? "active" : ""}`} onClick={() => setTab("flags")}>Flagged calls</button>
        <button role="tab" aria-selected={tab === "disputes"} className={`tab ${tab === "disputes" ? "active" : ""}`} onClick={() => setTab("disputes")}>
          Score disputes{nDisputes > 0 && <span className="nav-count">{nDisputes}</span>}
        </button>
      </nav>
      {tab === "flags" ? <FlagsQueue /> : <DisputeQueue items={disputes.data} error={disputes.error} />}
    </div>
  );
}

function DisputeQueue({ items, error }: { items: Dispute[] | undefined; error: unknown }) {
  return (
    <>
      <ErrorText error={error} />
      {items && items.length === 0 ? (
        <div className="card empty-state">
          <MessageSquareWarning size={28} />
          <strong>No open disputes</strong>
          <span>When an agent disagrees with a score, it appears here for a manager to uphold or reject.</span>
        </div>
      ) : (
        <section className="card table-card">
          <div className="table-wrap">
            <table className="data-table dispute-table">
              <thead><tr><th>Criterion</th><th>Call</th><th>Agent's reason</th><th>Raised</th><th /></tr></thead>
              <tbody>
                {items?.map((d) => <DisputeRow key={d.id} d={d} />)}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <p className="muted small">Upholding marks the criterion as passed with an override the agent can see. Rejecting keeps the score and sends your reason to the agent.</p>
    </>
  );
}

function DisputeRow({ d }: { d: Dispute }) {
  const qc = useQueryClient();
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const decide = useMutation({
    mutationFn: (decision: "upheld" | "rejected") => api.decideDispute(d.id, { decision, note: note.trim() || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["disputes"] }); qc.invalidateQueries({ queryKey: ["nav-counts"] }); qc.invalidateQueries({ queryKey: ["call", d.call_id] }); },
  });
  return (
    <tr>
      <td><strong>{d.criterion ?? "Criterion"}</strong></td>
      <td>
        <Link to={`/calls/${d.call_id}`} className="file">{d.call?.original_filename ?? `Call #${d.call_id}`}</Link>
        <div className="sub muted small">#{d.call_id}{d.agent_ref ? ` · ${d.agent_ref}` : ""}</div>
      </td>
      <td className="small dispute-cell">“{d.reason}”
        {rejecting && (
          <form className="inline-form mt-8" onSubmit={(e) => { e.preventDefault(); decide.mutate("rejected"); }}>
            <input autoFocus required value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why the score stands" />
            <button type="submit" className="sm" disabled={decide.isPending}>Reject</button>
            <button type="button" className="sm quiet" onClick={() => setRejecting(false)}>Cancel</button>
          </form>
        )}
        <ErrorText error={decide.error} />
      </td>
      <td className="nowrap small">{d.raised_by ?? "agent"}<div className="muted">{dateTime(d.created_at)}</div></td>
      <td className="nowrap">
        {!rejecting && (
          <div className="row">
            <button className="sm" onClick={() => decide.mutate("upheld")} disabled={decide.isPending}>Uphold</button>
            <button className="sm quiet" onClick={() => setRejecting(true)}>Reject</button>
          </div>
        )}
      </td>
    </tr>
  );
}

function FlagsQueue() {
  const [window, setWindow] = useState("last_90");
  const q = useQuery({ queryKey: ["review", window], queryFn: () => api.review(window) });
  const d = q.data;
  const high = d?.items.filter((i) => i.severity === "high").length ?? 0;

  return (
    <>
      <div className="section-bar">
        <p className="muted small">Risk flags from code rules and voices nobody has identified yet. Flags are prompts to look, not findings.</p>
        <select className="window-select" value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
          {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
        </select>
      </div>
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
    </>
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
