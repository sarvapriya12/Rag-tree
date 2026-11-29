"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";
import { useDrawerToggle } from "@/lib/drawer";
import { useProject } from "@/lib/project";
import { EmptyState, ErrorState, Loading } from "@/components/common/Status";
import AboutDevHive from "@/components/overview/AboutDevHive";
import AddRepository from "@/components/overview/AddRepository";
import AiAndModels, { useAiData } from "@/components/overview/AiAndModels";
import Checklist, { isChecklistDone } from "@/components/overview/Checklist";
import RepoCard from "@/components/overview/RepoCard";
import WorkspaceSettings from "@/components/overview/WorkspaceSettings";
import { useOverview } from "@/components/overview/useOverview";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";
import type { WeeklySchedule } from "@/types";

/** "Sundays 02:00 India time" from the server's schedule, or the plain zone name when the browser does not know it. */
function weeklyLine(weekly: WeeklySchedule): string {
  if (!weekly.enabled) return "Automatic sync is off";
  let zone = weekly.time_zone;
  try {
    const name = new Intl.DateTimeFormat("en", { timeZone: weekly.time_zone, timeZoneName: "long" }).formatToParts(new Date())
      .find(part => part.type === "timeZoneName")?.value;
    if (name) zone = name.replace(/ (Standard|Daylight) Time$/, " time");
  } catch { /* an unknown zone name stays as the server wrote it */ }
  return `Automatic sync: ${weekly.day}s ${weekly.local_time} ${zone}`;
}

/** Overview: the workspace. Which repositories are linked and whether each is ready, the getting-started list, and (in
 *  the drawer) the features that set the workspace up: add a repository, AI and models, workspace settings.
 *  One request (`/overview`) loads the page; the AI section asks for `/ai` only once the drawer has been opened. */
export default function OverviewPage() {
  const router = useRouter();
  const panel = useSearchParams().get("panel");
  const { project, can } = useProject();
  const { open, toggle } = useDrawerToggle();
  const { data, error, loading, retry, refresh } = useOverview(project.id);
  const ai = useAiData();
  const canAdd = can("create_repository");

  // `?panel=add-repository` opens the drawer there. When the address already says so, the address does not change, so
  // open the drawer and move focus directly.
  const openAdd = useCallback(() => {
    if (panel !== "add-repository") { router.push(`/w/${project.id}?panel=add-repository`); return; }
    if (!open) toggle();
    window.setTimeout(() => document.getElementById("panel-add-repository-title")?.focus(), 50);
  }, [panel, open, toggle, router, project.id]);

  const repositories = data?.repositories ?? [];
  return <PageFrame page="overview" title={project.name} documentTitle={["Overview", project.name]}
    drawerLabel="Workspace tools" defaultDrawerOpen={false}
    actions={canAdd ? <button type="button" className="button button-secondary" onClick={openAdd}>Add repository</button> : undefined}
    drawer={<>
      <DrawerSection id="add-repository" title="Add repository"><AddRepository onChanged={refresh} /></DrawerSection>
      <DrawerSection id="ai" title="AI and models"><AiAndModels state={ai} /></DrawerSection>
      <DrawerSection id="workspace" title="Workspace"><WorkspaceSettings ai={ai} onChanged={refresh} /></DrawerSection>
    </>}>
    {error ? <ErrorState message={error} onRetry={retry} /> : loading || !data ? <Loading label="Loading workspace…" /> : <div className="overview">
      {!isChecklistDone(data.checklist) && <AboutDevHive />}
      <Checklist checklist={data.checklist} workspaceId={project.id} firstRepositoryId={repositories[0]?.id} canAdd={canAdd}
        canInvite={can("manage_members")} onAdd={openAdd} />
      {repositories.length ? <section aria-labelledby="overview-repositories">
        <h2 id="overview-repositories" className="overview__heading">Repositories</h2>
        <div className="repo-grid">{repositories.map(repo => <RepoCard key={repo.id} workspaceId={project.id} repo={repo} />)}</div>
      </section> : <EmptyState title="No repositories yet"
        action={canAdd ? <button type="button" className="button button-primary" onClick={openAdd}>Add repository</button> : undefined}>
        {canAdd ? "Link one to start asking questions." : "Ask the workspace owner to add one."}</EmptyState>}
      <p className="hint overview__footer">{weeklyLine(data.weekly_sync)}</p>
    </div>}
  </PageFrame>;
}
