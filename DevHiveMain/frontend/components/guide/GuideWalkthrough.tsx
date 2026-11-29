"use client";

import RunAnswer from "@/components/explain/RunAnswer";
import RunFiles from "@/components/explain/RunFiles";
import RunProgress from "@/components/explain/RunProgress";
import { isFinished, readCount, scopeText } from "@/lib/explain";
import type { ExplainRun } from "@/types";

/** The walkthrough being shown: its progress while it runs, then the explanation and the note on every file. The run lives
 *  on the server, so leaving the page does not stop it. "Hide" only stops showing it here; the run stays in Walkthroughs. */
export default function GuideWalkthrough({ run, gone, reconnecting, busy, problem, onCancel, onResume, onHide, onOpenFile }: {
  run: ExplainRun | null; gone: string; reconnecting: boolean; busy: boolean; problem: string;
  onCancel: () => void; onResume: (replan: boolean) => void; onHide: () => void;
  onOpenFile: (path: string, range?: { start: number; end: number } | null) => void;
}) {
  if (gone) return <div className="walk"><p className="run__note">{gone}</p>
    <button type="button" className="mini-button" onClick={onHide}>Close</button></div>;
  if (!run) return <p className="muted" role="status"><span className="spinner" aria-hidden="true" /> Opening the walkthrough…</p>;
  const finished = isFinished(run.status);
  const files = run.files.length;
  return <div className="walk">
    <div className="walk__head">
      <h3 id="guide-walkthrough" tabIndex={-1}>Walkthrough of {scopeText(run.scope)}</h3>
      <button type="button" className="text-button" onClick={onHide}>Hide</button>
    </div>
    {run.status !== "done" && <RunProgress run={run} reconnecting={reconnecting} busy={busy} problem={problem}
      onCancel={onCancel} onResume={onResume} />}
    {run.answer && <RunAnswer run={run} onOpenFile={onOpenFile} />}
    {files > 0 && <details className="walk__files" open={finished && run.status !== "cancelled" ? true : undefined}>
      <summary>{finished ? `File by file (${files})` : `Show what has been read so far (${readCount(run)} files)`}</summary>
      <RunFiles files={run.files} onOpenFile={onOpenFile} />
    </details>}
  </div>;
}
