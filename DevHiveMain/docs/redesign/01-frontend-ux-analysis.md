# DevHive front end: UX, IA, theme and CSS analysis

Date: 2026-11-22. Scope: `DevHiveMain/frontend/` (app, components, lib, types.ts, the four CSS files, DESIGN.md, `../UI_AUDIT.md`). Read-only. Nothing in the project was changed.

**How this was checked.** I read every route, component, lib file and CSS file. I ran `npx tsc --noEmit` (clean, no errors; no stale `.next/types` problem showed up). I ran three small scripts for unused CSS, unused exports and contrast (kept in the session scratchpad, not in the repo). I did not run the app or a browser, so anything about how a screen looks at a given size comes from the CSS and from the older screenshots in `frontend/screens/`. Those are marked "estimated" or "unverified". There is no usage data in the front end, so "how often" below is a judgement from the flows in the code, not a measurement.

**Priority scale.** P0: fails a WCAG Level A rule the project says it meets, or blocks a core job. P1: loses work, strands people, or confuses a high-traffic screen. P2: friction or a gap that a careful user hits. P3: polish and tidy-up.

---

## Summary

1. The UI is sound at the component level: accessible controls, tokenised colours, URL-driven tabs and branch, honest AI fallbacks. The problems are structural, not cosmetic.
2. Navigation has three levels of identical-looking tabs (workspace, repository, settings sub-tabs), a permanent sidebar that changes width by route, and a breadcrumb whose "Projects" link loops back into the last project.
3. The Ask view stacks four bands before the conversation (top bar, repository header, tabs, Ask header): about 215 px of an 850 px screenshot (`screens/04-answer.png`).
4. Features sit in the wrong place: "Add a repository" is under Settings; roles are created in Settings but assigned in People; sync and branch are tied to the Ask header though they affect Guide and History; History mixes read-only record with git writes (pull requests, new branch).
5. Questions and answers live only in React state: leaving the repository page, or a reload, discards them. "Who changed this file" has no direct path.
6. One P0: every page has the same `<title>` ("DevHive"), a WCAG 2.4.2 (Level A) failure.
7. Theme change is cheap in CSS (8 accent tokens, set once per theme, in `app/globals.css`) but also touches 27 hard-coded hex values in code panels, the logo, `app/icon.svg`, the docs and the audit scripts. Cyan-green must be dark enough for text: the usual bright teal (`#14b8a6`, `#2dd4bf`) is 2.49 and 1.86 on white and cannot be used as text, fill under white text, or a focus ring in the light theme.
8. Three verified candidates (teal `#0f766e`, sea green `#0a7b5f`, cyan-teal `#0a7686`) pass every pair; the recommended one is teal. Numbers are in section 3.
9. Proposed shape: five header pages (Overview, Ask, Guide, History, People), a context bar (workspace, repository, branch, sync) replacing the sidebar and breadcrumb, and a per-page feature drawer. Settings dissolves into Overview and People.
10. CSS is small (795 lines) but has 7 breakpoints, 7 unused tokens, 6 dead rule groups, 8 selectors split across two files, and 4 near-duplicate helper patterns in the components. README, DESIGN.md and UI_AUDIT.md describe screens that no longer exist.

---

## 1 Current IA and click counts

### 1.1 Routes and the shell

```
app/layout.tsx            fonts, theme boot script, four CSS files, ONE static <title> "DevHive"
|
+-- /login                      sign in / create account (toggle inside the page), GitHub, Google, email; a fixed example answer
+-- /auth/forgot-password       ask for a recovery email
+-- /auth/reset-password        choose a new password (from the email link)
+-- /auth/callback              Google (Supabase) return trip; status text only
+-- /api/*                      no UI: backend proxy, github authorize/callback, providers, session/*
|
+-- (app)/layout.tsx            server session check, then AppShell
    SHELL
      skip link
      sidebar   Brand | "Projects" list | create-project form | avatar, name, email, sign-out icon
                (64 px initials rail on Ask and below 1024 px; top strip below 700 px)
      top bar   menu button | breadcrumb "Projects / <project> / <page word>" | theme button | "Account" link
      toasts    top right; one polite and one assertive live region
    |
    +-- /                       redirect only: sign-in return params go to /account;
    |                           else last or first project; else a welcome screen with a create form
    +-- /account                How you sign in (GitHub, Google, password, "This browser" sign-out) + AI keys (Groq, Gemini)
    +-- /w/[projectId]          ProjectFrame loads project, repositories, roles, branch rules;
        |                       shows h1, owner badge and tabs [Repositories | People | Settings]
        |                       (hidden on repository pages, which bring their own header)
        +-- (index)             "Get started" checklist + repository cards
        +-- /people             people list, "Waiting to join" | "Add someone" side column
        +-- /settings?section=  sub-tabs [Repositories = add form | Roles and branch rules | AI usage | Audit log]
        +-- /r/[repoId]?tab=&branch=
              own header: repo name, GitHub link, view-only pill, branch select, sync status + button
              tabs [Ask | Guide | History]
              +-- Ask (default)   scope tree | conversation | evidence, plus an Ask header band;
              |                   a file pane slides over the right side when a file is opened
              +-- Guide           overview, "Start here", folder map, copy / download hand-over document
              +-- History         who changed what, branch activity, commits, pull requests,
                                  new branch, commit notes
```

Evidence: `app/(app)/*/page.tsx` (thin wrappers), `components/shell/AppShell.tsx:57-98`, `components/project/ProjectFrame.tsx:44-58`, `components/repo/RepoPage.tsx:86-142`, `components/project/SettingsPage.tsx:14,203-216`. There is no `error.tsx`, `not-found.tsx` or `loading.tsx` anywhere under `app/` (checked with `find`).

### 1.2 How people move between places today

| From | To | How | Clicks |
|---|---|---|---|
| anywhere | Account | "Account" text link in the top bar (`AppShell.tsx:94`) | 1 |
| anywhere | another project | sidebar project link; shows only an initial on the rail; on a phone it is a strip of chips at the top | 1 |
| project home | a repository (Ask) | repository card (`ProjectHome.tsx:63`) | 1 |
| People or Settings | a repository | "Repositories" tab, then card | 2 |
| a repository | People or Settings | breadcrumb project name, then tab | 2 |
| a repository | another repository | breadcrumb project name, then card (no repository switcher) | 2 |
| Ask / Guide / History | each other | repository tabs (`RepoPage.tsx:114`) | 1 |
| any project page | the list of projects | there is none: the "Projects" crumb goes to `/`, which redirects into the last project (`Home.tsx:24-28`) | n/a |
| a file in Guide | its code | opens the file pane and switches to the Ask tab (`RepoPage.tsx:61-65`) | 1 |

### 1.3 Click counts for the five most common jobs

Assumptions: signed in, desktop 1280 px or wider, the person lands on `/` and is sent to their last project, the repository is already synced, typing is not counted, Enter in the question box is counted as a key press, not a click.

| Job | Path today | Clicks | Notes |
|---|---|---|---|
| Ask a question about one folder | repository card; folder checkbox in the tree; click the question box; type; Enter | 3 clicks + Enter | +1 per level of nested folder (chevron). Below 1180 px the tree is a drawer: +2 (open, close). If not synced: +1 Sync and a 1 to 2 minute wait. From another project: +1. |
| See who changed a file | no direct path. Repository card; question box; type "who changed src/x.py"; Enter; then in the evidence pane open "History" on the card | 3 clicks + Enter | Opening the file with the arrow in the tree (`ScopeTree.tsx:133`) shows code, imports, used-by and notes but no authors (`FilePane.tsx:87-107`). The History tab is per branch and filters by person, not by file. |
| Add a teammate | People tab; click the username box; type; (optional "Check this username"); "Add to project" | 3 (4 with the check) | From a repository page: +1 (breadcrumb to the project) = 4. The form is the second column, so on a phone it sits below the whole list (`globals.css:318`). |
| Link a repository | "Add a repository" button; click the address box; type; "Link for viewing" | 3 | The button leaves the page for Settings (`ProjectHome.tsx:61`). With a connected GitHub: select + "Link repository" = 3. Not connected: +1 and a round trip through Account and GitHub. From a repository page: +1. The new repository opens unsynced: +1 Sync. |
| Sync a branch | "Sync" in the repository header | 1 | Another branch: pick it in the branch select (1), then Sync (2). From project home: +1. Best-designed of the five. People without the `sync_repository` permission see no button and no reason (`RepoPage.tsx:107`). |

---

## 2 Findings

Where a path has no line number the finding is about the file as a whole. "Estimated" means worked out from the CSS, not measured.

| id | pri | where | problem | fix |
|---|---|---|---|---|
| F01 | P0 | `app/layout.tsx:17-20` | One static title for every route (`metadata.title = "DevHive"`); no page sets its own (grep for `generateMetadata`, `document.title`: none). Browser tabs, history and screen readers cannot tell Ask from People. WCAG 2.4.2 Page Titled is Level A. | Title template `%s · DevHive` and a per-page title ("Ask · owner/repo", "People", "Account"). The `page.tsx` wrappers are server components, so `metadata` works for static pages; use a small client title hook for repo-specific names. |
| F02 | P1 | `components/shell/AppShell.tsx:87`, `components/shell/Home.tsx:24-28` | The "Projects" crumb links to `/`, which redirects straight back into the last project. There is no list of projects; the only way to switch is the sidebar, which collapses to initials on Ask and is a strip on phones. A link named "Projects" that goes nowhere new. | Replace the sidebar and crumb with a workspace switcher in the header (list, "New workspace"). |
| F03 | P1 | `AppShell.tsx:81-95`, `RepoPage.tsx:87-117`, `MemoryWorkspace.tsx:265-277` | Ask is under four stacked bands before the first message: top bar (56 px), repository header (title, branch, sync), tab row, and an Ask header whose main content is a sentence ("AI answers are off. Add a Groq or Gemini key on your Account page"). About 215 px of an 850 px screen, about 25% (read off `screens/04-answer.png`). DESIGN.md says the chat header is "one line of 48 px". | One header row: logo, context (workspace / repository / branch / sync), page nav, utilities. Delete `ask__head`; move the AI state into the composer hint line. |
| F04 | P1 | `ProjectFrame.tsx:52-55`, `RepoPage.tsx:114-117`, `SettingsPage.tsx:208-211` | Three levels of tabs with the same `.tabs` look and different meanings: workspace sections, repository views, settings sections. A person cannot tell which level they are on or what "up" is. | Page navigation in the header only. Sub-sections become anchors or drawer items. |
| F05 | P1 | `ProjectHome.tsx:51,61`, `SettingsPage.tsx:14,212` | Adding a repository, the most important setup job, is hidden under Settings, and the word "Repositories" means the list in one tab and the add form in another. The button label "Link for viewing" (`SettingsPage.tsx:65`) suggests read-only although it is the main link path. | Put "Add repository" in the Overview drawer and as the empty-state action. Label it "Link by address". |
| F06 | P1 | `MemoryWorkspace.tsx:85`, `RepoPage.tsx:121` | The conversation is `useState`. Going to People, Account, or reloading discards every question and answer; changing branch resets it on purpose (`key=` on `RepoPage.tsx:122`). There is no list of past questions, although the backend caches answers. | Keep a per-repository, per-branch history (server side if the backend can, `localStorage` as a fallback) and list it as "Recent questions" in the Ask drawer. |
| F07 | P1 | `components/repo/FilePane.tsx:87-107`, `HistoryView.tsx:131-140` | No direct way to see who changed a file. The file pane has imports, used-by and notes but no authors or history; the History tab is branch-wide. The only route is to ask a question and read the evidence card (`KnowledgePane.tsx:58-67`). | Add a "History" section to the file pane (the data already comes with evidence cards) and a file filter in History. |
| F08 | P1 | `HistoryView.tsx:131-140`, `RepoPage.tsx:14` | "History" is two things: a read-only record (who changed what, activity, commits) and git writes (open or merge a pull request, create a branch, add a permanent commit note). The name promises the first and hides the second. | History page body = the record. Pull requests, new branch and commit notes become labelled drawer groups, shown only to people who can use them. |
| F09 | P1 | `RepoPage.tsx:128-130`, `app/pages.css:78` | The file pane is `position: fixed`, up to 780 px wide, and is rendered whatever tab is active. Open a file in Ask, switch to Guide or History, and it still covers the right of the screen. It has no address, so no deep link and no Back. Its own comment says "not a modal", yet it covers the evidence pane. | Render it only on Ask, or make it a `?file=` view with a proper close and Back behaviour. |
| F10 | P1 (unverified) | `app/ask.css:188-196` | At 700 px and below the Ask area is `calc(100dvh - 130px)`. The chrome above it on a phone is the sidebar strip, the top bar (it wraps), the repository header (wraps) and the tab row: roughly 300 px by my reading of the CSS (estimated). The composer would then sit below the fold, with the page and the thread both scrolling. `screens/10-mobile.png` caught only a loading state, so this was never seen. | Measure at 390x844 with `scripts/ui-audit/measure.mjs`. The one-row header in F03 removes most of the problem. |
| F11 | P2 | `AppShell.tsx:68-72`, `globals.css:129,340,365` | The only "create project" form is in the sidebar. It is hidden in the rail (Ask and anything below 1024 px) and the toggle that opens it is hidden below 700 px. On a phone with at least one project there is no way to create another. | Put "New workspace" in the switcher menu. |
| F12 | P2 | `AppShell.tsx:45-47` | The sidebar width depends on the route (auto rail on Ask only). Moving between Ask and Guide re-lays out the whole page. | Drop the sidebar (F02). |
| F13 | P2 | `AppShell.tsx:27-33` | On a repository page the last crumb says "Repository", not the repository's name; the name appears only in the h1 below. | Repository switcher in the context bar. |
| F14 | P2 | `RepoPage.tsx:49,84,106` | The sync status is `role="status"` and its text changes every minute ("Indexed 3 minutes ago" to "4 minutes ago") because of the 60 s re-render. Screen readers announce it every minute. | Keep the relative time out of the live region; announce only real state changes (Syncing, Done, Needs re-sync). |
| F15 | P2 | `app/` (no `error.tsx`, `not-found.tsx`, `loading.tsx`), `app/(app)/layout.tsx:22` | Unknown addresses and render errors show the framework's default page with no shell or way back. The layout uses `Suspense fallback={null}`, so first paint can be blank. | Add the three files with the same shell, a plain message and a link home. |
| F16 | P2 | `PeoplePage.tsx:204-235`, `globals.css:318` | The main action, "Add someone", is the right column; at 1080 px and below it falls under the entire list and the "Waiting to join" list. | Make it a drawer feature, and also a visible "Add person" button at the top of the page. |
| F17 | P2 | `SettingsPage.tsx:83-158`, `PeoplePage.tsx:97` | Roles are created and edited in Settings but only used in People; the Roles panel text sends you to People (`SettingsPage.tsx:125`). Branch rules are a second, separate concept on the same screen. | Roles and branch rules move into People (drawer). |
| F18 | P2 | `AiSettings.tsx:64-81`, `SettingsPage.tsx:160-181`, `MemoryWorkspace.tsx:114-121,266-268` | AI is configured in three places: keys on Account, usage and daily allowance in project Settings, status in the Ask header. `/auth/ai` is fetched separately by `AiSettings.tsx:69` and `MemoryWorkspace.tsx:115`. | One `useAi()` source; keys stay on Account; usage moves to Overview; Ask shows one line in the composer. |
| F19 | P2 | `ProjectHome.tsx:40-45,62-67` | Repository cards show no sync state, branch or last-indexed time, so a person cannot see which repositories are ready to ask. The checklist's "Sync it" checks only the first repository. | Show state on each card (Not synced / Indexed 5 min ago / Needs re-sync); one cheap list endpoint or a parallel fetch. |
| F20 | P2 | `GuideView.tsx:87-89`, `RepoPage.tsx:61-65` | The Guide text says a "Start here" file "opens beside the conversation", but the click switches to the Ask tab and drops the person out of the Guide. | Open the file pane in place on Guide (see F09). |
| F21 | P2 | `SettingsPage.tsx` (no remove or rename); backend routes list | A workspace can never be cleaned up: there is no unlink repository, delete workspace, rename, or delete branch rule in the UI, and no such endpoint in `backend/app/routes/projects.py` or `repositories.py`. | Record for the planner as backend plus UI work. |
| F22 | P2 | `frontend/README.md`, `DESIGN.md:46,71,79`, `../UI_AUDIT.md:85,114,120` | Docs describe screens that no longer exist: `Workspace.tsx`, `GroqSettings.tsx`, `FileReview.tsx` (deleted), a "Memory" tab, "Sync memory", "Settings -> People & access" and "Account and sign-in", an Appearance radio group (the Account page now points at the top-bar button: `AccountSettings.tsx:151`). The README says the workspace shows the next scheduled sync; no component renders `next_run` (grep: none). | Rewrite these after the redesign, not before. |
| F23 | P2 | `AppShell.tsx:96` | `main` has `tabIndex={-1}` but nothing moves focus to it, and nothing announces a route change. In a single-page app a screen-reader user hears nothing after pressing a link. | Focus the page heading (or `main`) on navigation and announce the new page title. |
| F24 | P3 | `app/pages.css:15`, `globals.css:342`, `screens/04-answer.png` | Toasts sit at `top: 56px + 12px`, which assumes a 56 px top bar. In the screenshot a toast covers the branch select and sync button; below 700 px the bar wraps and the offset is wrong. | Anchor toasts to the bottom, clear of the composer, or to the header bottom edge with a CSS variable. |
| F25 | P3 | `AppShell.tsx:82` | The menu button has `aria-controls="projects-label"`, which points at a label, not the sidebar; its name "Project list" does not say what it does. | Point it at the drawer's id; name it "Open menu" / "Close menu". |
| F26 | P3 | `MemoryWorkspace.tsx:255-261,358` | The narrow-screen scope drawer is not modal: no `role="dialog"`, background still tabbable (Escape and focus return do work). | Use the new shared drawer with a proper focus rule. |
| F27 | P3 | `MemoryWorkspace.tsx:274,310,352`, `KnowledgePane.tsx:68`, `FilePane.tsx:95`, `HistoryView.tsx:111`, `RepoPage.tsx:108`, `GuideView.tsx:73` | Naming drift. The right pane is "Evidence", "Code, history and sources" and "Show evidence". "Notes" (file), "Commit notes" and "thoughts" (evidence cards) are three words for the team's written context. "Sync", "Sync now" and "Sync main" are one action. The UI says "project", the route says `/w/`, the welcome text says "engineering home". | One word each: Evidence; Notes (with the thing they are attached to); Sync; Workspace or Project (owner to choose). |
| F28 | P3 | `ScopeTree.tsx:133-134`, `RepoPage.tsx:90` | The arrow "↗" means "open this file here" in the tree and "open on GitHub" in the header. | Use a different glyph or the word "Open" for the in-app one. |
| F29 | P3 | `app/login/page.tsx` | A signed-in person can open `/login` and see the sign-in form; nothing redirects them (`(app)/layout.tsx` guards only the other direction). | Redirect when a session exists. |
| F30 | P3 | `app/auth/*/page.tsx` (`forgot-password:28,30`, `reset-password:73,75`, `callback:52`), `login/page.tsx:96` | Inline styles in a code base that otherwise forbids loose values (DESIGN.md "Colours are tokens"). The callback error ends with a bare, unstyled link. | Move into the shared auth classes. |
| F31 | P3 | `SettingsPage.tsx:90,104,126,138`, `PeoplePage.tsx:101` | Role colours are free-choice (`#64748b` default, a colour picker). A minimalist two-colour theme cannot control them, and the colour carries no meaning the name does not. | Drop role colours, or limit them to a short checked palette. |
| F32 | P3 | `types.ts:67-69`; no component reads `next_run`, `enabled`, `embedding_mode` | The weekly auto-sync and the embedding mode are invisible. A person cannot tell whether an index will refresh on its own. | Show "Next automatic sync" in the context bar tooltip or the Overview card. |
| F33 | P3 | backend `memory.py:205` (`/file-chat`), `:316` (`/search`), `repositories.py:437` (`/tree`), `:549` (repository audit) | Backend endpoints with no UI. The README advertises "Ask file memory"; it is gone. | Decide in the register: bring back as "Ask about this file" in the file pane, or retire. |
| F34 | P3 | `HistoryView.tsx:137`, `RepoPage.tsx:107` | Commit notes and Sync disappear for people without the permission, with no explanation. | Show disabled with a one-line reason ("Needs the push permission"). |
| F35 | P3 | `ProjectHome.tsx:26-28`, `RepoPage.tsx:67` | "Ask your first question" is ticked from `localStorage`, per browser: a new device shows it undone. | Derive from the server (any answered question) or drop the step. |
| F36 | P3 | `MemoryWorkspace.tsx:346` | The hint repeats the depth text and the Enter / Shift+Enter note inline; DESIGN.md says that note lives in a tooltip. Small, but the Ask footer is crowded. | Keep only the depth meaning; show the key hint once in the placeholder. |

### What already works and should be kept

- **Address-driven state.** Tab and branch are in the URL and push history, so links open exactly the view and Back steps through it (`RepoPage.tsx:27-28,51-59`).
- **Tabs and links as real links** with `aria-current`, a skip link, a `main` landmark, one h1 per page (checked by `journey.mjs`).
- **The scope tree.** Native checkboxes with an indeterminate state, names that wrap at natural breaks, a path tooltip, counts, and "used in the last answer" markers (`ScopeTree.tsx`). The "Searching: ..." chips in the composer say what a question will cover (`MemoryWorkspace.tsx:327-336`).
- **The depth control** is a proper radio group with one tab stop and plain-word labels (Brief to Deepest) (`MemoryWorkspace.tsx:55-71`, `lib/depth.ts`).
- **Evidence linked to the answer.** Citation chips jump to and flash the card; cards group by folder; a "Cancel" exists for the long job.
- **Honest AI status.** Every fallback has a sentence saying what the person is looking at (`MemoryWorkspace.tsx:26-39`).
- **Safe destructive flows.** Merge, remove, leave and disconnect ask first, start on the safe button and return focus (`PeoplePage.tsx`, `AccountSettings.tsx`, `HistoryView.tsx`). The last sign-in method cannot be removed.
- **Add people by GitHub name** with a lookup and "people around your repositories" suggestions.
- **The theme machinery:** a blocking boot script with no flash, "match system" that follows the OS live, tokens everywhere, `prefers-reduced-motion`, 24 px minimum and 44 px touch targets, and a measured audit with scripts (`scripts/ui-audit/*`). Keep all of it.
- **The hand-over document** (copy / download Markdown) in the Guide.
- **Toasts** with an always-present polite and assertive region; errors persist until closed (`lib/notify.tsx`).

---

## 3 Theme, logo and contrast

### 3.1 Everything that must change to switch the theme and the logo

Good news first: colour is almost entirely tokens. There are 34 uses of `var(--accent)`, 14 of `--accent-ink`, 10 of `--accent-soft`, 7 of `--accent-solid`; no `.tsx` file names a colour.

| # | Place | What to change |
|---|---|---|
| 1 | `app/globals.css:13,19` (light) and `:41-42` (dark) | The accent family: `--accent`, `--accent-hover` (unused, see 5.1), `--accent-soft`, `--accent-line`, `--accent-ink`, `--accent-solid`, `--accent-solid-hover`, `--on-accent`. |
| 2 | `globals.css:8-9,38-39` | The neutrals are warm grey in light (`#f5f5f1`, `#ecece6`, `#e1e1da`) and blue-grey in dark (`#121417`). For a white and cyan-green look they should be cool-tinted: paper, sunken, hover, line, line-strong, control-line. |
| 3 | `globals.css:21,46` | File-tree icon colours: `--icon-folder: #4d6aa8` (blue), `--icon-python: #2d6590`, `--icon-config: #6b4fa8` (purple), `--icon-script: #8a5300`. Four hues in a two-colour theme; use one accent tone and neutrals. |
| 4 | `globals.css:15,20` | `--ok` `#17714a` is within 1.10:1 of the teal accent (computed), so "good" and "link" are the same colour at small sizes. State already comes with words (DESIGN.md rule 4), but check every green: `.state-on`, `.audit-status`, `.checklist li.done`, `.plus`, `.outline-tag--code`, `.scope-row__hit`. Give each an icon or text, or move OK to a different hue. |
| 5 | `globals.css:22,47` | `--code-edge`, `--overlay`, `--shadow-drawer` use blue-black `#1b1f24`. |
| 6 | Hard-coded hex outside the token blocks: 27 literals, 19 distinct, in `globals.css` and `insight.css` | `globals.css:224-228` (sign-in example code), `:293-304` (code view), `insight.css:7-12` (code toolbar buttons and marked lines), `insight.css:27` (`.md pre`). Neutral greys, plus two blues that clash: `.code-file-dot #7ea2ee` (`globals.css:296`) and the toolbar focus outline `#9db8ee` (`insight.css:9`). Add `--code-*` tokens (background, text, toolbar, gutter, marked line, focus) for both themes and replace all 27. |
| 7 | `components/CodeView.tsx:22-27` | Prism uses `themes.vsDark` with a `LIFT` map that raises six VS Code colours to 4.5:1. Keywords and types are blue. If light-theme code panels become light, this needs a light Prism theme with the same kind of checked colours. |
| 8 | `components/Brand.tsx` | The mark is a hexagon ("hive cell"). Replace `BrandMark` with the tree. It is drawn with `currentColor` and coloured by `.brand svg { color: var(--accent) }` (`globals.css:101`), so one path change updates all four users: `AppShell.tsx:60`, `login/page.tsx:69`, `forgot-password/page.tsx:30`, `reset-password/page.tsx:75`. |
| 9 | `app/icon.svg` | Blue `#4475f5` rounded square with a white "D". Next serves it as the favicon. Replace with the tree. It must read at 16 px: one trunk and two or three canopy shapes, no fine detail. Add `apple-icon` and a `viewport.themeColor` for both schemes (`layout.tsx` has none). |
| 10 | `components/ProviderIcons.tsx:11-14` | Google's four brand colours. Leave them; they are the provider's own. `GitHubMark` and `KeyMark` use `currentColor` and follow the theme. |
| 11 | `components/project/SettingsPage.tsx:90,104` | Default role colour `#64748b` (user data, see F31). |
| 12 | Docs: `DESIGN.md` (token table lines 24-40, rule 3 and 4 text, "Two blues, on purpose") and `../UI_AUDIT.md` ("one blue") | Rewrite the colour rules and table with the new values. |
| 13 | `scripts/ui-audit/` | Contains no colour literals, but `journey.mjs` hard-codes labels and class names the redesign will change (`"Repository views"`, `"Settings sections"`, `.toast--ok`, `.memory-answer`, `.empty-welcome`, `.checklist`, button names such as "Sync now", "Download hand-over document", "Add to project"). Update it in the same change or the journey will fail for reasons that are not regressions. |
| 14 | Anything using `--accent` for meaning in `.tsx` | None: no component references a colour; `style={{}}` is used only for sizes, role colours and CSS variables. |

### 3.2 What a cyan-green accent has to reach

WCAG 2.2 rules that apply, and the numbers each pair must meet:

| Use | Rule | Minimum |
|---|---|---|
| Body, link and small button text | 1.4.3 Contrast (Minimum) | 4.5:1 against the surface it sits on (white, paper, hover tint, and the accent-soft tint for selected rows) |
| Large text (24 px, or 18.66 px bold) | 1.4.3 | 3:1 |
| Control borders, checkbox and radio edges, input borders | 1.4.11 Non-text Contrast | 3:1 against the adjacent colour |
| Focus ring | 2.4.7 and 1.4.11 | visible and 3:1 against what it touches; `outline-offset: 2px` puts it on the page surface, so measure it against paper and surface |
| Text on a filled accent button | 1.4.3 | 4.5:1 for `--on-accent` on `--accent-solid` and on the hover fill |
| Logo mark, icons that carry meaning | 1.4.11 | 3:1 (the logo is exempt as a logotype, but keep it) |
| Disabled controls | exempt | the code uses `opacity: .55` (`globals.css:55`) |

Other 2.2 points to keep: target size 24 px (already measured, 2.5.8), Focus Not Obscured (2.4.11, new in 2.2: a sticky header or the docked drawer must not hide the focused control; the fixed file pane in F09 can).

### 3.3 The bright cyan-green you would expect does not pass

| Colour | On white | Verdict |
|---|---|---|
| `#2dd4bf` (teal-300) | 1.86 | fails even 3:1 |
| `#14b8a6` (teal-500) | 2.49 | fails 3:1 |
| `#0d9488` (teal-600) | 3.74 | passes 3:1 only (borders, graphics); white text on it is 3.74, fails 4.5 |
| about 27% lightness at 90% saturation, any hue from 160 to 186 | 4.53 to 4.65 | the darkest-allowed region for white text; this is where candidates must sit |

So the light theme needs a deep teal (lightness about 25% to 28%). Bright cyan-green belongs only in the dark theme.

### 3.4 Three candidates, computed

Relative luminance and ratios by the WCAG formula (script in the scratchpad: `contrast.mjs`, `contrast2.mjs`, `c3.mjs`). Shared neutrals for all three:

- Light: paper `#f4f8f7`, surface `#ffffff`, ink `#14201f` (15.62 on paper), muted `#4f5f5c` (6.72 on white, 6.28 on paper), control border `#6f8480` (3.97 on white, 3.71 on paper).
- Dark: paper `#0f1514`, surface `#151c1b`, ink `#e6efed` (15.76 on paper), muted `#98aaa6` (7.11 on surface), control border `#7f9490` (5.39 on surface, 5.75 on paper).

**Light theme**

| Candidate | `--accent` / `--accent-solid` | hover `--accent-solid-hover` | `--accent-soft` | `--accent-ink` |
|---|---|---|---|---|
| 1 Sea green | `#0a7b5f` | `#075e49` | `#e2f4ee` | `#075e49` |
| **2 Teal (recommended)** | `#0f766e` | `#0b5f58` | `#e3f3f0` | `#0b5f58` |
| 3 Cyan-teal | `#0a7686` | `#075a67` | `#e0f3f6` | `#075a67` |

| Pair | 1 Sea green | 2 Teal | 3 Cyan-teal | Needs |
|---|---|---|---|---|
| accent text on white | 5.24 | 5.47 | 5.32 | 4.5 |
| accent text on paper `#f4f8f7` | 4.89 | 5.11 | 4.97 | 4.5 |
| accent text on its soft tint | 4.59 | 4.78 | 4.64 | 4.5 |
| accent-ink text on its soft tint (selected rows) | 6.80 | 6.57 | 6.87 | 4.5 |
| white text on solid button | 5.24 | 5.47 | 5.32 | 4.5 |
| white text on hover fill | 7.76 | 7.52 | 7.87 | 4.5 |
| accent as focus ring on white / paper | 5.24 / 4.89 | 5.47 / 5.11 | 5.32 / 4.97 | 3.0 |
| accent as logo or icon on white | 5.24 | 5.47 | 5.32 | 3.0 |

No separate ring token is needed: `--accent` itself clears 3:1 with a wide margin. Accent text on the soft tint is only 4.59 to 4.78, so any text on a selected row must use `--accent-ink` (the code already does: `globals.css:111,150`).

**Dark theme**

| Candidate | `--accent` (text, ring) | `--accent-solid` | `--on-accent` | `--accent-soft` | `--accent-ink` / hover |
|---|---|---|---|---|---|
| 1 Sea green | `#3fd6a8` | `#3fd6a8` | `#03211a` | `#10312a` | `#7be9c6` |
| **2 Teal (recommended)** | `#2dd4bf` | `#2dd4bf` | `#04201c` | `#10312d` | `#5eead4` |
| 3 Cyan-teal | `#3cd0e6` | `#3cd0e6` | `#03202a` | `#0f2f36` | `#7be3f2` |

| Pair | 1 Sea green | 2 Teal | 3 Cyan-teal | Needs |
|---|---|---|---|---|
| accent text on surface `#151c1b` | 9.39 | 9.29 | 9.36 | 4.5 |
| accent text on paper `#0f1514` | 10.02 | 9.92 | 9.98 | 4.5 |
| accent text on its soft tint | 7.62 | 7.52 | 7.67 | 4.5 |
| accent-ink on soft tint | 9.58 | 9.47 | 9.53 | 4.5 |
| `--on-accent` on solid fill | 9.22 | 9.18 | 9.13 | 4.5 |
| `--on-accent` on hover fill (`--accent-ink`) | 10.83 | 11.56 | 11.34 | 4.5 |
| accent as focus ring on surface | 9.39 | 9.29 | 9.36 | 3.0 |

Two more checks for candidate 2 in dark: teal `#2dd4bf` on the hover tint `#222c2a` is 7.72; muted `#98aaa6` on sunken `#1d2625` is 6.37; control border `#7f9490` on the soft tint `#10312d` is 4.36 (needs 3.0).

**Two traps found while computing**

- A dark-theme button with the same deep fill as the light theme (`#0f766e` with white text, 5.47) passes for text but the fill against the dark surface is only 3.16: the button edge nearly vanishes. The bright fill with dark text above (9.18) avoids that. This reverses DESIGN.md's "two blues" rule (a darker fill with white text in dark); decide it once.
- A tempting "brighter cyan-green" dark solid (`#0f9d8a` with white text) is 3.38: fails. White text needs a fill no lighter than about 27% lightness; a bright fill needs dark text.

Light-theme neutral checks for candidate 2: link text on the hover tint `#eef5f3` is 4.95; muted on the hover tint 6.08; muted on sunken `#e8f0ee` 5.80; control border on sunken 3.43. These are enough. The risk to watch is `--ok` `#17714a` against teal (1.10 apart, see 3.1 item 4).

**Recommendation.** Candidate 2 (teal). It has the largest margin on the tightest pair (accent on soft: 4.78) and the most neutral hue between green and cyan. Use candidate 1 if "green" should lead, candidate 3 if "cyan" should lead. All three keep the existing rule that every text pair is 4.5:1 and every control border 3:1.

### 3.5 The tree logo

- Two or three stacked canopy shapes on one trunk, or a trunk that forks into branches (a quiet nod to git branches). One colour (`currentColor`), no outline weight below 2 px at 24 px.
- Draw on a 24 x 24 grid like the current mark; keep `aria-hidden` and the "DevHive" text beside it.
- The favicon needs its own simplified version: at 16 px only the silhouette survives.
- Open question: the name "DevHive" and a tree do not say the same thing (see section 6).

---

## 4 Proposed page map and drawer features

### 4.1 Shape

```
HEADER (one row, always visible)
  [tree] DevHive | Workspace v / Repository v / Branch v · "Synced 5 min ago" [Sync] | Overview  Ask  Guide  History  People | theme · avatar menu (Account, Sign out)
DRAWER (left, per page; features only)
PAGE BODY
```

- **Pages in the header nav** (workspace and repository pages): Overview, Ask, Guide, History, People. Five items; they fit on a phone as a scrollable row or a menu.
- **Context bar** replaces the sidebar, the breadcrumb and the repository header. Workspace and repository switchers live here. Branch and sync live here because they apply to Ask, Guide and History equally (today they sit only in the Ask-page header, F03). On Overview and People only the workspace shows.
- **Account** is global, not a workspace page: it lives in the avatar menu (Account page: sign-in methods, AI keys, theme, sign out).
- **Drawer** = features of the current page, not navigation between pages. Docked and open by default on Ask (the scope tree is used for most questions); closed by default on the other pages; an overlay with a proper focus rule below 1180 px. The open/closed choice is remembered per page.
- **Settings stops being a page.** Its four sections each belong to one page (table below). That removes a whole tab level and the "Repositories" naming clash (F05, F17).

### 4.2 Pages

| Page (header label) | The one unique part it represents | Body | Drawer features | Who uses it, how often (judged, not measured) |
|---|---|---|---|---|
| **Overview** `/w/:id` | The workspace and its repositories: what is linked, what is ready | Repository cards with state (Not synced / Indexed 5 min ago / Needs re-sync), the "Get started" checklist until done | Add repository (link by address, from GitHub, create); AI usage today; checklist | Owner and Admin at setup and now and then; everyone lands here first. Low frequency, high first-run importance. |
| **Ask** `/w/:id/r/:repo/ask` | Asking the code a question and checking the evidence | Conversation and Evidence (one splitter, two panes) | Where to look (scope tree, filter, whole repository); Recent questions (new, see F06); Examples. Depth stays in the composer because it is a per-question choice. | Everyone; the daily job. Highest frequency, so the drawer is docked open here. |
| **Guide** `/w/:id/r/:repo/guide` | Understanding the code: what it is, where to start, what each folder is for | Overview, Start here, Folder map | Contents (jump links); Export hand-over (Copy Markdown, Download); Refresh guide (Sync) | New joiners and anyone handing work over. Moderate; the export is high value for knowledge transfer. |
| **History** `/w/:id/r/:repo/history` | How the code changed and why: who, when, what | Who changed what, branch activity, commits (read-only) | Filters (person, activity type, this branch only); Commit notes (add the permanent "why"); Pull requests; New branch (permission-gated); file history lookup (new, F07) | Everyone reads; few write. Read often, write rarely. |
| **People** `/w/:id/people` | Who has access and what they may do | List, waiting to join | Add someone (with lookup and suggestions); Roles; Branch rules; Audit log (owner only) | Owner and Admin, occasionally. Members and viewers see the list only, so the drawer is hidden for them (no "Who can add people?" box). |

Routes keep their shape so links survive: `/w/:id` and `/w/:id/people` unchanged; `/w/:id/r/:repo?tab=guide` becomes `/w/:id/r/:repo/guide` (keep a redirect for the old `?tab=`); `?branch=` stays a query on all three repository pages; `/w/:id/settings` redirects to Overview or People by `?section=`. An opened file becomes `?file=path` (F09).

### 4.3 Where each current feature goes

| Current feature (where it is now) | Action | New home | Why |
|---|---|---|---|
| Sidebar project list + create form | Move | Workspace switcher (header) | One place, works on a phone, fixes F02 and F11 |
| Breadcrumb | Remove | Context bar | It duplicates the switchers and says "Repository" (F13) |
| Repository header: branch select, sync pill and button | Move | Context bar | Applies to three pages |
| Three tab levels | Remove | Header nav plus drawer | F04 |
| Ask header band (AI status, Where to look, pane switch) | Remove | AI line to the composer; Where to look is the drawer; pane switch stays for phones inside the page | F03 |
| Scope tree | Move | Ask drawer | Feature of Ask, high use |
| Settings > Repositories (add) | Move | Overview drawer | F05 |
| Settings > Roles and branch rules | Move and merge | People drawer | F17 |
| Settings > AI usage | Move | Overview drawer | A workspace health number; low use |
| Settings > Audit log | Move | People drawer (owner only) | It is "who did what" |
| Account > AI keys | Keep | Account | Per person |
| Ask header "AI answers are on (Groq + Gemini, ...)" | Merge | One line in the composer, from the shared `useAi()` | F18 |
| History > Pull requests, New branch | Move | History drawer, gated by permission | Rare, write actions (F08); candidate to remove if the owner prefers GitHub for this (section 6) |
| History > Commit notes (write) | Move | History drawer | Same |
| File notes (file pane) vs commit notes vs "thoughts" | Merge in wording | "Notes", each shown with what it is attached to | F27 |
| Getting-started checklist | Keep, inline until done | Overview body | Time-boxed, not a feature |
| Role colours | Remove | n/a | F31 |
| Hand-over export | Keep | Guide drawer | Distinct, valuable |
| Theme button | Move | Avatar menu (or keep as icon in the header) | Utility, not navigation |
| Sign out (sidebar icon, Account row) | Merge | Avatar menu; the Account row stays | Two copies |
| `?tab=` | Replace | Real paths | Cleaner links, per-page titles |

Features to add that the analysis shows are missing: per-page titles (F01), error and not-found pages (F15), saved conversations (F06), file-level history (F07), repository state on cards (F19), remove and rename repository or workspace (F21), "next automatic sync" (F32).

---

## 5 CSS and component debt

### 5.1 Unused CSS, tokens and rules

Method: a script reads every `.css` selector and every string, template and nested string in the `.ts` and `.tsx` files, and reports class names with no match. A first pass was too generous (a path like `/sync-schedule` matched the class name); the second pass only counts tokens inside quotes or template text that look like class names. Dynamic names built with `${}` are reported by the script as unused and checked by hand.

Class names in the CSS: 279. After the hand check, **6 groups of dead rules** (listed below), plus a few classes that only look unused because they are built at run time.

| Selector | Where | Why it is dead |
|---|---|---|
| `.sync-schedule` (3 rules and a media override) | `globals.css:183-186`, `:349-350` | The sync-schedule box was removed; only the CSS is left. The `/sync-schedule` API is still used for status. |
| `.memory-answer.thinking` (3 rules), `@keyframes blink` | `insight.css:45-49` (script numbering; file-relative) and the `reduced-motion` line that mentions it | No component sets `thinking`. |
| `@keyframes shimmer` | `insight.css:51` (file-relative) | Not referenced. |
| `.tabs button`, `.tabs button:hover`, `.tabs button.selected`, `.tabs button:focus-visible` | `globals.css:148-151` | Tabs are `<Link>` now (`ProjectFrame.tsx:53`, `RepoPage.tsx:115`, `SettingsPage.tsx:209`); the `.tabs a` rules in `pages.css:5-7` replaced them. |
| `.repo-card.selected` | `globals.css:173` | Cards are links and never get `selected`. |
| `.message button`, `.main-area--fill .message` | `globals.css:209`, `ask.css:7` | No `.message` contains a button; `.message` is not rendered in the Ask view. |
| `.scope-check--all`, `.scope-check--some`, `.toast--ok`, `.toast--error`, `.ask--drawer`, `.depth__opt--on`, `.main-area--fill`, `.memory-main`, `.sync-pill--stale` | various | Used, built dynamically (`scope-check--${state}`, `toast--${tone}`, conditional strings). Not dead. |
| 11 classes used in `.tsx` with no CSS | `team-card`, `outline-card`, `kgroup--outline`, `kgroup--notes`, `insight-path`, `memory-status--job`, `guide__overview`, `file-icon` (base), `sidebar-toggle` (only a media rule), two dynamic prefixes | Harmless hooks; remove or give them a rule when the markup is rebuilt. |

**Unused custom properties** (defined, never read with `var()`): `--white`, `--accent-hover`, `--blue`, `--green`, `--select`, `--select-line`, `--select-ink` (7 of 66). Delete them in the token rewrite.

**Other debt**

- Total 795 lines: `globals.css` 365, `ask.css` 197, `pages.css` 131, `insight.css` 102. All four are loaded on every route, including `/login` (`app/layout.tsx:4-7`).
- Seven different width breakpoints: 700, 900, 960, 1050, 1080, 1179 in CSS and 1024 in `AppShell.tsx:17`. Four different layout modes for Ask (3 panes, scope drawer, one pane at a time, phone height hack). The drawer redesign removes two of them.
- Three `!important` (`globals.css:127`), all for the rail.
- Hard-coded hex: 27 literals (section 3.1 item 6).

### 5.2 Duplicate rules across the four files

Selectors that appear in more than one file (media-query overrides in the same file are normal and omitted):

| Selector | Locations | Verdict |
|---|---|---|
| `.insight` | `ask.css:147` and `insight.css:58` | Exact duplicate (`padding` and `gap` repeated). Delete the `ask.css` one. |
| `.scope-row__open` | `pages.css:74` and `pages.css:127` (same file, set twice, with `opacity: .55`) | Merge. |
| `.scope-row__body` | `ask.css:49` and `pages.css:124` | Split across files for one component. |
| `.ask__head` | `ask.css:97`, `pages.css:119` (the `gap`), `ask.css:185` | Split. Goes away with F03. |
| `.crumb` | `globals.css:139`, `pages.css:11` | Split. Goes away with the breadcrumb. |
| `.role-pill` | `globals.css:194`, `pages.css:54` | Split (the border is added later). |
| `.code-toolbar strong`, `.code-line`, `.code-line code` | `globals.css:295,300,303` and `insight.css:5,10,13` | Code-viewer rules split across two files. Put in one `code.css`. |
| `.checklist li`, `.repo-head__controls`, `.sync-pill` | `pages.css` (base and its own media block) | Fine. |

The file split follows when things were added ("Screens added with the route-based layout" in `pages.css:1`), not what they are. For the rebuild, split by role: tokens, base, components (buttons, forms, panels), shell (header, drawer), one file per page, code viewer.

### 5.3 Dead or near-duplicate code in components and lib

Dead:

- `lib/query.ts:14` `readableDate` is never used.
- `types.ts:7-9` `Member` and `Invitation` (the old members and invitations model) are not imported anywhere; `Person` and `PendingPerson` replaced them.
- Backend routes `/projects/{id}/members` and `/invitations` and the legacy `/auth/llm` and `PUT /auth/github` are not called by the front end (`api()` call list). Not a front-end issue; for the register.
- No whole component is dead: every file in `components/` is imported at least once. (`BrandMark` is exported but only used inside `Brand.tsx`.)

Near-duplicates (each one is a small shared helper or hook waiting to exist):

| Pattern | Copies | Where |
|---|---|---|
| `message(error, fallback)` helper | 4 | `HistoryView.tsx:10`, `FilePane.tsx:11`, `GitHubActivity.tsx:12`, `lib/useRepo.ts:10`; the same `error instanceof Error ? ...` inline in about 10 more places |
| "load, show spinner, show error, Try again" with an `attempt` counter | 4 | `GuideView.tsx:34`, `FilePane.tsx:30`, `SettingsPage.tsx:164` (Usage), `HistoryView.tsx:91` (CommitNotes) |
| Spinner paragraph `<p className="muted" role="status"><span className="spinner" .../> Loading...</p>` | about 12 | most components |
| Initial-letter avatar `<span className="avatar avatar-small">{x.slice(0,1).toUpperCase()}</span>` | 4 | `KnowledgePane.tsx:79`, `GitHubActivity.tsx:79`, `FilePane.tsx:97`, `PeoplePage.tsx:18` (the one that also does photos) |
| Copy the sign-in link | 2 | `PeoplePage.tsx:125-128` and `:185-188` |
| Date formatting | 4 | `shortDate` (`KnowledgePane.tsx:12`), `when` (`GitHubActivity.tsx:11`), `indexedAgo` (`RepoPage.tsx:18`), inline `toLocaleDateString` in `FilePane.tsx:98` and `GuideView.tsx:21`; plus the unused `readableDate` |
| Create-project form and handler | 2 | `AppShell.tsx:51-55,68-72` and `Home.tsx:31-44` |
| Provider names and help text | 2 | `PROVIDER_NAME` (`MemoryWorkspace.tsx:24`) and `HELP` (`AiSettings.tsx:7`) |
| `MemoryWorkspace.tsx` itself | 360 lines | job polling, depth control, composer, scope chips, drawer and pane state in one component; `DepthControl` (`:55-71`) and the job polling (`:187-221`) can be split out |

### 5.4 State duplicated between providers and components

| State | Held in | Also held or re-fetched in | Cost |
|---|---|---|---|
| The current project | `AppContext.projects` (`AppShell.tsx:104-111`) | `ProjectContext.project` (`ProjectFrame.tsx:21-25` fetches `/projects/{id}` again on each project change) | Two copies of name and permissions; they can disagree after a change. |
| The current repository | `ProjectContext.repositories` | `useRepo` fetches `/repositories/{id}` again (`lib/useRepo.ts:37`) | A second request and a second copy. |
| Who is in the workspace | `PeoplePage.tsx:156` | `ProjectHome.tsx:39` (only to tick a checklist step) | Fetched twice, unshared. |
| AI provider status | `MemoryWorkspace.tsx:115` | `AiSettings.tsx:69` | Fetched twice; changes on Account do not reach Ask until it remounts. |
| "Last project" and "asked" flags | `localStorage` keys `devhive_last_project` (3 files: `ProjectFrame.tsx:26`, `Home.tsx:8`, `PeoplePage.tsx:85`) and `devhive_asked_<id>` (2 files) | n/a | Keys spelled out in five places, no wrapper. |
| "Something changed, refetch" | `useRepo.version` counter passed down as a prop (`RepoPage.tsx:134,139`) | n/a | A hand-made event bus; a shared repository context would remove the prop drilling. |
| Branch | the URL (good) | `useRepo` reads it; `GitHubActivity` and `HistoryView` take it as props | Fine, but the context bar needs it too: put branch in one repository context. |

Suggested end state: one `WorkspaceContext` (project, repositories, roles, people summary, permissions), one `RepositoryContext` (repo, branch, branches, access, scope tree, sync schedule, version), one `useAi()`; a small `useLoad(fn, deps)` hook that returns data, loading, error and retry; one `storage` wrapper for the keys above.

---

## 6 Open questions

1. **Word for the container: "workspace" or "project"?** The UI says Project ("Projects", "Create project"); the route and the brief say workspace (`/w/`). Pick one before the copy is rewritten.
2. **Name and logo.** A tree does not say "hive". Keep "DevHive" with a tree mark, or rename? (Owner decision; the analysis assumes the name stays.)
3. **Code panels in the light theme.** Today they are dark in both themes (DESIGN.md says so on purpose). A black block on a white minimalist page is the heaviest element on screen. Light panels need a new Prism theme with checked colours (section 3.1 items 6 and 7). Which does the owner want?
4. **Is a Settings page wanted?** The proposal dissolves it into Overview and People. Owners often look for a gear; fallback is a small Settings page holding only Usage and Audit log.
5. **Conversation history.** Persist on the server (backend change) or in the browser (per device, lost on clear)? The answer cache exists; a question log does not (F06).
6. **Branches and pull requests.** Are create-branch, open-PR and merge worth keeping inside DevHive? GitHub does this well; removing them would simplify History and the permission model. If kept, they go in the History drawer.
7. **File-level history.** Does `/file-review` or the evidence payload already carry per-file commits for the file pane, or does it need a backend call? I saw `file.history` on evidence cards (`types.ts:23`) but did not verify the file pane's endpoint.
8. **Role colours** (F31): remove, or keep with a checked palette?
9. **Green state colour vs the teal accent** (3.1 item 4): accept words-and-icons-only for state, or move "ok" to a different hue?
10. **How much phone support?** The current CSS carries a rail, a strip, a drawer and a pane switch for phones, and the Ask height rule is likely wrong (F10, unverified). If phone is secondary, the redesign can drop the pane switch and keep one reading column.
11. **Cross-repository questions.** Ask is per repository; the workspace has several. Should Ask ever span the workspace? It changes where the repository switcher lives.
12. **Audit scripts.** `journey.mjs` and `a11y.mjs` encode today's labels and routes. Update them with the build, and re-run `measure.mjs` in both themes: the 0-failure result in `UI_AUDIT.md` was for the blue theme and says nothing about the new colours until re-measured.
13. **Usage data.** There is none in the front end. If the owner has any (which pages are opened, how often people sync or write notes), it would settle the drawer contents in 4.2, which are judged from the code.
