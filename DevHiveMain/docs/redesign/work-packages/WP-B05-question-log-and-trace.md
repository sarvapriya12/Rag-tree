# WP-B05 Question log and answer trace

Phase 1, backend lane. Depends on: WP-B03 (coverage helpers), WP-B04 (`citation_check`, `llm_tokens`, `uncited`). Can run in parallel with: frontend WPs only. Size M.

## Goal

Every answered question is saved for the person who asked it (recent questions, rating, delete); every answer carries a trace ("How this was found") and the coverage object; answers on a partial index say so; one structured log line per question; an answer is returned even when the database is too busy to save the side records.

## Why

- Answers live only in React state and vanish on reload (`01-frontend` F06). There is no record of why an answer was poor (`01-backend` F11). No logging line exists per question (V17).
- The partial-index note must reach no-AI and fallback answers too (V3).
- `memory.chat` audit rows (`routes/memory.py:404-405, 434-435, 506-509`) record allowed reads; the question log replaces them (S-08).

## Files

May create: `backend/app/routes/questions.py`, `backend/tests/test_questions.py`.

May edit: `backend/app/routes/memory.py`, `backend/app/main.py` (only to add `app.include_router(questions.router)` and its import), existing tests only if they assert on the removed `memory.chat` audit rows (none expected; check with `rg "memory.chat" backend/tests`).

Must not touch: `models.py` (the `QuestionLog` table already exists from WP-B01), `llm.py`, `query.py`, other modules, the frontend.

Backups to `%TEMP%\devhive-wp-B05\backup\…`.

## Steps

### 1. `routes/questions.py` (new)

Contents:

```python
"""The questions a person asked: their recent list, a rating, and delete. Only the author ever sees a row."""

router = APIRouter(tags=["Questions"])

def commit_or_skip(db: Session, what: str) -> bool:
    """Commit side records (log, cache, usage). If SQLite is busy because a sync is writing, roll back and keep going:
    the person still gets the answer. Returns whether the commit happened."""
    try:
        db.commit()
        return True
    except OperationalError:
        db.rollback()
        logging.getLogger("devhive.ask").warning("Database busy: %s not saved", what)
        return False

def build_trace(result: dict, *, intent: str, routed: str, depth: str, scope: list[str], scope_files: int,
                stats: dict, profile: dict | None, coverage: dict, cached: bool, duration_ms: int,
                expansion: list[str] | None = None, hint_used: bool = False, rerank_attempted: bool = False,
                intent_model: dict | None = None) -> dict: ...

def record_question(db: Session, *, user, project_id: str, repo_id: str, branch: str, body, intent: str,
                    routed: str, result: dict, trace: dict, duration_ms: int) -> str:
    """Add one QuestionLog row (not committed) and return its id."""

@router.get("/repositories/{repo_id}/questions")
def recent_questions(repo_id: str, branch: str, limit: int = Query(default=20, ge=1, le=50), ...): ...

@router.put("/questions/{question_id}/rating")
def rate_question(question_id: str, body: RatingIn, ...): ...

@router.delete("/questions/{question_id}", status_code=204)
def delete_question(question_id: str, ...): ...
```

`build_trace` returns exactly (values from `result`, `stats` = `result["retrieval"]` counts, `profile`):

```json
{"intent": "explain", "routed": "ai", "depth": "medium", "scope": ["backend/app"], "scope_files": 412,
 "candidates": 1840, "ranked": 400, "windows": 6, "folders_in_scope": 9, "folders_covered": 3, "folders_with_code": 3,
 "top_score": 0.83, "evidence_chars": 9800, "expansion": [], "hint_used": false, "rerank_attempted": false,
 "intent_model": null, "provider": "groq", "local": false, "llm_status": "ok", "llm_calls": 1, "tokens": 3120,
 "citations": {"valid": 4, "removed": 0, "uncited": false}, "cached": false, "duration_ms": 2310,
 "coverage": {"indexed_files": 400, "eligible_files": 1212, "file_cap": 400, "partial": true, "reasons": ["file_cap"], "known": true}}
```

- `top_score`: the largest `score` among `result["files"]`, rounded to 3 places, or null.
- `scope_files`: the number of indexed files inside the scope (the caller computes it from the scope tree query it already runs, or passes the candidates' distinct paths count; use `len({chunk.path for chunk in retrieved["pool"]})` when available, else 0).
- `provider`: `result.get("llm_provider")`; `local`: `provider == "ollama"`.
- `citations`: `result.get("citation_check")` or `{"valid": 0, "removed": 0, "uncited": false}`.
- `tokens`: `result.get("llm_tokens", 0)`.
- Missing counts are 0, never absent.

`record_question` stores: `question=body.message[:300]`, `depth`, `scope_json=json.dumps(scope)`, `intent`, `routed`, `llm_status=result.get("llm_status", "")`, `provider`, `tokens`, `cached`, `trace_json=json.dumps(trace)`, `duration_ms`, `intent_model` and `intent_model_confidence` from `trace["intent_model"]` when present.

Routes:
- `GET /repositories/{repo_id}/questions?branch=&limit=`: `repository_for`, valid branch, `VIEW_MEMORY`; rows where `user_id == caller`, `repository_id`, `branch`, newest first. Response `{"questions": [{"id", "question", "branch", "depth", "scope": [...], "intent", "routed", "llm_status", "provider", "cached", "rating", "created_at"}]}` (`created_at` via `sync_jobs.iso`).
- `PUT /questions/{id}/rating` body `RatingIn` (`schemas.py`, from WP-B01): the row must belong to the caller, else 404 "Question not found"; `rating` 0 stores null. Response `{"id", "rating"}`.
- `DELETE /questions/{id}`: same ownership rule; 204.

### 2. `routes/memory.py`, `answer_question`

Change, keeping every existing response field:

1. At the start: `started = time.monotonic()`.
2. Cache hit path (`:400-407`): remove the `log(... "memory.chat" ...)`; add `cached["coverage"] = coverage_for(...)` (the cached payload may predate it), a trace with `cached=True`, `routed="cache"`, record the question, `commit_or_skip`, return with `question_id` and `trace`.
3. Before calling `explain` and before the direct answers: `coverage = coverage_for(db, repo_id, branch)`; `result["coverage"] = coverage`.
4. Direct answers (`:492-497`) and the extractive fallback: when `coverage["partial"]`, append `"\n\n" + coverage_note(coverage, branch)` to `result["answer"]`. Do it once, after `explain` has run (so a model answer, which was told about coverage in its prompt, is left alone; only `routed != "ai"` answers and answers where `explanation` is None get the note).
5. `result["retrieval"]` (`:503-505`) gains `"coverage": coverage`.
6. Build the trace with `build_trace(...)`; `result["trace"] = trace`.
7. Remove the `log(... "memory.chat" ...)` lines at `:434-435` and `:506-509`.
8. Record the question (`routed` is `"ai"`, `"show"`, `"history"`; the "nothing indexed" early return (`:432-440`) records `routed="none"` and also returns `question_id`, `trace`, `coverage`); then `result["question_id"] = id`.
9. Replace the final `db.commit()` with `commit_or_skip(db, "question log, cache and usage")`; if it returns False set `result["question_id"] = None`.
10. Log one line: `logging.getLogger("devhive.ask").info("question %s", json.dumps({"id": qid, "repo": repo_id, "branch": branch, "depth": depth, "intent": intent, "routed": routed, "windows": …, "candidates": …, "provider": …, "status": …, "tokens": …, "cached": …, "ms": duration_ms, "chars": len(body.message)}))`. Never log the question text.
11. The file-outside-the-snapshot path (`:424-431`) returns as today plus `question_id`, `trace` (routed `"ai"` if `llm_status == "ok"`, else `"none"`), `coverage`.

The Very-high job path (`start_chat_job`, `:524-543`) calls the same function, so it gets all of this.

### 3. `main.py`

`from .routes import auth, memory, people, projects, questions, repositories` and `app.include_router(questions.router)`.

## Interfaces (exact)

- `POST /repositories/{id}/chat` and the job result gain `"question_id"`, `"trace"` (shape above), `"coverage"`; `retrieval.coverage`.
- `GET /repositories/{id}/questions?branch=main&limit=20` → `{"questions": [ … ]}` as above.
- `PUT /questions/{id}/rating` `{"rating": 1}` → `{"id": "…", "rating": 1}`; `{"rating": 0}` → `{"id": "…", "rating": null}`.
- `DELETE /questions/{id}` → 204; someone else's id → 404 "Question not found".

## Tests (`tests/test_questions.py`)

Use the setup of `tests/test_insights.py` (fake GitHub, a synced branch, patched `app.providers.httpx.post`).

1. A chat returns `question_id` (a 36-character id) and a `trace` with every key in the shape above; `trace.coverage == result.coverage`.
2. `GET /questions` returns that question for its author and an empty list for another member of the workspace.
3. Rating: set 1, read it back in the list; set 0 → null; another user rating it → 404.
4. Delete: 204, gone from the list; deleting again → 404.
5. Asking the same question twice: the second row has `routed == "cache"` and `cached` true.
6. A show question at Low on a partial index (`Settings(max_index_files=1)`, three eligible files) → the answer text contains "covers 1 of 3 files" and `routed == "show"`.
7. `commit_or_skip` with a mock session whose `commit` raises `sqlalchemy.exc.OperationalError("x", {}, Exception())` returns False and calls `rollback`.
8. No `audit_events` row with action `memory.chat` is written by a chat.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_questions.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- New tests and the full suite pass.
- `rg -n "\"memory.chat\"" backend/app` finds nothing.
- `rg -n "info\(\"question" backend/app/routes/memory.py` finds one line, and it does not include `body.message` itself.

## Ports and dist dir

None.

## Build log

Append your section. Under "Notes for other WPs": "WP-F05: chat results carry `question_id`, `trace`, `coverage`; use `/questions` for Recent questions and rating. WP-B08 and WP-B09 add `intent_model`, `expansion`, `hint_used`, `rerank_attempted` values through `build_trace`'s keyword arguments."
