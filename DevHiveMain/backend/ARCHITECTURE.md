# DevHive backend architecture

This is the reference for people changing the backend. For the flows step by step, with diagrams and a "where do I look when" table, read [../docs/WORKFLOW.md](../docs/WORKFLOW.md). Setup and settings are in [README.md](README.md).

```mermaid
flowchart LR
  Browser --> Next["Next.js: pages and the /api/backend proxy"]
  Next --> API["FastAPI application (one worker)"]
  API --> SQL[("SQLite or Postgres")]
  API --> GitHub["GitHub REST API, reads only"]
  API --> Remote["Groq and Gemini"]
  API --> Local["Ollama on this machine (optional)"]
  Browser -.-> Auth["Supabase Auth (optional)"]
  API -.-> Auth
```

The Next proxy keeps the backend token away from the browser. The backend owns users, workspaces, permissions, repositories, the index, notes and the audit log. Repository source stays on GitHub. DevHive keeps a bounded copy of the indexed text and the commit context in its own SQL database. Search runs in the backend process over rows read from that database. There is no vector database.

The code and the API still say `Project` and `/projects/...` where the pages say workspace.

## One process

The backend must run as one uvicorn worker. These things live in process memory:

- the one-sync-per-branch slot (`sync_jobs`),
- provider rate-limit buckets (`providers`),
- the per-repository search feature cache (`rag`),
- the local-model health cache (`local_models`),
- the explain-run worker threads (`explain_worker.WorkerPool`). The runs they work on are not in memory: see "Explain runs" below.

The database holds the weekly-sync lease (`weekly_sync_runs`), the sync status rows, the explain runs with their lease, and everything else that must survive a restart. Running several workers would break the slot and the buckets, and each process would spend a provider's per-minute budget on its own, so explain runs would meet extra 429 answers. A run's lease still keeps it on one process. Moving the slot and the buckets to the database or Redis is future work.

## Modules

All paths are under `app/`. [WORKFLOW.md](../docs/WORKFLOW.md) section 7 has the same list as a table with the frontend.

| Group | Modules |
|---|---|
| Start-up and settings | `main.py` builds the app, creates tables, adds missing columns, copies legacy keys, starts the warm-up, weekly and explain-worker threads, serves `/health`. `config.py` reads every setting. `database.py`, `models.py`, `schemas.py`, `deps.py`. `logs.py`, `health.py`. |
| Security | `security.py` (password hashing, session tokens, encryption of stored keys and tokens). `supabase_auth.py` (checks a Supabase token). `permissions.py` (roles, permission bits, repository limits, guards, audit `log`). |
| GitHub and sync | `github.py` (reads, sign-in code exchange, revoke). `scheduler.py` (weekly run, lease, retry, retention loop). `sync_jobs.py` (one sync per branch, status, coverage). `syncing.py` (commits). `indexing.py` (file selection, chunk storage). `chunking.py`, `file_graph.py`, `summaries.py`. |
| Search | `rag.py` (embeddings, BM25, `hybrid_rank`), `scope.py`, `retrieval.py` (depth profiles, windows, budgets), `query.py`, `expand.py`, `rerank.py`, `intent_model.py`. |
| Answers | `answers.py` (no-AI answers), `answer_cache.py`, `llm.py` (prompt, call, citation check), `router.py`, `providers.py`, `local_models.py`, `usage.py`. |
| Explain runs | `explain_runs.py` (the engine: plans a run, builds each step, parses and checks the replies, writes the answer; no threads, never sleeps). `explain_worker.py` (the threads: claim with a lease, heartbeat, resume, retry, circuit breaker, save each step). |
| Housekeeping | `retention.py` (deletes old rows), `health.py` (the `/health` report and warm-up). |

## Routes

Each file in `app/routes/` is one router, mounted in `main.create_app`. Interactive documentation is at `/docs` while the backend runs.

| File | Routes |
|---|---|
| `auth.py` | `/auth/register`, `/login`, `/logout`, `/me`, `/password/reset`, `/supabase`, `/supabase/link`, `/providers`, `/github/signin`, `/github/connect`, `/github/repositories`, `/connections` (and `DELETE /connections/github`, `/connections/google`), `/ai` (provider state), `/llm/{provider}` (get, put, delete a personal key) |
| `projects.py` | `/permissions`, `/projects` (create, list), `/projects/{id}` (get, rename), `/overview`, `/ai`, `/ai-policy`, `/roles`, `/branch-overrides`, `/audit` |
| `people.py` | `/projects/{id}/people` (list, add), `/people/lookup`, `/people/suggestions`, `/people/{user_id}` (change, remove), `/invites/{invite_id}` (cancel) |
| `repositories.py` | `/projects/{id}/repositories` (list, link), `/repositories/from-url`, `/repositories/{id}` (get, unlink), `/access`, `/branches`, `/pulls` (open pull requests, read only), `/history/{sha}`, `/file`, `/scope-tree`, `/commits`, `/sync`, `/sync-status` |
| `memory.py` | `/repositories/{id}/chat` (Brief to Detailed; Deepest answers 422 and points to explain runs), `/file-review` and its notes, `/tcc`, `/guide` |
| `explain.py` | `/repositories/{id}/explain-runs` (start, list), `/explain-runs/estimate`, `/explain-runs/{run_id}` (get with `after_rev`, delete), `/explain-runs/{run_id}/cancel`, `/explain-runs/{run_id}/resume` |
| `questions.py` | `/repositories/{id}/questions`, `/questions/{id}/rating`, `DELETE /questions/{id}` |
| `history.py` | `/repositories/{id}/feed`, `/notes`, `/freshness` |

The proxy lets `GET`, `POST`, `PUT`, `PATCH` and `DELETE` through. A 403 from a permission check is turned into a plain sentence by one handler in `main.py` (`plain_refusal`). The audit log still stores the permission name.

## Data model

The database has 40 tables in `models.py`. `create_all` makes them. `main.add_missing_columns` adds columns that came later, because `create_all` never alters an existing table. There is no migration tool. A new column on an old table must be added to `add_missing_columns` too.

| Group | Tables |
|---|---|
| Identity | `users`, `session_tokens`, `external_identities`, `github_profiles`, `password_reset_uses`, `llm_credentials`, `user_llm_credentials` (old, Groq only) |
| Workspace | `projects`, `roles`, `memberships`, `member_repo_access`, `invitations`, `github_invites`, `branch_overrides`, `workspace_settings`, `llm_usage` |
| Repositories | `repositories`, `read_only_repositories` |
| Per repository and branch | `commit_records`, `tcc_records`, `memory_chunks`, `file_chunks`, `symbols`, `file_meta`, `folder_summaries`, `repo_guides`, `file_dependencies`, `file_review_notes`, `branch_snapshots`, `branch_graph_states`, `branch_embedding_states`, `branch_sync_status`, `answer_cache`, `question_log` |
| Explain runs | `explain_runs`, `explain_parts`, `explain_run_files`, `file_explanations` |
| Operations | `audit_events`, `weekly_sync_runs` |

Branch is a text column. There is no branches table. Deleting a repository deletes everything stored for it, because the child tables cascade. Personal AI keys and GitHub tokens are encrypted with a key derived from `DEVHIVE_SECRET`. Changing that secret makes stored keys unreadable, and the router then skips them.

`user_llm_credentials` is the old Groq-only key table. It is no longer read. `main.copy_legacy_keys` copies its rows into `llm_credentials` once at start. Back up `devhive.db` before the first start after upgrading.

## Permission model

Every request passes these checks in order:

1. **Signed in.** A missing or expired token gives 401.
2. **Member.** Only the workspace owner or a member sees a workspace. Anyone else gets 404, the same as for a workspace that does not exist.
3. **Repository limit.** A member may be limited to some repositories (`memberships.repo_limited`, `member_repo_access`). A repository outside the limit answers 404. The owner is never limited.
4. **Role and branch.** `permissions.effective_bits` gives the owner every permission, and anyone else the role's bits plus the read set, adjusted by the best matching branch rule. A missing bit gives 403, and the refusal is written to the audit log.

Details:

- **Owner.** The creator of a workspace is its owner. The owner is above all roles and cannot be changed. Only the owner can rename the workspace, create or edit roles and branch rules, and change the AI policy.
- **Roles.** A workspace starts with Viewer, Member and Admin. Older workspaces keep the role names they had. A role is a set of permission bits.
- **Read set.** Every role can read, ask and sync: `view_project`, `view_repository`, `view_memory`, `sync_repository`. These cannot be taken away. A Viewer can therefore press Sync.
- **Grantable bits.** `create_repository` (link and unlink repositories), `write_tcc` (write notes), `view_audit` (read the audit log) and `manage_members` (add, change and remove people). `manage_members` lets a person do these things for others without being the owner. Admin holds it by default.
- **Old Git bits.** `push`, `merge` and `create_branch` still exist. Roles that already hold them still load, and the branch-rule engine still honours them. `GET /permissions` no longer offers them, because DevHive does not write to GitHub. They have no effect on GitHub. Editing such a role in the UI drops them.
- **Branch rules.** `branch_overrides` allow or deny bits for a role on branches that match a pattern. The most specific pattern wins, and a literal path also covers slash-nested children. By default Viewers cannot write notes on any branch.
- **Guards on people.** `require_can_give` stops anyone handing out a role with permissions they lack. `require_can_change` stops anyone changing the owner, or someone with more access than themselves. `require_scope_within` stops a repository-limited person granting repositories they cannot see. Nobody can change their own repository access.
- **Public-address links.** A repository linked by GitHub address is marked in `read_only_repositories`. Public ones can be read without a GitHub account. Private ones need the linking person's own access. The address is parsed as an identifier and never used as a network destination.
- **Audit.** `audit_events` records refused actions, security events (sign-in, failed sign-in, password reset, key save and delete, connecting and disconnecting accounts), and changes to people, roles, rules, repositories, the AI policy and notes. Allowed reads are not recorded. `GET /projects/{id}/audit` pages newest first with `before` and `before_id`.

## Retrieval

**Scope decides where knowledge comes from. Depth decides how much of it is read and how good the answer is.** A question is answered from the folders and files in its scope, or from the whole branch when the scope is empty. Every depth covers every folder in the scope.

- **Chunks and index version.** Files are cut into chunks of about 25 lines, starting at a definition where possible. The embedding profile is `semantic-v6:<model>` with an embedding model, or `lexical-v6` without one. A branch built with another profile is ignored by search until it is synced again.
- **Ranking.** `rag.hybrid_rank` scores every in-scope chunk by cosine similarity and by BM25 over identifier-aware words, merges the ranks (reciprocal rank fusion) and adjusts for symbol and file-name matches. The optional reranker re-scores the top hits. Permission filtering and scope are applied before ranking.
- **Windows and budgets.** `retrieval.py` picks the best chunks per folder, grows them into windows, drops weak ones for a pointed question and cuts to the depth's budget. Every folder gets a digest line, so none is left out. `resolve_profile` lowers the budget when the first provider cannot carry it per minute.
- **Depth profiles** (`retrieval.DEPTH_PROFILES`): Brief (`low`), Balanced (`medium`), Detailed (`high`), Deepest (`very_high`). Deepest is not answered by the search path. It is a durable explain run that reads whole files (next section). `very_high` stays in `DEPTH_PROFILES` only as a ranking profile, and `POST /chat` with it answers 422.
- **Focus.** `retrieval.is_broad` is true for a scope of two or more entries, or for an overview-wording question, at every depth. Deepest no longer counts as broad, so a pointed Deepest question stays pointed.
- **Saved answers.** `answer_cache` keys a model answer on repository, branch, commit, embedding profile, scope, depth, wording, the asker's rights and the query-expansion and reranker settings. Only answers with status `ok` are saved.
- **No-AI answers.** Show and history questions at Brief and Balanced are answered from the index alone. The optional intent head can only send such a question back to the model.
- **Partial index.** Every sync records how many files were eligible and how many were indexed, and why it is partial. Answers and pages say so.

## Explain runs

Deepest on the Ask page and "Explain this code" on the Guide page are one engine with two entry points. A run reads whole files, writes a note on each, and builds the answer from the notes. It is saved step by step in the database, so a restart, a reload or leaving the page does not lose it.

| Mode | Started from | Reads | Result |
|---|---|---|---|
| `question` | Ask at Deepest | The files related to the question: search matches (`seed`), the files they import and that import them (`neighbour`), and files the person named. At most `DEVHIVE_EXPLAIN_QUESTION_FILES` (default 40, at most 150) | An answer in the usual shape: a direct answer, how it works, where, and related files |
| `walkthrough` | Guide, whole repository or one folder | Every indexed file in scope, folders in the guide's reading order first, at most `DEVHIVE_EXPLAIN_MAX_FILES` (default 300) | A walkthrough: what this is, how it fits together, folder by folder, where to start reading |

**Tables** (`models.py`). `create_all` makes all four; no column needed `add_missing_columns`.

| Table | One row per | Holds |
|---|---|---|
| `explain_runs` | run | Who, repository, branch, `head_sha`, mode, question, scope, `status` and `status_reason`, the frozen overview, estimate and selection, counters, the answer and `result_json`, the lease (`lease_owner`, `lease_until`, `heartbeat_at`), `resumes`, `cancel_requested`, `rev` (raised on every worker commit) |
| `explain_parts` | model step | `kind` (`files`, `segment` or `reduce`), `level`, the folder, the files in it, `status`, `attempts`, `next_attempt_at`, the text, provider, tokens, time, `error` (a status word, never a reply) |
| `explain_run_files` | file in a run | Label such as `S3`, folder, `role` (seed, neighbour, scope), the reason, status (pending, done, reused, failed, skipped), `skip_reason`, the note |
| `file_explanations` | file version | The reuse cache for walkthroughs, keyed by repository, path, `content_hash` and `PROMPT_VERSION` (`x1`). A new prompt version makes old notes unusable |

`explain_parts` and `explain_run_files` cascade from the run, and the run cascades from the repository.

**Engine** (`explain_runs.py`). It starts no thread and never sleeps. Callers pass a `Session` and commit.

1. *Overview first.* `build_overview` joins the guide's overview with the folder summaries in scope (at most 1,800 characters). It is frozen into the run and sent with every step, so a resumed run sends the same context.
2. *Select.* A question run ranks the scope's chunks as a question does (`hybrid_rank`, `rerank`, `symbol_chunks`, `collapse_duplicates`), scores each file, takes seeds, adds one hop of `file_dependencies` in each direction, and fills the rest by score. A walkthrough takes every indexed file. Files that look like secrets, or are not indexed, are skipped with a reason and never sent.
3. *Pack.* `pack` fills steps per folder with whole files, sized for the smallest model route available, so a Groq fallback never has to cut a step. A step holds at most 8 files and 40,000 characters. A file too big for one step is split at chunk boundaries and read in order, each part carrying the earlier note.
4. *Parse.* Each reply is split on `## <path>`. A file the model skipped gets one follow-up call, then is marked `failed`, and its siblings are kept. `check_line_refs` drops references to unknown paths or lines. Output that matches `SECRET_VALUE` is dropped. A reply with no section counts as `empty`.
5. *Fold.* When all notes fit one call, the final step follows. Otherwise there is one note per folder, then higher levels until one call fits, then the final answer. Citations `[S#]` are checked (`llm.check_citations`), and code appends a "Not covered" list and a coverage line.
6. *Finish.* `done` with answer status `ok` only when every file was read and the answer is cited. Otherwise `partial` (the concatenated folder notes, if the final step failed). A run that explained no file is `failed`. Only `ok` runs reach `answer_cache` or are handed back by dedupe.
7. *Estimate.* `estimate_run` makes no model call. It returns steps, calls, tokens and minutes per route (`max(tokens / (tpm * 0.92), calls / rpm)`), the requests left today and the cap left. More than 150 steps, or more than the quota or cap allows, comes back `blocked` with a reason (`too_many_steps`, `daily_quota`, `budget_reached`, `workspace_off`, `not_configured`, `not_synced`).
8. *Create.* `create_run` checks the policy, hands back the person's identical finished run (`reused`) unless `fresh`, joins an identical walkthrough that is still going (`joined`), refuses a third active run per person (429), plans, and saves. A finished question run is written to the question log with `trace.run_id`.

**Worker** (`explain_worker.py`). `settings.explain_worker` (on by default) starts `DEVHIVE_EXPLAIN_THREADS` daemon threads (default 2) in the `main.py` lifespan. They stop with the app's stop event.

- *Lease.* A thread claims a run with a compare-and-set on `lease_until` (60 seconds), oldest first, questions before walkthroughs (the pattern of `scheduler.claim_week`). Every write checks the lease in the same transaction, so a thread that lost it stops without writing. Steps within a run are sequential.
- *Heartbeat.* The lease is renewed at every checkpoint, and at least every 15 seconds while a thread sleeps or waits on a model call.
- *Resume.* A lease that ran out with an owner on it means that process died. The next claimant puts the steps left `running` back to `pending` and counts a resume (`resumes`). After more than 5 resumes the run is `failed` with reason `interrupted`. `GET .../{run_id}` calls `explain_worker.ensure_running`, which restarts dead threads and wakes the idle ones. After a reload a run therefore carries on within about a minute (the lease timeout).
- *Checks before every step.* A cancel; the owner's rights on the branch (else `failed`, `access_revoked`); the workspace policy (else `paused`, `workspace_off` or `not_configured`); the daily token cap (`paused`, `budget_reached`, continued after midnight UTC); `head_sha` still the branch's commit (else `paused`, `index_changed`, and resume with `replan`); requests left on some route (else `waiting`, `daily_quota`).
- *Saving.* One short transaction per finished step: the part, its files, the `file_explanations` upsert, the run's counters and `rev`, and the usage record. If the commit meets a locked database (a sync holds the writer), the paid-for text stays in memory and the commit is retried after 5, 15 and 30 seconds.
- *Patience.* A step that is rate limited, unavailable or empty is retried after about 20, 60 and 120 seconds (give or take 20%), up to `DEVHIVE_EXPLAIN_PART_ATTEMPTS` tries (default 4). Waits are cut into seconds that renew the lease and watch for a cancel. `wait_reason` tells the person why. An empty reply doubles the reasoning headroom and forces effort low. A step that runs out of tries is marked `failed` and the run goes on. Three failed steps in a row put the run in `waiting` for five minutes (the circuit breaker), then it continues by itself.
- *Logging.* Logger `devhive.explain`: one line per step (`step run=... seq=... kind=... status=... provider=... attempts=... ms=... tokens=...`), a line when a run resumes, pauses, waits or finishes, and `logger.exception` around everything. Code, prompts and keys are never logged.
- *Retention.* Thread 0 runs `retention.purge` at start and every 24 hours, so the purge no longer depends on the weekly sync.

**Routes** (`routes/explain.py`). Every route runs the same checks as a question: `repository_for` (404), `valid_branch` (422), `view_repository` and `view_memory` on the branch (403), `normalize_scope` (422). A question run is visible to its author only. A walkthrough is readable by anyone who may read the branch. Cancel, resume and delete need the run's author or the workspace owner, and write audit rows. `RunRefused` is answered by `main.py` as `{detail, reason}` with its own status (409, or 429 for too many runs). The page polls `GET .../{run_id}?after_rev=N` and gets only the steps and files that changed since revision N.

**Statuses.** A run is `queued`, `planning`, `running`, `synthesizing`, `waiting`, `paused`, `done`, `partial`, `failed` or `cancelled`. `waiting` means time will fix it (`rate_limited`, `daily_quota`). `paused` means a person must act, or midnight must come (`workspace_off`, `not_configured`, `budget_reached`, `index_changed`).

## The provider router

`router.Plan` decides which provider does which job and with whose key.

- **Providers** (`providers.py`): Groq, Gemini and Ollama. Each has a rate-limit bucket. A personal key comes before the workspace key. Ollama needs no key and gets no `Authorization` header.
- **Jobs and order.** Brief and Balanced answers try Groq then Gemini. Detailed answers, and the steps of an explain run (jobs `map` and `reduce`), try Gemini then Groq. A job named in `DEVHIVE_LOCAL_TASKS` tries Ollama first when `local_models.is_ready` says the host is configured, allowed, reachable and has the model. The remote routes always follow, so a stopped Ollama costs a skipped route.
- **Local jobs.** `summarize`, `rewrite`, `map`, `reduce`, `answer_low`, `answer_medium`. Only `summarize` is the recommended first step. The others are unmeasured.
- **Reasoning headroom and `empty`.** Gemini 2.5 and gpt-oss spend part of the completion limit on hidden reasoning, so a small limit can be used up before any text is written. `providers.call` can add `REASONING_HEADROOM` tokens to the limit by provider and effort (Gemini low 1,100, medium 8,300, high 24,700; Groq 500, 1,500, 3,000; Ollama 0). It is off by default, so existing callers send the same payload. An empty reply, or `finish_reason=length` with no text, is the status `empty`. It keeps the tokens the provider reported, because they were spent, and it is retryable. `providers.day_quota_left` and `Plan.day_quota_left` say how many requests a route may still make today.
- **Workspace policy.** The owner can switch off outside AI for answers and for summaries (`workspace_settings`). With answers off, only local routes remain. If none can answer, the status is `workspace_off` and the answer is built from the index. Switching answers off deletes that workspace's saved answers. An explain run reads the policy again before every step, so switching answers off pauses a run that is under way (`paused`, `workspace_off`).
- **Limits.** 20 model calls per person per minute. An optional daily token cap per workspace (`DEVHIVE_WORKSPACE_DAILY_TOKENS`). Local tokens are free and never count toward the cap.
- **Statuses.** `ok`, `uncited`, `partial`, `not_needed`, `not_configured`, `workspace_off`, `budget_reached`, `rate_limited`, `no_safe_evidence`, `unavailable`. [WORKFLOW.md](../docs/WORKFLOW.md) section 4 explains each.

## Retention

`retention.purge` runs in its first round after start and then every 24 hours, from two places: the weekly scheduler thread and thread 0 of the explain worker. It is idempotent, so running from both is harmless. It deletes:

| Table | Rows deleted |
|---|---|
| `session_tokens` | expired |
| `password_reset_uses` | older than 30 days |
| `audit_events` | older than 365 days |
| `question_log` | older than 90 days |
| `weekly_sync_runs` | older than 180 days |
| `answer_cache` | older than 14 days, or built for a commit the branch has moved past |
| `explain_runs` | older than 90 days, or still active (queued to paused) and untouched for 7 days. Their steps and files go with them (cascade) |
| `file_explanations` | unused for 120 days, or older than 14 days with no `file_meta` row holding that content hash |

The weekly thread starts only when `DEVHIVE_WEEKLY_SYNC_ENABLED` is on, and the explain worker only when `DEVHIVE_EXPLAIN_WORKER` is on. Both are on by default. With both off, nothing is purged. The first purge on an old database may delete a large backlog in one pass.

## Security notes

- Provider keys and GitHub tokens are encrypted at rest and never returned by any route.
- Secret-looking paths and text are left out of what is sent to a model (`llm.is_safe`). The filter is best effort and cannot catch every secret in source text.
- The Next proxy checks that writes come from this site and caps the body at 50 KB. The Next app sends security headers, including `X-Frame-Options: DENY`.
- Settings hide secret fields from `repr`, so a log line cannot print them.
- GitHub is read only. The only other calls are the sign-in code exchange and the revoke of DevHive's own grant when a person disconnects GitHub.
- A sign-in with a verified GitHub or Google identity that matches an unproven password account secures that account: the old password and planted links are removed. The sign-in response says so (`account_secured`).
