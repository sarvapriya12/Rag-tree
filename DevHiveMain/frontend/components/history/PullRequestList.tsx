"use client";

import type { PullRequest } from "@/types";

/** Open pull requests, read only. DevHive never opens or merges one; "View on GitHub" is where that happens. */
export default function PullRequestList({ pulls }: { pulls: PullRequest[] }) {
  if (!pulls.length) return null;
  return <section className="history-section" aria-labelledby="history-pulls">
    <h2 id="history-pulls">Open pull requests <span className="count-badge">{pulls.length}</span></h2>
    <ul className="history-pulls">{pulls.map(pull => <li key={pull.number}>
      <div>
        <strong>#{pull.number} {pull.title}</strong>
        <small>{pull.author} · <code>{pull.head}</code> → <code>{pull.base}</code></small>
      </div>
      {pull.url && <a className="text-link" href={pull.url} target="_blank" rel="noreferrer">
        View on GitHub<span className="sr-only"> (opens in a new tab): pull request #{pull.number}</span></a>}
    </li>)}</ul>
  </section>;
}
