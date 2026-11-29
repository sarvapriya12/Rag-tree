# DevHive: durable "Explain this code" runs (Ask → Deepest + Guide walkthrough)

## Context
The owner's original goal was to understand the code in theory. DevHive should read every file related to a question, understand each one, and then explain what the code does. The owner proposed this strategy:
1. Start from the overview that Brief and Balanced already give.
2. Run the pipeline one context at a time, using LLM + RAG to explain what that code provides.
3. Save each explanation as it finishes.
4. When every file is done, combine and save the final answer.

Deepest currently fails with "rate limited / partial". The code shows four causes:
1. **Wrong focus.** `retrieval.is_broad` (retrieval.py:92-94) returns True for every `very_high` question, so a pointed question gets a folder tour.
2. **Empty replies.** Map calls get 550 completion tokens at effort medium. Gemini and gpt-oss spend them on hidden reasoning, and the reply comes back empty. `providers._exchange` (254-255) then reports "unavailable" with 0 tokens.
3. **Gives up and hides failures.** A step stops after about 75 s of waiting on Groq's 7,000 TPM. The map status is thrown away (`text, _ = _post(...)`, llm.py:433). The evidence is sized for Gemini but cut down for Groq (router.py:124).
4. **Not durable.** Jobs live only in memory (`chat_jobs._JOBS`), so a `--reload` loses them. Exceptions are swallowed without a log (chat_jobs.py:74-75).

**Owner decisions:**
- One engine with two entry points:
  - Ask → Deepest answers a question.
  - Guide → "Explain this code" walks through the whole repo or one folder, with no question.
- One step reads whole files packed per folder up to the budget. A big file is split at chunk boundaries.
- A question run reads only related files: search matches, their import and used-by neighbours, and the `context` files, capped at 40 by default. A Guide run reads every file in scope.

## Design

### Data model (new tables in `backend/app/models.py`)
`create_all` builds them; no ALTER is needed. Do not use `file_meta.summary`: `file_meta` is rebuilt on every sync (indexing.py:193).

**`explain_runs`**, one row per run.
- Identity: id, project_id, repository_id, user_id, branch, head_sha, index_profile.
- What was asked: mode (`question` or `walkthrough`), question, scope_json, max_files, rights_bits, priority (question 0, walkthrough 1).
- `status`: queued, planning, running, synthesizing, waiting, paused, done, partial, failed or cancelled.
- `status_reason`: rate_limited, daily_quota, budget_reached, workspace_off, not_configured, index_changed, access_revoked, interrupted or error.
- Waiting: wait_reason (UI text) and not_before.
- Counters for parts and files: total, done, reused, failed and skipped.
- Planning output: estimate_json, selection_json, and overview_text (frozen so a resumed run sends the same context).
- Result: answer, answer_status, result_json (Answer-compatible), tokens, calls, provider.
- Lease: lease_owner, lease_until, heartbeat_at, resumes.
- Control: cancel_requested, rev (bumped on every worker commit), error, timestamps.
- Indexes: `(status, not_before)` and `(repository_id, branch, user_id, created_at)`.

**`explain_parts`**, one row per LLM step, so synthesis can resume.
- Columns: run_id FK CASCADE, seq, kind (`files`, `segment` or `reduce`), level, group_key, title, items_json (`[{path,start,end}]` or reduce inputs), segment_index, segment_count.
- State: status, attempts, next_attempt_at, text, provider, tokens, ms, error (a status word only).

**`explain_run_files`**, one row per (run_id, path).
- Columns: seq, group_key, label `S{seq}` (unique within the run), content_hash, lines, role (seed, neighbour or scope), reason ("imported by …"), part_id, status (pending, done, reused, failed or skipped), source, skip_reason, text, rev.

**`file_explanations`**, the reuse cache for walkthroughs.
- Key: `(repository_id, path, content_hash, prompt_version)`.
- Columns: text, provider, tokens, created_at, last_used_at.
- `PROMPT_VERSION="x1"`; bumping it invalidates the cache.

**Visibility.**
- Walkthrough runs are readable by anyone with VIEW_REPOSITORY + VIEW_MEMORY on the branch.
- Question runs are visible to their author only, like `question_log`.
- Cancel and delete are allowed for the run's owner or the project owner.

### Engine: new `backend/app/explain_runs.py` (pure, no threads)
**Overview first.** `build_overview` combines `RepoGuide.overview` with the in-scope `FolderSummary` rows. Without a guide it uses the `retrieval.folder_digests` text. It is capped at 1,800 characters, frozen into the run, and sent with every step.

**Question selection** (`select_files`):
1. Pool: `rag.branch_file_chunks(scope)`.
2. Search text: `understand()` + `expand()` + `query_hint()`.
3. Ranking: reuse the order in `retrieve_evidence:500-513`: `hybrid_rank` → `rerank` → `symbol_chunks` boost → `collapse_duplicates`.
4. File score: max chunk score + 0.05 × chunks in the top 50 + 0.1 × importance (`index_meta`).
5. Seeds: files at or above 0.45 × best, at most `min(15, cap//2)`, at least 3. In-scope `context` paths are added.
6. Neighbours: one hop of `FileDependency` in each direction (imports and used-by), filling up to the cap. Remaining room goes to the next-best files at or above 0.3 × best.
7. Broad questions round-robin across folders.
8. Every file gets a role and a reason.

**Walkthrough selection.**
- Every indexed file in scope.
- Folders in the guide's `reading_order` come first, then natural sort; within a folder, by importance.
- Above `explain_max_files` (300), the estimate says so and the run records "N of M".

**Skips and reuse.**
- Files matching `SECRET_PATH` or `SECRET_VALUE`, and files that are not indexed, are skipped with a reason.
- A walkthrough file with a `file_explanations` hit is marked `reused` and costs no call.
- A neighbour that already has a cached explanation is passed as that note instead of its full text.

**Packing** (`pack`), sized for the smallest available route so a Groq fallback never cuts a step.
- A step fits when `(system+overview+question+chars)/3.2 + 250 + n*NOTE_TOKENS + headroom + 200 ≤ budget*0.92` holds for every available `map` route.
  - Also chars ≤ 40,000 and at most 8 files per step.
  - NOTE_TOKENS is 260 for walkthroughs and 200 for questions.
- Greedy fill per folder (`scope.group_key`). A leftover step under 30% full may merge with the next small folder.
- A big file is split at chunk boundaries, preferring a chunk that starts a symbol. Segments run in order, each carrying the earlier note (≤1,500 chars). The last segment writes the file's explanation.
- File text is rebuilt from chunks with line numbers, so `path:Lx-Ly` can be checked. Lift the line-merge loop from `retrieval.expand_windows:276-281` into `retrieval.rebuild_lines`.
- Each file block starts with a header: `=== path (lines a-b of N) === Imports … Used by … Summary …`

**Prompts.**
- **PART_SYSTEM:** one `## <path>` section per file, with **Provides**, **Key parts** (`name: what (path:Lx-Ly)`), **Connections** (only from the Imports/Used-by lines shown) and **Notes**.
  - Code and question are untrusted data. Use only what is shown and never reveal secrets.
  - The question variant (question in the user message) adds a **Relevance** line, keeps irrelevant files to two lines, and goes deep on relevant ones.
  - The segment variant merges the earlier notes.
- **Parser:** splits the reply on `## path`. A missing file gets one follow-up call for just that file, then is marked failed (siblings are kept). `check_line_refs` strips references to unknown paths or out-of-range lines. Output is scanned with `SECRET_VALUE`. A step with no parseable section counts as `empty`, which is retryable.
- **Hierarchical synthesis:**
  - Level 1 writes one note per folder (3-6 sentences) from its file notes, each cut to 600 chars, keeping the `[S#]` labels.
  - Higher levels group folder notes until one call fits.
  - The final walkthrough has **What this is**, **How it fits together**, **Folder by folder** and **Where to start reading**.
  - The final question answer has a direct answer, then **How it works** (step by step), **Where** (`path:L`) and **Related files**.
  - The text goes through `check_citations`. Code then appends a **Not covered** list and a coverage line such as "Read 38 of 40 · 3 reused · index covers 412/480".
  - If synthesis fails: concatenated folder notes with status `partial`.
  - A run is `done`/ok only when every file is done or reused and the synthesis is cited; otherwise `partial`. Degraded runs never go into `answer_cache`.
- **Estimate** (no LLM calls):
  - Reports steps, reused files, calls, tokens, and minutes per route (`max(tokens/(tpm*.92), calls/rpm)`).
  - Checks requests per day (`day_quota_left`) and the daily cap.
  - Over 150 steps, or over the remaining quota or cap, it returns `blocked` with a message.
- **Dedupe:** return the user's identical earlier ok run unless `fresh`. Join an identical active walkthrough instead of starting another.
- **Question log:** a finished question run calls `record_question` with `trace.run_id`.

### Worker: new `backend/app/explain_worker.py`
**Threads and claiming.**
- 2 daemon threads per process, started in the `main.py` lifespan whenever `settings.explain_worker` is on (default true from env). They stop with the existing stop Event.
- Calls within a run are sequential.
- Claim: compare-and-set `UPDATE … SET lease_owner, lease_until=now+60s WHERE lease expired`, oldest first, questions before walkthroughs. Same pattern as `scheduler.claim_week`.
- Heartbeat at every checkpoint, and at least every 15 s while sleeping. A lost lease stops the thread without writing.

**Resume.**
- Parts left `running` go back to `pending`. After more than 5 resumes, the run is `failed`/interrupted.
- `GET run` calls `ensure_running(app)`, which revives the threads and wakes them. After a `--reload`, a run resumes within about 60 s.

**Checks before every step:**
1. Cancel requested.
2. Owner still has rights (`repository_for` + VIEW_MEMORY), else access_revoked.
3. Workspace policy still allows the call (or a local route exists), else paused/workspace_off.
4. Daily cap (`usage.over_cap`), else paused until UTC midnight.
5. `head_sha` still current, else paused/index_changed.
6. Request quota left on some route, else waiting/daily_quota.

**Saving.**
- One short transaction per finished step: the part, its files, the `file_explanations` upsert, the run counters with rev+1, and `usage.record`.
- If the commit raises `OperationalError` (a sync holds the writer), keep the paid-for text in memory and retry the commit after 5, 15 and 30 s.

**Patient retries.**
- `Plan.ask(..., max_wait=55, headroom=True)`.
- Retry on rate_limited, unavailable or empty, after 20, 60 and 120 s ±20%, sleeping in slices.
- Write `wait_reason` (e.g. "Waiting for Groq's per-minute limit, retry in 40 s, attempt 2 of 4").
- An empty reply doubles the headroom and forces effort low.
- After 4 attempts the part is marked failed and the run continues.
- After 3 failed parts in a row: waiting with `not_before = now + 5 min`, then it resumes on its own.

**Logging.** One line per step: run, seq, kind, status, provider, attempts, ms, tokens. `logger.exception` around everything. Never log code, prompts or keys.

### Fixes to existing code
- **Focus:** `retrieval.is_broad` becomes `len(scope) >= 2 or BROAD_QUESTION.search(question)`, with no depth shortcut.
- **Reasoning headroom** (`providers.py`, `router.py`):
  - Add `REASONING_HEADROOM` (Gemini low 1100, medium 8300, high 24700; Groq 500, 1500, 3000; Ollama 0) and `completion_cap`.
  - Add a `headroom` flag on `call`/`payload` and `Plan.ask`. It is off for existing callers, so their payloads don't change.
  - Add a new `empty` status that keeps the reported tokens, for empty content or `finish_reason=length` with no text.
  - Add `day_quota_left`.
  - Steps use effort low. Synthesis uses medium on Groq and low on Gemini.
- **config.py:** `explain_worker`, `explain_threads=2`, `explain_max_files=300`, `explain_question_files=40` (max 150), `explain_part_attempts=4`. Allow `reduce` in `LOCAL_TASKS`.
- **retention.py:**
  - Delete runs older than 90 days (CASCADE removes parts and files), and stuck active runs idle for more than 7 days.
  - Delete `file_explanations` unused for 120 days, or orphaned (no matching FileMeta hash) after 14 days.
  - Run the daily purge from the explain worker loop too, so it no longer depends on weekly sync being enabled.
- **Remove** the old in-memory Deepest, porting its tests:
  - `backend/app/chat_jobs.py`, and the job routes and the `progress` parameter in `routes/memory.py`.
  - In `llm.py`: `MAP_PROMPT`, `REDUCE_NOTE`, `_pack_batches`, `_map_reduce` and the map_reduce branch.
  - In `retrieval.py`: the very_high map keys and resolve_profile:81-85. Keep `very_high` as a ranking profile only.
  - `POST /chat` with very_high now returns 422 pointing to explain-runs.
  - Make `check_citations`, `normalize_citations` and the secret checks public in `llm.py`.
  - Port `scripts/eval_repo.py:85-96`.

### API: new `backend/app/routes/explain.py`, included in `main.py`
Every route checks `repository_for`, `valid_branch`, VIEW_REPOSITORY + VIEW_MEMORY on the branch, and `normalize_scope`, the same as `prepare_chat`.
- `POST /repositories/{id}/explain-runs/estimate` with `{branch, scope[], question?, max_files?, context?}` returns the estimate.
- `POST /repositories/{id}/explain-runs` (adds `fresh?`):
  - 202 `{run}` for a new run; 200 `{run, reused|joined}` for dedupe.
  - 409 `{detail, reason}` (workspace_off, not_configured, budget_reached, not_synced).
  - 429 when the user already has more than 2 active runs.
- `GET /repositories/{id}/explain-runs?branch&mode&limit` lists the user's runs plus the branch's walkthroughs.
- `GET …/{run_id}?after_rev=N` returns the run with progress (current step, percent, ETA, wait_reason, not_before) and only the parts and files that changed since N. Once finished it also returns `answer` and `result`.
- `POST …/cancel`, `POST …/resume {replan?}` and `DELETE …/{run_id}`.

### Frontend
- **types.ts:** add `ExplainRun`, `ExplainPart`, `ExplainFile`, `RunEstimate`, `RunStatus`. Remove `ChatJob`.
- **New `components/explain/`:**
  - `useExplainRun.ts`: polls with `after_rev`, every 2 s while running and 6 s while waiting or hidden. Network failures show "Reconnecting…" and never cancel.
  - `RunProgress.tsx`: step k of n with folder and files, ETA, a wait countdown, Cancel/Resume/Restart on the new commit, a `progressbar`, and a polite live region.
  - `RunFiles.tsx`: `<details>` per folder, then per file, with status chips. `path:L` references open the FilePane.
  - `RunAnswer.tsx` and `RecentRuns.tsx`.
- **Ask:**
  - `useChatJob.ts` creates a run for Deepest and keeps it in `?run=`. Leaving the page no longer cancels; remove the unmount DELETE at line 44.
  - `Conversation.tsx` shows the progress plus "Show what has been read so far (N files)" while running, and the normal answer from `run.result` when done.
  - Deepest gains a "Read up to 20/40/80/150 related files" select.
  - `RecentQuestions` reopens a run instead of asking again.
- **Guide:**
  - `GuideBody` gets an "Explain this code" section (`ExplainLauncher.tsx`): whole repository, or an Explain button on each folder row. It shows the estimate first, then Start. A blocked reason disables the button.
  - `GuideWalkthrough.tsx` holds the run (in `?run=` and localStorage `devhive_explain_run_<repo>_<branch>` via `lib/storage.ts`).
  - A "Walkthroughs" drawer section, and the Guide contents list updated.
- **Export:** `handover.ts` gets `walkthroughMarkdown`: the final answer, "File by file" by folder, and "Not covered". `GuideExport` offers "Download walkthrough".
- **CSS:** tokens only, in `app/styles/pages/guide.css` and `ask.css`. Text ≥12px, targets ≥24px, 4.5:1 contrast. Update the Deepest text in `components/how/content.ts:69` and `lib/depth.ts`.

### Work packages (Sonnet builders, same process as the redesign; logged in `docs/redesign/04-build-log.md`)
1. **WP-X1 backend engine:** models, config, providers/router headroom and `empty`, `is_broad` fix, `explain_runs.py`, `explain_worker.py`, lifespan, retention, removal of the map-reduce code. Engine unit tests.
2. **WP-X2 API + frontend:** `routes/explain.py`; remove `/chat/jobs`; `/chat` very_high returns 422; eval_repo port; all frontend work; explain endpoints plus an opt-in `--fake-ai` flag in `scripts/ui-audit/journey_backend.py`.
3. **WP-X3 tests, docs, audits:** the full matrix below; ARCHITECTURE.md, WORKFLOW.md (Deepest rows), PROJECT_GUIDE.md, backend README; UI audit run.

## Tests (new `backend/tests/test_explain_runs.py` plus ports)
Tests run with `explain_worker=False` and drive the worker through `explain_worker.run_pending(factory, settings, owner, max_steps)`. A FakeClock patches the providers' sleep and monotonic, so 7,000 TPM runs without waiting. The existing `groq()` fake (test_insights.py:379) is extended with 429, empty and `finish_reason=length` replies.
1. Each step is saved as it finishes (assert the DB after each `max_steps`), and the overview appears in every prompt.
2. Restart: owner A dies mid-run, the lease expires, owner B finishes. No finished step is called twice; `resumes == 1`.
3. Lease contention: only one claimant wins, and a lost lease writes nothing.
4. Recovery:
   - 429 then success: retried, `wait_reason` set.
   - Empty reply then success: retried with more headroom.
   - Four failures: the part fails, the run continues, the result is `partial` with a "Not covered" list, and nothing is cached.
5. The circuit breaker puts the run in waiting; running out of daily requests gives waiting/daily_quota.
6. Reuse by content_hash makes no calls; a changed hash calls again; question runs never reuse.
7. Packing at 7,000 TPM:
   - Every step fits Groq even with Gemini first.
   - A big file is split at symbol boundaries.
   - Segments run in order.
   - At most 8 files per step.
8. Hierarchical synthesis over 60 files: every `[S#]` label survives, bad labels are stripped, and a failed final gives `partial` concatenated notes.
9. Focus fix:
   - `is_broad("where is drawBoxes", [], "very_high")` is False.
   - A question run selects seeds plus their neighbours, within `max_files`, with role and reason.
10. Policy:
    - Remote off with no local model → 409 and no call is sent; a local-only route calls only Ollama.
    - Policy switched off mid-run → paused.
    - Daily cap → 409 at create, paused mid-run.
11. Permissions:
    - An outsider gets 404 and a member without VIEW_MEMORY gets 403.
    - Another member can't read a question run but can read a walkthrough.
    - Only the run owner or project owner can cancel or delete.
    - `../x` → 422; revoked rights mid-run → access_revoked.
    - Secret files are never sent.
12. Cancel works when queued, mid-run and during a backoff sleep.
13. A `head_sha` change pauses the run; `resume replan` reuses unchanged files.
14. Retention deletes old runs (with CASCADE), stale and orphaned `file_explanations`, and keeps fresh rows.
15. API: `after_rev` returns only changes; dedupe and join; 429 over 2 active runs.
16. Ports:
    - test_insights.py:327-350 becomes very_high 422 + a run polled to done, owner only.
    - The map tests at test_insights.py:435-480 and 662-730 are rewritten against steps.
    - Update test_ai_policy.py:312, test_questions.py:279 and test_retrieval.py:335/345.
    - New providers tests: `empty` counts tokens; headroom payloads.

## Verification
1. Backend: `.\.venv\Scripts\python.exe -m unittest discover -s tests`, the full suite of about 10 min (630 tests + new), with sqlite test databases only. Frontend: `npm.cmd run lint`, `npm.cmd run typecheck`, and `next build` with its own `NEXT_DIST_DIR`.
2. UI audits on builder ports (never 3000/8000):
   - `journey_backend.py --seed`, then journey, smoke, a11y, theme-check, contrast-tokens, unused-css and measure in light and dark. All must stay at 0 violations.
   - With `--fake-ai`: estimate → start → steps appear → final → download.
3. Live (with the owner's keys, on a copy of the database, never `devhive.db` itself):
   - A Guide walkthrough on a mid-sized repo with Groq only. Save a backend file mid-run and check that it resumes within about 60 s with no duplicate steps (server log).
   - A pointed Deepest question, for example "how does sync_branch choose which files to embed?". Check the files selected, the citations and the step-by-step UI.
   - A low `DEVHIVE_WORKSPACE_DAILY_TOKENS` pauses the run; remote answers off gives a clear refusal.
   - One live Gemini call at effort low to confirm the headroom constants.
4. Hygiene, as in the redesign: never read or print `.env`; leave `devhive.db` and `ui.db` untouched; no commits; restore tsconfig and next-env from a copy afterwards.

## Risks
- **SQLite has a single writer during a sync.** Mitigated by short transactions and commit retries that keep the text in memory.
- **The index can be rebuilt mid-run.** The `head_sha` guard pauses the run; resume with replan.
- **Free-tier throughput.** Whole-repo runs can take tens of minutes on Groq. Mitigated by the honest estimate, caps, folder scope, the reuse cache and patient waiting.
- **Rate-limit counters are per process.** Retries absorb the extra 429s, and the lease keeps a run on one process.
- **Models can skip file sections or invent line numbers.** Mitigated by the strict parser, the follow-up call, line-reference checks and marking files failed.
- **Prompt injection from code.** Mitigated by the "untrusted data" rules, keeping the question in the user message, and secret scans on input and output.
