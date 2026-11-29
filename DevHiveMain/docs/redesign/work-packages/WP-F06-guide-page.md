# WP-F06 Guide page

Phase 2, frontend lane. Depends on: WP-F03, WP-B06 (`/feed` for the hand-over's people), WP-B03 (`coverage` in `/guide`). Can run in parallel with: F04, F05, F07–F10 (at most three at once). Size S.

## Goal

Guide is understanding one repository's code: what it is, where to start, what each folder is for. Contents and Export move into the drawer; "Start here" files open in place on Guide; each folder offers "Ask about this folder"; the coverage line shows when the index is partial.

## Why

`03-architecture-and-plan.md` 2.3 (Guide). The "Start here" click jumps to Ask (`01-frontend` F20); the page is long with no contents; the hand-over export fetches the live `/contributors` endpoint, which WP-B12 removes.

## Files

May create: `frontend/components/guide/GuideContents.tsx`, `GuideExport.tsx`, `handover.ts` (and small helpers in `components/guide/`).

May edit: `frontend/components/guide/GuidePage.tsx`, `frontend/app/styles/pages/guide.css`.

May move and then delete: `components/repo/GuideView.tsx` (→ `components/guide/GuideBody.tsx`); delete `components/repo/` when it is empty after the other WPs (only if empty).

Must not touch: `components/common/FilePane.tsx` (import it; WP-F05 owns it), `types.ts`, `lib/*`, `components/shell/*`, other pages, the backend.

Backups to `%TEMP%\devhive-wp-F06\backup\…`.

## Contracts

- `GET /repositories/{id}/guide?branch=` → `GuideData` plus `coverage` (`Coverage`); extend the type locally: `type GuideWithCoverage = GuideData & { coverage?: Coverage }`.
- `GET /repositories/{id}/feed?branch=&limit=1` → `FeedData`; use `authors` for "Who knows this code".
- `FilePane` props: `{ repoId, branch, path, focus?, onOpen, onClose, canWriteNotes? }`.

## Page

`GuidePage` → `PageFrame page="guide" title={"Guide to " + repo.full_name} documentTitle={["Guide", repo.full_name]} drawerLabel="Guide tools" defaultDrawerOpen`.

Drawer:
- `contents` "Contents": `GuideContents`, links to `#guide-what`, `#guide-start`, `#guide-folders` (only sections that exist), each moving focus to the section heading (`tabIndex={-1}`).
- `export` "Export": `GuideExport` with "Copy as Markdown" and "Download hand-over document" (the existing `ktPackMarkdown` logic, moved to `handover.ts`, with people from `feed.authors`: "Who knows this code" lists up to 10 as "{person}: {commits} commits, last active {date}").

Body (`GuideBody`):
1. `h2#guide-what` "What this is": the overview text (reading size, 16/1.65, 70ch), the source line ("Written by an AI model from the code index." or "Taken from the code itself; an AI-written version replaces it after a sync when AI summaries are allowed."), and, when `coverage.partial`, "Built from {indexed} of {eligible} files on {branch}." (or "from part of the files" when unknown).
2. `h2#guide-start` "Start here": the reading order; each file is a button that opens `FilePane` in place by pushing `?file=<path>` on the Guide address (read it back from the address; close removes it; Back closes it).
3. `h2#guide-folders` "What each folder is for": each folder shows its path (mono) and summary, and a link "Ask about this folder" to `/w/{id}/r/{repo}/ask?scope={encodeURIComponent(folder)}&branch={branch}`.
4. Empty state: "No guide yet. It is written when the branch is synced." with a Sync button from `useRepository().sync` when `access.sync_repository`.

The file pane on Guide is the same component as on Ask, shown on the right at 1100 px and wider and as a full-width panel below that (use the classes it already has; layout tweaks go in `guide.css`).

## CSS

Only `app/styles/pages/guide.css`. Breakpoints only 760, 900, 1100.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f06"; npx next build
```

Servers on 3126/8126 (`journey_backend.py --port 8126 --db $env:TEMP\devhive-wp-F06\api.db`; Next with `NEXT_DIST_DIR=.next-wp-f06`, `BACKEND_URL=http://127.0.0.1:8126`, own session secret, temp `ui.db`, `npx prisma migrate deploy`). Check: contents links move focus; a Start-here file opens on the Guide page with `?file=` and Back closes it; "Ask about this folder" opens Ask with that folder checked; Copy and Download produce the hand-over with "Who knows this code"; no request to `/contributors` (Network panel). Run `AUDIT_URL=http://127.0.0.1:3126 node scripts/ui-audit/smoke.mjs`. Stop your servers, delete the dist dir, restore the two Next files from the checkpoint.

## Acceptance criteria

- `rg -n "/contributors" frontend` finds nothing.
- `GuideView.tsx` no longer exists.
- `tsc` clean in your files; build succeeds or the log names the other WP's file; smoke passes.

## Ports and dist dir

Next 3126, backend 8126, `NEXT_DIST_DIR=.next-wp-f06`, temp `%TEMP%\devhive-wp-F06`.

## Build log

Append your section.
