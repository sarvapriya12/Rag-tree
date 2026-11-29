"use client";

import type { ReactNode } from "react";
import { ago, count } from "@/lib/format";
import { asDate } from "@/lib/query";
import type { FeedCommit, FeedData } from "@/types";

/** The filters in words, for the line above the list: "by Alice, touching src, with notes". */
function describe(author: string, path: string, notesOnly: boolean): string {
  return [author && `by ${author}`, path && `touching ${path}`, notesOnly && "with notes"].filter(Boolean).join(", ");
}

/** The commit list: one button per commit, a note marker, and the selected commit's detail right under its row. */
export default function CommitFeed({ feed, branch, author, path, notesOnly, selected, detail, moreBusy, moreError, onSelect, onMore, onClear }: {
  feed: FeedData; branch: string; author: string; path: string; notesOnly: boolean;
  selected: string; detail: ReactNode;
  moreBusy: boolean; moreError: string;
  onSelect: (sha: string) => void; onMore: () => void; onClear: () => void;
}) {
  const words = describe(author, path, notesOnly);
  const loaded = feed.commits.length;
  return <>
    <p className="history-count" aria-live="polite">
      {words ? `${count(feed.total, "imported commit matches", "imported commits match")}: ${words}.` : `${count(feed.total, "commit", "commits")} imported on ${branch}.`}
      {loaded < feed.total && ` Showing ${loaded.toLocaleString()}.`}
    </p>
    {!feed.commits.length
      ? <div className="empty-card"><p>No commits match these filters.</p>
          <div className="empty-card__action"><button type="button" className="text-button" onClick={onClear}>Clear filters</button></div></div>
      : <ol className="history-feed">{feed.commits.map((commit: FeedCommit) => {
          const isSelected = commit.sha === selected;
          return <li key={commit.sha} data-sha={commit.sha}>
            <button type="button" className="history-row" aria-current={isSelected ? "true" : undefined} onClick={() => onSelect(commit.sha)}>
              <span className="history-row__title">{commit.title || "(no message)"}</span>
              <span className="history-row__meta">
                <span>{commit.author}</span>
                <time dateTime={commit.committed_at ?? undefined} title={commit.committed_at ? asDate(commit.committed_at).toLocaleString() : undefined}>
                  {ago(commit.committed_at) ?? "date unknown"}</time>
                <span>{count(commit.files_total, "file", "files")}</span>
                {commit.note && <span className="history-badge">Note</span>}
              </span>
            </button>
            {isSelected && detail}
          </li>;
        })}</ol>}
    {feed.has_more && <div className="history-more">
      <button type="button" className="button button-secondary" disabled={moreBusy} onClick={onMore}>{moreBusy ? "Loading…" : "Load more"}</button>
      {moreError && <p className="error" role="alert">{moreError}</p>}
    </div>}
  </>;
}
