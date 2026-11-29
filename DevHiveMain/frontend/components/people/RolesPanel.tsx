"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { useDrawerToggle } from "@/lib/drawer";
import { message } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { permissionLabel } from "@/lib/permissions";
import { useProject } from "@/lib/project";

/** What a role is being edited into: an existing role (`id`) or a new one. The server keeps a role's colour and order,
 *  so an edit sends back the values it already has and a new role leaves the colour to the server's default. */
type Draft = { id: string | null; name: string; permissions: string[]; position: number; color: string | null };

/** The "Roles" feature of People's drawer: what each role may do, in words. Everyone can read it; the workspace owner
 *  can rename a role, change its permissions and add a role. The permission list is asked for once the drawer has
 *  been opened, and only for the owner. */
export default function RolesPanel({ onChanged }: { onChanged: () => Promise<void> }) {
  const { project, roles, reload } = useProject();
  const { open } = useDrawerToggle();
  const notify = useNotify();
  const owner = project.is_owner;
  const [catalog, setCatalog] = useState<string[]>([]);
  const [catalogProblem, setCatalogProblem] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const name = useRef<HTMLInputElement>(null);
  const asked = useRef(false);

  useEffect(() => {
    if (!open || !owner || asked.current) return;
    asked.current = true;
    api<{ name: string }[]>("/permissions").then(rows => setCatalog(rows.map(row => row.name)))
      .catch(error => setCatalogProblem(message(error, "Could not load the permissions")));
  }, [open, owner]);
  const editing = draft === null ? null : draft.id ?? "new";
  useEffect(() => { if (editing) name.current?.focus(); }, [editing]);
  // Closing the editor hands focus back to the button that opened it.
  const refocus = useRef<string | null>(null);
  useEffect(() => {
    if (draft !== null || !refocus.current) return;
    document.getElementById(refocus.current)?.focus();
    refocus.current = null;
  }, [draft]);
  const closeEditor = () => {
    refocus.current = draft?.id ? `role-edit-${draft.id}` : "role-add";
    setDraft(null);
  };

  const flip = (permission: string) => setDraft(current => current && {
    ...current, permissions: current.permissions.includes(permission) ? current.permissions.filter(item => item !== permission) : [...current.permissions, permission] });

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft) return;
    setBusy(true); setProblem("");
    try {
      const body = { name: draft.name, permissions: draft.permissions, position: draft.position, ...(draft.color ? { color: draft.color } : {}) };
      await api(`/projects/${project.id}/roles${draft.id ? `/${draft.id}` : ""}`, draft.id ? "PUT" : "POST", body);
      closeEditor();
      await Promise.all([reload(), onChanged()]);  // role names are shown in the list and in the roles' menus
      notify.ok("Role saved.");
    } catch (error) { setProblem(message(error, "Could not save the role")); }
    finally { setBusy(false); }
  }

  return <div className="stack">
    <p className="muted">The owner always has full access.{owner ? "" : " Only the workspace owner can change roles."}</p>
    <ul className="roles">
      {roles.map(role => <li key={role.id} className="roles__row">
        <div><strong>{role.name}</strong>
          <small>{["Read and ask questions", ...role.permissions.map(permissionLabel)].join(" · ")}</small></div>
        {owner && <button type="button" id={`role-edit-${role.id}`} className="text-button" onClick={() => { setProblem(""); setDraft({ id: role.id, name: role.name, permissions: role.permissions, position: role.position, color: role.color }); }}>
          Edit<span className="sr-only"> {role.name}</span></button>}
      </li>)}
    </ul>
    {owner && !draft && <div><button type="button" id="role-add" className="button button-secondary"
      onClick={() => { setProblem(""); setDraft({ id: null, name: "", permissions: [], position: 20, color: null }); }}>Add a role</button></div>}
    {owner && draft && <form className="stack roles__form" onSubmit={save} aria-label={draft.id ? "Edit role" : "New role"}>
      <h3>{draft.id ? `Edit ${roles.find(role => role.id === draft.id)?.name ?? "role"}` : "New role"}</h3>
      <label>Role name<input ref={name} value={draft.name} onChange={event => setDraft({ ...draft, name: event.target.value })} minLength={2} maxLength={60} required /></label>
      {catalogProblem && <p className="error" role="alert">{catalogProblem}</p>}
      <fieldset className="repo-picker"><legend>What this role can do</legend>
        <p className="hint">Every role can read and ask questions.{draft.id ? " Changes apply to everyone who has this role." : ""}</p>
        <div className="checkbox-grid">{catalog.map(item => <label key={item} className="check-line"><input type="checkbox"
          checked={draft.permissions.includes(item)} onChange={() => flip(item)} />{permissionLabel(item)}</label>)}</div></fieldset>
      {problem && <p className="error" role="alert">{problem}</p>}
      <div className="roles__actions">
        <button className="button button-primary" disabled={busy || draft.name.trim().length < 2}>{draft.id ? "Save role" : "Create role"}</button>
        <button type="button" className="button button-secondary" onClick={closeEditor}>Cancel</button></div>
    </form>}
  </div>;
}
