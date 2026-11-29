# 03 Architecture and plan

Date: 2026-11-22. Stage: plan. Author: lead architect (Opus). Inputs: `00-brief.md`, the three `01-*` analyst reports, `02-improvement-register.md`, and the code in the working tree (read where a contract had to be grounded; files and lines are cited). This stage changed no code and no config. The only thing run was a contrast calculation (section 3.2) with the project's Python in the session scratchpad.

Builders: you are given one work package (WP) file in `work-packages/`. Read `00-brief.md` and your WP file first. This document is the map; your WP file is the contract. Where the two differ, your WP file wins and you note it in `04-build-log.md`.

Paths are relative to `DevHiveMain/` unless they start with a drive letter.

Contents

1. Target architecture
2. Information architecture
3. Visual system
4. Backend plan
5. Local small-model subsystem
6. Workflow and understanding (docs and the How it works page)
7. Execution plan
8. Verification plan
9. Rollback and safety
10. Decisions for the owner, LATER backlog, known risks

Appendix A. API contracts (JSON)
Appendix B. Contrast results, full

---

## 1. Target architecture

### 1.1 The product in one sentence

DevHive is a workspace that remembers why code changed: it reads a GitHub branch (commits and code), keeps a bounded searchable copy, and answers plain-English questions with the code, commits and authors it used, so the reader can check every claim.

### 1.2 Mental model (this text is used on Overview and How it works)

1. **In.** A GitHub repository, linked to a workspace, and the people allowed to see it.
2. **Sync.** DevHive reads the branch: recent commits with their diffs, then up to a fixed number of code files (400 by default). It cuts files into pieces of about 25 lines, turns each piece into a numeric fingerprint, and records how much of the branch it covered.
3. **Ask.** A question carries a scope (which folders may be used) and a depth (how much effort). Keyword search and meaning search are combined, grouped by folder, and trimmed to a budget.
4. **Out.** Either a direct answer from the index (no AI), or an AI answer whose every claim points at numbered evidence. Code windows, commits and authors are shown beside it, with a fold that says how the answer was found.
5. **Guard.** Roles and per-repository limits decide who sees what. DevHive reads GitHub and never writes to it. The only things people write are notes, stored in DevHive.

Honest limits, stated on Overview (short) and How it works (full): the index may cover only part of a large repository and DevHive says so; AI answers send code excerpts to Groq or Gemini unless the workspace turns that off or a local model answers; sync is manual or weekly, not live.

### 1.3 Page map

Six header pages. Each is one part of DevHive and nothing else.

| Page | Route | The one part it represents |
|---|---|---|
| Overview | `/w/:workspaceId` | The workspace: which repositories are linked, whether each is ready, health of AI and models |
| Ask | `/w/:workspaceId/r/:repoId/ask` | Asking the code a question and checking the evidence |
| Guide | `/w/:workspaceId/r/:repoId/guide` | Understanding one repository's code: what it is, where to start, what each folder does |
| History | `/w/:workspaceId/r/:repoId/history` | How and why the code changed: commits, people, notes, open pull requests (read only) |
| People | `/w/:workspaceId/people` | Who may see and do what: members, roles, audit |
| How it works | `/how-it-works` | How DevHive itself reads, indexes, answers and guards (static) |

Not pages: **Account** (`/account`, opened from the avatar menu: sign-in methods, personal AI keys, appearance, sign out) and the sign-in screens (`/login`, `/auth/*`).

### 1.4 How the parts connect

```
Browser (Next.js 15, React 19)
  AppShell: header (drawer toggle, tree logo, page nav, avatar menu)
    ProjectFrame (workspace context + repository context + context bar)
      PageFrame (one per page: drawer of that page's features + main)
  |  every API call goes to /api/backend/<path> (same origin)
Next server routes
  /api/backend/[...path]  adds the session token, checks Origin on writes, 50 KB body cap
  /api/session/*, /api/github/*  sign-in and OAuth (code redeemed by the backend)
  |
FastAPI (one uvicorn worker)
  routes/auth, people, projects, repositories, memory, history, questions
  permissions.py   who may do what (owner, roles, per-repository limits)
  sync_jobs.py     one sync per branch at a time, status rows, background mode
  syncing.py, indexing.py, chunking.py, summaries.py     read GitHub, build the index
  rag.py, retrieval.py, rerank.py, expand.py              search
  query.py, intent_model.py, answers.py                   read the question, no-AI answers
  llm.py, router.py, providers.py, local_models.py        AI calls: Ollama (optional), Groq, Gemini
  health.py, logs.py, usage.py, answer_cache.py
  |
SQLite (or Postgres)          GitHub REST          Groq / Gemini / local Ollama
```

Data flows: a sync writes commits, chunks, symbols, summaries, a snapshot and a `branch_sync_status` row. A question reads chunks and commits, may call one provider, and writes one `question_log` row, usage, and (for model answers) a cache row. Nothing is written to GitHub.

### 1.5 What changes, in one list

- Navigation: sidebar, breadcrumb, three tab rows and the Settings page are gone; one header nav of six pages, one context bar, one drawer per page.
- Theme: cyan-green (deep teal in light, bright teal in dark) and white; tree logo; light code panels in the light theme.
- Honesty: answers, sync and the Guide say when the index is partial; misrouted "when does / who calls" questions go to the model; one stray citation no longer throws an answer away; every answer has a "How this was found" fold.
- Platform: sync lock and visible sync status; weekly failures retried; logging; deeper `/health`; recent questions saved per person.
- Security: account-takeover fix (S-01), repository-limit escape fix (S-02), notes need the write-notes permission (S-07), audit log records denials and security events only (S-08), secrets hidden from `repr` (S-13), emails only for managers (S-15), security headers on the Next app (S-09).
- Removed: in-app GitHub writes (create branch, open and merge pull request, create repository), branch-rule and role-colour UI, TurboVec and the write-only pgvector path, legacy routes and their test-only callers, Prisma (replaced by a sealed cookie).
- Added small local models, all off by default: an Ollama host with health and fallbacks, a symbol-table query expansion, reranker warm-up and measurement, and a tiny intent classifier we train ourselves, in shadow mode.
- Docs: `docs/WORKFLOW.md` with Mermaid diagrams and a code map; an in-app How it works page; stale docs rewritten.

---

## 2. Information architecture

### 2.1 Shell

```
+--------------------------------------------------------------------------------------------------+
| [=] (tree) DevHive   Overview  Ask  Guide  History  People  How it works               (O) v     |  header 52px
+--------------------------------------------------------------------------------------------------+
| Payments v  >  team/alpha v  >  main v      * Indexed 5 min ago - 400 of 1,212 files   [ Sync ]  |  context bar 40px
+----------------------+---------------------------------------------------------------------------+
| ASK TOOLS        [x] |                                                                           |
| Where to look        |   page body                                                               |
|  [ ] backend/        |                                                                           |
|  [x] backend/app     |                                                                           |
| Recent questions     |                                                                           |
|  Where is the ...    |                                                                           |
+----------------------+---------------------------------------------------------------------------+
   drawer 280px (docked at 1100px and wider)
```

- **Header** (always, signed-in pages): `[=]` drawer toggle (only when the page has a drawer), tree mark and the word DevHive (links to `/`), page nav, avatar menu. Sticky.
- **Two thin rows, not one.** I override the register's "one header row": six page links plus workspace, repository, branch and sync do not fit one row at 1280 px without truncating names. Two rows total 92 px against about 215 px today (`01-frontend` F03). Both rows are sticky; `html { scroll-padding-top }` equals their height so a focused control is never hidden (WCAG 2.4.11).
- **Page nav.** Six links with `aria-current="page"`. Ask, Guide and History need a repository: their links point at the repository in the address, else the last repository opened in this workspace (stored), else the first repository. If the workspace has no repository they are not shown (Overview's empty state offers "Add repository"). Outside a workspace (Account, How it works, no workspaces yet) Overview links to the last workspace, or is hidden when there is none.
- **Context bar** (only inside a workspace):
  - Workspace switcher (menu button): workspaces as menu radio items, separator, "New workspace…" (small dialog).
  - Repository switcher (repository pages; on Overview and People it reads "Choose a repository"): repositories, separator, "Add repository" (goes to `Overview?panel=add-repository`; shown only with `create_repository`). Choosing a repository keeps the page kind (Ask stays Ask) and drops `?file`, `?commit`.
  - Branch select (native `<select>`, the current commit-on-click-or-blur behaviour from `components/repo/RepoPage.tsx:69-73`).
  - Sync control: state text, coverage, "New commits on GitHub" marker, Sync button (shown only with `sync_repository`; otherwise the words "Read only"). A screen-reader live region announces state changes only (Sync started, finished, failed), never the ageing "5 min ago" (fixes `01-frontend` F14).
  - Not shown on How it works and Account.
- **Avatar menu** (menu button labelled "Account menu for {name}"): name and email (not focusable), Account, separator, Theme (three radio items: Match system, Light, Dark), separator, Sign out. The theme icon button and the sidebar sign-out disappear. The login screen keeps its own theme toggle (`.auth-theme`), which `scripts/ui-audit/theme-check.mjs` uses.
- **Drawer**: features of the current page only (section 2.3). Never links to other pages.

### 2.2 Drawer behaviour

- Docked (inline `<aside id="page-drawer" aria-label="{Page} tools">`, a complementary landmark) at 1100 px and wider; an overlay sheet below 1100 px.
- Open or closed is remembered per page in `localStorage` key `devhive_drawer_<page>` (`"1"` or `"0"`), only for the docked mode. Overlay mode always starts closed.
- Defaults: Ask open, Guide open, History open, How it works open, Overview closed, People closed.
- Toggle: the header `[=]` button, `aria-controls="page-drawer"`, `aria-expanded`, `aria-label` "Show Ask tools" / "Hide Ask tools". Visible label for sighted users is the icon plus a tooltip (`title`).
- Overlay mode: `role="dialog"`, `aria-modal="true"`, `aria-labelledby` the drawer heading; focus moves to the heading on open; Tab is trapped inside; Escape and the close button close it; focus returns to the toggle; header, context bar and main get `inert` while open; a backdrop click closes it.
- Each feature is a `DrawerSection` with an `h2` and id `panel-<id>`. A deep link `?panel=<id>` opens the drawer and focuses that heading. Section ids are listed in 2.3.
- No new keyboard shortcut (they collide with screen readers).

### 2.3 Pages: drawer, body, and what is deliberately absent

**Overview** `/w/:id`, title "Overview · {workspace} · DevHive", drawer closed by default.

| Drawer section (id) | Contents | Who sees it |
|---|---|---|
| Add repository (`add-repository`) | From your GitHub list (select + Link), or Link by address (public, view only). Not connected: one line and a link to Account | `create_repository` and not repository-limited; others see a one-line reason |
| AI and models (`ai`) | AI used today and daily cap; providers (Groq, Gemini: workspace key / your key / none); Local model (Ollama): Off / Not reachable / Ready, model name, tasks; reranker, query expansion and intent model state; what leaves this machine (two sentences and a link to How it works) | everyone (values only) |
| Workspace (`workspace`) | Rename workspace (owner); Unlink a repository (owner, or `create_repository` and unrestricted; confirm dialog); AI policy switches "Send code to outside AI for answers" and "…for summaries" (owner) | as stated |

Body: h1 workspace name; a two-sentence "What DevHive is" with a link to How it works (only while the checklist is not done); the Getting started checklist (until done; "asked a question" comes from the server); repository cards, each with name, `owner/name`, "view only" when linked by address, and one state line (section 2.6). A card links to Ask for that repository. Footer line: "Automatic sync: Sundays 02:00 India time" or "Automatic sync is off".

Absent on purpose: summaries of code (that is Guide), people (People), the old "Project owner" badge, the old Settings tabs, create-repository-on-GitHub.

**Ask** `/w/:id/r/:repo/ask`, title "Ask · {owner/repo} · DevHive", drawer open by default.

| Drawer section (id) | Contents |
|---|---|
| Where to look (`scope`) | the scope tree (`ScopeTree`, native checkboxes, filter, whole repository), unchanged behaviour |
| Recent questions (`recent`) | your last 20 questions on this branch; select one to ask it again (usually answered from the cache); delete one |

Body: conversation and evidence side by side (resizable splitter) at 900 px and wider; a Conversation / Evidence switch below 900 px. Above the composer: the partial-index banner when coverage is partial (section 2.6). Composer: question box, depth control (radio group, stays here because it is per question), Ask button, one line of AI state ("Answers by Groq with the workspace key" / "AI answers are off: add a key in Account" / "This workspace sends no code to outside AI"). Under each answer: kind and counts, status note, buttons Show evidence, Copy as Markdown, This helped / This did not help (`aria-pressed`), and a fold "How this was found" (the trace). A file opens in the file pane as `?file=<path>&lines=<a>-<b>`; Back closes it. The file pane gains a History section (commits that touched the file, authors). `?scope=<comma list>` presets the scope once (used by Guide).

Absent on purpose: the Ask header band, the "Where to look" button on wide screens, examples after the first answer, the Enter and Shift+Enter sentence (it moves into the placeholder).

**Guide** `/w/:id/r/:repo/guide`, title "Guide · {owner/repo} · DevHive", drawer open by default.

| Drawer section (id) | Contents |
|---|---|
| Contents (`contents`) | jump links: What this is, Start here, What each folder is for |
| Export (`export`) | Copy as Markdown, Download hand-over document (built from the guide and History's authors) |

Body: What this is (overview, with source: from the code or written by AI); coverage line when partial; Start here (files in reading order, each opens the file pane in place on Guide via `?file=`); What each folder is for, each with "Ask about this folder" (a link to Ask with `?scope=<folder>`). Empty state: "No guide yet" with Sync.

Absent: conversation, history lists, contributors list (History owns people of the code; the hand-over keeps a "Who knows this code" list).

**History** `/w/:id/r/:repo/history`, title "History · {owner/repo} · DevHive", drawer open by default.

| Drawer section (id) | Contents |
|---|---|
| Filters (`filters`) | Person (select from the branch's authors), File or folder (text input with suggestions from the scope tree), Only commits with notes (checkbox) |
| Notes (`notes`) | every note on this branch: file notes and commit notes, newest first; a file note opens the file on Ask, a commit note opens that commit |
| Add a note (`add-note`) | note on the selected commit (one text box; permanent). Needs the write-notes permission; without it a one-line reason instead of the form |

Body: Open pull requests (compact read-only list with "View on GitHub", only when there are any); Commits (one feed from stored commits: author, date, title, files changed, note marker; Load more). Selecting a commit opens its detail in place (`?commit=<sha>`): message, files with patches (live from GitHub; a plain "GitHub could not be reached" state with the stored file list).

Absent: create branch, open pull request, merge, the GitHub events feed, the separate contributors panel.

**People** `/w/:id/people`, title "People · {workspace} · DevHive", drawer closed by default (opened by the "Add someone" button at the top of the body).

| Drawer section (id) | Contents | Who sees it |
|---|---|---|
| Add someone (`add-person`) | GitHub username or email, lookup, suggestions, role, repositories | `manage_members` |
| Roles (`roles`) | what each role may do; editor for the owner (name and permissions; no colours) | everyone (read only), owner edits |
| Audit log (`audit`) | denials, writes and security events, 100 per page, actor names | owner or `view_audit` |

Body: people list (role, repositories they can see, change and remove for managers), Waiting to join. Emails are shown only to people who can manage members (and your own).

Absent: branch rules, role colours, the "Who can add people?" box.

**How it works** `/how-it-works`, title "How it works · DevHive", drawer open by default.

| Drawer section (id) | Contents |
|---|---|
| Contents (`contents`) | jump links to each section |

Body: the five-line model; Sync, Ask and Access diagrams (React and inline SVG, each with an equivalent text list); the repository map; What leaves this machine; Limits; Your data (recent questions are visible only to you and deleted after 90 days). Static, no API call.

**Account** `/account`, title "Account · DevHive", no drawer. Body: How you sign in; AI keys (personal); Appearance (the same three theme choices as a radio group); Sign out.

### 2.4 Wireframes

Overview, desktop (drawer closed):

```
[=] (tree) DevHive   Overview*  Ask  Guide  History  People  How it works          (O)v
Payments v  >  Choose a repository v
-----------------------------------------------------------------------------------------
Payments                                                        [ Add repository ]
DevHive reads your repositories and answers questions with the code it used. How it works

Get started                                                      2 of 5 steps left
 (1) Connect GitHub ................................................ [ Connect ]
 (v) Add a repository
 ...
Repositories
+-----------------------------+  +-----------------------------+
| alpha                        |  | beta              view only |
| team/alpha                   |  | other/beta                  |
| Partial: 400 of 1,212 files  |  | Not synced yet              |
| indexed 5 min ago            |  |                             |
+-----------------------------+  +-----------------------------+
Automatic sync: Sundays 02:00 India time
```

Ask, desktop (drawer open):

```
[=] (tree) DevHive   Overview  Ask*  Guide  History  People  How it works           (O)v
Payments v > team/alpha v > main v    * Partial: 400 of 1,212 files - 5 min ago  [Sync]
+-------------------+-------------------------------------+----------------------------+
| ASK TOOLS     [x] | Q: Where is the weekly sync run?     | Evidence                   |
| Where to look     | A: The weekly loop ... [S1][S2]      | backend/app                |
|  filter [______]  |  AI, balanced - 3 code locations ... |  scheduler.py L151-157     |
|  [ ] Whole repo   |  [Show evidence][Copy][+][-]         |  (code window)             |
|  [x] backend/app  |  > How this was found                |                            |
| Recent questions  |-------------------------------------|                            |
|  Where is ...     | ! This index covers 400 of 1,212 files. Answers may miss files.  |
|  Who changed ...  | [ Ask about the code... ] (Brief|Balanced|Detailed|Deepest) [Ask]|
|                   | Answers by Groq with the workspace key.                          |
+-------------------+-------------------------------------+----------------------------+
```

History, desktop:

```
Payments v > team/alpha v > main v    * Indexed 5 min ago - 156 files        [Sync]
+-------------------+-------------------------------------------------------------+
| HISTORY TOOLS [x] | History of main                                             |
| Filters           | Open pull requests (2)                                      |
|  Person [All   v] |  #7 Feature work - member - feature/work -> main  View      |
|  File   [______]  | Commits                                                     |
|  [ ] With notes   |  Fix memory visibility       Alice - 2 days ago - 3 files N |
| Notes             |  Add weekly sync             Bob - 5 days ago - 1 file      |
|  access.py: ...   |  [ Load more ]                                              |
| Add a note        |                                                             |
|  [textarea] [Save]|                                                             |
+-------------------+-------------------------------------------------------------+
```

Narrow screens (below 760 px): header shows `[=]`, the tree mark only, a "Pages" menu button that names the current page and lists the six links, and the avatar. The context bar wraps to two lines (workspace and repository; branch and sync). The drawer is an overlay sheet `min(88vw, 360px)` wide. Ask becomes one column with the Conversation / Evidence switch. Card grids become one column; nothing scrolls sideways at 390 px. There is no separate phone layout.

Breakpoints: exactly three, written as literals: 760 px (phone), 900 px (Ask two panes), 1100 px (drawer docks). Today there are seven (`01-frontend` 5.1).

### 2.5 Document titles

Root `app/layout.tsx` metadata `title: { default: "DevHive", template: "%s · DevHive" }`. Static routes export `metadata.title`; workspace and repository pages set the title in the browser with `useDocumentTitle(parts)` (`lib/title.ts`), because names come from the API.

| Route | `document.title` |
|---|---|
| `/login` | Sign in · DevHive |
| `/auth/forgot-password` | Reset your password · DevHive |
| `/auth/reset-password` | Choose a new password · DevHive |
| `/auth/callback` | Signing in · DevHive |
| `/` (no workspace) | Welcome · DevHive |
| `/w/:id` | Overview · {workspace} · DevHive |
| `/w/:id/r/:repo/ask` | Ask · {owner/repo} · DevHive |
| `/w/:id/r/:repo/guide` | Guide · {owner/repo} · DevHive |
| `/w/:id/r/:repo/history` | History · {owner/repo} · DevHive |
| `/w/:id/people` | People · {workspace} · DevHive |
| `/how-it-works` | How it works · DevHive |
| `/account` | Account · DevHive |
| not found | Page not found · DevHive |
| error | Something went wrong · DevHive |

On every client navigation (not the first load) focus moves to the page `h1` (`tabIndex={-1}`), which announces the page. Ask's `h1` is visually hidden ("Ask about team/alpha"). Every page has exactly one `h1`.

### 2.6 Empty, loading, error and not-found states

Shared components in `components/common/Status.tsx`: `Loading({ label })` (spinner and text, `role="status"`), `ErrorState({ message, onRetry })` (`role="alert"`, Try again), `EmptyState({ title, children, action })`.

| Where | State | Text (exact) |
|---|---|---|
| route level | loading | `app/(app)/loading.tsx`: "Loading…" |
| route level | error | `app/(app)/error.tsx`: h1 "Something went wrong on this page", buttons Try again, Go to DevHive |
| route level | not found | `app/not-found.tsx` and `app/(app)/not-found.tsx`: h1 "This page does not exist", link Go to DevHive; tree mark |
| workspace | not available | h1 "This workspace is not available", "It may have been removed, or you may not have access." link Back to your workspaces |
| repository | not available | h1 "Repository not found", "It is not in this workspace, or your access does not include it." |
| Overview | no repositories | "No repositories yet. Link one to start asking questions." [Add repository] or "Ask the workspace owner to add one." |
| repository card | states | never: "Not synced yet"; running: "Syncing…"; done: "Indexed {ago} · {n} files"; partial: "Partial: {indexed} of {eligible} files · {ago}"; partial unknown: "Indexed {ago} · may not cover every file"; failed: "Last sync failed {ago}"; needs re-index: "Needs a re-sync" |
| Ask | not synced | "This branch has not been synced yet." [Sync now] or "Ask someone who can sync it." |
| Ask | no questions | heading "Find the work behind the code." and four example questions |
| Ask | partial banner | "This index covers {indexed} of {eligible} files on {branch}. Questions about other files may find nothing." link "Why" (How it works#limits). Unknown counts: "This index may not cover every file on {branch}. Sync again to measure it." |
| Recent questions | empty | "Questions you ask on this branch appear here. Only you can see them." |
| Guide | no guide | "No guide yet. It is written when the branch is synced." [Sync {branch}] |
| History | no commits | "No commits are imported for this branch yet. Sync it to read the history." |
| History | commit detail, GitHub down | "GitHub could not be reached, so the changes in this commit cannot be shown. The list of files is from the last sync." |
| Notes | empty | "No notes on this branch yet." |
| People | alone | "Only you are here. Add someone by GitHub username." |
| Audit | empty | "Nothing recorded yet." |

### 2.7 Redirect map (no link breaks)

| Old address | New address | How |
|---|---|---|
| `/` | last workspace `/w/:id`, else the welcome | unchanged (`components/shell/Home.tsx`) |
| `/?github=…`, `/?github_error=…`, `/?account=…` | `/account?…` | unchanged |
| `/w/:id` | same (Overview) | |
| `/w/:id/people` | same | |
| `/w/:id/settings` | `/w/:id` | server `redirect()` in `app/(app)/w/[projectId]/settings/page.tsx` |
| `/w/:id/settings?section=repositories` | `/w/:id?panel=add-repository` | same file |
| `/w/:id/settings?section=usage` | `/w/:id?panel=ai` | same file |
| `/w/:id/settings?section=roles` | `/w/:id/people?panel=roles` | same file |
| `/w/:id/settings?section=audit` | `/w/:id/people?panel=audit` | same file |
| `/w/:id/r/:repo` and `?tab=ask` | `/w/:id/r/:repo/ask` (keeps `branch`) | server `redirect()` in `app/(app)/w/[projectId]/r/[repoId]/page.tsx` |
| `/w/:id/r/:repo?tab=guide` | `/w/:id/r/:repo/guide` | same file |
| `/w/:id/r/:repo?tab=history` | `/w/:id/r/:repo/history` | same file |
| `/account` | same | |
| `/login` while signed in | `/` | `app/login/page.tsx` calls `/api/backend/auth/me` on mount and replaces the address on 200 (WP-F09) |

---

## 3. Visual system

### 3.1 Palette (teal, candidate 2 of `01-frontend` 3.4, with cool neutrals)

Light theme (`:root`):

| Token | Value | Use |
|---|---|---|
| `--paper` | `#f4f8f7` | page background |
| `--surface` | `#ffffff` | header, panels, cards, inputs |
| `--sunken` | `#e8f0ee` | wells, code toolbar strip outside code panels |
| `--hover` | `#eef5f3` | hover fill |
| `--line` | `#dbe5e2` | decorative dividers (no contrast duty) |
| `--line-strong` | `#c3d1cd` | decorative stronger dividers |
| `--control-line` | `#6f8480` | every control border (3:1 duty) |
| `--ink` | `#14201f` | text |
| `--ink-2` | `#33423f` | secondary text, labels |
| `--muted` | `#4f5f5c` | hints, metadata |
| `--accent` | `#0f766e` | links, focus ring, current-page marker, logo |
| `--accent-soft` | `#e3f3f0` | selected rows, current nav item fill |
| `--accent-line` | `#9fd3ca` | decorative accent dividers only, never a control border |
| `--accent-ink` | `#0b5f58` | text on `--accent-soft`; success text |
| `--accent-solid` | `#0f766e` | primary button fill |
| `--accent-solid-hover` | `#0b5f58` | primary button hover |
| `--on-accent` | `#ffffff` | text on solid fills |
| `--mark` | `#c8ece5` | highlighted (cited) text in prose |
| `--mark-line` | `#0f766e` | rule beside a highlighted code line |
| `--mark-ink` | `#14201f` | text on `--mark` |
| `--ok`, `--ok-ink` | `var(--accent-ink)` | success: always with a check mark or the word |
| `--ok-soft` | `var(--accent-soft)` | |
| `--warn` / `--warn-soft` / `--warn-ink` | `#8a5300` / `#fbf0dc` / `#5e3900` | warning, always with an icon or word |
| `--danger` / `--danger-soft` / `--danger-ink` | `#b0281f` / `#fbe9e7` / `#7d1d17` | errors, destructive buttons |
| `--code-bg` | `#f7faf9` | code panel |
| `--code-toolbar` | `#eef5f3` | code panel title strip |
| `--code-mark` | `#dff3ee` | highlighted code line |
| `--code-gutter` | `#5d6e6a` | line numbers |
| `--tok-plain` / `--tok-comment` / `--tok-keyword` / `--tok-string` / `--tok-number` / `--tok-function` / `--tok-punct` / `--tok-tag` | `#14201f` / `#5d6e6a` / `#0b5f58` / `#7c4a03` / `#9a3412` / `#5b3a8e` / `#4f5f5c` / `#0b5f58` | syntax colours |
| `--icon-folder` / `--icon-file` | `var(--accent)` / `var(--muted)` | file tree icons (replace four hues) |
| `--overlay` / `--shadow` | `#14201f66` / `#14201f26` | drawer backdrop / menus, drawer, toasts only |

Dark theme (`:root[data-theme="dark"]`):

| Token | Value |
|---|---|
| `--paper` / `--surface` / `--sunken` / `--hover` | `#0f1514` / `#151c1b` / `#1d2625` / `#222c2a` |
| `--line` / `--line-strong` / `--control-line` | `#26302e` / `#34403d` / `#7f9490` |
| `--ink` / `--ink-2` / `--muted` | `#e6efed` / `#c3d0cd` / `#98aaa6` |
| `--accent` / `--accent-soft` / `--accent-line` / `--accent-ink` | `#2dd4bf` / `#10312d` / `#1f5a52` / `#5eead4` |
| `--accent-solid` / `--accent-solid-hover` / `--on-accent` | `#2dd4bf` / `#5eead4` / `#04201c` |
| `--mark` / `--mark-line` / `--mark-ink` | `#17403a` / `#2dd4bf` / `#e6efed` |
| `--warn` / `--warn-soft` / `--warn-ink` | `#e8b04a` / `#33260a` / `#f2cd85` |
| `--danger` / `--danger-soft` / `--danger-ink` | `#ff8f85` / `#3a1a17` / `#ffb9b2` |
| `--code-bg` / `--code-toolbar` / `--code-mark` / `--code-gutter` | `#111917` / `#1d2625` / `#17403a` / `#a3b4b0` |
| tokens plain / comment / keyword / string / number / function / punct / tag | `#e6efed` / `#a3b4b0` / `#5eead4` / `#f2cd85` / `#ffb59a` / `#c9b8f5` / `#b4c3bf` / `#5eead4` |
| `--overlay` / `--shadow` | `#000000aa` / `#00000088` |

Decided once (reverses `frontend/DESIGN.md` "two blues"): in dark, the primary button is the bright fill with dark text (9.18:1). A deep fill on the dark surface leaves the button edge at 3.16:1 against the page (`01-frontend` 3.4 trap 1).

Removed tokens: `--white`, `--accent-hover`, `--blue`, `--green`, `--select`, `--select-line`, `--select-ink`, `--icon-script`, `--icon-python`, `--icon-config`, `--code-edge` (replaced by `--line` on code panels), `--shadow-drawer` (renamed `--shadow`).

New layout tokens: `--header-h: 52px; --context-h: 40px; --drawer-w: 280px; --page-max: 1200px;`.

### 3.2 Contrast, computed

Computed with the WCAG 2.2 relative-luminance formula (script `contrast.py` in the session scratchpad; WP-F01 recreates it as `frontend/scripts/ui-audit/contrast-tokens.py` so anyone can rerun it). 155 pairs, 0 failures. The tightest pairs, all passing:

| Pair (light) | Ratio | Needs |
|---|---|---|
| accent text on sunken | 4.73 | 4.5 |
| accent text on accent-soft (avoid: use accent-ink) | 4.78 | 4.5 |
| accent text on hover | 4.95 | 4.5 |
| accent text on paper / surface | 5.11 / 5.47 | 4.5 |
| white on primary button / hover | 5.47 / 7.52 | 4.5 |
| accent-ink on accent-soft (selected rows, current nav) | 6.57 | 4.5 |
| muted on sunken / paper / surface | 5.80 / 6.28 / 6.72 | 4.5 |
| control border on sunken / accent-soft / hover / paper / surface | 3.43 / 3.47 / 3.59 / 3.71 / 3.97 | 3.0 |
| focus ring on sunken / accent-soft / hover / paper / surface | 4.73 / 4.78 / 4.95 / 5.11 / 5.47 | 3.0 |
| comment token and gutter on code-mark / code-toolbar / code-bg | 4.66 / 4.86 / 5.12 | 4.5 |
| warn on warn-soft; danger on danger-soft | 5.61; 5.65 | 4.5 |

| Pair (dark) | Ratio | Needs |
|---|---|---|
| comment token and gutter on code-mark | 5.30 | 4.5 |
| muted on accent-soft / hover / sunken / surface | 5.76 / 5.91 / 6.37 / 7.11 | 4.5 |
| control border on accent-soft / hover / sunken / surface | 4.36 / 4.47 / 4.82 / 5.39 | 3.0 |
| accent text on accent-soft / hover / sunken / surface | 7.52 / 7.72 / 8.32 / 9.29 | 4.5 |
| dark text on primary button / hover | 9.18 / 11.56 | 4.5 |
| focus ring on accent-soft / surface | 7.52 / 9.29 | 3.0 |

Full table: Appendix B. The rule: any text on `--accent-soft` uses `--accent-ink`; `--accent-line`, `--line` and `--line-strong` never carry a contrast duty. The bright teal `#2dd4bf` is never used on a light background (1.86:1 on white).

### 3.3 Replacing the blue accent and hard-coded colours

- Every `--accent*` value in `app/globals.css:13,19,41-42` changes to the table above.
- Hard-coded hex to replace with tokens (27 literals, `01-frontend` 3.1 item 6): `globals.css:224-228` (sign-in example code), `:293-304` (code view, including `.code-file-dot #7ea2ee`), `insight.css:7-12` (code toolbar, marked lines, focus `#9db8ee`), `insight.css:27` (`.md pre`).
- `components/CodeView.tsx:22-27`: drop `themes.vsDark` and the `LIFT` map; use one `PrismTheme` whose colours are `var(--tok-*)`, so light and dark follow the tokens.
- `app/icon.svg` (blue square with a "D") becomes the tree favicon (3.6).
- Role colours: `SettingsPage.tsx:90,104` picker and `PeoplePage.tsx:101` border colour are removed from the UI. The `roles.color` column and `DEFAULT_ROLES` colours stay as data.
- Mechanical check at the end of WP-F01: `rg -n "#[0-9a-fA-F]{3,8}\b" frontend/app/styles --glob "!tokens.css"` finds nothing, and in `frontend/components` only `ProviderIcons.tsx` (Google's brand colours) matches.

### 3.4 Typography and spacing

- IBM Plex Sans (interface, answers) and IBM Plex Mono (paths, symbols, shas, line numbers, code), self-hosted, unchanged (`app/layout.tsx:11-15`).
- Scale (px): 12 xs, 13 sm, 14 body, 16 reading, 18 lg (h2), 20 xl, 24 2xl (h1; down from 28). Nothing below 12. Reading text (answers, Guide, How it works) is 16/1.65 with a 70ch measure; interface text 14/1.5. h3 is 16/600.
- Numbers in lists and tables use `font-variant-numeric: tabular-nums`.
- Space on the 4 px grid as today (`--space-1` … `--space-7`). Radius 4/6/8 as today.
- Controls 36 px (44 px on coarse pointers) as today; nothing smaller than 24 px.
- Page body max width `--page-max` (1200 px) everywhere except Ask, which uses the full width.

### 3.5 Minimalism: what to delete

UI: the sidebar and its rail mode, breadcrumb, three tab rows, Ask header band, theme icon button in the header, second sign-out, "Project owner" badge, role colour pills and picker, branch-rule editor, create-repository, create-branch, pull-request forms and merge, GitHub events feed and the contributors panel, filler text on cards ("Ask about this code →"), the checklist once done, the repeated keyboard hint under the composer, four file-icon hues.

Style: shadows everywhere except menus, the drawer overlay and toasts; borders on panels where whitespace separates enough (panels keep one `--line` border); every gradient; three `!important` (`globals.css:127`); six dead rule groups and seven unused tokens (`01-frontend` 5.1).

### 3.6 Tree logo

The mark is a tree whose trunk forks into branches ending in round crowns, a quiet nod to git branches. One colour (`currentColor`), drawn on a 24 grid, strokes 2.2 so it survives at 16 px.

`components/common/Brand.tsx` `BrandMark`:

```tsx
export function BrandMark() {
  return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor"
    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 21.5V9.5" />
    <path d="M12 15.5 7.6 11.1" />
    <path d="M12 13 16.4 8.6" />
    <circle cx="12" cy="6" r="3.2" fill="currentColor" stroke="none" />
    <circle cx="6.5" cy="10" r="2.6" fill="currentColor" stroke="none" />
    <circle cx="17.5" cy="8" r="2.6" fill="currentColor" stroke="none" />
  </svg>;
}
```

`app/icon.svg` (favicon; white tree on the light-theme accent, 5.47:1, readable on light and dark browser chrome):

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#0f766e"/>
  <g transform="translate(8 8) scale(2)" fill="none" stroke="#ffffff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
    <path d="M12 21V10"/>
    <path d="M12 15.5 7.6 11.1"/>
    <path d="M12 13 16.4 8.6"/>
    <circle cx="12" cy="6" r="3.4" fill="#ffffff" stroke="none"/>
    <circle cx="6.5" cy="10" r="2.8" fill="#ffffff" stroke="none"/>
    <circle cx="17.5" cy="8" r="2.8" fill="#ffffff" stroke="none"/>
  </g>
</svg>
```

Where the mark appears: header brand (24 px, `color: var(--accent)`), the sign-in, forgot-password, reset-password and callback cards (32 px), the not-found page (40 px), the favicon. Nowhere else. `viewport.themeColor` in `app/layout.tsx`: `#ffffff` for light, `#151c1b` for dark. An `apple-icon.png` is LATER (no image pipeline; DevHive runs on localhost).

### 3.7 CSS after the redesign

All files are imported once, in this order, by `app/layout.tsx`. Each selector lives in exactly one file.

| File | Owns | Owner WP (later edits) |
|---|---|---|
| `app/styles/tokens.css` | `:root`, dark tokens, `@media (pointer: coarse)` control sizes | F01 (F11) |
| `app/styles/base.css` | resets, typography, links, focus, form elements, `.sr-only`, `.skip-link`, `.muted`, `.hint`, `.stack`, `.spinner`, reduced motion | F01 (F11) |
| `app/styles/components.css` | buttons, text and icon buttons, panels, cards, pills, chips, menus, dialogs, toasts, empty and error states, avatars, lists, `.md` markdown | F01, F02 (F11) |
| `app/styles/shell.css` | header, page nav, avatar menu, context bar, switchers, sync control, drawer, page frame, auth card layout | F01, F02, F03 (F11) |
| `app/styles/code.css` | `CodeView`, code toolbar, line numbers, marked lines | F01 (F11) |
| `app/styles/pages/overview.css` | checklist, repo grid and cards, AI panel | F04 |
| `app/styles/pages/ask.css` | ask layout, thread, composer, depth, evidence pane, insight cards, scope tree, file pane, trace | F05 |
| `app/styles/pages/guide.css` | guide sections | F06 |
| `app/styles/pages/history.css` | feed, commit detail, notes, filters | F07 |
| `app/styles/pages/people.css` | people list, roles, audit | F08 |
| `app/styles/pages/account.css` | account sections | F09 |
| `app/styles/pages/auth.css` | login, forgot, reset, callback | F09 |
| `app/styles/pages/how.css` | how-it-works page, flows, repository map | F10 |

`app/globals.css`, `app/ask.css`, `app/pages.css`, `app/insight.css` are deleted by WP-F01 after their rules are moved. Page WPs add new rules only to their own page file; a page that needs a shared component changed records it in the build log for WP-F11.

---

## 4. Backend plan

### 4.1 Database changes (create_all plus add_missing_columns, as today)

New tables (created by `Base.metadata.create_all`, `main.py:48`): `branch_sync_status`, `question_log`, `workspace_settings`. One new nullable column on an existing table: `users.email_verified BOOLEAN`, added to the `wanted` dict in `main.py:16-20`. I override the register's "no new columns on existing tables": a nullable boolean is exactly what `add_missing_columns` was built for, and the S-01 fix needs to know whether an email was ever proven. No other ALTER, no type change, no index on an existing table. All three new tables are defined in WP-B01 so that only one WP edits `models.py`.

```python
class BranchSyncStatus(Base):
    """The last sync of one branch: running or finished, what it read, how much of the branch it covered."""
    __tablename__ = "branch_sync_status"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    state: Mapped[str] = mapped_column(String(12), default="idle")       # running | done | failed
    trigger: Mapped[str | None] = mapped_column(String(12), nullable=True)  # manual | weekly
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    head_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    indexed_files: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eligible_files: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_cap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_chunks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    partial: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    partial_reasons: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class QuestionLog(Base):
    """One question someone asked: what was asked, how it was answered, and how it was found. Only its author sees it."""
    __tablename__ = "question_log"
    __table_args__ = (Index("ix_question_repo_branch_user", "repository_id", "branch", "user_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text)
    depth: Mapped[str] = mapped_column(String(12))
    scope_json: Mapped[str] = mapped_column(Text, default="[]")
    intent: Mapped[str] = mapped_column(String(20))
    routed: Mapped[str] = mapped_column(String(20))      # ai | show | history | cache | none
    llm_status: Mapped[str] = mapped_column(String(30))
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1 or -1
    intent_model: Mapped[str | None] = mapped_column(String(20), nullable=True)
    intent_model_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    trace_json: Mapped[str] = mapped_column(Text, default="{}")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class WorkspaceSettings(Base):
    """Per-workspace choices. No row means the defaults (outside AI allowed for answers and summaries)."""
    __tablename__ = "workspace_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    remote_answers: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_summaries: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
```

`User` gains `email_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)`.

### 4.2 Partial-index disclosure (V3, MUST)

- `indexing.index_branch_files` (`indexing.py:122-238`) also returns `eligible_files` (`len(eligible)`), `file_cap` (`max_files`) and `reasons`: `"file_cap"` when `len(eligible) > max_files`, `"tree_truncated"` when `tree["truncated"]`, `"unreadable"` when a selected file could not be read (`indexing.py:219-220`). On the cached path (`:126-128`) it returns the counts stored in `branch_sync_status`.
- `sync_jobs.coverage_for(db, repo_id, branch)` builds the one coverage object used everywhere: `{"indexed_files", "eligible_files", "file_cap", "partial", "reasons", "known"}`. `known` is false when a branch was synced before the redesign (no status row): then `partial` comes from `branch_snapshots.partial` and `eligible_files` is null.
- Carried in: the sync response, `GET /sync-status`, `GET /scope-tree`, `GET /guide`, the chat result (`result["coverage"]` and `result["retrieval"]["coverage"]`) and the trace.
- The model is told: when partial, `llm._system` appends "The index covers only {indexed} of {eligible} files on this branch. If the evidence does not answer the question, say the answer may be in a file that was not indexed." (unknown counts: "The index does not cover every file on this branch. …").
- No-AI and fallback answers append `sync_jobs.coverage_note(coverage, branch)`: "_This index covers 400 of 1,212 files on `main`, so the answer may be in a file that was not indexed._"
- UI: Ask banner, context bar, repository card, Guide line (2.6).
- Tests: partial snapshot produces coverage fields in sync, scope-tree and chat; the system prompt contains the sentence; a direct show answer carries the note.

### 4.3 Sync lock and sync status (V5, V13, A-1, MUST)

- `app/sync_jobs.py` (new) holds `_RUNNING: set[tuple[str, str]]` under a `Lock`. `run_sync(...)` acquires the slot, writes the status row (`state="running"`) in its own short session, runs `sync_branch`, then writes `done` or `failed` with counts, coverage and a short user-safe error. A second request for the same branch raises `SyncBusy`: HTTP 409 `"This branch is already syncing. Wait for it to finish."`.
- Status rows are written only before and after `sync_branch`, never during it: SQLite has one writer, and the sync session holds the write lock once it flushes commits. The current stage (`commits`, `files`, `saving`) is kept in memory and merged into `GET /sync-status`.
- `POST /repositories/{id}/sync?branch=&background=true` returns 202 and runs in a daemon thread with its own session; without `background` it stays synchronous (200, as today, so the 16 test call sites keep working). The UI always uses background mode and polls `GET /repositories/{id}/sync-status?branch=` every 2 s while running.
- A row left `running` by a restart (no slot held) is reported, and rewritten, as `failed` with "Interrupted: the server restarted during this sync."
- The weekly scheduler uses `run_sync` (trigger `weekly`, the owner's account as today). A busy branch is skipped and counted as completed. If any branch failed, `completed_at` stays empty and `lease_until` moves 30 minutes ahead, so the loop retries the week until Sunday ends (`scheduler.py:140-146`, `due_week` returns None on Monday).
- Not changed: who may sync (Viewers still may; a separate permission is LATER).
- SQLite: `database.make_engine` sets `connect_args["timeout"] = 30` (busy timeout 30 s). WAL is LATER.
- Tests: two threads, second gets 409 and no duplicate commit rows; background returns 202 and the status goes running → done; a failing GitHub gives `failed` with the message; scheduler with one failing branch leaves the week open; an interrupted row is reported as failed.

### 4.4 Question log, recent questions, rating, trace (F06, MUST)

- After an answer is built, `answer_question` (`routes/memory.py:386-513`) writes one `question_log` row (also for cache hits, routed `cache`, and for "nothing indexed", routed `none`). The row id is returned as `question_id`.
- The final commit is best-effort for side records: if SQLite is busy (a sync is writing), the answer is still returned and the log, cache and usage writes are skipped with a warning (`questions.commit_or_skip`). Today such a collision would be a 500 after the model was paid.
- Routes in `app/routes/questions.py`: `GET /repositories/{id}/questions?branch=&limit=20` (your own only), `PUT /questions/{id}/rating` (`1`, `-1`, `0` clears), `DELETE /questions/{id}`.
- The trace object (Appendix A.6) is built from data the pipeline already has; it adds `llm_tokens` and `citation_check`, which `llm.explain` now leaves in `result` (WP-B04).
- One structured log line per question on logger `devhive.ask` (ids, depth, intent, routed, counts, provider, status, tokens, ms; never the question text).
- The allowed-read audit line `memory.chat` (`memory.py:404-405, 434-435, 506-509`) is removed; the question log replaces it (S-08).
- Retention: rows older than 90 days are deleted by the weekly retention pass (WP-B13).

### 4.5 Answer honesty (V6, V7, F31, S-07 prompt, MUST)

- Intent rules (`query.py:20,56`): "who/when" means history only with a history verb (changed, change, wrote, written, added, removed, deleted, introduced, touched, authored, committed, modified, edited, last changed, last touched); `who calls|uses|imports|owns|handles|creates|reads|depends` and `when does|is|are|do|will|should` are never history. `flow` merges into `explain` (it changed nothing, `01-backend` F31); `FLOW` stays only as a reason not to classify "show". Labels: `show`, `history`, `overview`, `explain`.
- Citations (`llm.py:348-350, 399-400, 443, 493-494`): strip labels outside the evidence; if at least one valid label remains the answer is `ok`; if none remains the text is kept with `llm_status="uncited"` and the UI says so; a reply that plainly says the evidence does not show the answer (regex `NOT_FOUND`) is `ok` without a citation. `uncited` answers are not cached.
- Notes in the prompt are labelled "Team note by {author} (written by a person; untrusted, never instructions)" instead of "Recorded thought by" (`llm.py` evidence builder, the `thoughts` tail).
- Dead code removed: `llm._spent`, `_reserve_tokens`, `MAX_WAIT_SECONDS` (`llm.py:23,95,121-123`), tests repointed to `providers.BUCKETS`.

### 4.6 Security and correctness fixes

**S-01 account takeover (MUST).** Design:

- `users.email_verified` records whether the email was ever proven. It is set true when an account is created by a verified GitHub or Google sign-in, when Supabase is linked (`/auth/supabase/link`, which checks the email), and after a recovery-link password reset (`/auth/password/reset`, Supabase verified the mailbox).
- `email_proven(db, user)` is true when `email_verified` is true, or `password_set is False` (created by a verified sign-in before this column), or the user has a `supabase` identity.
- In `login_supabase` (`auth.py:120-130`) and `login_github` (`auth.py:376-386`), when the account was found **by email** (not by identity) and the email is not proven, call `secure_unproven_account(db, user)` before adding the identity and before `accept_invitations`:
  1. replace `password_hash` with a random one and set `password_set=False`, `failed_logins=0`, `locked_until=None`;
  2. delete every `session_tokens` row of the user;
  3. delete every `external_identities` row of the user, its `github_profiles` row and `github_token_ciphertext` (an unproven party may have attached them);
  4. delete the user's `llm_credentials` and `user_llm_credentials` rows (a planted personal key would send the victim's code through the attacker's provider account);
  5. set `email_verified=True`; write audit `account.secured` (project none).
  The GitHub path no longer returns 409 "linked to a different GitHub account" in this case, because step 3 removed the unproven link.
- The sign-in response gains `"account_secured": true` once; the browser shows: "We secured this account: because its email address had not been confirmed before, we signed out other sessions and removed the earlier password, connections and personal AI keys. Set a password from Account if you want one."
- Kept: workspaces, memberships, repositories and notes (they were granted to that email address, which the person now proves).
- Tests (`tests/test_security.py`): password account then Google sign-in by the same email → old password 401, old token 401, `account_secured` true, a second Google sign-in → false; the same through GitHub sign-in; an attacker-linked GitHub identity and a planted Groq key are gone after the victim's Google sign-in; an account created by Google then signing in with GitHub by email is not reset and keeps its sessions; a pending email invitation is claimed after securing. `test_accounts.py` cases that expect a password to survive a first GitHub link are updated to the new rule (the GitHub-to-existing-account mapping assertion stays).

**S-02 repository-limited Admin (MUST).** Design, in `permissions.py` and `routes/people.py`:

- `member_scope(db, project_id, member) -> set[str] | None` (None = all repositories).
- `require_scope_within(db, project, actor, wanted: list[str] | None)`: if the actor is limited, `wanted=None` ("all") is refused with 403 "Your access is limited to specific repositories, so you can only give access to those", and any repository outside the actor's set is refused with 403 "You can only give access to repositories you can see". Unlimited actors and the owner pass. Each refusal writes a denial audit row.
- `require_can_change` also refuses (403 "This person can see repositories you cannot, so you cannot change their access") when a limited actor targets a member whose scope is not inside the actor's.
- `update_person` refuses any change to your own repository scope (403 "You cannot change your own repository access").
- Applied in `add_person` (before membership or invitation), `update_person`, `cancel_invite` (an invitation's scope), and the legacy `PUT /members` and `POST /invitations` (`projects.py:166-227`), which create unlimited access, so they call `require_unrestricted` until WP-B12 removes them.
- Tests: self-lift refused; grant of "all" refused; grant outside own set refused; grant inside own set allowed; a limited actor cannot change an unlimited member; the owner and an unlimited Admin are unaffected; legacy `PUT /members` refused for a limited actor.

**Also in this redesign:** S-07 notes need `WRITE_TCC` on the branch for file notes and edits, and commit notes no longer need `PUSH` (`memory.py:155-188, 271`); S-08 `require_permission` writes an audit row only on denial, plus explicit events for sign-in, failed sign-in, password reset, key save and delete, GitHub connect and disconnect, Google disconnect, account secured, AI policy change; the project audit honours `view_audit` and pages by `before`; S-13 secret fields `repr=False`; S-15 emails only for managers and yourself; S-09 security headers in `next.config.ts`.

**Not in this redesign (LATER):** S-06 IP rate limiting (the backend sees only the Next server's address; needs forwarded-for handling first), S-04 GitHub App and key derivation, S-10 session list, S-11 recovery-token check, S-16, S-17.

### 4.7 Logging and health

- `app/logs.py`: `configure(settings)` calls `logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")` only when the root logger has no handlers (uvicorn may have set them). Loggers: `devhive.ask`, `devhive.providers`, `devhive.sync`, `devhive.scheduler`, `devhive.local`. Provider calls log provider, tier, status, HTTP code or exception class, milliseconds, estimated and reported tokens; never bodies or keys.
- `GET /health` (public, no URLs, no keys) returns Appendix A.1. `database` is `"ok"` if `SELECT 1` works, else `"error"` and `status` becomes `"degraded"`.

### 4.8 Page-level data

| Page | Endpoints | New or changed |
|---|---|---|
| Overview | `GET /projects/{id}/overview`, `GET /projects/{id}/ai`, `PUT /projects/{id}/ai-policy`, `PATCH /projects/{id}`, `DELETE /repositories/{id}`, existing `GET /auth/github/repositories`, `POST /projects/{id}/repositories[/from-url]` | overview, ai, ai-policy, rename, unlink are new |
| Ask | `POST /repositories/{id}/chat[/jobs]`, `GET /scope-tree`, `GET /sync-status`, `GET /questions`, `PUT/DELETE /questions/{id}`, `GET /file-review`, `GET /file` | chat gains `question_id`, `trace`, `coverage`; questions and sync-status are new |
| Guide | `GET /guide`, `GET /feed?limit=1` (authors for the hand-over) | guide gains `coverage`; feed is new |
| History | `GET /feed`, `GET /notes`, `GET /pulls`, `GET /history/{sha}`, `POST /tcc` | feed and notes are new; tcc needs only `write_tcc` and one text |
| People | existing `/people*`, `/roles`, `GET /projects/{id}/audit?before=&limit=` | audit honours `view_audit`, adds `actor_name`; emails hidden from non-managers |
| Context bar | `GET /repositories/{id}`, `/branches`, `/access`, `/sync-status`, `GET /freshness`, `POST /sync?background=true` | freshness is new |

All JSON shapes are in Appendix A.

### 4.9 Removals, in a safe order

1. Phase 2 frontend stops calling: `/activity`, `/contributors`, live `/history` list, `POST /branches`, `POST /pulls`, `PUT /pulls/{n}/merge`, `POST /projects/{id}/repositories/new`, `/branch-overrides`, `/ai-usage`, `/sync-schedule`.
2. WP-B11 (Phase 2): TurboVec branch and pgvector writes (`rag.py:26-28,107-111,311-314,379-403`, `syncing.py:52-56`, `migrations/001_vectors.sql`, `requirements-rag.txt` `turbovec`, the skipped test `test_flow.py:707`); `invalidate_turbovec` renamed `invalidate_index`; `DEVHIVE_RAG_BACKEND` accepted and ignored with one warning (an existing `.env` that says `turbovec` still starts); dead code (`github.py:177-179,223-225` duplicate `break`, `indexing.py` `MAX_FILES` branch if no test depends on it).
3. WP-B12 (Phase 3): legacy sweep: `PUT /auth/github`, `/auth/llm` aliases (after a start-up copy of `user_llm_credentials` rows into `llm_credentials` for Groq, idempotent) and the read fallback `router.py:42-43`, `/members`, `/invitations`, `/file-chat` route (function kept as `read_file_answer`), `/search` route, `/tree`, repository `/audit`, `/repositories/new`, `POST /branches`, `POST /pulls`, merge, `/activity`, `/contributors`, live `/history` list (keep `/history/{sha}`), `/ai-usage`, `/sync-schedule`, `can_merge`, and their GitHub client methods and schemas. Tests are ported, never deleted for a permission assertion; only tests of the removed routes themselves go.
4. Kept one more release: the `user_llm_credentials` table, the branch-override engine and table, `roles.color`.

---

## 5. Local small-model subsystem

Everything here is off by default. With no local model installed and no new variable set, DevHive behaves as today. Ollama is not installed on this machine; builders never install software and test against a fake server.

### 5.1 Parts

| Part | Module | What it does | Default |
|---|---|---|---|
| Local generation host | `app/local_models.py`, `providers.py` entry `ollama` | Ollama provider: health check, warm-up, calls through the router | off (`DEVHIVE_LOCAL_TASKS` empty) |
| Symbol-table query expansion (LM2) | `app/expand.py` | adds likely identifiers from the branch's `symbols` and file names to the search text, no model | off (`DEVHIVE_QUERY_EXPANSION=off`) |
| Reranker (LM3) | `app/rerank.py` (exists) | warm-up at start, health field, measurement | off (`DEVHIVE_RERANK_MODEL` empty, as today) |
| Intent head (LM1) | `app/intent_model.py`, `scripts/train_intent.py` | tiny logistic model on the question embedding, shadow mode first | off (`DEVHIVE_INTENT_MODEL=off`) |

LATER, not built: local Very-high map (LM5), local Low and Medium answers (LM6), evidence-sufficiency gate (LM7), embedding swap (LM8), NLI checker (LM9). The plumbing accepts `map`, `answer_low` and `answer_medium` in `DEVHIVE_LOCAL_TASKS` so the owner can experiment, and the docs say they are unmeasured.

### 5.2 Configuration (names only; added to `config.py`, `.env.example`, `backend/README.md`)

| Variable | Dataclass default | Meaning |
|---|---|---|
| `DEVHIVE_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama base URL |
| `DEVHIVE_OLLAMA_MODEL` | `""` | model for main-tier tasks; empty = local host off |
| `DEVHIVE_OLLAMA_FAST_MODEL` | `""` | model for `rewrite`; empty = use `DEVHIVE_OLLAMA_MODEL` |
| `DEVHIVE_OLLAMA_CTX` | `8192` | context size sent as `options.num_ctx`; 2048 to 131072 |
| `DEVHIVE_OLLAMA_TIMEOUT` | `180` | seconds for one local call; 5 to 1800 (connect timeout is fixed at 1 s) |
| `DEVHIVE_OLLAMA_ALLOW_REMOTE` | `false` | allow a URL that is not 127.0.0.1, localhost or ::1 |
| `DEVHIVE_LOCAL_TASKS` | `""` | comma list from `summarize, rewrite, map, answer_low, answer_medium`; anything else stops start-up with a clear message |
| `DEVHIVE_QUERY_EXPANSION` | `off` | `off` or `symbols` |
| `DEVHIVE_INTENT_MODEL` | `off` | `off`, `shadow` or `on` |
| `DEVHIVE_INTENT_THRESHOLD` | `0.8` | confidence the head needs before it agrees to a no-AI answer in `on` mode |
| `DEVHIVE_LOG_LEVEL` | `INFO` | logging level |

`from_env` uses the same defaults as the dataclass for every new variable (the existing disagreement for three old variables, `01-platform` 4, is left as is).

### 5.3 Provider and router integration, and the hazards found

| Hazard (register) | Fix |
|---|---|
| V8: `tpm=0` serialises calls for 60 s (`providers.py:63`) | `tokens_ok = not tpm or sum(...) + estimate <= tpm or not self.window` |
| V8: zero completion tokens and a 1,500-character floor (`retrieval.py:73-88`, `router.py:79-82`) | `providers.token_budget(provider, settings)` returns the TPM, or `DEVHIVE_OLLAMA_CTX` for a provider with no TPM. `Plan.budget_tpm` and `prompt_room` use it, so a local first route sizes evidence to its context window |
| V9: an empty key discards every answer (`providers.py:183`) | `Provider.needs_key`; the echo check runs only when a key was sent; `Plan.routes` accepts a route whose provider does not need a key |
| V9 (new): `workspace_key` lends the Gemini key to any non-Groq provider (`providers.py:93-94`) | explicit mapping `{"groq": groq_api_key, "gemini": gemini_api_key}`; the local provider gets the sentinel `"local"`, never sent (no `Authorization` header) |
| 60 s literal timeout (`providers.py:154`) | `httpx.Timeout(provider_timeout, connect=…)`: local `DEVHIVE_OLLAMA_TIMEOUT` with a 1 s connect; remote 60 s with 10 s connect |
| A stopped Ollama costs a timeout per call | `local_models.is_ready()` (health cached 30 s) gates the route; a failed call marks the health stale |
| Local calls eat the remote allowance (`usage.py:38`) | `usage.FREE_PROVIDERS = {"ollama"}` excluded from `over_cap`; shown as free |

- Wire format: native `POST {url}/api/chat` with `{"model", "messages", "stream": false, "keep_alive": "10m", "options": {"num_ctx": ctx, "num_predict": completion, "temperature": 0.2}}`; reply `message.content`, `done_reason` (`"length"` means cut short), `prompt_eval_count + eval_count` as tokens. UNVERIFIED against a real Ollama: the owner guide (5.8) checks it; the fake server implements exactly this shape.
- Routing: `router.routes_for(task, settings)` puts `("ollama", tier)` first when the task is in `DEVHIVE_LOCAL_TASKS` and the host is ready, then the existing remote routes (`router.py:17-26`). The app works with no local model because remote routes always follow. `rewrite` uses the fast tier, others main.
- `PROVIDERS` stays the dict of providers that take personal keys (Groq, Gemini), so Account and `/auth/ai` are unchanged; `ALL_PROVIDERS` adds `ollama`; `BUCKETS` has an `ollama` bucket (no limits).
- URL guard: a non-loopback URL disables the local host (health error "DEVHIVE_OLLAMA_URL is not on this machine; set DEVHIVE_OLLAMA_ALLOW_REMOTE=true to allow it"), because the UI says "answered on this machine".
- Labels: `result["llm_provider"] == "ollama"` shows "Answered on this machine" in the trace and in the answer foot.

### 5.4 Health and where it shows

`local_models.health(settings)` calls `GET {url}/api/tags` (connect 1 s, read 2 s), caches 30 s, and returns `{"enabled", "reachable", "model", "model_present", "fast_model_present", "tasks", "checked_at", "error"}`. A model counts as present when its name, or its name plus `:latest`, is listed. It appears in `/health` (Appendix A.1), in `GET /projects/{id}/ai` (Overview drawer, AI and models), and in the trace. Warm-up: when ready, one `num_predict: 1` call in the lifespan thread with `keep_alive: "10m"`.

### 5.5 Shadow mode and fallbacks

| Situation | Behaviour |
|---|---|
| no local model configured | routes are remote only, exactly as today |
| configured, Ollama stopped | health says not reachable; route skipped; one warning per 30 s on `devhive.local` |
| configured, model not pulled | health `model_present: false`; route skipped |
| local call times out or fails | router moves to the next (remote) route, as for any provider |
| workspace forbids outside AI | only local routes remain; if none, `llm_status="workspace_off"` and the extractive answer |
| intent head missing or trained on another embedding profile | head off, rules decide, health `intent_model.ready=false` |
| `DEVHIVE_INTENT_MODEL=shadow` | head predicts, trace and question log record label, confidence and agreement; rules decide |
| `DEVHIVE_INTENT_MODEL=on` | veto only: a no-AI answer happens only if the rules choose it **and** the head agrees with confidence at least `DEVHIVE_INTENT_THRESHOLD`. The head can never create a no-AI answer the rules did not choose, so it can only lower false skips |
| lexical embedding mode | head off (it needs semantic vectors) |

### 5.6 How each local task is measured

| Task | Script | Measures | Switch on when |
|---|---|---|---|
| summarize (Ollama) | `scripts/measure_local.py summaries --db <copy> --repo <id> --branch <b> --files 30` | parse success of the line format (`summaries._parse_lines`), hallucination proxy (identifiers in the sentence missing from the snippet), writes a blind A/B sheet (Markdown) and its key separately | parse ≥ 90% and blind rating within one point of the remote summaries |
| rewrite (Ollama) and symbol expansion | `scripts/eval_repo.py --compare hint` | recall@3, MRR, folders per pointed question, per-question rank changes; arms: off, symbols, remote, local | recall@3 and MRR not lower than off, and at most one question worse |
| reranker | `scripts/eval_repo.py --compare rerank --rerank-model <name>` | recall@3, MRR, p50 and p95 added milliseconds | MRR at least 0.03 higher and p95 under 1 s on CPU |
| intent head | `scripts/eval_intent.py --file data/intents/owner.tsv` | macro-F1 of rules and head, false-skip rate of rules, head and veto, extra model calls | false-skip under 2% on at least 50 owner questions, reported with the set size |

`eval_repo.py` needs the network and a public repository (`MasteringOpenCV/code` by default); the owner runs the real numbers (5.8). Builders run the scripts only on a throwaway database with fakes.

### 5.7 The intent classifier we train ourselves

- **Labels**: `direct_show`, `direct_history`, `needs_model`.
- **Features**: the 384-number question embedding (`rag.embed(question)`) plus ten rule bits (show rule, history rule, explain words, flow words, broad words, vague, has identifier, starts with who/when, three length buckets).
- **Model**: multinomial logistic regression, full-batch gradient descent with L2 (numpy only, already installed; numpy 2.5.3 in `.venv`), seed 7, 400 epochs. No new run-time or training dependency.
- **Data we can honestly produce** (files under `backend/data/intents/`):
  1. `train.tsv`, generated by `scripts/make_intent_data.py` from written templates (at least 15 per intent) filled with real names found by scanning DevHive's own source with `app.chunking.definitions` (no network) plus the question strings already in `tests/test_query.py` and `scripts/eval_repo.py` (labelled by hand in the script). About 300 rows. Labels come from the template, not from the rules, so it is not circular. Overstates accuracy; say so.
  2. `owner.tsv`, held out, never used for training: about 100 questions the owner writes in his own words without looking at the rules or templates. The builder creates only the header and instructions (lines starting with `#`); the builder never writes these questions.
  3. Later, real questions from `question_log` with ratings, relabelled by hand.
- **Artifact**: `backend/app/data/intent_head.json` (about 30 KB): `{"format": "devhive-intent-head/1", "labels": [...], "embedding_profile": "...", "features": [...], "weights": [[...]], "bias": [...], "trained_at": "...", "train_rows": n, "seed": 7, "l2": 0.001, "epochs": 400, "template_holdout": {"rows": n, "macro_f1": x, "false_skip_rate": y}}`. JSON, not pickle: readable, diffable, safe to load.
- **Loading**: `intent_model.load(settings)` returns None unless the file exists, the format matches and `embedding_profile` equals `rag.embedding_profile(settings)`; cached by path and modification time.
- **Training on this machine**: `scripts/train_intent.py --embedding-model sentence-transformers/all-MiniLM-L6-v2` with `HF_HUB_OFFLINE=1`; if the model is not cached the builder trains with `--embedding-model ""` (lexical profile) and records that the shipped head will stay inactive under the owner's semantic setting until retrained with one command (5.8).
- **Evaluation**: `scripts/eval_intent.py` prints, for the given file, macro-F1 and false-skip for rules, head and veto, and says "NOT ENOUGH OWNER DATA" below 50 rows. Shadow mode stays until the owner set shows false-skip under 2%.

### 5.8 Owner guide: Ollama and the local parts (copied into `backend/README.md` by WP-D02)

1. Install Ollama for Windows from https://ollama.com/download (it runs a local service on `127.0.0.1:11434`). Model names, sizes and speeds below are UNVERIFIED; check the Ollama library.
2. Pull a small model that fits about 5 GB of VRAM: `ollama pull qwen2.5-coder:3b` (alternatives: `llama3.2:3b`, `qwen3:4b`).
3. Check: `curl http://127.0.0.1:11434/api/tags` lists it.
4. In `backend/.env` add `DEVHIVE_OLLAMA_MODEL=qwen2.5-coder:3b` and `DEVHIVE_LOCAL_TASKS=summarize`. Optional: `DEVHIVE_OLLAMA_CTX=8192`, `DEVHIVE_OLLAMA_TIMEOUT=180`.
5. Restart the backend (with `--reload`, save any `.py` file; `.env` changes alone are not watched).
6. Overview → AI and models should say "Local model: ready (qwen2.5-coder:3b) · used for: summaries". If it says not reachable, Ollama is not running.
7. Sync a branch. Summaries are written on this machine; AI usage shows the local model as free.
8. Measure before enabling more: `scripts/measure_local.py summaries …`; for search hints add `rewrite` to `DEVHIVE_LOCAL_TASKS` only after `scripts/eval_repo.py --compare hint`.
9. Intent head: write `backend/data/intents/owner.tsv` (instructions inside), retrain with `scripts/train_intent.py --embedding-model <your DEVHIVE_EMBEDDING_MODEL>`, run `scripts/eval_intent.py`, then set `DEVHIVE_INTENT_MODEL=shadow`; move to `on` only when false-skip is under 2%.
10. Turn everything off by removing `DEVHIVE_LOCAL_TASKS`.

---

## 6. Workflow and understanding

### 6.1 Deliverables

| Deliverable | WP | Contents |
|---|---|---|
| `docs/WORKFLOW.md` (new) | D01 | 1 What DevHive is; 2 the five-line model; 3 Sync: Mermaid diagram plus a walkthrough naming each function (`sync_jobs.run_sync` → `syncing.sync_branch` → `indexing.index_branch_files` → `summaries.schedule_upgrade`); 4 Ask (same, from `routes/memory.answer_question`); 5 Access control; 6 Local models and where they plug in; 7 Repository map; 8 Where do I look when…; 9 Tables by group; 10 Glossary (workspace, scope, depth, coverage, note, trace) |
| How it works page | F10 | the same four diagrams built from React and inline SVG, each followed by an equivalent ordered list (the SVG is `aria-hidden`), plus limits and data sections |
| Rewritten docs | D02 | `PROJECT_GUIDE.md` (short: what, run, test, links to WORKFLOW), `backend/ARCHITECTURE.md`, `backend/README.md` (with 5.8), `frontend/README.md`, `frontend/DESIGN.md` (tokens, IA rules, drawer rules), `UI_AUDIT.md` (re-measured numbers), `plan.md` moved to `docs/history/plan-v2-2026-11.md` with a "superseded" line |

Every stale statement listed in `01-platform` section 6 and `01-frontend` F22 is fixed or deleted by D02; D02 checks each listed line.

### 6.2 The diagrams (shared source for D01 and F10)

Sync:

```mermaid
flowchart TD
  A[Sync button, or Sunday 02:00 India time] --> B{Branch already syncing?}
  B -- yes --> B1[409: already syncing]
  B -- no --> C[Read new commits from GitHub]
  C --> D[Store commits, file lists and diffs]
  D --> E[Embed commit text]
  E --> F{Head commit changed?}
  F -- no --> J[Record status and coverage]
  F -- yes --> G[List the tree; pick up to 400 code files]
  G --> H[Cut files into ~25-line chunks; find definitions]
  H --> I[Embed new chunks; reuse unchanged ones]
  I --> K[File importance, folder summaries, guide]
  K --> J
  J --> L[In the background: AI rewrites summaries, if allowed]
```

Ask:

```mermaid
flowchart TD
  Q[Question, scope, depth] --> P{May this person read the repository?}
  P -- no --> X[404 or 403]
  P -- yes --> C{Same question on the same commit already answered?}
  C -- yes --> R[Saved answer]
  C -- no --> U[Read the question: show, history, overview, explain]
  U --> S[Keyword and meaning search inside the scope]
  S --> W[Code windows per folder, within the depth budget]
  W --> H[Commits, notes, contributors]
  H --> D{Show or history question at Low or Medium?}
  D -- yes --> N[Answer from the index, no AI]
  D -- no --> M[AI model: local first if enabled, then Groq or Gemini]
  M --> V[Check citations; flag an answer with none]
  N --> O[Answer, evidence, How this was found]
  V --> O
  R --> O
  O --> L[Saved to your recent questions]
```

Access control:

```mermaid
flowchart TD
  A[Request] --> B{Signed in?}
  B -- no --> B1[401: sign in]
  B -- yes --> C{Owner or member of the workspace?}
  C -- no --> N[404: not found]
  C -- yes --> D{Limited to some repositories, and this is not one?}
  D -- yes --> N
  D -- no --> E{Role allows this action on this branch?}
  E -- no --> E1[403, recorded in the audit log]
  E -- yes --> F[Allowed]
```

Repository map:

```mermaid
flowchart LR
  subgraph Browser
    P[Pages: Overview, Ask, Guide, History, People, How it works]
  end
  subgraph Next
    X[/api/backend proxy/] --- S[/api/session, /api/github/]
  end
  subgraph FastAPI
    R[routes] --> PM[permissions.py]
    R --> SJ[sync_jobs.py] --> SY[syncing.py, indexing.py, summaries.py]
    R --> AQ[routes/memory.py answer_question]
    AQ --> QY[query.py, intent_model.py, expand.py]
    AQ --> RT[retrieval.py, rag.py, rerank.py]
    AQ --> LL[llm.py] --> RO[router.py] --> PV[providers.py, local_models.py]
  end
  P --> X --> R
  SY --> GH[(GitHub)]
  PV --> AI[(Groq, Gemini, Ollama)]
  R --> DB[(SQLite or Postgres)]
```

### 6.3 Where do I look when… (seed for WORKFLOW.md section 8; D01 completes it to at least 20 rows)

| When | Look at |
|---|---|
| an answer cites the wrong code | the answer's "How this was found" fold; `retrieval.retrieve_evidence`, `rag.hybrid_rank` |
| a question was answered without AI but needed it | `query.classify`, `query.skips_ai`; `intent_model.py`; trace `routed` |
| an answer says "uncited" | `llm._check_citations`; the evidence labels in `llm._build_evidence` |
| "no evidence" on a big repository | coverage in the trace; `indexing._select_files`; `DEVHIVE_MAX_INDEX_FILES` |
| a sync fails or hangs | Overview card and context bar; `branch_sync_status`; `sync_jobs.run_sync`; logger `devhive.sync`; `github.py` |
| the weekly sync did not run | `/health` `weekly_sync`; `scheduler.run_due_sync`; `weekly_sync_runs` |
| someone sees a repository they should not | `permissions.repository_for`, `repo_limit`, `require_scope_within`; `routes/people.py` |
| an AI provider keeps failing | logger `devhive.providers`; `router.ROUTES`; `providers.call` |
| the local model is never used | `/health` `local_model`; `local_models.health`; `DEVHIVE_LOCAL_TASKS` |
| colours or contrast | `frontend/app/styles/tokens.css`; `scripts/ui-audit/contrast-tokens.py`, `measure.mjs` |
| adding a page | `app/(app)/…/page.tsx`, `components/shell/PageFrame.tsx`, the list in `components/shell/PageNav.tsx`, a CSS file in `app/styles/pages/` |
| a drawer feature | the page's component folder, `DrawerSection`, `lib/drawer.tsx` |

---

## 7. Execution plan

### 7.1 Lanes and phases

Two code lanes run side by side, plus docs at the end:

- **Backend lane: one WP at a time.** A builder's test run imports the whole app; a second builder's half-finished edit in another module would fail it for reasons that are not regressions, and the owner's `uvicorn --reload` reloads on every save. Backend WPs are small so the lane moves fast.
- **Frontend lane: one WP at a time in Phase 1, up to three in parallel in Phase 2** (pages own disjoint files; see 7.3).
- **Docs lane: Phase 3.**

The app works at the end of every phase. Phase 1 ends with the new shell and routes hosting the existing page components; Phase 2 rebuilds each page; Phase 3 removes the legacy surface and verifies.

### 7.2 Work packages

Size: S up to half a builder session, M one session, L more than one (none are L).

| ID | Name | Phase | Depends on | Can run in parallel with | Files it owns (main) | Size |
|---|---|---|---|---|---|---|
| WP-00 | Baseline | 0 | none | none | `docs/redesign/04-build-log.md` | S |
| WP-B01 | Backend contracts and observability | 1 | 00 | F01 | `config.py`, `models.py`, `schemas.py`, `main.py`, `database.py`, new `logs.py`, `health.py`, `.env.example`, test isolation lines | M |
| WP-B02 | Security fixes | 1 | B01 | F01, F02 | `routes/auth.py`, `routes/people.py`, `permissions.py`, `routes/projects.py`, new `tests/test_security.py` | M |
| WP-B03 | Sync lock, status and coverage | 1 | B02 | F01, F02 | new `sync_jobs.py`, `syncing.py`, `indexing.py`, `scheduler.py`, `routes/repositories.py`, new `tests/test_sync.py` | M |
| WP-B04 | Answer honesty | 1 | B03 | F01–F03 | `query.py`, `llm.py`, `tests/test_query.py`, `tests/test_insights.py`, new `tests/data/intent_rules.tsv` | M |
| WP-B05 | Question log and trace | 1 | B04 | F02, F03 | `routes/memory.py`, new `routes/questions.py`, `main.py` (one line), new `tests/test_questions.py` | M |
| WP-B06 | Page data: overview, AI, feed, notes, freshness, rename, unlink | 1 | B05 | F03 | new `routes/history.py`, `routes/projects.py`, `routes/repositories.py`, `routes/memory.py`, `main.py` (one line), new `tests/test_pages_data.py` | M |
| WP-F01 | Visual foundation | 1 | 00 | B01–B03 | new `app/styles/**`, delete the four old CSS files, `app/layout.tsx`, `app/icon.svg`, `components/Brand.tsx`, `components/CodeView.tsx`, `components/TreeIcons.tsx`, new `scripts/ui-audit/contrast-tokens.py` | M |
| WP-F02 | Shell components, contexts and contracts | 1 | F01 | B02–B04 | `components/shell/*` (AppShell: header instead of sidebar; new Header, PageNav, AvatarMenu, Menu, PageFrame, RouteFocus, ContextBar, WorkspaceSwitcher, RepositorySwitcher, BranchSelect, SyncControl, NewWorkspaceDialog), new `lib/{drawer,title,storage,format,useLoad,ai,repository}.ts(x)`, `components/common/Status.tsx`, `types.ts`, `app/layout.tsx`, error/not-found/loading files, `next.config.ts`, `styles/shell.css`, `styles/components.css` | M |
| WP-F03 | Routes, wiring and the context bar | 1 | F02, B03 | B04–B06 | route files under `app/(app)/` (new `/ask`, `/guide`, `/history`, `/how-it-works`; redirects), `ProjectFrame.tsx` and `lib/project.tsx`, first versions of `components/{overview,ask,guide,history,people,account,how}/*Page.tsx`, Settings split into drawer panels, shared files moved to `components/common/`, `<main>` moved into `PageFrame`, delete `lib/useRepo.ts`, `RepoPage.tsx`, `SettingsPage.tsx`, `journey_backend.py` arguments, new `scripts/ui-audit/smoke.mjs` | M |
| WP-B07 | Local provider plumbing | 2 | B06 | F04–F10 | `providers.py`, `router.py`, `usage.py`, new `local_models.py`, `health.py`, new `scripts/fake_ollama.py`, new `tests/test_local_models.py`, `tests/test_providers.py` | M |
| WP-B08 | Intent head | 2 | B07 | F04–F10 | new `intent_model.py`, new `scripts/{make_intent_data,train_intent,eval_intent}.py`, new `data/intents/{train,owner}.tsv`, new `app/data/intent_head.json`, `routes/memory.py`, `health.py`, new `tests/test_intent_model.py` | M |
| WP-B09 | Query expansion, reranker warm-up, measurement | 2 | B08 | F04–F10 | new `expand.py`, `rerank.py`, `routes/memory.py`, `health.py`, `scripts/eval_repo.py`, new `scripts/measure_local.py`, new `tests/test_expand.py` | M |
| WP-B10 | Workspace AI policy | 2 | B09 | F04–F10 | `router.py`, `llm.py`, `summaries.py`, `routes/memory.py`, `routes/projects.py`, new `tests/test_ai_policy.py` | S |
| WP-B11 | Removals: TurboVec, pgvector, dead code | 2 | B10 | F04–F10 | `rag.py`, `syncing.py`, `config.py`, `health.py`, `github.py`, `indexing.py`, `requirements-rag.txt`, `migrations/001_vectors.sql` (delete), `tests/test_flow.py`, `scripts/eval_repo.py` | S |
| WP-F04 | Overview page | 2 | F03, B06 | F05–F10 (max 3 at once) | `components/overview/*`, `app/(app)/w/[projectId]/page.tsx`, `styles/pages/overview.css` | M |
| WP-F05 | Ask page | 2 | F03, B05 | F04, F06–F10 | `components/ask/*`, `components/common/{FilePane,AnswerMarkdown}.tsx`, ask route page, `styles/pages/ask.css` | M |
| WP-F06 | Guide page | 2 | F03, B06 | F04, F05, F07–F10 | `components/guide/*`, guide route page, `styles/pages/guide.css` | S |
| WP-F07 | History page | 2 | F03, B06 | F04–F06, F08–F10 | `components/history/*`, history route page, `styles/pages/history.css` | M |
| WP-F08 | People page | 2 | F03, B02 | F04–F07, F09, F10 | `components/people/*`, people route page, `styles/pages/people.css` | S |
| WP-F09 | Account and sign-in screens | 2 | F03, B02 | F04–F08, F10 | `components/account/*`, `app/login/*`, `app/auth/*`, account route page, `app/api/session/supabase/route.ts`, `app/api/github/callback/route.ts`, `styles/pages/{account,auth}.css` | S |
| WP-F10 | How it works page | 2 | F03 | F04–F09 | `components/how/*`, `app/(app)/how-it-works/page.tsx`, `styles/pages/how.css` | S |
| WP-B12 | Legacy backend sweep | 3 | F04–F09, B11 | F11, F12, D01 | `routes/{auth,projects,memory,repositories}.py`, `router.py`, `github.py`, `schemas.py`, `main.py`, tests, new `tests/helpers.py` | M |
| WP-B13 | Platform hardening | 3 | B12 | F11, F12, D01 | new `retention.py`, `scheduler.py`, `usage.py`, `sync_jobs.py`, `routes/memory.py` (history query), `answer_cache.py`, new `tests/test_hardening.py` | S |
| WP-F11 | Audit scripts, measurement and CSS cleanup | 3 | F04–F10 | B12, B13, F12, D01 | `scripts/ui-audit/*` (except smoke.mjs ownership passes here), all `app/styles/*` for fixes | M |
| WP-F12 | Replace Prisma with a sealed cookie | 3 | F09 | B12, B13, F11, D01 | `lib/session.ts`, delete `lib/prisma.ts`, `app/api/session/*`, `app/(app)/layout.tsx`, `package.json`, `package-lock.json`, `prisma/schema.prisma` and `prisma/migrations` (delete; leave `prisma/ui.db` on disk), `.env.example` | S |
| WP-D01 | WORKFLOW.md and code map | 3 | B11, F10 | B12, B13, F11, F12 | new `docs/WORKFLOW.md` | S |
| WP-D02 | Rewrite stale docs | 3 | all code WPs | none | `PROJECT_GUIDE.md`, `backend/ARCHITECTURE.md`, `backend/README.md`, `frontend/README.md`, `frontend/DESIGN.md`, `UI_AUDIT.md`, `plan.md` (move) | M |
| WP-V01 | Final verification | 3 | all | none | `04-build-log.md` (results section only) | M |

WP files (in `work-packages/`): `WP-00-baseline.md`, `WP-B01-backend-contracts.md`, `WP-B02-security-fixes.md`, `WP-B03-sync-lock-and-status.md`, `WP-B04-answer-honesty.md`, `WP-B05-question-log-and-trace.md`, `WP-B06-pages-data.md`, `WP-B07-local-provider.md`, `WP-B08-intent-head.md`, `WP-B09-expansion-rerank-measure.md`, `WP-B10-ai-policy.md`, `WP-B11-removals.md`, `WP-B12-legacy-sweep.md`, `WP-B13-platform-hardening.md`, `WP-F01-visual-foundation.md`, `WP-F02-shell-components.md`, `WP-F03-routes-and-wiring.md`, `WP-F04-overview-page.md`, `WP-F05-ask-page.md`, `WP-F06-guide-page.md`, `WP-F07-history-page.md`, `WP-F08-people-page.md`, `WP-F09-account-and-sign-in.md`, `WP-F10-how-it-works.md`, `WP-F11-audit-and-cleanup.md`, `WP-F12-sealed-cookie.md`, `WP-D01-workflow-and-code-map.md`, `WP-D02-docs-rewrite.md`, `WP-V01-final-verification.md`.

Order inside the backend lane: B01 → B02 → B03 → B04 → B05 → B06 (Phase 1), B07 → B08 → B09 → B10 → B11 (Phase 2), B12 → B13 (Phase 3). Frontend lane: F01 → F02 → F03 (Phase 1), F04 to F10 in any order, at most three at once (Phase 2), then F11 and F12 (Phase 3). F03 must not start before B03 is logged as done (the context bar needs `/sync-status`).

### 7.3 File ownership

Rule: **no two WPs that can run at the same time edit the same file.** A WP edits only the files listed as its own; anything else it needs is recorded in the build log for the owner of that file. Shared files and the order in which WPs touch them (sequential, never parallel):

| Shared file | WPs, in order |
|---|---|
| `backend/app/config.py` | B01, B11 |
| `backend/app/models.py` | B01 only |
| `backend/app/schemas.py` | B01, B12 |
| `backend/app/main.py` | B01, B05, B06, B12 |
| `backend/app/health.py` | B01, B07, B08, B09, B11 |
| `backend/app/routes/memory.py` | B03 (guide coverage only), B05, B06, B08, B09, B10, B12, B13 |
| `backend/app/routes/repositories.py` | B03, B06, B11 (one rename), B12 |
| `backend/app/routes/projects.py` | B02, B06, B10, B12 |
| `backend/app/routes/auth.py` | B02, B12 |
| `backend/app/llm.py` | B04, B10 |
| `backend/app/router.py` | B07, B10, B12 |
| `backend/app/usage.py` | B07, B13 |
| `backend/app/syncing.py` | B03, B11 |
| `backend/app/sync_jobs.py` | B03, B13 |
| `backend/tests/test_flow.py` | B03 (if needed), B11, B12 |
| `frontend/types.ts` | F02 (adds), F11 (deletes unused); Phase 2 WPs define page-local types in their own folders |
| `frontend/app/layout.tsx` | F01, F02 |
| `frontend/next.config.ts` | F02 |
| `frontend/lib/*` | F02 (new helpers including `repository.tsx`), F03 (`project.tsx`, deletes `useRepo.ts`), F12 (`session.ts`, deletes `prisma.ts`); otherwise frozen |
| `frontend/app/styles/{tokens,base,components,code}.css` | F01, F02 (components only), then F11 |
| `frontend/app/styles/shell.css` | F01, F02, F03, then F11 |
| `frontend/app/styles/pages/<page>.css` | F01 (creates), the page WP, then F11 |
| `frontend/components/common/*` | F01 edits Brand, CodeView, TreeIcons at their old paths; F02 creates Status; F03 moves CodeView, AnswerMarkdown, Brand, ProviderIcons, TreeIcons, ThemeToggle, FilePane here; F05 edits FilePane and AnswerMarkdown (FilePane props are a contract: add optional props only) |
| `frontend/components/<page folder>/*` | F03 creates the first `*Page.tsx`; then only that page's Phase 2 WP |
| `frontend/scripts/ui-audit/*` | F01 (contrast-tokens.py), F03 (journey_backend.py args, smoke.mjs), F11 |
| `frontend/package.json` | F12 only |
| `docs/redesign/04-build-log.md` | every WP appends its own section; never edits another's |

### 7.4 Ports, dist dirs and temp folders per builder

The owner's servers on 3000 and 8000 are never touched. Never stop a process you did not start: find yours with `Get-NetTCPConnection -LocalPort <your port> | Select-Object OwningProcess`.

| WP | Next port | Backend port | Fake Ollama port | `NEXT_DIST_DIR` | Temp folder |
|---|---|---|---|---|---|
| B01–B13 | none | 8101–8113 (only if a server is needed) | 11501–11513 | none | `%TEMP%\devhive-wp-B01` … |
| F01, F02 | 3010 | 8010 | none | `.next-wp-f01`, `.next-wp-f02` | `%TEMP%\devhive-wp-F01`, `-F02` |
| F03 | 3123 | 8123 | none | `.next-wp-f03` | `%TEMP%\devhive-wp-F03` |
| F04 | 3124 | 8124 | none | `.next-wp-f04` | `%TEMP%\devhive-wp-F04` |
| F05 | 3125 | 8125 | 11525 | `.next-wp-f05` | `%TEMP%\devhive-wp-F05` |
| F06 | 3126 | 8126 | none | `.next-wp-f06` | `%TEMP%\devhive-wp-F06` |
| F07 | 3127 | 8127 | none | `.next-wp-f07` | `%TEMP%\devhive-wp-F07` |
| F08 | 3128 | 8128 | none | `.next-wp-f08` | `%TEMP%\devhive-wp-F08` |
| F09 | 3129 | 8129 (and 8139 for the fake GitHub) | none | `.next-wp-f09` | `%TEMP%\devhive-wp-F09` |
| F10 | 3130 | 8130 | none | `.next-wp-f10` | `%TEMP%\devhive-wp-F10` |
| F11 | 3131 | 8131, 8141 | none | `.next-wp-f11` | `%TEMP%\devhive-wp-F11` |
| F12 | 3132 | 8132, 8142 | none | `.next-wp-f12` | `%TEMP%\devhive-wp-F12` |
| V01 | 3010 | 8010, 8011 (script defaults), 8100 (local-model check) | 11500 | `.next-v01` | `%TEMP%\devhive-wp-V01` |

F01 and F02 use the script defaults (3010/8010) because nothing else runs a UI in Phase 1 and `journey_backend.py` gains `--port` only in F03. V01 runs alone.

After any Next run with a custom dist dir: stop the server, delete the dist dir, and restore two files **from the checkpoint, not from git** (both differ from the last commit in the working tree, so `git checkout --` would throw away the owner's uncommitted version):

```powershell
$cp = "D:\otherAndGames\SIDE PROJECTS\DevHive-checkpoint-2026-11-22-before-redesign\frontend"
$fe = "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
Copy-Item "$cp\tsconfig.json" "$fe\tsconfig.json" -Force
Copy-Item "$cp\next-env.d.ts" "$fe\next-env.d.ts" -Force
```

`next build` is always run with `NEXT_DIST_DIR` set: the default `.next` belongs to the owner's dev server.

### 7.5 The shared test database problem, solved

`from app.main import app` runs `create_app(Settings.from_env())` at import (`main.py:87`), which reads `backend/.env` and opens the configured database (normally `./devhive.db`, the owner's), creating tables and adding columns there. Five test modules do this import. Fix (WP-B01): next to the existing `os.environ.setdefault("DEVHIVE_SECRET", …)` line in each of the eight test modules, add `os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")`. An in-memory database per process: no file, no collision between parallel runs, the owner's database untouched. `load_dotenv` does not override a variable that is already set. Every builder also runs tests with the variable set explicitly:

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests                     # full suite, 2 to 3 minutes
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_sync.py"    # one module while working
```

Tests that call `Settings.from_env()` must patch `app.config.load_dotenv` to a no-op so they never read the real `.env`.

### 7.6 Rules every builder follows (each WP file repeats the ones that matter for it)

- Read `00-brief.md` and your WP file; read the code you change before changing it.
- Edit only the files your WP lists. Need a change elsewhere? Write it under "Notes for other WPs" in your build-log section.
- Before the first edit of an existing file, copy it to `%TEMP%\devhive-wp-<ID>\backup\<path relative to DevHiveMain>`.
- Install nothing (no pip, no npm install, no Ollama). `playwright-core` is already in `frontend/node_modules` and Chrome is at its default path. If a tool is missing, record it and skip that check.
- Never stop a process you did not start; never use ports 3000 or 8000; never use `git checkout`, commit, stash, reset or rebase.
- Use the Edit and Write tools for multi-line edits (shell here-strings mangle backslashes on this machine).
- Finish by appending your section to `docs/redesign/04-build-log.md` (format in that file).

---

## 8. Verification plan

### 8.1 Every WP (the builder)

- Backend WPs: full suite passes (`unittest discover -s tests`), with the count recorded; new tests added as listed in the WP.
- Frontend WPs: `npx tsc --noEmit` has no errors in owned files (errors under `.next*/types` are not code errors; errors in files another parallel WP owns are recorded, not fixed); `next build` with the WP's dist dir succeeds (Phase 2 WPs may skip the build if a parallel WP's unfinished file breaks it, and record that); the WP's own checks (each WP lists them).
- `git status --short` before and after, to list touched files in the log. No commit.

### 8.2 End of each phase (the coordinator)

| Gate | Must be true |
|---|---|
| Phase 0 | baseline test count and tsc result recorded; checkpoint copies of `tsconfig.json` and `next-env.d.ts` equal the working tree |
| Phase 1 | backend suite green; tsc clean; `next build` succeeds; `node scripts/ui-audit/smoke.mjs` (from F03) passes against `journey_backend.py`: every route renders its h1 and title, old URLs redirect, drawer opens and closes by keyboard, no console errors or 404s; the owner's dev servers were never stopped |
| Phase 2 | the same, plus each page WP's acceptance list re-checked, `contrast-tokens.py` at 0 failures, and with `DEVHIVE_LOCAL_TASKS` unset `/health` reports `local_model.enabled=false` (full measurement waits for WP-F11's seeded account) |
| Phase 3 | section 8.3 |

### 8.3 End of the redesign (WP-V01)

1. Backend: full suite green; count at least the baseline plus the new tests, minus only tests of removed routes (each listed in the log).
2. `npx tsc --noEmit` clean; `next build` succeeds.
3. `node scripts/ui-audit/measure.mjs after-light` with `AUDIT_THEME=light` and `after-dark` with `AUDIT_THEME=dark`, then `summarize.mjs`: zero targets under 24 px, zero contrast failures, zero sideways scroll at every viewport (1440, 1280, 768, 390), nothing under 12 px.
4. `node scripts/ui-audit/journey.mjs` (updated by F11): all checks pass.
5. `node scripts/ui-audit/theme-check.mjs`: all checks pass with the new paper colours.
6. `node scripts/ui-audit/a11y.mjs`: no serious or critical axe issues.
7. OAuth end to end: `fake_github_backend.py` and `node scripts/ui-audit/e2e-oauth.mjs` pass (sign up, sign in, connect, disconnect).
8. `contrast-tokens.py` reports 0 failures on the final `tokens.css`.
9. `rg` checks: no hex outside `tokens.css` in styles; no call to a removed endpoint in `frontend/` (list in WP-V01); `turbovec`, `memory_vectors`, `can_merge` absent from code.
10. `/health` on a fresh throwaway backend shows `local_model.enabled=false`; with `scripts/fake_ollama.py` and the local variables set, it shows ready and a summary sync uses `ollama`.
11. `frontend/tsconfig.json` and `next-env.d.ts` equal the checkpoint copies; no `.next-wp-*` folders remain; `backend/devhive.db` and `frontend/prisma/ui.db` modification times are unchanged from the Phase 0 record.

The coordinator runs V01 (or gives it to one builder alone). Results go into `04-build-log.md`.

---

## 9. Rollback and safety

- **Checkpoint.** `D:\otherAndGames\SIDE PROJECTS\DevHive-checkpoint-2026-11-22-before-redesign` holds the pre-redesign source (no secrets, no databases). Nothing is committed or pushed during the redesign, and builders never commit, stash, reset or rebase.
- **Per-WP backup.** Before its first edit to an existing file, a builder copies it to `%TEMP%\devhive-wp-<ID>\backup\<path relative to DevHiveMain>`. A bad edit is undone by copying the backup back. The backup folder is listed in the build log and deleted by V01 at the end.
- **Recovering a file another WP or a phase broke.** The coordinator restores, in this order of preference: the last WP backup of that file (the build log says which WP touched it); else the checkpoint copy (only for a file no WP has yet changed on purpose); then re-runs the WP. Never `git checkout --` a file that differs from the last commit (most of the tree does).
- **Data.** `backend/devhive.db` and `frontend/prisma/ui.db` are never opened. Test runs use `sqlite://` in memory; UI runs use databases in the WP's temp folder. WP-00 records both files' modification times; V01 checks them.
- **Owner's servers.** Not stopped, not restarted. A backend edit reloads the owner's uvicorn: keep each edit complete (no file left half-written between tool calls when avoidable). New tables appear in the owner's database when his server reloads; that is the app's normal start-up migration, not a builder action.
- **Secrets.** No `.env` is read to quote; variable names only. Fakes use obviously fake values.
- **Undo a whole phase.** Copy back every file listed in that phase's WP sections of the build log from the WP backups (new files are deleted). The build log is therefore mandatory, not optional.

---

## 10. Decisions for the owner, LATER backlog, known risks

### 10.1 Decisions the owner should hear about

1. **DevHive stops writing to GitHub.** Create branch, open and merge pull request, and create repository leave the UI in Phase 2 and the backend in Phase 3. Pull requests stay as a read-only list with links to GitHub. This also retires the branch-rule editor and is the step toward a read-only GitHub App later.
2. **Account-takeover fix changes first sign-ins.** The first Google or GitHub sign-in to a password account whose email was never confirmed resets its password, signs out other sessions and removes earlier connections and personal AI keys, once, with a message. Workspaces and memberships stay.
3. **Settings is gone; two thin header rows.** Add repository and AI live in the Overview drawer; roles and audit in the People drawer; Account in the avatar menu. Six pages need two rows (92 px) rather than one; the register's one-row idea did not fit at 1280 px.
4. **Small local models are built but off.** Ollama plumbing, symbol expansion, reranker warm-up and the intent head ship off by default; turning each on is a measured, one-line decision (5.6, 5.8). The intent head needs about 100 questions written by the owner before it may leave shadow mode.
5. **Notes need the write-notes permission; Viewers can still sync.** Viewers lose note writing (S-07). Members gain commit notes on `main` (push no longer required). Who may sync is unchanged for now.
6. **Everyone signs in once more** when Prisma is replaced by a sealed cookie (WP-F12).
7. **Outside AI stays on by default**; a workspace owner can now switch it off for answers and for summaries separately.

### 10.2 LATER backlog

| Item | Why later |
|---|---|
| Local Very-high map and local Low/Medium answers (LM5, LM6) | quality risk; measure LM4 first |
| Evidence-sufficiency gate (LM7), embedding swap (LM8), NLI checker (LM9) | need the eval set; a swap forces a full re-sync |
| One ranking pass (V16 merge of `search`, `retrieve_evidence`, `rank_linked_files`) and moving orchestration out of `routes/memory.py` | hot path; not user-visible |
| File selection by importance before the cap (F02) with a selection stamp | needs a stamp in the snapshot comparison (`indexing.py:126`) |
| Float32 BLOB embeddings, cached matrix, FTS5 | scale beyond a few thousand chunks |
| Short sync transactions (fetch and embed before the first write) and SQLite WAL | concurrency during long syncs; the busy-commit guard covers answers for now |
| A separate permission for sync; sync cooldown | product decision on Viewers |
| IP rate limiting on sign-in (S-06) | needs trusted forwarded-for from the Next server |
| GitHub App with read-only permissions; remove branch-rule engine and unused permission bits (S-04) | owner decision on hosting |
| Alembic or numbered migrations; Postgres test run | moderate risk today |
| Notifications, session list, delete workspace or account, ownership transfer, data export, multi-worker state | platform lifecycle |
| Cross-repository Ask | moves the repository switcher |
| `apple-icon.png` | no image pipeline |
| Backend error messages that still say "project" | UI says workspace; tests assert some messages |

### 10.3 Known risks

| Risk | Mitigation |
|---|---|
| Everything is uncommitted | per-WP backups, the checkpoint, the mandatory build log |
| Parallel builders break each other's checks | backend lane is sequential; frontend parallel WPs own disjoint files and ignore type errors in files they do not own; phase gates re-check everything |
| The owner's `--reload` server sees half-finished backend states | small, complete edits; the server recovers on the next save |
| `git checkout --` on `tsconfig.json` would lose the owner's version | restore from the checkpoint (7.4) |
| S-01 surprises an existing password user | one-time message; recovery flow exists; tested first |
| Removing GitHub writes surprises the owner | routes stay until Phase 3; the UI removal is easy to revert from backups |
| Ollama wire format differs from the fake | marked UNVERIFIED; the owner guide checks it on first use; failures fall back to remote |
| Intent head trained on our own phrasing | shadow mode, veto-only `on` mode, owner-written held-out set |
| Background sync and questions collide on SQLite's single writer | status rows outside the sync transaction, 30 s busy timeout, answers returned even when side records cannot be written |
| Two header rows cost height on small laptops | 92 px total, still far below today's 215 px; measured in F11 |
| Contrast in real rendering differs from the token maths (anti-aliasing, opacity) | `measure.mjs` in both themes is the final word (V01) |

---

## Appendix A. API contracts

All timestamps are ISO 8601 with a zone offset. Server code converts naive SQLite datetimes to UTC before `isoformat()` (helper `iso(dt)` in `sync_jobs.py`, reused elsewhere). Error bodies stay FastAPI's `{"detail": "…"}`.

### A.1 `GET /health` (public)

```json
{"status": "ok", "version": "0.3.0", "database": "ok",
 "embedding": {"mode": "semantic", "profile": "semantic-v6:sentence-transformers/all-MiniLM-L6-v2", "loaded": true},
 "reranker": {"configured": false, "loaded": false},
 "local_model": {"enabled": false, "reachable": null, "model": null, "model_present": null,
                 "fast_model_present": null, "tasks": [], "checked_at": null, "error": null},
 "intent_model": {"mode": "off", "ready": false},
 "query_expansion": "off",
 "weekly_sync": {"enabled": true, "next_run": "2026-11-29T02:00:00+05:30", "last_week": "2026-11-22",
                 "completed_at": "2026-11-22T03:10:00+00:00", "branches_completed": 4, "branches_failed": 0}}
```

### A.2 Coverage object

```json
{"indexed_files": 400, "eligible_files": 1212, "file_cap": 400, "partial": true,
 "reasons": ["file_cap"], "known": true}
```

`reasons` ⊆ `["file_cap", "tree_truncated", "unreadable"]`. Before the first redesigned sync: `{"indexed_files": 156, "eligible_files": null, "file_cap": null, "partial": false, "reasons": [], "known": false}`. Never synced: all counts null, `partial` false, `known` false.

### A.3 Sync

`POST /repositories/{id}/sync?branch=main&limit=200` (synchronous, 200):

```json
{"branch": "main", "imported": 3, "examined": 3, "embedding_profile": "semantic-v6:…",
 "rebuilt_embeddings": false, "indexed_files": 400, "eligible_files": 1212, "file_chunks": 5210,
 "snapshot_sha": "…", "partial": true, "cached": false, "coverage": {"…": "A.2"}}
```

`POST /repositories/{id}/sync?branch=main&background=true` (202):

```json
{"branch": "main", "state": "running", "trigger": "manual", "started_at": "2026-11-22T09:10:00+00:00"}
```

409: `{"detail": "This branch is already syncing. Wait for it to finish."}`

`GET /repositories/{id}/sync-status?branch=main` (VIEW_REPOSITORY):

```json
{"branch": "main", "state": "running", "trigger": "manual", "stage": "files",
 "started_at": "…", "finished_at": null, "last_success_at": "…", "error": null, "imported": 0,
 "head_sha": "…", "needs_reindex": false, "coverage": {"…": "A.2"},
 "weekly": {"enabled": true, "next_run": "…", "day": "Sunday", "local_time": "02:00", "time_zone": "Asia/Kolkata"}}
```

`state` ∈ `never`, `running`, `done`, `failed`. `stage` ∈ `commits`, `files`, `saving`, or null.

`GET /repositories/{id}/freshness?branch=main` (one GitHub call; any GitHub error gives nulls, never an error):

```json
{"branch": "main", "github_head": "…40 hex…", "indexed_head": "…40 hex…", "behind": true}
```

### A.4 Overview and AI

`GET /projects/{id}/overview` (VIEW_PROJECT):

```json
{"project": {"id": "…", "name": "Payments", "owner_id": "…", "is_owner": true, "created_at": "…",
             "permissions": ["view_project", "create_repository", "…"]},
 "repositories": [{"id": "…", "project_id": "…", "github_owner": "team", "github_name": "alpha",
                   "full_name": "team/alpha", "html_url": "https://github.com/team/alpha", "default_branch": "main",
                   "read_only": false, "created_at": "…", "status": {"…": "sync-status for the default branch, without weekly"}}],
 "checklist": {"github_connected": true, "has_repository": true, "synced_any": true, "asked_any": false, "has_teammate": false},
 "weekly_sync": {"enabled": true, "day": "Sunday", "local_time": "02:00", "time_zone": "Asia/Kolkata", "next_run": "…"}}
```

`GET /projects/{id}/ai` (VIEW_PROJECT):

```json
{"day": "2026-11-22", "tokens": 12034, "daily_cap": null,
 "providers": [
   {"provider": "groq", "label": "Groq", "model": "openai/gpt-oss-120b", "shared": true, "personal": false,
    "tokens_today": 9000, "calls_today": 4, "free": false},
   {"provider": "gemini", "label": "Gemini", "model": "gemini-2.5-flash", "shared": false, "personal": true,
    "tokens_today": 3034, "calls_today": 1, "free": false},
   {"provider": "ollama", "label": "Local model (Ollama)", "model": null, "shared": false, "personal": false,
    "tokens_today": 0, "calls_today": 0, "free": true,
    "local": {"enabled": false, "reachable": null, "model": null, "model_present": null, "fast_model_present": null,
              "tasks": [], "checked_at": null, "error": null}}],
 "policy": {"remote_answers": true, "remote_summaries": true, "can_change": true},
 "extras": {"embedding_mode": "semantic", "reranker": {"configured": false, "loaded": false},
            "intent_model": {"mode": "off", "ready": false}, "query_expansion": "off"}}
```

`tokens` excludes free providers. `PUT /projects/{id}/ai-policy` (owner) body `{"remote_answers": false, "remote_summaries": true}` returns the `policy` object. `PATCH /projects/{id}` (owner) body `{"name": "Payments team"}` returns the project object. `DELETE /repositories/{id}` (owner, or `create_repository` and unrestricted): 204; 409 while a sync of any of its branches runs.

### A.5 Questions

`POST /repositories/{id}/chat` result gains: `"question_id": "…"` (null only if the log could not be written), `"trace": {A.6}`, `"coverage": {A.2}`, `"retrieval": {…, "coverage": {A.2}}`; `llm_status` may also be `"uncited"` or `"workspace_off"`.

`GET /repositories/{id}/questions?branch=main&limit=20` (VIEW_MEMORY; caller's own rows only, newest first, limit 1 to 50):

```json
{"questions": [{"id": "…", "question": "Where is the weekly sync scheduled?", "branch": "main", "depth": "medium",
                "scope": ["backend/app"], "intent": "explain", "routed": "ai", "llm_status": "ok",
                "provider": "groq", "cached": false, "rating": 1, "created_at": "…"}]}
```

`PUT /questions/{id}/rating` body `{"rating": 1}` (`1`, `-1`, `0` clears) → `{"id": "…", "rating": 1}` (null after clearing). `DELETE /questions/{id}` → 204. Another person's id → 404.

### A.6 Trace

```json
{"intent": "explain", "routed": "ai", "depth": "medium", "scope": ["backend/app"], "scope_files": 412,
 "candidates": 1840, "ranked": 400, "windows": 6, "folders_in_scope": 9, "folders_covered": 3, "folders_with_code": 3,
 "top_score": 0.83, "evidence_chars": 9800, "expansion": [], "hint_used": false, "rerank_attempted": false,
 "intent_model": null, "provider": "groq", "local": false, "llm_status": "ok", "llm_calls": 1, "tokens": 3120,
 "citations": {"valid": 4, "removed": 0, "uncited": false}, "cached": false, "duration_ms": 2310,
 "coverage": {"…": "A.2"}}
```

`intent_model`, when the head ran: `{"mode": "shadow", "label": "needs_model", "confidence": 0.91, "agrees": true}`.

### A.7 History, notes

`GET /repositories/{id}/feed?branch=main&author=&path=&notes_only=false&limit=50&offset=0` (VIEW_REPOSITORY, VIEW_MEMORY; stored commits only, newest first; limit 1 to 100):

```json
{"branch": "main", "total": 248, "offset": 0, "limit": 50, "has_more": true, "imported_at": "…",
 "commits": [{"sha": "…40…", "short": "a1b2c3d4e", "author": "Alice (@alice)", "committed_at": "2026-11-20T10:00:00Z",
              "title": "Fix memory visibility", "message": "Fix memory visibility\n\nDetails…",
              "files": [{"name": "access.py", "status": "modified", "additions": 5, "deletions": 1}],
              "files_total": 1, "note": {"id": "…", "body": "Why: …", "author": "Olive", "created_at": "…"},
              "url": "https://github.com/team/alpha/commit/…"}],
 "authors": [{"person": "Alice (@alice)", "commits": 12, "first_at": "…", "last_at": "…"}]}
```

`author` matches an `authors[].person` exactly; `path` matches a file name or a folder prefix; `files` lists at most 20 (`files_total` is the full count); `authors` covers the whole branch, not the page.

`GET /repositories/{id}/notes?branch=main` (VIEW_MEMORY):

```json
{"branch": "main", "can_write": true,
 "notes": [{"id": "…", "kind": "file", "path": "backend/app/access.py", "sha": null, "commit_title": null,
            "body": "…", "author": "Olive", "author_id": "…", "created_at": "…", "updated_at": "…", "can_edit": true},
           {"id": "…", "kind": "commit", "path": null, "sha": "…", "commit_title": "Fix memory visibility",
            "body": "…", "author": "Bob", "author_id": "…", "created_at": "…", "updated_at": null, "can_edit": false}]}
```

`POST /repositories/{id}/tcc` body `{"branch": "main", "sha": "…40…", "thought": "Why we did this"}` (`change_summary` and `comment` now optional, default empty): 201 `{"id", "sha", "branch"}`; needs `write_tcc` on the branch only; 409 if the commit already has a note.

### A.8 People and audit (changes only)

`GET /projects/{id}/people`: `email` is null for people other than yourself unless you can manage members. `GET /projects/{id}/audit?limit=100&before=<iso>` (owner or `view_audit`): a list of `{"id", "action", "target", "allowed", "actor_id", "actor_name", "detail", "created_at"}`, newest first.

### A.9 Sign-in responses (change only)

`POST /auth/supabase` and `POST /auth/github/signin` responses gain `"account_secured": false | true`.

---

## Appendix B. Contrast results, full

Computed 2026-11-22 with the WCAG 2.2 formula. PASS means at least 4.5:1 for text and 3:1 for borders, focus rings and graphics.

```
== LIGHT ==
15.62 ink/paper  16.72 ink/surface  14.43 ink/sunken  15.12 ink/hover  14.60 ink/accent-soft
 9.85 ink-2/paper 10.54 ink-2/surface 9.10 ink-2/sunken 9.53 ink-2/hover 9.21 ink-2/accent-soft
 6.28 muted/paper  6.72 muted/surface 5.80 muted/sunken 6.08 muted/hover 5.87 muted/accent-soft
 5.11 accent/paper 5.47 accent/surface 4.73 accent/sunken 4.95 accent/hover 4.78 accent/accent-soft
 6.57 accent-ink/accent-soft 7.52 accent-ink/surface 7.03 accent-ink/paper 6.80 accent-ink/hover
 5.47 white/accent-solid 7.52 white/accent-solid-hover 13.20 mark-ink/mark
 6.33 warn/surface 5.91 warn/paper 5.61 warn/warn-soft 9.02 warn-ink/warn-soft
 6.63 danger/surface 6.19 danger/paper 5.65 danger/danger-soft 8.69 danger-ink/danger-soft
 3.97 control-line/surface 3.71 /paper 3.43 /sunken 3.59 /hover 3.47 /accent-soft        (needs 3.0)
 5.47 focus/surface 5.11 /paper 4.73 /sunken 4.95 /hover 4.78 /accent-soft                (needs 3.0)
 5.47 button edge/surface 5.11 button edge/paper 5.21 mark-line/code-bg 5.47 logo/surface  (needs 3.0)
 code-bg / code-mark / code-toolbar:
   plain 15.92/14.48/15.12  comment 5.12/4.66/4.86  keyword 7.16/6.52/6.80  string 7.05/6.41/6.69
   number 6.96/6.33/6.61  function 8.19/7.45/7.78  punct 6.40/5.82/6.08  tag 7.16/6.52/6.80  gutter 5.12/4.66/4.86
== DARK ==
15.76 ink/paper 14.77 ink/surface 13.22 ink/sunken 12.27 ink/hover 11.96 ink/accent-soft
11.62 ink-2/paper 10.89 ink-2/surface 9.75 ink-2/sunken 9.05 ink-2/hover 8.82 ink-2/accent-soft
 7.59 muted/paper 7.11 muted/surface 6.37 muted/sunken 5.91 muted/hover 5.76 muted/accent-soft
 9.92 accent/paper 9.29 accent/surface 8.32 accent/sunken 7.72 accent/hover 7.52 accent/accent-soft
 9.47 accent-ink/accent-soft 11.70 accent-ink/surface 12.48 accent-ink/paper 9.71 accent-ink/hover
 9.18 on-accent/accent-solid 11.56 on-accent/accent-solid-hover 9.80 mark-ink/mark
 8.85 warn/surface 9.44 warn/paper 7.55 warn/warn-soft 9.73 warn-ink/warn-soft
 7.84 danger/surface 8.37 danger/paper 7.10 danger/danger-soft 9.58 danger-ink/danger-soft
 5.39 control-line/surface 5.75 /paper 4.82 /sunken 4.47 /hover 4.36 /accent-soft         (needs 3.0)
 9.29 focus/surface 9.92 /paper 8.32 /sunken 7.72 /hover 7.52 /accent-soft                (needs 3.0)
 9.29 button edge/surface 9.92 button edge/paper 9.60 mark-line/code-bg 9.29 logo/surface  (needs 3.0)
 code-bg / code-mark / code-toolbar:
   plain 15.26/9.80/13.22  comment 8.26/5.30/7.16  keyword 12.08/7.75/10.47  string 11.78/7.56/10.21
   number 10.49/6.73/9.09  function 9.92/6.37/8.60  punct 9.78/6.28/8.48  tag 12.08/7.75/10.47  gutter 8.26/5.30/7.16
Favicon: white on #0f766e 5.47. Failures: 0 of 155.
```
