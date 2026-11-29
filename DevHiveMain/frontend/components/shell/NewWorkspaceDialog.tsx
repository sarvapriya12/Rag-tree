"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useApp } from "@/lib/app";
import { useAction } from "@/lib/notify";

/** A small native dialog that asks for a workspace name. Opening focuses the name box; closing (Escape, Cancel or
 *  Create) gives focus back to whatever opened it. */
export default function NewWorkspaceDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { createProject } = useApp();
  const { busy, run } = useAction();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) { element.showModal(); input.current?.focus(); }
    if (!open && element.open) element.close();
  }, [open]);

  async function create(event: FormEvent) {
    event.preventDefault();
    const created = await run(() => createProject(name.trim()), "Workspace created.");
    if (created) { setName(""); onClose(); }
  }

  return <dialog ref={dialog} className="dialog" aria-labelledby="new-workspace-title" onClose={onClose}>
    <form onSubmit={create} className="stack">
      <h2 id="new-workspace-title">New workspace</h2>
      <label>Workspace name
        <input ref={input} value={name} onChange={event => setName(event.target.value)} required minLength={2} maxLength={120}
          placeholder="For example Payments" autoComplete="off" /></label>
      <div className="dialog__actions">
        <button type="button" className="button button-secondary" onClick={onClose}>Cancel</button>
        <button className="button button-primary" disabled={busy || name.trim().length < 2}>Create</button>
      </div>
    </form>
  </dialog>;
}
