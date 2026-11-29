"use client";

import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { useApp } from "@/lib/app";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { useProject } from "@/lib/project";
import { ErrorState, Loading } from "@/components/common/Status";
import type { AiState } from "@/components/overview/AiAndModels";
import type { AiPolicy, CctbPolicy, Repository } from "@/types";

function Rename() {
  const { project, reload } = useProject();
  const { reloadProjects } = useApp();
  const notify = useNotify();
  const [name, setName] = useState(project.name);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setName(project.name); }, [project.name]);
  const clean = name.trim();
  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await api(`/projects/${project.id}`, "PATCH", { name: clean });
      await Promise.all([reloadProjects(), reload()]);
      notify.ok("Workspace renamed.");
    } catch (problem) { notify.error(message(problem, "Could not rename the workspace")); }
    finally { setBusy(false); }
  }
  return <form className="stack" onSubmit={save}>
    <label>Workspace name<input value={name} onChange={event => setName(event.target.value)} minLength={2} maxLength={120} required /></label>
    <div><button className="button button-secondary" disabled={busy || clean === project.name || clean.length < 2}>Save</button></div>
  </form>;
}

function UnlinkRow({ repo, onChanged }: { repo: Repository; onChanged: () => Promise<void> }) {
  const { reload } = useProject();
  const notify = useNotify();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cancel, setCancel] = useState<HTMLButtonElement | null>(null);
  // When one control is replaced by another, focus follows to the new one instead of falling back to the page.
  // The safe button gets it first, because the other one deletes data.
  useEffect(() => { if (confirm) cancel?.focus(); }, [confirm, cancel]);

  async function unlink() {
    setBusy(true);
    try {
      await api(`/repositories/${repo.id}`, "DELETE");
      notify.ok(`Unlinked ${repo.full_name}.`);
      document.getElementById("panel-workspace-title")?.focus();
      await Promise.all([reload(), onChanged()]);
    } catch (problem) {
      notify.error(message(problem, "Could not unlink the repository"));
      setBusy(false);
    }
  }
  function close() {
    setConfirm(false);
    window.setTimeout(() => document.getElementById(`unlink-${repo.id}`)?.focus(), 0);
  }
  return <li>
    <div className="unlink__row"><span className="unlink__name">{repo.full_name}</span>
      {!confirm && <button type="button" id={`unlink-${repo.id}`} className="text-button danger" onClick={() => setConfirm(true)}>Unlink<span className="sr-only"> {repo.full_name}</span></button>}</div>
    {confirm && <div className="confirm" role="group" aria-label={`Unlink ${repo.full_name}`}>
      <p>Unlink {repo.full_name}? Its index, history and notes in DevHive are deleted. Nothing changes on GitHub.</p>
      <div className="confirm__actions">
        <button type="button" ref={setCancel} className="button button-secondary" onClick={close}>Cancel</button>
        <button type="button" className="button button-danger" disabled={busy} onClick={() => void unlink()}>Yes, unlink</button></div>
    </div>}
  </li>;
}

function Policy({ ai }: { ai: AiState }) {
  const { project } = useProject();
  const notify = useNotify();
  const [policy, setPolicy] = useState<AiPolicy | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setPolicy(ai.data?.policy ?? null); }, [ai.data]);
  if (ai.error) return <ErrorState message={ai.error} onRetry={ai.retry} />;
  if (!policy) return <Loading label="Loading AI policy…" />;

  async function change(next: Partial<Pick<AiPolicy, "remote_answers" | "remote_summaries">>) {
    if (!policy) return;
    const body = { remote_answers: policy.remote_answers, remote_summaries: policy.remote_summaries, ...next };
    setBusy(true);
    try {
      const saved = await api<AiPolicy>(`/projects/${project.id}/ai-policy`, "PUT", body);
      setPolicy({ ...policy, ...body, ...(saved ?? {}) });
      notify.ok("Saved.");
    } catch (problem) { notify.error(message(problem, "Could not save the AI policy")); }
    finally { setBusy(false); }
  }
  if (!policy.can_change) return <p className="muted">{policy.remote_answers ? "Code excerpts are sent to outside AI for answers." : "No code is sent to outside AI for answers."}{" "}
    {policy.remote_summaries ? "They are also sent for summaries after a sync." : "No code is sent for summaries after a sync."}</p>;
  return <div className="stack">
    <label className="overview-check"><input type="checkbox" checked={policy.remote_answers} disabled={busy}
      onChange={event => void change({ remote_answers: event.target.checked })} /> Send code excerpts to outside AI for answers</label>
    <label className="overview-check"><input type="checkbox" checked={policy.remote_summaries} disabled={busy}
      onChange={event => void change({ remote_summaries: event.target.checked })} /> Send code excerpts to outside AI for summaries after a sync</label>
  </div>;
}

/** The "Workspace" feature of Overview's drawer: rename it (owner), unlink a repository, and the AI policy. */
function CctbCadencePolicy() {
  const { project } = useProject();
  const notify = useNotify();
  const [policy, setPolicy] = useState<CctbPolicy | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api<CctbPolicy>(`/projects/${project.id}/cctb-policy`)
      .then(data => { if (active) setPolicy(data); })
      .catch(() => {});
    return () => { active = false; };
  }, [project.id]);

  if (!policy) return <Loading label="Loading CCTB cadence…" />;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!policy) return;
    setBusy(true);
    try {
      const saved = await api<CctbPolicy>(`/projects/${project.id}/cctb-policy`, "PUT", {
        dev_push_threshold: Number(policy.dev_push_threshold),
        repo_push_threshold: Number(policy.repo_push_threshold),
        enforcement_mode: policy.enforcement_mode,
        allow_web_create: false,
        default_thought: policy.default_thought,
        default_code: policy.default_code,
        default_business_before: policy.default_business_before,
        default_business_after: policy.default_business_after,
      });
      setPolicy(saved);
      notify.ok("Desktop CCTB cadence & defaults saved.");
    } catch (problem) {
      notify.error(message(problem, "Could not save CCTB cadence settings"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save}>
      <label>Developer pushes before CCTB trigger
        <input type="number" min={1} max={50} value={policy.dev_push_threshold} disabled={!project.is_owner || busy}
          onChange={e => setPolicy({ ...policy, dev_push_threshold: Number(e.target.value) || 1 })} />
      </label>
      <label>Repository GitHub pushes before CCTB trigger
        <input type="number" min={1} max={100} value={policy.repo_push_threshold} disabled={!project.is_owner || busy}
          onChange={e => setPolicy({ ...policy, repo_push_threshold: Number(e.target.value) || 1 })} />
      </label>
      <label>Widget push gate mode
        <select value={policy.enforcement_mode} disabled={!project.is_owner || busy}
          onChange={e => setPolicy({ ...policy, enforcement_mode: e.target.value as "soft_gate" | "strict_gate" })}>
          <option value="soft_gate">Soft gate (push succeeds &amp; pops CCTB form)</option>
          <option value="strict_gate">Strict gate (hold push until mandatory CCTB filled)</option>
        </select>
      </label>
      <label>Default Business Before value
        <input value={policy.default_business_before} disabled={!project.is_owner || busy} maxLength={2000}
          onChange={e => setPolicy({ ...policy, default_business_before: e.target.value })} />
      </label>
      <label>Default Business After value
        <input value={policy.default_business_after} disabled={!project.is_owner || busy} maxLength={2000}
          onChange={e => setPolicy({ ...policy, default_business_after: e.target.value })} />
      </label>
      {project.is_owner && <div><button className="button button-secondary" disabled={busy}>{busy ? "Saving…" : "Save cadence"}</button></div>}
    </form>
  );
}

export default function WorkspaceSettings({ ai, onChanged }: { ai: AiState; onChanged: () => Promise<void> }) {
  const { project, repositories, can } = useProject();
  const canUnlink = can("create_repository") && repositories.length > 0;
  return <div className="stack ov-tools">
    {project.is_owner && <><h3>Rename workspace</h3><Rename /></>}
    {canUnlink && <><h3>Unlink a repository</h3>
      <ul className="unlink">{repositories.map(repo => <UnlinkRow key={repo.id} repo={repo} onChanged={onChanged} />)}</ul></>}
    <h3>Desktop CCTB cadence</h3>
    <CctbCadencePolicy />
    <h3>Outside AI</h3>
    {ai.wanted ? <Policy ai={ai} /> : null}
  </div>;
}
