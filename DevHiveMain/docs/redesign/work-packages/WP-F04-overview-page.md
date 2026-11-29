# WP-F04 Overview page

Phase 2, frontend lane. Depends on: WP-F03, WP-B06 (`/overview`, `/ai`, rename, unlink). WP-B10 (`PUT /ai-policy`) may land during this WP: build against its contract. Can run in parallel with: F05–F10 (at most three frontend WPs at once) and the backend lane. Size M.

## Goal

Overview is the workspace: which repositories are linked, whether each one is ready, the getting-started checklist, and in its drawer the features that set the workspace up (Add repository, AI and models, Workspace settings). One request loads the page.

## Why

`03-architecture-and-plan.md` 2.3 (Overview). Today: adding a repository is hidden under Settings (F05), cards show no state (F19), the checklist reads `localStorage` (F35), AI usage lives in Settings (F18), and there is no rename or unlink (F21). Create-repository-on-GitHub goes (DevHive does not write to GitHub).

## Files

May create: `frontend/components/overview/RepoCard.tsx`, `Checklist.tsx`, `AiAndModels.tsx`, `WorkspaceSettings.tsx`, `AboutDevHive.tsx` (and small helpers inside `components/overview/`).

May edit: `frontend/components/overview/OverviewPage.tsx`, `components/overview/AddRepository.tsx`, `components/overview/AiUsage.tsx` (merge into `AiAndModels.tsx` and delete it), `frontend/app/styles/pages/overview.css`.

May move: `components/project/ProjectHome.tsx` → its useful parts into `components/overview/` (then delete `ProjectHome.tsx`).

Must not touch: `types.ts`, `lib/*`, `components/shell/*`, `components/common/*`, other pages' folders, the backend. If you need a type not in `types.ts`, define it in your own file.

Backups to `%TEMP%\devhive-wp-F04\backup\…`.

## Contracts

`GET /projects/{id}/overview` → `OverviewData` (in `types.ts`):

```json
{"project": {"id": "…", "name": "Payments", "owner_id": "…", "is_owner": true, "created_at": "…", "permissions": ["…"]},
 "repositories": [{"id": "…", "full_name": "team/alpha", "github_name": "alpha", "read_only": false, "default_branch": "main",
                   "html_url": "…", "created_at": "…", "status": {"state": "done", "last_success_at": "…", "error": null,
                   "needs_reindex": false, "coverage": {"indexed_files": 400, "eligible_files": 1212, "partial": true, "known": true, "reasons": ["file_cap"], "file_cap": 400}, "…": "SyncStatus"}}],
 "checklist": {"github_connected": true, "has_repository": true, "synced_any": true, "asked_any": false, "has_teammate": false},
 "weekly_sync": {"enabled": true, "day": "Sunday", "local_time": "02:00", "time_zone": "Asia/Kolkata", "next_run": "…"}}
```

`GET /projects/{id}/ai` → `AiData`; `PUT /projects/{id}/ai-policy` `{"remote_answers": bool, "remote_summaries": bool}`; `PATCH /projects/{id}` `{"name"}`; `DELETE /repositories/{id}` (204, 409 while syncing); existing `GET /auth/github/repositories`, `POST /projects/{id}/repositories` `{"github_owner", "github_name"}`, `POST /projects/{id}/repositories/from-url` `{"url"}`.

## Page

`OverviewPage` → `PageFrame page="overview" title={project.name} documentTitle={["Overview", project.name]} drawerLabel="Workspace tools" defaultDrawerOpen={false}`, `actions` = an "Add repository" button (opens the drawer at `add-repository` by pushing `?panel=add-repository`) when the person may add.

Body, top to bottom:
1. `AboutDevHive` (only while any checklist item is undone): "DevHive reads your repositories and answers questions with the code, commits and authors it used, so you can check every answer." and a link "How it works" (`/how-it-works`).
2. `Checklist` (hidden when all done): steps Connect GitHub (`/account`), Add a repository (`?panel=add-repository`), Sync it (Ask of the first repository), Ask your first question (Ask), Invite a teammate (`/w/{id}/people?panel=add-person`). Done state from `checklist` flags. Keep the current list markup and its "(done)/(to do)" screen-reader text (`ProjectHome.tsx:13-24`).
3. "Repositories" heading and a grid of `RepoCard`; empty state from `03` 2.6.
4. Footer line: "Automatic sync: Sundays 02:00 India time" from `weekly_sync`, or "Automatic sync is off".

`RepoCard({ workspaceId, repo })`: a link to `/w/{id}/r/{repo.id}/ask`; shows `github_name`, `full_name`, "view only" when `read_only`, and one state line exactly as `03` 2.6 "repository card" (use `lib/format.ago`). Partial shows a warning icon (inline SVG, `aria-hidden`) and the words. Failed shows the danger colour and "Last sync failed {ago}". No other text on the card.

Drawer sections (`DrawerSection` from `components/shell/PageFrame`):
- `add-repository` "Add repository": `AddRepository` without create-on-GitHub (delete that form and its call to `/repositories/new`). Two parts: "From your GitHub" (select from `/auth/github/repositories`, button "Link repository"; when not connected, one line "Connect GitHub on your Account page to list your repositories." with a link) and "Link by address" (label "Public repository address", button "Link by address", hint "Anyone in this workspace can read and ask about it; it cannot be changed from DevHive"). After linking: `useProject().reload()` and reload the overview; toast "Linked {full_name}. Sync it to start asking.". Hidden behind one line "Your role cannot add repositories." when the person lacks `create_repository`, or "Your access is limited to some repositories, so you cannot add new ones." when limited (backend returns 403 with that text; show what it says).
- `ai` "AI and models": `AiAndModels` from `GET /projects/{id}/ai`: "Used today: {tokens} tokens" and, with a cap, "of {cap}"; a list of providers: Groq and Gemini each "workspace key", "your key", "both" or "not set" plus model; Local model: "Off" (not enabled), "Not reachable on this machine", "Model {name} is not pulled", or "Ready: {model}, used for {tasks joined}"; then three lines: Reranker (on/off), Search hints from symbols (on/off), Question check model (off, shadow, on; "ready"/"not trained for this embedding"). Then two sentences: "Answers send the selected code excerpts to the provider that answers. Local models keep the code on this machine." and a link "What leaves this machine" (`/how-it-works#data`).
- `workspace` "Workspace": for the owner a rename form (label "Workspace name", 2-120 characters, Save → `PATCH`, then `useApp().reloadProjects()`); "Unlink a repository": a list of repositories each with "Unlink" → a confirm step in place ("Unlink {full_name}? Its index, history and notes in DevHive are deleted. Nothing changes on GitHub." buttons "Yes, unlink" and "Cancel", focus on the safe button first, as `PeoplePage.tsx` does); shown to the owner or to people with `create_repository` who are not limited; on 409 show the server text. For the owner, two checkboxes "Send code excerpts to outside AI for answers" and "…for summaries after a sync" → `PUT /ai-policy` (show the server error if the endpoint is not there yet). Others see the current policy as text.

All loading, error and empty states use `components/common/Status.tsx`.

## CSS

Only in `app/styles/pages/overview.css`. Repo grid: `repeat(auto-fill, minmax(260px, 1fr))`, one column below 760 px. Cards: surface, one `--line` border, no shadow, `--radius-lg`. Use only the breakpoints 760, 900, 1100 px. Every control at least 24 px.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit        # errors in files another running WP owns: record, do not fix
$env:NEXT_DIST_DIR = ".next-wp-f04"; npx next build
```

Servers on your ports (`journey_backend.py --port 8124 --db $env:TEMP\devhive-wp-F04\api.db`; Next on 3124 with `NEXT_DIST_DIR=.next-wp-f04`, `BACKEND_URL=http://127.0.0.1:8124`, your own `NEXT_SESSION_SECRET`, `DATABASE_URL=file:<temp>/ui.db` and `npx prisma migrate deploy`; full commands in WP-F03). Check by keyboard: Add repository from the header button opens the drawer at that section; link by address works with the fake GitHub; a card's state changes after a sync from the context bar; rename updates the workspace switcher; unlink asks first and removes the card; the page title is "Overview · {name} · DevHive"; at 390 px nothing scrolls sideways. Run `AUDIT_URL=http://127.0.0.1:3124 node scripts/ui-audit/smoke.mjs`. Then stop your servers, delete `.next-wp-f04`, restore `tsconfig.json` and `next-env.d.ts` from the checkpoint.

## Acceptance criteria

- `rg -n "repositories/new|ai-usage|settings\?section" frontend/components frontend/app` finds nothing.
- `ProjectHome.tsx` and `AiUsage.tsx` no longer exist; `rg -n "devhive_asked_" frontend/components/overview` finds nothing (the checklist uses `checklist.asked_any`).
- The page makes one `/overview` request on load (check the Network panel or count in the smoke run) plus `/ai` only when the AI section is opened.
- `tsc` has no errors in your files; `next build` succeeds or the build log says which other WP's file broke it; `smoke.mjs` passes.

## Ports and dist dir

Next 3124, backend 8124, `NEXT_DIST_DIR=.next-wp-f04`, temp `%TEMP%\devhive-wp-F04`.

## Build log

Append your section. List any change you needed in a file you do not own.
