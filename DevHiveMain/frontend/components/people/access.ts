import { permissionLabel } from "@/lib/permissions";
import type { PendingPerson, Person, Repository, Role } from "@/types";

/** What the signed-in person may hand out, worked out from the same rules the server applies (permissions.py:
 *  `require_can_give`, `require_can_change`, `require_scope_within`). The server decides; this only keeps the page from
 *  offering a control it would refuse. */
export type Access = {
  /** The signed-in person can see only some repositories, so they may give access to those and no others. */
  limited: boolean;
  /** The repositories they can hand out: every one, or only their own. */
  repositories: Repository[];
  canGive: (role: Role | undefined) => boolean;
  canChange: (person: Person) => boolean;
  canCancel: (item: PendingPerson) => boolean;
};

export function makeAccess({ isOwner, permissions, mine, roles, repositories }: {
  isOwner: boolean; permissions: string[]; mine: string[] | null; roles: Role[]; repositories: Repository[];
}): Access {
  const holds = (permission: string) => isOwner || permissions.includes(permission);
  const canGive = (role: Role | undefined) => !role || role.permissions.every(holds);
  const within = (ids: string[] | null) => mine === null || (ids !== null && ids.every(id => mine.includes(id)));
  return {
    limited: mine !== null,
    repositories: mine === null ? repositories : repositories.filter(repo => mine.includes(repo.id)),
    canGive,
    canChange: person => !person.is_owner && canGive(roles.find(role => role.id === person.role_id)) && within(person.repository_ids),
    canCancel: item => canGive(roles.find(role => role.id === item.role_id)) && within(item.repository_ids),
  };
}

/** "all repositories", "team/alpha, team/beta", or "none". A repository the reader cannot see is counted, not named. */
export function reach(ids: string[] | null, repositories: Repository[]): string {
  if (ids === null) return "all repositories";
  if (!ids.length) return "no repositories";
  const names = ids.map(id => repositories.find(repo => repo.id === id)?.full_name).filter((name): name is string => Boolean(name));
  const unseen = ids.length - names.length;
  return [...names, ...(unseen ? [`${unseen} more`] : [])].join(", ");
}

/** "add repositories, push code and manage people". */
export function inWords(permissions: string[]): string {
  const labels = permissions.map(permissionLabel);
  return labels.length < 2 ? labels.join("") : `${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}`;
}

/** What changing someone from one role to another does, so the person confirming knows. */
export function roleChange(from: Role | undefined, to: Role, who: "You" | "They"): string {
  const before = from?.permissions ?? [];
  const gained = to.permissions.filter(item => !before.includes(item));
  const lost = before.filter(item => !to.permissions.includes(item));
  const parts: string[] = [];
  if (gained.length) parts.push(`${who} will also be able to ${inWords(gained)}.`);
  if (lost.length) parts.push(`${who} will no longer be able to ${inWords(lost)}.`);
  return parts.length ? parts.join(" ") : `What ${who === "You" ? "you" : "they"} can do does not change.`;
}
