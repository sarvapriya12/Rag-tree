"use client";

import Link from "next/link";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useApp } from "@/lib/app";
import { KEYS, lastRepoKey, read, write } from "@/lib/storage";
import Menu, { type MenuItem } from "@/components/shell/Menu";
import type { Repository } from "@/types";

type NavPage = { key: "overview" | "ask" | "guide" | "history" | "timeline" | "people" | "how"; label: string; href: string | null };

const REPOSITORY_PAGES = new Set(["ask", "guide", "history"]);

/** The six pages of the product. The links that need a workspace or a repository point at the one in the address,
 *  else the last one used, else the first; a page with nowhere to go is not shown. */
export default function PageNav() {
  const { projects } = useApp();
  const pathname = usePathname();
  const params = useParams<{ projectId?: string; repoId?: string }>();
  const branch = useSearchParams().get("branch");
  // Repositories per workspace, fetched once. A workspace that had none (or lacks the one in the address) is asked
  // again on the next page change, so the links appear as soon as the first repository is added.
  const [repositories, setRepositories] = useState<Record<string, Repository[]>>({});

  // What was used last is read after hydration, so the server and the first browser render agree.
  const [storedWorkspace, setStoredWorkspace] = useState<string | null>(null);
  const [storedRepo, setStoredRepo] = useState<string | null>(null);
  const inAddress = params.projectId ?? null;
  const workspaceId = inAddress ?? (storedWorkspace && projects?.some(p => p.id === storedWorkspace) ? storedWorkspace : null);
  const addressRepo = params.repoId ?? null;
  const known = workspaceId ? repositories[workspaceId] : undefined;

  useEffect(() => { setStoredWorkspace(read(KEYS.lastWorkspace)); }, [pathname]);
  useEffect(() => { setStoredRepo(workspaceId ? read(lastRepoKey(workspaceId)) : null); }, [workspaceId, pathname]);

  useEffect(() => {
    if (!workspaceId) return;
    if (known && known.length && (!addressRepo || known.some(r => r.id === addressRepo))) return;
    let active = true;
    api<Repository[]>(`/projects/${workspaceId}/repositories`)
      .then(rows => { if (active) setRepositories(current => ({ ...current, [workspaceId]: rows })); })
      .catch(() => undefined);
    return () => { active = false; };
    // `known` is read once per workspace or page change on purpose: the pathname is the trigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, addressRepo, pathname]);

  useEffect(() => { if (workspaceId && addressRepo) write(lastRepoKey(workspaceId), addressRepo); }, [workspaceId, addressRepo]);

  const repoId = addressRepo ?? (storedRepo && known?.some(r => r.id === storedRepo) ? storedRepo : known?.[0]?.id ?? null);

  const keepBranch = addressRepo && branch ? `?branch=${encodeURIComponent(branch)}` : "";
  const base = workspaceId ? `/w/${workspaceId}` : null;
  const repoBase = base && repoId ? `${base}/r/${repoId}` : null;
  const pages: NavPage[] = [
    { key: "overview", label: "Overview", href: base },
    { key: "ask", label: "Ask", href: repoBase && `${repoBase}/ask${keepBranch}` },
    { key: "guide", label: "Guide", href: repoBase && `${repoBase}/guide${keepBranch}` },
    { key: "history", label: "History", href: repoBase && `${repoBase}/history${keepBranch}` },
    { key: "timeline", label: "Timeline", href: base && `${base}/timeline` },
    { key: "people", label: "People", href: base && `${base}/people` },
    { key: "how", label: "How it works", href: "/how-it-works" },
  ];

  const last = pathname.split("/").filter(Boolean).pop() ?? "";
  const current: NavPage["key"] | null =
    base && pathname.replace(/\/$/, "") === base ? "overview"
    : addressRepo && REPOSITORY_PAGES.has(last) ? (last as NavPage["key"])
    : base && pathname === `${base}/timeline` ? "timeline"
    : base && pathname === `${base}/people` ? "people"
    : pathname === "/how-it-works" ? "how" : null;

  const shown = pages.filter(page => page.href !== null);
  const currentLabel = shown.find(page => page.key === current)?.label ?? "Pages";
  const items: MenuItem[] = shown.map(page => ({ kind: "link", label: page.label, href: page.href!, current: page.key === current }));

  return <>
    <nav className="page-nav" aria-label="Pages">
      {shown.map(page => <Link key={page.key} href={page.href!} aria-current={page.key === current ? "page" : undefined}>{page.label}</Link>)}
    </nav>
    <Menu className="page-menu" label={current ? `Pages: ${currentLabel}` : "Pages"} buttonContent={<>{currentLabel}<span className="menu__caret" aria-hidden="true" /></>} items={items} />
  </>;
}
