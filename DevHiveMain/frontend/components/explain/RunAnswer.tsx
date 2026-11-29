"use client";

import AnswerMarkdown from "@/components/common/AnswerMarkdown";
import { readCount } from "@/lib/explain";
import type { ExplainRun } from "@/types";
import { showFileNote } from "./RunFiles";

const PROVIDER = { groq: "Groq", gemini: "Gemini", nvidia: "NVIDIA NIM", ollama: "the local model" } as const;

/** The finished explanation, with what it rests on in one line. [S3] opens that file's note (under "File by file"), and
 *  `path:L12-L30` opens the file at those lines. */
export default function RunAnswer({ run, onOpenFile }: {
  run: ExplainRun; onOpenFile: (path: string, range?: { start: number; end: number } | null) => void;
}) {
  if (!run.answer) return null;
  const provider = run.provider ? PROVIDER[run.provider as keyof typeof PROVIDER] ?? run.provider : null;
  return <article className="run-answer" aria-label={run.mode === "walkthrough" ? "The walkthrough" : "The explanation"}>
    <AnswerMarkdown text={run.answer} onCite={showFileNote} onOpenRef={onOpenFile} />
    <p className="run-answer__foot">Read {readCount(run)} of {run.progress.files_total} files
      {run.progress.files_reused > 0 && ` · ${run.progress.files_reused} reused`}
      {provider && ` · written by ${provider}`}{run.tokens > 0 && ` · ${run.tokens.toLocaleString()} tokens`}
      {run.answer_status === "partial" && " · some files could not be read, see Not covered"}</p>
  </article>;
}
