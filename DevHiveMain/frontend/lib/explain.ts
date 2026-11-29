import type { ExplainFileStatus, ExplainRun, RunReason, RunStatus } from "@/types";

/** Counts toward the two runs a person may have going at once. */
export const ACTIVE: RunStatus[] = ["queued", "planning", "running", "synthesizing", "waiting"];
/** The worker is on it right now (a waiting or paused run is not). */
export const WORKING: RunStatus[] = ["queued", "planning", "running", "synthesizing"];
export const FINISHED: RunStatus[] = ["done", "partial", "failed", "cancelled"];

export const isFinished = (status: RunStatus) => FINISHED.includes(status);
export const isWorking = (status: RunStatus) => WORKING.includes(status);

export const STATUS_TEXT: Record<RunStatus, string> = {
  queued: "Waiting to start", planning: "Choosing the files", running: "Reading files", synthesizing: "Writing the answer",
  waiting: "Waiting", paused: "Paused", done: "Done", partial: "Finished, with gaps", failed: "Stopped", cancelled: "Cancelled",
};

export const REASON_TEXT: Record<RunReason, string> = {
  rate_limited: "The AI provider's limit was reached.",
  daily_quota: "The provider's daily request limit is used up. This continues after midnight UTC.",
  budget_reached: "This workspace has used its daily AI budget. This continues after midnight UTC.",
  workspace_off: "This workspace no longer sends code to outside AI.",
  not_configured: "No AI provider is set up. Add a key on the Account page.",
  index_changed: "The code changed since this started.",
  access_revoked: "You no longer have access to this repository.",
  interrupted: "The server restarted too many times while this ran.",
  error: "Something went wrong.",
};

export const FILE_STATUS_TEXT: Record<ExplainFileStatus, string> = {
  pending: "Not read yet", done: "Read", reused: "Reused", failed: "Failed", skipped: "Left out",
};
export const SKIP_TEXT = { secret_path: "looks like a secret file", secret_value: "contains a secret", not_indexed: "not indexed" } as const;

/** "under a minute", "about 4 min", "about 1 h 10 min". */
export function minutesText(minutes: number): string {
  if (minutes < 1) return "under a minute";
  const whole = Math.round(minutes);
  if (whole < 60) return `about ${whole} min`;
  const rest = whole % 60;
  return `about ${Math.floor(whole / 60)} h${rest ? ` ${rest} min` : ""}`;
}

export function secondsText(seconds: number): string {
  const whole = Math.max(0, Math.round(seconds));
  return whole < 90 ? `${whole} s` : minutesText(whole / 60);
}

/** "the whole repository", "src", "src and 2 more". */
export function scopeText(scope: string[]): string {
  if (!scope.length) return "the whole repository";
  return scope.length === 1 ? scope[0] : `${scope[0]} and ${scope.length - 1} more`;
}

/** What the worker does next, in a few words: "Reading 3 files in src", "Writing the final answer". */
export function stepText(run: ExplainRun): string {
  const current = run.progress.current;
  if (!current) return STATUS_TEXT[run.status];
  const place = current.group && current.group !== "(final)" && current.group !== "(merged)" ? ` in ${current.group}` : "";
  if (current.kind === "reduce") return current.group === "(final)" ? "Writing the final answer" : `Summarising${place ? place.replace(" in", "") : " the notes"}`;
  if (current.kind === "segment") return `Reading part ${current.segment_index + 1} of ${current.segment_count} of ${current.files[0] ?? "a large file"}`;
  const files = current.files.length;
  return `Reading ${files} file${files === 1 ? "" : "s"}${place}`;
}

/** "step 3 of 12" from the settled steps; never past the total. */
export function stepCount(run: ExplainRun): { at: number; of: number } {
  const of = Math.max(run.progress.parts_total, run.estimate.steps ?? 0, 1);
  return { at: Math.min(of, run.progress.parts_done + run.progress.parts_failed + 1), of };
}

/** Files that have a note to show, or are worth listing, by folder. */
export function readCount(run: ExplainRun): number {
  return run.progress.files_done + run.progress.files_reused;
}
