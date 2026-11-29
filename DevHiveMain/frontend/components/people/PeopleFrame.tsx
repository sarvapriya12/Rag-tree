"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";
import { useDrawerToggle } from "@/lib/drawer";
import { useProject } from "@/lib/project";
import { ErrorState, Loading } from "@/components/common/Status";
import AddPersonPanel from "@/components/people/AddPersonPanel";
import AuditPanel from "@/components/people/AuditPanel";
import PeopleList from "@/components/people/PeopleList";
import RolesPanel from "@/components/people/RolesPanel";
import { useKeepInView } from "@/components/people/useKeepInView";
import { usePeople } from "@/components/people/usePeople";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";

/** People: who may see and do what. The list is the page; the drawer holds Add someone, Roles and the Audit log. One
 *  request (`/people`) loads the list and tells the drawer who the signed-in person may add. */
export default function PeopleFrame() {
  const router = useRouter();
  const panel = useSearchParams().get("panel");
  const { project, can } = useProject();
  const { open, toggle } = useDrawerToggle();
  const { data, error, loading, retry, refresh } = usePeople(project.id);
  const canManage = can("manage_members");
  useKeepInView(panel, open);

  // `?panel=add-person` opens the drawer there. When the address already says so, the address does not change, so
  // open the drawer and move focus directly.
  const openAdd = useCallback(() => {
    if (panel !== "add-person") { router.push(`/w/${project.id}/people?panel=add-person`); return; }
    if (!open) toggle();
    window.setTimeout(() => document.getElementById("panel-add-person-title")?.focus(), 50);
  }, [panel, open, toggle, router, project.id]);

  return <PageFrame page="people" title="People" documentTitle={["People", project.name]} drawerLabel="People tools" defaultDrawerOpen={false}
    actions={canManage ? <button type="button" className="button button-secondary" onClick={openAdd}>Add someone</button> : undefined}
    drawer={<>
      {canManage && <DrawerSection id="add-person" title="Add someone"><AddPersonPanel data={data} onAdded={refresh} /></DrawerSection>}
      <DrawerSection id="roles" title="Roles"><RolesPanel onChanged={refresh} /></DrawerSection>
      {can("view_audit") && <DrawerSection id="audit" title="Audit log"><AuditPanel people={data?.people} /></DrawerSection>}
    </>}>
    {error ? <ErrorState message={error} onRetry={retry} /> : loading || !data ? <Loading label="Loading people…" /> : <PeopleList data={data} onChanged={refresh} />}
  </PageFrame>;
}
