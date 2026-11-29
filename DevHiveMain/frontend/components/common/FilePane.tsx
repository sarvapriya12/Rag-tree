"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { count, shortDate } from "@/lib/format";
import { asDate, qs } from "@/lib/query";
import CodeView from "@/components/common/CodeView";
import type { FileChange, FileContributor, FileResult } from "@/types";

type Note = { id: string; body: string; author: string; can_edit: boolean; updated_at: string };
type Review = { notes: Note[]; imports: string[]; used_by: string[]; changes: FileChange[]; contributors: FileContributor[] };
const HISTORY_ROWS = 6;
const message = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);

/**
 * A file opened beside the conversation: the code with the cited lines marked, what it imports and what uses it,
 * who changed it, and the team's notes on it. It is a side panel, not a modal: the conversation behind it stays usable.
 * Focus moves to its heading when it opens or changes file; closing it (button or Escape) is handled by the
 * parent, which returns focus to whatever opened it. `canWriteNotes` false turns off adding a note and says why.
 */
export default function FilePane({ repoId, branch, path, focus, onOpen, onClose, canWriteNotes = true }: {
  repoId: string; branch: string; path: string; focus?: { start: number; end: number } | null;
  onOpen: (path: string) => void; onClose: () => void; canWriteNotes?: boolean;
}) {
  const [file, setFile] = useState<FileResult | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState("");
  const [reviewError, setReviewError] = useState("");
  const [note, setNote] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const noteBox = useRef<HTMLTextAreaElement>(null);
  // The server keeps the 12 latest changes but counts every commit per person, so the larger of the two is the total.
  // The review does not always carry a commit address, but the file's own GitHub address names the repository.
  const repoUrl = file?.github_url?.split("/blob/")[0];
  const commitUrl = (change: FileChange) => change.url ?? (repoUrl ? `${repoUrl}/commit/${change.sha}` : null);
  const changed = review ? Math.max(review.changes.length, review.contributors.reduce((sum, person) => sum + person.commits, 0)) : 0;

  const loadReview = useCallback(async () => {
    setReview(await api<Review>(`/repositories/${repoId}/file-review${qs({ branch, path })}`));
  }, [repoId, branch, path]);

  useEffect(() => {
    let active = true;
    setFile(null); setReview(null); setError(""); setReviewError(""); setEditing(null); setNote("");
    api<FileResult>(`/repositories/${repoId}/file${qs({ branch, path })}`)
      .then(found => { if (active) setFile(found); })
      .catch(problem => { if (active) setError(message(problem, "Could not open this file")); });
    api<Review>(`/repositories/${repoId}/file-review${qs({ branch, path })}`)
      .then(found => { if (active) setReview(found); })
      .catch(problem => { if (active) setReviewError(message(problem, "Could not load the notes")); });
    return () => { active = false; };
  }, [repoId, branch, path, attempt]);

  useEffect(() => { heading.current?.focus(); }, [path]);
  // Escape closes the panel, but only while focus is inside it (so it never fights the page behind).
  useEffect(() => {
    const node = panel.current;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } };
    node?.addEventListener("keydown", onKey);
    return () => node?.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      if (editing) await api(`/repositories/${repoId}/file-review/notes/${editing}`, "PUT", { body: note });
      else await api(`/repositories/${repoId}/file-review/notes`, "POST", { branch, path, body: note });
      setNote(""); setEditing(null); await loadReview();
    } catch (problem) { setError(message(problem, "Could not save the note")); }
    finally { setBusy(false); }
  }

  return <aside ref={panel} className="file-pane" aria-labelledby="file-pane-title">
    <header className="file-pane__head">
      <div><small>Branch {branch}</small>
        <h2 id="file-pane-title" ref={heading} tabIndex={-1}><code>{path}</code></h2></div>
      {file?.github_url && <a className="text-link" href={file.github_url} target="_blank" rel="noreferrer">GitHub ↗<span className="sr-only"> (opens in a new tab)</span></a>}
      <button type="button" className="icon-button" onClick={onClose} aria-label="Close file">
        <span aria-hidden="true">×</span></button>
    </header>
    <div className="file-pane__body">
      {error && <div role="alert"><p className="error">{error}</p>
        {!file && <button type="button" className="button button-secondary" onClick={() => setAttempt(value => value + 1)}>Try again</button>}</div>}
      {!file && !error && <p className="muted" role="status"><span className="spinner" aria-hidden="true" /> Opening…</p>}
      {file?.indexed_snapshot && <p className="hint" role="status">GitHub could not be reached, so this is the copy from the last sync. Line numbers match your answers.</p>}
      {file && <CodeView code={file.content} path={file.path} githubUrl={file.github_url} highlight={focus ?? null} />}

      {reviewError && <p className="error" role="alert">{reviewError}</p>}
      {review && <section className="file-pane__related" aria-label="Related files">
        <div><strong>Imports</strong>{review.imports.length ? review.imports.map(item =>
          <button key={item} type="button" className="review-file-link" onClick={() => onOpen(item)}>{item}</button>) : <span>None indexed</span>}</div>
        <div><strong>Used by</strong>{review.used_by.length ? review.used_by.map(item =>
          <button key={item} type="button" className="review-file-link" onClick={() => onOpen(item)}>{item}</button>) : <span>None indexed</span>}</div>
      </section>}

      {review && <section className="file-pane__history" aria-label="History of this file">
        <h3>{changed ? `Changed in ${count(changed, "commit", "commits")}` : "No imported commit changed this file"}</h3>
        {review.changes.length > 0 && <ul>{review.changes.slice(0, HISTORY_ROWS).map(change => <li key={change.sha}>
          {commitUrl(change) ? <a href={commitUrl(change)!} target="_blank" rel="noreferrer"><code>{change.sha.slice(0, 7)}</code><span className="sr-only"> (opens in a new tab)</span></a> : <code>{change.sha.slice(0, 7)}</code>}
          <span className="file-pane__title">{change.message || "(no message)"}</span>
          <small>{change.author} · {shortDate(change.committed_at)}</small></li>)}</ul>}
        {review.contributors.length > 0 && <p className="file-pane__people"><strong>People</strong> {review.contributors.map(person =>
          `${person.person} (${person.commits})`).join(", ")}</p>}
      </section>}

      {review && <section className="file-pane__notes" aria-label="Notes on this file">
        <h3>{review.notes.length} note{review.notes.length === 1 ? "" : "s"} on this file</h3>
        {review.notes.map(item => <div className="thought-row" key={item.id}>
          <span className="avatar avatar-small" aria-hidden="true">{item.author.slice(0, 1).toUpperCase()}</span>
          <div><strong>{item.author}</strong><small>Updated {asDate(item.updated_at).toLocaleDateString()}</small><p>{item.body}</p></div>
          {item.can_edit && <button type="button" className="text-button" onClick={() => { setEditing(item.id); setNote(item.body); noteBox.current?.focus(); }}>
            Edit<span className="sr-only"> note by {item.author}</span></button>}</div>)}
        <form className="stack" onSubmit={save}>
          <label>{editing ? "Edit your note" : "Add a note"}<textarea ref={noteBox} value={note} onChange={event => setNote(event.target.value)} minLength={2} maxLength={5000}
            placeholder="What does this file do? What should the next reader know?" required /></label>
          <div className="review-note-actions"><button className="button button-secondary" disabled={busy || !canWriteNotes}
            aria-describedby={canWriteNotes ? undefined : "file-pane-note-reason"}>{editing ? "Save changes" : "Add note"}</button>
            {editing && <button type="button" className="text-button" onClick={() => { setEditing(null); setNote(""); }}>Cancel</button>}</div>
          {!canWriteNotes && <p className="hint" id="file-pane-note-reason">You need permission to write notes</p>}
        </form>
      </section>}
    </div>
  </aside>;
}
