"use client";

import { useEffect, useRef, useState } from "react";
import { Highlight, Prism, type PrismTheme } from "prism-react-renderer";

const LANGUAGES: Record<string, string> = {
  c: "c", h: "cpp", cc: "cpp", cpp: "cpp", cxx: "cpp", hh: "cpp", hpp: "cpp", hxx: "cpp",
  m: "objectivec", mm: "objectivec", java: "cpp", cs: "cpp", kt: "kotlin", swift: "swift",
  py: "python", ts: "tsx", tsx: "tsx", js: "jsx", jsx: "jsx", json: "json", yml: "yaml", yaml: "yaml",
  md: "markdown", css: "css", html: "markup", xml: "markup", go: "go", rs: "rust", sql: "sql",
};

function languageFor(path: string): string {
  const language = LANGUAGES[path.split(".").pop()?.toLowerCase() ?? ""] ?? "plain";
  return language === "plain" || Prism.languages[language] ? language : "plain";
}

const LINE_HEIGHT = 22;

// Colours come from tokens.css (--tok-*), so code panels are light in the light theme and dark in the dark one,
// and every colour is checked at 4.5:1 on the panel and on a highlighted line (scripts/ui-audit/contrast-tokens.py).
const THEME: PrismTheme = {
  plain: { color: "var(--tok-plain)", backgroundColor: "var(--code-bg)" },
  styles: [
    { types: ["comment", "prolog", "doctype", "cdata"], style: { color: "var(--tok-comment)", fontStyle: "italic" } },
    { types: ["punctuation", "operator"], style: { color: "var(--tok-punct)" } },
    { types: ["keyword", "atrule", "important", "selector", "tag", "builtin", "rule"], style: { color: "var(--tok-keyword)" } },
    { types: ["string", "char", "attr-value", "regex", "url", "inserted"], style: { color: "var(--tok-string)" } },
    { types: ["number", "boolean", "constant", "symbol", "deleted"], style: { color: "var(--tok-number)" } },
    { types: ["function", "class-name", "maybe-class-name"], style: { color: "var(--tok-function)" } },
    { types: ["attr-name", "property", "variable", "namespace"], style: { color: "var(--tok-tag)" } },
  ],
};

export default function CodeView({ code, path, startLine = 1, highlight, githubUrl, compact = false }: {
  code: string; path: string; startLine?: number | null;
  /** Inclusive line numbers (as shown in the gutter) to emphasise and scroll to. */
  highlight?: { start: number; end: number } | null;
  githubUrl?: string | null; compact?: boolean;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const first = startLine ?? 1;

  const markStart = highlight?.start;
  useEffect(() => {
    if (markStart === undefined || !scroller.current) return;
    const offset = (markStart - first) * LINE_HEIGHT;
    scroller.current.scrollTop = Math.max(0, offset - scroller.current.clientHeight / 3);
  }, [markStart, first, code]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch { /* clipboard can be unavailable; the code stays selectable */ }
  }

  return <div className={`code-view ${compact ? "compact" : ""}`}>
    <div className="code-toolbar"><span className="code-file-dot"/><strong title={path}>{compact ? path.split("/").pop() : path}</strong>
      <span className="code-tools">
        {githubUrl && <a href={githubUrl} target="_blank" rel="noreferrer">GitHub ↗<span className="sr-only"> (opens in a new tab)</span></a>}
        <button type="button" onClick={copy}>{copied ? "Copied" : "Copy"}<span className="sr-only"> code from {path.split("/").pop()}</span></button>
        <span className="sr-only" role="status">{copied ? "Code copied" : ""}</span>
      </span></div>
    <div className="code-scroll" ref={scroller} role="region" tabIndex={0} aria-label={`Source code for ${path}`}>
      <Highlight theme={THEME} code={code.replace(/\n$/, "")} language={languageFor(path)}>
        {({ tokens, getTokenProps }) => <div className="code-lines">{tokens.map((line, index) => {
          const number = startLine ? first + index : null;
          const marked = !!highlight && number !== null && number >= highlight.start && number <= highlight.end;
          return <div key={index} className={`code-line ${marked ? "marked" : ""}`}>
            <span className="code-line-number">{marked && <span className="sr-only">cited: </span>}{number ?? "·"}</span>
            <code>{line.length === 1 && line[0].empty ? " " : line.map((token, i) => {
              const props = getTokenProps({ token });
              return <span key={i} className={props.className} style={props.style}>{props.children}</span>;
            })}</code></div>;
        })}</div>}
      </Highlight>
    </div>
  </div>;
}
