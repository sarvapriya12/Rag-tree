"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { useNotify } from "@/lib/notify";
import { qs } from "@/lib/query";
import { handoverFileName, handoverMarkdown, walkthroughFileName, walkthroughMarkdown } from "@/components/guide/handover";
import type { GuideWithCoverage } from "@/components/guide/types";
import type { ExplainRun, FeedData } from "@/types";

/** Copy the guide as Markdown, or download it as a hand-over document, or (when a walkthrough is open and finished)
 *  download that. "Who knows this code" is read when asked (the authors of the branch's stored commits), so opening the
 *  page does not call for it. */
export default function GuideExport({ repoId, repoName, branch, guide, walkthrough }: {
  repoId: string; repoName: string; branch: string; guide: GuideWithCoverage | null; walkthrough: ExplainRun | null;
}) {
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const ready = Boolean(guide?.available);

  async function build(): Promise<string | null> {
    if (!guide) return null;
    const people = await api<FeedData>(`/repositories/${repoId}/feed${qs({ branch, limit: 1 })}`)
      .then(feed => feed.authors).catch(() => null);
    return handoverMarkdown(repoName, branch, guide, people);
  }
  async function run(action: (text: string) => Promise<void> | void) {
    setBusy(true);
    try { const text = await build(); if (text) await action(text); } finally { setBusy(false); }
  }
  const copy = () => run(async text => {
    try { await navigator.clipboard.writeText(text); notify.ok("Copied as Markdown."); }
    catch { notify.error("Could not copy. Use Download instead."); }
  });
  const save = (text: string, name: string) => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
    link.download = name;
    link.click();
    URL.revokeObjectURL(link.href);
  };
  const download = () => run(text => save(text, handoverFileName(repoName, branch)));
  const hasWalkthrough = Boolean(walkthrough?.answer);

  return <div className="guide-export">
    <p className="muted">A short document for someone new to this code: what it is, where to start, what each folder does, and who to ask.</p>
    <button type="button" className="button button-secondary" disabled={!ready || busy} onClick={() => void copy()}>Copy as Markdown</button>
    <button type="button" className="button button-secondary" disabled={!ready || busy} onClick={() => void download()}>Download hand-over document</button>
    <p className="muted">{hasWalkthrough ? "The walkthrough on this page: the explanation, a note on every file, and what was not covered."
      : "A walkthrough can be downloaded once one has finished: start one under Explain this code."}</p>
    <button type="button" className="button button-secondary" disabled={!walkthrough || !hasWalkthrough}
      onClick={() => walkthrough && save(walkthroughMarkdown(repoName, branch, walkthrough), walkthroughFileName(repoName, branch))}>Download walkthrough</button>
  </div>;
}
