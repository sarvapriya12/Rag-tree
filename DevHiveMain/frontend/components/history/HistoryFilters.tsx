"use client";

import { FormEvent, useEffect, useState } from "react";
import type { FeedAuthor } from "@/types";

export type FilterChange = { author?: string | null; path?: string | null; notes?: string | null };

/** The three ways to narrow the commit list. They live in the address, so this only reports changes; the page
 *  pushes them. The path is applied on Enter or when the box loses focus, not on every key. */
export default function HistoryFilters({ authors, author, path, notesOnly, suggestions, onChange, onClear }: {
  authors: FeedAuthor[]; author: string; path: string; notesOnly: boolean; suggestions: string[];
  onChange: (change: FilterChange) => void; onClear: () => void;
}) {
  const [draft, setDraft] = useState(path);
  // Back and Forward change the address under the box.
  useEffect(() => { setDraft(path); }, [path]);

  const clean = (value: string) => value.trim().replace(/^\/+|\/+$/g, "");
  const apply = () => { const value = clean(draft); if (value !== path) onChange({ path: value || null }); };
  const submit = (event: FormEvent) => { event.preventDefault(); apply(); };
  const known = authors.some(person => person.person === author);

  return <form className="history-filters" onSubmit={submit}>
    <label>Person
      <select value={author} onChange={event => onChange({ author: event.target.value || null })}>
        <option value="">All people</option>
        {!known && author && <option value={author}>{author}</option>}
        {authors.map(person => <option key={person.person} value={person.person}>{person.person} ({person.commits})</option>)}
      </select></label>
    <label>File or folder
      <input value={draft} list="history-paths" placeholder="src/ or src/app.py" autoComplete="off" spellCheck={false}
        onChange={event => setDraft(event.target.value)} onBlur={apply} /></label>
    <datalist id="history-paths">{suggestions.map(item => <option key={item} value={item} />)}</datalist>
    <label className="history-check"><input type="checkbox" checked={notesOnly}
      onChange={event => onChange({ notes: event.target.checked ? "1" : null })} /> Only commits with notes</label>
    {(author || path || notesOnly) && <div><button type="button" className="text-button" onClick={onClear}>Clear filters</button></div>}
  </form>;
}
