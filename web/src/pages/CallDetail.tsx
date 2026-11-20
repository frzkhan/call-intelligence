import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Answered, type CallDetail, type EvalItem, type Finding, type QaEntry, type QaStatus, type Role, type Segment, type Speaker, type Statement } from "../api";
import { Calendar, ChevronRight, Clock, FileAudio, HardDrive, Hash, RotateCcw, User } from "lucide-react";
import { ErrorText, StatusBadge } from "../components";
import { bytes, clock, dateTime, isActive, QA_LABEL, qaTone, RESOLUTION_LABEL, resolutionTone, ROLE_LABEL, scoreTone, speakerColor, STAGE_LABEL } from "../format";

export default function CallDetailPage() {
  const id = Number(useParams().id);
  const qc = useQueryClient();
  const call = useQuery({ queryKey: ["call", id], queryFn: () => api.call(id) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["call", id] });
    qc.invalidateQueries({ queryKey: ["calls"] });
  };
  const retry = useMutation({ mutationFn: api.retry, onSettled: refresh });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: refresh });
  const reprocess = useMutation({ mutationFn: () => api.reprocess(id), onSettled: refresh });

  if (call.isLoading) return <div className="page"><div className="skeleton" style={{ height: 64 }} /><div className="skeleton" style={{ height: 240 }} /></div>;
  if (call.error || !call.data) return <div className="page"><ErrorText error={call.error ?? "Not found"} /></div>;
  const c = call.data;
  const job = c.latest_job; // latest transcription attempt (analysis jobs are shown in the overview)

  return (
    <div className="page">
      <nav className="crumbs" aria-label="Breadcrumb"><Link to="/">Calls</Link><ChevronRight size={14} aria-hidden /><span>#{c.id}</span></nav>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="file-title"><FileAudio size={20} className="title-icon" aria-hidden />{c.original_filename}</h1>
          <ul className="meta-chips">
            <li><Clock size={13} aria-hidden />{clock(c.duration_s)}</li>
            <li><Calendar size={13} aria-hidden />{dateTime(c.imported_at)}</li>
            <li><HardDrive size={13} aria-hidden />{c.codec?.toUpperCase()} {c.sample_rate ? `${c.sample_rate / 1000} kHz` : ""}{c.channels ? ` · ${c.channels === 1 ? "mono" : `${c.channels} ch`}` : ""} · {bytes(c.file_size)}</li>
            {c.agent_ref && <li><User size={13} aria-hidden />{c.agent_ref}</li>}
            {c.external_call_id && <li><Hash size={13} aria-hidden />{c.external_call_id}</li>}
          </ul>
        </div>
        <div className="page-header-actions">
          <StatusBadge status={c.status} progress={job?.progress} />
          {job && isActive(job.status) && !job.cancel_requested && <button className="quiet" onClick={() => cancel.mutate(job.id)}>Cancel</button>}
          {job && (job.status === "failed" || job.status === "cancelled") && <button onClick={() => retry.mutate(job.id)}>Retry</button>}
          {job && !isActive(job.status) && (
            <button className="quiet" onClick={() => reprocess.mutate()} title="Run transcription and speaker separation again with the current settings. The existing transcript is kept until the new one is ready.">
              <RotateCcw size={14} /> Reprocess
            </button>
          )}
        </div>
      </header>
      <ErrorText error={retry.error || cancel.error || reprocess.error} />
      {job?.status === "failed" && <div className="banner error">Processing failed: {job.error}</div>}
      {job?.cancel_requested && isActive(job.status) && <div className="banner">Cancelling after the current step finishes…</div>}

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
  const segs = call.segments;
  const [params] = useSearchParams();
  const startAt = params.get("t");

  // Links from Insights: /calls/:id?t=seconds. Seek and highlight, but don't autoplay (browsers block it).
  useEffect(() => {
    const el = audio.current;
    const t = startAt != null ? Number(startAt) : NaN;
    if (!el || !isFinite(t)) return;
    const go = () => {
      el.currentTime = t;
      const idx = segs.findIndex((s, i) => s.start <= t + 0.05 && (i === segs.length - 1 || segs[i + 1].start > t + 0.05));
      if (idx >= 0) {
        setActive(idx);
        setTimeout(() => listRef.current?.querySelector(`[data-idx="${idx}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" }), 50);
      }
    };
    if (el.readyState >= 1) go(); else el.addEventListener("loadedmetadata", go, { once: true });
    return () => el.removeEventListener("loadedmetadata", go);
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
        <audio ref={audio} controls preload="metadata" src={api.audioUrl(call.id)} />
        <label className="follow"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow playback</label>
      </div>

      {call.current_job_id && <Overview call={call} jump={jump} />}
      {call.current_job_id && <Quality call={call} jump={jump} />}

      <div className="review-grid">
        <section className="transcript card">
          <div className="card-head compact"><h2>Transcript</h2><span className="muted small">{segs.length} lines · click a line to play it</span></div>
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

        <aside className="side">
          <SpeakersPanel call={call} />
        </aside>
      </div>
    </div>
  );
}

function speakerName(s: Speaker | undefined) {
  if (!s) return "Unknown";
  return s.role === "unknown" ? s.label.replace("SPEAKER_", "Speaker ") : ROLE_LABEL[s.role];
}

function SegmentRow(props: {
  seg: Segment; active: boolean; speakers: Speaker[]; color: string; onSeek: () => void; callId: number;
}) {
  const { seg, active, speakers, color, onSeek, callId } = props;
  const qc = useQueryClient();
  const move = useMutation({
    mutationFn: (speakerId: number) => api.setSegmentSpeaker(seg.id, speakerId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["call", callId] }),
  });
  const lowConf = seg.confidence != null && seg.confidence < 0.5;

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
            title="Change who said this line"
          >
            {speakers.map((s) => <option key={s.id} value={s.id}>{speakerName(s)}{s.role !== "unknown" ? ` (${s.label})` : ""}</option>)}
          </select>
          {seg.edited && <span className="tag">corrected</span>}
          {lowConf && <span className="tag warn" title={`Average word confidence ${(seg.confidence! * 100).toFixed(0)}%`}>low confidence</span>}
          {move.isError && <span className="error-text">{(move.error as Error).message}</span>}
        </div>
        <p className="seg-text" dir="auto" lang="ur">{seg.text}</p>
      </div>
    </li>
  );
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

  return (
    <section className="card speakers-card">
      <div className="card-head compact"><h2>Speakers</h2></div>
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
                    <strong>{s.label}</strong>
                    {s.role_source === "heuristic" && s.role !== "unknown" && <span className="tag ai" title="Suggested by the analysis from what this voice says. Confirm or change it.">AI suggestion</span>}
                    <span className="muted small">{clock(talk.get(s.id) ?? 0)} speaking</span>
                  </div>
                  {sample && <p className="sample" dir="auto" lang="ur">“{sample.text.slice(0, 80)}{sample.text.length > 80 ? "…" : ""}”</p>}
                  <div className="role-buttons" role="radiogroup" aria-label={`Role for ${s.label}`}>
                    {(["agent", "customer", "other"] as Role[]).map((r) => (
                      <button key={r} role="radio" aria-checked={s.role === r} className={s.role === r ? "selected" : ""} onClick={() => assign(s, s.role === r && s.role_source === "manual" ? "unknown" : r)}>
                        {ROLE_LABEL[r]}
                      </button>
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="row">
            {suggested.length > 0 && <button className="small-btn" onClick={confirmAll}>Confirm suggested roles</button>}
            {spk.length === 2 && spk.some((s) => s.role !== "unknown") && (
              <button className="quiet small-btn" onClick={swap}>Swap roles</button>
            )}
          </div>
          <ErrorText error={setRole.error} />
        </>
      )}
      <p className="note">
        Speaker labels only separate the voices in this recording. They do not identify who a person is, and SPEAKER_00 is not always the agent. Listen and set the roles yourself.
      </p>
    </section>
  );
}

function JobHistory({ call }: { call: CallDetail }) {
  if (call.jobs.length === 0) return null;
  return (
    <details className="card history">
      <summary>Processing history ({call.jobs.length})</summary>
      <table>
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
                    ? String(j.config.analysis?.model ?? "–")
                    : `${String(j.config.asr?.backend)} · ${String(j.config.asr?.model)} · lang ${String(j.config.asr?.language)}`}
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
      </table>
    </details>
  );
}

// --- Conversation analysis ----------------------------------------------------------------------

function Overview({ call, jump }: { call: CallDetail; jump: (idx: number) => void }) {
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["call", call.id] });
    qc.invalidateQueries({ queryKey: ["calls"] });
  };
  const analyze = useMutation({ mutationFn: () => api.analyze(call.id), onSettled: refresh });
  const retry = useMutation({ mutationFn: api.retry, onSettled: refresh });
  const cancel = useMutation({ mutationFn: api.cancel, onSettled: refresh });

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
      <div className="overview-grid">
        <div className="overview-main">
          <div className="section-head">
            <h2>Summary</h2>
            {r && <span className={`badge ${resolutionTone(r.resolution_status)}`}>{RESOLUTION_LABEL[r.resolution_status]}</span>}
          </div>
          {running && (
            <p className="muted"><span className="spinner" /> {aj.status === "queued" ? "Waiting to analyse the conversation…" : `Analysing the conversation with ${String(aj.config.analysis?.model ?? "the local model")}…`}
              {!aj.cancel_requested && <button className="link" onClick={() => cancel.mutate(aj.id)}>Cancel</button>}</p>
          )}
          {failed && (
            <div className="banner error">
              Analysis failed: {aj.error}
              <div className="row" style={{ marginTop: 8 }}><button onClick={() => retry.mutate(aj.id)} disabled={retry.isPending}>Retry analysis</button></div>
            </div>
          )}
          {skipped && <p className="muted">{String(aj.result_meta?.skipped)}</p>}
          {a?.stale && !running && (
            <div className="banner">
              Speaker roles or line speakers changed after this analysis, so it may describe the wrong person.{" "}
              <button className="link" onClick={() => analyze.mutate()} disabled={busy}>Analyse again</button>
            </div>
          )}
          {!a && !running && !failed && !skipped && (
            <p className="muted">This call hasn't been analysed yet. <button className="link" onClick={() => analyze.mutate()} disabled={busy}>Analyse now</button></p>
          )}
          {r && (
            <>
              <p className="summary">{r.summary ?? <span className="muted">No summary.</span>}</p>
              <dl className="facts">
                <Fact label="Customer intent" st={r.customer_intent} jump={jump} segs={call.segments} />
                <Fact label="Reason for calling" st={r.reason_for_contact} jump={jump} segs={call.segments} />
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
        </div>
      )}
      {a && (
        <p className="note">
          AI-generated by {a.model} on this computer, {dateTime(a.created_at)}. Check it against the recording: click a time to hear that moment.{" "}
          {!a.stale && <button className="link" onClick={() => analyze.mutate()} disabled={busy}>Analyse again</button>}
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
  const [pick, setPick] = useState<number | "">("");
  const available = (cards.data ?? []).filter((sc) => sc.version_id);
  const transcribing = isActive(call.status);

  if (call.qa.length === 0 && available.length === 0) {
    return (
      <section className="card qa">
        <div className="card-head compact"><h2>Quality score</h2></div>
        <p className="muted">No scorecards yet. <Link to="/settings/scorecards">Create one in Settings</Link> to have the AI score calls against your own criteria.</p>
      </section>
    );
  }
  return (
    <section className="card qa" aria-label="Quality scores">
      <div className="section-head">
        <h2>Quality score</h2>
        {available.length > 0 && (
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
  const ev = q.evaluation;
  const job = q.job;
  const running = job && isActive(job.status);
  const failed = job?.status === "failed" && (!ev || job.id > ev.job_id);
  const s = ev?.score;
  const overridden = ev && ev.items.some((i) => i.override);

  return (
    <div className="qa-card">
      <div className="qa-head">
        <div>
          <h3>{q.scorecard_name}{ev && <span className="muted small"> · version {ev.version}</span>}{q.archived && <span className="tag">removed</span>}</h3>
          {s && (
            <p className="muted small">
              {s.points} of {s.max} points · judged criteria cover {Math.round(s.coverage_pct)}% of the scorecard's weight
              {s.counts.not_applicable > 0 && ` · ${s.counts.not_applicable} not applicable`}
              {s.counts.uncertain > 0 && ` · ${s.counts.uncertain} uncertain`}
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
        {!job.cancel_requested && <button className="link" onClick={() => cancel.mutate(job.id)}>Cancel</button>}</p>}
      {failed && (
        <div className="banner error">Scoring failed: {job.error}
          <div className="row" style={{ marginTop: 8 }}><button onClick={() => retry.mutate(job.id)} disabled={retry.isPending}>Retry</button></div>
        </div>
      )}
      {ev?.stale && !running && <div className="banner">Speaker roles or line speakers changed after this was scored, so it may judge the wrong person. <button className="link" onClick={onRescore} disabled={rescoreDisabled}>Score again</button></div>}
      {s && s.pct == null && <p className="muted small">None of the criteria could be judged on this call, so there is no score.</p>}
      {ev && (
        <>
          <ul className="qa-items">
            {ev.items.map((it) => <QaItem key={it.id} it={it} segs={call.segments} jump={jump} callId={call.id} />)}
          </ul>
          <p className="note">
            AI-scored by {ev.model} on this computer, {dateTime(ev.created_at)}. Points are calculated from each criterion's status: pass = full weight, partial = half, fail = 0; not applicable and uncertain are left out.{" "}
            {!ev.stale && <button className="link" onClick={onRescore} disabled={rescoreDisabled || !!running}>Score again</button>}
          </p>
        </>
      )}
      <ErrorText error={retry.error || cancel.error} />
    </div>
  );
}

const CONF_LABEL = { high: "high confidence", medium: "medium confidence", low: "low confidence" };

function QaItem({ it, segs, jump, callId }: { it: EvalItem; segs: Segment[]; jump: (i: number) => void; callId: number }) {
  const [open, setOpen] = useState(false);
  return (
    <li className={`qa-item ${it.override ? "overridden" : ""}`}>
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
          <span className="quote-text" dir="auto" lang="ur">“{it.quote}”</span>
        </button>
      )}
      {it.evidence.length > 1 && <Evidence ev={it.evidence.slice(1)} segs={segs} jump={jump} />}
      {it.override && (
        <p className="override-note">
          Reviewer changed the AI's <em>{QA_LABEL[it.ai.status]}</em> to <strong>{QA_LABEL[it.override.status]}</strong>
          {it.override.score != null && ` (${it.override.score} points)`}: {it.override.reason} <span className="muted">· {dateTime(it.override.at)}</span>
        </p>
      )}
      {open ? <OverrideForm it={it} callId={callId} onClose={() => setOpen(false)} /> : (
        <button className="link small" onClick={() => setOpen(true)}>{it.override ? "Change review" : "Override"}</button>
      )}
    </li>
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
