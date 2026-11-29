"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { qs } from "@/lib/query";
import { ErrorState, Loading } from "@/components/common/Status";
import type { Freshness, Repository, ScopeTreeData, SyncStatus } from "@/types";

export type RepositoryState = {
  repo: Repository; branch: string; branches: string[]; access: Record<string, boolean>;
  scopeTree: ScopeTreeData | null; indexProblem: string;
  status: SyncStatus | null; freshness: Freshness | null;
  syncing: boolean;                 // status.state === "running" or a start request is in flight
  sync: () => Promise<void>;        // POST /sync?background=true, then poll
  version: number;                  // increases when a sync finishes, so pages refetch
  setBranch: (name: string) => void;// router.push to the same page with ?branch= (drops ?file and ?commit)
  retry: () => void;
};

export const RepositoryContext = createContext<RepositoryState | null>(null);

const POLL_MS = 2000;

export function useRepository(): RepositoryState {
  const value = useContext(RepositoryContext);
  if (!value) throw new Error("useRepository must be used inside a repository page");
  return value;
}

export function useOptionalRepository(): RepositoryState | null {
  return useContext(RepositoryContext);
}

/** One repository for the pages under it: its branches, what the signed-in person may do, the file tree, and the
 *  state of the last sync (polled while one runs). Answers that arrive after the branch has changed are dropped,
 *  so one branch's data never shows under another. `version` changes after every sync so pages can refetch. */
export function RepositoryProvider({ repoId, children }: { repoId: string; children: ReactNode }) {
  const notify = useNotify();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const requested = params.get("branch");

  const [repo, setRepo] = useState<Repository | null>(null);
  const [branches, setBranches] = useState<string[]>([]);
  const [access, setAccess] = useState<Record<string, boolean>>({});
  const [scopeTree, setScopeTree] = useState<ScopeTreeData | null>(null);
  const [indexProblem, setIndexProblem] = useState("");
  const [status, setStatus] = useState<SyncStatus | null>(null);
  const [freshness, setFreshness] = useState<Freshness | null>(null);
  const [starting, setStarting] = useState(false);
  const [version, setVersion] = useState(0);
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);
  const sawRunning = useRef(false);

  useEffect(() => {
    let active = true;
    setRepo(null); setBranches([]); setProblem("");
    api<Repository>(`/repositories/${repoId}`).then(found => { if (active) setRepo(found); })
      .catch(error => { if (active) setProblem(message(error, "Could not open this repository")); });
    api<{ name: string }[]>(`/repositories/${repoId}/branches`).catch(() => [])
      .then(rows => { if (active) setBranches(rows.map(row => row.name)); });
    return () => { active = false; };
  }, [repoId, attempt]);

  // The branch in the address wins; otherwise the default branch, else whatever GitHub lists first.
  const branch = requested ?? (repo ? (branches.includes(repo.default_branch) || !branches.length ? repo.default_branch : branches[0]) : "");
  const currentBranch = useRef(branch);
  currentBranch.current = branch;

  const loadTree = useCallback(async (forBranch: string, still: () => boolean) => {
    try {
      const found = await api<ScopeTreeData>(`/repositories/${repoId}/scope-tree${qs({ branch: forBranch })}`);
      if (still()) { setScopeTree(found); setIndexProblem(""); }
      return found;
    } catch (error) {
      if (still()) { setScopeTree(null); setIndexProblem(message(error, "Could not load the files")); }
      return null;
    }
  }, [repoId]);

  const loadFreshness = useCallback((forBranch: string, still: () => boolean) => {
    // The endpoint may not exist yet, or GitHub may be down: either way freshness is simply unknown.
    api<Freshness>(`/repositories/${repoId}/freshness${qs({ branch: forBranch })}`)
      .then(found => { if (still()) setFreshness(found); }).catch(() => { if (still()) setFreshness(null); });
  }, [repoId]);

  /** Takes a new sync status. When a sync that was running has just ended, refreshes what it changed and says so. */
  const observe = useCallback(async (next: SyncStatus, forBranch: string) => {
    const still = () => currentBranch.current === forBranch;
    if (!still()) return;
    setStatus(next);
    if (next.state === "running") { sawRunning.current = true; return; }
    if (!sawRunning.current) return;
    sawRunning.current = false;
    if (next.state === "failed") { notify.error(`Sync failed: ${next.error ?? "unknown error"}`); return; }
    if (next.state !== "done") return;
    const tree = await loadTree(forBranch, still);
    loadFreshness(forBranch, still);
    if (!still()) return;
    const indexed = next.coverage.indexed_files ?? tree?.total_files ?? 0;
    const partial = next.coverage.partial ? ` (partial: ${indexed.toLocaleString()}${next.coverage.eligible_files !== null ? ` of ${next.coverage.eligible_files.toLocaleString()}` : ""} files)` : "";
    setVersion(value => value + 1);
    notify.ok(`${next.imported} new commits read; ${indexed.toLocaleString()} files searchable${partial}.`);
  }, [loadTree, loadFreshness, notify]);

  useEffect(() => {
    if (!branch) return;
    let active = true;
    const still = () => active;
    setScopeTree(null); setAccess({}); setIndexProblem(""); setStatus(null); setFreshness(null);
    sawRunning.current = false;
    void loadTree(branch, still);
    loadFreshness(branch, still);
    api<Record<string, boolean>>(`/repositories/${repoId}/access${qs({ branch })}`)
      .then(found => { if (active) setAccess(found); }).catch(() => { if (active) setAccess({}); });
    api<SyncStatus>(`/repositories/${repoId}/sync-status${qs({ branch })}`)
      .then(found => { if (active) void observe(found, branch); }).catch(() => { if (active) setStatus(null); });
    return () => { active = false; };
  }, [repoId, branch, loadTree, loadFreshness, observe, attempt]);

  // While a sync runs, ask how it is doing. Leaving the page (or the branch) stops this.
  const running = status?.state === "running";
  useEffect(() => {
    if (!running || !branch) return;
    const forBranch = branch;
    const timer = window.setInterval(() => {
      api<SyncStatus>(`/repositories/${repoId}/sync-status${qs({ branch: forBranch })}`)
        .then(found => observe(found, forBranch)).catch(() => undefined);
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [running, repoId, branch, observe]);

  const sync = useCallback(async () => {
    if (!branch) return;
    const started = branch;
    setStarting(true);
    try {
      const response = await fetch(`/api/backend/repositories/${repoId}/sync${qs({ branch: started, limit: 200, background: "true" })}`,
        { method: "POST", cache: "no-store" });
      // 202: started. 409: someone else already started it, which is just as good. Both mean "watch the status".
      if (!response.ok && response.status !== 409) {
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${response.status})`);
      }
      sawRunning.current = true;
      const next = await api<SyncStatus>(`/repositories/${repoId}/sync-status${qs({ branch: started })}`);
      await observe(next, started);
    } catch (error) {
      sawRunning.current = false;
      notify.error(message(error, "Sync failed"));
    } finally { setStarting(false); }
  }, [repoId, branch, observe, notify]);

  const setBranch = useCallback((name: string) => {
    const next = new URLSearchParams(params.toString());
    next.delete("file"); next.delete("commit"); next.delete("lines"); next.delete("run");
    next.set("branch", name);
    router.push(`${pathname}?${next.toString()}`, { scroll: false });
  }, [params, pathname, router]);
  const retry = useCallback(() => setAttempt(value => value + 1), []);

  const value = useMemo<RepositoryState | null>(() => repo && ({
    repo, branch, branches, access, scopeTree, indexProblem, status, freshness,
    syncing: running || starting, sync, version, setBranch, retry,
  }), [repo, branch, branches, access, scopeTree, indexProblem, status, freshness, running, starting, sync, version, setBranch, retry]);

  if (problem) return <ErrorState message={problem} onRetry={retry} />;
  if (!value) return <Loading label="Opening repository…" />;
  return <RepositoryContext.Provider value={value}>{children}</RepositoryContext.Provider>;
}
