# WP-F07 History page

Phase 2, frontend lane. Depends on: WP-F03, WP-B06 (`/feed`, `/notes`, `/tcc` with only `thought`). Can run in parallel with: F04–F06, F08–F10 (at most three at once). Size M.

## Goal

History is how and why the code changed. One feed of stored commits with filters, commit detail in place, open pull requests as a read-only list, and Notes (file and commit notes as one concept) in the drawer. Remove create branch, open pull request, merge and the GitHub events feed.

## Why

`03-architecture-and-plan.md` 2.3 (History) and 10.1 decision 1: DevHive reads GitHub and does not write to it. Today History mixes the record with git writes (`01-frontend` F08) and shows three live GitHub views with no fallback (R-9); commit notes need `push`, which Members lack on `main` (fixed in WP-B06).

## Files

May create (in `frontend/components/history/`): `CommitFeed.tsx`, `CommitDetail.tsx`, `PullRequestList.tsx`, `HistoryFilters.tsx`, `NotesList.tsx`, `AddNote.tsx`.

May edit: `components/history/HistoryPage.tsx`, `app/styles/pages/history.css`.

May delete: `components/repo/HistoryView.tsx`, `components/GitHubActivity.tsx`.

Must not touch: `types.ts`, `lib/*`, `components/shell/*`, `components/common/*` (import `CodeView` for patches if needed), other pages, the backend.

Backups to `%TEMP%\devhive-wp-F07\backup\…`.

## Contracts

- `GET /repositories/{id}/feed?branch=&author=&path=&notes_only=&limit=50&offset=` → `FeedData`.
- `GET /repositories/{id}/notes?branch=` → `NotesData`.
- `POST /repositories/{id}/tcc` `{ branch, sha, thought }` → 201 (409 when the commit already has a note; 403 without the write-notes permission).
- `GET /repositories/{id}/pulls` → `PullRequest[]` (ignore `can_merge`; WP-B12 removes it).
- `GET /repositories/{id}/history/{sha}?branch=` → `{ sha, branch, message, files: [{ name, status, additions, deletions, patch }] }` (live GitHub; 502/503 when GitHub cannot be reached).

## Page

`HistoryPage` → `PageFrame page="history" title={"History of " + branch} documentTitle={["History", repo.full_name]} drawerLabel="History tools" defaultDrawerOpen`.

The filters live in the address so links and Back work: `?author=`, `?path=`, `?notes=1`, `?commit=<sha>` (plus `branch`).

Drawer:
- `filters` "Filters": `HistoryFilters`: "Person" select (All people + `feed.authors` with counts), "File or folder" text input with a `datalist` of folder and file paths from `useRepository().scopeTree` (apply on Enter or blur), checkbox "Only commits with notes". Each change pushes the address; a "Clear filters" text button when any is set.
- `notes` "Notes": `NotesList` from `/notes`: newest first; each shows the note (first 200 characters), author, date and what it is attached to: a file note links to Ask with `?file=<path>`; a commit note selects that commit (`?commit=`). Empty text from `03` 2.6.
- `add-note` "Add a note": `AddNote` for the selected commit (or the newest when none is selected): the commit title, one textarea "What should the next reader know?" (2-5000 characters), hint "Notes are permanent and visible to everyone in this workspace.", button "Save note" → `POST /tcc`; on success reload notes and the feed; 409 → "This commit already has a note." When `notes.can_write` is false, show only "Your role cannot write notes." (no form).

Body:
1. "Open pull requests" (only when `/pulls` returns any): `PullRequestList`, each `#{number} {title}`, `{author} · {head} → {base}`, and a link "View on GitHub" (`target="_blank"`, `rel="noreferrer"`, visually hidden "(opens in a new tab)"). If `/pulls` fails, show nothing but a one-line muted note "Pull requests could not be loaded from GitHub."
2. "Commits": `CommitFeed`: rows with title, author, relative date (`lib/format.ago`), "{files_total} files", a note marker ("Note" text badge) when `note`; each row is a button that selects the commit (`?commit=`, `aria-current="true"` on the selected). "Load more" (next `offset`) while `has_more`. Count line: "{total} commits imported" and the filters in words. Empty: text from `03` 2.6.
3. When `?commit=` is set: `CommitDetail` below the selected row (or as the right column at 1100 px and wider): full message, the stored file list, the note if any, and "Changes" from `/history/{sha}` (patches with `CodeView`, max 4000 characters each as the backend sends). On 502/503: the GitHub-unavailable text from `03` 2.6 and the stored file list. A "Close" button removes `?commit=` and returns focus to the row.

Delete: `NewBranch`, `PullRequests` form and merge (`HistoryView.tsx:13-81`), `CommitNotes` (`:83-125`, replaced by `AddNote`), `GitHubActivity.tsx` (events, live history, contributors).

## CSS

Only `app/styles/pages/history.css`. Rows at least 32 px tall; the selected row uses `--accent-soft` with `--accent-ink` text. Breakpoints only 760, 900, 1100.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f07"; npx next build
```

Servers on 3127/8127 (as in WP-F03, with your ports, dist dir and temp folder). Check: the feed lists the fake commits; filters change the address and Back restores them; selecting a commit shows its detail; a Member can save a note on `main` and sees it in Notes; a Viewer sees "Your role cannot write notes."; no request to `/activity`, `/contributors`, live `/history?`, `POST /branches`, `POST /pulls` or `/merge` (Network panel). Run `AUDIT_URL=http://127.0.0.1:3127 node scripts/ui-audit/smoke.mjs`. Stop your servers, delete the dist dir, restore the two Next files from the checkpoint.

## Acceptance criteria

- `rg -n "/activity|/contributors|/branches\`, \"POST\"|/pulls\`, \"POST\"|/merge" frontend` finds nothing.
- `HistoryView.tsx` and `GitHubActivity.tsx` no longer exist.
- `tsc` clean in your files; build succeeds or the log names the other WP's file; smoke passes.

## Ports and dist dir

Next 3127, backend 8127, `NEXT_DIST_DIR=.next-wp-f07`, temp `%TEMP%\devhive-wp-F07`.

## Build log

Append your section.
