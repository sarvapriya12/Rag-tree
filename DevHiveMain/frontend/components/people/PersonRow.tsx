"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useApp } from "@/lib/app";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { useProject } from "@/lib/project";
import { KEYS, write } from "@/lib/storage";
import Avatar from "@/components/people/Avatar";
import RepoPicker from "@/components/people/RepoPicker";
import { reach, roleChange, type Access } from "@/components/people/access";
import type { PendingPerson, Person } from "@/types";

/** One thing is being asked at a time: nothing, a role change, the repository editor, or that editor's check, or a removal. */
type Mode = "view" | "role" | "repos" | "repos-check" | "remove";

/** One member. Every change that cannot be undone by the person themselves asks first and says what will happen. A
 *  refusal from the server is shown as it was written, next to the row. */
export default function PersonRow({ person, me, canManage, access, onChanged }: {
  person: Person; me: boolean; canManage: boolean; access: Access; onChanged: () => Promise<void>;
}) {
  const { project, roles, repositories, reload } = useProject();
  const { reloadProjects } = useApp();
  const router = useRouter();
  const notify = useNotify();
  const [mode, setMode] = useState<Mode>("view");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [roleDraft, setRoleDraft] = useState(person.role_id ?? "");
  const [repoDraft, setRepoDraft] = useState<string[] | null>(person.repository_ids);
  const [safe, setSafe] = useState<HTMLButtonElement | null>(null);
  const firstOption = useRef<HTMLInputElement>(null);
  const url = `/projects/${project.id}/people/${person.user_id}`;
  const id = person.user_id;

  const current = roles.find(role => role.id === person.role_id);
  const wanted = roles.find(role => role.id === roleDraft);
  const editable = canManage && access.canChange(person);
  const canEditRepositories = editable && !me && access.repositories.length > 1;  // the server refuses a change to your own
  const canRemove = me ? !person.is_owner : editable;
  const roleOptions = roles.filter(role => access.canGive(role) || role.id === person.role_id);

  useEffect(() => { setRoleDraft(person.role_id ?? ""); }, [person.role_id]);
  // When one control is replaced by another, focus follows to the new one instead of falling back to the page.
  // The safe button gets it first, because the other one changes access.
  useEffect(() => { if (mode === "role" || mode === "repos-check" || mode === "remove") safe?.focus(); }, [mode, safe]);
  useEffect(() => { if (mode === "repos") firstOption.current?.focus(); }, [mode]);

  // Closing a question hands focus back to the control that opened it, once that control is on the page again.
  const refocus = useRef<string | null>(null);
  useEffect(() => {
    if (mode !== "view" || !refocus.current) return;
    document.getElementById(`${refocus.current}-${id}`)?.focus();
    refocus.current = null;
  }, [mode, id]);
  function close(target: string) { refocus.current = target; setMode("view"); setProblem(""); }

  /** Runs one change; the server's own words are the error. */
  async function attempt(work: () => Promise<void>, done: string, fallback: string): Promise<boolean> {
    setBusy(true); setProblem("");
    try { await work(); notify.ok(done); return true; }
    catch (error) { setProblem(message(error, fallback)); return false; }
    finally { setBusy(false); }
  }

  async function saveRole() {
    const ok = await attempt(async () => {
      await api(url, "PUT", { role_id: roleDraft });
      await Promise.all([onChanged(), reload()]);  // the signed-in person's own permissions may have changed too
    }, `${me ? "You are" : `${person.name} is`} now ${wanted?.name}.`, "Could not change the role");
    if (ok) close("person-role");
  }
  async function saveRepositories() {
    const ok = await attempt(async () => {
      await api(url, "PUT", repoDraft === null ? { all_repositories: true } : { repository_ids: repoDraft });
      await onChanged();
    }, "Repository access saved.", "Could not save repository access");
    if (ok) close("person-change");
  }
  async function remove() {
    const ok = await attempt(async () => { await api(url, "DELETE"); }, me ? "You left this workspace." : `${person.name} was removed.`,
      me ? "Could not leave this workspace" : "Could not remove this person");
    if (!ok) return;
    if (me) {
      // Leaving: forget this as the last workspace and refresh the list, or "/" would send you straight back in.
      write(KEYS.lastWorkspace, null);
      await reloadProjects();
      router.push("/");
    } else {
      await onChanged();
      document.querySelector<HTMLElement>("#main h1")?.focus();
    }
  }

  const narrowing = repoDraft !== null && (person.repository_ids === null || person.repository_ids.some(item => !repoDraft.includes(item)));
  const who = me ? "You" : "They";
  return <li className="person">
    <div className="person__main">
      <Avatar name={person.name} url={person.avatar_url} />
      <div className="person__who"><strong>{person.name}{me ? " (you)" : ""}</strong>
        {(person.github_login || person.email) && <small>{person.github_login ? `@${person.github_login}` : person.email}</small>}</div>
      {editable ? <div className="person__role">
        <select id={`person-role-${id}`} aria-label={`Role for ${person.name}`} value={roleDraft} disabled={busy || mode !== "view"}
          onChange={event => { setRoleDraft(event.target.value); setProblem(""); }}>
          {roleOptions.map(role => <option key={role.id} value={role.id}>{role.name}</option>)}</select>
        {roleDraft !== (person.role_id ?? "") && mode === "view" && <button type="button" className="button button-secondary" disabled={busy}
          onClick={() => setMode("role")}>Save role<span className="sr-only"> for {person.name}</span></button>}
      </div> : <span className="person__role">{person.role_name}</span>}
      {canRemove && mode !== "remove" && <button type="button" id={`person-remove-${id}`} className="text-button danger"
        onClick={() => { setProblem(""); setMode("remove"); }}>{me ? "Leave" : "Remove"}<span className="sr-only"> {me ? "this workspace" : person.name}</span></button>}
    </div>
    <p className="person__access">Can see: {reach(person.repository_ids, repositories)}
      {canEditRepositories && mode === "view" && <button type="button" id={`person-change-${id}`} className="text-button"
        onClick={() => { setRepoDraft(person.repository_ids); setProblem(""); setMode("repos"); }}>Change<span className="sr-only"> repositories for {person.name}</span></button>}</p>

    {mode === "role" && wanted && <div className="confirm confirm--note" role="group" aria-label={`Change role for ${person.name}`}>
      <p>Change {me ? "your" : `${person.name}'s`} role from {person.role_name} to {wanted.name}? {roleChange(current, wanted, who)}</p>
      <div className="confirm__actions">
        <button type="button" ref={setSafe} className="button button-secondary" onClick={() => { setRoleDraft(person.role_id ?? ""); close("person-role"); }}>Cancel</button>
        <button type="button" className="button button-primary" disabled={busy} onClick={() => void saveRole()}>Yes, change role</button></div>
    </div>}

    {(mode === "repos") && <div className="person__editor">
      <RepoPicker repositories={access.repositories} value={repoDraft} onChange={setRepoDraft} allowAll={!access.limited} firstRef={firstOption} />
      <div className="confirm__actions">
        <button type="button" className="button button-primary" disabled={busy || (repoDraft !== null && !repoDraft.length)} onClick={() => setMode("repos-check")}>Save</button>
        <button type="button" className="button button-secondary" onClick={() => close("person-change")}>Cancel</button></div>
    </div>}
    {mode === "repos-check" && <div className="confirm confirm--note" role="group" aria-label={`Check repository access for ${person.name}`}>
      <p>{repoDraft === null ? `${person.name} will see every repository in this workspace.` :
        `${person.name} will see only ${reach(repoDraft, repositories)}.${narrowing ? " The other repositories will disappear for them." : ""}`}</p>
      <div className="confirm__actions">
        <button type="button" ref={setSafe} className="button button-secondary" onClick={() => setMode("repos")}>Back</button>
        <button type="button" className="button button-primary" disabled={busy} onClick={() => void saveRepositories()}>Yes, save access</button></div>
    </div>}

    {mode === "remove" && <div className="confirm" role="group" aria-label={me ? "Leave this workspace" : `Remove ${person.name}`}>
      <p>{me ? "Leave this workspace? You lose access to its repositories until someone adds you again."
        : `Remove ${person.name} from this workspace? They lose access to its repositories. Nothing changes on GitHub.`}</p>
      <div className="confirm__actions">
        <button type="button" ref={setSafe} className="button button-secondary" onClick={() => close("person-remove")}>Cancel</button>
        <button type="button" className="button button-danger" disabled={busy} onClick={() => void remove()}>{me ? "Yes, leave" : `Yes, remove ${person.name}`}</button></div>
    </div>}
    {problem && <p className="error person__problem" role="alert">{problem}</p>}
  </li>;
}

/** Someone invited who has not signed in yet. Managers only; cancelling is shown only when the server would allow it. */
export function PendingRow({ item, access, onChanged }: { item: PendingPerson; access: Access; onChanged: () => Promise<void> }) {
  const { project, repositories } = useProject();
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const label = item.kind === "github" ? `@${item.github_login}` : item.email;

  async function copy() {
    try { await navigator.clipboard.writeText(`${window.location.origin}/login`); notify.ok("Sign-in link copied."); }
    catch { notify.error(`Could not copy. The link is ${window.location.origin}/login`); }
  }
  async function cancel() {
    setBusy(true); setProblem("");
    try { await api(`/projects/${project.id}/invites/${item.id}`, "DELETE"); notify.ok("Invitation cancelled."); await onChanged(); }
    catch (error) { setProblem(message(error, "Could not cancel the invitation")); setBusy(false); }
  }
  return <li className="person person--pending">
    <div className="person__main">
      <Avatar name={label ?? "?"} url={item.avatar_url} />
      <div className="person__who"><strong>{label}</strong>
        <small>{item.kind === "github" ? "Waiting for them to sign in with GitHub" : "Waiting for them to sign up"} · {item.role_name} · can see {reach(item.repository_ids, repositories)}</small></div>
      <button type="button" className="text-button" onClick={() => void copy()}>Copy sign-in link<span className="sr-only"> for {label}</span></button>
      {access.canCancel(item) && <button type="button" className="text-button danger" disabled={busy} onClick={() => void cancel()}>Cancel invitation<span className="sr-only"> for {label}</span></button>}
    </div>
    {problem && <p className="error person__problem" role="alert">{problem}</p>}
  </li>;
}
