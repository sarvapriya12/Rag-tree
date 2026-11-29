"use client";

import Link from "next/link";
import { useState } from "react";
import { ago } from "@/lib/format";
import type { Note } from "@/types";

const SHOWN = 10;
const cut = (text: string) => (text.length > 200 ? `${text.slice(0, 200).trimEnd()}…` : text);

/** Every note on the branch, newest first. A file note opens that file on Ask; a commit note selects the commit. */
export default function NotesList({ notes, projectId, repoId, branch, onSelectCommit }: {
  notes: Note[]; projectId: string; repoId: string; branch: string; onSelectCommit: (sha: string) => void;
}) {
  const [all, setAll] = useState(false);
  if (!notes.length) return <p className="muted">No notes on this branch yet.</p>;
  const shown = all ? notes : notes.slice(0, SHOWN);

  return <>
    <ul className="history-notes">{shown.map(note => <li key={note.id}>
      <p>{cut(note.body)}</p>
      <small className="history-notes__meta">{note.author} · {ago(note.created_at) ?? "date unknown"}</small>
      {note.kind === "file" && note.path
        ? <Link className="history-notes__target" href={`/w/${projectId}/r/${repoId}/ask?file=${encodeURIComponent(note.path)}&branch=${encodeURIComponent(branch)}`}>
            <span className="sr-only">Note on file </span><code>{note.path}</code><span className="sr-only"> (opens it in Ask)</span></Link>
        : note.sha && <button type="button" className="history-notes__target" onClick={() => onSelectCommit(note.sha!)}>
            <span className="sr-only">Note on commit </span><code>{note.sha.slice(0, 9)}</code> {note.commit_title}</button>}
    </li>)}</ul>
    {notes.length > SHOWN && <button type="button" className="text-button" onClick={() => setAll(value => !value)}>
      {all ? "Show fewer notes" : `Show all ${notes.length} notes`}</button>}
  </>;
}
