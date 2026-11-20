import type { ReactNode } from "react";
import { AlertCircle } from "lucide-react";
import type { JobStatus } from "./api";
import { STAGE_LABEL, isActive } from "./format";

export function StatusBadge({ status, progress }: { status: JobStatus | "not_processed"; progress?: number | null }) {
  const tone = status === "completed" ? "ok" : status === "failed" ? "bad" : isActive(status) ? "busy" : "muted";
  return (
    <span className={`badge ${tone}`}>
      {isActive(status) && status !== "queued" ? <span className="spinner" aria-hidden /> : <span className="badge-dot" aria-hidden />}
      {STAGE_LABEL[status] ?? status}
      {progress != null && isActive(status) && progress > 0 && progress < 1 && ` ${Math.round(progress * 100)}%`}
    </span>
  );
}

export function ErrorText({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="error-text" role="alert">
      <AlertCircle size={14} aria-hidden /> {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

export function PageHeader({ title, description, actions, eyebrow }: {
  title: ReactNode; description?: ReactNode; actions?: ReactNode; eyebrow?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div className="page-header-text">
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="page-header-actions">{actions}</div>}
    </header>
  );
}
