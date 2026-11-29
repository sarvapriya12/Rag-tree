"use client";

import { useEffect, useSyncExternalStore } from "react";
import { api } from "@/lib/api";
import type { LlmSettings } from "@/types";

/** One fetch of /auth/ai for the whole page, shared by every component that shows AI state. */
type Store = { providers: LlmSettings[] | null; loading: boolean; failed: boolean };
let store: Store = { providers: null, loading: false, failed: false };
const listeners = new Set<() => void>();

function publish(next: Store) {
  store = next;
  listeners.forEach(listener => listener());
}

function load() {
  if (store.loading) return;
  publish({ ...store, loading: true, failed: false });
  api<{ providers: LlmSettings[] }>("/auth/ai")
    // A failed load keeps the last known list and sets `error`; the line on Ask then says nothing rather than something wrong.
    .then(data => publish({ providers: data.providers, loading: false, failed: false }))
    .catch(() => publish({ ...store, loading: false, failed: true }));
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** "Groq", "Groq and Gemini", "Groq, Gemini and Local model". */
function names(rows: LlmSettings[]): string {
  const labels = rows.map(row => row.label ?? row.provider);
  return labels.length < 2 ? labels.join("") : `${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}`;
}

export function useAi(): { providers: LlmSettings[] | null; active: boolean; summary: string; error: boolean; reload: () => void } {
  const current = useSyncExternalStore(subscribe, () => store, () => store);
  useEffect(() => { if (current.providers === null) load(); }, [current.providers]);
  const on = (current.providers ?? []).filter(row => row.active);
  return { providers: current.providers, active: on.length > 0, summary: names(on), error: current.failed && current.providers === null, reload: load };
}
