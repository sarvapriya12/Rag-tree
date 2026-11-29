"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { message } from "@/lib/format";

/** Runs `load` on mount and whenever `deps` change. An answer that arrives after `deps` changed (or after the
 *  component left) is dropped, so one page's data never shows under another. `retry` loads again. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]): { data: T | null; error: string; loading: boolean; retry: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(load);
  latest.current = load;

  useEffect(() => {
    let active = true;
    setData(null); setError(""); setLoading(true);
    latest.current()
      .then(found => { if (active) { setData(found); setLoading(false); } })
      .catch(problem => { if (active) { setError(message(problem, "Something went wrong")); setLoading(false); } });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `deps` is the caller's list of what the load depends on
  }, [...deps, attempt]);

  const retry = useCallback(() => setAttempt(value => value + 1), []);
  return { data, error, loading, retry };
}
