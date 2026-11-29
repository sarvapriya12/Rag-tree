"use client";

import { useEffect, useRef } from "react";
import AnswerMarkdown from "@/components/common/AnswerMarkdown";
import { EmptyState } from "@/components/common/Status";
import RunFiles from "@/components/explain/RunFiles";
import RunProgress from "@/components/explain/RunProgress";
import { DEPTH_LABEL } from "@/lib/depth";
import { readCount, scopeText } from "@/lib/explain";
import { scrollBehavior } from "@/lib/motion";
import type { Answer } from "@/types";
import AnswerActions from "./AnswerActions";
import AnswerTrace from "./AnswerTrace";
import { statusNote } from "./statusNote";
import type { Exchange, LiveRun } from "./useChatJob";

export const EXAMPLES = ["What does each folder of this repository do?", "Where is the main entry point and what does it do?",
  "Who has contributed to this repository, and when?", "Which files handle configuration or setup?"];

/** "AI, balanced", "Code lookup", "File review" or "Search": what produced the answer. */
function kindOf(answer: Answer): string {
  const used = answer.depth ? `, ${DEPTH_LABEL[answer.depth].toLowerCase()}` : "";
  if (answer.llm_status === "ok" || answer.llm_status === "partial" || answer.llm_status === "uncited")
    return `${answer.llm_provider === "ollama" ? "Local model" : "AI"}${used}`;
  return answer.tool_used === "code_lookup" ? "Code lookup" : answer.tool_used === "inspect_file" ? "File review" : "Search";
}

/** The conversation: the answer is the page. Each answer has its facts, its note, its actions and its trace. */
export default function Conversation({ exchanges, selected, busy, live, announcement, needsReindex, notSynced, onSync,
  onExample, onShowEvidence, onCite, onOpenFile, onRated }: {
  exchanges: Exchange[]; selected: number; busy: boolean; live: LiveRun | null; announcement: string;
  needsReindex: boolean; notSynced: boolean; onSync?: () => void;
  onExample: (text: string) => void; onShowEvidence: (at: number) => void; onCite: (label: string, at: number) => void;
  onOpenFile: (path: string, range?: { start: number; end: number } | null) => void; onRated: () => void;
}) {
  const thread = useRef<HTMLDivElement>(null);
  const newest = useRef<HTMLElement>(null);

  // While a question is being answered the status line at the bottom stays in view. The conversation itself scrolls,
  // never the page around it (on a phone the page is what scrolls, and there the thread has nothing to scroll).
  useEffect(() => {
    const element = thread.current;
    if (busy && element && element.scrollHeight > element.clientHeight + 1) element.scrollTo({ top: element.scrollHeight, behavior: scrollBehavior() });
  }, [busy]);
  // A new answer takes keyboard focus once, and is read from its first line, not from its last.
  useEffect(() => {
    const element = thread.current, answer = newest.current;
    if (!exchanges.length || !answer) return;
    answer.focus({ preventScroll: true });
    if (!element) return;
    if (element.scrollHeight > element.clientHeight + 1)
      element.scrollTo({ top: element.scrollTop + answer.getBoundingClientRect().top - element.getBoundingClientRect().top - 16, behavior: scrollBehavior() });
    else answer.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
  }, [exchanges.length]);

  return <>
    <div className="ask__thread" role="region" aria-label="Conversation" tabIndex={0} ref={thread}>
      <h2 className="sr-only">Conversation</h2>
      {needsReindex && <div className="memory-reindex">This branch was indexed with an older version. Use Sync at the top of the page to rebuild it; folder choices and deeper answers work best afterwards.</div>}
      {exchanges.length === 0 && !busy && !live && (notSynced
        ? <div className="memory-empty"><EmptyState title="This branch has not been synced yet." action={onSync && <button type="button" className="button button-primary" onClick={onSync}>Sync now</button>}>
          {onSync ? "DevHive reads the branch first, then you can ask about it." : "Ask someone who can sync it."}</EmptyState></div>
        : <div className="memory-empty">
          <h3>Find the work behind the code.</h3>
          <p>Ask what a feature does, where it lives, or who changed it. Narrow the search under Where to look, and choose how detailed the answer should be. Every answer links to its file, lines and commits.</p>
          <div className="memory-examples">
            {EXAMPLES.map(example => <button type="button" key={example} onClick={() => onExample(example)}>{example}</button>)}
          </div></div>)}
      {exchanges.map(({ question, answer }, at) => {
        const note = statusNote(answer);
        const places = answer.files?.length ?? answer.snippets?.length ?? 0;
        const stats = answer.retrieval;
        const scoped = answer.scope?.length ? `${answer.scope.length} in the search` : "whole repository";
        return <article className={`memory-exchange ${at === selected ? "active" : ""}`} key={at} tabIndex={-1}
          ref={at === exchanges.length - 1 ? newest : undefined} aria-label={`Answer to: ${question}`}>
          <p className="memory-q"><span>{question}</span><small>{scoped}</small></p>
          <div className="memory-answer">
            <AnswerMarkdown text={answer.answer} onCite={label => onCite(label, at)} onOpenRef={onOpenFile} />
            {answer.action === "sync" && onSync && <p><button type="button" className="button button-primary" onClick={onSync}>Sync now</button></p>}
            <div className="answer-foot">
              <small>{kindOf(answer)} · {places} code location{places === 1 ? "" : "s"}
                {stats ? ` in ${stats.folders_covered} folder${stats.folders_covered === 1 ? "" : "s"}` : ""}
                {" · "}{answer.citations?.filter(c => c.kind !== "file").length ?? 0} commit sources</small>
              {note && <small className={`status-note ${note.tone}`}>{note.text}</small>}
              <AnswerActions question={question} answer={answer} active={at === selected} onShowEvidence={() => onShowEvidence(at)} onRated={onRated} />
              {answer.trace && <AnswerTrace trace={answer.trace} />}
            </div>
          </div></article>;
      })}
      {live && <article className="memory-exchange memory-exchange--live" aria-label={`Deepest answer in progress: ${live.run.question}`}>
        <p className="memory-q"><span>{live.run.question}</span><small>{scopeText(live.run.scope)}</small></p>
        <RunProgress run={live.run} reconnecting={live.reconnecting} busy={live.busy} problem={live.problem}
          onCancel={live.onCancel} onResume={live.onResume} />
        {live.run.files.length > 0 && <details className="walk__files">
          <summary>Show what has been read so far ({readCount(live.run)} files)</summary>
          <RunFiles files={live.run.files} onOpenFile={onOpenFile} />
        </details>}
      </article>}
      {busy && !live && <p className="memory-status" role="status"><span className="spinner" aria-hidden="true" />Searching code, commits and contributors…</p>}
    </div>
    <div className="sr-only" role="status">{announcement}</div>
  </>;
}
