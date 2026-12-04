import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Repeat } from "lucide-react";
import { api, type CaseRow } from "../api";
import { ErrorText, PageHeader, Stat } from "../components";
import { clock, dateTime, RESOLUTION_LABEL, resolutionTone, scriptLang } from "../format";

const WINDOWS = [
  { key: "last_30", label: "Last 30 days" },
  { key: "last_90", label: "Last 90 days" },
  { key: "all", label: "All time" },
];

export default function CasesPage() {
  const nav = useNavigate();
  const [window, setWindow] = useState("last_90");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [repeatOnly, setRepeatOnly] = useState(true);
  const q = useQuery({
    queryKey: ["cases", window, status, search, repeatOnly],
    queryFn: () => api.cases({ window, status, q: search.trim(), repeat_only: repeatOnly }),
  });
  const d = q.data;
  const rate = d?.repeat_rate;

  return (
    <div className="page">
      <PageHeader
        title="Repeat contacts"
        description="Customers who had to call more than once about the same issue. Calls join a case through the customer's account or phone number, given at import or set on the call page."
        actions={
          <select className="window-select" value={window} onChange={(e) => setWindow(e.target.value)} aria-label="Time period">
            {WINDOWS.map((w) => <option key={w.key} value={w.key}>{w.label}</option>)}
          </select>
        }
      />
      <ErrorText error={q.error} />
      <div className="stat-grid">
        <Stat label="Repeat contact rate" value={rate == null ? "–" : `${Math.round(rate * 100)}%`} tone={rate != null && rate > 0.25 ? "warn" : undefined}
          hint="customers who called back within the window" />
        <Stat label="Customers with calls" value={d ? String(d.cases) : "–"} />
        <Stat label="Called more than once" value={d ? String(d.repeat_cases) : "–"} />
      </div>

      <section className="card table-card">
        <div className="toolbar">
          <input className="filter-input" type="search" placeholder="Customer reference" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search customer" />
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
            <option value="">Open and closed</option><option value="open">Open</option><option value="closed">Closed</option>
          </select>
          <label className="check small"><input type="checkbox" checked={repeatOnly} onChange={(e) => setRepeatOnly(e.target.checked)} /> Only repeat contacts</label>
          {d && <span className="toolbar-count muted small">{d.items.length} {d.items.length === 1 ? "case" : "cases"}</span>}
        </div>
        {d && d.items.length === 0 ? (
          <div className="empty-state">
            <Repeat size={28} />
            <strong>No repeat contacts</strong>
            <span>{d.cases === 0 ? "No calls in this period have a customer reference yet. Add one on a call page, or include it when importing." : "Every customer in this period was handled in one call."}</span>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead><tr><th>Customer</th><th>Issue</th><th className="num">Calls</th><th>First call</th><th>Latest call</th><th>Latest outcome</th><th>Status</th><th /></tr></thead>
              <tbody>
                {d?.items.map((c) => (
                  <tr key={c.id} className="row-link" onClick={() => nav(`/cases/${c.id}`)}>
                    <td><Link to={`/cases/${c.id}`} className="file" onClick={(e) => e.stopPropagation()}>{c.customer_ref ?? `Case ${c.id}`}</Link>
                      {c.title && <div className="muted small">{c.title}</div>}</td>
                    <td className="issue-cell" lang={scriptLang(c.issue)}>{c.issue ?? <span className="muted">–</span>}</td>
                    <td className="num"><span className={c.calls >= 3 ? "bad-t strong" : c.calls > 1 ? "warn-t strong" : ""}>{c.calls}</span></td>
                    <td className="nowrap">{dateTime(c.created_at)}</td>
                    <td className="nowrap">{dateTime(c.last_call_at)}</td>
                    <td>{c.latest_resolution ? <span className={`badge ${resolutionTone(c.latest_resolution)}`}>{RESOLUTION_LABEL[c.latest_resolution]}</span> : <span className="muted">–</span>}</td>
                    <td><CaseStatus c={c} /></td>
                    <td><ChevronRight size={16} className="muted" /></td>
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

function CaseStatus({ c }: { c: CaseRow }) {
  return c.status === "open" ? <span className="badge busy"><span className="badge-dot" />Open</span> : <span className="badge muted">Closed</span>;
}

export function CaseDetailPage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["cases", "one", id], queryFn: () => api.case(id) });
  const [title, setTitle] = useState<string | null>(null);
  const update = useMutation({
    mutationFn: (b: { status?: "open" | "closed"; title?: string | null }) => api.updateCase(id, b),
    onSuccess: () => { setTitle(null); qc.invalidateQueries({ queryKey: ["cases"] }); },
  });
  if (q.isLoading) return <div className="page"><div className="skeleton skeleton-h64" /><div className="skeleton skeleton-h240" /></div>;
  if (q.error || !q.data) return <div className="page"><ErrorText error={q.error ?? "Not found"} /></div>;
  const c = q.data;
  const tl = c.timeline ?? [];
  const days = tl.length > 1 ? Math.round((Date.parse(tl[tl.length - 1].imported_at) - Date.parse(tl[0].imported_at)) / 864e5) : 0;

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/cases">Repeat contacts</Link><ChevronRight size={14} aria-hidden /><span>{c.customer_ref ?? `Case ${c.id}`}</span></nav>
      <PageHeader
        title={<span className="title-row">{c.customer_ref ?? `Case ${c.id}`}<CaseStatus c={c} /></span>}
        description={title !== null ? undefined : <>{c.title ? `${c.title} · ` : ""}{tl.length} {tl.length === 1 ? "call" : "calls"}{days > 0 && ` over ${days} ${days === 1 ? "day" : "days"}`}
          {c.closed_at && ` · closed ${dateTime(c.closed_at)}${c.closed_by ? ` by ${c.closed_by}` : ""}`}</>}
        actions={<>
          {title === null && <button className="quiet" onClick={() => setTitle(c.title ?? "")}>{c.title ? "Rename" : "Add title"}</button>}
          <button className={c.status === "open" ? "" : "quiet"} onClick={() => update.mutate({ status: c.status === "open" ? "closed" : "open" })} disabled={update.isPending}>
            {c.status === "open" ? "Close case" : "Reopen"}
          </button>
        </>}
      />
      {title !== null && (
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); update.mutate({ title: title.trim() || null }); }}>
          <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Billing dispute after plan change" />
          <button type="submit" disabled={update.isPending}>Save</button>
          <button type="button" className="quiet" onClick={() => setTitle(null)}>Cancel</button>
        </form>
      )}
      <ErrorText error={update.error} />

      <section className="card">
        <div className="card-head compact"><h2>Contact timeline</h2><span className="muted small">Oldest first</span></div>
        <ol className="timeline">
          {tl.map((x, i) => (
            <li key={x.id}>
              <div className="timeline-marker"><span>{i + 1}</span></div>
              <div className="timeline-body">
                <div className="timeline-head">
                  <Link to={`/calls/${x.id}`} className="file">{x.original_filename}</Link>
                  {x.resolution_status && <span className={`badge ${resolutionTone(x.resolution_status)}`}>{RESOLUTION_LABEL[x.resolution_status]}</span>}
                  {x.sentiment && x.sentiment !== "unknown" && x.sentiment !== "neutral" && <span className={`tag ${x.sentiment === "frustrated" ? "bad" : x.sentiment === "negative" ? "warn" : "ok"}`}>{x.sentiment}</span>}
                </div>
                <div className="muted small">{dateTime(x.imported_at)} · {clock(x.duration_s)}{x.agent_ref && ` · ${x.agent_ref}`}{x.team_ref && ` (${x.team_ref})`}</div>
                {x.reason && <p className="small"><span className="muted">Reason: </span><span lang={scriptLang(x.reason)}>{x.reason}</span></p>}
                {x.summary && <p className="timeline-summary" dir="auto" lang={scriptLang(x.summary)}>{x.summary}</p>}
              </div>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
