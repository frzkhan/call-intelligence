import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type People, type Answered, type CallDetail, type Dispute, type EvalItem, type Evaluation, type Finding, type Flag, type QaEntry, type QaStatus, type Role, type Segment, type Speaker, type Statement } from "../api";
import { Calendar, CheckCircle2, ChevronDown, ChevronRight, Clock, Download, EyeOff, FileAudio, FolderOpen, GraduationCap, Hash, Link2, MessageSquareWarning, RotateCcw, ShieldAlert, Sparkles, Unlink, User } from "lucide-react";
import { ErrorText, StatusBadge } from "../components";
import { PeopleForm } from "../people";
import { useAccess } from "../auth";
import { bytes, clock, dateTime, isActive, scriptLang, QA_LABEL, qaTone, RESOLUTION_LABEL, resolutionTone, ROLE_LABEL, scoreTone, speakerColor, STAGE_LABEL, voiceName } from "../format";

/** Keyed by call id: moving from one call to another (case links, search) starts fresh, so a
 *  "Show original" on one call never carries over to the next. */
export default function CallDetailPage() {
  const id = Number(useParams().id);
  return <CallDetailView key={id} id={id} />;
}

function CallDetailView({ id }: { id: number }) {
  const qc = useQueryClient();
  // Revealing masked personal details is a separate, audited request; it lasts until the page is left.
  const [reveal, setReveal] = useState(false);
  const call = useQuery({ queryKey: ["call", id, reveal ? "revealed" : "default"], queryFn: () => api.call(id, false, reveal) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["call", id] });
    qc.invalidateQueries({ queryKey: ["calls"] });
  };
  const retry = useMutation({ mutationFn: api.retry, onSettled: refresh });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: refresh });
  const reprocess = useMutation({ mutationFn: () => api.reprocess(id), onSettled: refresh });
  const { manage } = useAccess();
  const [editPeople, setEditPeople] = useState(false);
  const people = useMutation({
    mutationFn: (p: People) => api.setCallPeople(id, p),
    onSuccess: () => { setEditPeople(false); refresh(); qc.invalidateQueries({ queryKey: ["agents"] }); qc.invalidateQueries({ queryKey: ["agent-names"] }); },
  });

  if (call.isLoading) return <div className="page"><div className="skeleton skeleton-h64" /><div className="skeleton skeleton-h240" /></div>;
  if (call.error || !call.data) return <div className="page"><ErrorText error={call.error ?? "Not found"} /></div>;
  const c = call.data;
  const job = c.latest_job; // latest transcription attempt (analysis jobs are shown in the overview)

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/">Calls</Link><ChevronRight size={14} aria-hidden /><span>#{c.id}</span></nav>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="file-title">
            <FileAudio size={20} className="title-icon" aria-hidden />
            <span>{c.original_filename}</span>
            <StatusBadge status={c.status} progress={job?.progress} />
          </h1>
          <ul className="meta-chips">
            <li><Clock size={13} aria-hidden />{clock(c.duration_s)}</li>
            <li><Calendar size={13} aria-hidden />{dateTime(c.imported_at)}</li>
            <li>
              <button className={`chip-btn ${c.agent_ref ? "" : "empty"}`} onClick={() => setEditPeople(!editPeople)} title="Change who handled this call" disabled={!manage}>
                <User size={13} aria-hidden />{c.agent_ref ? `${c.agent_ref}${c.team_ref ? ` · ${c.team_ref}` : ""}` : "Set agent"}
              </button>
            </li>
            {c.agent_ref && <li><Link to={`/agents/${encodeURIComponent(c.agent_ref)}`}>Agent report</Link></li>}
            {c.external_call_id && <li><Hash size={13} aria-hidden />{c.external_call_id}</li>}
            {c.legal_hold && <li><span className="badge warn" title="Retention will not delete this call"><span className="badge-dot" />Legal hold</span></li>}
            {manage && (
              <li>
                <button className={`chip-btn ${c.legal_hold ? "" : "empty"}`} onClick={() => people.mutate({ legal_hold: !c.legal_hold })}
                  title="Keep this call even when retention would delete old recordings">
                  <ShieldAlert size={13} aria-hidden />{c.legal_hold ? "Release hold" : "Keep for legal"}
                </button>
              </li>
            )}
          </ul>
        </div>
        <div className="page-header-actions">
          <details className="menu">
            <summary className="button-like quiet"><Download size={14} /> Download</summary>
            <div className="menu-panel">
              <a href={api.transcriptUrl(c.id, "txt")} download>Transcript · text (personal data masked)</a>
              <a href={api.transcriptUrl(c.id, "srt")} download>Transcript · SRT subtitles</a>
              <a href={api.transcriptUrl(c.id, "vtt")} download>Transcript · WebVTT</a>
              <a href={api.transcriptUrl(c.id, "json")} download>Transcript · JSON</a>
              <a href={api.downloadAudioUrl(c.id)} download>Original recording</a>
            </div>
          </details>
          {manage && job && isActive(job.status) && !job.cancel_requested && <button className="quiet" onClick={() => cancel.mutate(job.id)}>Cancel</button>}
          {manage && job && (job.status === "failed" || job.status === "cancelled") && <button onClick={() => retry.mutate(job.id)}>Retry</button>}
          {manage && job && !isActive(job.status) && (
            <button className="quiet" onClick={() => reprocess.mutate()} title="Run transcription and speaker separation again with the current settings. The existing transcript is kept until the new one is ready.">
              <RotateCcw size={14} /> Process again
            </button>
          )}
        </div>
      </header>
      {editPeople && (
        <div className="card people-card">
          <PeopleForm initial={{ agent_ref: c.agent_ref, team_ref: c.team_ref }} onSave={(p) => people.mutate(p)} onCancel={() => setEditPeople(false)}
            saving={people.isPending} error={people.error} note="Used for agent reports. Many calls at once: select them on the Calls page." />
        </div>
      )}
      <ErrorText error={retry.error || cancel.error || reprocess.error} />
      {job?.status === "failed" && <div className="banner error">Processing failed: {job.error}</div>}
      {job?.cancel_requested && isActive(job.status) && <div className="banner">Cancelling after the current step finishes…</div>}

      {c.masked && (
        <div className="banner masked-banner">
          <EyeOff size={15} aria-hidden />
          <span>Personal details (phone, account, card and CNIC numbers, emails) are hidden on this call.</span>
          {c.can_reveal && <button className="link" onClick={() => setReveal(true)} title="Your access is recorded in the activity log">Show original</button>}
        </div>
      )}
      {reveal && !c.masked && <div className="banner masked-banner"><EyeOff size={15} aria-hidden /><span>Showing the original transcript. This view was recorded in the activity log.</span><button className="link" onClick={() => setReveal(false)}>Hide again</button></div>}

      <Review call={c} />
      <JobHistory call={c} />
    </div>
  );
}

function Review({ call }: { call: CallDetail }) {
  const audio = useRef<HTMLAudioElement>(null);
  const listRef = useRef<HTMLOListElement>(null);
  const [active, setActive] = useState(-1);
  const [follow, setFollow] = useState(true);
  const [rate, setRate] = useState(1);
  const [showWords, setShowWords] = useState(false);
  const segs = call.segments;
  const [params] = useSearchParams();
  const startAt = params.get("t");
  // Word timings/confidences are only fetched when someone asks to see them: they make the response
  // several times larger and most reviewers never turn them on.
  const wordQ = useQuery({ queryKey: ["call", call.id, "words"], queryFn: () => api.call(call.id, true), enabled: showWords });
  const wordsBySeg = useMemo(() => {
    const m = new Map<number, [number, number, number | null, string][]>();
    wordQ.data?.segments.forEach((s) => { if (s.words) m.set(s.id, s.words); });
    return m;
  }, [wordQ.data]);

  // Links from Insights: /calls/:id?t=seconds. Seek and highlight, but don't autoplay (browsers block it).
  useEffect(() => {
    const el = audio.current;
    const t = startAt != null ? Number(startAt) : NaN;
    if (!el || !isFinite(t)) return;
    // Highlight the line now. The audio isn't loaded until play is pressed, so the seek is applied then
    // (and set right away too: browsers keep it as the start position for the first load).
    const idx = segs.findIndex((s, i) => s.start <= t + 0.05 && (i === segs.length - 1 || segs[i + 1].start > t + 0.05));
    if (idx >= 0) {
      setActive(idx);
      setTimeout(() => listRef.current?.querySelector(`[data-idx="${idx}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" }), 50);
    }
    const seekThere = () => { el.currentTime = t; };
    seekThere();
    if (el.readyState < 1) el.addEventListener("loadedmetadata", seekThere, { once: true });
    return () => el.removeEventListener("loadedmetadata", seekThere);
  }, [startAt, segs]);

  const speakerIndex = useMemo(() => new Map(call.speakers.map((s, i) => [s.id, i])), [call.speakers]);

  useEffect(() => {
    const el = audio.current;
    if (!el) return;
    const onTime = () => {
      const t = el.currentTime;
      // last segment that started at or before t (segments are sorted)
      let lo = 0, hi = segs.length - 1, idx = -1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (segs[mid].start <= t + 0.05) { idx = mid; lo = mid + 1; } else hi = mid - 1;
      }
      setActive(idx);
    };
    el.addEventListener("timeupdate", onTime);
    el.addEventListener("seeked", onTime);
    return () => { el.removeEventListener("timeupdate", onTime); el.removeEventListener("seeked", onTime); };
  }, [segs]);

  useEffect(() => {
    if (!follow || active < 0 || !audio.current || audio.current.paused) return;
    listRef.current?.querySelector(`[data-idx="${active}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [active, follow]);

  useEffect(() => {
    if (audio.current) audio.current.playbackRate = rate;
  }, [rate]);

  // Transport shortcuts, ignored while typing in a field.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      const el = audio.current;
      if (!el) return;
      if (e.code === "Space") {
        e.preventDefault();
        if (el.paused) void el.play(); else el.pause();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        el.currentTime = Math.max(0, el.currentTime - 5);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        el.currentTime = Math.min(el.duration || Number.MAX_SAFE_INTEGER, el.currentTime + 5);
      } else if (e.key === "j" || e.key === "k") {
        e.preventDefault();
        const next = Math.max(0, Math.min(segs.length - 1, active + (e.key === "j" ? 1 : -1)));
        if (segs[next]) seek(segs[next]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, segs]);

  const seek = (s: Segment) => {
    const el = audio.current;
    if (!el) return;
    el.currentTime = s.start;
    void el.play();
  };
  // Evidence links from the analysis: play that line and bring it into view.
  const jump = (idx: number) => {
    const s = segs[idx];
    if (!s) return;
    seek(s);
    listRef.current?.querySelector(`[data-idx="${idx}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
  };

  return (
    <div className="review">
      <div className="player">
        {/* No preload: the recording is only fetched (and logged as played) when someone presses play. */}
        <audio ref={audio} controls preload="none" src={api.audioUrl(call.id)} />
        <div className="transport">
          <label className="inline small">Speed
            <select value={rate} onChange={(e) => setRate(Number(e.target.value))} aria-label="Playback speed">
              {[0.75, 1, 1.25, 1.5, 2].map((r) => <option key={r} value={r}>{r}×</option>)}
            </select>
          </label>
          <button className="quiet sm" onClick={() => { if (audio.current) audio.current.currentTime = Math.max(0, audio.current.currentTime - 5); }} title="Back 5 seconds">−5s</button>
          <button className="quiet sm" onClick={() => { if (audio.current) audio.current.currentTime += 5; }} title="Forward 5 seconds">+5s</button>
          <label className="follow"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow playback</label>
          <span className="muted small shortcuts">space play · ←/→ 5s · j/k line</span>
        </div>
      </div>

      <div className={`review-layout ${call.current_job_id ? "" : "single"}`}>
        {call.current_job_id && <div className="area-overview"><Overview call={call} jump={jump} /><ContextCard call={call} jump={jump} /><CallNotes call={call} /></div>}

        <aside className="area-side">
          <SpeakersPanel call={call} />
          <section className="transcript card">
            <div className="card-head compact">
              <h2>Transcript</h2>
              <span className="muted small">{segs.length} lines · click a line to play it</span>
              <label className="small inline words-toggle" title="Underline words the speech recogniser was unsure about">
                <input type="checkbox" checked={showWords} onChange={(e) => setShowWords(e.target.checked)} /> Low-confidence words
              </label>
            </div>
            {showWords && wordQ.isFetching && <p className="muted small">Loading word timings…</p>}
            {segs.length === 0 ? (
              <p className="empty">
                {isActive(call.status) ? `${STAGE_LABEL[call.status]}… the transcript will appear here when processing finishes.` : "No transcript yet."}
              </p>
            ) : (
              <ol ref={listRef} className="segments">
                {segs.map((s, i) => (
                  <SegmentRow
                    key={s.id}
                    seg={s}
                    words={showWords ? wordsBySeg.get(s.id) : undefined}
                    active={i === active}
                    speakers={call.speakers}
                    color={speakerColor(s.speaker_id ? speakerIndex.get(s.speaker_id) ?? 0 : 0)}
                    onSeek={() => seek(s)}
                    callId={call.id}
                  />
                ))}
              </ol>
            )}
          </section>
        </aside>

        {call.current_job_id && <div className="area-quality"><Quality call={call} jump={jump} /></div>}
      </div>
    </div>
  );
}

function speakerName(s: Speaker | undefined) {
  if (!s) return "Unknown";
  if (s.display_name) return s.display_name;
  return s.role === "unknown" ? voiceName(s.label) : ROLE_LABEL[s.role];
}

function sentimentTone(v: string) {
  return v === "frustrated" ? "bad" : v === "negative" ? "warn" : v === "positive" ? "ok" : "muted";
}

/** Who the customer is, their other calls about the same issue, and the moments spotted on this call. */
function ContextCard({ call, jump }: { call: CallDetail; jump: (idx: number) => void }) {
  const moments = call.moments ?? [];
  return (
    <section className="card context-card" aria-label="Customer and moments">
      <CasePanel call={call} />
      <div className="context-col">
        <div className="section-head"><h2><Sparkles size={15} aria-hidden /> Moments</h2></div>
        {moments.length === 0 ? (
          <p className="muted small">None of your moments came up on this call. <Link to="/moments">Manage moments</Link></p>
        ) : (
          <ul className="moment-list">
            {moments.map((m) => (
              <li key={m.id}>
                <Link to={`/?moment=${m.id}`} className="moment-name" title="Other calls with this moment">{m.name}</Link>
                {m.hits > 1 && <span className="muted small">{m.hits} times</span>}
                <Evidence ev={m.evidence} segs={call.segments} jump={jump} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function CasePanel({ call }: { call: CallDetail }) {
  const qc = useQueryClient();
  const { manage } = useAccess();
  const [mode, setMode] = useState<"customer" | "link" | null>(null);
  const [ref, setRef] = useState(call.customer_ref ?? "");
  const [other, setOther] = useState("");
  const refresh = () => { setMode(null); qc.invalidateQueries({ queryKey: ["call", call.id] }); qc.invalidateQueries({ queryKey: ["calls"] }); qc.invalidateQueries({ queryKey: ["cases"] }); };
  const setCustomer = useMutation({ mutationFn: () => api.setCustomer(call.id, ref.trim() || null), onSuccess: refresh });
  const link = useMutation({ mutationFn: () => api.linkCall(call.id, Number(other.replace(/^#/, ""))), onSuccess: refresh });
  const unlink = useMutation({ mutationFn: () => api.unlinkCall(call.id), onSuccess: refresh });
  const cs = call.case;
  const others = cs ? cs.calls.filter((x) => !x.current) : [];
  return (
    <div className="context-col">
      <div className="section-head">
        <h2><FolderOpen size={15} aria-hidden /> Customer</h2>
        {cs && manage && <Link className="small" to={`/cases/${cs.id}`}>Open case</Link>}
      </div>
      {mode === "customer" ? (
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); setCustomer.mutate(); }}>
          <input autoFocus placeholder="Account or phone number" value={ref} onChange={(e) => setRef(e.target.value)} aria-label="Customer reference" />
          <button type="submit" disabled={setCustomer.isPending}>Save</button>
          <button type="button" className="quiet" onClick={() => setMode(null)}>Cancel</button>
        </form>
      ) : mode === "link" ? (
        <form className="inline-form" onSubmit={(e) => { e.preventDefault(); link.mutate(); }}>
          <input autoFocus placeholder="Call number, e.g. 42" inputMode="numeric" value={other} onChange={(e) => setOther(e.target.value)} aria-label="Call to link with" required />
          <button type="submit" disabled={link.isPending || !/^#?\d+$/.test(other.trim())}>Link</button>
          <button type="button" className="quiet" onClick={() => setMode(null)}>Cancel</button>
        </form>
      ) : (
        <dl className="ctx-kv">
          <div><dt>Customer</dt><dd>{call.customer_ref ?? <span className="muted">Not recorded</span>}
            {manage && <button className="link small" onClick={() => { setRef(call.customer_ref ?? ""); setMode("customer"); }}>{call.customer_ref ? "Change" : "Add"}</button>}</dd></div>
          <div><dt>Contact history</dt><dd>
            {!cs ? <span className="muted">No other calls linked</span>
              : others.length === 0 ? <span className="muted">First call on this case</span>
              : <span><strong>{cs.calls.findIndex((x) => x.current) + 1}</strong> of {cs.calls.length} calls on this case{cs.status === "closed" && " · closed"}</span>}
          </dd></div>
        </dl>
      )}
      {others.length > 0 && mode === null && (
        <ol className="case-calls">
          {cs!.calls.map((x) => (
            <li key={x.id} className={x.current ? "current" : ""}>
              {x.current ? <span>This call</span> : <Link to={`/calls/${x.id}`}>Call #{x.id}</Link>}
              <span className="muted small">{dateTime(x.imported_at)}{x.agent_ref && ` · ${x.agent_ref}`}</span>
            </li>
          ))}
        </ol>
      )}
      {manage && mode === null && (
        <div className="row-actions">
          <button className="link small" onClick={() => setMode("link")}><Link2 size={12} aria-hidden /> Link to another call</button>
          {cs && <button className="link small" onClick={() => unlink.mutate()} disabled={unlink.isPending}><Unlink size={12} aria-hidden /> Remove from case</button>}
        </div>
      )}
      <ErrorText error={setCustomer.error || link.error || unlink.error} />
    </div>
  );
}

function CallNotes({ call }: { call: CallDetail }) {
  const qc = useQueryClient();
  const { manage } = useAccess();
  const [text, setText] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["call", call.id] });
  const add = useMutation({
    mutationFn: () => api.addNote(call.id, text.trim()),
    onSuccess: () => { setText(""); refresh(); },
  });
  const del = useMutation({ mutationFn: (id: number) => api.deleteNote(id), onSuccess: refresh });
  return (
    <section className="card notes-card">
      <div className="card-head compact">
        <h2>Reviewer notes</h2>
        <span className="muted small">{call.notes.length ? String(call.notes.length) : "none yet"}</span>
      </div>
      {call.notes.length === 0 ? <p className="muted small notes-empty">No notes on this call.</p> : (
        <ul className="notes">
          {call.notes.map((n) => (
            <li key={n.id}>
              <p>{n.text}</p>
              <div className="note-meta muted small">
                {n.username ?? "someone"} · {dateTime(n.created_at)}
                {manage && <button className="link small" onClick={() => del.mutate(n.id)}>Delete</button>}
              </div>
            </li>
          ))}
        </ul>
      )}
      {manage && (
        <form className="note-form" onSubmit={(e) => { e.preventDefault(); if (text.trim()) add.mutate(); }}>
          <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} maxLength={4000}
            placeholder="e.g. Refund approved; customer will be called back." aria-label="Add a note" />
          <button type="submit" disabled={!text.trim() || add.isPending}>Add note</button>
        </form>
      )}
      <ErrorText error={add.error || del.error} />
    </section>
  );
}

function SegmentRow(props: {
  seg: Segment; active: boolean; speakers: Speaker[]; color: string; onSeek: () => void; callId: number;
  words?: [number, number, number | null, string][];
}) {
  const { seg, active, speakers, color, onSeek, callId, words } = props;
  const qc = useQueryClient();
  const move = useMutation({
    mutationFn: (speakerId: number) => api.setSegmentSpeaker(seg.id, speakerId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["call", callId] }),
  });
  const lowConf = seg.confidence != null && seg.confidence < 0.5;
  const { manage } = useAccess();

  return (
    <li data-idx={seg.idx} className={`seg ${active ? "active" : ""}`} onClick={onSeek}>
      <button className="ts" onClick={(e) => { e.stopPropagation(); onSeek(); }} title="Play from here">
        {clock(seg.start)}
      </button>
      <div className="seg-body">
        <div className="seg-meta" onClick={(e) => e.stopPropagation()}>
          <span className="dot" style={{ background: color }} />
          <select
            className="spk-select"
            value={seg.speaker_id ?? ""}
            onChange={(e) => move.mutate(Number(e.target.value))}
            aria-label="Speaker for this line"
            disabled={!manage}
            title="Change who said this line"
          >
            {speakers.map((s) => <option key={s.id} value={s.id}>{speakerName(s)}{s.role !== "unknown" ? ` (${voiceName(s.label)})` : ""}</option>)}
          </select>
          {seg.edited && <span className="tag">corrected</span>}
          {lowConf && <span className="tag warn" title={`Average word confidence ${(seg.confidence! * 100).toFixed(0)}%`}>low confidence</span>}
          {move.isError && <span className="error-text">{(move.error as Error).message}</span>}
        </div>
        <p className="seg-text" dir="auto" lang={scriptLang(seg.text)}>
          {words && words.length > 0 ? <WordConfidence text={seg.text} words={words} /> : seg.text}
        </p>
      </div>
    </li>
  );
}

/** Segment text with words the recogniser was unsure about underlined. */
function WordConfidence({ text, words }: { text: string; words: [number, number, number | null, string][] }) {
  const parts: ReactNode[] = [];
  let cursor = 0;
  words.forEach(([, , prob, raw], i) => {
    const clean = raw.trim();
    if (!clean) return;
    const at = text.indexOf(clean, cursor);
    if (at < 0) return;
    if (at > cursor) parts.push(text.slice(cursor, at));
    const chunk = text.slice(at, at + clean.length);
    if (prob != null && prob < 0.6) {
      parts.push(<mark key={i} className="lowword" title={`${Math.round(prob * 100)}% confidence`}>{chunk}</mark>);
    } else {
      parts.push(<span key={i}>{chunk}</span>);
    }
    cursor = at + clean.length;
  });
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

function SpeakersPanel({ call }: { call: CallDetail }) {
  const qc = useQueryClient();
  const setRole = useMutation({
    mutationFn: ({ id, role }: { id: number; role: Role }) => api.setRole(id, role),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["call", call.id] });
      qc.invalidateQueries({ queryKey: ["calls"] });
    },
  });
  const spk = call.speakers;
  const firstLine = (id: number) => call.segments.find((s) => s.speaker_id === id);
  const talk = new Map((call.talk_stats?.speakers ?? []).map((t) => [t.speaker_id, t.talk_s]));
  const rename = useMutation({
    mutationFn: ({ id, name }: { id: number; name: string | null }) => api.setSpeakerName(id, name),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["call", call.id] }),
  });

  const assign = (s: Speaker, role: Role) => {
    setRole.mutate({ id: s.id, role });
    // Two voices: choosing one side fills in the other if it hasn't been set yet.
    if (spk.length === 2 && (role === "agent" || role === "customer")) {
      const other = spk.find((x) => x.id !== s.id)!;
      if (other.role === "unknown") setRole.mutate({ id: other.id, role: role === "agent" ? "customer" : "agent" });
    }
  };
  const suggested = spk.filter((s) => s.role !== "unknown" && s.role_source === "heuristic");
  const confirmAll = () => suggested.forEach((s) => setRole.mutate({ id: s.id, role: s.role }));
  const swap = () => {
    const [a, b] = spk;
    setRole.mutate({ id: a.id, role: b.role });
    setRole.mutate({ id: b.id, role: a.role });
  };

  const { manage } = useAccess();
  const confirmed = spk.length > 0 && (!manage || spk.every((s) => s.role !== "unknown" && s.role_source === "manual"));
  return (
    <details className="card speakers-card" open={!confirmed}>
      <summary className="card-head compact">
        <h2>Speakers</h2>
        <span className={`small ${confirmed ? "muted" : "warn-text"}`}>
          {spk.length === 0 ? "" : confirmed ? spk.map((s) => `${speakerName(s)}: ${ROLE_LABEL[s.role]}`).join(" · ") : "Confirm who is the agent"}
        </span>
        <ChevronDown size={15} className="chev" aria-hidden />
      </summary>
      {spk.length > 0 && !confirmed && (
        <p className="speakers-why">Tell us which voice is your agent, so scores and talk time are about the right person.</p>
      )}
      {spk.length === 0 ? (
        <p className="muted small">Speakers appear after processing.</p>
      ) : (
        <>
          <ul className="speakers">
            {spk.map((s, i) => {
              const sample = firstLine(s.id);
              return (
                <li key={s.id}>
                  <div className="spk-head">
                    <span className="dot" style={{ background: speakerColor(i) }} />
                    {manage ? (
                      <input className="spk-name" defaultValue={s.display_name ?? ""} placeholder={voiceName(s.label)}
                        title={`${s.label} · type a name to use in reports and exports`}
                        aria-label={`Name for ${voiceName(s.label)}`}
                        onBlur={(e) => {
                          const v = e.target.value.trim();
                          if ((s.display_name ?? "") !== v) rename.mutate({ id: s.id, name: v || null });
                        }}
                        onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
                    ) : <strong title={s.label}>{speakerName(s)}</strong>}
                    {s.role_source === "heuristic" && s.role !== "unknown" && <span className="tag ai" title="Suggested by the analysis from what this voice says. Confirm or change it.">AI suggestion</span>}
                    {s.role_source === "channel" && <span className="tag" title="Separate recording channels: each voice is on its own channel.">separate channels</span>}
                    <span className="muted small">{clock(talk.get(s.id) ?? 0)} speaking</span>
                  </div>
                  {sample && <p className="sample" dir="auto" lang={scriptLang(sample.text)}>“{sample.text.slice(0, 80)}{sample.text.length > 80 ? "…" : ""}”</p>}
                  <div className="role-buttons" role="radiogroup" aria-label={`Role for ${speakerName(s)}`}>
                    {(["agent", "customer", "other"] as Role[]).map((r) => (
                      <button key={r} role="radio" aria-checked={s.role === r} className={s.role === r ? "selected" : ""} disabled={!manage} onClick={() => assign(s, s.role === r && s.role_source === "manual" ? "unknown" : r)}>
                        {ROLE_LABEL[r]}
                      </button>
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
          {manage && <div className="row">
            {suggested.length > 0 && <button className="small-btn" onClick={confirmAll}>Confirm suggested roles</button>}
            {spk.length === 2 && spk.some((s) => s.role !== "unknown") && (
              <button className="quiet small-btn" onClick={swap}>Swap roles</button>
            )}
          </div>}
          <ErrorText error={setRole.error || rename.error} />
        </>
      )}
      <p className="note">
        The app can tell voices apart, but not who they are. Speaker 1 isn't always the agent: play a line to check.
      </p>
    </details>
  );
}

function JobHistory({ call }: { call: CallDetail }) {
  const c = call;
  return (
    <details className="card history">
      <summary>Technical details</summary>
      <p className="tech-file">
        Original file: {c.original_filename} · {c.codec?.toUpperCase() ?? "?"}
        {c.sample_rate ? ` · ${c.sample_rate / 1000} kHz` : ""}{c.channels ? ` · ${c.channels === 1 ? "mono" : `${c.channels} channels`}` : ""} · {bytes(c.file_size)}
      </p>
      {call.jobs.length > 0 && <table>
        <thead>
          <tr><th>Job</th><th>Type</th><th>Status</th><th>Started</th><th>Model</th><th>Timing</th><th>Details</th></tr>
        </thead>
        <tbody>
          {call.jobs.map((j) => {
            const m = j.result_meta ?? {};
            const isAnalysis = j.kind === "analyze" || j.kind === "evaluate";
            return (
              <tr key={j.id}>
                <td>#{j.id}{(j.id === call.current_job_id || j.id === call.analysis?.job_id || call.qa.some((q) => q.evaluation?.job_id === j.id)) && <span className="tag">shown</span>}</td>
                <td className="small">{j.kind === "evaluate" ? "QA scoring" : isAnalysis ? "Analysis" : "Transcription"}</td>
                <td><StatusBadge status={j.status} progress={j.progress} /></td>
                <td className="nowrap">{dateTime(j.started_at ?? j.created_at)}</td>
                <td className="small">
                  {isAnalysis
                    ? String(j.config?.analysis?.model ?? "–")
                    : `${String(j.config?.asr?.backend ?? "?")} · ${String(j.config?.asr?.model ?? "?")} · lang ${String(j.config?.asr?.language ?? "?")}`}
                </td>
                <td className="small nowrap">
                  {m.asr_seconds != null && `ASR ${Number(m.asr_seconds).toFixed(0)}s`}
                  {m.diarization_seconds != null && ` · speakers ${Number(m.diarization_seconds).toFixed(0)}s`}
                  {isAnalysis && m.seconds != null && `${Number(m.seconds).toFixed(0)}s`}
                </td>
                <td className="small">
                  {j.error ?? (m.detected_language ? `language ${m.detected_language}, ${m.speakers} speakers, ${m.utterances} lines` : "")}
                  {isAnalysis && !j.error && (m.skipped ? String(m.skipped) : m.prompt_tokens != null ? `${m.prompt_tokens} prompt tokens, transcript #${j.source_job_id}` : "")}
                  {j.attempts > 1 && ` · attempt ${j.attempts}`}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>}
    </details>
  );
}

// --- Conversation analysis ----------------------------------------------------------------------

function Flags({ call, jump }: { call: CallDetail; jump: (idx: number) => void }) {
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["call", call.id] });
    qc.invalidateQueries({ queryKey: ["calls"] });
    qc.invalidateQueries({ queryKey: ["review"] });
  };
  const act = useMutation({
    mutationFn: ({ id, status }: { id: number; status: "confirmed" | "dismissed" }) => api.reviewFlag(id, { status }),
    onSuccess: refresh,
  });
  const recheck = useMutation({ mutationFn: () => api.refreshFlags(call.id), onSuccess: refresh });
  const { manage } = useAccess();
  const flags = call.flags.filter((f) => f.status !== "dismissed");
  if (flags.length === 0) {
    return manage ? (
      <div className="flags-empty">
        <span className="muted small">No open risk flags.</span>
        <button className="link small" onClick={() => recheck.mutate()} disabled={recheck.isPending}>
          {recheck.isPending ? "Checking…" : "Run checks again"}
        </button>
      </div>
    ) : null;
  }
  return (
    <div className="flags-panel">
      <div className="section-head">
        <h2><ShieldAlert size={15} aria-hidden /> Risk flags</h2>
        {manage && <button className="link small" onClick={() => recheck.mutate()} disabled={recheck.isPending}>
          {recheck.isPending ? "Checking…" : "Run checks again"}
        </button>}
      </div>
      <ul>
        {flags.map((f) => <FlagRow key={f.id} flag={f} jump={jump} act={(status) => act.mutate({ id: f.id, status })} canAct={manage} />)}
      </ul>
      <ErrorText error={act.error || recheck.error} />
    </div>
  );
}

function FlagRow({ flag, jump, act, canAct }: {
  flag: Flag; jump: (i: number) => void; act: (s: "confirmed" | "dismissed") => void; canAct: boolean;
}) {
  const tone = flag.severity === "high" ? "bad" : flag.severity === "medium" ? "warn" : "muted";
  return (
    <li className={`flag ${flag.severity}`}>
      <div className="flag-main">
        <span className={`badge ${tone}`}>{flag.severity.charAt(0).toUpperCase() + flag.severity.slice(1)}</span>
        <strong>{flag.label ?? flag.type}</strong>
        <span className="muted small"> · {flag.explanation}</span>
        {flag.evidence.length > 0 && (
          <span className="evidence">
            {flag.evidence.slice(0, 4).map((i) => <button key={i} className="ev" onClick={() => jump(i)}>line {i + 1}</button>)}
          </span>
        )}
      </div>
      {flag.status === "confirmed" ? <span className="badge ok">confirmed</span>
        : canAct && (
          <div className="flag-actions">
            <button className="quiet sm" onClick={() => act("confirmed")}>Confirm</button>
            <button className="quiet sm" onClick={() => act("dismissed")}>Dismiss</button>
          </div>
        )}
    </li>
  );
}

function Overview({ call, jump }: { call: CallDetail; jump: (idx: number) => void }) {
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["call", call.id] });
    qc.invalidateQueries({ queryKey: ["calls"] });
  };
  const analyze = useMutation({ mutationFn: () => api.analyze(call.id), onSettled: refresh });
  const retry = useMutation({ mutationFn: api.retry, onSettled: refresh });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: refresh });
  const { manage } = useAccess();

  const a = call.analysis;
  const aj = call.analysis_job;
  const running = aj && isActive(aj.status);
  const failed = aj?.status === "failed" && (!a || aj.id > a.job_id);
  const skipped = aj?.status === "completed" && !a && aj.result_meta?.skipped;
  const r = a?.result;
  const byLabel = new Map(call.speakers.map((s) => [s.label, s]));
  const who = (label: string) => (label === "unknown" ? null : speakerName(byLabel.get(label)));
  const busy = analyze.isPending || !!running || isActive(call.status);

  return (
    <section className="card overview" aria-label="Call overview">
      <Flags call={call} jump={jump} />
      <div className="overview-grid">
        <div className="overview-main">
          <div className="section-head">
            <h2>Summary</h2>
            {r && <span className={`badge ${resolutionTone(r.resolution_status)}`}>{RESOLUTION_LABEL[r.resolution_status]}</span>}
          </div>
          {running && (
            <p className="muted"><span className="spinner" /> {aj.status === "queued" ? "Waiting to write the AI summary…" : "Writing the AI summary…"}
              {manage && !aj.cancel_requested && <button className="link" onClick={() => cancel.mutate(aj.id)}>Cancel</button>}</p>
          )}
          {failed && (
            <div className="banner error">
              Analysis failed: {aj.error}
              {manage && <div className="row mt-8"><button onClick={() => retry.mutate(aj.id)} disabled={retry.isPending}>Retry analysis</button></div>}
            </div>
          )}
          {skipped && <p className="muted">{String(aj.result_meta?.skipped)}</p>}
          {a?.stale && !running && (
            <div className="banner">
              Speaker roles or line speakers changed after this analysis, so it may describe the wrong person.{" "}
              {manage && <button className="link" onClick={() => analyze.mutate()} disabled={busy}>Redo AI summary</button>}
            </div>
          )}
          {!a && !running && !failed && !skipped && (
            <p className="muted">There's no AI summary for this call yet. {manage && <button className="link" onClick={() => analyze.mutate()} disabled={busy}>Create AI summary</button>}</p>
          )}
          {r && (
            <>
              <p className="summary">{r.summary ?? <span className="muted">No summary.</span>}</p>
              <dl className="facts">
                <Fact label="Customer intent" st={r.customer_intent} jump={jump} segs={call.segments} />
                <Fact label="Reason for calling" st={r.reason_for_contact} jump={jump} segs={call.segments} />
                {r.call_category?.value && (
                  <div className="fact">
                    <dt>Call category</dt>
                    <dd><span className="badge">{r.call_category.value}</span>
                      <Evidence ev={r.call_category.evidence} segs={call.segments} jump={jump} /></dd>
                  </div>
                )}
                {r.sentiment && r.sentiment.customer !== "unknown" && (
                  <div className="fact">
                    <dt>Customer mood</dt>
                    <dd><span className={`badge ${sentimentTone(r.sentiment.customer)}`}>{r.sentiment.customer}</span>
                      <Evidence ev={r.sentiment.evidence} segs={call.segments} jump={jump} /></dd>
                  </div>
                )}
                {r.escalation?.needed === "yes" && (
                  <div className="fact">
                    <dt>Escalation</dt>
                    <dd><span className="badge warn">needed</span> {r.escalation.reason ?? "Should go to a supervisor or another team."}
                      <Evidence ev={r.escalation.evidence} segs={call.segments} jump={jump} /></dd>
                  </div>
                )}
              </dl>
            </>
          )}
          <ErrorText error={analyze.error || retry.error || cancel.error} />
        </div>
        <TalkTime call={call} />
      </div>

      {r && (
        <div className="findings">
          <FindingList title="Questions" items={r.questions} empty="No questions found." jump={jump} segs={call.segments}
            meta={(q) => <>{who(q.asked_by) && <span className="muted">{who(q.asked_by)} asked</span>}<AnswerTag v={q.answered} yes="answered" no="not answered" /></>} />
          <FindingList title="Objections" items={r.objections} empty="No objections raised." jump={jump} segs={call.segments}
            meta={(o) => <>{who(o.raised_by) && <span className="muted">{who(o.raised_by)}</span>}<AnswerTag v={o.handled} yes="handled" no="not handled" /></>} />
          <FindingList title="Unresolved issues" items={r.unresolved_issues} jump={jump} segs={call.segments}
            empty={r.resolution_status === "resolved" ? "Nothing left open." : "None listed."} />
          <FindingList title="Next steps" items={r.next_steps ?? []} jump={jump} segs={call.segments}
            empty="No next step was agreed." />
          {(r.commitments?.length ?? 0) > 0 && (
            <FindingList title="Commitments made" items={r.commitments ?? []} jump={jump} segs={call.segments} empty="" />
          )}
        </div>
      )}
      {a && (
        <p className="note">
          <span title={`Model: ${a.model}`}>Written by the AI on this computer</span>, {dateTime(a.created_at)}. Check it against the recording: click a time to hear that moment.{" "}
          {manage && !a.stale && <button className="link" onClick={() => analyze.mutate()} disabled={busy}>Redo AI summary</button>}
        </p>
      )}
    </section>
  );
}

function Evidence({ ev, segs, jump }: { ev: number[]; segs: Segment[]; jump: (idx: number) => void }) {
  if (!ev.length) return null;
  return (
    <span className="evidence">
      {ev.slice(0, 6).map((i) => segs[i] && (
        <button key={i} className="ev" onClick={() => jump(i)} title={`Play line ${i + 1}: ${segs[i].text.slice(0, 80)}`}>{clock(segs[i].start)}</button>
      ))}
    </span>
  );
}

function Fact({ label, st, segs, jump }: { label: string; st: Statement; segs: Segment[]; jump: (i: number) => void }) {
  return (
    <div className="fact">
      <dt>{label}</dt>
      <dd>
        {st.value ? <>{st.value}{st.basis === "inferred" && <span className="tag" title="Not said directly; deduced from the conversation">inferred</span>}</> : <span className="muted">Unclear from the call</span>}
        <Evidence ev={st.evidence} segs={segs} jump={jump} />
      </dd>
    </div>
  );
}

function AnswerTag({ v, yes, no }: { v: Answered; yes: string; no: string }) {
  if (v === "unknown") return null;
  const cls = v === "yes" ? "ok" : v === "no" ? "bad" : "warn";
  return <span className={`tag ${cls}`}>{v === "yes" ? yes : v === "no" ? no : `partly ${yes.replace("not ", "")}`}</span>;
}

function FindingList<T extends Finding>({ title, items, empty, meta, segs, jump }: {
  title: string; items: T[]; empty: string; meta?: (x: T) => ReactNode; segs: Segment[]; jump: (i: number) => void;
}) {
  return (
    <div className="finding-col">
      <h3>{title} <span className="count">{items.length}</span></h3>
      {items.length === 0 ? <p className="muted small">{empty}</p> : (
        <ul>
          {items.map((x, i) => (
            <li key={i}>
              <span>{x.text}</span>
              <div className="finding-meta">{meta?.(x)}<Evidence ev={x.evidence} segs={segs} jump={jump} /></div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TalkTime({ call }: { call: CallDetail }) {
  const t = call.talk_stats;
  if (!t) return null;
  const idx = new Map(call.speakers.map((s, i) => [s.id, i]));
  const byId = new Map(call.speakers.map((s) => [s.id, s]));
  const parts = [
    ...t.speakers.map((s) => ({ key: String(s.speaker_id), label: speakerName(byId.get(s.speaker_id ?? -1)), pct: s.pct_of_call, secs: s.talk_s, share: s.share_pct, color: speakerColor(idx.get(s.speaker_id ?? -1) ?? 0) })),
  ];
  const total = Math.max(100, parts.reduce((a, p) => a + p.pct, 0) + t.silence_pct);
  return (
    <div className="talk">
      <h2>Talk time</h2>
      <div className="talk-total"><strong>{clock(t.duration_s)}</strong> <span className="muted small">call length</span></div>
      <div className="talkbar" role="img" aria-label={parts.map((p) => `${p.label} ${p.pct}%`).join(", ") + `, silence ${t.silence_pct}%`}>
        {parts.map((p) => <span key={p.key} style={{ width: `${(100 * p.pct) / total}%`, background: p.color }} />)}
        <span className="silence" style={{ width: `${(100 * t.silence_pct) / total}%` }} />
      </div>
      <ul className="talk-legend">
        {parts.map((p) => (
          <li key={p.key}><span className="dot" style={{ background: p.color }} />{p.label}<span className="num">{clock(p.secs)} · {Math.round(p.share)}% of talk</span></li>
        ))}
        <li><span className="dot silence" />Silence<span className="num">{clock(t.silence_s)} · {Math.round(t.silence_pct)}% of call</span></li>
      </ul>
      <p className="muted small talk-extra">
        {t.speaker_switches} speaker changes · longest silence {clock(t.longest_silence_s)}
        {t.overlap_s != null && t.overlap_s >= 1 && ` · ${clock(t.overlap_s)} talking over each other`}
      </p>
    </div>
  );
}

// --- QA scorecards -------------------------------------------------------------------------------

function Quality({ call, jump }: { call: CallDetail; jump: (idx: number) => void }) {
  const qc = useQueryClient();
  const cards = useQuery({ queryKey: ["scorecards"], queryFn: api.scorecards });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["call", call.id] });
    qc.invalidateQueries({ queryKey: ["calls"] });
  };
  const evaluate = useMutation({ mutationFn: (sid: number) => api.evaluate(call.id, sid), onSettled: refresh });
  const { manage } = useAccess();
  const [pick, setPick] = useState<number | "">("");
  const available = (cards.data ?? []).filter((sc) => sc.version_id);
  const transcribing = isActive(call.status);

  if (call.qa.length === 0 && available.length === 0) {
    return (
      <section className="card qa">
        <div className="card-head compact"><h2>Quality score</h2></div>
        <p className="muted">No scorecards yet.{manage && <> <Link to="/scorecards">Create a scorecard</Link> to have the AI score calls against your own criteria.</>}</p>
      </section>
    );
  }
  return (
    <section className="card qa" aria-label="Quality scores">
      <div className="section-head">
        <h2>Quality score</h2>
        {manage && available.length > 0 && (
          <div className="row">
            <select aria-label="Scorecard" value={pick} onChange={(e) => setPick(e.target.value ? Number(e.target.value) : "")}>
              <option value="">Score with…</option>
              {available.map((sc) => <option key={sc.id} value={sc.id}>{sc.name} (v{sc.version})</option>)}
            </select>
            <button className="quiet" disabled={pick === "" || evaluate.isPending || transcribing} onClick={() => pick !== "" && evaluate.mutate(pick)}>Score</button>
          </div>
        )}
      </div>
      <ErrorText error={evaluate.error} />
      {call.qa.map((q) => <QaCard key={q.scorecard_id} q={q} call={call} jump={jump} onRescore={() => evaluate.mutate(q.scorecard_id)} rescoreDisabled={evaluate.isPending || transcribing || q.archived} />)}
    </section>
  );
}

function QaCard({ q, call, jump, onRescore, rescoreDisabled }: {
  q: QaEntry; call: CallDetail; jump: (i: number) => void; onRescore: () => void; rescoreDisabled: boolean;
}) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["call", call.id] });
  const retry = useMutation({ mutationFn: api.retry, onSettled: refresh });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: refresh });
  const { manage } = useAccess();
  const ev = q.evaluation;
  const job = q.job;
  const running = job && isActive(job.status);
  const failed = job?.status === "failed" && (!ev || job.id > ev.job_id);
  const s = ev?.score;
  const overridden = ev && ev.items.some((i) => i.override);
  // What a reviewer needs to look at comes first; passes and "doesn't apply" sit behind a toggle.
  // Disputed items stay visible even once upheld, so the agent sees the outcome without digging.
  const attention = ev ? ev.items.filter((i) => i.status === "fail" || i.status === "partial" || i.status === "uncertain" || (i.disputes?.length ?? 0) > 0) : [];
  const rest = ev ? ev.items.filter((i) => !attention.includes(i)) : [];
  const [showRest, setShowRest] = useState(false);

  return (
    <div className="qa-card">
      <div className="qa-head">
        <div>
          <h3>{q.scorecard_name}{ev && <span className="muted small"> · version {ev.version}</span>}{q.archived && <span className="tag">removed</span>}</h3>
          {s && (
            <p className="qa-counts small">
              <span className="muted">{+s.points.toFixed(1)} of {s.max} points</span>
              {s.counts.pass > 0 && <span className="ok-t">{s.counts.pass} passed</span>}
              {s.counts.partial > 0 && <span className="warn-t">{s.counts.partial} partly</span>}
              {s.counts.fail > 0 && <span className="bad-t">{s.counts.fail} failed</span>}
              {s.counts.not_applicable > 0 && <span className="muted">{s.counts.not_applicable} didn't apply to this call</span>}
              {s.counts.uncertain > 0 && <span className="muted">{s.counts.uncertain} couldn't be judged</span>}
            </p>
          )}
        </div>
        {s && (
          <div className="qa-score">
            <span className={`score ${scoreTone(s.pct)}`}>{s.pct == null ? "–" : `${Math.round(s.pct)}%`}</span>
            {overridden && <span className="muted small">AI: {ev.ai_score.pct == null ? "–" : `${Math.round(ev.ai_score.pct)}%`}</span>}
          </div>
        )}
      </div>
      {running && <p className="muted"><span className="spinner" /> {job.status === "queued" ? "Waiting to score…" : "Scoring the call against this scorecard…"}
        {manage && !job.cancel_requested && <button className="link" onClick={() => cancel.mutate(job.id)}>Cancel</button>}</p>}
      {failed && (
        <div className="banner error">Scoring failed: {job.error}
          {manage && <div className="row mt-8"><button onClick={() => retry.mutate(job.id)} disabled={retry.isPending}>Retry</button></div>}
        </div>
      )}
      {ev?.stale && !running && <div className="banner">Speaker roles or line speakers changed after this was scored, so it may judge the wrong person. {manage && <button className="link" onClick={onRescore} disabled={rescoreDisabled}>Score again</button>}</div>}
      {s && s.pct == null && <p className="muted small">None of the criteria could be judged on this call, so there is no score.</p>}
      {ev && (
        <>
          {attention.length > 0 ? (
            <ul className="qa-items">
              {attention.map((it) => <QaItem key={it.id} it={it} segs={call.segments} jump={jump} callId={call.id} agentRef={call.agent_ref} scorecardId={q.scorecard_id} />)}
            </ul>
          ) : <p className="qa-allgood ok-t">Nothing to fix on this scorecard.</p>}
          {rest.length > 0 && (
            <>
              <button className="link small qa-toggle" onClick={() => setShowRest(!showRest)} aria-expanded={showRest}>
                {showRest ? "Hide" : "Show"} {[
                  rest.filter((i) => i.status === "pass").length && `${rest.filter((i) => i.status === "pass").length} passed`,
                  rest.filter((i) => i.status === "not_applicable").length && `${rest.filter((i) => i.status === "not_applicable").length} that didn't apply`,
                ].filter(Boolean).join(" and ")}
                <ChevronDown size={13} className={showRest ? "flip" : ""} aria-hidden />
              </button>
              {showRest && (
                <ul className="qa-items">
                  {rest.map((it) => <QaItem key={it.id} it={it} segs={call.segments} jump={jump} callId={call.id} agentRef={call.agent_ref} scorecardId={q.scorecard_id} />)}
                </ul>
              )}
            </>
          )}
          <Acknowledgement ev={ev} call={call} />
          <p className="note">
            <span title={`Model: ${ev.model}`}>Scored by the AI on this computer</span>, {dateTime(ev.created_at)}. Pass earns full points, partly earns half, fail earns none. Criteria that didn't apply or couldn't be judged are left out of the score.{" "}
            {manage && !ev.stale && <button className="link" onClick={onRescore} disabled={rescoreDisabled || !!running}>Score again</button>}
          </p>
        </>
      )}
      <ErrorText error={retry.error || cancel.error} />
    </div>
  );
}

const CONF_LABEL = { high: "high confidence", medium: "medium confidence", low: "low confidence" };

function QaItem({ it, segs, jump, callId, agentRef, scorecardId }: {
  it: EvalItem; segs: Segment[]; jump: (i: number) => void; callId: number;
  agentRef: string | null; scorecardId: number;
}) {
  const [mode, setMode] = useState<"override" | "review" | "coach" | "dispute" | null>(null);
  const { manage, agent } = useAccess();
  const disputes = it.disputes ?? [];
  const open = disputes.find((d) => d.status === "open");
  const last = disputes[disputes.length - 1];
  const canDispute = !open && (it.status === "fail" || it.status === "partial" || it.status === "uncertain");
  return (
    <li className={`qa-item st-${it.status} ${it.override ? "overridden" : ""}`}>
      <div className="qa-item-head">
        <span className={`badge ${qaTone(it.status)}`}>{QA_LABEL[it.status]}</span>
        <strong>{it.name}</strong>
        <span className="qa-points num">{it.points == null ? "–" : `${+it.points.toFixed(1)}`} / {it.weight}</span>
      </div>
      <p className="qa-expl">
        {it.ai.explanation ?? <span className="muted">No explanation.</span>}
        <span className={`tag ${it.ai.confidence === "low" ? "warn" : ""}`}>{CONF_LABEL[it.ai.confidence]}</span>
      </p>
      {it.quote && it.start != null && (
        <button className="qa-quote" onClick={() => jump(it.evidence[0])} title="Play this moment">
          <span className="ev">{clock(it.start)}–{clock(it.end)}</span>
          <span className="quote-text" dir="auto" lang={scriptLang(it.quote)}>“{it.quote}”</span>
        </button>
      )}
      {it.evidence.length > 1 && <Evidence ev={it.evidence.slice(1)} segs={segs} jump={jump} />}
      {it.override && (
        <p className="override-note">
          Reviewer changed the AI's <em>{QA_LABEL[it.ai.status]}</em> to <strong>{QA_LABEL[it.override.status]}</strong>
          {it.override.score != null && ` (${it.override.score} points)`}: {it.override.reason} <span className="muted">· {dateTime(it.override.at)}</span>
        </p>
      )}
      {last && <DisputeStatus d={open ?? last} callId={callId} />}
      {mode === "dispute" ? <DisputeForm it={it} callId={callId} onClose={() => setMode(null)} />
        : agent ? (canDispute && <div className="qa-actions"><button className="link small" onClick={() => setMode("dispute")}><MessageSquareWarning size={12} aria-hidden /> Dispute this score</button></div>)
        : !manage ? null : mode === "override" ? <OverrideForm it={it} callId={callId} onClose={() => setMode(null)} /> : mode === "review" ? (
        <IndependentReview it={it} onClose={() => setMode(null)} />
      ) : mode === "coach" ? (
        <CoachingForm it={it} agentRef={agentRef} callId={callId} scorecardId={scorecardId} onClose={() => setMode(null)} />
      ) : (
        <div className="qa-actions">
          <button className="link small" onClick={() => setMode("override")}>{it.override ? "Change review" : "Override"}</button>
          <button className="link small" onClick={() => setMode("review")}>Review independently</button>
          {agentRef && (it.status === "fail" || it.status === "partial") && (
            <button className="link small" onClick={() => setMode("coach")}><GraduationCap size={12} /> Assign coaching</button>
          )}
        </div>
      )}
    </li>
  );
}

const DISPUTE_LABEL: Record<Dispute["status"], string> = { open: "Disputed, waiting for a reviewer", upheld: "Dispute upheld", rejected: "Dispute rejected" };

function DisputeStatus({ d, callId }: { d: Dispute; callId: number }) {
  const qc = useQueryClient();
  const { manage } = useAccess();
  const [deciding, setDeciding] = useState<"upheld" | "rejected" | null>(null);
  const [note, setNote] = useState("");
  const decide = useMutation({
    mutationFn: () => api.decideDispute(d.id, { decision: deciding!, note: note.trim() || null }),
    onSuccess: () => { setDeciding(null); for (const k of [["call", callId], ["disputes"], ["nav-counts"]]) qc.invalidateQueries({ queryKey: k }); },
  });
  const tone = d.status === "open" ? "warn" : d.status === "upheld" ? "ok" : "";
  return (
    <div className={`dispute ${d.status}`}>
      <div className="dispute-head">
        <span className={`badge ${tone}`}><span className="badge-dot" />{DISPUTE_LABEL[d.status]}</span>
        <span className="muted small">{d.raised_by ?? "agent"} · {dateTime(d.created_at)}</span>
      </div>
      <p className="dispute-reason">“{d.reason}”</p>
      {d.status !== "open" && (d.resolution_note || d.resolved_by) && (
        <p className="small"><span className="muted">{d.resolved_by ?? "Reviewer"}:</span> {d.resolution_note ?? (d.status === "upheld" ? "Score corrected." : "")}</p>
      )}
      {manage && d.status === "open" && (deciding ? (
        <form className="override-form" onSubmit={(e) => { e.preventDefault(); decide.mutate(); }}>
          <input autoFocus value={note} onChange={(e) => setNote(e.target.value)} required={deciding === "rejected"}
            placeholder={deciding === "rejected" ? "Why the score stands (the agent will see this)" : "Optional note to the agent"} />
          <ErrorText error={decide.error} />
          <div className="row">
            <button type="submit" disabled={decide.isPending}>{deciding === "upheld" ? "Uphold and mark as passed" : "Reject dispute"}</button>
            <button type="button" className="quiet" onClick={() => setDeciding(null)}>Cancel</button>
          </div>
        </form>
      ) : (
        <div className="row">
          <button className="sm" onClick={() => setDeciding("upheld")}>Uphold</button>
          <button className="sm quiet" onClick={() => setDeciding("rejected")}>Reject</button>
        </div>
      ))}
    </div>
  );
}

function DisputeForm({ it, callId, onClose }: { it: EvalItem; callId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => api.dispute(it.id, reason.trim()),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["call", callId] }); onClose(); },
  });
  return (
    <form className="override-form" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <strong className="small">Dispute “{it.name}”</strong>
      <textarea autoFocus rows={2} placeholder="What did the AI get wrong? Point to the moment if you can, e.g. I offered the refund at 2:15." value={reason} onChange={(e) => setReason(e.target.value)} required minLength={5} />
      <ErrorText error={save.error} />
      <div className="row">
        <button type="submit" disabled={save.isPending || reason.trim().length < 5}>Send to reviewer</button>
        <button type="button" className="quiet" onClick={onClose}>Cancel</button>
      </div>
      <span className="hint">A manager will look at the recording and either correct the score or explain why it stands.</span>
    </form>
  );
}

/** The agent confirms they have read their scorecard; managers see who has. */
function Acknowledgement({ ev, call }: { ev: Evaluation; call: CallDetail }) {
  const qc = useQueryClient();
  const { agent, user } = useAccess();
  const [open, setOpen] = useState(false);
  const [comment, setComment] = useState("");
  const ack = useMutation({
    mutationFn: () => api.acknowledge(ev.id, comment.trim() || null),
    onSuccess: () => { setOpen(false); for (const k of [["call", call.id], ["my-feedback"], ["nav-counts"]]) qc.invalidateQueries({ queryKey: k }); },
  });
  const acks = ev.acks ?? [];
  const mine = acks.some((a) => a.username === user.username);
  if (!agent && acks.length === 0) return <p className="ack-line muted small">Not yet acknowledged by the agent.</p>;
  return (
    <div className="ack">
      {acks.map((a, i) => (
        <p key={i} className="ack-line small"><CheckCircle2 size={14} className="ok-t" aria-hidden />
          <span>Acknowledged by <strong>{a.username ?? "agent"}</strong> · {dateTime(a.at)}{a.comment && <> · <span className="muted">“{a.comment}”</span></>}</span></p>
      ))}
      {agent && !mine && (open ? (
        <form className="override-form" onSubmit={(e) => { e.preventDefault(); ack.mutate(); }}>
          <input autoFocus placeholder="Optional comment for your manager" value={comment} onChange={(e) => setComment(e.target.value)} />
          <ErrorText error={ack.error} />
          <div className="row">
            <button type="submit" disabled={ack.isPending}>Acknowledge</button>
            <button type="button" className="quiet" onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </form>
      ) : (
        <div className="ack-cta">
          <span className="small">Read through the scores? Let your manager know.</span>
          <button className="sm" onClick={() => setOpen(true)}><CheckCircle2 size={14} aria-hidden /> Acknowledge</button>
        </div>
      ))}
    </div>
  );
}

/** A second reviewer's judgment, kept separately from the AI score (used for calibration). */
function IndependentReview({ it, onClose }: { it: EvalItem; onClose: () => void }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<QaStatus>(it.status);
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () => api.reviewCriterion(it.id, { status, note: note.trim() || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["calibration"] }); onClose(); },
  });
  return (
    <form className="override-form" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <div className="row">
        <select value={status} onChange={(e) => setStatus(e.target.value as QaStatus)} aria-label="Independent judgment">
          {(["pass", "partial", "fail", "not_applicable", "uncertain"] as QaStatus[]).map((x) => <option key={x} value={x}>{QA_LABEL[x]}</option>)}
        </select>
        <input placeholder="Optional note" value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      <ErrorText error={save.error} />
      <div className="row">
        <button type="submit" disabled={save.isPending}>Save independent review</button>
        <button type="button" className="quiet" onClick={onClose}>Cancel</button>
      </div>
      <span className="hint">This does not change the score. It records your own judgment so Reports → Calibration can show how far reviewers agree with the AI.</span>
    </form>
  );
}

function CoachingForm({ it, agentRef, callId, scorecardId, onClose }: {
  it: EvalItem; agentRef: string | null; callId: number; scorecardId: number; onClose: () => void;
}) {
  const [note, setNote] = useState(`Work on “${it.name}”.`);
  const [done, setDone] = useState(false);
  const save = useMutation({
    mutationFn: () => api.createCoaching({
      agent_ref: agentRef ?? "", call_id: callId, scorecard_id: scorecardId,
      criterion_key: it.key, criterion_name: it.name, note: note.trim() || null,
    }),
    onSuccess: () => setDone(true),
  });
  if (!agentRef) return <p className="small muted">Set the agent on this call before assigning coaching.</p>;
  if (done) return <p className="small ok-t">Coaching task added to {agentRef}'s report. <button type="button" className="link" onClick={onClose}>Close</button></p>;
  return (
    <form className="override-form" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <strong className="small">Coaching for {agentRef}</strong>
      <input placeholder="What should they practise?" value={note} onChange={(e) => setNote(e.target.value)} required />
      <ErrorText error={save.error} />
      <div className="row">
        <button type="submit" disabled={save.isPending}>Add to coaching</button>
        <button type="button" className="quiet" onClick={onClose}>Cancel</button>
      </div>
    </form>
  );
}

function OverrideForm({ it, callId, onClose }: { it: EvalItem; callId: number; onClose: () => void }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<QaStatus>(it.override?.status ?? it.ai.status);
  const [score, setScore] = useState<string>(it.override?.score != null ? String(it.override.score) : "");
  const [reason, setReason] = useState(it.override?.reason ?? "");
  const scored = status === "pass" || status === "partial" || status === "fail";
  const save = useMutation({
    mutationFn: (clear: boolean) => api.overrideCriterion(it.id, clear ? { status: null } : { status, score: scored && score !== "" ? Number(score) : null, reason }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["call", callId] }); qc.invalidateQueries({ queryKey: ["calls"] }); onClose(); },
  });
  return (
    <form className="override-form" onSubmit={(e) => { e.preventDefault(); save.mutate(false); }}>
      <div className="row">
        <select value={status} onChange={(e) => setStatus(e.target.value as QaStatus)} aria-label="Reviewer status">
          {(["pass", "partial", "fail", "not_applicable", "uncertain"] as QaStatus[]).map((x) => <option key={x} value={x}>{QA_LABEL[x]}</option>)}
        </select>
        {scored && <label className="inline">Points <input type="number" min={0} max={it.weight} step={0.5} placeholder="auto" value={score} onChange={(e) => setScore(e.target.value)} /> / {it.weight}</label>}
      </div>
      <input placeholder="Reason (required), e.g. greeting is on line 1, the AI missed it" value={reason} onChange={(e) => setReason(e.target.value)} required />
      <ErrorText error={save.error} />
      <div className="row">
        <button type="submit" disabled={save.isPending}>Save review</button>
        {it.override && <button type="button" className="quiet" onClick={() => save.mutate(true)}>Restore AI judgment</button>}
        <button type="button" className="quiet" onClick={onClose}>Cancel</button>
      </div>
      <span className="hint">The AI's original judgment is kept; your review is stored next to it.</span>
    </form>
  );
}
