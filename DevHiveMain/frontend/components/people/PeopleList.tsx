"use client";

import { useMemo } from "react";
import { useApp } from "@/lib/app";
import { useProject } from "@/lib/project";
import PersonRow, { PendingRow } from "@/components/people/PersonRow";
import { makeAccess } from "@/components/people/access";
import type { PeopleData } from "@/types";

/** The body of People: everyone in the workspace with their role and the repositories they can see, then (for people
 *  who manage members) the invitations still waiting. Emails arrive from the server only for managers and for you. */
export default function PeopleList({ data, onChanged }: { data: PeopleData; onChanged: () => Promise<void> }) {
  const { user } = useApp();
  const { project, repositories, roles } = useProject();
  const access = useMemo(() => makeAccess({ isOwner: project.is_owner, permissions: project.permissions ?? [],
    mine: data.your_repository_ids, roles, repositories }), [project, data.your_repository_ids, roles, repositories]);
  return <div className="people-page">
    <p className="muted people-page__intro">Everyone here can ask questions about the repositories they can see. Their role decides what else they can do.</p>
    <ul className="panel people" aria-label="People in this workspace">
      {data.people.map(person => <PersonRow key={person.user_id} person={person} me={person.user_id === user.id}
        canManage={data.can_manage} access={access} onChanged={onChanged} />)}
    </ul>
    {data.people.length <= 1 && data.can_manage && <p className="muted">Only you are here. Add someone by GitHub username.</p>}
    {data.can_manage && data.pending.length > 0 && <section aria-labelledby="people-waiting">
      <h2 id="people-waiting" className="people-page__heading">Waiting to join <span className="count-badge">{data.pending.length}</span></h2>
      <ul className="panel people">
        {data.pending.map(item => <PendingRow key={item.id} item={item} access={access} onChanged={onChanged} />)}
      </ul>
    </section>}
  </div>;
}
