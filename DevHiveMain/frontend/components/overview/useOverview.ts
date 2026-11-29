"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/useLoad";
import type { OverviewData } from "@/types";

const WHILE_SYNCING_MS = 4000;

/** Loads the workspace's overview in one request. `refresh` loads it again without blanking the page (after linking,
 *  unlinking or renaming), and the page asks again every few seconds only while a repository is syncing. */
export function useOverview(projectId: string) {
  const path = `/projects/${projectId}/overview`;
  const { data, error, loading, retry } = useLoad(() => api<OverviewData>(path), [path]);
  const [fresh, setFresh] = useState<OverviewData | null>(null);
  useEffect(() => { setFresh(null); }, [data, path]);

  const refresh = useCallback(async () => {
    try { setFresh(await api<OverviewData>(path)); } catch { /* the page keeps what it has; a reload shows the problem */ }
  }, [path]);

  const current = fresh ?? data;
  const syncing = Boolean(current?.repositories.some(repo => repo.status.state === "running"));
  useEffect(() => {
    if (!syncing) return;
    const timer = window.setInterval(() => { void refresh(); }, WHILE_SYNCING_MS);
    return () => window.clearInterval(timer);
  }, [syncing, refresh]);

  return { data: current, error, loading, retry, refresh };
}
