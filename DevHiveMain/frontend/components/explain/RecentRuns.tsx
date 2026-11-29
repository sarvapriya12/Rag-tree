"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { ACTIVE, isFinished, scopeText, STATUS_TEXT } from "@/lib/explain";
import { ago, message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { qs } from "@/lib/query";
import type { RunMode, RunSummary } from "@/types";

/** The runs of one branch: a person's own and, for walkthroughs, everyone's. Choosing one opens it. A run that is still
 *  going refreshes the list every few seconds; `version` loads it again at once (after starting or deleting one). */
export default function RecentRuns({ repoId, branch, mode, version, current, onOpen, onDeleted }: {
  repoId: string; branch: string; mode: RunMode; version: number; current: string | null;
  onOpen: (run: RunSummary) => void; onDeleted: (run: RunSummary) => void;
}) {
  const notify = useNotify();
  const [rows, setRows] = useState<RunSummary[] | null>(null);
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);
  const going = rows?.some(row => ACTIVE.includes(row.status)) ?? false;

  useEffect(() => {
    let active = true;
    const load = () => api<{ runs: RunSummary[] }>(`/repositories/${repoId}/explain-runs${qs({ branch, mode, limit: 20 })}`)
      .then(found => { if (active) { setRows(found.runs); setProblem(""); } })
      .catch(error => { if (active) setProblem(message(error, "Could not load the list.")); });
    void load();
    const timer = going ? window.setInterval(() => void load(), 8000) : undefined;
    return () => { active = false; window.clearInterval(timer); };
  }, [repoId, branch, mode, version, attempt, going]);

  const remove = useCallback(async (row: RunSummary) => {
    try {
      await api(`/repositories/${repoId}/explain-runs/${row.id}`, "DELETE");
      setRows(rows => rows?.filter(item => item.id !== row.id) ?? null);
      onDeleted(row);
    } catch (error) { notify.error(message(error, "Could not delete the run.")); }
  }, [repoId, notify, onDeleted]);

  if (problem && !rows) return <div role="alert"><p className="error">{problem}</p>
    <button type="button" className="button button-secondary" onClick={() => setAttempt(value => value + 1)}>Try again</button></div>;
  if (!rows) return <p className="muted" role="status"><span className="spinner" aria-hidden="true" /> Loading…</p>;
  if (!rows.length) return <p className="muted">{mode === "walkthrough"
    ? "Walkthroughs of this branch appear here. Everyone in the workspace can open them." : "Your Deepest questions appear here."}</p>;
  return <ul className="recent">{rows.map(row => {
    const title = row.mode === "question" ? row.question : `Walkthrough of ${scopeText(row.scope)}`;
    return <li key={row.id} className="recent__row">
      <button type="button" className="recent__pick" aria-current={row.id === current ? "true" : undefined} onClick={() => onOpen(row)}>
        <span className="recent__text">{title}</span>
        <small>{STATUS_TEXT[row.status]} · {row.files_done + row.files_reused} of {row.files_total} files · {ago(row.created_at)}{row.mine ? "" : " · by a teammate"}</small>
      </button>
      {row.can_manage && isFinished(row.status) && <button type="button" className="text-button danger recent__delete"
        aria-label={`Delete: ${title}`} onClick={() => void remove(row)}>Delete</button>}
    </li>;
  })}</ul>;
}
