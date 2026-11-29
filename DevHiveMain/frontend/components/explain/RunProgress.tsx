"use client";

import { useEffect, useMemo, useState } from "react";
import { isFinished, isWorking, minutesText, REASON_TEXT, readCount, secondsText, STATUS_TEXT, stepCount, stepText } from "@/lib/explain";
import { asDate } from "@/lib/query";
import type { ExplainRun } from "@/types";

/** Seconds until `at` (0 when it has passed or there is none), counted down once a second. */
function useCountdown(at: string | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!at) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [at]);
  return at ? Math.max(0, Math.ceil((asDate(at).getTime() - now) / 1000)) : 0;
}

/** What a run is doing now: the step, a bar, the time left or the wait, and the buttons that act on it. Progress is
 *  also announced politely (on a change of state and at every tenth of the bar), so a screen reader is not read each step. */
export default function RunProgress({ run, reconnecting, busy, problem, onCancel, onResume }: {
  run: ExplainRun; reconnecting: boolean; busy: boolean; problem: string;
  onCancel: () => void; onResume: (replan: boolean) => void;
}) {
  const finished = isFinished(run.status);
  const working = isWorking(run.status);
  const { percent, eta_seconds: eta } = run.progress;
  const { at, of } = stepCount(run);
  const retry = useCountdown(run.status === "waiting" || run.status === "paused" ? run.not_before : null);
  const restart = run.status_reason === "index_changed";
  const canResume = run.can_manage && (run.status === "paused" || run.status === "waiting" ||
    (run.status === "failed" && run.status_reason !== "access_revoked"));
  const canCancel = run.can_manage && !finished && !run.cancel_requested;
  const headline = run.status === "running" || run.status === "synthesizing" ? stepText(run) : STATUS_TEXT[run.status];

  const announcement = useMemo(() => {
    const bucket = Math.floor(percent / 10) * 10;
    return finished ? STATUS_TEXT[run.status] : `${headline}. ${bucket}% done.`;
  }, [finished, headline, percent, run.status]);

  return <section className={`run run--${run.status}`} aria-label={run.mode === "walkthrough" ? "Progress of the walkthrough" : "Progress of the explanation"}>
    <div className="run__head">
      <p className="run__title">{headline}</p>
      <div className="run__actions">
        {canResume && <button type="button" className="mini-button" disabled={busy} onClick={() => onResume(restart)}>
          {restart ? "Restart on the new commit" : run.status === "failed" ? "Try again" : run.status === "waiting" ? "Try now" : "Resume"}</button>}
        {canCancel && <button type="button" className="text-button danger" disabled={busy} onClick={onCancel}>Cancel</button>}
      </div>
    </div>
    {!finished && <div className="run__bar" role="progressbar" aria-label="Progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}
      aria-valuetext={`${percent}%, step ${at} of ${of}`}><i style={{ width: `${percent}%` }} /></div>}
    <p className="run__meta">
      {working && run.status !== "queued" && <>Step {at} of {of}{eta !== null && eta > 0 ? ` · ${secondsText(eta)} left` : ""} · </>}
      {readCount(run)} of {run.progress.files_total} files read
      {run.progress.files_reused > 0 && ` (${run.progress.files_reused} reused)`}
      {run.progress.files_failed > 0 && ` · ${run.progress.files_failed} failed`}
      {run.status === "queued" && run.estimate.minutes ? ` · ${minutesText(run.estimate.minutes)} in all` : ""}
    </p>
    {run.cancel_requested && !finished && <p className="run__note">Stopping after the step in progress…</p>}
    {(run.status === "waiting" || run.status === "paused") && <p className="run__note run__note--wait">
      {run.wait_reason || (run.status_reason ? REASON_TEXT[run.status_reason] : "")}
      {retry > 0 && <> Trying again in {secondsText(retry)}.</>}</p>}
    {finished && run.status !== "done" && <p className="run__note">
      {run.status_reason ? REASON_TEXT[run.status_reason] : run.error || (run.status === "cancelled" ? "Stopped before it finished. What was read is kept below." : "")}</p>}
    {reconnecting && <p className="run__note run__note--wait" role="status">Reconnecting… The run keeps going on the server.</p>}
    {problem && <p className="run__note run__note--error" role="alert">{problem}</p>}
    <p className="sr-only" role="status" aria-live="polite">{announcement}</p>
  </section>;
}
