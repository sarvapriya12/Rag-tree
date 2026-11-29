"use client";

import Link from "next/link";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { useApp } from "@/lib/app";
import { useDrawerToggle } from "@/lib/drawer";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { useProject } from "@/lib/project";
import type { GitHubRepository, Repository } from "@/types";

/** The "Add repository" feature of Overview's drawer: pick one of your own GitHub repositories, or link a public one
 *  by its address. The list of your GitHub repositories is only asked for once the drawer has been opened.
 *  `onChanged` runs after a repository is linked (the page reloads its list). */
export default function AddRepository({ onChanged }: { onChanged: () => Promise<void> }) {
  const { user } = useApp();
  const { project, repositories, reload, can } = useProject();
  const { open } = useDrawerToggle();
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const [githubRepos, setGithubRepos] = useState<GitHubRepository[]>([]);
  const [listProblem, setListProblem] = useState("");
  const [url, setUrl] = useState("");
  const [chosen, setChosen] = useState("");
  const [wanted, setWanted] = useState(false);
  const [limited, setLimited] = useState(false);
  const available = useMemo(() => githubRepos.filter(repo => !repositories.some(linked => linked.full_name === repo.full_name)),
    [githubRepos, repositories]);

  useEffect(() => { if (open) setWanted(true); }, [open]);
  useEffect(() => {
    if (wanted && user.github_connected) api<GitHubRepository[]>("/auth/github/repositories").then(setGithubRepos)
      .catch(problem => { setGithubRepos([]); setListProblem(message(problem, "Could not load your GitHub repositories")); });
  }, [wanted, user.github_connected]);
  useEffect(() => { setChosen(current => available.some(repo => repo.full_name === current) ? current : available[0]?.full_name ?? ""); }, [available]);

  async function link(send: () => Promise<Repository>) {
    setBusy(true);
    try {
      const created = await send();
      setUrl("");
      notify.ok(`Linked ${created.full_name}. Sync it to start asking.`);
      await Promise.all([reload(), onChanged()]);
    } catch (problem) {
      const text = message(problem, "Could not link the repository");
      if (/limited/i.test(text)) setLimited(true);
      notify.error(text);
    } finally { setBusy(false); }
  }
  const linkUrl = (event: FormEvent) => {
    event.preventDefault();
    void link(() => api<Repository>(`/projects/${project.id}/repositories/from-url`, "POST", { url: url.trim() }));
  };
  const linkChosen = (event: FormEvent) => {
    event.preventDefault();
    const [github_owner, github_name] = chosen.split("/");
    void link(() => api<Repository>(`/projects/${project.id}/repositories`, "POST", { github_owner, github_name }));
  };

  if (!can("create_repository")) return <p className="muted">Your role cannot add repositories.</p>;
  if (limited) return <p className="muted">Your access is limited to some repositories, so you cannot add new ones.</p>;
  return <div className="stack ov-tools">
    <h3>From your GitHub</h3>
    {user.github_connected ? <form className="stack" onSubmit={linkChosen}>
      {listProblem && <p className="error" role="alert">{listProblem}</p>}
      <label>Repository<select value={chosen} onChange={event => setChosen(event.target.value)} required>
        {!available.length && <option value="">No unlinked repositories available</option>}
        {available.map(repo => <option key={repo.full_name} value={repo.full_name}>{repo.full_name}</option>)}</select></label>
      <div><button className="button button-primary" disabled={busy || !chosen}>Link repository</button></div></form> :
      <p className="muted">Connect GitHub on your <Link href="/account">Account page</Link> to list your repositories.</p>}
    <div className="divider" />
    <h3>Link by address</h3>
    <form className="stack" onSubmit={linkUrl}><label>Public repository address<input type="url" value={url}
      onChange={event => setUrl(event.target.value)} placeholder="https://github.com/owner/repository" required /></label>
      <p className="hint">Anyone in this workspace can read and ask about it; it cannot be changed from DevHive.</p>
      <div><button className="button button-secondary" disabled={busy || !url.trim()}>Link by address</button></div></form>
  </div>;
}
