import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Search as SearchIcon, Sparkles } from "lucide-react";
import { api } from "../api";
import { ErrorText, PageHeader } from "../components";
import { clock, dateTime, scriptLang } from "../format";

export default function SearchPage() {
  const [params, setParams] = useSearchParams();
  const urlQ = params.get("q") ?? "";
  const [text, setText] = useState(urlQ);
  const [query, setQuery] = useState(urlQ);
  const [expand, setExpand] = useState(false);
  useEffect(() => { setText(urlQ); setQuery(urlQ); setExpand(false); }, [urlQ]);

  const q = useQuery({
    queryKey: ["search", query, expand],
    queryFn: () => api.search(query, expand),
    enabled: query.trim().length >= 2,
  });
  const data = q.data;
  const indexed = data?.indexed;
  const expanded = data?.expanded ?? [];

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const next = text.trim();
    setQuery(next);
    setExpand(false);
    setParams(next ? { q: next } : {}, { replace: true });
  };

  return (
    <div className="page">
      <PageHeader title="Search" description="Search the words people actually said, plus file and agent names. Every transcript hit opens the call at that moment." />
      <form className="search search-wide" onSubmit={submit} role="search">
        <SearchIcon size={16} aria-hidden />
        <input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. انٹرنیٹ، سلو، cancel, or a file name" aria-label="Search transcripts" autoFocus />
        <button type="submit" className="sm">Search</button>
      </form>
      {indexed && <p className="muted small">{indexed.lines} transcript lines in {indexed.calls} {indexed.calls === 1 ? "call" : "calls"} are searchable.</p>}
      <ErrorText error={q.error} />
      {query.trim().length >= 2 && data && (
        <p className="muted small">
          {data.total} {data.total === 1 ? "result" : "results"} for “{data.query}”
          {expanded.length > 0 && ` · also searched: ${expanded.join("، ")}`}
        </p>
      )}
      {data && query.trim().length >= 2 && data.total === 0 && (
        <div className="card empty-state">
          <SearchIcon size={28} />
          <strong>No matches</strong>
          <span>
            Search matches the words that were transcribed. These calls are in Urdu script, so English
            words like “cancel” or “internet” won't match unless they were written that way (try سلو or انٹرنیٹ),
            or search a file or agent name instead.
          </span>
          {!expand && (
            <button onClick={() => setExpand(true)} disabled={q.isFetching}>
              <Sparkles size={15} /> Try Urdu meanings with the local AI
            </button>
          )}
          {expand && q.isFetching && <span className="muted small"><span className="spinner" /> Asking the local model…</span>}
          {expand && !q.isFetching && expanded.length === 0 && (
            <span className="muted small">The local analysis model is off or could not suggest terms (Settings → Processing → Conversation analysis).</span>
          )}
        </div>
      )}
      {data && data.items.length > 0 && (
        <section className="card table-card">
          <ul className="search-results">
            {data.items.map((hit, i) => {
              const to = hit.kind === "call" || hit.start == null ? `/calls/${hit.call_id}` : `/calls/${hit.call_id}?t=${hit.start}`;
              return (
                <li key={`${hit.kind}-${hit.call_id}-${hit.idx ?? "call"}-${i}`}>
                  <Link to={to} className="search-hit">
                    <div className="hit-head">
                      <strong>{hit.filename ?? `Call #${hit.call_id}`}</strong>
                      <span className="muted small">
                        {hit.kind === "call" ? "call name / agent match" : `${hit.agent_ref ? `${hit.agent_ref} · ` : ""}${clock(hit.start)}`}
                        {hit.imported_at ? ` · ${dateTime(hit.imported_at)}` : ""}
                      </span>
                    </div>
                    {hit.kind === "line" && <p dir="auto" lang={scriptLang(hit.snippet || hit.text)}>{hit.snippet || hit.text}</p>}
                  </Link>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {query.trim().length < 2 && (
        <p className="muted small">Type at least two characters. Search covers the current transcript of every call you can see, plus file and agent names.</p>
      )}
    </div>
  );
}
