"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

type Toast = { id: number; tone: "ok" | "error"; text: string };
type Notify = { ok: (text: string) => void; error: (text: string) => void };

const NotifyContext = createContext<Notify>({ ok: () => undefined, error: () => undefined });

function ToastItem({ toast, onDismiss }: { toast: Toast; onDismiss: (id: number) => void }) {
  const [paused, setPaused] = useState(false);
  // A success fades on its own, but never while it is being read (hovered or focused) and never faster than it can
  // be read. An error stays until it is closed.
  useEffect(() => {
    if (toast.tone !== "ok" || paused) return;
    const timer = window.setTimeout(() => onDismiss(toast.id), Math.max(7000, toast.text.length * 80));
    return () => window.clearTimeout(timer);
  }, [paused, toast, onDismiss]);
  return <div className={`toast toast--${toast.tone}`}
    onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}
    onFocus={() => setPaused(true)} onBlur={() => setPaused(false)}>
    <span>{toast.text}</span>
    <button type="button" onClick={() => onDismiss(toast.id)} aria-label="Dismiss notification"><span aria-hidden="true">×</span></button>
  </div>;
}

/** One place for "saved" and "failed" messages: they stack at the top corner instead of pushing the page down.
 *  Two live regions that are always on the page (polite for successes, assertive for errors) so a message is
 *  announced once, and never covers the box people type in. */
export function NotifyProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const next = useRef(1);
  const dismiss = useCallback((id: number) => setToasts(rows => rows.filter(row => row.id !== id)), []);
  const push = useCallback((tone: Toast["tone"], text: string) => {
    const id = next.current++;
    setToasts(rows => [...rows.slice(-3), { id, tone, text }]);
  }, []);
  const value = useMemo<Notify>(() => ({ ok: text => push("ok", text), error: text => push("error", text) }), [push]);
  return <NotifyContext.Provider value={value}>
    {children}
    <div className="toasts">
      <div role="status">{toasts.filter(toast => toast.tone === "ok").map(toast => <ToastItem key={toast.id} toast={toast} onDismiss={dismiss} />)}</div>
      <div role="alert">{toasts.filter(toast => toast.tone === "error").map(toast => <ToastItem key={toast.id} toast={toast} onDismiss={dismiss} />)}</div>
    </div>
  </NotifyContext.Provider>;
}

export function useNotify() {
  return useContext(NotifyContext);
}

/** `run(work, "Saved.")` shows the busy state, then the success message, or the error from the server. */
export function useAction() {
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async <T,>(work: () => Promise<T>, success?: string): Promise<T | undefined> => {
    setBusy(true);
    try {
      const result = await work();
      if (success) notify.ok(success);
      return result;
    } catch (problem) {
      notify.error(problem instanceof Error ? problem.message : "Something went wrong");
      return undefined;
    } finally { setBusy(false); }
  }, [notify]);
  return { busy, run };
}
