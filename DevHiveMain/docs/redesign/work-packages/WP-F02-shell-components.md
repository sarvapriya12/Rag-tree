# WP-F02 Shell components, contexts and contracts

Phase 1, frontend lane. Depends on: WP-F01. Can run in parallel with: backend WPs. Size M.

## Goal

Build every shell piece the new information architecture needs (header, page nav, avatar menu, accessible menu primitive, page frame with drawer, context bar with switchers, branch select and sync control, repository context), the shared helpers (titles, storage, formatting, loading, AI state, status components), all new API types, route-level error, not-found and loading pages, and security headers. Swap the sidebar and top bar for the new header. WP-F03 then wires routes to these pieces.

## Why

Owner requirement 5: pages in the header nav, features in a navigation drawer. Today there are three tab levels, a sidebar whose width depends on the route and a breadcrumb that loops (`01-frontend` F02, F04, F12, F13). Per-page titles are missing (F01, WCAG 2.4.2 Level A). There is no error or not-found page (F15).

## Files

May create (all under `frontend/`):
- `components/shell/Header.tsx`, `PageNav.tsx`, `AvatarMenu.tsx`, `Menu.tsx`, `PageFrame.tsx`, `RouteFocus.tsx`, `ContextBar.tsx`, `WorkspaceSwitcher.tsx`, `RepositorySwitcher.tsx`, `BranchSelect.tsx`, `SyncControl.tsx`, `NewWorkspaceDialog.tsx`
- `components/common/Status.tsx`
- `lib/drawer.tsx`, `lib/title.ts`, `lib/storage.ts`, `lib/format.ts`, `lib/useLoad.ts`, `lib/ai.tsx`, `lib/repository.tsx`
- `app/not-found.tsx`, `app/(app)/not-found.tsx`, `app/(app)/error.tsx`, `app/(app)/loading.tsx`

May edit:
- `components/shell/AppShell.tsx` (replace the sidebar and top bar with `Header`; keep its providers and the `<main id="main">` element for now)
- `types.ts` (add types; do not remove any yet)
- `app/layout.tsx` (metadata only)
- `next.config.ts` (headers)
- `app/styles/shell.css`, `app/styles/components.css`

Must not touch: route `page.tsx` files, `components/project/*`, `components/repo/*`, `MemoryWorkspace.tsx` and the other page components, `lib/useRepo.ts`, `lib/project.tsx`, `lib/app.tsx` (read them), the backend.

Backups to `%TEMP%\devhive-wp-F02\backup\…`.

## Contracts used (from `03-architecture-and-plan.md` Appendix A; backend WPs B03 and B06 implement them)

`GET /repositories/{id}/sync-status?branch=`, `POST /repositories/{id}/sync?branch=&background=true` (202, or 409 when already syncing), `GET /repositories/{id}/freshness?branch=`, `GET /auth/ai`. Code must tolerate a 404 from `/freshness` (WP-B06 may land after this WP): treat it as unknown.

## Steps

### 1. Types (`types.ts`, add exactly these; keep existing ones)

```ts
export type Coverage = { indexed_files: number | null; eligible_files: number | null; file_cap: number | null;
  partial: boolean; reasons: ("file_cap" | "tree_truncated" | "unreadable")[]; known: boolean };
export type WeeklySchedule = { enabled: boolean; next_run: string | null; day: string; local_time: string; time_zone: string };
export type SyncState = "never" | "running" | "done" | "failed";
export type SyncStatus = { branch: string; state: SyncState; trigger: "manual" | "weekly" | null;
  stage: "commits" | "files" | "saving" | null; started_at: string | null; finished_at: string | null;
  last_success_at: string | null; error: string | null; imported: number; head_sha: string | null;
  needs_reindex: boolean; coverage: Coverage; weekly?: WeeklySchedule };
export type Freshness = { branch: string; github_head: string | null; indexed_head: string | null; behind: boolean | null };
export type CitationCheck = { valid: number; removed: number; uncited: boolean };
export type IntentModelTrace = { mode: "shadow" | "on"; label: "direct_show" | "direct_history" | "needs_model";
  confidence: number; agrees: boolean };
export type Trace = { intent: string; routed: "ai" | "show" | "history" | "cache" | "none"; depth: Depth; scope: string[];
  scope_files: number; candidates: number; ranked: number; windows: number; folders_in_scope: number;
  folders_covered: number; folders_with_code: number; top_score: number | null; evidence_chars: number;
  expansion: string[]; hint_used: boolean; rerank_attempted: boolean; intent_model: IntentModelTrace | null;
  provider: string | null; local: boolean; llm_status: string; llm_calls: number; tokens: number;
  citations: CitationCheck; cached: boolean; duration_ms: number; coverage: Coverage };
export type QuestionSummary = { id: string; question: string; branch: string; depth: Depth; scope: string[];
  intent: string; routed: Trace["routed"]; llm_status: string; provider: string | null; cached: boolean;
  rating: 1 | -1 | null; created_at: string };
export type Checklist = { github_connected: boolean; has_repository: boolean; synced_any: boolean; asked_any: boolean; has_teammate: boolean };
export type OverviewRepository = Repository & { created_at: string; status: SyncStatus };
export type OverviewData = { project: Project & { created_at: string }; repositories: OverviewRepository[];
  checklist: Checklist; weekly_sync: WeeklySchedule };
export type LocalModelStatus = { enabled: boolean; reachable: boolean | null; model: string | null; model_present: boolean | null;
  fast_model_present: boolean | null; tasks: string[]; checked_at: string | null; error: string | null };
export type AiProviderRow = { provider: "groq" | "gemini" | "ollama"; label: string; model: string | null; shared: boolean;
  personal: boolean; tokens_today: number; calls_today: number; free: boolean; local?: LocalModelStatus };
export type AiPolicy = { remote_answers: boolean; remote_summaries: boolean; can_change: boolean };
export type AiData = { day: string; tokens: number; daily_cap: number | null; providers: AiProviderRow[]; policy: AiPolicy;
  extras: { embedding_mode: "semantic" | "lexical"; reranker: { configured: boolean; loaded: boolean };
            intent_model: { mode: "off" | "shadow" | "on"; ready: boolean }; query_expansion: "off" | "symbols" } };
export type FeedFile = { name: string; status: string; additions: number; deletions: number };
export type FeedCommit = { sha: string; short: string; author: string; committed_at: string | null; title: string; message: string;
  files: FeedFile[]; files_total: number; note: { id: string; body: string; author: string; created_at: string } | null; url: string };
export type FeedAuthor = { person: string; commits: number; first_at: string | null; last_at: string | null };
export type FeedData = { branch: string; total: number; offset: number; limit: number; has_more: boolean; imported_at: string | null;
  commits: FeedCommit[]; authors: FeedAuthor[] };
export type Note = { id: string; kind: "file" | "commit"; path: string | null; sha: string | null; commit_title: string | null;
  body: string; author: string; author_id: string; created_at: string; updated_at: string | null; can_edit: boolean };
export type NotesData = { branch: string; can_write: boolean; notes: Note[] };
export type AuditRow = { id: string; action: string; target: string; allowed: boolean; actor_id: string | null;
  actor_name: string | null; detail: string; created_at: string };
```

Change: `LlmStatus` adds `"uncited" | "workspace_off"`; `Answer` adds `question_id?: string | null; trace?: Trace; coverage?: Coverage;` and `llm_provider?: "groq" | "gemini" | "ollama"`; `Person.email: string | null`.

### 2. Helpers

`lib/storage.ts` (one place for every `localStorage` key; every access in `try`/`catch`):

```ts
export const KEYS = { lastWorkspace: "devhive_last_project", depth: "devhive_ask_depth" } as const;
export function read(key: string): string | null;
export function write(key: string, value: string | null): void;   // null removes
export const lastRepoKey = (workspaceId: string) => `devhive_last_repo_${workspaceId}`;
export const drawerKey = (page: PageKey) => `devhive_drawer_${page}`;
```

`lib/format.ts`: `message(error: unknown, fallback: string): string`; `ago(value: string | null | undefined): string | null` ("just now" under 2 minutes, "{n} min ago" under 90, "{n} hours ago" under 48 hours, else the local date; uses `asDate` from `lib/query.ts`); `shortDate(value)`; `count(n: number, one: string, many: string)` ("1 file", "3 files", with thousands separators).

`lib/useLoad.ts`: `useLoad<T>(load: () => Promise<T>, deps: unknown[]): { data: T | null; error: string; loading: boolean; retry: () => void }`. Ignores results that arrive after `deps` changed.

`lib/title.ts`:

```ts
/** Sets document.title to "Part · Part · DevHive" for pages whose names come from the API. */
export function useDocumentTitle(parts: (string | null | undefined)[]): void;
```

`lib/ai.tsx`: one shared fetch of `/auth/ai` for the whole page (module-level store with `useSyncExternalStore`): `useAi(): { providers: LlmSettings[] | null; active: boolean; summary: string; reload: () => void }`. `summary` is "Groq and Gemini" style text of active providers. `reload()` refetches and updates every user (Account calls it after a key change).

`lib/drawer.tsx`:

```ts
export type PageKey = "overview" | "ask" | "guide" | "history" | "people" | "how" | "account";
export const DRAWER_DOCK_QUERY = "(min-width: 1100px)";
export function DrawerProvider({ children }: { children: ReactNode }): JSX.Element;  // used by AppShell
/** Called by PageFrame: registers the current page's drawer so the header toggle controls it. */
export function usePageDrawer(page: PageKey, label: string, defaultOpen: boolean, available: boolean):
  { open: boolean; docked: boolean; setOpen: (open: boolean) => void };
/** Used by the header toggle. */
export function useDrawerToggle(): { available: boolean; open: boolean; label: string; toggle: () => void } ;
```

Rules: docked when `DRAWER_DOCK_QUERY` matches; docked open state read from and written to `storage.drawerKey(page)` (`"1"`/`"0"`, default `defaultOpen`); in overlay mode the drawer always starts closed and is never saved; `?panel=<id>` in the address forces it open (PageFrame handles focus).

`components/common/Status.tsx`:

```tsx
export function Loading({ label }: { label: string }): JSX.Element;      // <p className="muted" role="status"><span className="spinner" aria-hidden="true" /> {label}</p>
export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }): JSX.Element; // role="alert", "Try again"
export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }): JSX.Element;
```

### 3. Menu primitive (`components/shell/Menu.tsx`)

```tsx
export type MenuItem =
  | { kind: "link"; label: string; href: string; current?: boolean }
  | { kind: "action"; label: string; onSelect: () => void; danger?: boolean }
  | { kind: "radio"; label: string; checked: boolean; onSelect: () => void }
  | { kind: "separator" }
  | { kind: "heading"; label: string; detail?: string };
export default function Menu({ label, buttonContent, items, align = "start", className }: {
  label: string;               // accessible name of the button, e.g. "Workspace: Payments"
  buttonContent: ReactNode;    // what the button shows
  items: MenuItem[];
  align?: "start" | "end";
  className?: string;
}): JSX.Element;
```

Behaviour (WAI-ARIA menu button): `button` with `aria-haspopup="menu"`, `aria-expanded`, `aria-controls`; the list has `role="menu"`; items `role="menuitem"` (links are `<Link role="menuitem">`), `menuitemradio` with `aria-checked`, separators `role="separator"`, headings `role="presentation"` (not focusable). Enter, Space or ArrowDown opens and focuses the first item; ArrowUp opens and focuses the last; ArrowUp/ArrowDown move; Home/End; Escape closes and returns focus to the button; Tab closes; a click outside closes; choosing an item closes and returns focus to the button (links navigate). Items are at least `var(--control-sm)` tall.

### 4. Header (`Header.tsx`, `PageNav.tsx`, `AvatarMenu.tsx`)

`Header` renders, in order: the drawer toggle (only when `useDrawerToggle().available`; `icon-button`, `aria-controls="page-drawer"`, `aria-expanded`, `aria-label` "Show {label}"/"Hide {label}", `title` the same), the brand link (`<Link href="/" className="brand">` with `BrandMark` and "DevHive"; below 760 px the word is visually hidden), `PageNav`, `AvatarMenu`. `<header className="app-header">`, sticky.

`PageNav({ })` reads the address (`usePathname`, `useParams`) and `useApp().projects`:

```ts
type NavPage = { key: "overview" | "ask" | "guide" | "history" | "people" | "how"; label: string; href: string | null };
```

- Workspace id: from the address, else `storage.read(KEYS.lastWorkspace)` if it is one of `projects`, else null.
- Repository id: from the address; else `storage.read(lastRepoKey(workspaceId))` if it is a repository of that workspace (the context gives the list; in this WP use `api<Repository[]>(`/projects/${id}/repositories`)` once per workspace, cached in the component); else the first repository; else null.
- Hrefs: Overview `/w/{ws}`; Ask/Guide/History `/w/{ws}/r/{repo}/ask|guide|history` keeping `?branch=` when already on a repository page; People `/w/{ws}/people`; How it works `/how-it-works`. A page whose href is null is not rendered.
- Current page: Overview when the path is exactly `/w/{ws}`; Ask/Guide/History by the last path segment; People; How it works. `aria-current="page"` on it.
- Wide screens: `<nav aria-label="Pages">` with the links in a row. Below 760 px: a `Menu` labelled "Pages" whose button shows the current page's name.
- Write `storage.write(lastRepoKey(ws), repoId)` whenever the address has a repository.

`AvatarMenu`: a `Menu` with `align="end"`, `label` "Account menu for {user.name}", button content an initial avatar (GitHub avatar when `user.github_login`: `https://github.com/{login}.png?size=64`, `alt=""`), items: heading (name, detail email), link "Account" (`/account`), separator, heading "Theme", radio items Match system / Light / Dark (`useThemeMode()` from `lib/theme.ts`), separator, action "Sign out" (`useApp().signOut`).

### 5. Page frame and route focus

`PageFrame.tsx`:

```tsx
export default function PageFrame({ page, title, titleHidden = false, documentTitle, drawer, drawerLabel,
  defaultDrawerOpen = false, actions, wide = false, children }: {
  page: PageKey; title: string; titleHidden?: boolean;
  documentTitle: (string | null | undefined)[];  // ["Ask", "team/alpha"] -> "Ask · team/alpha · DevHive"
  drawer?: ReactNode;                              // DrawerSection elements; omit for a page without a drawer
  drawerLabel?: string;                            // "Ask tools"
  defaultDrawerOpen?: boolean; actions?: ReactNode; wide?: boolean; children: ReactNode;
}): JSX.Element;

export function DrawerSection({ id, title, children }: { id: string; title: string; children: ReactNode }): JSX.Element;
```

Markup:

```html
<div class="page-layout [page-layout--wide]">
  <aside id="page-drawer" class="drawer [drawer--overlay]" aria-label="Ask tools"  (docked)
         role="dialog" aria-modal="true" aria-labelledby="page-drawer-title"   (overlay only)>
    <div class="drawer__head"><h2 id="page-drawer-title" class="drawer__title" tabindex="-1">Ask tools</h2>
      <button class="icon-button" aria-label="Close Ask tools">×</button></div>
    …DrawerSection: <section id="panel-scope" aria-labelledby="panel-scope-title"><h2 id="panel-scope-title" tabindex="-1">Where to look</h2>…</section>
  </aside>
  <div class="drawer-backdrop" (overlay only, aria-hidden, click closes)></div>
  <div class="page-main" id="page-main">
    <div class="page-head"><h1 tabindex="-1" class="[sr-only]">{title}</h1><div class="page-head__actions">{actions}</div></div>
    {children}
  </div>
</div>
```

- In this WP `PageFrame` does not render `<main>`: `AppShell` still owns `<main id="main">`. WP-F03 moves `<main id="main">` into `PageFrame` (replacing `div.page-main`) when every route uses it. Write a comment saying so.
- Overlay mode: focus to `#page-drawer-title` on open; trap Tab inside the drawer; Escape closes; focus returns to the header toggle (`document.querySelector('[aria-controls="page-drawer"]')`); while open set `inert` on `.app-header`, `.context-bar` and `#page-main`.
- `?panel=<id>`: on mount and when it changes, open the drawer and focus `#panel-<id>-title` (scroll it into view).
- `useDocumentTitle(documentTitle)`.

`RouteFocus.tsx` (rendered once by `AppShell`): on every pathname change after the first render, focus the first `h1` in the page (`preventScroll: false`). It does not announce anything itself (focusing the heading is the announcement).

### 6. Context bar pieces (not mounted yet; WP-F03 mounts them)

`lib/repository.tsx`:

```ts
export type RepositoryState = {
  repo: Repository; branch: string; branches: string[]; access: Record<string, boolean>;
  scopeTree: ScopeTreeData | null; indexProblem: string;
  status: SyncStatus | null; freshness: Freshness | null;
  syncing: boolean;                 // status.state === "running" or a start request is in flight
  sync: () => Promise<void>;        // POST /sync?background=true, then poll
  version: number;                  // increases when a sync finishes, so pages refetch
  setBranch: (name: string) => void;// router.push to the same page with ?branch= (drops ?file and ?commit)
  retry: () => void;
};
export const RepositoryContext: React.Context<RepositoryState | null>;
export function RepositoryProvider({ repoId, children }: { repoId: string; children: ReactNode }): JSX.Element;
export function useRepository(): RepositoryState;          // throws outside a provider
export function useOptionalRepository(): RepositoryState | null;
```

Port the loading logic of `lib/useRepo.ts` (repository, branches, access, scope tree; branch from `?branch=`, else default branch, else first branch; drop late answers for an old branch), plus: `GET /sync-status` on branch change; `GET /freshness` on branch change (404 or error → null); `sync()` posts with `background=true`, treats 409 as "already syncing" (start polling), polls `GET /sync-status` every 2000 ms while `state === "running"`, and when it turns `done` reloads the scope tree and status, increases `version`, and calls `notify.ok("{imported} new commits read; {indexed} files searchable" + (partial ? " (partial: {indexed} of {eligible} files)" : "") + ".")`; when it turns `failed` calls `notify.error("Sync failed: {error}")`. While the provider is unmounted polling stops. While rendering children before `repo` loads, render `<Loading label="Opening repository…" />`; on error render `ErrorState` with retry.

`ContextBar.tsx`:

```tsx
export default function ContextBar({ workspace, repositories, repo }: {
  workspace: Project; repositories: Repository[];   // from the workspace context
  repo: RepositoryState | null;                     // null on Overview and People
}): JSX.Element;
```

Renders `<div className="context-bar" role="region" aria-label="Workspace and repository">` with `WorkspaceSwitcher`, then (`›` separators `aria-hidden`) `RepositorySwitcher`, and when `repo` is set `BranchSelect` and `SyncControl`.

- `WorkspaceSwitcher({ current })`: `Menu` labelled "Workspace: {name}", items = `useApp().projects` as radio items (checked = current) navigating to `/w/{id}`, separator, action "New workspace…" opening `NewWorkspaceDialog` (a native `<dialog>` with a labelled name input (2-120 characters), Create (uses `useApp().createProject`) and Cancel; focus to the input on open, back to the menu button on close).
- `RepositorySwitcher({ workspaceId, repositories, currentId, canAdd })`: `Menu` labelled "Repository: {full_name}" or "Choose a repository"; radio items navigate to the same page kind (`ask`, `guide`, `history` from the current path; Ask from Overview or People) for that repository; separator and link "Add repository" to `/w/{id}?panel=add-repository` when `canAdd`.
- `BranchSelect({ repo })`: native `<select aria-label="Branch">`, with today's commit-on-click-Enter-or-blur logic (`components/repo/RepoPage.tsx:41-43, 69-73, 92-101`); calls `repo.setBranch`.
- `SyncControl({ repo })`: visible text (not a live region) from `status`: never "Not synced yet"; running "Syncing…" plus stage ("reading commits", "indexing files", "saving"); done "Indexed {ago}" and " · {indexed} files" or, when partial and known, " · Partial: {indexed} of {eligible} files" with a warning icon and the reasons in `title`; done but unknown partial " · may not cover every file"; failed "Sync failed {ago}" with the error in `title` and a visually hidden copy; `needs_reindex` "Needs a re-sync". When `freshness.behind` add "New commits on GitHub". Button "Sync" (`button-secondary`, small) only when `access.sync_repository`; disabled while syncing; otherwise the text "Read only". A separate `<span className="sr-only" role="status">` announces only transitions: "Sync started.", "Sync finished.", "Sync failed: {error}".

### 7. AppShell

Replace the sidebar (`AppShell.tsx:59-78`) and the top bar (`:80-95`) with `<Header />` and `<RouteFocus />`; wrap children in `DrawerProvider`; keep the skip link (`#main`), `NotifyProvider`, `AppContext` and the `<main id="main" tabIndex={-1}>` element around `children`. Delete `useNarrow`, `pageName` and the create-project form (the switcher's dialog replaces it). `Home.tsx` still renders its own create form for the first workspace.

### 8. Route-level pages

- `app/not-found.tsx` (no shell; outside the signed-in layout): centred tree mark (40 px), h1 "This page does not exist", link "Go to DevHive" (`/`). `export const metadata = { title: "Page not found" }`.
- `app/(app)/not-found.tsx`: same text inside the shell.
- `app/(app)/error.tsx` ("use client"; props `{ error, reset }`): h1 "Something went wrong on this page", buttons "Try again" (`reset()`) and link "Go to DevHive"; sets `document.title = "Something went wrong · DevHive"`.
- `app/(app)/loading.tsx`: `<Loading label="Loading…" />`.

### 9. Metadata and headers

- `app/layout.tsx`: `metadata = { title: { default: "DevHive", template: "%s · DevHive" }, description: "A workspace that remembers why code changed" }`.
- `next.config.ts`: add

```ts
async headers() {
  return [{ source: "/:path*", headers: [
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
    { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  ] }];
},
```

(A full CSP is LATER: the theme boot script is inline.)

### 10. CSS

In `styles/shell.css` add the rules for `.app-header`, `.brand`, `.page-nav`, `.avatar-menu`, `.context-bar` (height `var(--context-h)`, wraps to two lines below 760 px), `.sync-control`, `.page-layout` (grid: `var(--drawer-w) minmax(0, 1fr)` when docked and open; one column otherwise), `.drawer`, `.drawer--overlay` (fixed, `min(88vw, 360px)` wide, full height below the header, `box-shadow: 0 6px 24px var(--shadow)`), `.drawer-backdrop` (`var(--overlay)`), `.page-main` (max width `var(--page-max)`, centred, `page-layout--wide` removes the max), `.page-head`. Sticky header and context bar; `html { scroll-padding-top: calc(var(--header-h) + var(--context-h) + 8px); }` in `shell.css`. Current nav item: `color: var(--accent-ink)`, `background: var(--accent-soft)`, `box-shadow: inset 0 -2px 0 var(--accent)`. In `components.css` add `.menu`, `.menu__item`, `.menu__separator`, `.menu__heading`, and the `dialog` styles. Remove the sidebar, rail, top bar and breadcrumb rules from `shell.css` (`.sidebar*`, `.project-*`, `.app-shell.rail*`, `.topbar*`, `.crumb*`, `.account-actions`, `.main-area*` except what `<main>` still needs). Use only the breakpoints 760 px and 1100 px. Every interactive element at least 24 px in both dimensions; header controls `var(--control-sm)`.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f02"; npx next build
```

Browser check with the F01 setup on ports 3010 and 8010 (same commands as WP-F01, `NEXT_DIST_DIR=.next-wp-f02`, temp folder `%TEMP%\devhive-wp-F02`): sign in, check by keyboard only that the avatar menu opens with Enter, moves with arrows, closes with Escape and returns focus; the theme radio items switch the theme; the workspace switcher lists workspaces and "New workspace…" creates one; the page nav shows Overview, People and How it works on a workspace page (Ask, Guide and History links exist when the workspace has a repository; their targets are created by WP-F03, so a 404 there is expected in this WP); an unknown address shows "This page does not exist". Response headers of `/login` include `X-Frame-Options: DENY`. Stop your servers, delete `.next-wp-f02`, restore `tsconfig.json` and `next-env.d.ts` from the checkpoint (see WP-F01).

## Acceptance criteria

- `tsc` clean for code files; `next build` succeeds.
- `rg -n "sidebar|crumb|topbar" frontend/components/shell/AppShell.tsx frontend/app/styles/shell.css` finds nothing.
- Every new component and hook named above exists with the stated props.
- Keyboard checks above pass; no element under 24 px in the header (check with the browser's inspector or `measure.mjs` if you can sign in as its default account; otherwise record "not measured").

## Ports and dist dir

Next 3010, backend 8010, `NEXT_DIST_DIR=.next-wp-f02`, temp `%TEMP%\devhive-wp-F02`.

## Build log

Append your section. Under "Notes for other WPs": "WP-F03 mounts ContextBar and PageFrame, moves `<main>` into PageFrame, and deletes `lib/useRepo.ts`. Page WPs use `PageFrame`, `DrawerSection`, `useRepository`, `useLoad`, `Status`, `useAi`, and the types listed."
