import Link from "next/link";
import type { Checklist as ChecklistFlags } from "@/types";

type Step = { done: boolean; title: string; detail: string; href?: string; onAction?: () => void; action?: string };

/** The first-run checklist: connect GitHub, add a repository, sync it, ask a question, invite a teammate.
 *  Every flag comes from the server. The list disappears once every step is done. */
export default function Checklist({ checklist, workspaceId, firstRepositoryId, canAdd, canInvite, onAdd }: {
  checklist: ChecklistFlags; workspaceId: string; firstRepositoryId?: string; canAdd: boolean; canInvite: boolean; onAdd: () => void;
}) {
  const base = `/w/${workspaceId}`;
  const ask = firstRepositoryId ? `${base}/r/${firstRepositoryId}/ask` : undefined;
  const steps: Step[] = [
    { done: checklist.github_connected, title: "Connect GitHub", detail: "Needed for private repositories. Public ones can be linked by address without it.", href: "/account", action: "Connect" },
    { done: checklist.has_repository, title: "Add a repository", detail: canAdd ? "Link one by address or pick one of yours." : "Your role does not allow adding repositories.",
      onAction: canAdd ? onAdd : undefined, action: "Add" },
    { done: checklist.synced_any, title: "Sync it", detail: "Reads the code and history so questions can be answered. The first sync takes a minute or two.", href: ask, action: "Open" },
    { done: checklist.asked_any, title: "Ask your first question", detail: "Try “What does each folder do?” and follow the citations into the code.", href: ask, action: "Ask" },
    { done: checklist.has_teammate, title: "Invite a teammate", detail: "Add them by GitHub username and choose what they can see.",
      href: canInvite ? `${base}/people?panel=add-person` : undefined, action: "Invite" },
  ];
  const remaining = steps.filter(step => !step.done).length;
  if (!remaining) return null;
  return <section className="panel checklist" aria-label="Getting started">
    <div className="section-heading"><h2>Get started</h2><p className="muted">{remaining} of {steps.length} steps left</p></div>
    <ol>{steps.map((step, index) => <li key={step.title} className={step.done ? "done" : ""}>
      <span className="checklist__mark" aria-hidden="true">{step.done ? "✓" : index + 1}</span>
      <div><strong>{step.title}<span className="sr-only">{step.done ? " (done)" : " (to do)"}</span></strong><small>{step.detail}</small></div>
      {!step.done && step.href && <Link className="button button-secondary" href={step.href}>{step.action ?? "Open"}</Link>}
      {!step.done && !step.href && step.onAction && <button type="button" className="button button-secondary" onClick={step.onAction}>{step.action ?? "Open"}</button>}
    </li>)}</ol>
  </section>;
}

export function isChecklistDone(checklist: ChecklistFlags): boolean {
  return checklist.github_connected && checklist.has_repository && checklist.synced_any && checklist.asked_any && checklist.has_teammate;
}
