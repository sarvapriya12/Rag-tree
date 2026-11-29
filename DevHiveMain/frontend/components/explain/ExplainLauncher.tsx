"use client";

import { useEffect, useId, useState } from "react";
import { api } from "@/lib/api";
import { minutesText } from "@/lib/explain";
import { message } from "@/lib/format";
import type { RunEstimate, RunStart } from "@/types";

/** One line saying what a run would do: the files, the steps and the time, from the estimate (which makes no model call). */
export function estimateText(estimate: RunEstimate): string {
  const parts = [`${estimate.files.toLocaleString()} file${estimate.files === 1 ? "" : "s"} to read`];
  if (estimate.limited) parts[0] = `The first ${estimate.files.toLocaleString()} of ${estimate.of.toLocaleString()} files`;
  if (estimate.reused) parts.push(`${estimate.reused.toLocaleString()} explained before and reused`);
  if (estimate.skipped) parts.push(`${estimate.skipped.toLocaleString()} left out (look like secrets or are not indexed)`);
  parts.push(`${estimate.steps.toLocaleString()} AI step${estimate.steps === 1 ? "" : "s"}`);
  const route = estimate.routes[0];
  if (estimate.steps) parts.push(`${minutesText(estimate.minutes)}${route ? ` on ${route.label}` : ""}`);
  if (estimate.tokens) parts.push(`about ${estimate.tokens.toLocaleString()} tokens`);
  return parts.join(" · ");
}

/** Explain this code: choose the whole repository or one folder, see what it would cost, then start. The estimate is
 *  asked for as soon as the choice changes. A reason it cannot start (no AI set up, a workspace that sends nothing out,
 *  today's budget used) is said in words and turns Start off. */
export default function ExplainLauncher({ repoId, branch, folders, scope, onScope, onStarted }: {
  repoId: string; branch: string; folders: string[]; scope: string[];
  onScope: (scope: string[]) => void; onStarted: (start: RunStart) => void;
}) {
  const id = useId();
  const [estimate, setEstimate] = useState<RunEstimate | null>(null);
  const [problem, setProblem] = useState("");
  const [starting, setStarting] = useState(false);
  const [startProblem, setStartProblem] = useState("");
  const key = scope.join("\n");

  useEffect(() => {
    let active = true;
    setEstimate(null); setProblem(""); setStartProblem("");
    api<RunEstimate>(`/repositories/${repoId}/explain-runs/estimate`, "POST", { branch, scope: key ? key.split("\n") : [] })
      .then(found => { if (active) setEstimate(found); })
      .catch(error => { if (active) setProblem(message(error, "Could not work out the cost.")); });
    return () => { active = false; };
  }, [repoId, branch, key]);

  async function start() {
    setStarting(true); setStartProblem("");
    try { onStarted(await api<RunStart>(`/repositories/${repoId}/explain-runs`, "POST", { branch, scope })); }
    catch (error) { setStartProblem(message(error, "Could not start.")); }
    finally { setStarting(false); }
  }

  const blocked = estimate?.blocked ?? null;
  const choice = scope.length === 1 && folders.includes(scope[0]) ? scope[0] : scope.length ? "__custom__" : "";
  return <div className="launcher">
    <p className="guide__note">DevHive reads each file in turn, saves a note for it, then explains how the parts fit together. It keeps going if you leave this page.</p>
    <div className="launcher__row">
      <label htmlFor={`${id}-scope`}>What to explain</label>
      <select id={`${id}-scope`} value={choice} onChange={event => onScope(event.target.value && event.target.value !== "__custom__" ? [event.target.value] : [])}>
        <option value="">The whole repository</option>
        {folders.map(folder => <option key={folder} value={folder}>{folder}</option>)}
        {choice === "__custom__" && <option value="__custom__">{scope.join(", ")}</option>}
      </select>
    </div>
    <div className="launcher__estimate" role="status" aria-live="polite">
      {problem ? <span className="run__note--error">{problem}</span>
        : !estimate ? <><span className="spinner" aria-hidden="true" /> Working out what this would cost…</>
        : blocked ? <span className="launcher__blocked">{blocked.message}</span>
        : <span>{estimateText(estimate)}.</span>}
    </div>
    {estimate && !blocked && (estimate.quota_left !== null || estimate.cap_left !== null) && <p className="guide__note">
      {estimate.quota_left !== null && `${estimate.quota_left.toLocaleString()} AI requests are left today. `}
      {estimate.cap_left !== null && `${estimate.cap_left.toLocaleString()} tokens are left in this workspace's daily budget.`}</p>}
    {startProblem && <p className="run__note--error" role="alert">{startProblem}</p>}
    <div className="launcher__actions">
      <button type="button" className="button button-primary" disabled={!estimate || Boolean(blocked) || starting} onClick={() => void start()}>
        {starting ? "Starting…" : "Start"}</button>
    </div>
  </div>;
}
