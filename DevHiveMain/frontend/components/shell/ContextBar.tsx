"use client";

import WorkspaceSwitcher from "@/components/shell/WorkspaceSwitcher";
import RepositorySwitcher from "@/components/shell/RepositorySwitcher";
import BranchSelect from "@/components/shell/BranchSelect";
import SyncControl from "@/components/shell/SyncControl";
import type { RepositoryState } from "@/lib/repository";
import type { Project, Repository } from "@/types";

/** The second sticky row, inside a workspace: where you are (workspace, repository, branch) and how fresh the index is.
 *  `repo` is null on Overview and People, which have no repository in view. */
export default function ContextBar({ workspace, repositories, repo }: {
  workspace: Project; repositories: Repository[];   // from the workspace context
  repo: RepositoryState | null;                     // null on Overview and People
}) {
  const canAdd = workspace.is_owner || (workspace.permissions ?? []).includes("create_repository");
  return <div className="context-bar" role="region" aria-label="Workspace and repository">
    <WorkspaceSwitcher current={workspace} />
    <span className="context-bar__sep" aria-hidden="true">›</span>
    <RepositorySwitcher workspaceId={workspace.id} repositories={repositories} currentId={repo?.repo.id ?? null} canAdd={canAdd} />
    {repo && <>
      <span className="context-bar__sep context-bar__sep--branch" aria-hidden="true">›</span>
      <span className="context-bar__break" aria-hidden="true" />
      <BranchSelect repo={repo} />
      <SyncControl repo={repo} />
    </>}
  </div>;
}
