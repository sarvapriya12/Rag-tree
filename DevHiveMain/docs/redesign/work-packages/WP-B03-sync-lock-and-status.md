# WP-B03 Sync lock, status and coverage

Phase 1, backend lane. Depends on: WP-B02 (allowed reads no longer write audit rows, so status polling is read-only). Can run in parallel with: frontend WPs only. Size M.

## Goal

One sync per branch at a time (409 for the second); a `branch_sync_status` row per branch that says running, done or failed, with counts and coverage; a background mode for the UI; a weekly scheduler that retries failed branches instead of closing the week; and the coverage object (how much of the branch the index holds) in sync, scope-tree and guide responses.

## Why

- No lock: `syncing.py:21-101`, `routes/repositories.py:510-524`. Two syncs race on the unique key `(repository, branch, sha)` (`models.py:197`) and end in a 500 after the embedding work (register V5).
- Failures are invisible (A-1); a failed weekly branch still closes the week (`scheduler.py:140-146`, V13).
- The index is often partial and nobody is told (`indexing.py:219-229` writes `partial`; only a toast reads it, `frontend/lib/useRepo.ts:78`, V3).
- A first sync can take minutes (about 250 s cold for a 156-file repository in an earlier session); the Next proxy may give up.

## Files

May create: `backend/app/sync_jobs.py`, `backend/tests/test_sync.py`.

May edit: `backend/app/syncing.py`, `backend/app/indexing.py`, `backend/app/scheduler.py`, `backend/app/routes/repositories.py`, `backend/app/routes/memory.py` (only the `repository_guide` function, to add `coverage`), `backend/tests/test_flow.py` only if an existing sync assertion must change (record it).

Must not touch: `models.py`, `config.py`, `main.py` (WP-B01), `rag.py` (WP-B11), other modules, the frontend.

Backups to `%TEMP%\devhive-wp-B03\backup\…` before the first edit of each existing file.

## Steps

### 1. `indexing.index_branch_files` returns coverage facts

Add to the returned dict: `"eligible_files": len(eligible)`, `"file_cap": max_files`, `"reasons": reasons` where `reasons` is built in this order: `"file_cap"` if `len(eligible) > max_files`; `"tree_truncated"` if `tree.get("truncated")`; `"unreadable"` if any selected path is missing from `contents`. `partial` keeps its current meaning (`bool(reasons)`). On the cached early return (`indexing.py:126-128`), read the stored `BranchSyncStatus` row for this branch and return its `eligible_files`, `file_cap` and decoded `partial_reasons` (nulls and `[]` when there is no row).

### 2. `syncing.sync_branch`

- New keyword argument `progress: Callable[[str], None] | None = None`, called with `"commits"` before fetching commits, `"files"` before `index_branch_files`, `"saving"` before the final commit. It must not touch the database.
- The returned dict gains `eligible_files`, `file_cap`, `reasons` (from the snapshot dict; for the no-tree path use nulls and `[]`).
- No other behaviour change.

### 3. `sync_jobs.py` (new)

Module docstring: one sync per (repository, branch) at a time; status rows are written only before and after the sync, never during it, because SQLite has one writer and the sync's own transaction holds it once commits are flushed.

```python
class SyncBusy(Exception):
    """Another sync of this branch is running in this process."""

def iso(value) -> str | None:
    """ISO 8601 with a zone; SQLite returns naive UTC datetimes."""

def is_running(repo_id: str, branch: str) -> bool: ...
def running_branches(repo_id: str) -> list[str]: ...           # used by unlink (WP-B06)
def stage(repo_id: str, branch: str) -> str | None: ...        # in-memory stage, or None

def run_sync(factory, settings, repo_id: str, branch: str, *, actor_id: str | None, trigger: str,
             limit: int, github_for) -> dict:
    """Run one sync under the branch's slot and record its status. Raises SyncBusy when the slot is taken.
    `github_for(db, repo, project)` returns the GitHub client (the route and the scheduler pick it differently).
    Returns sync_branch's result plus "coverage"; re-raises the sync's exception after recording `failed`."""

def start_background(factory, settings, repo_id, branch, *, actor_id, limit, github_for, after=None) -> dict:
    """Take the slot now (SyncBusy if taken), then run the sync in a daemon thread; `after()` runs on success
    (the route passes the summary scheduling). Returns {"branch", "state": "running", "trigger": "manual", "started_at"}."""

def coverage_for(db, repo_id: str, branch: str) -> dict: ...
def coverage_note(coverage: dict, branch: str) -> str: ...
def status_json(db, settings, repo_id: str, branch: str) -> dict: ...
```

Rules for `run_sync`:
1. Take the slot under a module `Lock` (`_RUNNING: set[tuple[str, str]]`); taken → `SyncBusy`.
2. In a new session from `factory`: upsert the status row: `state="running"`, `trigger`, `started_at=now`, `finished_at=None`, `error=None`, `actor_id`; commit; close.
3. In another new session: load repository and project, build the client with `github_for`, call `sync_branch(..., progress=lambda s: _STAGE.__setitem__(key, s))`. On success commit happens inside `sync_branch`.
4. In a new session: write `state="done"`, `finished_at`, `last_success_at=finished_at`, `imported`, `head_sha` (the snapshot sha), `indexed_files`, `eligible_files`, `file_cap`, `file_chunks`, `partial`, `partial_reasons=json.dumps(reasons)`; commit. Or on exception: `state="failed"`, `finished_at`, `error=user_message(exc)`; commit; then re-raise.
5. Always release the slot and clear the stage (`finally`).
6. Log one line on `devhive.sync`: repository id, branch, trigger, state, ms, imported, indexed, eligible (never tokens).

`user_message(exc)`: for `HTTPException` its `detail` (these texts are written for users, for example "GitHub token denied or rate limit reached"); otherwise `f"Sync failed ({type(exc).__name__}). See the server log."`; cut to 300 characters.

`coverage_for(db, repo_id, branch)` returns the coverage object:

```json
{"indexed_files": 400, "eligible_files": 1212, "file_cap": 400, "partial": true, "reasons": ["file_cap"], "known": true}
```

- Status row with `eligible_files` not null → values from the row, `known: true`.
- Else a `BranchSnapshot` exists → `{"indexed_files": snapshot.indexed_files, "eligible_files": null, "file_cap": null, "partial": snapshot.partial, "reasons": [], "known": false}`.
- Else all counts null, `partial: false`, `reasons: []`, `known: false`.

`coverage_note(coverage, branch)`: `""` unless `coverage["partial"]`. Known counts: `f"_This index covers {indexed:,} of {eligible:,} files on `{branch}`, so the answer may be in a file that was not indexed._"`. Unknown counts: `f"_This index may not cover every file on `{branch}`, so the answer may be in a file that was not indexed._"`.

`status_json(db, settings, repo_id, branch)` returns:

```json
{"branch": "main", "state": "done", "trigger": "manual", "stage": null,
 "started_at": "…", "finished_at": "…", "last_success_at": "…", "error": null, "imported": 3,
 "head_sha": "…", "needs_reindex": false, "coverage": {"…": "coverage_for"},
 "weekly": {"enabled": true, "next_run": "…", "day": "Sunday", "local_time": "02:00", "time_zone": "Asia/Kolkata"}}
```

- No row and no snapshot → `state: "never"`, other fields null, `imported: 0`.
- No row, snapshot exists → `state: "done"`, `last_success_at` and `finished_at` = `iso(snapshot.indexed_at)`, `head_sha` from the snapshot.
- Row `running` but `is_running` is false (the process restarted) → rewrite the row to `failed` with error "Interrupted: the server restarted during this sync." and report that.
- `stage` comes from memory while running.
- `needs_reindex`: as in `repository_sync_schedule` (`repositories.py:546`).
- `weekly`: from settings and `scheduler.next_run` (null `next_run` when disabled).

### 4. `routes/repositories.py`

- `POST /repositories/{repo_id}/sync?branch=&limit=&background=`: same permission checks as today (`:515-519`). The route builds `github_for = lambda db, repo, project: client_for_repository(db, repo, project, user_row, settings)`, where `user_row` is re-read in the sync's session (the request session closes). 
  - `background=false` (default): `run_sync(request.app.state.session_factory, settings, …, trigger="manual")`, then `schedule_upgrade(...)` as today; return the result plus `"coverage"`. 
  - `background=true`: `start_background(..., after=lambda: schedule_upgrade(...))`; return 202 with the body from `start_background`.
  - `SyncBusy` → `HTTPException(409, "This branch is already syncing. Wait for it to finish.")`.
  - Keep the response JSON of the synchronous path a superset of today's (`syncing.py:100-101`).
- `GET /repositories/{repo_id}/sync-status?branch=`: `repository_for`, valid branch, `VIEW_REPOSITORY`; returns `status_json`.
- `GET /repositories/{repo_id}/scope-tree`: add `"coverage": coverage_for(...)`.
- Leave `/sync-schedule` as it is (removed in WP-B12).

### 5. `routes/memory.py`, `repository_guide` only

Add `"coverage": coverage_for(db, repo_id, branch)` to both return paths.

### 6. `scheduler.py`

- `refresh_selected_branches`: replace the direct `sync_branch` call (`scheduler.py:107-112`) with `run_sync(factory, settings, repo_id, branch, actor_id=None, trigger="weekly", limit=100, github_for=...)` where `github_for` returns the client computed for the repository's owner (as today, `:89`). `SyncBusy` counts as completed (someone else is syncing that branch). Keep `schedule_upgrade` after success.
- `run_due_sync`: when `failed > 0`, do not set `completed_at`; set `branches_completed`, `branches_failed` and `lease_until = now + RETRY_DELAY` with `RETRY_DELAY = timedelta(minutes=30)`, log at WARNING "Weekly memory sync: %s branches failed; retrying in 30 minutes". `claim_week` already re-claims an incomplete week whose lease has expired. When `failed == 0`, set `completed_at` as today.

## Interfaces (exact)

- `POST /repositories/{id}/sync?branch=main&background=true` → 202 `{"branch": "main", "state": "running", "trigger": "manual", "started_at": "2026-11-22T09:10:00+00:00"}`.
- 409 `{"detail": "This branch is already syncing. Wait for it to finish."}`.
- `GET /repositories/{id}/sync-status?branch=main` → the `status_json` shape.
- `GET /repositories/{id}/scope-tree` and `GET /repositories/{id}/guide` gain `coverage`.
- Python, used by WP-B05 and WP-B06: `sync_jobs.coverage_for`, `sync_jobs.coverage_note`, `sync_jobs.status_json`, `sync_jobs.is_running`, `sync_jobs.running_branches`, `sync_jobs.iso`.

## Tests (`tests/test_sync.py`)

Use the `FakeGitHub` style from `tests/test_flow.py` (patch `app.routes.repositories.GitHubClient`). Build apps on temp SQLite files.

1. Lock: call `run_sync` in a thread whose fake GitHub blocks on a `threading.Event` inside `commits()`; while it waits, a second `run_sync` for the same branch raises `SyncBusy`, and `POST /sync` returns 409. Release; the first finishes; exactly one `commit_records` row per sha.
2. Background: `POST /sync?background=true` returns 202; poll `GET /sync-status` (sleep 0.1 s, up to 10 s) until `state == "done"`; `imported >= 1`; `coverage.known` true.
3. Failure: a fake whose `commits()` raises `HTTPException(502, "GitHub token denied or rate limit reached")` → synchronous `POST /sync` returns 502 and `sync-status` reports `failed` with that error.
4. Coverage: `Settings(..., max_index_files=1)` and a fake tree with three eligible files → sync result `partial` true, `eligible_files == 3`, `coverage.reasons == ["file_cap"]`; `scope-tree.coverage` equal; `coverage_note` mentions "1 of 3".
5. Interrupted: write a status row with `state="running"` directly, without the slot → `sync-status` reports `failed` with "Interrupted".
6. Scheduler: a fake where one repository's `commits()` raises → after `run_due_sync` on a Sunday time, the `weekly_sync_runs` row has `completed_at` null, `branches_failed == 1`, `lease_until` about 30 minutes ahead; a run with no failures sets `completed_at`.
7. Legacy branches: a snapshot without a status row → `coverage.known` false and `state == "done"`.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_sync.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- New tests and the full suite pass.
- `rg -n "sync_branch\(" backend/app` shows calls only from `sync_jobs.py` (and its definition).
- `rg -n "completed_at=datetime.now" backend/app/scheduler.py` occurs only on the no-failure path.

## Ports and dist dir

None.

## Build log

Append your section. Under "Notes for other WPs": "WP-F03: use `POST /sync?background=true` and poll `GET /sync-status` every 2 s while `state == running`. WP-B05/B06: use `sync_jobs.coverage_for`, `coverage_note`, `status_json`."
