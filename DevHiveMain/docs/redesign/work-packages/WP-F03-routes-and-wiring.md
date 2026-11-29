# WP-F03 Routes, wiring and the context bar

Phase 1, frontend lane, last of the phase. Depends on: WP-F02, and WP-B03 logged as done (`/sync-status`, background sync). Can run in parallel with: backend WPs B04–B06. Size M.

## Goal

Give every page its own address (`/ask`, `/guide`, `/history`, `/how-it-works`), redirect every old address, mount the context bar and a `PageFrame` on every signed-in page, move `<main>` into `PageFrame`, split the Settings page into the drawers where its parts belong, move shared components to `components/common/`, and leave the app fully working with the existing page components inside the new frame. Add a smoke script for the phase gate and port options for the journey backend so Phase 2 builders can run their own servers.

## Why

Phase 1 must end with a working app on the new information architecture (`03-architecture-and-plan.md` 2.1-2.7). Phase 2 page WPs then each rebuild one page in files they alone own.

## Files

May create (under `frontend/`):
- `app/(app)/w/[projectId]/r/[repoId]/layout.tsx`, `ask/page.tsx`, `guide/page.tsx`, `history/page.tsx`
- `app/(app)/how-it-works/page.tsx`
- `components/ask/AskPage.tsx`, `components/guide/GuidePage.tsx`, `components/history/HistoryPage.tsx`, `components/overview/OverviewPage.tsx`, `components/overview/AddRepository.tsx`, `components/overview/AiUsage.tsx`, `components/people/PeopleFrame.tsx`, `components/people/RolesPanel.tsx`, `components/people/AuditPanel.tsx`, `components/account/AccountFrame.tsx`, `components/how/HowPage.tsx`
- `components/common/` (moved files, below)
- `scripts/ui-audit/smoke.mjs`

May edit:
- `app/(app)/w/[projectId]/r/[repoId]/page.tsx` (becomes a redirect), `app/(app)/w/[projectId]/settings/page.tsx` (redirect), `app/(app)/w/[projectId]/page.tsx`, `app/(app)/w/[projectId]/people/page.tsx`, `app/(app)/account/page.tsx`, `app/(app)/page.tsx`
- `components/project/ProjectFrame.tsx` (rewrite), `lib/project.tsx`
- `components/shell/AppShell.tsx` (remove `<main>`), `components/shell/PageFrame.tsx` (render `<main id="main" tabIndex={-1}>` instead of `div.page-main`), `components/shell/Home.tsx` (wrap in `PageFrame`)
- import paths in any component that imports a moved file (only the import line)
- `app/styles/shell.css`
- `scripts/ui-audit/journey_backend.py` (arguments only)

May move (create the new file with the same content, update imports, delete the old file): `components/CodeView.tsx`, `AnswerMarkdown.tsx`, `Brand.tsx`, `ProviderIcons.tsx`, `TreeIcons.tsx`, `ThemeToggle.tsx` and `components/repo/FilePane.tsx` → `components/common/`.

May delete: `components/repo/RepoPage.tsx`, `components/project/SettingsPage.tsx` (after splitting), `lib/useRepo.ts`.

Must not touch: `MemoryWorkspace.tsx`, `KnowledgePane.tsx`, `ScopeTree.tsx`, `GuideView.tsx`, `HistoryView.tsx`, `GitHubActivity.tsx`, `PeoplePage.tsx`, `ProjectHome.tsx`, `AccountPage.tsx`, `AccountSettings.tsx`, `AiSettings.tsx` beyond import lines (Phase 2 WPs own them), `types.ts`, `lib/` other than `project.tsx`, `next.config.ts`, the backend.

Backups to `%TEMP%\devhive-wp-F03\backup\…`.

## Steps

### 1. Workspace frame (`components/project/ProjectFrame.tsx`, `lib/project.tsx`)

- `ProjectState` drops `overrides` (and the `/branch-overrides` fetch); keeps `project`, `repositories`, `roles`, `reload`, `can`.
- `ProjectFrame`: loads as today (minus overrides), stores the last workspace (`storage.write(KEYS.lastWorkspace, id)`), and renders:
  - problem → `PageFrame page="overview" title="This workspace is not available"` with the existing text (say "workspace", not "project") and a link back.
  - loading → `<Loading label="Opening workspace…" />`.
  - otherwise `ProjectContext.Provider` → if the address has a repository (`useParams().repoId`; UNVERIFIED that a hook in the workspace layout sees the child segment's param: if it is undefined, read it from `usePathname()` with `/^\/w\/[^/]+\/r\/([^/]+)/`) is set: `RepositoryProvider repoId` → `ContextBar workspace repositories repo={useOptionalRepository()}` and children; else `ContextBar … repo={null}` and children. (Render the bar inside the provider so it can read the repository state.)
  - No page heading, no tabs (delete them).
  - When `repoId` is not in `repositories`, render `PageFrame page="ask" title="Repository not found"` with "It is not in this workspace, or your access does not include it." and a link to Overview.

### 2. Route files

| File | Content |
|---|---|
| `app/(app)/w/[projectId]/page.tsx` | `<OverviewPage />` |
| `app/(app)/w/[projectId]/people/page.tsx` | `<PeopleFrame />` |
| `app/(app)/w/[projectId]/settings/page.tsx` | server component: `redirect()` per the map below |
| `app/(app)/w/[projectId]/r/[repoId]/page.tsx` | server component: `redirect()` to `/ask`, `/guide` or `/history` by `?tab=`, keeping `branch` |
| `app/(app)/w/[projectId]/r/[repoId]/layout.tsx` | passes children through (the repository provider lives in `ProjectFrame`); exists so the three pages share a segment |
| `app/(app)/w/[projectId]/r/[repoId]/ask/page.tsx` | `<AskPage />` |
| `…/guide/page.tsx` | `<GuidePage />` |
| `…/history/page.tsx` | `<HistoryPage />` |
| `app/(app)/how-it-works/page.tsx` | `export const metadata = { title: "How it works" }`; `<HowPage />` |
| `app/(app)/account/page.tsx` | `export const metadata = { title: "Account" }`; `<AccountFrame />` |

Redirects (Next 15 server components receive `params` and `searchParams` as promises):

```tsx
export default async function Settings({ params, searchParams }: {
  params: Promise<{ projectId: string }>; searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { projectId } = await params;
  const section = (await searchParams).section;
  const target = { repositories: `/w/${projectId}?panel=add-repository`, usage: `/w/${projectId}?panel=ai`,
    roles: `/w/${projectId}/people?panel=roles`, audit: `/w/${projectId}/people?panel=audit` }[String(section)];
  redirect(target ?? `/w/${projectId}`);
}
```

The repository redirect maps `tab=guide` → `guide`, `tab=history` → `history`, anything else → `ask`, and appends `?branch=` when present.

### 3. Pages in their frames (existing components inside, minimal glue)

Each page component calls `PageFrame` with the values below and puts today's component in the body. Pages do not change those components (Phase 2 rebuilds them).

| Component | `page` | `title` | `documentTitle` | drawer (sections) | default open | body |
|---|---|---|---|---|---|---|
| `OverviewPage` | overview | workspace name | ["Overview", name] | `add-repository` "Add repository" → `<AddRepository />`; `ai` "AI and models" → `<AiUsage />` | closed | `<ProjectHome />` |
| `AskPage` | ask | `Ask about {full_name}` (hidden) | ["Ask", full_name] | none yet (the scope tree is still inside `MemoryWorkspace`) | — | `MemoryWorkspace` and `FilePane` (below); `wide` |
| `GuidePage` | guide | `Guide to {full_name}` | ["Guide", full_name] | none yet | — | `GuideView` |
| `HistoryPage` | history | `History of {branch}` | ["History", full_name] | none yet | — | `HistoryView` |
| `PeopleFrame` | people | "People" | ["People", workspace name] | `roles` "Roles" → `<RolesPanel />`; `audit` "Audit log" → `<AuditPanel />` (only owner or `view_audit`) | closed | `<PeoplePage />` |
| `AccountFrame` | account | "Account" | ["Account"] | none | — | `<AccountPage />` |
| `HowPage` | how | "How it works" | ["How it works"] | none yet | — | the five-line model from `03-architecture-and-plan.md` 1.2 as an ordered list, and its "Honest limits" paragraph (WP-F10 replaces this page) |
| `Home` | overview | "Welcome" | ["Welcome"] | none | — | today's welcome (copy says "workspace") |

If an existing component renders its own `h1` (for example `AccountPage`, `PeoplePage`, `ProjectHome` via the old frame), pass `titleHidden` so the page keeps exactly one visible `h1`, or, if the component's `h1` duplicates `title`, keep `PageFrame`'s `h1` and note the duplicate in the build log for the page WP (two `h1` elements are not allowed; check with the smoke script).

`AskPage` and `GuidePage` glue, from `useRepository()`:
- `MemoryWorkspace` gets the same props `RepoPage` passed (`components/repo/RepoPage.tsx:122-127`): `repoId`, `branch`, `scopeFiles`, `scopeReady`, `scopeProblem`, `onRetryScope`, `needsReindex` (from `status.needs_reindex`), `onSync` (when `access.sync_repository`), `onOpenFile`, `selectedPath`, `onAsked` (keep the old localStorage tick for now), keyed by `${repo.id}:${branch}`.
- File pane by address: `onOpenFile(path, range)` pushes `?file=<path>` and, with a range, `&lines=<start>-<end>`; `AskPage` reads them and renders `FilePane` (`key={branch}`, `focus` from `lines`, `onOpen` pushes another file, `onClose` pushes the address without `file` and `lines` and returns focus to the element that opened it when known).
- `GuideView`'s `onOpenFile(path)` navigates to `/w/{id}/r/{repo}/ask?file=<path>&branch=<branch>` (WP-F06 opens it in place instead).
- `GuideView` and `HistoryView` get `version` from `useRepository().version`, `canSync`, `syncing`, `onSync` from the context; `HistoryView` keeps `branches`, `access`, `onBranchCreated` (refresh branches with `retry` and `setBranch(name)`).

### 4. Split `SettingsPage.tsx`

Move its four sections into: `components/overview/AddRepository.tsx` (the `AddRepository` function, including create-on-GitHub for now; WP-F04 removes that part), `components/overview/AiUsage.tsx` (`Usage`), `components/people/RolesPanel.tsx` (`Roles`, unchanged for now; WP-F08 removes colours and branch rules), `components/people/AuditPanel.tsx` (`AuditLog`). Each becomes a default export. The Roles panel no longer receives `overrides` from the context: fetch `/projects/{id}/branch-overrides` inside it for now. Delete `SettingsPage.tsx`.

### 5. Shell

- `AppShell`: remove `<main>`; children render directly after the header.
- `PageFrame`: the body wrapper becomes `<main id="main" tabIndex={-1} className="page-main">`. Every signed-in route now renders exactly one `PageFrame` (check: `rg -n "PageFrame" frontend/components frontend/app` covers Overview, Ask, Guide, History, People, Account, How it works, Home, the not-available states, `(app)/error.tsx` and `(app)/not-found.tsx`; update those two to use `PageFrame` too).
- `shell.css`: context bar rules from WP-F02 stay; delete `.tabs*`, `.page-heading`, `.owner-badge`, `.repo-head*`, `.branch-pick`, `.sync-pill*`, `.sync-progress` once nothing uses them (`rg` each class in `components` and `app` first).
- Delete `lib/useRepo.ts` and `components/repo/RepoPage.tsx`.

### 6. `scripts/ui-audit/journey_backend.py`

Add `argparse` options `--port` (default 8010) and `--db` (default the current `devhive_e2e_b5.db` path in the temp folder); use them for `uvicorn.run(..., port=args.port)` and the database path. Behaviour with no arguments is unchanged.

### 7. `scripts/ui-audit/smoke.mjs` (new)

A `playwright-core` script (Chrome at `CHROME_PATH` or the default path used by the other scripts) with `AUDIT_URL` (default `http://127.0.0.1:3010`) that:
1. Signs up a fresh account through `/api/session/register` (as `journey.mjs` does), creates a workspace through the UI's "New workspace…" dialog, and links the fake repository by address (`https://github.com/team/alpha` works with `journey_backend.py`'s fakes; read `test_insights.InsightGitHub` for a repository it knows).
2. Visits Overview, Ask, Guide, History, People, How it works, Account; on each checks: one `h1`; `document.title` ends with "· DevHive" and starts with the page name from `03` section 2.5; no console error and no 404 response from the app's own origin.
3. Visits `/w/<id>/r/<repo>?tab=guide`, `/w/<id>/settings?section=roles`, `/w/<id>/settings` and checks the redirected path (`/guide`, `/people?panel=roles` with the Roles heading focused, `/w/<id>`).
4. On Overview, opens the drawer with the header toggle by keyboard (Tab to it, Enter), checks focus is inside the drawer at 900 px viewport width (overlay mode), presses Escape, and checks focus returned to the toggle.
5. Visits an unknown address and checks "This page does not exist".
6. Prints PASS/FAIL lines and exits 1 on any failure.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f03"; npx next build
```

Run your own servers:

```powershell
New-Item -ItemType Directory -Force "$env:TEMP\devhive-wp-F03" | Out-Null
..\backend\.venv\Scripts\python.exe scripts\ui-audit\journey_backend.py --port 8123 --db "$env:TEMP\devhive-wp-F03\api.db"
# second shell:
$env:NEXT_DIST_DIR = ".next-wp-f03"; $env:BACKEND_URL = "http://127.0.0.1:8123"
$env:NEXT_SESSION_SECRET = "wp-f03-session-secret-at-least-32-characters"
$env:DATABASE_URL = "file:$($env:TEMP -replace '\\','/')/devhive-wp-F03/ui.db"
npx prisma migrate deploy
npx next dev -p 3123 --hostname 127.0.0.1
# third shell:
$env:AUDIT_URL = "http://127.0.0.1:3123"; node scripts/ui-audit/smoke.mjs
```

Afterwards stop only the processes on ports 3123 and 8123, delete `.next-wp-f03`, restore `tsconfig.json` and `next-env.d.ts` from the checkpoint (commands in WP-F01).

## Acceptance criteria

- `tsc` clean; `next build` succeeds; `smoke.mjs` passes.
- `rg -n "useRepo\b|RepoPage|SettingsPage|branch-overrides\"\)" frontend/components frontend/app frontend/lib` finds only the fetch inside `RolesPanel.tsx`.
- `rg -n "<main" frontend/components frontend/app` finds only `PageFrame.tsx`.
- Every old address in `03` section 2.7 redirects as listed.

## Ports and dist dir

Next 3123, backend 8123, `NEXT_DIST_DIR=.next-wp-f03`, temp `%TEMP%\devhive-wp-F03`.

## Build log

Append your section. List every moved file (old → new path) and every component that still renders its own `h1`, so the Phase 2 WPs know.
