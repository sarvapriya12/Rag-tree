"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { useDrawerToggle } from "@/lib/drawer";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { permissionLabel } from "@/lib/permissions";
import { useProject } from "@/lib/project";
import { Loading } from "@/components/common/Status";
import Avatar from "@/components/people/Avatar";
import RepoPicker from "@/components/people/RepoPicker";
import { makeAccess } from "@/components/people/access";
import type { AddPersonResult, GitHubLookup, PeopleData, Suggestion } from "@/types";

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/** The "Add someone" feature of People's drawer: a GitHub username (or an email), a role, and which repositories. Only
 *  roles and repositories the signed-in person may hand out are offered. Suggestions ask GitHub, so they load once the
 *  drawer has been opened. */
export default function AddPersonPanel({ data, onAdded }: { data: PeopleData | null; onAdded: () => Promise<void> }) {
  const { project, repositories, roles } = useProject();
  const { open } = useDrawerToggle();
  const notify = useNotify();
  const input = useRef<HTMLInputElement>(null);
  const asked = useRef(false);
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [who, setWho] = useState("");
  const [roleId, setRoleId] = useState("");
  const [picked, setPicked] = useState<string[] | null>(null);
  const [found, setFound] = useState<GitHubLookup | null>(null);
  const [outcome, setOutcome] = useState<AddPersonResult | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const access = useMemo(() => data && makeAccess({ isOwner: project.is_owner, permissions: project.permissions ?? [],
    mine: data.your_repository_ids, roles, repositories }), [data, project, roles, repositories]);
  const giveable = useMemo(() => (access ? roles.filter(access.canGive) : []), [access, roles]);
  const defaultRole = (giveable.find(role => role.name === "Member") ?? giveable[0])?.id ?? "";
  const role = giveable.find(item => item.id === roleId) ?? giveable.find(item => item.id === defaultRole);

  useEffect(() => {
    if (!open || asked.current || !data?.can_manage) return;
    asked.current = true;
    api<{ suggestions: Suggestion[] }>(`/projects/${project.id}/people/suggestions`)
      .then(result => setSuggestions(result.suggestions)).catch(() => setSuggestions([]));
  }, [open, data?.can_manage, project.id]);

  if (!data || !access) return <Loading label="Loading…" />;
  const typed = who.trim();
  const isEmail = EMAIL.test(typed);
  // A person limited to some repositories may only give access to those, and never "all": the server refuses it.
  const scope = access.limited ? (picked ?? access.repositories.map(repo => repo.id)) : picked;
  const choose = access.repositories.length > 1;
  const clear = () => { setFound(null); setOutcome(null); setProblem(""); };

  async function lookup() {
    clear(); setBusy(true);
    try { setFound(await api<GitHubLookup>(`/projects/${project.id}/people/lookup?login=${encodeURIComponent(typed)}`)); }
    catch (error) { setProblem(message(error, "Could not check that username")); }
    finally { setBusy(false); }
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    if (!role) return;
    setBusy(true); setProblem(""); setOutcome(null);
    try {
      const result = await api<AddPersonResult>(`/projects/${project.id}/people`, "POST",
        { role_id: role.id, repository_ids: scope, ...(isEmail ? { email: typed } : { github_login: typed }) });
      setOutcome(result); setWho(""); setFound(null); setPicked(null);
      setSuggestions(rows => rows.filter(item => item.login.toLowerCase() !== typed.toLowerCase()));
      if (result.status === "member") notify.ok(`${result.person?.name} was added as ${result.person?.role_name}.`);
      else notify.ok(`Saved. ${result.invite?.github_login ? `@${result.invite.github_login}` : result.invite?.email} joins when they sign in.`);
      await onAdded();
      input.current?.focus();
    } catch (error) { setProblem(message(error, "Could not add this person")); }
    finally { setBusy(false); }
  }

  async function copyLink() {
    try { await navigator.clipboard.writeText(`${window.location.origin}/login`); notify.ok("Sign-in link copied."); }
    catch { notify.error(`Could not copy. The link is ${window.location.origin}/login`); }
  }

  if (!giveable.length) return <p className="muted">Your role cannot give any role to someone else.</p>;
  return <div className="stack">
    <p className="muted">Type their GitHub username (or an email). This only gives them access inside DevHive; nothing changes on GitHub.</p>
    <form className="stack" onSubmit={add}>
      <label>GitHub username or email<input ref={input} value={who} onChange={event => { setWho(event.target.value); clear(); }}
        placeholder="octocat" required autoComplete="off" spellCheck={false} /></label>
      {typed && !isEmail && <div><button type="button" className="button button-secondary" disabled={busy} onClick={() => void lookup()}>Check this username</button></div>}
      {found && <div className="lookup" role="status">
        <Avatar name={found.login} url={found.avatar_url} />
        <div><strong>{found.name ?? found.login}</strong><small>@{found.login}</small>
          <small>{found.is_member ? "Already in this workspace" : found.is_pending ? "Already invited" :
            found.has_account ? `Has a DevHive account${found.account_name ? ` (${found.account_name})` : ""}: joins right away` :
              "No DevHive account yet: they join when they sign in with GitHub"}</small></div></div>}
      <label>Role<select value={role?.id ?? ""} onChange={event => setRoleId(event.target.value)} required>
        {giveable.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      {role && <p className="hint">{role.permissions.length ? `Can also: ${role.permissions.map(permissionLabel).join(", ")}.` : "Can read and ask questions only."}</p>}
      {choose && <RepoPicker repositories={access.repositories} value={scope} onChange={setPicked} allowAll={!access.limited} />}
      {!choose && access.limited && access.repositories[0] && <p className="hint">They will see {access.repositories[0].full_name}, the repository you can see.</p>}
      {problem && <p className="error" role="alert">{problem}</p>}
      <button className="button button-primary" disabled={busy || !typed || !role || (scope !== null && !scope.length)}>Add to workspace</button>
    </form>
    {outcome?.status === "pending" && <div className="lookup lookup--note" role="status">
      <div><strong>Waiting for {outcome.invite?.github_login ? `@${outcome.invite.github_login}` : outcome.invite?.email}</strong>
        <small>{outcome.invite?.kind === "email" && outcome.emailed === false ? "Email is not set up on this server, so nothing was sent. " : ""}
          They join as {outcome.invite?.role_name} as soon as they sign in{outcome.invite?.kind === "github" ? " with GitHub" : ""}. Send them the link:</small>
        <button type="button" className="button button-secondary" onClick={() => void copyLink()}>Copy sign-in link</button></div></div>}
    {suggestions.length > 0 && <div className="suggestions"><h3>People around your repositories</h3>
      <div className="suggestions__list">{suggestions.map(item => <button key={item.login} type="button" className="chip"
        onClick={() => { setWho(item.login); clear(); input.current?.focus(); }} title={item.source === "collaborator" ? "Collaborator on GitHub" : "Has committed to your repositories"}>
        <Avatar name={item.login} url={item.avatar_url} />@{item.login}</button>)}</div></div>}
  </div>;
}
