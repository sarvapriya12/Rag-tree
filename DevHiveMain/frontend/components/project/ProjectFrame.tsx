"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { ProjectContext, type ProjectState } from "@/lib/project";
import { RepositoryProvider, useOptionalRepository } from "@/lib/repository";
import { KEYS, write } from "@/lib/storage";
import { Loading } from "@/components/common/Status";
import ContextBar from "@/components/shell/ContextBar";
import PageFrame from "@/components/shell/PageFrame";
import type { Project, Repository, Role } from "@/types";

type Loaded = { project: Project; repositories: Repository[]; roles: Role[] };

/** The context bar needs the repository state, so it is rendered inside the provider that owns it. */
function WithBar({ project, repositories, children }: { project: Project; repositories: Repository[]; children: ReactNode }) {
  const repo = useOptionalRepository();
  return <>
    <ContextBar workspace={project} repositories={repositories} repo={repo} />
    {children}
  </>;
}

/** Loads one workspace and shares it with its pages, and puts the context bar (workspace, repository, branch, sync)
 *  above them. A repository in the address gets its own provider, so Ask, Guide and History share one load. */
export default function ProjectFrame({ children }: { children: ReactNode }) {
  const params = useParams<{ projectId: string; repoId?: string }>();
  const pathname = usePathname();
  const projectId = params.projectId;
  const repoId = params.repoId ?? /^\/w\/[^/]+\/r\/([^/]+)/.exec(pathname)?.[1] ?? null;
  const [data, setData] = useState<Loaded | null>(null);
  const [problem, setProblem] = useState(false);

  const load = useCallback(async () => {
    const [project, repositories, roles] = await Promise.all([
      api<Project>(`/projects/${projectId}`), api<Repository[]>(`/projects/${projectId}/repositories`),
      api<Role[]>(`/projects/${projectId}/roles`),
    ]);
    setData({ project, repositories, roles });
    write(KEYS.lastWorkspace, projectId);
  }, [projectId]);

  useEffect(() => {
    setData(null); setProblem(false);
    load().catch(() => setProblem(true));
  }, [load]);

  const value = useMemo<ProjectState | null>(() => data && ({
    ...data, reload: load,
    can: (permission: string) => data.project.is_owner || (data.project.permissions ?? []).includes(permission),
  }), [data, load]);

  if (problem) return <PageFrame page="overview" title="This workspace is not available" documentTitle={["Workspace not available"]}>
    <p className="muted">It may have been removed, or you may not have been given access.</p>
    <Link className="button button-secondary" href="/">Back to your workspaces</Link>
  </PageFrame>;
  if (!data || !value) return <Loading label="Opening workspace…" />;

  const { project, repositories } = data;
  if (repoId && !repositories.some(item => item.id === repoId)) return <ProjectContext.Provider value={value}>
    <ContextBar workspace={project} repositories={repositories} repo={null} />
    <PageFrame page="ask" title="Repository not found" documentTitle={["Repository not found", project.name]}>
      <p className="muted">It is not in this workspace, or your access does not include it.</p>
      <Link className="button button-secondary" href={`/w/${project.id}`}>Back to {project.name}</Link>
    </PageFrame>
  </ProjectContext.Provider>;

  return <ProjectContext.Provider value={value}>
    {repoId
      ? <RepositoryProvider key={repoId} repoId={repoId}><WithBar project={project} repositories={repositories}>{children}</WithBar></RepositoryProvider>
      : <WithBar project={project} repositories={repositories}>{children}</WithBar>}
  </ProjectContext.Provider>;
}
