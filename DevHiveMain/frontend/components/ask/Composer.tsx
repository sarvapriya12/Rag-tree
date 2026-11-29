"use client";

import Link from "next/link";
import { useEffect, type FormEvent, type KeyboardEvent, type RefObject } from "react";
import { useAi } from "@/lib/ai";
import { DEPTHS } from "@/lib/depth";
import type { AnswerStyle, Coverage, Depth } from "@/types";
import CoverageBanner from "./CoverageBanner";
import DepthControl from "./DepthControl";

export const MAX_QUESTION = 300;
/** How many related files a Deepest question may read. More files take longer and use more of the AI allowance. */
export const FILE_CHOICES = [20, 40, 80, 150];
const STYLES: { key: AnswerStyle; label: string; title: string }[] = [
  { key: "explain", label: "Explain", title: "Natural, thorough explanation with inline citations" },
  { key: "structured", label: "Structured", title: "Compact What/Where/History reference sections" },
  { key: "general", label: "General", title: "Conversational & conceptual explanation using repo code as examples" },
];

/** One line about who answers: names the AI that will be used and whose key it is, or says it is off. */
function AiLine({ workspaceOff }: { workspaceOff: boolean }) {
  const ai = useAi();
  if (workspaceOff) return <p className="ask__ai">This workspace sends no code to outside AI.</p>;
  if (!ai.providers) return null;
  if (!ai.active) return <p className="ask__ai">AI answers are off: add a Groq, Gemini, or NVIDIA key on your <Link href="/account">Account page</Link>.</p>;
  const own = ai.providers.some(row => row.active && row.configured);
  return <p className="ask__ai">Answers by {ai.summary} ({own ? "your key" : "the workspace key"}).</p>;
}

/** The question box with what it will search, how detailed to be, and the Ask button. */
export default function Composer({ question, onQuestion, onSubmit, busy, canAsk, depth, onDepth, style, onStyle, maxFiles, onMaxFiles, scope, onRemoveScope, onOpenScope,
  openFile, onSearchOnlyFile, coverage, branch, error, workspaceOff, inputRef }: {
  question: string; onQuestion: (text: string) => void; onSubmit: () => void; busy: boolean; canAsk: boolean;
  depth: Depth; onDepth: (depth: Depth) => void; style: AnswerStyle; onStyle: (style: AnswerStyle) => void;
  maxFiles: number; onMaxFiles: (count: number) => void;
  scope: string[]; onRemoveScope: (path: string) => void; onOpenScope: () => void;
  /** The file open beside the conversation, when it is outside the scope: offered as "+ search X only". */
  openFile?: string; onSearchOnlyFile: () => void;
  coverage: Coverage | null; branch: string; error: string; workspaceOff: boolean;
  inputRef: RefObject<HTMLTextAreaElement | null>;
}) {
  const info = DEPTHS.find(option => option.key === depth)!;
  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 168)}px`;
  }, [question, inputRef]);

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); onSubmit(); }
  }
  function submit(event: FormEvent) { event.preventDefault(); onSubmit(); }

  return <div className="ask__composer">
    <CoverageBanner coverage={coverage} branch={branch} />
    {error && <p className="memory-error" role="alert">{error}</p>}
    <div className="composer-scope">
      <span className="composer-scope__label">Searching</span>
      {scope.length === 0 && <span className="scope-chip scope-chip--all">Whole repository</span>}
      {scope.slice(0, 4).map(path => <span className="scope-chip" key={path} title={path}>
        <span>{path.split("/").pop()}</span>
        <button type="button" aria-label={`Stop searching ${path}`} onClick={() => onRemoveScope(path)}>×</button></span>)}
      {scope.length > 4 && <button type="button" className="scope-chip scope-chip--more" onClick={onOpenScope}>+{scope.length - 4} more</button>}
      {openFile && <button type="button" className="scope-chip scope-chip--add" onClick={onSearchOnlyFile}>+ search {openFile.split("/").pop()} only</button>}
      <button type="button" className="scope-chip scope-chip--add composer-scope__open" onClick={onOpenScope}>
        Where to look{scope.length ? ` (${scope.length})` : ""}</button>
    </div>
    <form className="composer" onSubmit={submit}>
      <textarea ref={inputRef} className="composer__input" aria-label="Ask a question about this code" rows={1}
        value={question} onChange={event => onQuestion(event.target.value.slice(0, MAX_QUESTION))} onKeyDown={onKeyDown}
        placeholder="Ask about the code… (Enter sends, Shift+Enter adds a line)" required minLength={2} maxLength={MAX_QUESTION} />
      <div className="composer__controls">
        <DepthControl value={depth} onChange={onDepth} disabled={busy} />
        <div className="depth" role="radiogroup" aria-label="Answer style">
          {STYLES.map(option => <button key={option.key} type="button" role="radio" aria-checked={style === option.key}
            title={option.title} className={`depth__opt ${style === option.key ? "depth__opt--on" : ""}`}
            onClick={() => onStyle(option.key)} disabled={busy}>{option.label}</button>)}
        </div>
      </div>
      {depth === "very_high" && <label className="composer__files">Read up to
        <select value={maxFiles} disabled={busy} onChange={event => onMaxFiles(Number(event.target.value))}>
          {FILE_CHOICES.map(count => <option key={count} value={count}>{count}</option>)}</select>
        related files</label>}
      {question.length > MAX_QUESTION - 60 && <span className="composer__count">{question.length}/{MAX_QUESTION}</span>}
      <button className="button button-primary composer__send" disabled={busy || !canAsk || question.trim().length < 2}>{busy ? "Asking…" : "Ask"}</button>
    </form>
    <p className="composer__hint"><strong>{info.label}:</strong> {info.detail}</p>
    <AiLine workspaceOff={workspaceOff} />
  </div>;
}
