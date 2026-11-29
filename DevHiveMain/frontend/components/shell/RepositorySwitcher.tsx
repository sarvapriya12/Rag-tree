"use client";

import { usePathname, useRouter } from "next/navigation";
import Menu, { type MenuItem } from "@/components/shell/Menu";
import type { Repository } from "@/types";

const KINDS = new Set(["ask", "guide", "history"]);

/** The repository in view, as a menu of the workspace's repositories. Choosing one keeps the kind of page (Ask stays
 *  Ask; from Overview or People it opens Ask) and starts on that repository's own branch, with no file or commit. */
export default function RepositorySwitcher({ workspaceId, repositories, currentId, canAdd }: {
  workspaceId: string; repositories: Repository[]; currentId: string | null; canAdd: boolean;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const last = pathname.split("/").filter(Boolean).pop() ?? "";
  const kind = /\/r\//.test(pathname) && KINDS.has(last) ? last : "ask";
  const current = repositories.find(repo => repo.id === currentId);
  const items: MenuItem[] = [
    ...repositories.map(repo => ({ kind: "radio" as const, label: repo.full_name, checked: repo.id === currentId,
      onSelect: () => { if (repo.id !== currentId) router.push(`/w/${workspaceId}/r/${repo.id}/${kind}`); } })),
    ...(canAdd ? [{ kind: "separator" as const }, { kind: "link" as const, label: "Add repository", href: `/w/${workspaceId}?panel=add-repository` }] : []),
  ];
  return <Menu className="switcher" label={current ? `Repository: ${current.full_name}` : "Choose a repository"} items={items}
    buttonContent={<><span className="switcher__name">{current ? current.full_name : "Choose a repository"}</span><span className="menu__caret" aria-hidden="true" /></>} />;
}
