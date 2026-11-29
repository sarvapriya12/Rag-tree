"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/useLoad";
import type { PeopleData } from "@/types";

/** Loads the workspace's people in one request. `refresh` loads them again without blanking the page (after adding,
 *  changing or removing someone); if that load fails the page falls back to the normal error state with Try again. */
export function usePeople(projectId: string) {
  const path = `/projects/${projectId}/people`;
  const { data, error, loading, retry } = useLoad(() => api<PeopleData>(path), [path]);
  const [fresh, setFresh] = useState<PeopleData | null>(null);
  useEffect(() => { setFresh(null); }, [data, path]);

  const refresh = useCallback(async () => {
    try { setFresh(await api<PeopleData>(path)); } catch { retry(); }
  }, [path, retry]);

  return { data: fresh ?? data, error, loading, retry, refresh };
}
