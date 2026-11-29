# How DevHive works, and where to look in the code

This is the guide for people reading the DevHive code. It follows the real code path of each flow, names the files and functions where each step happens, and says where to look when something goes wrong. The in-app "How it works" page (`frontend/components/how/`) tells the same story to users. The diagrams here match it.

If this guide and an older document disagree, trust this guide and the code. Names in `code style` are real: file paths are relative to `DevHiveMain/`, and a function is written `module.function`, for example `sync_jobs.run_sync`. Line numbers are left out on purpose, because they change.

## Start here

Read sections 1 and 2 first. They take two minutes. Then read the flow you care about: sync (section 3), ask (section 4) or access control (section 5). Keep section 8 open while you work. It is a table from "something is wrong" to "look here".

Three words cause most of the confusion, so learn them now:

- **Workspace** is what the pages call a project. In the code and the API it is still `Project`, the `projects` table and the `/projects/...` routes.
- **Scope** is where an answer may look: which folders or files. **Depth** is how much effort the answer gets. Scope decides the source of knowledge. Depth decides quality only. Every depth covers every folder in the scope.
- **Sync** copies a branch of a GitHub repository into DevHive's own database. **Ask** answers a question from that copy, never from GitHub live.

The code has two halves. `backend/` is a FastAPI service (Python). It owns all data and all rules. `frontend/` is a Next.js app (React). It draws the pages and passes every call to the backend with the person's session token.

## 1. What DevHive is

DevHive is a workspace that remembers why code changed. You sign in, create a workspace, and link one or more GitHub repositories. DevHive reads a branch of each repository: its commits and its code files. It cuts the code into small pieces, turns each piece into a numeric fingerprint, and stores everything in its own database. You then ask questions in plain English, for example "where is the weekly sync scheduled" or "who last changed the login code". DevHive finds the matching code and commits and answers with the code locations, commits and authors it used, so you can check the answer yourself. Some simple questions are answered straight from the stored index with no AI. The rest go to an AI model, which sees only the pieces DevHive selected. The index is a bounded copy: very large repositories are only partly indexed, and DevHive says so.

## 2. The model in five lines

**In.** A GitHub repository, linked to a workspace, and the people allowed to see it.

**Sync.** DevHive reads the branch: recent commits with their diffs, then up to a fixed number of code files (400 by default). It cuts files into pieces of about 25 lines, turns each piece into a numeric fingerprint, and records how much of the branch it covered.

**Ask.** A question carries a scope (which folders may be used) and a depth (how much effort). Keyword search and meaning search are combined, grouped by folder, and trimmed to a budget.

**Out.** Either a direct answer from the index (no AI), or an AI answer whose every claim points at numbered evidence. Code windows, commits and authors are shown beside it, with a fold that says how the answer was found.

**Guard.** Roles and per-repository limits decide who sees what. DevHive never changes anything on GitHub except revoking its own access and exchanging sign-in codes. The only things people write are notes, stored in DevHive.

The limits, in plain words: the index may cover only part of a large repository, and DevHive says so. AI answers send code excerpts to Groq or Gemini unless the workspace turns that off or a local model answers. A sync happens when someone asks for one or on Sunday, not live.

## 3. Sync

A sync copies one branch into DevHive. It reads commits and files from GitHub, cuts the files into pieces, fingerprints the pieces and stores everything. It writes nothing to GitHub.

```mermaid
flowchart TD
  A["Sync button, or Sunday 02:00 India time"] --> B{"Is this branch already syncing?"}
  B -- "yes" --> B1["Manual: 409 already syncing. Weekly: counted as refreshed"]
  B -- "no" --> S["Mark the branch as running"]
  S --> C["Read new commits from GitHub: up to 200 manual, 100 weekly"]
  C --> D["Store commits, file lists and diffs"]
  D --> E["Fingerprint each new commit"]
  E --> F{"Did the newest commit change, or the embedding model?"}
  F -- "no" --> J["Record status and coverage"]
  F -- "yes" --> G["List the tree and pick files, up to the limit of 400 by default"]
  G --> H["Cut files into chunks of about 25 lines, find definitions and imports"]
  H --> I["Fingerprint new chunks, reuse unchanged ones"]
  I --> K["Score file importance, write file and folder summaries and the guide from the code"]
  K --> J
  J --> L["In the background: an AI model rewrites the summaries, if allowed"]
```

### Who starts a sync

There are two ways in.

1. **A person presses Sync.** The route is `POST /repositories/{repo_id}/sync` in `backend/app/routes/repositories.py` (`sync_repository`). It checks `view_repository` and `sync_repository` on the branch. The page calls it with `background=true`. The route then returns 202 at once and the page polls `GET /repositories/{repo_id}/sync-status` (`repository_sync_status`) about every two seconds. Without `background` the request waits for the whole sync.
2. **The weekly run.** `main.create_app` starts a thread, `scheduler.weekly_sync_loop`, when `DEVHIVE_WEEKLY_SYNC_ENABLED` is on. Once a minute it calls `scheduler.run_due_sync`. That does nothing unless it is Sunday in India time (`scheduler.due_week`) and the hour (default 02:00, `DEVHIVE_WEEKLY_SYNC_HOUR`) has passed. `scheduler.claim_week` takes a lease in the table `weekly_sync_runs`, so two server processes never run the same week. `scheduler.refresh_selected_branches` then goes through every repository. For each one it syncs the default branch and every branch that was synced before. It limits itself to 100 commits per branch. A week with failures stays open and is tried again after 30 minutes (`RETRY_DELAY`). A branch that is busy counts as done.

### The slot and the status row

`sync_jobs.run_sync` is the one entry point that both ways use. It does this, in order:

1. `sync_jobs._take` claims the slot for the pair (repository, branch). The slot lives in memory. If it is taken, `SyncBusy` is raised, and the route turns that into 409.
2. It writes a `running` row in the table `branch_sync_status` (`_mark_running`).
3. It runs `syncing.sync_branch` (below) and, on success, writes `done` with the counts (`_mark_done`). On any error it writes `failed` with a short message (`_mark_failed`). The full traceback goes to the server log, logger `devhive.sync`, which also gets one summary line per sync.
4. It always releases the slot.
5. After a successful sync it warms the search cache for the branch (`sync_jobs.warm_features`), so the first question afterwards does not pay for building it. A warm-up failure is logged on `devhive.sync` and never fails the sync.

While a sync runs, `sync_jobs.stage` says where it is: `commits`, `files` or `saving`. If the server restarts during a sync, the row says `running` but no slot is held. `sync_jobs.status_json` notices and reports it as `failed` with the text "Interrupted: the server restarted during this sync."

`sync_jobs.start_background` does the same work in a daemon thread and then calls the `after` step (the summary rewrite) on success.

### Commits

`syncing.sync_branch` asks GitHub (`github.GitHubClient.commits`) for the newest commits. A manual sync asks for up to 200, the weekly run for 100. Without any GitHub token the limit drops to 5 (`ANON_COMMIT_LIMIT`), because anonymous reads are rationed. Only commits DevHive has not stored yet are fetched in detail, up to 8 at a time. For each new commit it stores a `commit_records` row: author, date, message, the list of changed files (up to 100) and a shortened diff. It then builds one text per commit and fingerprints all of them in one batch (`rag.embed_many`). Each fingerprint is stored as a `memory_chunks` row of kind `commit`.

### Files

`indexing.index_branch_files` decides whether files need a re-read. If the newest commit equals the stored snapshot (`branch_snapshots`) and the embedding model did not change, it returns the stored counts and does nothing. Otherwise:

1. **List and filter.** It reads the file tree from GitHub. It keeps text files (`_is_text_path`), skips vendored folders such as `node_modules` and `third_party` (`_vendored`), skips files over 200,000 characters, and skips paths that look like secrets: `.env`, `secret`, `credential`, `private_key` (`_safe_path`).
2. **Pick.** `indexing._select_files` keeps room for code first, then documents and settings, then tests, by quota (75, 17 and 8 percent of the limit). The limit is `DEVHIVE_MAX_INDEX_FILES` (30 to 2000, default 400). It is 30 when there is no tarball download and no GitHub token.
3. **Read.** `indexing._read_files` downloads the branch as one tarball and falls back to one request per file.
4. **Cut.** `chunking.chunk_source` cuts each file into chunks of about 25 lines (`TARGET_LINES`), starting at a definition where it can, with a few lines of overlap. `chunking.definitions` finds functions, classes and headings; they become `symbols` rows. `file_graph.dependencies` finds which file imports or includes which, stored in `file_dependencies`.
5. **Fingerprint and reuse.** Each chunk has a header line plus its code. If a chunk with the same text and the same file purpose line already exists, its stored fingerprint is reused. Only new chunks go to `rag.embed_many`. This is why a second sync of unchanged code is cheap.
6. **Replace.** The old chunks, symbols, dependencies and file records of the branch are deleted and the new ones are written, in one transaction.

### Importance, summaries and the guide

Still inside `indexing.index_branch_files`, using `backend/app/summaries.py`: `file_importance` scores how central each file is (named like its folder, an entry point, imported by others; lower for tests, documents and headers). `extractive_file_summary` and `rebuild_extractive` write a short summary for each file, one for each folder and the reading guide (tables `file_meta`, `folder_summaries`, `repo_guides`). These come from the code itself. They use no AI. A summary an AI wrote earlier is kept when the file did not change.

### Coverage

The index may hold only part of a branch. `indexing.index_branch_files` records how many files were eligible, how many were indexed, the limit, and the reasons if partial: `file_cap` (more files than the limit), `tree_truncated` (GitHub cut the list) or `unreadable` (a chosen file could not be read). `sync_jobs.coverage_for` returns this as one object (`indexed_files`, `eligible_files`, `file_cap`, `partial`, `reasons`, `known`). It reaches the user three ways: the context bar and Overview card, a banner on Ask, and a sentence in answers (see section 4).

### The background summary pass

After a successful sync, the route (or the weekly run) calls `summaries.schedule_upgrade`. It runs `summaries.upgrade` in a daemon thread, one per branch at a time. `upgrade` has a model rewrite the plain summaries in better language. It does this for at most 40 files (`DEVHIVE_SUMMARY_FILES`), the most important ones first, then for the top-level folders and the guide. It does nothing unless `DEVHIVE_SUMMARIES` is on, a key or a local model can answer the `summarize` job, the workspace's "summaries" switch allows it, and the daily cap is not used up. A failure is logged and never reaches a request.

### What each table holds after a sync

| Table | What it holds |
|---|---|
| `commit_records` | One row per imported commit: sha, author, date, message, changed files, shortened diff |
| `memory_chunks` | One fingerprint per commit (kind `commit`) and per commit note (kind `tcc`) |
| `file_chunks` | One row per code chunk: path, line range, symbol, text, fingerprint |
| `symbols` | Named definitions with line ranges, for "where is X" lookups |
| `file_meta`, `folder_summaries`, `repo_guides` | Importance and summaries, and the reading guide |
| `file_dependencies` | Which file imports or includes which |
| `branch_snapshots`, `branch_graph_states` | The commit the files were read at, and when |
| `branch_embedding_states` | Which embedding profile the branch was built with |
| `branch_sync_status` | Running, done or failed, with counts, error and coverage |
| `weekly_sync_runs` | One row per Sunday: the lease and how many branches finished or failed |

## 4. Ask

A question is answered from the index, not from GitHub live. (One exception: a question about a single file that is not in the index reads that file live, see step 8.) Scope decides where DevHive may look. Depth decides how much effort it spends.

```mermaid
flowchart TD
  Q["Question, scope, depth"] --> P{"May this person read the repository?"}
  P -- "no" --> X["404 or 403: answered as if it does not exist"]
  P -- "yes" --> C{"Same question on the same commit already answered?"}
  C -- "yes" --> R["Saved answer"]
  C -- "no" --> U["Read the question by rules: show, history, overview or explain"]
  U --> S["Keyword and meaning search inside the scope"]
  S --> W["Best code windows per folder, within the depth budget"]
  W --> H["Add commits, notes and people around that code"]
  H --> D{"Show or history question at Brief or Balanced?"}
  D -- "yes" --> N["Answer from the index, no AI"]
  D -- "no" --> M["AI model: local first if enabled, then Groq or Gemini"]
  M --> V["Check citations, flag an answer with none"]
  N --> O["Answer, evidence, How this was found"]
  V --> O
  R --> O
  O --> L["Saved to your recent questions"]
```

The diagram is the short version. The steps below follow `routes/memory.answer_question` in the order the code runs them. Two small differences from the diagram: the code reads the question (`query.understand`) just before the cache lookup, because the cache key needs it, and the optional small classifier (`intent_model.judge`) runs after retrieval, at the route decision.

### Scope and depth

**Scope** is a list of folders or files. Empty means the whole branch. `scope.normalize_scope` cleans it (at most 50 entries, a folder covers what is inside it). Search only sees chunks inside the scope (`scope.scope_clause`).

**Depth** has four levels. The pages call them Brief, Balanced, Detailed and Deepest. The code calls them `low`, `medium`, `high` and `very_high`. The numbers are in `retrieval.DEPTH_PROFILES`.

| Page label | Code name | Evidence sent, at most | Sections per folder, at least | Notable |
|---|---|---|---|---|
| Brief | `low` | 5,000 characters | 1 | No re-ranking, no file history in the evidence, one model call |
| Balanced | `medium` | 10,000 | 2 | Adds the recent history of each file. Re-ranking allowed |
| Detailed | `high` | 30,000 | 3 | A small model first suggests search words (`routes/memory.query_hint`) |
| Deepest | `very_high` | Not a search budget: whole files | n/a | Not answered by this path. `POST /chat` with `very_high` answers 422. Deepest is an explain run: it reads the files related to the question, one step at a time, saves a note on each, and writes the answer from the notes (see "Explain runs" below). `very_high` stays in `DEPTH_PROFILES` only as a ranking profile |

`retrieval.resolve_profile` lowers these caps when the first provider that will answer cannot carry that much per minute. Depth never narrows the scope. Every folder in the scope gets a digest line in the evidence (`retrieval.folder_digests`). What depth changes is how much code and history are shown for each folder. A pointed question ("where is `claim_week`") reads code from only the few best folders (`FOCUS_FOLDERS` is 3). An overview question or a scope of two or more entries gives every folder code excerpts (`retrieval.is_broad`). The depth plays no part in that: a pointed question stays pointed at every depth, Deepest included.

### The steps

1. **Who may ask.** `routes/memory.chat_memory` calls `permissions.repository_for` (member of the workspace, and the repository is not hidden by a repository limit; otherwise 404). `memory.prepare_chat` then checks `view_repository` and `view_memory` on the branch (otherwise 403, recorded in the audit log) and normalises the scope. Deepest questions do not come here: `POST .../chat` with depth `very_high` answers 422 and names `POST .../explain-runs`, which the page uses instead (see "Explain runs" below).
2. **Coverage.** `sync_jobs.coverage_for` is read once at the top, so every later step can mention a partial index.
3. **Saved answer.** `answer_cache.head_sha` gives the indexed commit. `answer_cache.make_key` builds a key from the repository, branch, commit, embedding profile, scope, depth, the question wording (case and spacing ignored) and the asker's rights on the branch (`permissions.effective_bits`). The key also holds the query-expansion setting and the reranker name (`answer_cache.retrieval_setting`), so an answer made under one setting is never served under another. `answer_cache.lookup` reads the table `answer_cache`. A hit costs no model call and skips everything below. Only model answers with status `ok` are saved. `retention.purge` deletes rows older than 14 days, or built for a commit the branch has since moved past. Switching the workspace's outside-AI answers off deletes that workspace's saved answers at once.
4. **Read the question.** `query.understand` and `query.classify` use rules only, no model. The kinds are `show`, `history`, `overview` and `explain`. A question with nothing specific in it ("tell me about this") becomes an overview of the scope. A short follow-up such as "show its code" borrows the file names of the previous answer for the search text, but never changes the scope.
5. **Size the evidence.** `retrieval.resolve_profile` takes the budget from `router.Plan.budget_tpm`, which is the token budget of the first provider on the route.
6. **Build the search text.** The text is the question, plus names from the branch's own symbols if `DEVHIVE_QUERY_EXPANSION=symbols` (`expand.expand`, off by default), plus, at Detailed, and when a Deepest run starts, a line of likely identifiers from a small model (`routes/memory.query_hint` calls `query.rewrite`). The hint is an outside AI call, so the workspace "answers" switch covers it.
7. **Retrieve.** `rag.embed` fingerprints the search text. `retrieval.retrieve_evidence` then does the work:
   - `rag.branch_file_chunks` loads every chunk of the branch inside the scope. It returns nothing if the branch was built with another embedding profile.
   - `rag.hybrid_rank` scores each chunk two ways: cosine similarity of fingerprints, and BM25 on identifier-aware words. It merges the two rankings by rank (reciprocal rank fusion) and adjusts: a symbol or file name that matches the question ranks higher; licence banners, import lists and bare headers rank lower.
   - From Balanced up, `rerank.rerank` may re-score the best hits with a small model, if `DEVHIVE_RERANK_MODEL` is set (off by default).
   - `retrieval.symbol_chunks` puts a definition that the question names at the top.
   - `select_per_folder`, `expand_windows` and `budget_windows` keep the best chunks per folder, grow each into a window (about 25 lines at Brief, about 60 at Detailed), drop weak windows for a pointed question and cut to the depth's budget.
8. **Fallbacks.** If a pointed question matches nothing in the scope, `answer_question` retries as an overview. If the question is about one file that is not in the index, it reads the file live (`memory.read_file_answer`). If there is nothing to search, `memory.index_problem` explains why (not synced, built with an older version, empty scope) and the answer says so with status `no_safe_evidence`.
9. **History and notes.** `memory.branch_history` loads the newest imported commits and their notes. `memory.file_review_data` adds, for each code window, the commits that touched the file, its main authors, notes and imports. `rag.search` adds commit and note matches inside the scope. They join the evidence for who, when and why questions.
10. **A plain answer is built first.** `memory.extractive_answer` writes a readable summary from the index alone. It is the fallback when no model answers.
11. **No AI, or AI.** `query.skips_ai` is true for `show` and `history` questions at Brief and Balanced, when there is matching code and the question is specific. Then `answers.show_answer` quotes the best code, or `answers.history_answer` lists the commits and people. No model is called. The optional intent head (`intent_model.judge`, off by default) can only veto this: it can send a question back to the model, never create a no-AI answer. Everything else goes to `llm.explain`.
12. **The model.** `llm.explain` first reads the workspace policy (`router.workspace_policy`). It builds the route with `router.Plan` and refuses if nothing can answer (`workspace_off`, `not_configured`), if the workspace spent its daily allowance (`budget_reached`, `usage.over_cap`), or if the person asked more than 20 times a minute (`rate_limited`). `llm._build_evidence` numbers the evidence blocks `[S1]`, `[S2]` and so on, and leaves out secret-looking paths and text. `router.Plan.ask` tries each provider for the job in order and calls `providers.call`. Brief and Balanced try Groq then Gemini. Detailed tries Gemini then Groq, and so do the steps of an explain run. A local model goes first only for jobs listed in `DEVHIVE_LOCAL_TASKS`. A person's own key comes before the workspace key (`router.resolve_key`).
13. **Check the citations.** `llm.check_citations` removes labels that point at no evidence. An answer with no valid label is still shown, but with status `uncited` and a warning, and it is not saved. An answer that says plainly that the evidence does not answer the question needs no label.
14. **Finish.** A partial index adds a sentence to answers built without a model. `routes/memory.conclude` builds the trace, saves the question, saves the answer in the cache when allowed and writes one log line (logger `devhive.ask`, counts only).

### Statuses you will meet

| `llm_status` | Meaning |
|---|---|
| `ok` | A model answered and cited the evidence |
| `uncited` | A model answered, but no valid citation was left. Shown with a warning, not saved |
| `partial` | An explain run: some files could not be read, or the final step failed and the folder notes are shown instead. Listed under "Not covered". Never saved |
| `not_needed` | A no-AI answer from the index |
| `not_configured` | No provider is set up |
| `workspace_off` | The workspace forbids outside AI and no local model can answer |
| `budget_reached` | The workspace's daily token cap is used up |
| `rate_limited` | A provider or the per-person limit is busy |
| `no_safe_evidence` | Nothing safe to send, or nothing indexed |
| `unavailable` | The provider failed. The summary built from the index is shown instead |

### The trace and the question log

`routes/questions.build_trace` writes how an answer was found: numbers and labels only (intent, route taken, depth, candidates, windows, folders covered, provider, tokens, citation counts, duration, coverage). It holds no question text, no code and no answer text. `routes/questions.record_question` saves a row in `question_log` for the asker: the wording (first 300 characters), depth, scope, route and the trace, but not the answer. Only the author can list, rate or delete their rows (`questions.own_question` answers 404 to anyone else). If the database is busy, for example during a sync, the answer is still returned and the question is not saved (`questions.save_side_records`).

Recent questions are deleted after 90 days. `retention.purge` does this once a day, from the weekly scheduler thread and from the explain worker (see the table in section 7). With both `DEVHIVE_WEEKLY_SYNC_ENABLED` and `DEVHIVE_EXPLAIN_WORKER` off, nothing is purged.

### Explain runs: Deepest and the Guide walkthrough

Two features share one engine. **Deepest** on the Ask page answers a question by reading the files related to it. **Explain this code** on the Guide page walks through a whole repository or one folder, with no question. Both are a *run*: a list of steps saved in the database one by one, worked on by a background thread, so a restart, a reload or closing the page does not lose it.

```mermaid
sequenceDiagram
  participant P as Page (Ask or Guide)
  participant R as routes/explain.py
  participant E as explain_runs.py
  participant D as Database
  participant W as explain_worker.py thread
  participant M as Groq or Gemini
  P->>R: POST explain-runs/estimate
  R->>E: estimate_run, no model call
  E-->>P: steps, calls, tokens, minutes, or why it is blocked
  P->>R: POST explain-runs
  R->>E: create_run: policy, dedupe, plan
  E->>D: save the run, its steps and its files (queued)
  R-->>P: 202 with the run id, kept in ?run=
  W->>D: claim the run: lease for 60 s
  loop every step
    W->>W: checks: cancel, rights, policy, daily cap, same commit, request quota
    W->>M: whole files, the overview, the question
    M-->>W: one section per file
    W->>D: one transaction: step, files, saved notes, counters, rev + 1
  end
  W->>M: fold the notes by folder, then write the final answer
  W->>D: answer, result, status done or partial
  loop every 2 s (6 s while waiting)
    P->>R: GET explain-runs/id?after_rev=N
    R-->>P: only the steps and files that changed, progress, wait text
  end
```

What each part does, in the order the code runs it:

1. **Estimate.** `explain_runs.estimate_run` plans the run without a model call and reports steps, calls, tokens and minutes per route. The minutes follow the provider's per-minute token limit: with Groq's free 7,000 tokens a minute a long walkthrough takes many minutes, and the page shows the estimate before Start. More than 150 steps, or more than the day's request quota or the workspace cap, makes the estimate `blocked` and Start is off.
2. **Create.** `explain_runs.create_run` checks the workspace policy (409 `workspace_off`, `not_configured` or `budget_reached`), returns the person's identical finished run unless `fresh` (`reused`), joins an identical walkthrough that is still going (`joined`), refuses a third active run (429), plans and saves. `routes/explain.prepare_run` first makes the same checks as a question.
3. **Select.** A question run takes search matches (seeds), one hop of `file_dependencies` each way (neighbours) and named files, up to `DEVHIVE_EXPLAIN_QUESTION_FILES` (40 by default). A walkthrough takes every indexed file in scope, up to `DEVHIVE_EXPLAIN_MAX_FILES` (300), in the guide's reading order. Secret-looking files are never sent.
4. **Pack.** `explain_runs.pack` fits whole files into steps sized for the smallest route, so a Groq fallback never cuts a step. A big file is split at chunk boundaries.
5. **Claim and work.** `explain_worker.Worker.claim` takes the run with a lease. `work` runs the checks (`preflight`) before each step, `execute` makes the call, `save_ok` writes the result in one transaction. The overview of the repository, frozen at the start, goes with every step.
6. **Retry.** `explain_worker.Worker.execute` waits 20, 60 and 120 seconds after a rate-limited, unavailable or empty reply (an empty reply doubles the reasoning headroom), then marks the step `failed` and goes on. Three failures in a row make the run wait five minutes.
7. **Fold and finish.** `explain_runs.run_fold_part` writes one note per folder, then the final answer. `finalize_run` sets `done`, or `partial` with a "Not covered" list. A run with a failed or skipped file is never saved as a finished answer.
8. **Watch.** `useExplainRun` polls `GET .../{run_id}?after_rev=N`. The route calls `explain_worker.ensure_running`, so even after a reload a dead worker thread is started again.

What happens after a restart:

```mermaid
flowchart TD
  A["Server stops or reloads mid-run"] --> B["Lease runs out within 60 s"]
  B --> C["A worker thread starts, or the page's next poll wakes it"]
  C --> D["It claims the run and puts steps left running back to pending"]
  D --> E{"More than 5 resumes?"}
  E -- "yes" --> F["Run failed: interrupted"]
  E -- "no" --> G["Carries on at the first unfinished step. Saved steps are not called again"]
```

A run can also be `waiting` (a rate limit or the day's request quota, time fixes it) or `paused` (outside AI switched off, no key, the daily cap, or a new commit; a person must act, or midnight must pass). The person can Cancel, Resume (with "Restart on the new commit" after a new sync) or delete it. The log lines for a run come from the logger `devhive.explain`.

## 5. Access control

Every request passes the same four checks, in this order.

```mermaid
flowchart TD
  A["Request"] --> B{"Signed in?"}
  B -- "no" --> B1["401: sign in"]
  B -- "yes" --> C{"Owner or member of the workspace?"}
  C -- "no" --> N["404: not found"]
  C -- "yes" --> D{"Limited to some repositories, and this is not one?"}
  D -- "yes" --> N
  D -- "no" --> E{"Does the role allow this action on this branch?"}
  E -- "no" --> E1["403, recorded in the audit log"]
  E -- "yes" --> F["Allowed"]
```

1. **Signed in.** The signed-in pages sit under `frontend/app/(app)/layout.tsx`, which sends a visitor without a session to `/login`. The browser never talks to the backend directly. It calls `/api/backend/...` (`frontend/app/api/backend/[...path]/route.ts`), which adds the session token, checks that writes come from this site and caps the body at 50 KB. The backend turns the token into a user in `deps.current_user`, which calls `security.authenticated_user`. A missing or expired token gives 401.
2. **Member.** `permissions.project_for` returns the workspace only for its owner or a member. For anyone else it answers 404, the same as for a workspace that does not exist.
3. **Repository limit.** A member can be limited to some repositories (`memberships.repo_limited` and `member_repo_access`). `permissions.repo_limit` returns the allowed set, or nothing for no limit (the owner is never limited). `permissions.repository_for` answers 404 for a repository outside it, so it does not exist for that person. Giving access is limited too: `permissions.require_scope_within` stops a limited person from granting repositories they cannot see.
4. **Role and branch.** `permissions.effective_bits` computes the permission bits: all of them for the owner, otherwise the role's bits plus the always-granted read set, adjusted by the best matching branch rule (`branch_overrides`). `permissions.require_permission` raises 403 and writes an audit row when the bit is missing.

Two helpers guard changes to people: `permissions.require_can_give` (nobody can hand out a role holding permissions they lack) and `permissions.require_can_change` (nobody can change the owner, or someone with more access than themselves).

### Roles

The owner is above all roles and cannot be changed. A new workspace starts with three roles (`permissions.DEFAULT_ROLES`), made by `routes/projects.create_project`:

| Role | Extra permissions on top of the read set |
|---|---|
| Viewer | none |
| Member | push, write notes, create branch |
| Admin | add repositories, push, merge, write notes, read the audit log, create branch, manage people |

Every role can read, ask and sync. These four are the read set (`permissions.READ_PERMISSIONS`): `view_project`, `view_repository`, `view_memory` and `sync_repository`. They cannot be taken away.

Default branch rules (`permissions.DEFAULT_BRANCH_RULES`) deny Members push and merge on `main` and `development`, and deny Viewers push, merge and notes on every branch.

The permission bits `push`, `merge` and `create_branch` still exist. They are leftovers from routes that changed GitHub, and they have no effect on what DevHive does to GitHub. Roles that already hold them still load, and the branch-rule engine still honours them. But `GET /permissions` (the list the role editor reads) no longer offers them (`routes/projects.GITHUB_WRITES`), so a role edited in the UI drops them. The default Member and Admin roles still hold them.

**What a Viewer can and cannot do.** A Viewer can open every page they can reach, ask questions, rate and delete their own questions, and press Sync. A Viewer cannot write notes, add or unlink repositories, manage people, change roles or read the audit log.

**What a Member can do beyond that:** write commit notes and file notes (`routes/memory.submit_tcc`, `add_file_note`, which need `write_tcc`). **An Admin can also** add and unlink repositories, manage people and read the audit log. Only the owner can rename the workspace, create or edit roles and branch rules, and change the AI policy (`permissions.owner_only`).

### The audit log

The table `audit_events` is written by `permissions.log`. It records:

- refused actions (`require_permission` and the other guards),
- security events: sign-in, failed sign-in, password reset, saving or deleting a personal AI key, connecting or disconnecting GitHub or Google, securing an unproven account (`routes/auth.py`),
- changes to people, roles, branch rules, repositories, the AI policy and notes, and syncs.

Most allowed reads are not recorded. Asking a question writes no audit row either. A question is kept in the author's own question log instead. The permission name stays in the audit row, but the person who is refused sees a plain sentence, for example "Your role does not allow this." (`main.plain_refusal`, one handler for every 403). The owner and anyone holding `view_audit` can read the log: `GET /projects/{project_id}/audit` (`routes/projects.project_audit`, newest first, 200 rows at most per page). To page, send `before` and `before_id` (the `created_at` and `id` of the last row you have). That continues exactly after that row even when several rows share a timestamp. `before_id` without `before` gives 422. The People page shows the log in `frontend/components/people/AuditPanel.tsx`. The panel sends both, so rows that share a timestamp are not skipped between pages. `retention.purge` deletes audit rows after 365 days.

### What DevHive does to GitHub

DevHive never changes anything on GitHub except revoking its own access and exchanging sign-in codes. It reads commits, trees, files, open pull requests, collaborators and account details (`backend/app/github.py`, the `GitHubClient` methods all go through a GET). The two other calls are `exchange_code` (finish a sign-in) and `revoke_grant` (when a person disconnects GitHub, `routes/auth.disconnect_github`). There are no routes to create a repository, a branch or a pull request, or to merge one, and no write method on the client. `register_repo` still asks GitHub whether the person has push rights on a repository before linking it. That is a read of a flag, and it is odd now that DevHive never pushes.

## 6. Local models

DevHive can run four small parts on this machine. All four are off by default, and with none switched on DevHive behaves as if they did not exist.

| Part | Module | What it does | Switch (default) |
|---|---|---|---|
| Local generation host | `app/local_models.py`, the `ollama` entry in `app/providers.py` | Lets Ollama answer or summarise instead of Groq or Gemini | `DEVHIVE_OLLAMA_MODEL` and `DEVHIVE_LOCAL_TASKS` (both empty) |
| Symbol-table query expansion | `app/expand.py` | Adds likely identifiers from the branch's own symbols and file names to the search text. No model | `DEVHIVE_QUERY_EXPANSION` (`off`) |
| Reranker | `app/rerank.py` | A small cross-encoder re-scores the best search hits | `DEVHIVE_RERANK_MODEL` (empty) |
| Intent head | `app/intent_model.py`, `scripts/train_intent.py` | A tiny trained check on the rules' choice to answer without AI. It can only veto | `DEVHIVE_INTENT_MODEL` (`off`; `shadow` only records) |

### How each one plugs in

- **Local generation.** `router.routes_for(task, settings)` puts `ollama` first for a job listed in `DEVHIVE_LOCAL_TASKS` when `local_models.is_ready` says the host is configured, allowed, reachable and has the model. The allowed jobs are `summarize`, `rewrite`, `map`, `answer_low` and `answer_medium` (`config.LOCAL_TASKS`). The remote routes always follow, so a stopped Ollama costs nothing but a skipped route. `local_models.health` asks Ollama which models it has (cached for 30 seconds) and feeds `GET /health` and the AI section of Overview. `providers.call` sends the request to `/api/chat` on `DEVHIVE_OLLAMA_URL`. The URL must be on this machine unless `DEVHIVE_OLLAMA_ALLOW_REMOTE` is set, because the pages say "answered on this machine". Local tokens are free and never count toward the daily cap (`usage.FREE_PROVIDERS`). A workspace that forbids outside AI keeps only local routes (`router.is_local`, `Plan.routes`).
- **Query expansion.** `routes/memory.answer_question` calls `expand.expand` when the setting is `symbols`. It adds at most 6 names that really exist in the branch.
- **Reranker.** `retrieval.retrieve_evidence` calls `rerank.rerank` from Balanced up. If the model cannot load, the order is left as it was. `health.warm` loads it at start-up.
- **Intent head.** `routes/memory.answer_question` calls `intent_model.judge`. In `shadow` it only records the label and confidence in the trace and in `question_log`. In `on` it can veto a no-AI answer. It needs a file trained with the same embedding model as the one in use. It is read from `backend/app/data/intent_head.json`.

### Why they are off

Each part needs something extra: Ollama installed and a model pulled, a cross-encoder downloaded, or training data. None has been measured on a real repository yet. The head's shipped numbers come from questions written by the builders, so they say the code works and say little about real questions. The measurement scripts print the rule for switching each one on: `backend/scripts/eval_repo.py --compare hint` and `--compare rerank`, `backend/scripts/eval_intent.py` and `backend/scripts/measure_local.py`. `backend/scripts/fake_ollama.py` is a stand-in server, so the plumbing can be tried without installing Ollama.

`GET /health` shows the state of each part (`health.report`). For setup steps, see `backend/README.md`.

## 7. Repository map

```mermaid
flowchart LR
  subgraph BR["Browser"]
    P["Pages: Overview, Ask, Guide, History, People, How it works. Also Account and sign-in"]
  end
  subgraph NX["Next server"]
    X1["/api/backend: adds the session token"]
    X2["/api/session: sign in and out"]
    X3["/api/github: connect GitHub"]
  end
  subgraph FA["FastAPI backend"]
    R["routes"]
    PM["permissions"]
    subgraph SY["Sync"]
      SC["scheduler"] --> SJ["sync_jobs"]
      SJ --> SN["syncing, indexing, chunking, summaries"]
    end
    subgraph AS["Ask"]
      AQ["routes/memory answer_question"]
      AQ --> QY["answer_cache, query, intent_model, expand"]
      AQ --> RT["retrieval, rag, rerank"]
      AQ --> AN["answers"]
      AQ --> LL["llm"]
      LL --> RO["router"]
      RO --> PV["providers, local_models"]
    end
    subgraph EX["Explain runs"]
      ER["routes/explain"] --> EN["explain_runs"]
      EW["explain_worker threads"] --> EN
      EN --> RO
    end
    R --> PM
    R --> SJ
    R --> AQ
    R --> ER
  end
  P --> X1
  P --> X2
  P --> X3
  X1 --> R
  X2 --> R
  X3 --> R
  SN --> GH[("GitHub, read only")]
  PV --> AI[("Groq, Gemini, Ollama")]
  R --> SB[("Supabase, optional sign-in")]
  R --> DB[("SQLite or Postgres")]
```

### Backend: `backend/app/`

| File | What it does |
|---|---|
| `main.py` | Builds the app: creates tables, adds missing columns (`add_missing_columns`), copies old stored keys once (`copy_legacy_keys`), starts the warm-up, weekly and explain-worker threads, mounts the routes, turns permission 403s into plain sentences, serves `/health` |
| `config.py` | `Settings.from_env`: every setting, with its default and checks |
| `database.py` | The database engine (SQLite or Postgres) |
| `models.py` | Every table (section 9) |
| `schemas.py` | The request bodies the routes accept |
| `deps.py` | Shared route helpers: the database session, the settings, the signed-in user |
| `security.py` | Password hashing, session tokens, encryption of stored keys and tokens |
| `supabase_auth.py` | Checks a Supabase sign-in token (optional sign-in with Google or email) |
| `permissions.py` | Roles, permission bits, repository limits, the guards, the audit `log` |
| `scope.py` | Folder and file scope: validation, the SQL filter, grouping by folder |
| `github.py` | The GitHub client: reads only, plus the sign-in code exchange and the revoke of DevHive's own grant |
| `scheduler.py` | The weekly sync: due date, lease, retry. Its loop also runs the daily retention purge (the explain worker runs it too) |
| `retention.py` | Deletes old rows: expired sessions, reset records (30 days), audit (365), question log (90), weekly runs (180), saved answers (14 days or an older commit), explain runs (90 days, or active and idle for 7), saved file explanations (unused for 120 days, or 14 days with no matching file) |
| `sync_jobs.py` | One sync per branch at a time, the status row, coverage |
| `syncing.py` | Imports commits and fingerprints them, then starts the file step |
| `indexing.py` | Picks files, cuts them, stores chunks, symbols, importance and summaries |
| `chunking.py` | Cuts a file into chunks of about 25 lines and finds definitions |
| `file_graph.py` | Finds which file imports or includes which |
| `summaries.py` | Importance score, code-derived summaries and guide, and the AI rewrite pass |
| `rag.py` | Fingerprints text (`embed_many`), BM25, `hybrid_rank`, `search`, the feature cache |
| `retrieval.py` | Depth profiles and choosing code windows per folder within a budget |
| `rerank.py` | Optional cross-encoder re-scoring |
| `expand.py` | Optional search words from the branch's own names |
| `query.py` | Reads a question by rules; the search-hint prompt |
| `intent_model.py` | Optional trained check on the no-AI decision |
| `answers.py` | The no-AI answers for show and history questions |
| `answer_cache.py` | Saved model answers, per commit and per asker's rights |
| `llm.py` | Builds the evidence prompt, calls the model, checks citations |
| `router.py` | Which provider does which job, with whose key; the workspace policy |
| `providers.py` | One HTTP call per provider, with rate-limit buckets |
| `local_models.py` | Health, readiness and warm-up of the Ollama host |
| `usage.py` | Tokens spent per workspace per day, and the optional cap |
| `explain_runs.py` | The engine of an explain run: overview, file selection, packing whole files into steps, the prompts, parsing and checking replies, folding notes into the answer, the estimate, create, view, cancel and resume. No threads, never sleeps |
| `explain_worker.py` | The threads that work on runs: claim with a lease, heartbeat, resume after a restart, checks before each step, retry with patience, the circuit breaker, one transaction per step, the daily purge |
| `health.py` | The `/health` report and the start-up warm-up |
| `logs.py` | Log levels for the `devhive.*` loggers |

### Backend routes: `backend/app/routes/`

| File | What it serves |
|---|---|
| `auth.py` | Register, sign in (password, GitHub, Supabase), keys, GitHub and Google connections, `/auth/me` |
| `projects.py` | Workspaces (create, list, rename), Overview data, AI summary and policy, roles, branch rules, the audit log |
| `people.py` | The People page: list, look up a GitHub name, add, change, remove, cancel an invitation |
| `repositories.py` | Linking and unlinking repositories, branches, open pull requests, one commit's detail, files, scope tree, sync and sync status |
| `memory.py` | Ask (`answer_question`, including a question about one file), file notes, commit notes, the guide. `POST /chat` with Deepest answers 422 |
| `explain.py` | Explain runs: estimate, start, list, poll (`after_rev`), cancel, resume, delete |
| `questions.py` | Recent questions, rating, delete, and the trace builder |
| `history.py` | The History page: the commit feed, notes, "new commits on GitHub" check |

Other backend folders: `backend/tests/` (751 tests), `backend/scripts/` (evaluation, training and a fake Ollama), `backend/data/intents/` (training and owner question files for the intent head), `backend/app/data/intent_head.json` (the trained head).

### Frontend: `frontend/`

| Folder or file | What it does |
|---|---|
| `app/(app)/` | The signed-in pages. `w/[projectId]` is Overview and People, `w/[projectId]/r/[repoId]/{ask,guide,history}` are the repository pages, `how-it-works` and `account` stand alone. `layout.tsx` checks the session |
| `app/api/` | The Next server routes: `backend` (the proxy), `session` (sign in and out), `github` (OAuth), `providers` |
| `app/login/`, `app/auth/` | Sign-in, password reset and the Supabase callback |
| `app/styles/` | CSS. `tokens.css` holds the colours and sizes; `pages/` has one file per page |
| `components/shell/` | Header, page navigation, context bar (workspace, repository, branch, sync), the page frame and the drawer |
| `components/common/` | Shared parts: code view, file pane, markdown answers, logo, status messages |
| `components/overview/` | The Overview page |
| `components/ask/` | The Ask page: conversation, composer, depth, evidence, scope tree, the "how this was found" fold |
| `components/guide/` | The Guide page, including the "Explain this code" walkthrough (`GuideWalkthrough.tsx`, `handover.ts` for the download) |
| `components/explain/` | Shared by Ask and Guide: `useExplainRun.ts` (polling), `RunProgress.tsx`, `RunFiles.tsx`, `RunAnswer.tsx`, `RecentRuns.tsx`, `ExplainLauncher.tsx` |
| `components/history/` | The History page |
| `components/people/` | The People page, roles and the audit panel |
| `components/account/` | Account: sign-in methods, personal AI keys, appearance |
| `components/how/` | The in-app How it works page. `content.ts` holds its words |
| `components/project/` | `ProjectFrame` loads a workspace and shares it with its pages |
| `lib/` | Shared code: `api.ts` (calls the proxy), `session.ts` (the sealed session cookie), `drawer.tsx`, `storage.ts`, `title.ts`, `theme-boot.ts`, `repository.tsx` and more |
| `types.ts` | The types of what the backend returns |
| `scripts/ui-audit/` | Browser checks: `smoke.mjs`, `journey.mjs`, `a11y.mjs`, `measure.mjs`, `contrast-tokens.py` and the stand-in backends they use |

## 8. Where do I look when...

Each row was checked against the code. A function is written `module.function` and is in `backend/app/` unless a path says otherwise.

| When | Look at |
|---|---|
| An answer cites the wrong code | The answer's "How this was found" fold (`frontend/components/ask/AnswerTrace.tsx`), then `retrieval.retrieve_evidence` and `rag.hybrid_rank` |
| A question was answered without AI but needed it | `query.classify` and `query.skips_ai`, then `intent_model.judge`. The trace field `routed` says which path ran |
| An answer says "uncited" | `llm.check_citations`, and the labels made by `llm._build_evidence` |
| "No evidence" on a big repository | The coverage in the trace, `indexing._select_files` and `DEVHIVE_MAX_INDEX_FILES`. `routes/memory.index_problem` gives the other reasons (not synced, older index, empty scope) |
| A file is missing from the index | `indexing._is_text_path`, `_vendored` and `_safe_path` (what is skipped), and the 200,000-character limit `MAX_FILE_CHARS` |
| A sync fails or hangs | The status on Overview or the context bar, the row in `branch_sync_status`, `sync_jobs.run_sync`, logger `devhive.sync`, then `github.py` |
| A sync says "already syncing" | `sync_jobs._take` and `SyncBusy`; `routes/repositories.sync_repository` turns it into 409 |
| A sync says "Interrupted" | `sync_jobs.status_json` and `INTERRUPTED`: the server restarted during the sync |
| The weekly sync did not run | `GET /health` field `weekly_sync` (`health._weekly_sync`), `scheduler.run_due_sync`, the table `weekly_sync_runs`, and whether the server was running on Sunday. Log lines come from the logger `app.scheduler` |
| The weekly sync uses whose GitHub token | `scheduler.refresh_selected_branches` calls `routes/repositories.client_for_repository` as the workspace owner. It tries the account that linked the repository, then the owner. A repository linked by public address uses `DEVHIVE_GITHUB_TOKEN`, or none |
| Someone sees a repository they should not | `permissions.repository_for`, `repo_limit` and `require_scope_within`; `routes/people.py` |
| A repository is "not found" for one person | `permissions.repository_for`: a repository limit hides it with a 404 on purpose |
| A permission is denied unexpectedly | The audit log (People page, `frontend/components/people/AuditPanel.tsx`), then `permissions.effective_bits` and the branch rules in `branch_overrides` (`DEFAULT_BRANCH_RULES`) |
| An AI provider keeps failing | Logger `devhive.providers`, `router.ROUTES` and `providers.call` |
| A personal AI key seems ignored | `router.resolve_key`: a stored key that cannot be decrypted is skipped (for example after `DEVHIVE_SECRET` changed) and the workspace key is used |
| The daily AI cap stops answers | `usage.over_cap` and `DEVHIVE_WORKSPACE_DAILY_TOKENS`; `llm.explain` returns `budget_reached` |
| The answer says the workspace sends no code to outside AI | `router.workspace_policy`, `router.Plan.routes`, and the owner's switch `PUT /projects/{project_id}/ai-policy` (`routes/projects.set_ai_policy`) |
| The same question is not served from the cache | `answer_cache.make_key` (scope, depth, wording, rights, the query-expansion setting and the reranker name are all in the key). Only `ok` answers are stored (`routes/memory.answer_question`). Rows are deleted by `retention.purge`, and by switching the workspace's outside-AI answers off |
| Answers are slow after a sync | The per-repository feature cache in `rag._features`, rebuilt after `rag.invalidate_index`. `sync_jobs.warm_features` fills it at the end of a sync, so look there if the first question is still slow (logger `devhive.sync`) |
| Old rows are not being deleted, or too many were | `retention.purge` and its calls in `scheduler.weekly_sync_loop` and `explain_worker.WorkerPool._main` (one `Retention purge:` line a day). It runs only when `DEVHIVE_WEEKLY_SYNC_ENABLED` or `DEVHIVE_EXPLAIN_WORKER` is on |
| The audit log shows the same rows twice, or skips some | `routes/projects.project_audit` (`before` and `before_id`) and `frontend/components/people/AuditPanel.tsx`, which sends both |
| A refusal says "Your role does not allow this." | `main.plain_refusal` rewrites the permission name into a sentence. The audit row has the real permission name |
| A question was refused for asking too often | `llm._allow_call` (20 a minute per person) and `providers.Bucket.reserve` (provider limits) |
| A Deepest question or walkthrough never finishes | The run's status and `status_reason` in the page, then `explain_runs` and `explain_worker.Worker.work`. The server log (logger `devhive.explain`) has one `step run=... seq=...` line per step and a line when a run resumes, pauses or finishes. `waiting` is a rate limit or the day's request quota (`explain_worker.Worker.execute`, `preflight`); `paused` is policy, cap or a new commit (`Worker.preflight`) |
| A run shows "Waiting" for minutes | Expected on Groq's free tier: 7,000 tokens a minute (`DEVHIVE_GROQ_TPM`). The estimate (`explain_runs.make_estimate`) says how long. The step waits 20, 60 and 120 seconds, then fails and the run goes on |
| A run stopped after a restart | `explain_worker.Worker.begin` (resume, at most 5) and `WorkerPool.ensure`, called by `routes/explain.explain_run` through `ensure_running`. Is `DEVHIVE_EXPLAIN_WORKER` on? The lease lasts 60 seconds (`explain_worker.LEASE`), so a run carries on within about a minute |
| A run says "Not covered" or `partial` | `explain_runs.finalize_run` and the files' `status` and `skip_reason` in `explain_run_files`. A file the model skipped is asked about once more, then marked `failed` (`explain_runs.run_files_part`) |
| A walkthrough costs no calls for some files | `file_explanations` (reuse by `content_hash` and `PROMPT_VERSION`). A question run never saves notes |
| The estimate says "blocked" | `explain_runs.estimate_run` and `policy_refusal`: `too_many_steps` (over 150), `daily_quota`, `budget_reached`, `workspace_off`, `not_configured`, `not_synced` |
| A Deepest answer is empty or cut | `providers._exchange` (`empty` status), `providers.REASONING_HEADROOM` and `completion_cap` |
| The local model is never used | `GET /health` field `local_model`, `local_models.health`, `DEVHIVE_LOCAL_TASKS`, `router.routes_for` |
| Recent questions are missing or shown to the wrong person | `routes/questions.recent_questions`, `own_question` and `save_side_records` (a busy database skips the save) |
| A note will not save | `routes/memory.add_file_note` or `submit_tcc`: they need `write_tcc` on the branch, and a Viewer's default rule denies it |
| The Guide page is empty | `routes/memory.repository_guide` reads `repo_guides`, written by `summaries.rebuild_extractive` during a sync |
| The browser gets 401 although signed in | `frontend/app/api/backend/[...path]/route.ts`, `frontend/lib/session.ts` (`getBrowserSession`), then `security.authenticated_user` |
| Sign-in fails | `routes/auth.py` (`login`, `login_supabase`, `login_github`) and `frontend/app/api/session/` |
| Colours or contrast | `frontend/app/styles/tokens.css`, `frontend/scripts/ui-audit/contrast-tokens.py` and `measure.mjs` |
| A page title is wrong | `frontend/lib/title.ts` (`useDocumentTitle`) and the `documentTitle` prop of `frontend/components/shell/PageFrame.tsx` |
| The drawer does not remember its state | `frontend/lib/drawer.tsx` (`DrawerProvider.setOpen`) and `lib/storage.ts` (`drawerKey`, saved as `devhive_drawer_<page>`). Only the docked drawer (1100 px and wider) is remembered; the narrow-screen sheet never is |
| The theme flashes on load | `frontend/lib/theme-boot.ts` (`THEME_BOOT`), embedded by `frontend/app/layout.tsx` |
| Adding a page | A `page.tsx` under `frontend/app/(app)/`, `components/shell/PageFrame.tsx`, the list in `components/shell/PageNav.tsx`, `PageKey` in `lib/drawer.tsx`, a CSS file in `app/styles/pages/` |
| A drawer feature | The page's component folder, `DrawerSection` in `PageFrame.tsx`, and `lib/drawer.tsx` |
| Adding a backend route | A function in `backend/app/routes/`, `main.create_app` (`include_router`), `deps.current_user`, then `permissions.require_permission` |
| Adding a table column | `models.py`, and `main.add_missing_columns`: `create_all` never alters an existing table |
| Adding a setting | `config.Settings` and `Settings.from_env`, and `backend/.env.example` |
| Tests touch a real database | Set `DEVHIVE_DATABASE_URL=sqlite://`. The test modules set it with `os.environ.setdefault` before importing the app |
| Measuring search quality | `backend/scripts/eval_repo.py` (`--compare hint` or `--compare rerank`) |

## 9. Tables by group

The database has 40 tables, defined in `backend/app/models.py`. `main.create_app` creates them. `main.add_missing_columns` adds columns that were introduced later. Deleting a repository deletes everything stored for it, because the child tables cascade from `repositories`.

```mermaid
flowchart LR
  subgraph ID["Identity"]
    users
    ident["session_tokens, external_identities, github_profiles, password_reset_uses"]
    keys["llm_credentials, user_llm_credentials"]
  end
  subgraph WS["Workspace"]
    projects
    roles
    memberships
    access["member_repo_access, invitations, github_invites"]
    rules["branch_overrides"]
    settings["workspace_settings, llm_usage"]
  end
  subgraph RP["Repositories"]
    repositories
    readonly["read_only_repositories"]
  end
  subgraph BR["Per repository and branch"]
    commits["commit_records"]
    notes["tcc_records, file_review_notes"]
    memory["memory_chunks"]
    files["file_chunks"]
    meta["symbols, file_meta, folder_summaries, repo_guides, file_dependencies"]
    state["branch_snapshots, branch_graph_states, branch_embedding_states, branch_sync_status"]
    asked["answer_cache, question_log"]
  end
  subgraph EX["Explain runs"]
    runs["explain_runs"]
    parts["explain_parts, explain_run_files"]
    reuse["file_explanations"]
  end
  subgraph OP["Operations"]
    audit["audit_events"]
    weekly["weekly_sync_runs"]
  end
  users --> ident
  users --> keys
  users -- "owns" --> projects
  users --> memberships
  projects --> roles
  projects --> memberships
  projects --> access
  projects --> rules
  projects --> settings
  roles --> memberships
  projects --> repositories
  repositories --> readonly
  repositories --> commits
  commits --> notes
  commits --> memory
  repositories --> files
  repositories --> meta
  repositories --> state
  repositories --> asked
  repositories --> runs
  runs --> parts
  repositories --> reuse
  repositories --> notes
  projects --> audit
```

An arrow means "has many". Browser sessions are not in this database. The frontend keeps none: the session is a sealed cookie (AES-256-GCM) that holds the backend token, the user id and the expiry (`frontend/lib/session.ts`).

**Identity**

| Table | What it holds |
|---|---|
| `users` | Name, email, password hash, the encrypted GitHub token, whether the email was proven (`email_verified`), failed sign-in count |
| `session_tokens` | Hashed session tokens with an expiry date |
| `external_identities` | Links from a GitHub or Supabase account to a user |
| `github_profiles` | A user's GitHub login |
| `password_reset_uses` | One-time proofs used by password reset |
| `llm_credentials` | A person's own AI key for one provider, encrypted |
| `user_llm_credentials` | The older, Groq-only version of the same. No longer read. `main.copy_legacy_keys` copies its rows into `llm_credentials` once at start |

**Workspace**

| Table | What it holds |
|---|---|
| `projects` | The workspaces (the owner and the name) |
| `roles` | The roles of a workspace and their permission bits |
| `memberships` | Who is in a workspace, with which role, and whether limited to some repositories |
| `member_repo_access` | The repositories a limited member may see |
| `invitations`, `github_invites` | Pending places for an email address or a GitHub account that has no DevHive account yet |
| `branch_overrides` | Branch rules: for a role and a branch pattern, which permissions are allowed or denied |
| `workspace_settings` | The AI policy (outside AI for answers, for summaries). No row means both are allowed |
| `llm_usage` | Tokens and calls per workspace, per UTC day, per provider |

**Repositories**

| Table | What it holds |
|---|---|
| `repositories` | The linked GitHub repositories of a workspace |
| `read_only_repositories` | Marks repositories linked by address, and whether they were public |

**Per repository and branch.** "Branch" is a plain text column. There is no branches table.

| Table | What it holds |
|---|---|
| `commit_records` | Imported commits |
| `tcc_records` | The note on a commit. The name is old |
| `memory_chunks` | Fingerprints of commits and commit notes |
| `file_chunks` | Code chunks and their fingerprints |
| `symbols` | Definitions with line ranges |
| `file_meta`, `folder_summaries`, `repo_guides` | Importance, summaries and the guide |
| `file_dependencies` | Import and include links |
| `file_review_notes` | Notes on a file |
| `branch_snapshots`, `branch_graph_states` | The commit the files were read at |
| `branch_embedding_states` | The embedding profile the branch was built with |
| `branch_sync_status` | State, counts, error and coverage of the last sync |
| `answer_cache` | Finished model answers |
| `question_log` | Each person's questions: wording, depth, scope, route, trace, rating |

**Explain runs.** Deepest questions and Guide walkthroughs. A run cascades to its steps and files.

| Table | What it holds |
|---|---|
| `explain_runs` | One row per run: who, branch and commit, mode (`question` or `walkthrough`), question, scope, status and reason, the frozen overview, the estimate, the answer, the lease and the resume count |
| `explain_parts` | One row per model step: kind, folder, files, status, attempts, the note text, provider, tokens, time |
| `explain_run_files` | One row per file in a run: its label (`S3`), role, reason, status, skip reason and the note |
| `file_explanations` | Saved file notes for walkthroughs, by repository, path, content hash and prompt version |

**Operations**

| Table | What it holds |
|---|---|
| `audit_events` | The audit log |
| `weekly_sync_runs` | One row per Sunday run: the lease and the counts |

## 10. How to run and test

You need Python 3.10 or newer (the models use type syntax that older versions reject) and a current Node.js (Next.js 15). The commands below are for Windows PowerShell. `backend/README.md` and `frontend/README.md` have the longer setup notes.

**Backend**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-semantic.txt
Copy-Item .env.example .env
```

Edit `backend/.env`. Set `DEVHIVE_SECRET` to a random string of at least 32 characters. Every other setting is optional: with no AI key, answers are built from the index alone. Then start it:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

The API documentation is at `http://127.0.0.1:8000/docs`, and `GET /health` shows the state of the database and the optional parts.

**Frontend**, in a second terminal:

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Copy `frontend/.env.example` to `frontend/.env` first, and set `NEXT_SESSION_SECRET` to another random string of at least 32 characters, and `BACKEND_URL=http://127.0.0.1:8000`. Open `http://127.0.0.1:3000`. There is no session database to set up.

**Backend tests.** Point the tests at an in-memory database so they never touch your own:

```powershell
cd backend
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_sync.py"
```

The first command runs everything (751 tests; about 12 minutes on the last full run). The second runs one module. The tests use a fake GitHub client and mocked model replies, so they need no network and no keys. Patch `app.providers.httpx.post` when a test needs to fake a model call.

**Frontend checks**

```powershell
cd frontend
npx tsc --noEmit
```

`npm.cmd run build` makes a production build. If a dev server is running, set `NEXT_DIST_DIR` to another folder for the build, because the dev server owns `.next`. The browser checks in `frontend/scripts/ui-audit/` need Chrome and `playwright-core`. Start the stand-in backend first, then the frontend against it, then run a script, for example `AUDIT_URL=http://127.0.0.1:3010 node scripts/ui-audit/smoke.mjs`. Read the header of each script for its setup.

**Trying the local model without installing it.** `backend/scripts/fake_ollama.py` is a tiny stand-in server that answers the two calls DevHive makes. See its header for the options.

## 11. Glossary

| Word | Meaning |
|---|---|
| Workspace | A group of people and linked repositories. The code calls it a project (`projects`, `/projects`) |
| Repository | A GitHub repository linked to a workspace (`repositories`) |
| Branch | One line of commits in a repository. Everything in the index is kept per branch |
| Sync | Copying a branch into DevHive's index: commits first, then files. Manual or weekly |
| Index | DevHive's stored copy of a branch: commit records, chunks, fingerprints, summaries |
| Coverage | How much of a branch the index holds: files indexed of files eligible, and why it is partial if it is |
| Chunk | A piece of a file of about 25 lines, the unit that is fingerprinted and searched |
| Embedding, fingerprint | A list of numbers (384 of them) that stands for the meaning of a piece of text. Similar meaning gives similar numbers. Without an embedding model DevHive uses a word-based stand-in |
| Embedding profile | The name of the embedding method that built an index (`rag.embedding_profile`). A branch built with another profile must be synced again |
| BM25 | A classic keyword score. DevHive combines it with the meaning score |
| Window | A stretch of code around a matching chunk (about 25 to 60 lines, by depth), shown as evidence |
| Digest | A one-line description of a folder, always included so no folder in scope is left out |
| Scope | Which folders or files an answer may use. Empty means the whole branch. It decides where knowledge comes from |
| Depth | How much effort an answer gets: Brief, Balanced, Detailed, Deepest (`low`, `medium`, `high`, `very_high`). It decides quality only, never which folders are covered. Deepest reads whole related files as an explain run |
| Evidence | The numbered pieces (`[S1]`, `[S2]`) sent to the model: code windows, commits, notes |
| Citation | A label like `[S2]` in an answer that points at one piece of evidence |
| Trace | The record of how an answer was found: counts and labels, no text. Shown in "How this was found" |
| Question log | A person's own list of questions on a branch, with their rating. Only the author sees it |
| Saved answer | A model answer kept in `answer_cache` for the same question on the same commit |
| Note | Text a person writes and DevHive stores: on a commit (`tcc_records`) or on a file (`file_review_notes`). Notes are never written to GitHub |
| Role | A named set of permissions in a workspace. The defaults are Viewer, Member and Admin. The owner is above all roles |
| Repository limit | A restriction that lets a member see only some repositories. The others do not exist for them |
| Branch rule | A rule that allows or denies permissions for a role on branches matching a pattern |
| Audit log | The record of refused actions, security events and changes (`audit_events`) |
| AI policy | The owner's choice of whether code may go to outside AI, for answers and for summaries |
| Local model | A model on this machine, run by Ollama. Optional and off by default |
| Intent head | The tiny trained classifier that checks the rules' no-AI decision. It can only send a question back to the model |
| Shadow mode | A setting where a part runs and records what it would do, but changes nothing. The intent head has it (`DEVHIVE_INTENT_MODEL=shadow`) |
| Reranker | An optional small model that re-orders the best search hits |
| Query expansion | Optional extra search words taken from the branch's own function and file names |
| Explain run | A saved, resumable list of model steps that reads whole files and explains them: Deepest on Ask, "Explain this code" on Guide (`explain_runs`) |
| Walkthrough | An explain run with no question: it explains a whole repository or one folder |
| Slot | The in-memory claim that lets one sync run per branch at a time |
| Lease | A time-limited claim in the database that stops two processes doing the same work: the weekly sync (`weekly_sync_runs`) and an explain run (the `lease_until` column of `explain_runs`, 60 seconds, renewed while it works) |
| Extractive answer | An answer built only from the index, with no model. Used for no-AI answers and as the fallback |
| TCC | The old name of a commit note. Its table has the columns thought, change summary and comment |

Recent questions are deleted after 90 days. This applies to the question log (see "The trace and the question log" in section 4). `retention.purge` does it, once a day, while `DEVHIVE_WEEKLY_SYNC_ENABLED` or `DEVHIVE_EXPLAIN_WORKER` is on.
