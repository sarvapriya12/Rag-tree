"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { ago, count } from "@/lib/format";
import type { RepositoryState } from "@/lib/repository";
import type { SyncStatus } from "@/types";

const STAGE: Record<string, string> = { commits: "reading commits", files: "indexing files", saving: "saving" };
const REASON: Record<string, string> = {
  file_cap: "The repository has more files than the indexing limit.",
  tree_truncated: "GitHub returned only part of the file list.",
  unreadable: "Some files could not be read.",
};

/** What the last sync left behind, as one line of text. The words carry the state; the dot and icon only repeat it. */
function Line({ status, behind }: { status: SyncStatus; behind: boolean }) {
  const { coverage } = status;
  const when = ago(status.last_success_at ?? status.finished_at);
  let body: ReactNode;
  let tone = "ok";
  if (status.state === "running") {
    body = <>Syncing…{status.stage ? ` ${STAGE[status.stage]}` : ""}</>;
    tone = "running";
  } else if (status.state === "never") {
    body = "Not synced yet"; tone = "idle";
  } else if (status.state === "failed") {
    const failed = ago(status.finished_at);
    body = <span title={status.error ?? undefined}>Sync failed{failed ? ` ${failed}` : ""}
      {status.error && <span className="sr-only">: {status.error}</span>}</span>;
    tone = "danger";
  } else if (status.needs_reindex) {
    body = "Needs a re-sync"; tone = "warn";
  } else if (!coverage.known) {
    body = `Indexed${when ? ` ${when}` : ""} · may not cover every file`; tone = "warn";
  } else if (coverage.partial) {
    const of = coverage.eligible_files !== null ? ` of ${coverage.eligible_files.toLocaleString()}` : "";
    const why = coverage.reasons.map(reason => REASON[reason]).filter(Boolean).join(" ");
    body = <span title={why || undefined}>
      <svg className="sync-control__warn" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 3 2.5 20h19z" /><path d="M12 10v5M12 18h.01" /></svg>
      {`Partial: ${(coverage.indexed_files ?? 0).toLocaleString()}${of} files${when ? ` · ${when}` : ""}`}</span>;
    tone = "warn";
  } else {
    body = `Indexed${when ? ` ${when}` : ""}${coverage.indexed_files !== null ? ` · ${count(coverage.indexed_files, "file", "files")}` : ""}`;
  }
  return <span className={`sync-control__text sync-control__text--${tone}`}>
    {tone === "running" ? <span className="spinner" aria-hidden="true" /> : <span className="sync-control__dot" aria-hidden="true" />}
    <span>{body}{behind && status.state !== "running" && <strong className="sync-control__behind"> · New commits on GitHub</strong>}</span>
  </span>;
}

/** Sync state, and the button that starts a sync. The visible line is not a live region (it would announce "5 min
 *  ago" turning into "6 min ago"); a separate hidden one says only when a sync starts, finishes or fails. */
export default function SyncControl({ repo }: { repo: RepositoryState }) {
  const { status, freshness, access, syncing, sync } = repo;
  const [said, setSaid] = useState("");
  const before = useRef<boolean | null>(null);
  const [, tick] = useState(0);
  // "Indexed 5 min ago" keeps ageing while the page stays open (visibly only: it is not announced).
  useEffect(() => { const timer = window.setInterval(() => tick(value => value + 1), 60_000); return () => window.clearInterval(timer); }, []);

  // The first status that arrives is the starting point; only changes after it are said.
  useEffect(() => {
    if (!status) { before.current = null; return; }
    const was = before.current;
    before.current = syncing;
    if (was === null || was === syncing) return;
    if (syncing) setSaid("Sync started.");
    else if (status.state === "failed") setSaid(`Sync failed: ${status.error ?? "unknown error"}`);
    else setSaid("Sync finished.");
  }, [status, syncing]);

  const known = Object.keys(access).length > 0;
  return <div className="sync-control">
    {status && <Line status={status} behind={freshness?.behind === true} />}
    {known && (access.sync_repository
      ? <button type="button" className="button button-secondary sync-control__button" disabled={syncing} onClick={() => void sync()}>Sync</button>
      : <span className="sync-control__readonly">Read only</span>)}
    <span className="sr-only" role="status">{said}</span>
  </div>;
}
