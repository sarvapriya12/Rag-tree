import type { ReactNode } from "react";

/** The three states every page shares: waiting, failed, and nothing here yet. */
export function Loading({ label }: { label: string }) {
  return <p className="muted" role="status"><span className="spinner" aria-hidden="true" /> {label}</p>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return <section className="empty-card" role="alert">
    <p className="error">{message}</p>
    {onRetry && <button type="button" className="button button-secondary" onClick={onRetry}>Try again</button>}
  </section>;
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <section className="empty-card">
    <h2>{title}</h2>
    {children && <div className="muted">{children}</div>}
    {action && <div className="empty-card__action">{action}</div>}
  </section>;
}
