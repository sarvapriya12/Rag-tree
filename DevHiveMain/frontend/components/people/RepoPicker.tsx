"use client";

import { useId, type RefObject } from "react";
import type { Repository } from "@/types";

/** Choose which repositories someone can see. With `allowAll` that is everything or an explicit list; without it (the
 *  signed-in person is limited, and the server refuses to hand out "all") only the list, from their own repositories. */
export default function RepoPicker({ repositories, value, onChange, allowAll, firstRef }: {
  repositories: Repository[]; value: string[] | null; onChange: (next: string[] | null) => void;
  allowAll: boolean; firstRef?: RefObject<HTMLInputElement | null>;
}) {
  const group = useId();  // the two radios are one group, so arrow keys move between them
  const list = value !== null && <div className="checkbox-grid">{repositories.map((repo, index) => <label key={repo.id} className="check-line">
    <input ref={!allowAll && index === 0 ? firstRef : undefined} type="checkbox" checked={value.includes(repo.id)}
      onChange={event => onChange(event.target.checked ? [...value, repo.id] : value.filter(id => id !== repo.id))} />
    {repo.full_name}</label>)}</div>;
  return <fieldset className="repo-picker">
    <legend>Repositories they can see</legend>
    {allowAll && <>
      <label className="check-line"><input ref={firstRef} type="radio" name={group} checked={value === null} onChange={() => onChange(null)} /> All repositories in this workspace</label>
      <label className="check-line"><input type="radio" name={group} checked={value !== null} onChange={() => onChange(value ?? repositories.slice(0, 1).map(repo => repo.id))} /> Only these</label>
    </>}
    {list}
  </fieldset>;
}
