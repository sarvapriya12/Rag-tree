"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type Node = { type: string; value?: string; url?: string; children?: Node[] };
// [S1] is a source label; `path/file.ts:L10-L20` (or :L10) is a place in the code. Both become buttons.
const REF = String.raw`[\w.\-/]+\.[A-Za-z0-9]{1,8}:L\d+(?:\s*[-–]\s*L?\d+)?`;
const MARKS = new RegExp(String.raw`\[(S\d+)\]|(${REF})`, "g");
const HAS_MARK = new RegExp(String.raw`\[S\d+\]|${REF}`);
const WHOLE_REF = new RegExp(`^${REF}$`);

/** A place in the code from text such as `src/a.ts:L10-L20`: the file and the lines to mark, if any. */
export function parseRef(text: string): { path: string; start: number; end: number } | null {
  const found = /^(.+?):L(\d+)(?:\s*[-–]\s*L?(\d+))?$/.exec(text.trim());
  if (!found) return null;
  const start = Number(found[2]);
  return { path: found[1], start, end: found[3] ? Math.max(start, Number(found[3])) : start };
}

/** Turns [S1] into a link to "#cite-S1", and (when `refs` is on) `path:L10-L20` into "#open-…", in prose and inline code
 *  only. Fenced code is left exactly as written. */
function marks(refs: boolean) {
  const walk = (node: Node) => {
    if (!node.children || node.type === "code" || node.type === "link") return;
    node.children = node.children.flatMap(child => {
      if (refs && child.type === "inlineCode" && child.value && WHOLE_REF.test(child.value.trim()))
        return [{ type: "link", url: `#open-${child.value.trim()}`, children: [child] }];
      if (child.type !== "text" || !child.value || !HAS_MARK.test(child.value)) { walk(child); return [child]; }
      const parts: Node[] = [];
      let last = 0;
      for (const match of child.value.matchAll(MARKS)) {
        const at = match.index ?? 0;
        if (match[2] && !refs) continue;
        if (at > last) parts.push({ type: "text", value: child.value.slice(last, at) });
        parts.push(match[1]
          ? { type: "link", url: `#cite-${match[1]}`, children: [{ type: "text", value: match[1] }] }
          : { type: "link", url: `#open-${match[2]}`, children: [{ type: "text", value: match[2] }] });
        last = at + match[0].length;
      }
      if (last < child.value.length) parts.push({ type: "text", value: child.value.slice(last) });
      return parts;
    });
  };
  return () => (tree: Node) => walk(tree);
}

/** Markdown where [S1] becomes a button that jumps to its evidence card and, when `onOpenRef` is given, `path:L10-L20`
 *  becomes a button that opens that file at those lines. */
export default function AnswerMarkdown({ text, onCite, onOpenRef }: {
  text: string; onCite: (label: string) => void; onOpenRef?: (path: string, range: { start: number; end: number }) => void;
}) {
  return <div className="md"><ReactMarkdown remarkPlugins={[remarkGfm, marks(Boolean(onOpenRef))]} components={{
    a: ({ href, children }) => {
      if (href?.startsWith("#cite-")) return <button type="button" className="cite-chip" aria-label={`Source ${href.slice(6)}: show its evidence`} onClick={() => onCite(href.slice(6))}>{children}</button>;
      const place = href?.startsWith("#open-") ? parseRef(href.slice(6)) : null;
      if (place && onOpenRef) return <button type="button" className="ref-chip" title={`Open ${place.path} at line ${place.start}`}
        onClick={() => onOpenRef(place.path, { start: place.start, end: place.end })}>{children}</button>;
      return <a href={href} target="_blank" rel="noopener noreferrer">{children}<span className="sr-only"> (opens in a new tab)</span></a>;
    },
  }}>{text}</ReactMarkdown></div>;
}
