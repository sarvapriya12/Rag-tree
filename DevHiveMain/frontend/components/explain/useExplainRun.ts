"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { isFinished } from "@/lib/explain";
import { message } from "@/lib/format";
import type { ExplainRun } from "@/types";

const FAST_MS = 2000;   // while the worker is on it
const SLOW_MS = 6000;   // waiting, paused, hidden, or the connection is down

/** The run as it stands plus what changed since: files and steps are matched by path and step number. */
function merge(have: ExplainRun | null, view: ExplainRun): ExplainRun {
  if (!have || have.id !== view.id) return view;
  const files = new Map(have.files.map(file => [file.path, file]));
  for (const file of view.files) files.set(file.path, { ...files.get(file.path), ...file });
  const parts = new Map(have.parts.map(part => [part.seq, part]));
  for (const part of view.parts) parts.set(part.seq, part);
  return { ...view, files: [...files.values()].sort((a, b) => a.seq - b.seq), parts: [...parts.values()].sort((a, b) => a.seq - b.seq) };
}

/**
 * Follows one explain run: asks for what changed since the last answer (`after_rev`) every 2 s while it works and every
 * 6 s while it waits, is paused or the tab is hidden, and stops once it is finished. A failed request shows "Reconnecting"
 * and tries again; it never cancels anything, and leaving the page leaves the run going on the server.
 * `cancel`, `resume` and `remove` act on the run; `problem` holds the sentence for one that failed.
 */
export function useExplainRun(repoId: string, runId: string | null) {
  const [run, setRun] = useState<ExplainRun | null>(null);
  const [gone, setGone] = useState("");
  const [reconnecting, setReconnecting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [kick, setKick] = useState(0);
  const have = useRef<ExplainRun | null>(null);
  const following = useRef<string | null>(null);

  useEffect(() => {
    if (following.current !== runId) { following.current = runId; have.current = null; setRun(null); setGone(""); setProblem(""); setReconnecting(false); }
    if (!runId) return;
    let alive = true;
    let timer: number | undefined;
    const base = `/repositories/${repoId}/explain-runs/${runId}`;

    async function poll() {
      let next = FAST_MS;
      try {
        const before = have.current;
        const view = await api<ExplainRun>(before ? `${base}?after_rev=${before.rev}` : base);
        if (!alive) return;
        setReconnecting(false);
        const moved = before !== null && view.head_sha !== before.head_sha;   // planned again on a new commit: read it all again
        have.current = moved ? null : merge(before, view);
        setRun(have.current ?? view);
        if (isFinished(view.status)) return;
        next = moved ? 0 : view.status === "waiting" || view.status === "paused" || document.visibilityState === "hidden" ? SLOW_MS : FAST_MS;
      } catch (error) {
        if (!alive) return;
        if (error instanceof ApiError && (error.status === 404 || error.status === 403)) {
          setGone(error.status === 404 ? "This run no longer exists." : "You can no longer open this run.");
          return;
        }
        setReconnecting(true);
        next = SLOW_MS;
      }
      timer = window.setTimeout(() => void poll(), next);
    }
    const onVisible = () => { if (document.visibilityState === "visible") { window.clearTimeout(timer); void poll(); } };
    document.addEventListener("visibilitychange", onVisible);
    void poll();
    return () => { alive = false; window.clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [repoId, runId, kick]);

  const act = useCallback(async (call: () => Promise<unknown>, fallback: string) => {
    setBusy(true); setProblem("");
    try { await call(); setKick(value => value + 1); return true; }
    catch (error) { setProblem(message(error, fallback)); return false; }
    finally { setBusy(false); }
  }, []);
  const base = `/repositories/${repoId}/explain-runs/${runId}`;
  const cancel = useCallback(() => act(() => api(`${base}/cancel`, "POST"), "Could not cancel."), [act, base]);
  /** `replan` starts again on the newest commit, reusing what has not changed. */
  const resume = useCallback((replan = false) => act(() => api(`${base}/resume`, "POST", { replan }), "Could not resume."), [act, base]);
  const remove = useCallback(() => act(() => api(`${base}`, "DELETE"), "Could not delete the run."), [act, base]);

  return { run: runId ? run : null, gone: runId ? gone : "", reconnecting, busy, problem, cancel, resume, remove, refresh: () => setKick(value => value + 1) };
}
