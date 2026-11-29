"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import type { Answer } from "@/types";

/** The question as a heading, the answer, and the places it came from: `path:start-end` and short commit ids. */
export function asMarkdown(question: string, answer: Answer): string {
  const places = (answer.files?.length ? answer.files : answer.snippets ?? []).map(item =>
    item.start_line && item.end_line ? `${item.path}:${item.start_line}-${item.end_line}` : item.path);
  const commits = answer.citations.filter(item => item.kind !== "file").map(item => `${item.sha.slice(0, 7)} ${item.message.split("\n")[0]}`.trim());
  const sources = [...new Set([...places, ...commits])];
  return `# ${question}\n\n${answer.answer.trim()}\n${sources.length ? `\n## Sources\n\n${sources.map(source => `- ${source}`).join("\n")}\n` : ""}`;
}

/** Under each answer: show its evidence, copy it, and say whether it helped. */
export default function AnswerActions({ question, answer, active, onShowEvidence, onRated }: {
  question: string; answer: Answer; active: boolean; onShowEvidence: () => void; onRated: () => void;
}) {
  const notify = useNotify();
  const [rating, setRating] = useState<1 | -1 | null>(null);
  const [saving, setSaving] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(asMarkdown(question, answer));
      notify.ok("Copied as Markdown.");
    } catch { notify.error("Could not copy."); }
  }

  async function rate(value: 1 | -1) {
    if (!answer.question_id || saving) return;
    const next = rating === value ? null : value;
    setSaving(true);
    try {
      await api(`/questions/${answer.question_id}/rating`, "PUT", { rating: next ?? 0 });
      setRating(next);
      onRated();
    } catch (problem) { notify.error(message(problem, "Could not save your rating.")); }
    finally { setSaving(false); }
  }

  return <div className="answer-actions">
    <button type="button" className="mini-button" aria-pressed={active} onClick={onShowEvidence}>{active ? "Evidence shown" : "Show evidence"}</button>
    <button type="button" className="mini-button" onClick={() => void copy()}>Copy as Markdown</button>
    {answer.question_id && <>
      <button type="button" className="mini-button" aria-pressed={rating === 1} disabled={saving} onClick={() => void rate(1)}>This helped</button>
      <button type="button" className="mini-button" aria-pressed={rating === -1} disabled={saving} onClick={() => void rate(-1)}>This did not help</button>
    </>}
  </div>;
}
