import type { PageKey } from "@/lib/drawer";

/** Every localStorage key the app owns, in one place. Storage can be blocked or full: reads and writes never throw. */
export const KEYS = { lastWorkspace: "devhive_last_project", depth: "devhive_ask_depth", style: "devhive_ask_style" } as const;

export function read(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}

/** `null` removes the key. */
export function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
  } catch { /* optional: the choice then lasts until reload */ }
}

export const lastRepoKey = (workspaceId: string) => `devhive_last_repo_${workspaceId}`;
export const drawerKey = (page: PageKey) => `devhive_drawer_${page}`;

/** The walkthrough a person last opened on a branch of a repository, so Guide shows it again on the next visit. */
export const explainRunKey = (repoId: string, branch: string) => `devhive_explain_run_${repoId}_${branch}`;
