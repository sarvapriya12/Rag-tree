# WP-B13 Platform hardening: retention, usage upsert, cheaper history, cache purge, warm features

Phase 3, backend lane, last. Depends on: WP-B12. Can run in parallel with: F11, F12, D01. Size S.

## Goal

Small fixes with clear value: delete old records on a schedule; count AI usage without a race; stop loading every commit with its diff on every question; move the answer-cache purge off the request path; build the search features for a branch right after its sync so the first question is not slow.

## Why

- Tables grow forever (`audit_events`, `session_tokens`, `password_reset_uses`, `weekly_sync_runs`; A-9); the new `question_log` promises a 90-day limit (`03` section 4.4 and the How it works page).
- `usage.record` reads then writes the `(project, day, provider)` row; two first calls of the day collide on the primary key and the answer fails at the final commit (`01-backend` F18, not re-verified: confirm by reading `usage.py:14-26`).
- `routes/memory.branch_history` loads every `CommitRecord` of the branch including the 12 KB `diff_summary` and sorts in Python (`memory.py:60-75`, F06).
- `answer_cache.store` runs a full-table delete on every store (`answer_cache.py:43-45`, F20).
- Every sync changes chunk ids, so the first question rebuilds every feature under a process-wide lock (`rag.py:220-229`, F07).

## Files

May create: `backend/app/retention.py`, `backend/tests/test_hardening.py`.

May edit: `backend/app/scheduler.py`, `backend/app/usage.py`, `backend/app/routes/memory.py` (only `branch_history`), `backend/app/answer_cache.py`, `backend/app/sync_jobs.py` (the warm-up call after a successful sync).

Must not touch: `models.py`, `rag.py` (call its existing functions only), the frontend.

Backups to `%TEMP%\devhive-wp-B13\backup\…`.

## Steps

1. `retention.py`: `purge(factory, now=None) -> dict` deletes, each in its own transaction, and returns counts: `session_tokens` with `expires_at < now`; `password_reset_uses` older than 30 days; `audit_events` older than 365 days; `question_log` older than 90 days; `weekly_sync_runs` older than 180 days (by `week`); `answer_cache` older than its existing age limit (`answer_cache.py`, read the constant). Logs one INFO line with the counts on `devhive.scheduler`.
2. `scheduler.weekly_sync_loop`: run `retention.purge(factory)` once at start and then once every 24 hours (track the last run time in a local variable; never more often). Exceptions are logged and do not stop the loop.
3. `answer_cache.store`: remove the full-table purge (retention does it).
4. `usage.record`: an upsert. SQLite and Postgres both support `INSERT … ON CONFLICT (project_id, day, provider) DO UPDATE SET tokens = llm_usage.tokens + excluded.tokens, calls = llm_usage.calls + excluded.calls`. Use SQLAlchemy's dialect-specific `insert` (`sqlalchemy.dialects.sqlite.insert` or `sqlalchemy.dialects.postgresql.insert`, chosen by `db.bind.dialect.name`) with `on_conflict_do_update`. Keep the signature; the caller still commits.
5. `branch_history`: `select(CommitRecord).options(defer(CommitRecord.diff_summary)).where(...).order_by(CommitRecord.committed_at.desc()).limit(500)`; drop the Python sort. Result identical for the existing tests.
6. `sync_jobs.run_sync`: after recording `done`, in the same thread, warm the branch's search features with the existing feature builder in `rag.py` (read `rag._features` or the function `retrieval.retrieve_evidence` calls to build them; call it for this repository and branch with a fresh session; log and ignore failures). Do not hold the sync slot while warming (release it first).

## Tests (`tests/test_hardening.py`)

1. `purge` deletes an expired session, a 100-day-old `question_log` row and a 400-day-old audit row, and keeps fresh ones.
2. `usage.record` called twice for the same new day and provider (two sessions, both before either commits, then both commit) ends with the summed tokens; no IntegrityError. (If SQLite's locking makes true concurrency impractical in a test, call `record` twice in two sessions sequentially without the old read path and assert the sum, and say so in the build log.)
3. `branch_history` returns at most 500 commits, newest first, and does not load `diff_summary` (assert the attribute is unloaded with `sqlalchemy.inspect(row).unloaded`).
4. After a successful `run_sync`, the feature cache for the repository is populated (inspect the cache structure the builder uses).

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_hardening.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- New tests and the full suite pass.
- `rg -n "delete\(AnswerCache\)" backend/app/answer_cache.py` finds nothing.

## Ports and dist dir

None.

## Build log

Append your section with the purge limits used.

## Coordinator addition (from WP-B09)
The answer cache key in `answer_cache.py` does not include `DEVHIVE_QUERY_EXPANSION` or the reranker setting (`DEVHIVE_RERANK_MODEL`), so an answer cached under one retrieval setting is served after the setting changes, until the branch moves. Add both settings (their effective values, not secrets or paths) to the cache key, and add a test: the same question under expansion off and then symbols must not share a cache entry. Keep the existing cache tests green.

## Coordinator addition (from WP-F08)
Audit paging (`GET /projects/{id}/audit?before=&limit=`) compares a strict `created_at < before`, so rows that share an identical timestamp across a page boundary would be skipped. Change it to a stable keyset on (`created_at`, `id`) (for example a cursor made of both) while keeping `before` working for callers that send only a timestamp, and add a test that inserts more than one page of rows with identical `created_at` and walks every page without losing or repeating a row.
