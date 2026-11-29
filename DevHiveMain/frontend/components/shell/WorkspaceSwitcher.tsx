"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { useApp } from "@/lib/app";
import Menu, { type MenuItem } from "@/components/shell/Menu";
import NewWorkspaceDialog from "@/components/shell/NewWorkspaceDialog";
import type { Project } from "@/types";

/** The workspace in view, as a menu of all of them, plus "New workspace…". */
export default function WorkspaceSwitcher({ current }: { current: Project }) {
  const { projects } = useApp();
  const router = useRouter();
  const [creating, setCreating] = useState(false);
  const items: MenuItem[] = [
    ...(projects ?? [current]).map(project => ({ kind: "radio" as const, label: project.name, checked: project.id === current.id,
      onSelect: () => { if (project.id !== current.id) router.push(`/w/${project.id}`); } })),
    { kind: "separator" },
    { kind: "action", label: "New workspace…", onSelect: () => setCreating(true) },
  ];
  return <>
    <Menu className="switcher" label={`Workspace: ${current.name}`} items={items}
      buttonContent={<><span className="switcher__name">{current.name}</span><span className="menu__caret" aria-hidden="true" /></>} />
    <NewWorkspaceDialog open={creating} onClose={() => setCreating(false)} />
  </>;
}
