"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { useDrawerToggle } from "@/lib/drawer";
import { message } from "@/lib/format";
import { permissionLabel } from "@/lib/permissions";
import { useProject } from "@/lib/project";
import { asDate } from "@/lib/query";
import { ErrorState, Loading } from "@/components/common/Status";
import type { AuditRow } from "@/components/people/types";
import type { Person } from "@/types";

const PAGE = 100;
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** What each common action reads as after the person's name. Anything not listed shows as the server wrote it. */
const WORDS: Record<string, string> = {
  "member.add": "added a person:",
  "member.update": "changed access for",
  "member.remove": "removed",
  "member.leave": "left the workspace",
  "member.change": "tried to change",
  "repository.register": "linked",
  "repository.unlink": "unlinked",
  "repository.sync": "synced",
  "role.create": "created role",
  "role.update": "changed role",
  "invite.github": "invited",
  "invitation.send": "invited",
  "invite.cancel": "cancelled the invitation for",
  "invitation.cancel": "cancelled the invitation for",
  "ai_policy.update": "changed the AI policy",
  "project.rename": "renamed the workspace",
  "project.create": "created the workspace",
  "access.grant": "tried to give access to",
};

/** A denied permission is logged under the permission's own name ("manage_members"), which has no dot. */
function actionWords(action: string): string {
  return WORDS[action] ?? (action.includes(".") ? action : `tried to ${permissionLabel(action)}`);
}

/** The "Audit log" feature of People's drawer: who changed what, newest first, 100 rows at a time. Shown to the owner
 *  and to people the server lets read it (PeopleFrame decides). It asks once the drawer has been opened. */
export default function AuditPanel({ people }: { people: Person[] | undefined }) {
  const { project, roles, repositories } = useProject();
  const { open } = useDrawerToggle();
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [more, setMore] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [wanted, setWanted] = useState(false);
  useEffect(() => { if (open) setWanted(true); }, [open]);

  // Targets are ids; show the name when the page knows it.
  const names = useMemo(() => {
    const known = new Map<string, string>([[project.id, project.name]]);
    for (const person of people ?? []) known.set(person.user_id, person.name);
    for (const role of roles) known.set(role.id, role.name);
    for (const repo of repositories) known.set(repo.id, repo.full_name);
    return known;
  }, [project, people, roles, repositories]);
  const target = (value: string, action: string) => value.split(",").map(part =>
    names.get(part) ?? (ID.test(part) ? (action.startsWith("member") ? "a former member" : "something that was removed") : part)).join(", ");

  // `after` is the last row shown: its time and id together mark the place, so rows that share a time are not skipped.
  const load = useCallback(async (after?: Pick<AuditRow, "id" | "created_at">) => {
    setBusy(true); setProblem("");
    try {
      const paging = after ? `&before=${encodeURIComponent(after.created_at)}&before_id=${encodeURIComponent(after.id)}` : "";
      const page = await api<AuditRow[]>(`/projects/${project.id}/audit?limit=${PAGE}${paging}`);
      setRows(current => [...(after ? current ?? [] : []), ...page]);
      setMore(page.length === PAGE);
    } catch (error) { setProblem(message(error, "Could not load the audit log")); }
    finally { setBusy(false); }
  }, [project.id]);
  useEffect(() => { if (wanted) void load(); }, [wanted, load]);

  if (problem && !rows) return <ErrorState message={problem} onRetry={() => void load()} />;
  if (!rows) return wanted ? <Loading label="Loading…" /> : null;
  if (!rows.length) return <p className="muted">Nothing recorded yet.</p>;
  return <div className="audit">
    <ul className="audit__list">
      {rows.map(row => <li key={row.id} className="audit__row">
        <p><strong>{row.actor_name ?? "Someone"}</strong> {actionWords(row.action)}{row.target !== project.id && ` ${target(row.target, row.action)}`}
          {!row.allowed && <span className="audit__denied"> (denied)</span>}</p>
        <time dateTime={row.created_at}>{asDate(row.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</time>
      </li>)}
    </ul>
    {problem && <p className="error" role="alert">{problem}</p>}
    {more && <button type="button" className="button button-secondary" disabled={busy} onClick={() => void load(rows[rows.length - 1])}>Older</button>}
  </div>;
}
