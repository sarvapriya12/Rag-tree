# WP-B11 Removals: TurboVec, the pgvector write path, dead code

Phase 2, backend lane, last of the phase. Depends on: WP-B10. Can run in parallel with: frontend WPs. Size S.

## Goal

Delete code that does nothing useful: the TurboVec branch (it saves no work because exact cosine is computed first), the Supabase `memory_vectors` writes (written, never read), the `rag_backend` setting, duplicate `break` lines and the old 60-file quota branch. An existing `.env` that still says `DEVHIVE_RAG_BACKEND=turbovec` must keep starting.

## Why

Register V10 and V12: `rag.py:308-314` computes features and exact cosine for every chunk before the accelerator, which only blanks scores; `_rank_turbovec` (`rag.py:379-403`) rebuilds a second index under a global lock and imports `turbovec` lazily (a latent 500 on large corpora). Only `rag.py:107-110` and `syncing.py:52-56` mention `memory_vectors`, both writes. `github.py:177-179, 223-225` repeat a `break`; `indexing.py:27, 71-76` keep a quota table for the old 60-file cap.

## Files

May edit: `backend/app/rag.py`, `backend/app/syncing.py`, `backend/app/config.py`, `backend/app/health.py` (nothing should mention `rag_backend`; check), `backend/app/github.py`, `backend/app/indexing.py`, `backend/app/routes/repositories.py` (only the `invalidate_*` call added by WP-B06 in unlink, if it uses the old name), `backend/requirements-rag.txt`, `backend/tests/test_flow.py` (delete only the TurboVec test), `backend/scripts/eval_repo.py` (the `backend=` print).

May delete: `backend/migrations/001_vectors.sql` (and the `migrations/` folder if it is then empty).

Must not touch: `README.md` and other docs (WP-D02 rewrites them), the frontend.

Backups to `%TEMP%\devhive-wp-B11\backup\…` (including the deleted SQL file).

## Steps

1. `rag.py`: delete `LARGE_CORPUS`, `_TURBO_LOCK`, `_TURBO_CACHE`, `_rank_turbovec`, the `if settings.rag_backend == "turbovec" …` block in ranking (`:311-314`), and the `memory_vectors` insert in `store_chunk` (`:107-110`). Rename `invalidate_turbovec` to `invalidate_index` (it now clears only `_FEATURE_CACHE`); update the module docstring ("Canonical memory in SQL; hybrid BM25 and dense retrieval").
2. `syncing.py`: delete the `memory_vectors` insert in the rebuild loop (`:52-56`) and the `text` import if unused; call `invalidate_index`.
3. Every other caller of `invalidate_turbovec` (`rg -n "invalidate_turbovec" backend`) → `invalidate_index`.
4. `config.py`: remove the `rag_backend` field; `from_env` still reads `DEVHIVE_RAG_BACKEND` and, when it is set to anything other than `local`, logs once at WARNING "DEVHIVE_RAG_BACKEND=%s is no longer used; DevHive always searches its own index" (keep WP-B01's message). `rg -n "rag_backend" backend` must find only that warning line afterwards (and its test from WP-B01, updated to not read the field).
5. `requirements-rag.txt`: remove the `turbovec` line.
6. `tests/test_flow.py`: delete `test_turbovec_retrieval_includes_files_and_ignores_read_denial` (`:707-…`, skipped unless the package is installed) and the now-unused `importlib.util` import if nothing else uses it.
7. `github.py`: delete the duplicated `if len(batch) < 100: break` lines (`:177-179`, `:223-225`), keeping one in each loop.
8. `indexing.py`: `rg -n "MAX_FILES\b|_select_files" backend/tests`. If no test depends on the 60-file quota branch, delete `MAX_FILES` and the special-case branch (`:27`, `:71-76`); if a test does, leave it and record why.
9. `scripts/eval_repo.py`: drop `backend={settings.rag_backend}` from the first print.
10. Delete `migrations/001_vectors.sql`.

## Tests

No new tests. The suite must pass; one skipped test disappears. Update the WP-B01 contract test that checked `rag_backend == "local"` to check that `from_env` with `DEVHIVE_RAG_BACKEND=turbovec` starts and logs the warning (use `assertLogs("devhive", "WARNING")`).

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- Full suite passes (count = before minus the deleted TurboVec test).
- `rg -n -i "turbovec|memory_vectors" backend` finds nothing except, possibly, the deprecation warning text (no "turbovec" inside it is fine either way).
- `rg -n "invalidate_turbovec" backend` finds nothing.

## Ports and dist dir

None.

## Build log

Append your section with the removed line counts per file and the decision on `MAX_FILES`.
