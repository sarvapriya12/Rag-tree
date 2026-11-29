"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useDrawerToggle } from "@/lib/drawer";
import { useLoad } from "@/lib/useLoad";
import { useProject } from "@/lib/project";
import { ErrorState, Loading } from "@/components/common/Status";
import type { AiData, AiProviderRow, LocalModelStatus } from "@/types";

export type AiState = { wanted: boolean; data: AiData | null; error: string; loading: boolean; retry: () => void };

/** Asks `GET /projects/{id}/ai` once the drawer has been opened, so Overview does not call it on every visit. */
export function useAiData(): AiState {
  const { project } = useProject();
  const { open } = useDrawerToggle();
  const [wanted, setWanted] = useState(false);
  useEffect(() => { if (open) setWanted(true); }, [open]);
  const { data, error, loading, retry } = useLoad(() => wanted ? api<AiData>(`/projects/${project.id}/ai`) : Promise.resolve(null), [project.id, wanted]);
  return { wanted, data, error, loading, retry };
}

function keyOf(row: AiProviderRow): string {
  if (row.shared && row.personal) return "both";
  if (row.shared) return "workspace key";
  if (row.personal) return "your key";
  return "not set";
}

function localState(local: LocalModelStatus | undefined): string {
  if (!local || !local.enabled) return "Off";
  if (local.reachable === false) return "Not reachable on this machine";
  if (local.reachable === null) return "Not checked yet";
  if (local.model_present === false) return local.model ? `Model ${local.model} is not pulled` : "Model is not pulled";
  const tasks = local.tasks.length ? `, used for ${local.tasks.join(", ")}` : "";
  return `Ready: ${local.model ?? "model"}${tasks}`;
}

function checkModel(extras: AiData["extras"]): string {
  const { mode, ready } = extras.intent_model;
  return mode === "off" ? "off" : `${mode}, ${ready ? "ready" : "not trained for this embedding"}`;
}

function Loaded({ ai }: { ai: AiData }) {
  const remote = ai.providers.filter(row => row.provider !== "ollama");
  const local = ai.providers.find(row => row.provider === "ollama");
  return <div className="ai">
    <p className="ai__used">Used today: <strong>{ai.tokens.toLocaleString()}</strong> tokens{ai.daily_cap ? <> of {ai.daily_cap.toLocaleString()}</> : null}</p>
    <ul className="ai__list" aria-label="Providers">
      {remote.map(row => <li key={row.provider}><strong>{row.label}</strong><span>{keyOf(row)}{row.model ? ` · ${row.model}` : ""}</span></li>)}
      <li><strong>Local model</strong><span>{localState(local?.local)}</span></li>
    </ul>
    <ul className="ai__list" aria-label="Search helpers">
      <li><strong>Reranker</strong><span>{ai.extras.reranker.configured ? "on" : "off"}</span></li>
      <li><strong>Search hints from symbols</strong><span>{ai.extras.query_expansion === "symbols" ? "on" : "off"}</span></li>
      <li><strong>Question check model</strong><span>{checkModel(ai.extras)}</span></li>
    </ul>
    <p className="hint">Answers send the selected code excerpts to the provider that answers. Local models keep the code on this machine.{" "}
      <Link href="/how-it-works#data">What leaves this machine</Link></p>
  </div>;
}

/** The "AI and models" feature of Overview's drawer: what AI is configured and what it used today. */
export default function AiAndModels({ state }: { state: AiState }) {
  if (!state.wanted) return null;
  if (state.error) return <ErrorState message={state.error} onRetry={state.retry} />;
  if (state.loading || !state.data) return <Loading label="Loading AI status…" />;
  return <Loaded ai={state.data} />;
}
