"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { EmptyState } from "@/components/common/Status";
import { coverageLine, type GuideWithCoverage } from "@/components/guide/types";

/** The guide itself: what the repository is, the files to read first, how to have it explained, and what each folder is for.
 *  `explain` is the launcher and the walkthrough; `onExplainFolder` chooses a folder for it. */
export default function GuideBody({ guide, projectId, repoId, branch, canSync, syncing, onSync, onOpenFile, stale, explain, onExplainFolder }: {
  guide: GuideWithCoverage; projectId: string; repoId: string; branch: string;
  canSync: boolean; syncing: boolean; onSync: () => void; onOpenFile: (path: string) => void;
  explain: ReactNode; onExplainFolder: (folder: string) => void;
  stale: string | null;  // a quiet note when the index is older than the code or the software, else null
}) {
  const syncButton = canSync && <button type="button" className="button button-primary" disabled={syncing} onClick={onSync}>
    {syncing ? "Syncing…" : `Sync ${branch}`}</button>;
  if (!guide.available) return <EmptyState title="No guide yet." action={syncButton || undefined}>
    It is written when the branch is synced.</EmptyState>;

  const partial = coverageLine(guide.coverage, branch);
  return <div className="guide">
    <section className="guide__section" aria-labelledby="guide-what">
      <h2 id="guide-what" tabIndex={-1}>What this is</h2>
      <p className="guide__text">{guide.overview}</p>
      <p className="guide__note">
        {guide.source === "ai" ? "Written by an AI model from the code index."
          : "Taken from the code itself; an AI-written version replaces it after a sync when AI summaries are allowed."}
      </p>
      {partial && <p className="guide__note">{partial}</p>}
      {stale && <p className="guide__note">{stale}</p>}
    </section>

    {guide.reading_order.length > 0 && <section className="guide__section" aria-labelledby="guide-start">
      <h2 id="guide-start" tabIndex={-1}>Start here</h2>
      <p className="guide__note">The files that matter most, in the order to read them.</p>
      <ol className="guide__reading">{guide.reading_order.map(item => <li key={item.path}>
        <button type="button" className="review-file-link" onClick={() => onOpenFile(item.path)}>{item.path}</button>
        {item.reason && <span>{item.reason}</span>}</li>)}</ol>
    </section>}

    <section className="guide__section" aria-labelledby="guide-explain">
      <h2 id="guide-explain" tabIndex={-1}>Explain this code</h2>
      {explain}
    </section>

    {guide.folders.length > 0 && <section className="guide__section" aria-labelledby="guide-folders">
      <h2 id="guide-folders" tabIndex={-1}>What each folder is for</h2>
      <ul className="guide__folders">{guide.folders.map(row => <li className="guide__folder" key={row.folder}>
        <code>{row.folder}</code>
        <p>{row.summary}</p>
        <span className="guide__folder-actions">
        <button type="button" className="text-button" onClick={() => onExplainFolder(row.folder)}>Explain<span className="sr-only"> this folder: {row.folder}</span></button>
        <Link className="text-link" href={`/w/${projectId}/r/${repoId}/ask?scope=${encodeURIComponent(row.folder)}&branch=${encodeURIComponent(branch)}`}>
          Ask about this folder<span className="sr-only">: {row.folder}</span></Link></span></li>)}</ul>
    </section>}
  </div>;
}
