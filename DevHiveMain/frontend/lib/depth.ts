import type { Depth } from "@/types";

/**
 * Depth sets quality, never reach: every level covers every folder in the selected scope (the whole
 * repository when nothing is selected). Mirrors DEPTH_PROFILES in backend/app/retrieval.py. The labels say what
 * you get, not a level number, and the descriptions avoid internal terms. Deepest is different in kind: it is an
 * explain run (backend/app/explain_runs.py) that reads whole files, not a bigger search.
 */
export const DEPTHS: { key: Depth; label: string; detail: string }[] = [
  { key: "low", label: "Brief",
    detail: "A short answer from the best-matching code in each folder. Takes a few seconds." },
  { key: "medium", label: "Balanced",
    detail: "A short paragraph per folder, with the code around the match and recent history. Takes several seconds." },
  { key: "high", label: "Detailed",
    detail: "A detailed part for each folder, with more code and the history of each file. Can take up to a minute." },
  { key: "very_high", label: "Deepest",
    detail: "Reads the files related to your question one step at a time, keeps a note on each, then writes the answer from the notes. Takes minutes and keeps going if you leave." },
];

export const DEPTH_LABEL: Record<Depth, string> = Object.fromEntries(DEPTHS.map(d => [d.key, d.label])) as Record<Depth, string>;

export function isDepth(value: unknown): value is Depth {
  return DEPTHS.some(d => d.key === value);
}
