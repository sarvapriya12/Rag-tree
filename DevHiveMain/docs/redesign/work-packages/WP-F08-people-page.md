# WP-F08 People page

Phase 2, frontend lane. Depends on: WP-F03, WP-B02 (emails hidden from non-managers, audit `actor_name` and `before`, `view_audit`). Can run in parallel with: F04–F07, F09, F10 (at most three at once). Size S.

## Goal

People is who may see and do what. The list is the body; Add someone, Roles and Audit log are drawer features. Remove role colours and the branch-rule editor.

## Why

`03-architecture-and-plan.md` 2.3 (People). "Add someone" falls below the whole list on narrow screens (`01-frontend` F16); roles are edited in Settings but used here (F17); role colours cannot live in a two-colour theme (F31); branch rules gate only the GitHub writes that are being removed (`02-improvement-register.md` row 60).

## Files

May create: `frontend/components/people/AddPersonPanel.tsx`, `PeopleList.tsx` (and helpers in `components/people/`).

May edit: `components/people/PeopleFrame.tsx`, `components/people/RolesPanel.tsx`, `components/people/AuditPanel.tsx`, `app/styles/pages/people.css`.

May move and then delete: `components/project/PeoplePage.tsx` (split into `PeopleList.tsx` and `AddPersonPanel.tsx`); delete `components/project/` if it is then empty (ProjectFrame.tsx lives there too: then it is not empty; leave the folder).

Must not touch: `types.ts`, `lib/*`, `components/shell/*`, other pages, the backend.

Backups to `%TEMP%\devhive-wp-F08\backup\…`.

## Contracts

`/projects/{id}/people` (`email` may be null), `/people/lookup`, `/people/suggestions`, `POST /people`, `PUT/DELETE /people/{user_id}`, `DELETE /invites/{id}`, `/roles`, `POST/PUT /roles` (owner; keep sending the existing `color` value unchanged, never show it), `GET /permissions`, `GET /projects/{id}/audit?limit=100&before=<iso>` → `AuditRow[]` (owner or `view_audit`).

## Page

`PeopleFrame` → `PageFrame page="people" title="People" documentTitle={["People", project.name]} drawerLabel="People tools" defaultDrawerOpen={false}`, `actions`: "Add someone" button (only with `manage_members`) that pushes `?panel=add-person`.

Body (`PeopleList`): people (avatar, name, `@login` or email when shown, role name as plain text, "can see: all repositories" or the list, change and remove controls for managers as today), then "Waiting to join" (managers only). Remove the role colour (`PeoplePage.tsx:101`). Empty text from `03` 2.6.

Drawer:
- `add-person` "Add someone" (`manage_members` only): `AddPersonPanel` = today's add form, lookup and suggestions, unchanged behaviour; after adding, reload the list.
- `roles` "Roles" (everyone): each role with its permissions in words (`lib/permissions.permissionLabel`). The owner can edit names and permissions and add a role (today's editor without the colour picker and without the branch-rule editor and its `/branch-overrides` fetch). Others see the list read only and the sentence "Only the workspace owner can change roles."
- `audit` "Audit log" (owner, or the person's permissions include `view_audit`): rows "{actor_name or 'Someone'} {action in words} {target} {allowed ? '' : '(denied)'} {date}", 100 per page, "Older" button loads with `before=<last created_at>`. Action words: a small map in `AuditPanel.tsx` for the common actions (`member.add` "added a person", `member.update` "changed access for", `member.remove` "removed", `repository.register` "linked", `repository.unlink` "unlinked", `repository.sync` "synced", `role.create` "created role", `role.update` "changed role", `invite.github` and `invitation.send` "invited", `ai_policy.update` "changed the AI policy", `project.rename` "renamed the workspace"); others show the raw action. Empty text from `03` 2.6.

Copy: "workspace", never "project".

## CSS

Only `app/styles/pages/people.css`. Remove `.role-pill` colour borders and the branch-rule rules. Breakpoints only 760, 900, 1100.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f08"; npx next build
```

Servers on 3128/8128 (as in WP-F03 with your ports, dist dir, temp folder). Check: "Add someone" opens the drawer at that section and adds by GitHub username (the journey backend's fakes); a Viewer does not see emails of others or the Add and Audit sections; the owner edits a role name; the audit log pages with "Older"; `?panel=roles` from the old Settings link focuses the Roles heading. Run `AUDIT_URL=http://127.0.0.1:3128 node scripts/ui-audit/smoke.mjs`. Stop servers, delete the dist dir, restore the two Next files from the checkpoint.

## Acceptance criteria

- `rg -n "branch-overrides|role_color|type=\"color\"" frontend/components` finds nothing.
- `PeoplePage.tsx` no longer exists.
- `tsc` clean in your files; build succeeds or the log names the other WP's file; smoke passes.

## Ports and dist dir

Next 3128, backend 8128, `NEXT_DIST_DIR=.next-wp-f08`, temp `%TEMP%\devhive-wp-F08`.

## Build log

Append your section.
