# 02 Improvement register

Date: 2026-11-22. Stage: decision. Inputs: `00-brief.md` and the three analyst reports (`01-backend-ai-analysis.md`, `01-frontend-ux-analysis.md`, `01-platform-product-analysis.md`). This stage is read-only on code and config. I read no `.env` file, opened no database, ran no server and no test suite. The only extra things I ran were a 10-line contrast calculation (project Python, scratchpad) and plain file reads.

How to read the evidence: `path:line` is a line I read myself in the working tree. VERIFIED means I read the cited code and the claim holds. PARTLY means it holds with a stated difference. NOT VERIFIED means I could not check it and say why. Sizes (S, M, L) are estimates, not measurements: S is up to half a builder-day, M is one to two days, L is three to five days.

Paths are relative to `DevHiveMain/` (backend paths to `DevHiveMain/backend/`, frontend paths to `DevHiveMain/frontend/`).

---

## 1. What DevHive is

### One paragraph (becomes the Overview text and the opening of the workflow documentation)

DevHive is a workspace that remembers why code changed. You sign in, create a workspace, and link one or more GitHub repositories. DevHive reads a branch of each repository: its commits and its code files. It cuts the code into small pieces, turns each piece into a numeric fingerprint, and stores everything in its own database. You then ask questions in plain English, for example "where is the weekly sync scheduled" or "who last changed the login code". DevHive finds the matching code and commits and answers with the code locations, commits and authors it used, so you can check the answer yourself. Some simple questions are answered straight from the stored index with no AI. The rest go to an AI model, which sees only the pieces DevHive selected. The index is a bounded copy: very large repositories are only partly indexed, and DevHive must say so.

### The mental model in five lines

1. **In.** A GitHub repository, linked to a workspace, and the people allowed to see it.
2. **Sync.** DevHive reads the branch: recent commits with their diffs, then up to a fixed number of code files. It cuts files into chunks of about 25 lines, embeds each chunk (MiniLM, 384 numbers), and builds file importance, folder summaries and a reading guide.
3. **Ask.** A question carries a scope (which folders may be used) and a depth (how much effort: Low to Very high). Rules read the question. Keyword search and embedding search are fused, grouped by folder, and trimmed to a character budget.
4. **Out.** Either a direct answer from the index (no AI), or an AI answer whose every claim points at numbered evidence ([S1], [S2]). You see the code windows, commits and authors beside it.
5. **Guard.** Roles and per-repository limits decide who sees what. Answers are cached per commit. Keys are encrypted. Nothing is written to GitHub except by you, on GitHub.

Honest limits to state on the Overview and How it works pages: the index may cover only part of a large repository; AI answers are sent code excerpts by a third-party provider unless a local model answers; sync is a manual or weekly refresh, not live.

---

## 2. Verification table

| # | Claim (source) | Verdict | Evidence (what I read) | Difference or note |
|---|---|---|---|---|
| V1 | Registration takeover (platform S-01) | **VERIFIED** | `routes/auth.py:69-83`: register accepts any email, no verification, sets `password_set=True`. `:122-131`: Google/Supabase sign-in finds the existing row by email and only adds an identity; password and sessions untouched. `:377-386`, `:388-389`: GitHub sign-in does the same with a verified GitHub email. | Attacker registers `victim@x.com` first. When the victim later signs in with Google or GitHub, DevHive reuses the row. The attacker's password and any existing session stay valid, and invitations are claimed on that same sign-in (`:131`, `:389`). Precondition: the victim has no account yet. Not executed; reasoned from the code. |
| V2 | Repository-limited Admin can escape the limit (S-02) | **VERIFIED** | `routes/people.py:267-283`: `update_person` needs only `manage_members`, then `require_can_change` (`permissions.py:85-96`) which blocks the owner and higher roles but not yourself; `all_repositories: true` calls `set_repo_access(..., None)` and lifts the limit (`permissions.py:116-123`). `people.py:82-92` and `:214`: granting repositories is checked only against the workspace, never against the actor's own limit; leaving `repository_ids` out means "all". | Two separate holes: self-lift, and granting wider access than you hold. The legacy `PUT /members` (`projects.py:206-227`) also creates an unlimited member. Not executed. No test covers it (`test_people.py` covers adding repositories only). |
| V3 | Partial index never reported (backend F01) | **VERIFIED** | `BranchSnapshot.partial` is written at `indexing.py:219-229` and returned only in the sync response (`:237-238`, `syncing.py:101`), read only by `frontend/lib/useRepo.ts:78` (a toast). Grep for `partial` in backend and frontend finds no other reader. `/scope-tree` (`repositories.py:489-493`) and the chat result (`memory.py:503-505`) omit it. | `partial` is true when the tree was truncated, when eligible files exceed the cap, or when a selected file could not be read. It does not count files excluded on purpose (too large, binary, vendored). |
| V4 | Alphabetical pick when over the cap (backend F02) | **VERIFIED** | `indexing.py:83-84` sorts each tier by path; `:86` takes the quota from the front; `:88-94` fills the rest in the same order. Importance is computed only after selection (`:207`). | A cap change takes effect only when the head commit moves or a rebuild is forced: `:126` returns the cached snapshot when the head sha is unchanged. Any selection fix needs a version stamp in that comparison (see section 9). |
| V5 | Sync has no lock; double click breaks (F05, S-05) | **VERIFIED (no lock); failure mode reasoned, not run** | `syncing.py:21-101` and `repositories.py:510-524`: no lock, no in-flight state. `known` is read at `syncing.py:33-35`; commits are inserted at `:69-75`; `models.py:197` has a unique key on (repository, branch, sha). `database.py:11-18` sets no SQLite busy timeout. UI guard is per tab only (`RepoPage.tsx:107`, `disabled={syncing}`). | Two syncs of one branch (two people, or a manual sync during the weekly run) race on the unique key or on the SQLite write lock. Expected result: HTTP 500 after the embedding work is done. The summary pass does have a guard (`summaries.py:264-268` per the analyst); sync does not. |
| V6 | "When does X run?" and "Who calls X?" are misrouted (F03) | **VERIFIED** | `query.py:20` `HISTORY_START = ^(who\|when)`; `:56` returns `history` on that match before looking at explain words, which are computed one line earlier (`:55`) and ignored. `query.py:86-89` skips AI for history at Low and Medium. `routes/memory.py:492-497` then builds a commit list and sets `llm_status="not_needed"`. | Needs at least one window in `files` and a non-vague question, which any real code question satisfies. The answer is a list of commits about the matched files, labelled as not needing AI. |
| V7 | One stray citation discards the answer (F10) | **VERIFIED** | `llm.py:348-350`: `_valid` is false if there is no `[S#]` or any label outside range. `:493-494` and `:399-400`, `:443`: a failed check returns `None, "unavailable"`. `_strip_invalid` exists (`:353`) and is used only in the map step (`:417`). Tokens are recorded in `finally` (`:469-470`) even when the answer is thrown away. | Also discarded: an honest "the evidence does not show this" reply, because it carries no citation. The user then sees the extractive fallback and an "unavailable" status. |
| V8 | A local provider with `tpm=0` would serialise calls (backend section 3.3) | **VERIFIED, and worse than stated** | `providers.py:63`: `tokens_ok = sum + estimate <= tpm or not self.window`. With `tpm=0` the first clause is never true, and `window` keeps an entry for 60 s after the call has finished (`:55-56`), not only while it runs. So a second call within a minute waits up to 60 s, and with the default 20 s wait (`:19`, `:144`) returns `rate_limited`. Separately, `retrieval.py:73-76` with `tpm=0` gives `usable=0`, so `completion_tokens` becomes `min(800, 0) = 0`, and `:87-88` falls to the 1,500-character floor; `router.py:79-82` feeds the first route's `tpm` into that. | So a local route placed first would (a) allow about one call a minute, (b) request zero completion tokens, (c) shrink evidence to the floor. All three need a per-provider fix, not just "treat 0 as unlimited". |
| V9 | An empty key would discard every answer (backend 3.3) | **PARTLY** | `providers.py:183`: `key in answer` is true for `""`, so a call with an empty key would be discarded as "unavailable". But `router.py:72` (`if key:`) drops any route whose key is empty before a call is made, so the local route would be silently skipped, never discarded. | Different symptom, same cure: a provider needs a `needs_key=False` flag. New finding: `providers.py:93-94` returns the Gemini key for any provider that is not Groq, so a new local entry would send the Gemini key as a Bearer header to its own URL. That is a key leak if the URL is ever remote. |
| V10 | TurboVec saves nothing (F15) | **VERIFIED** | `rag.py:308-310` compute features and exact cosine for every chunk first; `:311-314` then only blanks the scores of chunks the accelerator did not pick (and only when `backend == "turbovec"` and the corpus is over 3,000, `:26`). `_rank_turbovec` (`:379-403`) additionally loads every chunk of the repository, decodes JSON vectors and builds an index under a global lock. `from turbovec import IdMapIndex` sits inside the function (`:381`), so a missing package is a 500 only for large corpora. One test (`test_flow.py:707`) is skipped unless the package is installed. | The code default is `local` (`config.py:10,56`). `backend/.env.example:3` says `turbovec`; I did not read `.env`, so I do not know which the owner runs. |
| V11 | Every page has the same title (frontend F01) | **VERIFIED** | `frontend/app/layout.tsx:17-20` sets a single static `title: "DevHive"`. Grep of all `.ts`/`.tsx` for `generateMetadata`, `document.title`, `metadata` and `<title` finds only that line. | WCAG 2.4.2 (Level A). |
| V12 | The Supabase pgvector table is write-only | **VERIFIED** | Only `rag.py:107-110` and `syncing.py:52-56` mention `memory_vectors`; both write. Retrieval never reads it; the only `rag_backend` branch in ranking is `turbovec` (`rag.py:311`). File chunks are never written there. | The README line that sells "direct pgvector retrieval" is false. |
| V13 | A failed weekly sync is marked complete | **VERIFIED** | `scheduler.py:140-146` sets `completed_at` with `branches_failed` counted; `refresh_selected_branches` swallows per-branch errors (`:99-102`, `:114-116`). Nothing reads `WeeklySyncRun`. | The weekly job also syncs with the workspace owner's token (`:86-89`). |
| V14 | Anyone who can read can write notes; Viewers can sync (S-05, S-07) | **VERIFIED** | `memory.py:27-33` (`file_scope`) needs only view permissions; `add_file_note` (`:155-169`) needs nothing more. `permissions.py:24-25` puts `SYNC_REPOSITORY` in `READ_PERMISSIONS`, and `:152` ORs that into every member's bits. | Notes are later fed to the model as "thoughts" (`memory.py:480`), so this is also a prompt-injection path. |
| V15 | Legacy routes have no front-end caller (R-1..R-4) | **VERIFIED** | Every `api(...)` call in `frontend/` (grep listing above): none targets `/members`, `/invitations`, `PUT /auth/github`, `/auth/llm` without a provider, `/search`, `/file-chat`, `/tree`, or the repository `/audit`. | Tests do call all of them. The call sites are listed in section 3b. |
| V16 | The corpus is ranked more than once per question (F12) | **VERIFIED** | `memory.py:418` ranks files; `:422` ranks again only if nothing matched; `:470` calls `search()` which reloads every commit chunk and every in-scope file chunk and runs `hybrid_rank` a second time (`rag.py:424-440`); `rank_linked_files` embeds the question again (`rag.py:491`). | Usually two passes, three when nothing matched. |
| V17 | No logging is configured | **VERIFIED** | `main.py:1-39` has `getLogger("devhive")` calls but no `basicConfig` anywhere in `app/`. | Info-level lines (for example `scheduler.py:147`) are dropped at the default level. |
| V18 | Palette candidate 2 meets the contrast numbers | **VERIFIED (re-computed)** | My own calculation: teal `#0f766e` on white 5.47, on paper `#f4f8f7` 5.11, on its soft tint 4.78; white on teal 5.47; dark accent `#2dd4bf` on dark surface 9.29, dark text on it 9.18; "ok" green `#17714a` against teal 1.10. | The remaining analyst pairs I did not recompute. Builders must run `theme-check.mjs` on the final tokens. |
| V19 | Embeddings stored as JSON text; scale ceiling | **VERIFIED (storage), NOT VERIFIED (timings)** | `rag.py:216` decodes `json.loads(chunk.embedding_json)` per chunk; `models.py:231,248` per the analyst. I measured nothing. | All latency numbers in the analyst reports stay estimates. |
| V20 | Prisma exists only to hold one encrypted token | **VERIFIED** | `frontend/prisma/schema.prisma` is one model, `BrowserSession`; `lib/session.ts` (61 lines) is the only user besides `lib/prisma.ts`; the token inside is AES-GCM encrypted and the backend independently stores and expires its own token. | Replacing it by a sealed cookie is small. |

Analyst claims I did not re-verify and carry as stated, with that label: S-03 (third-party data terms are UNVERIFIED in the report), S-04 (`repo` scope breadth, Fernet key derivation), S-06 (scrypt cost), S-09 (missing security headers), S-10, S-11, S-15 to S-19, backend F07, F13, F14, F17 to F25, F27 to F34, and every Ollama model name, size and speed. Where I rely on one below, the row says so.

---

## 3. Feature register

Verdicts: KEEP, REMOVE, REPLACE, MERGE, ADD. "Page" means a feature of the page body. "Drawer" means a feature in that page's navigation drawer. "Shell" means it lives in the always-visible header and context bar, not on one page.

### 3.0 The page map I am deciding on

Header pages, in order: **Overview, Ask, Guide, History, People, How it works.** Account is not a page: it opens from the avatar menu in the header (sign-in methods, personal AI keys, theme, sign out). The header also carries the **context bar**: workspace switcher, repository switcher, branch selector, and one sync status with a Sync button. The drawer is on the left, belongs to the current page, and holds that page's features only.

Where I challenged the analysts' map (five pages: Overview, Ask, Guide, History, People):

- **Each page must be one unique part of DevHive.** The parts are: the workspace and its repositories (Overview), asking the code (Ask), understanding a repository (Guide), how and why code changed (History), who may see what (People). That is five real parts. I accept them.
- **I add a sixth page, How it works.** The owner asked for a workflow people can read, and the brief says the section 1 text becomes the Overview text and the workflow documentation. A page about how DevHive itself reads, indexes and answers is a different part from "a repository's guide" (Guide describes the user's code; How it works describes DevHive). It is static content, no API, and it is where the partial-index and data-leaves-the-machine statements belong. Cost is small (S). Overview keeps a short first-run version of the paragraph and links to it.
- **Overview versus Guide.** Overview is about the workspace (what is linked, whether it is ready and healthy). Guide is about one repository's code. They stay apart. A repository card on Overview shows state, not a summary.
- **Contributors.** The analysts put "who changed what" in History and also fetch contributors for the Guide's hand-over document. Decision: History owns the people-of-the-code view; Guide's hand-over keeps a "who to ask" line built from the same stored data and links to History.
- **Notes belong to History** (they are the recorded "why"), reachable from the file pane on Ask. They are not an Ask feature.
- **Sync, branch and repository choice live in the context bar**, not in any page. They change what Ask, Guide and History show, so a page-level home is wrong (the analyst's point, agreed).
- **AI usage and local model status live on Overview** (workspace health), not in Settings and not in the Ask header. Personal keys stay on Account because they are per person.
- **The Audit log lives in People** (who did what), owner or `view_audit` holders only.
- **Settings stops being a page.** No gear. Every section has a better home above.
- **Names.** "Workspace" replaces "Project" in all UI text (the routes already say `/w/`; API paths stay `/projects`). Keep the name DevHive with the tree mark. Phone: supported as one reading column with the nav behind a menu button; do not build a separate phone layout.
- **Code panels.** Use light code panels in the light theme and dark ones in the dark theme, with a Prism palette checked at 4.5:1. A black block on a white minimalist page is the heaviest thing on screen.
- **Colour for state.** No second green. Success is accent ink with a check icon, warning amber with an icon, error red with an icon. This removes the 1.10:1 clash between "ok" and teal (V18).

### 3.1 Register

| # | Feature | Where it lives now | Verdict | New home | Reason | Effort | Risk |
|---|---|---|---|---|---|---|---|
| **Shell and navigation** |
| 1 | Sidebar with project list and create form | `components/shell/AppShell.tsx:57-98`, `Home.tsx:31-44` | REPLACE | Shell: workspace switcher in the header (list, New workspace) | "Projects" crumb loops into the last project; create form is hidden on phones (F02, F11, F12) | M | Med: every route changes |
| 2 | Breadcrumb | `AppShell.tsx:27-33,87` | REMOVE | none | Duplicates the switchers; last crumb says only "Repository" | S | Low |
| 3 | Three levels of identical tabs (workspace, repository, settings sections) | `ProjectFrame.tsx:52-55`, `RepoPage.tsx:114-117`, `SettingsPage.tsx:208-211` | REPLACE | Shell: header nav of six pages; sub-sections become drawer groups | One level of navigation only (F04) | M | Med |
| 4 | Repository header (branch select, sync pill and button) | `RepoPage.tsx:87-117` | MERGE | Shell: context bar | Applies to Ask, Guide and History equally | S | Low |
| 5 | Ask header band (AI status, Where to look, pane switch) | `MemoryWorkspace.tsx:265-277` | REMOVE | AI state becomes one line in the composer | Four bands above the first message cost about 25% of the screen (F03) | S | Low |
| 6 | Theme button, sign-out icon, Account link | `AppShell.tsx` | MERGE | Shell: avatar menu | Utilities, two copies of sign-out | S | Low |
| 7 | Hexagon logo and blue `app/icon.svg` | `components/Brand.tsx`, `app/icon.svg` | REPLACE | Shell: tree mark (one path, `currentColor`), favicon variant, `apple-icon`, `themeColor` | Owner requirement; four users share `BrandMark` | S | Low |
| 8 | Colour tokens, warm greys, 27 hard-coded hex, dark-only code panels | `app/globals.css`, `insight.css`, `components/CodeView.tsx:22-27` | REPLACE | Shell: cyan-green and white tokens (candidate 2, teal; dark accent `#2dd4bf`), new `--code-*` tokens, light Prism theme | Owner requirement; contrast measured (V18) | M | Med: re-measure both themes |
| 9 | Four CSS files split by when they were written | `app/{globals,ask,pages,insight}.css` | REPLACE | By role: tokens, base, components, shell, one file per page, code viewer | 7 breakpoints, 6 dead rule groups, 7 unused tokens | M (part of 8) | Low |
| 10 | Per-page titles | `app/layout.tsx:17` | ADD | Shell: title template `%s · DevHive` | V11, WCAG 2.4.2 Level A | S | Low |
| 11 | Error, not-found and loading pages | none in `app/` | ADD | Shell | Unknown routes show the framework default with no way back (F15) | S | Low |
| 12 | Focus and announcement on route change | `AppShell.tsx:96` | ADD | Shell | Single-page app, nothing said after navigation (F23) | S | Low |
| **Overview** |
| 13 | Repository cards | `ProjectHome.tsx` | KEEP | Overview page | Add state per card: Not synced, Indexed N min ago, Needs re-sync, Partial, Sync failed | S | Low |
| 14 | Getting-started checklist | `ProjectHome.tsx:49-58` | KEEP | Overview page (until done) | Time-boxed; derive "asked a question" from the new question log, not `localStorage` (F35) | S | Low |
| 15 | Add repository from your GitHub list, or by address | `SettingsPage.tsx:33-51`, `repositories.py:112-151` | KEEP | Overview drawer: Add repository | Most important setup job was hidden under Settings (F05); relabel "Link by address" | S | Low |
| 16 | Create a new repository on GitHub from DevHive | `SettingsPage.tsx:55`, `repositories.py:153` | REMOVE | none | DevHive reads GitHub, it does not write to it (principle, section 9). No test covers it | S | Low |
| 17 | AI usage today and daily cap | `SettingsPage.tsx:160-181`, `projects.py:85-94` | KEEP | Overview drawer: AI and models | Workspace health number | S | Low |
| 18 | Provider and local-model status (which keys, which model answers, up or down) | none | ADD | Overview drawer: AI and models | Needed once a local model exists (section 7) | M | Low |
| 19 | "What DevHive is" first-run paragraph | none | ADD | Overview page | Section 1 text | S | Low |
| 20 | Unlink repository, rename workspace | none (F21) | ADD | Overview drawer: Workspace | A workspace cannot be cleaned up today | M | Med: cascades |
| **Ask** |
| 21 | Conversation, composer, depth control | `MemoryWorkspace.tsx` (360 lines) | KEEP | Ask page | Works; split out `DepthControl` and job polling | M | Low |
| 22 | Scope tree ("Where to look") | `ScopeTree.tsx` | KEEP | Ask drawer (docked open by default) | Used for most questions; keeps native checkboxes | S | Low |
| 23 | Evidence pane and cards | `KnowledgePane.tsx` | KEEP | Ask page | Evidence is the product | S | Low |
| 24 | File pane | `components/repo/FilePane.tsx` | KEEP | Ask page only, as `?file=path` with its own Back | Today it stays on screen over Guide and History (F09) | M | Med |
| 25 | Very-high background jobs and polling | `chat_jobs.py`, `MemoryWorkspace.tsx:187-221` | KEEP | Ask page | Raise workers from 2 to 4 and cap per user at 1 (F25) | S | Low |
| 26 | Recent questions (server-side question log) | none | ADD | Ask drawer: Recent questions | Answers vanish on reload (F06). Reopening a question hits the answer cache: free if the commit is unchanged. Same table feeds the trace and classifier data | M | Low |
| 27 | Answer trace ("why was this answer poor") | none | ADD | Ask page: a "How this was found" fold under each answer | Section 5 | M | Low |
| 28 | Partial-index banner | none | ADD | Ask page (above the composer) and context bar | Section 5 | S | Low |
| 29 | Intent rules `query.py` | `query.py:13-64` | KEEP + fix | (backend) | Fix `who/when` (V6). Merge `flow` into `explain`: neither changes behaviour (F31) | S | Low: `tests/test_query.py` asserts labels |
| 30 | No-AI "show" and "history" answers | `answers.py`, `memory.py:491-497` | KEEP | (backend) | Good design; unsafe only because of V6 | S | Low |
| 31 | Answer validation `_valid` | `llm.py:348-350,493-494` | REPLACE | (backend) | Strip bad labels, accept if one valid remains, else flag `uncited`; keep text (V7) | S | Low |
| 32 | Remote query rewrite (Groq 8B) | `query.py:92-102`, `memory.py:374-383,415` | REPLACE | (backend) | First a symbol-table expansion baseline, then an optional local model; see section 7 | M | Med: quality needs measuring |
| 33 | Retrieval pipeline (hybrid rank, windows, budgets) | `rag.py`, `retrieval.py` | KEEP | (backend) | The core; do not touch chunking or the embedding model in this redesign (index version bump forces a full re-sync) | n/a | n/a |
| 34 | `search()` plus `retrieve_evidence()` plus `rank_linked_files()` | `rag.py:406,480`, `retrieval.py:488` | MERGE | (backend) | One ranking pass and one query vector (V16) | M | Med: touches the hot path |
| 35 | Cross-encoder rerank | `rerank.py` | KEEP (off) | (backend) | Warm it at start, expose in health, switch on only if measured better (section 7) | S | Low |
| 36 | TurboVec branch | `rag.py:26-28,311-314,379-403` | REMOVE | (backend) | V10 | S | Low |
| 37 | Supabase `memory_vectors` writes, `rag_backend` values `supabase`, `turbovec` | `rag.py:107-111`, `syncing.py:52-56`, `config.py:56-58`, `migrations/001_vectors.sql` | REMOVE | (backend) | V12 | S | Low |
| 38 | Embeddings as JSON text | `models.py:231,248` | REPLACE (later) | (backend) | float32 BLOB is about five times smaller. Needs a column add and a re-embed; not now | M | Med |
| 39 | `POST /file-chat` route | `memory.py:205-260` | REMOVE the route, keep the function | (backend) | Ask scoped to one file already does this; `answer_question` calls the function at `:426` | M | Med: 8 test call sites |
| 40 | `GET /search` route | `memory.py:316-325` | REMOVE | (backend) | No UI caller; the `search()` function stays (used at `:470`) | M | Med: tests lean on it for permission checks |
| 41 | Extractive fallback answer | `memory.py:565-613` | KEEP | (backend) | Honest fallback | n/a | n/a |
| **Guide** |
| 42 | Guide (overview, start here, folder map) | `GuideView.tsx`, `memory.py:289-313` | KEEP | Guide page | Open "Start here" files in place on Guide, not by jumping to Ask (F20) | S | Low |
| 43 | Hand-over document (copy, download Markdown) | `GuideView.tsx` | KEEP | Guide drawer: Export | Valuable knowledge transfer | S | Low |
| 44 | Guide contents (jump links) | none | ADD | Guide drawer: Contents | The page is long | S | Low |
| 45 | "Ask about this folder" from the folder map | none | ADD | Guide page | Links Guide to Ask by setting scope; the main cross-page path | S | Low |
| 46 | Background summary pass | `summaries.py` | KEEP | (backend) | Add a workspace switch and a local first route (section 7); see S-03 | M | Med |
| **History** |
| 47 | Stored commit list | `repositories.py:496-507`, `HistoryView.tsx:98` | KEEP | History page (the single feed) | Works offline of GitHub; extend with author and file filters | M | Low |
| 48 | Live `/history`, `/activity`, `/contributors` | `repositories.py:286-394`, `GitHubActivity.tsx` | REPLACE | History page: one feed built from stored commits plus the pull-request list | Three views of "what happened lately"; the events feed is delayed and truncated by GitHub, none has a fallback when GitHub is down (R-9) | M | Med: `test_flow.py:335` |
| 49 | Commit detail (files, patch) | `repositories.py:397-415` | KEEP | History page (detail) | Needs live GitHub; show a clear "GitHub unavailable" state | S | Low |
| 50 | Pull request list (read) | `repositories.py:223-243` | KEEP | History page: Pull requests (read-only, link to GitHub) | The why often lives in a PR description. Drop `can_merge` | S | Low |
| 51 | Open pull request, merge pull request | `repositories.py:246-283`, `HistoryView.tsx:36-55` | REMOVE | none | Principle: DevHive does not write to GitHub. They force write scopes and the branch-rule engine | S (UI), M (routes and tests) | Med |
| 52 | Create branch | `repositories.py:205-220`, `HistoryView.tsx:18` | REMOVE | none | Same | S (UI), M (routes and tests) | Med |
| 53 | Commit notes (TCC) | `memory.py:263-286`, `HistoryView.tsx:107` | MERGE into "Notes" | History drawer: Add a note | One concept. Today it needs `push`, which the default Member role is denied on `main` (`permissions.py:39-40`), so Members cannot use it there | S | Med: permission change, tests |
| 54 | File notes | `memory.py:148-188`, `FilePane.tsx` | MERGE into "Notes" | File pane on Ask; listed in History | Gate on `write_tcc` (V14). Keep authors-only edit | S | Low |
| 55 | Notes list | none | ADD | History drawer: Notes | The ledger of "why" in one place | M | Low |
| 56 | File history in the file pane, and a file filter in History | none (F07) | ADD | File pane and History drawer | No direct path to "who changed this file" | M | Low |
| **People** |
| 57 | People list, add by GitHub name or email, lookup, suggestions, change, remove, cancel invite | `people.py`, `PeoplePage.tsx` | KEEP | People page; "Add someone" in the drawer and as a button at the top | Works; fix V2; show emails only to people who may manage (S-15) | M | Med |
| 58 | Roles editor | `projects.py:97-137`, `SettingsPage.tsx:83-158` | KEEP | People drawer: Roles | Roles are used only in People (F17) | S | Low |
| 59 | Role colours | `SettingsPage.tsx:90,104`, `role_json` | REMOVE (UI) | n/a | A two-colour theme cannot host free colours; the name carries the meaning (F31). Keep the column | S | Low |
| 60 | Branch rules: editor, `GET/PUT /branch-overrides`, per-branch permission bits | `projects.py:243-280`, `permissions.py:146-167`, `SettingsPage.tsx:98-150` | REMOVE (UI now; engine later) | none | Once DevHive writes nothing to GitHub, the only bit left to gate per branch is notes. Keep the engine and table until a GitHub App decision (section 9) | S (UI) | Low |
| 61 | Audit log | `projects.py:283-290`, `SettingsPage.tsx:188` | KEEP + change | People drawer: Audit log (owner or `view_audit`) | Log denials, writes and security events only; add retention (S-08) | M | Med |
| 62 | Repository-level `/audit` | `repositories.py:549-557` | REMOVE | none | No UI, no test; one audit view is enough | S | Low |
| 63 | Permission catalogue | `projects.py:43-45` | KEEP | (backend) | Static; drop the dead bits from what the UI lists | S | Low |
| **Account** |
| 64 | Email and password register and login | `auth.py:69-106` | KEEP + fix | Account / `/login` | Fix V1 | S | Med |
| 65 | GitHub sign-in and connect, Google link, recovery | `auth.py:109-181,356-482` | KEEP | Account | Works, optional Supabase | n/a | n/a |
| 66 | Personal AI keys | `auth.py:240-261`, `AiSettings.tsx` | KEEP | Account | One `useAi()` source instead of three fetches (F18) | S | Low |
| 67 | `PUT /auth/github` (pasted token) | `auth.py:282-302` | REMOVE | none | V15, S-19 | S | Med: used by tests as setup |
| 68 | `/auth/llm` aliases and the legacy key table | `auth.py:264-279`, `router.py:42-43`, `models.py:31-46` | REMOVE | none | Superseded by `/auth/llm/{provider}` | M | Med: many test sites; data copy needed |
| 69 | Legacy `/members` and `/invitations` routes | `projects.py:140-241` | REMOVE | none | Duplicate of `/people` with weaker rules (S-12) | M | Med: tests |
| 70 | Prisma `BrowserSession` and `ui.db` | `frontend/prisma/`, `lib/session.ts`, `lib/prisma.ts` | REPLACE | none | Sealed cookie carrying the encrypted backend token (V20) | S | Med: login path |
| **Platform and backend** |
| 71 | Manual sync inside the HTTP request | `repositories.py:510-524` | REPLACE | Shell: Sync button | Lock now; background job with status later (V5) | S (lock), M (job) | Med |
| 72 | Sync status per branch (last result, last error, partial, counts) | none | ADD | Shell and Overview | Failures are invisible today (A-1) | M | Low |
| 73 | Weekly scheduler | `scheduler.py` | KEEP + fix | Overview: "Next automatic sync" | Leave the week open when branches failed; show last run (V13) | S | Low |
| 74 | Sync schedule endpoint | `repositories.py:527-546` | KEEP | (backend) | Add status fields; time zone is a literal "Asia/Kolkata" | S | Low |
| 75 | Provider router and buckets | `router.py`, `providers.py` | KEEP + extend | (backend) | Local provider (section 7); fix V8, V9 | M | Med |
| 76 | Usage meter | `usage.py` | KEEP + fix | (backend) | Upsert instead of read-then-write (F18) | S | Low |
| 77 | Health endpoint | `main.py:75-77` | KEEP + extend | (backend) | Add database, embedding mode, reranker, local model, last weekly run | S | Low |
| 78 | Logging and per-question trace | none | ADD | (backend) | V17; one structured line per question | S | Low |
| 79 | `routes/memory.py` orchestration (613 lines) | `memory.py` | KEEP for now | (backend) | Moving it into services helps readers, not users; do it with row 34 | M | Med |
| 80 | Dead code: duplicate `break` lines, `MAX_FILES` quota branch, `_spent`/`_reserve_tokens`/`MAX_WAIT_SECONDS` | `github.py:177-179,223-225`, `indexing.py:27,71-76`, `llm.py:23,95,123` | REMOVE | (backend) | Test-only or dead | S | Low |
| 81 | Docs that describe deleted screens | `PROJECT_GUIDE.md`, `backend/ARCHITECTURE.md`, READMEs, `frontend/DESIGN.md`, `UI_AUDIT.md`, `plan.md` | REPLACE | How it works plus rewritten docs | Platform section 6 lists the stale lines | M | Low |

### 3b. Callers and safe migration for every REMOVE and REPLACE

| Row | Callers affected | Safe migration |
|---|---|---|
| 1, 2, 3, 4, 5, 6 | `AppShell.tsx`, `ProjectFrame.tsx`, `RepoPage.tsx`, `SettingsPage.tsx`, `Home.tsx`, `scripts/ui-audit/journey.mjs` (hard-codes labels and class names) | Build the new shell first behind the existing routes. Keep old URLs alive with redirects: `?tab=guide` to `/guide`, `/settings?section=` to Overview or People. Update `journey.mjs` in the same change. |
| 7, 8, 9 | Four users of `BrandMark`; `layout.tsx`; every component through tokens | Tokens first, then components. No `.tsx` file names a colour today, so most of it is `globals.css`. Re-run `measure.mjs` and `theme-check.mjs` in both themes before sign-off. |
| 16 | `SettingsPage.tsx:55` only. No test | Remove the UI. Drop the route in the legacy sweep. |
| 31 | `llm._valid` in two places and `_map_reduce` | Add the strip and flag logic; tests in `test_insights.py` that expect "unavailable" for an uncited answer must change to expect a flagged answer. |
| 32 | `memory.py:415-416`, `query.py`, `tests/test_query.py` | Keep the remote call as the fallback while the baseline is measured; remove it only after the numbers say so. |
| 34 | `memory.py:418-470`, `retrieval.py`, `rag.py` | Do it behind the existing tests (`test_retrieval.py`, `test_insights.py`); compare citations on the 7-question `eval_repo.py` set before and after. |
| 36, 37 | `rag.py`, `syncing.py:14,52-56,99`, `config.py:56-58`, `.env.example:3,29-30`, `README.md:63-68`, `main.py:77`, one skipped test `test_flow.py:707` | Rename `invalidate_turbovec` to `invalidate_index`. Delete the test with the branch. Keep `DEVHIVE_RAG_BACKEND` accepted but ignored for one release (log a warning) so an existing `.env` that says `turbovec` still starts. |
| 38 | `models.py`, `rag.py:216`, `syncing.py:51`, `indexing.py:166-181` | Later: add a BLOB column, bump the index version so every branch re-embeds anyway, then drop the JSON column. |
| 39 | Eight call sites in `test_flow.py` (`:177,188,208,243,450,455,482` and the file-chat permission tests) | Move the live-file read into a helper used by `answer_question`. Rewrite those tests to post to `/chat` with a one-file scope, or call the helper directly. |
| 40 | `test_flow.py:268,517-530,605,715-726`, which use the route to test permission and scope behaviour | Port each to `/chat` or a direct `search()` call with the same assertions. Do not delete the permission assertions. |
| 48 | `GitHubActivity.tsx`, `GuideView.tsx:48` (contributors), `HistoryView.tsx`, `test_flow.py:335` | New stored-data feed first; switch the two components; then drop `/activity`, the live `/history` list and `/contributors`. Keep `/history/{sha}`. |
| 51, 52 | `HistoryView.tsx:18-55`; `test_flow.py:292-313,403-427` | Remove the UI in the redesign. Remove the three routes, `require_writable_repo` use on them, and the GitHub client methods in the legacy sweep, deleting only the tests of the removed routes. |
| 53 | `memory.py:271`; `test_flow.py:596` (TCC immutability) | Remove the `PUSH` check, keep `WRITE_TCC` and immutability. Add a test that a default Member can write a note on `main`. |
| 59, 60 | `SettingsPage.tsx`, `ProjectFrame.tsx:23` (fetches overrides) | Remove the UI and the fetch. Leave routes, table and tests. |
| 61 | `permissions.py:170-177` writes a row for every check | Change `require_permission` to log only denials. Writes already log themselves. Add the missing security events (sign-in failures, key save and delete, GitHub connect and disconnect, sync failure). |
| 62 | No caller, no test | Delete. |
| 67 | `test_flow.py:126,393,408,614,617`, `test_insights.py:101`, `test_people.py:92` use it to give a user a GitHub token | Add a small test helper that stores the encrypted token on the user row directly. Delete the two tests that exercise the pasted-token path itself (`test_flow.py:614-617`). |
| 68 | `test_flow.py:157-161,191-194,199-204,221,241`, `test_insights.py:168-179`, `test_providers.py:204,210`; any key saved in the legacy table | At startup, copy any `user_llm_credentials` row that has no `llm_credentials` row for Groq (idempotent). Then change the tests to `/auth/llm/groq`, and remove the alias routes and the read fallback at `router.py:42-43`. Leave the old table in place one release. |
| 69 | `test_flow.py:130,272,387,626,650`, `test_people.py:267,287-294` (a test named "the old member routes follow the same permission") | Port to `/people` equivalents; delete the legacy-specific test. |
| 70 | `lib/session.ts`, `lib/prisma.ts`, `(app)/layout.tsx:14`, `api/session/*`, `package.json` build step | Seal `{userId, token, expiry}` with the existing AES-GCM helper into the cookie. Leave `prisma/ui.db` untouched on disk. Existing sessions end once; people sign in again. |
| 71 | `useRepo.ts:70-82`, `GuideView.tsx:73` | Lock and 409 first (UI shows "already syncing"). Job and polling second. |
| 81 | n/a | Rewrite after the build, not before. |

---

## 4. Merges and groupings

| # | Merge | How |
|---|---|---|
| M1 | Sidebar, breadcrumb, repository header, sync pill into one **context bar** | One header row: tree, workspace v, repository v, branch v, sync status and button, page nav, avatar menu. Branch lives in the URL as now. One `RepositoryContext` (repo, branch, access, scope tree, schedule, version) replaces the `version` prop and the duplicate fetches. |
| M2 | Commit notes, file notes and evidence "thoughts" into one concept, **Notes** | One word everywhere, one permission (`write_tcc`, shown as "write notes"), shown with what it is attached to (a file or a commit), listed together on History. Storage stays in two tables for now; the UI and the prompt treat them as one. |
| M3 | Live history, activity, contributors and stored commits into **one History feed** | Build from `commit_records` (author names already merged by `author_names`), add the pull-request list, filters by person, file and branch. One GitHub call only for commit detail and for "N newer commits on GitHub". |
| M4 | `search()`, `retrieve_evidence()` and `rank_linked_files()` into **one ranking pass** | One feature matrix and one query vector; return windows, commit citations and linked files together. |
| M5 | Roles editor, people list, audit log into **People** | Page body is the list. Drawer: Add someone, Roles, Audit log. Hidden for people who cannot manage. |
| M6 | AI configuration in three places into one `useAi()` | Account keeps personal keys. Overview drawer shows providers, usage, local model. Ask shows one line in the composer. One fetch, one shared state. |
| M7 | Two audit surfaces into one | Project audit only, filtered by `view_audit`. |
| M8 | Intents `flow` and `overview` | `flow` merges into `explain`. `overview` stays because it sets the broad answer. Four labels: show, history, overview, explain. |
| M9 | Sign-out (sidebar and Account) and theme button into the avatar menu | One copy each. |
| M10 | The two "add repository" meanings of "Repositories" | One verb: Add repository (Overview drawer). The list is the Overview body. |
| M11 | Date, spinner, avatar, `message()` helpers and the load-error-retry pattern | One `useLoad(fn, deps)` hook and small shared helpers (frontend report section 5.3). Done as the components are rebuilt, not as a separate task. |

---

## 5. Additions, ranked by value divided by effort

Value 1 to 5 (how much a person using DevHive loses without it). Rank is value divided by effort weight (S=1, M=2, L=4), ties broken by risk removed. Only things the product clearly needs.

| Rank | Addition | Value | Effort | What it is | Why it is needed |
|---|---|---|---|---|---|
| 1 | **Say when the index is partial** | 5 | S | Put `partial`, `indexed_files` and `eligible_files` into `result["retrieval"]` and `/scope-tree`; one line in the AI rules ("the index covers N of M files"); banner on Ask and a badge on the repository card. Include the reason (cap reached, tree truncated, file unreadable). | V3. A confident "no evidence" on a half-indexed repository is the worst failure this product has, and it is silent. |
| 2 | **Per-page titles, error and not-found pages** | 3 | S | Title template, `error.tsx`, `not-found.tsx`, `loading.tsx` with the shell. | V11 and F15. Level A accessibility. |
| 3 | **How it works page** | 4 | S | Static page: the five-line model, a sync diagram, an ask diagram, what leaves the machine, the limits. Text from section 1. | Owner requirement 6; the home for honest statements. |
| 4 | **Sync lock** | 4 | S | In-process guard per (repository, branch); second request gets 409 "already syncing"; short cooldown. | V5, S-05. |
| 5 | **Sync status and failure visibility** | 5 | M | New table `branch_sync_status` (repository, branch, state, started, finished, error, counts, partial, trigger). New tables need no `ALTER`, so `create_all` covers it. Shown on cards, in the context bar, and in the Ask banner; weekly failures recorded and retried. | A-1, V13. A stale index gives wrong answers silently. |
| 6 | **Logging and a per-question trace** | 4 | S | `logging.basicConfig` at start; one structured line per question; the same fields saved to the question log (row 26). | V17. Nothing can be debugged today. |
| 7 | **Answer trace in the UI** | 4 | M | A fold under each answer: intent and route (no-AI or model), scope size, candidates found, windows kept, folders, top score, provider and status, tokens, cached or not, and "answered from X of Y indexed files". | The user-facing form of "why was this answer poor". |
| 8 | **Local model and provider health** | 3 | S then M | `/health` reports embedding mode, reranker loaded, local model reachable and named model present, last weekly run. Overview drawer shows it. | Required before any local model is trusted (section 7). |
| 9 | **Recent questions (saved conversations, light form)** | 4 | M | Table `question_log` (user, repository, branch, question, depth, scope, intent, routed, status, provider, tokens, cached, rating, time). List in the Ask drawer; clicking re-asks and usually hits the cache. Full transcripts are not stored. | F06. Also the only honest source of real training and evaluation questions. |
| 10 | **Answer rating** | 3 | S | Thumbs up or down on an answer, stored on the log row. | Cheapest quality signal; labels for the classifier and eval set. |
| 11 | **"New commits since last sync" prompt** | 3 | S | On opening a repository, one GitHub call comparing the branch head to the snapshot head; offer Sync. | A-3. Freshness without webhooks. |
| 12 | **Workspace AI disclosure and switch** | 4 | S to M | Disclosure text now (what is sent, to whom). A workspace flag for AI answers and for the background summary pass, default on for existing workspaces. | S-03. Private code leaves the machine on every question and every sync. |
| 13 | **Unlink repository, rename workspace** | 3 | M | Two routes, two drawer items, confirm dialogs. | F21. |
| 14 | **Retention** | 2 | S | Weekly purge of expired sessions, old audit rows, used reset tokens, old sync-run rows. | A-9. |
| 15 | **Export** | 2 | S | Answer or conversation as Markdown from the browser. The hand-over export already exists. A JSON export of notes and audit is LATER. | Cheap, expected. |
| 16 | **Session list and sign out everywhere** | 2 | M | LATER. | A-7. |
| 17 | **Notifications for failed syncs and invitations** | 3 | L | LATER. Badges from row 5 cover the first need. | A-2. |
| 18 | **Delete workspace, delete account, transfer ownership** | 3 | L | LATER. Needs an `ondelete` review. | A-5. |

---

## 6. Security and correctness fixes, ranked

Rank by exploitability times damage, then by cost. "Status" is my verification.

| Rank | ID | Pri | Status | Problem | Smallest safe fix | Effort | Tests to add |
|---|---|---|---|---|---|---|---|
| 1 | S-01 | P1 | VERIFIED (V1) | Pre-registered email takeover | In `login_supabase` and `login_github`, when an existing user with `password_set=True` and no verified external identity is found by email: replace the password hash with a random one, set `password_set=False`, delete that user's session tokens, then continue. The person re-sets a password through recovery if they want one. Do this before `accept_invitations`. | S | Register A (password), then Google/GitHub as the same email: the old password fails and the old token is dead. Existing tests that assume the password survives a link must be read and adjusted. |
| 2 | S-02 | P1 | VERIFIED (V2) | Limited Admin lifts own limit or grants wider access | (a) In `update_person`, reject a change to your own repository scope. (b) A limited actor may grant only repositories inside their own set and may not grant "all". (c) Same for `add_person` and for any role-or-scope change by a limited actor. Keep the owner and unrestricted members unaffected. | S | Three tests: self-lift refused, "all" grant refused, grant outside own set refused. |
| 3 | V6 / F03 | P1 | VERIFIED | History routing of "when does X run" and "who calls X" | `HISTORY_START` must require a history verb (changed, wrote, added, removed, touched, last, authored, committed); `who calls|uses|imports|owns|handles` and `when does|is .* called` go to `explain`. Add the examples to `tests/test_query.py`. | S | The two examples, plus a `tests/data/intents.tsv` kept as a growing regression file. |
| 4 | V7 / F10 | P1 | VERIFIED | One stray citation throws away a paid answer | `_strip_invalid`, accept at least one valid label, otherwise keep the text flagged `uncited` and show it with a notice. Allow an explicit "not found in the evidence" reply without a citation. | S | Stray `[S12]`, no citation, empty-evidence reply. |
| 5 | V3 / F01 | P0 | VERIFIED | Partial index not disclosed | See addition 1. | S | Partial snapshot produces the banner field and the prompt line. |
| 6 | V5 / S-05 | P2 | VERIFIED (lock); failure reasoned | Double sync, any member can sync | In-process lock per (repository, branch) returning 409; minimum interval between syncs. Do not change who may sync in this redesign (a new permission is LATER). | S | Two threads, second gets 409, no duplicate rows. |
| 7 | V13 / F19 | P2 | VERIFIED | Failed branches count as a finished week | If `failed > 0`, leave `completed_at` unset and retry after a delay; record per-branch failure in `branch_sync_status`. | S | One branch raises; the week stays open. |
| 8 | S-07 | P2 | VERIFIED (V14) | Readers can write notes that feed the prompt | Require `WRITE_TCC` for file notes; mark notes as untrusted in the prompt text. | S | Viewer gets 403 on a note; Member can still write. |
| 9 | S-13 | P3 | Not verified (analyst) | `Settings` repr would print secrets | `field(repr=False)` on secret fields. | S | One test that `repr(Settings(...))` contains no secret value. |
| 10 | V9 (new) | P2 | VERIFIED | `workspace_key` would hand the Gemini key to a new provider | Make the key lookup explicit per provider; a local provider has `needs_key=False` and a fixed sentinel. | S (part of the local host work) | Local provider never receives either remote key. |
| 11 | S-14 | P3 | Not verified (analyst) | Undecryptable personal key silently falls back to the shared key | Return a visible "your key could not be read" status instead of spending shared quota. | S | Corrupt ciphertext. |
| 12 | F18 | P2 | Not verified (analyst) | Usage upsert race loses the answer on commit | `INSERT ... ON CONFLICT DO UPDATE tokens = tokens + :n`. | S | Two first calls of the day. |
| 13 | S-06 | P2 | Not verified (analyst) | No IP-level limit on login, register, reset | Small in-memory limiter per IP and per email, uniform error text. State "single worker only" in the README. | S to M | 6th attempt from one IP. |
| 14 | S-09 | P2 | Not verified (analyst) | No security headers on the Next app | `headers()` in `next.config.ts`: `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy`. A full CSP is LATER because the theme boot script is inline. | S | Header present. |
| 15 | S-15 | P3 | Not verified (analyst) | Viewers see everyone's email | Return emails only to people who may manage members. | S | Viewer response lacks emails. |
| 16 | S-08 | P2 | Not verified (analyst) | Audit noise, missing security events | See row 61. | M | Allowed reads write no row. |
| 17 | S-03 | P1 | UNVERIFIED (provider terms) | Private code goes to third-party AI | Disclosure now; workspace switch (addition 12); a local first route for summaries (section 7). | S to M | Switch off means no remote call. |
| 18 | S-04 | P2 | Not verified (analyst) | `repo` OAuth scope; weak key derivation | LATER. A GitHub App with read-only permissions is the real fix. Removing the write features (rows 51, 52, 16) is the step that makes it possible. | L | n/a |
| 19 | F06 / F07 / F12 / F13 | P1 to P2 | Not verified except F12 (V16) | Scale: every question loads every in-scope chunk; commit history reloaded per question; feature cache wiped by each sync | Cheap ones now: `ORDER BY ... LIMIT 500` and `defer(diff_summary)` for history (F06); prewarm features after a sync (F07). The matrix and inverted-index work (F13) and BLOB storage are LATER. | S now, L later | Timing test on about 5,000 synthetic chunks. |

---

## 7. Small local models

### 7.1 Decision summary

The machine is an RTX 4050 6 GB, 16 GB RAM, i5-13420H, no Ollama, CPU-only torch (backend report; torch build not re-checked by me). All speeds below are estimates until measured. I recommend two kinds of "local model":

- **In-process, tiny, no daemon**: the intent head and the cross-encoder reranker. These ship with the code, run on the CPU, and need no install by the owner beyond what `requirements-semantic.txt` already has.
- **Ollama for generation**: used only for jobs where a weak answer is safe (summaries, query rewrite). Ollama is a separate install. We build the host plumbing now, with tests against a fake server, and leave the actual model choice to measurement on the owner's machine.

### 7.2 Final list

| ID | What it does in the product | Model or class | Where it plugs in | Fallback when absent | How to measure | Decision |
|---|---|---|---|---|---|---|
| LM1 | **Intent head**: decides "answer directly from the index" versus "needs a model" for show and history questions | Logistic regression (numpy, under 100 KB) on the question embedding that `memory.py:417` already computes, plus a few rule bits as features. Three outputs: direct-show, direct-history, needs-model. | `query.py` `classify()`/`skips_ai()`; embed first, classify second (a small reorder in `answer_question`). Weights and training script in `scripts/`; labelled file in `tests/data/intents.tsv`. | The rules (after the V6 fix). In lexical embedding mode the head is off. | Macro-F1 against the fixed rules and, most important, the **false-skip rate**: questions sent to no-AI that needed the model. Target under 2% on a held-out set. | **BUILD NOW, in shadow mode**: it runs beside the rules and logs disagreement; it decides routing only if it beats the fixed rules by a stated margin on the held-out set. |
| LM2 | **Symbol-table query expansion**: adds likely identifiers to the search text by fuzzy match against the stored `Symbol` and file names | Not a model: deterministic code | Replaces the remote rewrite as the default at every depth (`query.py:92`, `memory.py:415`) | Returns the question unchanged | recall@3 and MRR with and without, on the eval set | **BUILD NOW** (M). It is the baseline any local rewrite model must beat. |
| LM3 | **Reranker**: re-scores the top 50 chunks by reading question and chunk together | `cross-encoder/ms-marco-MiniLM-L-6-v2` class (about 90 MB, named in `.env.example`; size UNVERIFIED), CPU | Already wired: `rerank.py`, `retrieval.py:505-506`. Add warm-up in the lifespan thread (`main.py:34-39`) and a health field. | Order unchanged (`rerank.py:26-37`) | recall@3, MRR, folders touched, added latency p95, over at least 60 questions on at least 3 repositories, on and off | **BUILD NOW the warm-up, health and measurement. Do not switch it on by default** until the numbers show a win; the model is trained on web text, not code. |
| LM4 | **Local generation host (Ollama)**, first used for `summarize` (file, folder and guide text after a sync) and for `rewrite` | Instruct model of 4B or less, for example `qwen2.5-coder:3b` or `qwen3:4b` (names, sizes and speeds UNVERIFIED, from the analyst's memory) | New provider entry; first route for `summarize` and `rewrite` only when enabled and healthy; remote routes stay after it | Remote providers, then extractive text (`summaries.py:61,81`) | Parse success rate of the line format (`_parse_lines`), hallucination proxy (identifiers in the sentence absent from the snippet), blind human rating on 30 pairs against the current Gemini summaries | **BUILD NOW the plumbing (7.4) and tests with a fake server; enable no task by default.** The owner enables a task after measuring on the real machine. |
| LM5 | Local Very-high **map** step | Same Ollama models | route `map` | Remote | Citation validity and coverage versus remote on 20 questions | **LATER**: needs LM4 proven and a context-size decision. |
| LM6 | Local **Low and Medium answers** | 4B instruct | routes `answer_low`, `answer_medium` | Remote, then extractive | Citation validity at least 90%, blind A/B | **LATER**: highest quality risk; the privacy gain is real, but ship it last. |
| LM7 | **Evidence-sufficiency gate** ("not found in the indexed code" without a model call) | Tiny logistic model on score features | before `explain` | Always call the model | Precision and recall on questions with known answer files versus off-topic ones | **LATER**: needs stable scores (LM3 decision) and labelled outcomes from the question log. |
| LM8 | **Embedding model swap** (BGE-small or E5-small class, 384-d) | Encoder about 130 MB | `rag.py:56-95` | Current MiniLM, then hashed lexical mode | Same index, same questions; recall and MRR; the 0.2 floor at `rag.py:344` must be recalibrated | **LATER**: changing the name forces a full re-embed and re-sync of every branch. |
| LM9 | **NLI citation checker** | Small NLI cross-encoder | after `_valid` | Skip | Hand-label 100 sentences | **DROP for now**: effort high, accuracy on code unknown, false alarms teach users to ignore it. |

### 7.3 Is a tiny classifier we train ourselves worth building for intent routing?

**Yes, but only as a second line behind the rule fix, and only in shadow mode first.**

- **Why not the classifier alone.** The F03 misroute is a three-line rule fix (section 6, rank 3). A trained model on top of unfixed rules would hide the bug, not cure it.
- **What it adds.** The rules are brittle at the show-versus-explain boundary ("find how X retries", "list what calls Y"). The embedding already encodes meaning; a linear head is cheap (under 1 ms) and deterministic. Its real value is the confidence number: when unsure, route to the model, which is the safe direction.
- **What data we can honestly produce.** No real user questions exist yet. Be plain about it:
  1. **Template questions labelled by construction**: about 300, generated from a written taxonomy (show, history, explain, overview) with real symbol, file and folder names pulled from three indexed repositories (DevHive itself and two public ones). The label is the template's intent, not a guess by the rules, so it is not circular. These teach our own phrasing, so they overstate accuracy.
  2. **Hand-written questions from the owner**: about 100, written without looking at the rules or the templates, in the owner's natural wording. **This is the held-out test set. It is never used for training.**
  3. **Real questions from the question log (addition 9)** with thumbs ratings, relabelled by hand every few weeks. These are the only data that will say how it behaves in use.
  4. The 7 questions in `scripts/eval_repo.py` and the question strings in existing tests are a small seed, not a corpus.
- **What we may claim.** Numbers on 1 and 2 are optimistic. The claim to make is: "false-skip under 2% on the owner's held-out set", reported with the set size, and re-measured once 3 has 200 or more questions. Until then the head stays in shadow mode.
- **Cost.** About one M: a training script (numpy logistic regression, no new dependency at run time), the labelled file, the reorder in `answer_question`, the shadow log field, and tests. `sklearn` is needed only if the builder prefers it for training; keep it out of `requirements.txt`.

### 7.4 What the code needs to host a local model safely

All of this is a precondition for LM4, and the first three are bugs the local provider would hit on day one (V8, V9).

1. **Provider entry** (`providers.py`). `Provider` is a frozen dataclass with a fixed URL and mandatory key pattern (`:81-91`). Add `needs_key: bool`, a configurable base URL, and a per-provider request timeout. The local entry has its own `BUCKETS` entry.
2. **Empty-key handling.** A local provider uses a fixed sentinel key and `needs_key=False`. Guard the echo check at `providers.py:183` so it is skipped for an empty key, and keep the `SECRET_VALUE` scan. `router.py:72` must treat `needs_key=False` as "configured".
3. **Never lend a remote key.** Replace the `else` in `workspace_key` (`:93-94`) with an explicit mapping; the local provider returns its sentinel only.
4. **`tpm=0` handling.** In `Bucket.reserve` (`:63`) treat a zero token limit as unlimited, as `rpm` and `rpd` already are (`:61,64`). Add a separate **context budget** per provider (tokens the model can hold, for example the configured `num_ctx`), and make `Plan.budget_tpm` (`router.py:79-82`), `resolve_profile` (`retrieval.py:73-88`) and `prompt_room` (`providers.py:132-135`) use it when the limit is 0. Without this, completion tokens become 0 (V8).
5. **Timeouts.** The 60 s literal at `providers.py:154` becomes per provider (a 4B model on the CPU can need minutes); a 1 s connect timeout so a missing Ollama fails fast.
6. **Context size.** Set `num_ctx` explicitly (native `/api/chat` options, or a Modelfile). Not doing so is the usual cause of silently truncated local prompts (UNVERIFIED for the current Ollama default).
7. **Health check.** `GET {url}/api/tags` (path UNVERIFIED), 1 s timeout, cached about 30 s, and a check that the configured model name is listed. `Plan.routes` skips a local route that fails it, so a stopped Ollama costs nothing. Expose it in `/health` and on the Overview drawer.
8. **Warm-up and keep-alive.** One-token request in the lifespan thread, with a keep-alive so the model stays loaded.
9. **Config** (`config.py`, `.env.example`, `README.md`): `DEVHIVE_OLLAMA_URL`, `DEVHIVE_OLLAMA_MODEL`, `DEVHIVE_OLLAMA_FAST_MODEL`, `DEVHIVE_OLLAMA_CTX`, `DEVHIVE_OLLAMA_TIMEOUT`, `DEVHIVE_LOCAL_TASKS` (default empty). Names only; no values in docs.
10. **Usage and cap.** `usage.over_cap` sums providers (`usage.py:38` per the analyst); exclude the local provider so local calls do not spend the remote allowance; show it as free.
11. **Route order is configuration.** Local entries are always followed by a remote entry, so the app works with no local model.
12. **Label the answer.** `result["llm_provider"]` already carries the name (`llm.py:467-468`); show "answered on this machine" in the trace.
13. **Tests** through `app.providers.httpx` (the project convention): a fake local response, a server-down case with no 60 s wait, the empty-key case, the `tpm=0` case, and "the Gemini key is never sent to the local URL".
14. **Do not touch** the GPU stack: keep in-process encoders on the CPU so VRAM stays free for Ollama.

---

## 8. Recommended scope in three tiers

Sizes are for a Sonnet builder, in the S, M, L units defined at the top. Packages are written so they can run in parallel; the dependencies are in section 9.

### MUST: this redesign

| Item | Reason | Size |
|---|---|---|
| Shell: header, context bar, workspace and repository switchers, avatar menu, drawer component, six page routes with redirects from old URLs, titles, error and not-found and loading pages, focus on route change | Owner requirements 3 and 5; V11 | L |
| Theme: cyan-green and white tokens (teal candidate), light and dark, tree logo and favicon, light code panels, CSS split by role, dead CSS removed | Owner requirement 4; V18 | M |
| Pages rebuilt on the shell: Overview (cards with state, checklist, drawer: Add repository, AI and models, usage), Ask (drawer: scope tree, Recent questions; one-line AI status; partial banner; trace fold), Guide (drawer: contents, export; ask-this-folder links), History (single feed, read-only pull requests, drawer: filters, notes), People (drawer: Add someone, Roles, Audit) | Owner requirement 5; each page one part | L |
| How it works page and rewritten docs (workflow diagrams, readable walkthrough, `PROJECT_GUIDE.md`, `ARCHITECTURE.md`, READMEs, `DESIGN.md`) | Owner requirement 6 | M |
| Honesty fixes in the backend: partial-index disclosure end to end, intent rule fix with tests, citation strip and flag, scheduler leaves failed weeks open, logging, per-question trace line, health fields | V3, V6, V7, V13, V17 | M |
| Sync: lock with 409, `branch_sync_status` table, status shown in shell and cards | V5; A-1 | M |
| `question_log` table with endpoints (list, rate) and the Recent questions UI | F06; feeds trace and the classifier | M |
| Security: S-01, S-02, S-07, S-13, and the key-leak guard for any new provider; tests for each | V1, V2, V14, V9 | S to M |
| Remove the write-to-GitHub UI (create branch, open and merge pull request, create repository), branch-rule UI, role colours; drop the `PUSH` requirement from notes | Principle in section 9; minimalism | S (UI), S (permission) |
| Remove TurboVec and the pgvector write path (code, config, docs, one test) | V10, V12 | S |
| Local model host plumbing (7.4) with tests against a fake server; LM2 symbol expansion; LM3 warm-up, health and measurement script; LM1 intent head in shadow mode with the labelled set and training script | Owner requirement 2 | M + M + S + M |
| Update `scripts/ui-audit/journey.mjs` to the new labels and routes, and re-run `measure.mjs` and `theme-check.mjs` in both themes | The old audit result was for the blue theme (frontend section 6, item 12) | S |

### SHOULD

| Item | Reason | Size |
|---|---|---|
| Sync as a background job with progress and a status endpoint | F04; the lock is the minimum, the job removes proxy timeouts | M |
| Legacy backend sweep: `/members`, `/invitations`, `PUT /auth/github`, `/auth/llm` aliases and legacy key table (with the data copy), `/file-chat`, `/search`, `/tree`, repository `/audit`, the three GitHub write routes; port the tests, keep their permission assertions | Rows 39, 40, 51, 52, 62, 67 to 69. Mechanical but touches about 40 test call sites | M |
| One History feed endpoint replacing `/history` list, `/activity`, `/contributors` | Row 48 | M |
| Merge the three ranking passes into one (and move orchestration out of `routes/memory.py`) | V16 | M |
| Replace Prisma with a sealed cookie | V20 | S |
| Workspace AI switch and local first route for summaries | S-03 | M |
| Unlink repository, rename workspace | F21 | M |
| Security headers, login rate limit, emails only for managers, audit noise and retention | S-09, S-06, S-15, S-08, A-9 | M |
| Answer rating, "new commits since last sync", export as Markdown | Additions 10, 11, 15 | S each |
| Cheap scale fixes: history query limit and `defer`, feature prewarm after sync, usage upsert | F06, F07, F18 | S |
| Evaluation set: at least 60 questions over 3 repositories with expected files, extending `scripts/eval_repo.py` | Needed to decide LM3, LM4, LM8 | M |
| File-selection ranking when over the cap (F02), with a version stamp so it applies on the next sync | V4 | S to M |

### LATER

| Item | Reason | Size |
|---|---|---|
| Local Very-high map step and local Low and Medium answers (LM5, LM6) | Quality risk; needs measurement on the owner's machine | M each |
| Embedding swap (LM8), evidence-sufficiency gate (LM7) | Need the eval set; a swap forces a full re-sync | M each |
| Float32 BLOB embeddings, cached matrix and inverted index or FTS5 | Scale beyond a few thousand chunks (target scale unknown) | L |
| GitHub App with read-only permissions; remove the branch-rule engine and the unused permission bits | Needs an owner decision on hosting and scope | L |
| Alembic or numbered migrations; Postgres test run | Moderate risk today (only nullable columns so far) | M |
| Notifications, session list, delete workspace or account, transfer ownership, data export, multi-worker state | Platform lifecycle; do when the product has more than a few users | L |
| Cross-repository Ask | Changes where the repository switcher lives | L |
| NLI citation checker (LM9) | Parked | M |

Total MUST, rough: about 12 to 16 builder-days across five parallel packages (shell and pages, theme, backend honesty and sync, security and removals, local models). This is an estimate, not a measurement.

---

## 9. Risks and dependencies

### Principle I am applying (state it so builders do not reopen it)

**DevHive reads GitHub; it does not write to it.** The only writes are notes, stored in DevHive. This one rule removes create branch, pull request, merge and create repository, lets History be a pure record, retires the branch-rule UI, and is the precondition for a read-only GitHub App later. Reading a pull request list stays. If the owner wants any of those writes back, they are three small routes that still exist until the legacy sweep.

### Dependencies

1. **Tokens before components.** The theme tokens and the drawer and header components must land before page work, or pages are rebuilt twice. Order: tokens and shell skeleton, then pages in parallel.
2. **History page needs the History feed.** Until the single-feed endpoint exists, the page can read `/commits` (already stored) and the pull-request list; do not build it on `/activity`.
3. **Notes permission change.** The Notes drawer and the removal of the `PUSH` check go together; default Members must be able to write a note on `main` (they currently cannot, `permissions.py:39-40`).
4. **Intent head** needs the eval and labelled files, the embed-then-classify reorder, and the question log (to record disagreement). Rule fix first, head second.
5. **Local provider** needs the `tpm=0`, context-budget and key fixes first (7.4 items 2 to 4), then the provider entry, then routes. Health check before any route is enabled.
6. **Question log and sync status** are new tables, so `create_all` creates them. Avoid new columns on existing tables in this redesign: `add_missing_columns` (`main.py:14-31`) is hand-written and only adds nullable columns.
7. **Partial-index disclosure** needs the sync status table or `BranchSnapshot` fields in the chat result; the banner needs both ends.
8. **Legacy sweep** depends on the test helper for a user's GitHub token (row 67) and the `/auth/llm/groq` test port (row 68); do those two first.
9. **Journey and a11y scripts** (`scripts/ui-audit/`) hard-code labels and classes; update them with the shell or they fail for reasons that are not regressions.

### Risks

| Risk | Why | Mitigation |
|---|---|---|
| **Everything is uncommitted** | `git status` shows the whole redesign baseline as modified and deleted files, one commit in history. A bad build step has no clean revert. | Owner makes a checkpoint commit before the build starts (I did not and must not commit). Builders work on separate files where possible and report every file touched. |
| **Index version bump forces a full re-sync** | Changing chunking or the embedding model changes the profile (`rag.py:42-43`); every branch re-embeds and the summary pass re-spends provider quota. | Do not touch chunking or the model in this redesign. Any selection change (F02) needs its own stamp, because `indexing.py:126` skips an unchanged head. |
| **Owner's dev servers on 3000 and 8000** | The brief says leave them running; `uvicorn --reload` restarts on every backend file edit, so a half-finished edit can break the owner's session. | Builders use ports 3010 and 8010 and a separate `NEXT_DIST_DIR`; backend edits are small and complete. `tsconfig.json` and `next-env.d.ts` are restored with `git checkout --` after Next runs. |
| **Tests are heavy on legacy routes** | About 40 call sites across `test_flow.py`, `test_people.py`, `test_insights.py`, `test_providers.py` use routes slated for removal. Deleting a route can silently delete a permission assertion. | Port each test; never delete an assertion about who may do what. The sweep is SHOULD, not MUST, for this reason. |
| **Security fix side effects** | S-01 changes what happens to a password when someone links Google or GitHub. A legitimate password user loses the password on first link. | Say it on screen once; the recovery flow exists. Add the test first. |
| **Removing writes surprises an existing user** | The owner may use create branch or merge inside DevHive today. | Owner pre-approved; the routes stay until the sweep, so a rollback of the UI is possible. |
| **Classifier trained on our own phrasing** | Synthetic data overstates accuracy. | Shadow mode, a held-out set written by the owner, a stated false-skip target, re-measure on logged questions. |
| **Local model quality and fit** | Ollama is not installed; VRAM is about 5 GB usable; all speeds are estimates. | Plumbing and tests only now; every local task is off by default and remote routes always follow. |
| **Cyan-green contrast** | Bright cyan-green fails 3:1 on white (analyst section 3.3). | Light theme uses the deep teal; bright accent only in the dark theme; measure with the audit tools before sign-off. |
| **Code panels in the light theme** | New Prism palette must reach 4.5:1. | Same lift technique as `CodeView.tsx:22-27`; measure. |
| **Single-process assumptions** | Locks, buckets, jobs and caches are in memory; my sync lock is too. | Document "one uvicorn worker" in the README. A database lease is the multi-worker answer (LATER). |
| **Sizes are estimates** | Nothing here was timed. | Treat S, M, L as planning labels. |
| **Unverified claims carried forward** | See the end of section 2. | Builders re-verify any item marked "Not verified (analyst)" before changing code for it. |
