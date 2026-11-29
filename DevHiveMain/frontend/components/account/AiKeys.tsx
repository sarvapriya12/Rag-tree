"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useAi } from "@/lib/ai";
import type { LlmSettings } from "@/types";

const HELP = {
  groq: { placeholder: "gsk_...", url: "https://console.groq.com/keys", site: "Groq Console",
    job: "Fast answers for Low and Medium questions." },
  gemini: { placeholder: "AIza...", url: "https://aistudio.google.com/apikey", site: "Google AI Studio",
    job: "Long, careful answers for High and Very high questions." },
  nvidia: { placeholder: "nvapi-...", url: "https://build.nvidia.com", site: "NVIDIA Build",
    job: "Long-context Nemotron answers for High, Very high, and Deepest runs." },
} as const;

/** One provider: save a key, replace it, or remove it. A saved key is never shown again, and the box is emptied the
 *  moment it is saved. Saving or removing reloads the shared AI state so the Ask page agrees at once. */
function ProviderKey({ settings, reload }: { settings: LlmSettings; reload: () => void }) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const keepRef = useRef<HTMLButtonElement>(null);
  const help = HELP[settings.provider];
  const name = settings.label ?? settings.provider;

  useEffect(() => { if (confirming) keepRef.current?.focus(); }, [confirming]);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      await api<LlmSettings>(`/auth/llm/${settings.provider}`, "PUT", { api_key: key.trim() });
      setKey("");
      reload();
      setMessage(`Your ${name} key is saved for your account.`);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Could not save key.");
    } finally { setBusy(false); }
  }

  async function remove() {
    setBusy(true); setError(""); setMessage("");
    try {
      await api(`/auth/llm/${settings.provider}`, "DELETE");
      setConfirming(false); setKey("");
      reload();
      setMessage(`Your ${name} key was removed.`);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "Could not remove key.");
    } finally { setBusy(false); }
  }

  function keep() {
    setConfirming(false);
    window.setTimeout(() => document.getElementById(`remove-key-${settings.provider}`)?.focus(), 0);
  }

  return <section className="stack account-key" aria-labelledby={`key-${settings.provider}-title`}>
    <h3 id={`key-${settings.provider}-title`}>{name}</h3>
    <p className="muted">{help.job}</p>
    <p className="connection-state">{settings.configured ? "Your own key is in use" : settings.shared ? "Workspace key active" : "No key configured"} · {settings.model}</p>
    <form className="stack" onSubmit={save}>
      <label>{name} API key<input type="password" value={key} onChange={event => setKey(event.target.value)}
        minLength={20} maxLength={300} autoComplete="new-password" spellCheck={false} placeholder={help.placeholder} required /></label>
      <div className="groq-actions">
        <button className="button button-primary" disabled={busy || !key.trim()}>{settings.configured ? "Replace my key" : settings.shared ? "Use my own key" : "Save key"}</button>
        {settings.configured && <button id={`remove-key-${settings.provider}`} type="button" className="button button-secondary" disabled={busy}
          aria-expanded={confirming} onClick={() => setConfirming(true)}>Remove my key</button>}
      </div>
    </form>
    {confirming && <div className="confirm" role="group" aria-labelledby={`confirm-key-${settings.provider}`}>
      <p id={`confirm-key-${settings.provider}`}><strong>Remove your {name} key?</strong> DevHive deletes it and cannot show it to you again.{" "}
        {settings.shared ? "Your questions will use the workspace key instead."
          : "Until you add another key, AI answers stop. Answers built from the code alone still work."}</p>
      <div className="confirm__actions">
        <button ref={keepRef} type="button" className="button button-secondary" onClick={keep}>Keep my key</button>
        <button type="button" className="button button-danger" disabled={busy} onClick={remove}>{busy ? "Removing…" : "Remove key"}</button>
      </div>
    </div>}
    <p className="hint">Get a key at <a href={help.url} target="_blank" rel="noopener noreferrer">{help.site}<span className="sr-only"> (opens in a new tab)</span></a>. DevHive never shows a saved key again.</p>
    {message && <p className="hint" role="status">{message}</p>}
    {error && <p className="error" role="alert">{error}</p>}
  </section>;
}

/** The person's own AI keys. The list comes from the shared `useAi` store, the same one the Ask page reads. */
export default function AiKeys() {
  const { providers, error, reload } = useAi();

  // Account always asks again, so a key changed in another tab or by a sign-in that removed keys is not shown stale.
  useEffect(() => { reload(); }, [reload]);

  return <section className="panel groq-settings" aria-labelledby="ai-keys-title">
    <h2 id="ai-keys-title">Your AI keys</h2>
    <p className="muted">DevHive uses two AI providers and switches to the other when one is busy. Add a key for either or both;
      a key set by your workspace works without any setup. When you ask, only the relevant code snippets and your question
      are sent, and likely secrets never are.</p>
    {providers?.map(settings => <ProviderKey key={settings.provider} settings={settings} reload={reload} />)}
    {!providers && !error && <p className="muted" role="status">Loading your AI keys…</p>}
    {!providers && error && <p className="error" role="alert">Could not load your AI keys.{" "}
      <button type="button" className="text-button" onClick={reload}>Try again</button></p>}
  </section>;
}
