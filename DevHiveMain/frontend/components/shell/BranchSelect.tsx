"use client";

import { useEffect, useRef, useState } from "react";
import type { RepositoryState } from "@/lib/repository";

/** The branch of the repository in view. Arrow-keying through a closed select changes its value on every press, so
 *  only a click, Enter or leaving the control switches branch (the page then reloads for it). */
export default function BranchSelect({ repo }: { repo: RepositoryState }) {
  const { branch, branches, setBranch } = repo;
  const [draft, setDraft] = useState<string | null>(null);
  const pointer = useRef(false);
  useEffect(() => { setDraft(null); }, [repo.repo.id, branch]);

  function commit(name: string | null) {
    setDraft(null);
    if (name && name !== branch) setBranch(name);
  }
  const shown = draft ?? branch;
  return <select className="branch-select" aria-label="Branch" value={shown}
    onPointerDown={() => { pointer.current = true; }}
    onChange={event => {
      setDraft(event.target.value);
      if (pointer.current) { pointer.current = false; commit(event.target.value); }
    }}
    onKeyDown={event => { if (event.key === "Enter") commit(draft); }}
    onBlur={() => commit(draft)}>
    {!branches.includes(shown) && <option value={shown}>{shown}</option>}
    {branches.map(name => <option key={name} value={name}>{name}</option>)}
  </select>;
}
