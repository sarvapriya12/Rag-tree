"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { DEPTH_LABEL } from "@/lib/depth";
import { ago, message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { qs } from "@/lib/query";
import type { QuestionSummary } from "@/types";

/** Your last questions on this branch (only you can see them). Choosing one asks it again, usually from the saved answer;
 *  a Deepest question opens its run instead. `version` changes after every answer or rating, which loads the list again. */
export default function RecentQuestions({ repoId, branch, version, busy, onPick }: {
  repoId: string; branch: string; version: number; busy: boolean; onPick: (question: QuestionSummary) => void;
}) {
  const notify = useNotify();
  const [rows, setRows] = useState<QuestionSummary[] | null>(null);
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    api<{ questions: QuestionSummary[] }>(`/repositories/${repoId}/questions${qs({ branch, limit: 20 })}`)
      .then(found => { if (active) { setRows(found.questions); setProblem(""); } })
      .catch(error => { if (active) setProblem(message(error, "Could not load your recent questions.")); });
    return () => { active = false; };
  }, [repoId, branch, version, attempt]);

  const remove = useCallback(async (row: QuestionSummary) => {
    try {
      await api(`/questions/${row.id}`, "DELETE");
      setRows(current => current?.filter(item => item.id !== row.id) ?? null);
    } catch (error) { notify.error(message(error, "Could not delete the question.")); }
  }, [notify]);

  if (problem && !rows) return <div role="alert"><p className="error">{problem}</p>
    <button type="button" className="button button-secondary" onClick={() => setAttempt(value => value + 1)}>Try again</button></div>;
  if (!rows) return <p className="muted" role="status"><span className="spinner" aria-hidden="true" /> Loading…</p>;
  if (!rows.length) return <p className="muted">Questions you ask on this branch appear here. Only you can see them.</p>;
  return <ul className="recent">{rows.map(row => <li key={row.id} className="recent__row">
    <button type="button" className="recent__pick" disabled={busy} onClick={() => onPick(row)}>
      <span className="recent__text">{row.question}</span>
      <small>{DEPTH_LABEL[row.depth] ?? row.depth} · {ago(row.created_at)}
        {row.rating === 1 ? " · helped" : row.rating === -1 ? " · did not help" : ""}</small>
    </button>
    <button type="button" className="text-button danger recent__delete" aria-label={`Delete question: ${row.question}`} onClick={() => void remove(row)}>Delete</button>
  </li>)}</ul>;
}
