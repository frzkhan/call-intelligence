import type { JobStatus, Role } from "./api";

export const STAGE_LABEL: Record<string, string> = {
  not_processed: "Not processed",
  queued: "Queued",
  validating: "Checking file",
  preparing_audio: "Preparing audio",
  transcribing: "Transcribing",
  diarizing: "Separating speakers",
  aligning: "Aligning",
  analyzing: "Analyzing",
  evaluating: "Scoring",
  completed: "Ready",
  failed: "Failed",
  cancelled: "Cancelled",
};

export const ACTIVE: string[] = ["queued", "validating", "preparing_audio", "transcribing", "diarizing", "aligning", "analyzing", "evaluating"];
export const isActive = (s: JobStatus | string) => ACTIVE.includes(s);

export function clock(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds)) return "–";
  const s = Math.max(0, seconds);
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, "0")}`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

export const ROLE_LABEL: Record<Role, string> = { agent: "Agent", customer: "Customer", other: "Other", unknown: "Unassigned" };

// Speaker colours are by diarization label so they stay stable while roles change.
const PALETTE = ["var(--spk-1)", "var(--spk-2)", "var(--spk-3)", "var(--spk-4)", "var(--spk-5)"];
export const speakerColor = (index: number) => PALETTE[index % PALETTE.length];

export const RESOLUTION_LABEL: Record<string, string> = {
  resolved: "Resolved",
  partially_resolved: "Partly resolved",
  unresolved: "Unresolved",
  unknown: "Outcome unclear",
  not_applicable: "No issue raised",
};
export const resolutionTone = (r: string | null | undefined) =>
  r === "resolved" ? "ok" : r === "unresolved" ? "bad" : r === "partially_resolved" ? "warn" : "muted";

export const QA_LABEL: Record<string, string> = {
  pass: "Pass", partial: "Partly", fail: "Fail", not_applicable: "Doesn't apply", uncertain: "Can't tell",
};
export const qaTone = (s: string) => (s === "pass" ? "ok" : s === "fail" ? "bad" : s === "partial" ? "warn" : "muted");
export const scoreTone = (pct: number | null | undefined) =>
  pct == null ? "muted" : pct >= 80 ? "ok" : pct >= 60 ? "warn" : "bad";

/** Diarization labels (SPEAKER_00) as people read them (Speaker 1). The raw label stays available as a tooltip. */
export function voiceName(label: string): string {
  const m = /^SPEAKER_(\d+)$/.exec(label);
  return m ? `Speaker ${Number(m[1]) + 1}` : label;
}

/** Urdu script gets the Nastaliq face and taller lines; Latin text (English, Roman Urdu) stays in the UI font. */
export function scriptLang(text: string | null | undefined): string | undefined {
  return text && /[\u0600-\u06FF]/.test(text) ? "ur" : undefined;
}
