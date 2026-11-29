import Link from "next/link";
import { ago } from "@/lib/format";
import type { OverviewRepository, SyncStatus } from "@/types";

type State = { text: string; tone: "plain" | "warn" | "danger"; icon?: boolean };

/** The one state line on a card (wording from the plan, section 2.6). */
export function stateOf(status: SyncStatus): State {
  const when = ago(status.last_success_at);
  const then = when ? ` · ${when}` : "";
  if (status.state === "running") return { text: "Syncing…", tone: "plain" };
  if (status.state === "failed") return { text: `Last sync failed ${ago(status.finished_at ?? status.started_at) ?? "recently"}`, tone: "danger" };
  if (status.state === "never") return { text: "Not synced yet", tone: "plain" };
  if (status.needs_reindex) return { text: "Needs a re-sync", tone: "warn" };
  const { coverage } = status;
  if (coverage.known && coverage.partial && coverage.indexed_files !== null && coverage.eligible_files !== null) {
    return { text: `Partial: ${coverage.indexed_files.toLocaleString()} of ${coverage.eligible_files.toLocaleString()} files${then}`, tone: "warn", icon: true };
  }
  if (!coverage.known || coverage.partial) return { text: `Indexed ${when ?? "earlier"} · may not cover every file`, tone: "warn", icon: true };
  const files = coverage.indexed_files === null ? "" : ` · ${coverage.indexed_files.toLocaleString()} ${coverage.indexed_files === 1 ? "file" : "files"}`;
  return { text: `Indexed ${when ?? "earlier"}${files}`, tone: "plain" };
}

function WarningIcon() {
  return <svg className="repo-card__icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false" fill="none"
    stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d="M8 2 14.5 13.5h-13Z" /><path d="M8 6.5v3.2" /><path d="M8 11.8v.01" /></svg>;
}

/** One linked repository: its name, where it lives, and whether it is ready. The whole card opens Ask for it. */
export default function RepoCard({ workspaceId, repo }: { workspaceId: string; repo: OverviewRepository }) {
  const state = stateOf(repo.status);
  return <Link className="repo-card" href={`/w/${workspaceId}/r/${repo.id}/ask`}>
    <span className="repo-card__top"><strong>{repo.github_name}</strong>{repo.read_only && <span className="repo-card__tag">view only</span>}</span>
    <small>{repo.full_name}</small>
    <span className={`repo-card__state repo-card__state--${state.tone}`}>{state.icon && <WarningIcon />}{state.text}</span>
  </Link>;
}
