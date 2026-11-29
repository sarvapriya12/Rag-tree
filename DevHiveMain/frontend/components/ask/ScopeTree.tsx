"use client";

import { Fragment, type CSSProperties, useEffect, useMemo, useRef, useState } from "react";
import { FileIcon, FolderIcon } from "@/components/common/TreeIcons";
import { buildScopeTree, stateOf, summarize, toggle, type ScopeNode } from "@/lib/scope";
import type { ScopeFile } from "@/types";

/** Offer line breaks after underscores and before capitals, so a wrapped name splits where a person would split it. */
function breakable(name: string) {
  return name.split(/(?<=_)|(?<=[a-z0-9])(?=[A-Z])/).map((part, at) => <Fragment key={at}>{at > 0 && <wbr />}{part}</Fragment>);
}

type Row = { node: ScopeNode; depth: number; open: boolean };

function rowsFor(root: ScopeNode, expanded: Set<string>, filter: string): Row[] {
  const needle = filter.trim().toLowerCase();
  const memo = new Map<string, boolean>();
  // A node is shown while filtering when it, or anything below it, matches.
  const hasMatch = (node: ScopeNode): boolean => {
    let found = memo.get(node.path);
    if (found === undefined) {
      found = node.path.toLowerCase().includes(needle) || node.children.some(hasMatch);
      memo.set(node.path, found);
    }
    return found;
  };
  const rows: Row[] = [];
  const walk = (node: ScopeNode, depth: number) => {
    for (const child of node.children) {
      if (needle && !hasMatch(child)) continue;
      const open = !child.file && (expanded.has(child.path) || (!!needle && child.children.some(hasMatch)));
      rows.push({ node: child, depth, open });
      if (open) walk(child, depth + 1);
    }
  };
  walk(root, 0);
  return rows;
}

/** A checkbox that can show "some of the children are selected". */
function Check({ state, label, onChange }: { state: "all" | "some" | "none"; label: string; onChange: () => void }) {
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => { if (box.current) box.current.indeterminate = state === "some"; }, [state]);
  return <>
    <input ref={box} type="checkbox" className="scope-check-input" checked={state === "all"} onChange={onChange} aria-label={label} />
    <span className={`scope-check scope-check--${state}`} aria-hidden="true" />
  </>;
}

/**
 * The one file tree. A checkbox picks what a question may search; the arrow button opens the file to read.
 * Each row is a native checkbox named with its full path, so it works with a keyboard and a screen reader.
 */
export default function ScopeTree({ files, selected, onChange, hits, ready = true, onOpen, problem, onRetry }: {
  files: ScopeFile[]; selected: string[]; onChange: (next: string[]) => void;
  /** Open a file beside the conversation. */
  onOpen?: (path: string) => void;
  /** Paths of files that appear in the current answer's evidence. */
  hits?: Set<string>; ready?: boolean;
  /** The files could not be loaded: say so, and offer to try again. */
  problem?: string; onRetry?: () => void;
}) {
  const root = useMemo(() => buildScopeTree(files), [files]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState("");
  const rows = useMemo(() => rowsFor(root, expanded, filter), [root, expanded, filter]);
  const hitCounts = useMemo(() => {
    const counts = new Map<string, number>();
    hits?.forEach(path => {
      const parts = path.split("/");
      for (let i = 1; i <= parts.length; i++) {
        const key = parts.slice(0, i).join("/");
        counts.set(key, (counts.get(key) ?? 0) + 1);
      }
    });
    return counts;
  }, [hits]);
  const chosen = useMemo(() => summarize(files, selected), [files, selected]);

  function flip(path: string) {
    setExpanded(current => {
      const next = new Set(current);
      if (!next.delete(path)) next.add(path);
      return next;
    });
  }

  return <div className="scope">
    <div className="scope__tools">
      <input type="search" className="scope__search" value={filter} onChange={event => setFilter(event.target.value)}
        placeholder="Filter folders and files" aria-label="Filter folders and files" />
      <div className="scope__chips">
        <button type="button" className={`scope__all ${selected.length === 0 ? "scope__all--on" : ""}`}
          aria-pressed={selected.length === 0} onClick={() => onChange([])}>Whole repository</button>
        {selected.length > 0 && <button type="button" className="text-button" onClick={() => onChange([])}>Clear selection</button>}
      </div>
      <p className="scope__summary" aria-live="polite">
        {files.length === 0 ? "Nothing to select yet" :
          selected.length === 0 ? `Searching all ${chosen.files} files (${chosen.chunks} code blocks)` :
          `${selected.length} selected: ${chosen.files} file${chosen.files === 1 ? "" : "s"}, ${chosen.chunks} code blocks`}
      </p>
    </div>
    {problem ? <div className="scope__empty" role="alert"><p>Could not load the files: {problem}</p>
      {onRetry && <button type="button" className="button button-secondary" onClick={onRetry}>Try again</button>}</div> :
      files.length === 0 ? <p className="scope__empty">{ready ?
      "No indexed files on this branch." : "This branch is not indexed yet. Use Sync at the top of the page."}</p> :
      rows.length === 0 ? <p className="scope__empty">No folder or file matches “{filter}”.</p> :
      <ul className="scope__tree" aria-label="Folders and files to search">
        {rows.map(({ node, depth, open }) => {
          const state = stateOf(node.path, selected);
          const hit = hitCounts.get(node.path) ?? 0;
          const size = node.file ? `${node.chunks} code block${node.chunks === 1 ? "" : "s"}` : `${node.files} file${node.files === 1 ? "" : "s"}`;
          return <li key={node.path}
            className={`scope-row ${state === "all" ? "scope-row--selected" : state === "some" ? "scope-row--partial" : ""}`}
            style={{ "--depth": depth } as CSSProperties}>
            {node.file ? <span className="scope-row__chev scope-row__chev--blank" aria-hidden="true" /> :
              <button type="button" className={`scope-row__chev ${open ? "scope-row__chev--open" : ""}`}
                aria-expanded={open} aria-label={`${node.name} folder contents`} onClick={() => flip(node.path)}>›</button>}
            <label className="scope-row__body" title={node.path}>
              <Check state={state} label={`Search ${node.path}${node.file ? "" : " (folder)"}`}
                onChange={() => onChange(toggle(root, selected, node.path))} />
              {node.file ? <FileIcon name={node.name} /> : <FolderIcon open={open} />}
              <span className="scope-row__name">{breakable(node.name)}</span>
              {hit > 0 && <span className="scope-row__hit"><span aria-hidden="true">{node.file ? "" : hit}</span>
                <span className="sr-only">used in the last answer</span></span>}
              <span className="scope-row__count">{size}</span>
            </label>
            {node.file && onOpen && <button type="button" className="scope-row__open" onClick={() => onOpen(node.path)}
              aria-label={`Read ${node.path}`}><span aria-hidden="true">↗</span></button>}
          </li>;
        })}
      </ul>}
  </div>;
}
