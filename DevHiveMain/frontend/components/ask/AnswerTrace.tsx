import { count } from "@/lib/format";
import type { Trace } from "@/types";

const INTENT: Record<string, string> = { show: "Show me the code", history: "Who changed what, and when", overview: "Overview", explain: "Explain how it works" };
const PROVIDER: Record<string, string> = { groq: "Groq", gemini: "Gemini", nvidia: "NVIDIA NIM", ollama: "Local model" };

/** How the answer was produced, in words: from the index, from a saved answer, or by which model. */
function how(trace: Trace): string {
  if (trace.routed === "show" || trace.routed === "history") return "From the index, no AI";
  if (trace.routed === "cache") return "Saved answer";
  if (trace.routed === "none") return "Nothing was indexed to search";
  if (!trace.provider) return "From the index (the AI did not answer)";
  return `${PROVIDER[trace.provider] ?? trace.provider} (${trace.local ? "on this machine" : "outside AI"})`;
}

function where(trace: Trace): string {
  const places = trace.scope.length === 0 ? "Whole repository"
    : trace.scope.slice(0, 3).join(", ") + (trace.scope.length > 3 ? ` and ${trace.scope.length - 3} more` : "");
  return `${places}, ${count(trace.scope_files, "file", "files")}`;
}

function search(trace: Trace): string {
  const found = `${count(trace.candidates, "piece", "pieces")} found, ${count(trace.windows, "code window", "code windows")} kept from ${trace.folders_with_code} of ${count(trace.folders_in_scope, "folder", "folders")}`;
  return trace.top_score === null ? found : `${found}; best match ${trace.top_score.toFixed(2)}`;
}

function cited(trace: Trace): string {
  const { valid, removed } = trace.citations;
  if (!valid) return removed ? `No sources cited, ${count(removed, "invalid label", "invalid labels")} removed` : "No sources cited";
  const base = `${count(valid, "source", "sources")} cited`;
  return removed ? `${base}, ${count(removed, "invalid label", "invalid labels")} removed` : base;
}

function covered(trace: Trace): string {
  const { known, indexed_files: indexed, eligible_files: eligible } = trace.coverage;
  return known && indexed !== null && eligible !== null ? `${indexed.toLocaleString()} of ${eligible.toLocaleString()} files indexed` : "may not cover every file";
}

/** The fold under an answer: what the search did, so a poor answer can be understood. Only a fresh answer has one. */
export default function AnswerTrace({ trace }: { trace: Trace }) {
  const rows: [string, string][] = [
    ["Question type", `${INTENT[trace.intent] ?? trace.intent}. ${how(trace)}`],
    ["Where", where(trace)],
    ["Search", search(trace)],
    ["Extra search words", trace.expansion.length ? trace.expansion.join(", ") : "none"],
    ["Citations", cited(trace)],
    ["Coverage", covered(trace)],
    ["Cost", `${count(trace.tokens, "token", "tokens")}, ${count(trace.llm_calls, "AI call", "AI calls")}, ${(trace.duration_ms / 1000).toFixed(1)} s`],
  ];
  return <details className="trace">
    <summary>How this was found</summary>
    <dl className="trace__list">{rows.map(([term, detail]) => <div key={term}><dt>{term}</dt><dd>{detail}</dd></div>)}</dl>
  </details>;
}
