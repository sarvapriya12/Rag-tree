"use client";

import { useState, type ReactNode } from "react";
import AnswerMarkdown from "@/components/common/AnswerMarkdown";
import { FILE_STATUS_TEXT, SKIP_TEXT } from "@/lib/explain";
import type { ExplainFile } from "@/types";

type OpenFile = (path: string, range?: { start: number; end: number } | null) => void;

/** A fold whose body is built only once it has been opened: a run can list hundreds of files. */
function Fold({ className, summary, defaultOpen = false, id, children }: {
  className: string; summary: ReactNode; defaultOpen?: boolean; id?: string; children: () => ReactNode;
}) {
  const [opened, setOpened] = useState(defaultOpen);
  return <details className={className} id={id} open={defaultOpen || undefined}
    onToggle={event => { if (event.currentTarget.open) setOpened(true); }}>
    <summary>{summary}</summary>
    {opened && children()}
  </details>;
}

/** Why a file has no note: not read yet, left out (and why), or the model did not manage it. */
function missing(file: ExplainFile): string {
  if (file.status === "skipped") return `Left out on purpose: ${file.skip_reason ? SKIP_TEXT[file.skip_reason] : "not read"}.`;
  if (file.status === "failed") return "The model did not write a note for this file. It is listed under Not covered.";
  return file.reason ? `Not read yet. ${file.reason[0].toUpperCase()}${file.reason.slice(1)}.` : "Not read yet.";
}

/** Jump to the note a [S3] label stands for: open its folder and its fold, and put the keyboard on it. */
export function showFileNote(label: string) {
  const fold = document.getElementById(`run-file-${label}`) as HTMLDetailsElement | null;
  if (!fold) return;
  (fold.closest("details.runfolder") as HTMLDetailsElement | null)?.setAttribute("open", "");
  fold.open = true;
  fold.querySelector("summary")?.focus();
  fold.scrollIntoView({ block: "nearest" });
}

/** What a run has read, folder by folder and file by file. Each file's note opens in place; a `path:L12-L30` in a note
 *  opens that file beside the page. A status is always a word, never a colour alone. */
export default function RunFiles({ files, onOpenFile, openFolders = false }: { files: ExplainFile[]; onOpenFile: OpenFile; openFolders?: boolean }) {
  const groups = new Map<string, ExplainFile[]>();
  for (const file of files) groups.set(file.group || "(root)", [...(groups.get(file.group || "(root)") ?? []), file]);
  if (!files.length) return <p className="muted">No files were chosen.</p>;
  return <div className="runfiles">{[...groups.entries()].map(([group, rows]) => {
    const read = rows.filter(file => file.status === "done" || file.status === "reused").length;
    return <Fold key={group} className="runfolder" defaultOpen={openFolders}
      summary={<><strong title={group}>{group}</strong><span>{read} of {rows.length} read</span></>}>
      {() => <ul className="runfiles__list">{rows.map(file => <li key={file.path}>
        <Fold className="runfile" id={`run-file-${file.label}`}
          summary={<><span className="source-chip">{file.label}</span><span className="runfile__path" title={file.path}>{file.path}</span>
            <span className={`run-chip run-chip--${file.status}`}>{FILE_STATUS_TEXT[file.status]}{file.source === "cache" && file.status === "reused" ? " from before" : ""}</span></>}>
          {() => <div className="runfile__body">
            {file.text ? <AnswerMarkdown text={file.text} onCite={showFileNote} onOpenRef={onOpenFile} /> : <p className="muted">{missing(file)}</p>}
            <p className="runfile__foot"><button type="button" className="mini-button" onClick={() => onOpenFile(file.path)}>Open file<span className="sr-only"> {file.path}</span></button>
              {file.role !== "scope" && file.reason && <small>{file.reason}</small>}</p>
          </div>}
        </Fold></li>)}</ul>}
    </Fold>;
  })}</div>;
}
