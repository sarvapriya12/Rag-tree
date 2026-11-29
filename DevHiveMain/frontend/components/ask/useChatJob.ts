"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useExplainRun } from "@/components/explain/useExplainRun";
import { api } from "@/lib/api";
import { isWorking } from "@/lib/explain";
import type { Answer, AnswerStyle, Depth, ExplainRun, RunStart } from "@/types";

export type Exchange = { question: string; answer: Answer; runId?: string };
export type AskBody = { message: string; branch: string; depth: Depth; style?: AnswerStyle; scope: string[]; maxFiles?: number };
/** A Deepest run that has not produced its answer yet, with what the page needs to show and steer it. */
export type LiveRun = { run: ExplainRun; reconnecting: boolean; busy: boolean; problem: string;
  onCancel: () => void; onResume: (replan: boolean) => void };

const finishedWithAnswer = (run: ExplainRun | null): run is ExplainRun & { result: Answer } =>
  Boolean(run && (run.status === "done" || run.status === "partial") && run.result);

/**
 * Asks questions and keeps the conversation. A Deepest question is an explain run on the server: it keeps going when the
 * page is left, its id is in the address (`runId`, kept by the page through `onRun`), and its answer joins the conversation
 * when it is done. Nothing here cancels a run on its own; only the Cancel button does.
 */
export function useChatJob(repoId: string, runId: string | null, onRun: (id: string | null) => void, onAnswered?: (answer: Answer) => void) {
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [announcement, setAnnouncement] = useState("");
  const alive = useRef(true);
  const running = useRef(false);
  const added = useRef(new Set<string>());
  const explain = useExplainRun(repoId, runId);
  const { run, gone } = explain;

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  // A finished run joins the conversation once, as the answer to its question.
  useEffect(() => {
    if (!finishedWithAnswer(run) || added.current.has(run.id)) return;
    added.current.add(run.id);
    setExchanges(rows => [...rows, { question: run.question, answer: run.result, runId: run.id }]);
    const places = run.result.files?.length ?? 0;
    setAnnouncement(`Answer ready. ${places} file${places === 1 ? "" : "s"} read.`);
    onAnswered?.(run.result);
  }, [run, onAnswered]);
  // A run that is gone (deleted, or not yours) leaves the address and says so.
  useEffect(() => { if (gone) { setError(gone); onRun(null); } }, [gone, onRun]);

  /** True when the question was taken (the caller then clears the question box). */
  const ask = useCallback(async (input: AskBody): Promise<boolean> => {
    if (running.current) return false;
    running.current = true;
    setBusy(true); setError("");
    // The files of the previous answer let the server understand "it" and "its code"; they never widen the scope.
    const last = exchanges.at(-1)?.answer.files ?? [];
    const context = [...new Set(last.map(file => file.path))].slice(0, 4);
    try {
      if (input.depth === "very_high") {
        const started = await api<RunStart>(`/repositories/${repoId}/explain-runs`, "POST", {
          branch: input.branch, question: input.message, scope: input.scope, style: input.style ?? "explain",
          ...(input.maxFiles ? { max_files: input.maxFiles } : {}),
          ...(context.length ? { context } : {}) });
        if (!alive.current) return true;
        // The same question on the same code, asked again, gives back the finished run: its answer joins at once.
        if (!added.current.has(started.run.id)) onRun(started.run.id);
        else setAnnouncement("You already have this answer above.");
        return true;
      }
      const history = exchanges.slice(-2).map(row => ({
        question: row.question.slice(0, 300),
        answer: (row.answer.answer ?? "").slice(0, 1500),
      })).filter(row => row.question && row.answer);
      const body = {
        message: input.message, branch: input.branch, depth: input.depth, style: input.style ?? "explain",
        scope: input.scope, ...(context.length ? { context } : {}), ...(history.length ? { history } : {}),
      };
      const answer = await api<Answer>(`/repositories/${repoId}/chat`, "POST", body);
      if (!alive.current) return false;
      setExchanges(rows => [...rows, { question: input.message, answer }]);
      const places = answer.files?.length ?? answer.snippets?.length ?? 0;
      setAnnouncement(`Answer ready. ${places} code location${places === 1 ? "" : "s"}.`);
      onAnswered?.(answer);
      return true;
    } catch (problem) {
      if (alive.current) setError(problem instanceof Error ? problem.message : "The question could not be answered");
      return false;
    } finally {
      running.current = false;
      if (alive.current) setBusy(false);
    }
  }, [exchanges, repoId, onRun, onAnswered]);

  const live: LiveRun | null = run && !finishedWithAnswer(run) ? {
    run, reconnecting: explain.reconnecting, busy: explain.busy, problem: explain.problem,
    onCancel: () => void explain.cancel(), onResume: replan => void explain.resume(replan) } : null;
  return { exchanges, busy: busy || (runId !== null && run === null && !gone) || Boolean(live && isWorking(live.run.status)), live, error, announcement, ask, run };
}
