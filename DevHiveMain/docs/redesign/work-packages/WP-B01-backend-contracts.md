# WP-B01 Backend contracts and observability

Phase 1, backend lane, first. Depends on: WP-00. Can run in parallel with: WP-F01 (frontend only). Size M.

## Goal

Put every new configuration variable, table, column and input schema of the redesign in place in one change, configure logging, give `/health` its new shape, make SQLite wait instead of failing when busy, and stop the test suite from touching the owner's database.

## Why

`config.py`, `models.py`, `schemas.py` and `main.py` are needed by almost every later backend WP. Defining them once here means later WPs never edit them in parallel. Logging is not configured anywhere today (`main.py:1-39` has loggers but no `basicConfig`), so info lines are dropped. `/health` returns only `{"status", "rag_backend"}` (`main.py:75-77`). Importing `app.main` in a test builds the app against `backend/.env`'s database (`main.py:87`), normally the owner's `devhive.db`.

## Files

May create:
- `backend/app/logs.py`
- `backend/app/health.py`
- `backend/tests/test_contracts.py`

May edit:
- `backend/app/config.py`
- `backend/app/models.py`
- `backend/app/schemas.py`
- `backend/app/main.py`
- `backend/app/database.py`
- `backend/.env.example`
- the first lines of these eight test modules, only to add one `setdefault` line: `tests/test_accounts.py`, `test_flow.py`, `test_index_v6.py`, `test_insights.py`, `test_people.py`, `test_providers.py`, `test_query.py`, `test_supabase_auth.py`

Must not touch: any other file; `backend/.env`; `backend/devhive.db`; the frontend.

Before the first edit of each existing file, copy it to `%TEMP%\devhive-wp-B01\backup\<path relative to DevHiveMain>`.

## Steps

### 1. Test isolation

In each of the eight test modules, directly under the existing line `os.environ.setdefault("DEVHIVE_SECRET", ...)`, add:

```python
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database
```

`load_dotenv()` (called by `Settings.from_env`) does not override a variable that is already set, so the app built at import uses a private in-memory database.

### 2. `database.py`

In `make_engine`, for SQLite use `{"connect_args": {"check_same_thread": False, "timeout": 30}}` (wait up to 30 s for the single writer instead of failing at once). Nothing else changes.

### 3. `config.py`

- Import `field` from `dataclasses`. Mark secrets so `repr(settings)` never shows them: `secret: str = field(repr=False)` (it has no default; keep it second), and `field(default="", repr=False)` for `supabase_secret_key`, `groq_api_key`, `gemini_api_key`, `github_token`, `github_client_secret`.
- Add these fields (dataclass default shown; `from_env` uses the same default):

| Field | Type, default | Env var | Parsing |
|---|---|---|---|
| `log_level` | `str = "INFO"` | `DEVHIVE_LOG_LEVEL` | upper-cased; must be one of DEBUG, INFO, WARNING, ERROR, else RuntimeError |
| `ollama_url` | `str = "http://127.0.0.1:11434"` | `DEVHIVE_OLLAMA_URL` | stripped, trailing `/` removed |
| `ollama_model` | `str = ""` | `DEVHIVE_OLLAMA_MODEL` | stripped |
| `ollama_fast_model` | `str = ""` | `DEVHIVE_OLLAMA_FAST_MODEL` | stripped |
| `ollama_ctx` | `int = 8192` | `DEVHIVE_OLLAMA_CTX` | clamp 2048..131072 |
| `ollama_timeout` | `int = 180` | `DEVHIVE_OLLAMA_TIMEOUT` | clamp 5..1800 |
| `ollama_allow_remote` | `bool = False` | `DEVHIVE_OLLAMA_ALLOW_REMOTE` | true only for `1`, `true`, `yes` |
| `local_tasks` | `tuple[str, ...] = ()` | `DEVHIVE_LOCAL_TASKS` | comma list, stripped, lower-cased, empty items dropped; each must be in `LOCAL_TASKS = ("summarize", "rewrite", "map", "answer_low", "answer_medium")`, else `RuntimeError("DEVHIVE_LOCAL_TASKS may list only: summarize, rewrite, map, answer_low, answer_medium")` |
| `intent_model` | `str = "off"` | `DEVHIVE_INTENT_MODEL` | one of off, shadow, on; else RuntimeError |
| `intent_threshold` | `float = 0.8` | `DEVHIVE_INTENT_THRESHOLD` | float clamp 0.5..0.99 |
| `query_expansion` | `str = "off"` | `DEVHIVE_QUERY_EXPANSION` | one of off, symbols; else RuntimeError |

- `DEVHIVE_RAG_BACKEND`: stop raising for unknown values. Read it; if it is set and not `local`, log once at WARNING on logger `devhive` "DEVHIVE_RAG_BACKEND=%s is no longer used; DevHive always searches its own index" and store `"local"`. Keep the `rag_backend` field (WP-B11 removes it).
- Export the constant `LOCAL_TASKS` at module level (later WPs import it).

### 4. `models.py`

Add `email_verified` to `User` and the three tables below, exactly (add `Index` and `Float` imports already present; `ondelete="SET NULL"` needs no new import).

```python
    # True once the email address was proven (a verified GitHub or Google sign-in, a Supabase link, or a recovery
    # link). NULL on older rows: see routes/auth.email_proven.
    email_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
```

```python
class BranchSyncStatus(Base):
    """The last sync of one branch: running or finished, what it read, and how much of the branch it covered."""
    __tablename__ = "branch_sync_status"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    state: Mapped[str] = mapped_column(String(12), default="idle")            # running | done | failed
    trigger: Mapped[str | None] = mapped_column(String(12), nullable=True)    # manual | weekly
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
    """One question someone asked: what, how it was answered and how it was found. Only its author sees it."""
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
    routed: Mapped[str] = mapped_column(String(20))         # ai | show | history | cache | none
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
    """Per-workspace choices. No row means the defaults: outside AI allowed for answers and for summaries."""
    __tablename__ = "workspace_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    remote_answers: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_summaries: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
```

### 5. `schemas.py`

Add:

```python
class RatingIn(BaseModel):
    rating: Literal[-1, 0, 1]  # 0 clears the rating


class AiPolicyIn(BaseModel):
    remote_answers: bool
    remote_summaries: bool


class ProjectRenameIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
```

Change `TCCIn`: `change_summary: str = Field(default="", max_length=5000)` and `comment: str = Field(default="", max_length=5000)` (one note text, `thought`, is enough; the other two become optional).

### 6. `logs.py` (new)

```python
"""Logging for the API process. Uvicorn may already have configured handlers; then only the level is set."""
import logging
from .config import Settings

NAMES = ("devhive", "devhive.ask", "devhive.providers", "devhive.sync", "devhive.scheduler", "devhive.local")


def configure(settings: Settings) -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for name in NAMES:
        logging.getLogger(name).setLevel(settings.log_level)
```

Note: existing modules use `logging.getLogger(__name__)` (`app.scheduler`) or `"devhive"`; leave them.

### 7. `health.py` (new)

Functions (later WPs replace the bodies of the three `*_status` stubs; keep their names and return keys):

```python
def local_model_status(settings) -> dict:   # WP-B07 fills this in
    return {"enabled": False, "reachable": None, "model": None, "model_present": None,
            "fast_model_present": None, "tasks": list(settings.local_tasks), "checked_at": None, "error": None}

def intent_model_status(settings) -> dict:  # WP-B08 fills this in
    return {"mode": settings.intent_model, "ready": False}

def reranker_status(settings) -> dict:      # WP-B09 fills this in
    return {"configured": bool(settings.rerank_model), "loaded": False}

def report(app_state) -> dict: ...          # the /health body, below
def warm(settings) -> None: ...             # load the embedding model (moved from main.warm_embedding_model)
```

`report(app_state)` uses `app_state.settings`, `app_state.engine`, `app_state.session_factory`:
- `database`: run `SELECT 1` on the engine; `"ok"` or `"error"`; `status` is `"degraded"` when the database fails, else `"ok"`.
- `embedding`: `{"mode": "semantic" if settings.embedding_model else "lexical", "profile": rag.embedding_profile(settings), "loaded": bool(settings.embedding_model) and rag._load_model.cache_info().currsize > 0}` (never triggers a load).
- `weekly_sync`: `{"enabled", "next_run"` (from `scheduler.next_run(datetime.now(timezone.utc), settings.weekly_sync_hour).isoformat()` when enabled, else null)`, "last_week", "completed_at", "branches_completed", "branches_failed"}` from the newest `WeeklySyncRun` row (by `week`), nulls when none. Import `scheduler` inside the function to avoid an import cycle.
- `query_expansion`: `settings.query_expansion`.
- `version`: `"0.3.0"`.

Exact shape (keys and nesting must match):

```json
{"status": "ok", "version": "0.3.0", "database": "ok",
 "embedding": {"mode": "semantic", "profile": "semantic-v6:…", "loaded": true},
 "reranker": {"configured": false, "loaded": false},
 "local_model": {"enabled": false, "reachable": null, "model": null, "model_present": null,
                 "fast_model_present": null, "tasks": [], "checked_at": null, "error": null},
 "intent_model": {"mode": "off", "ready": false},
 "query_expansion": "off",
 "weekly_sync": {"enabled": true, "next_run": "…", "last_week": null, "completed_at": null,
                 "branches_completed": null, "branches_failed": null}}
```

Never put a URL, a key or a token in this response. `local_model.model` is a model name or null.

`warm(settings)`: what `main.warm_embedding_model` does today (embed "warm up" when an embedding model is set; log a warning on failure). Later WPs add the reranker and local model warm-ups here.

### 8. `main.py`

- `add_missing_columns`: add `"email_verified": "BOOLEAN"` to `wanted["users"]`. **Grandfather existing accounts (coordinator decision):** when this function has just added the `email_verified` column to a `users` table that already has rows, run `UPDATE users SET email_verified = TRUE` (use the dialect's boolean literal: `1` on SQLite, `TRUE` on Postgres) in the same transaction. Accounts that exist at the moment of the migration are trusted; the account-takeover fix (WP-B02) then protects every account created afterwards. Without this, the first Google or GitHub sign-in of an existing password account would reset its password and remove its links and keys. Do this only in the "column was just added" branch, never on later starts.
- In `create_app`, first line after resolving settings: `logs.configure(settings)`.
- The lifespan starts `Thread(target=health.warm, args=(settings,), name="devhive-warm", daemon=True)` when `settings.warm_model` (drop the `and settings.embedding_model` condition; `warm` checks it). Delete `warm_embedding_model` from `main.py`.
- `/health` returns `health.report(app.state)`.
- `FastAPI(version="0.3.0")`.

### 9. `.env.example`

Add the new variables under a heading comment, values empty or the default, one comment line each (names only, no real values):

```
# Logging level for the API: DEBUG, INFO, WARNING or ERROR.
DEVHIVE_LOG_LEVEL=INFO
# Optional local model through Ollama (off while DEVHIVE_LOCAL_TASKS is empty). See README "Local models".
# DEVHIVE_OLLAMA_URL=http://127.0.0.1:11434
# DEVHIVE_OLLAMA_MODEL=
# DEVHIVE_OLLAMA_FAST_MODEL=
# DEVHIVE_OLLAMA_CTX=8192
# DEVHIVE_OLLAMA_TIMEOUT=180
# DEVHIVE_OLLAMA_ALLOW_REMOTE=false
# Jobs the local model does first (remote providers still follow): summarize, rewrite, map, answer_low, answer_medium.
# DEVHIVE_LOCAL_TASKS=
# Add likely identifiers from the branch's own symbols to the search: off or symbols.
# DEVHIVE_QUERY_EXPANSION=off
# Small trained classifier that double-checks no-AI answers: off, shadow or on.
# DEVHIVE_INTENT_MODEL=off
# DEVHIVE_INTENT_THRESHOLD=0.8
```

Replace the line `DEVHIVE_RAG_BACKEND=turbovec` with nothing (delete it) and the two commented `supabase` lines that mention `DEVHIVE_RAG_BACKEND=supabase` and `001_vectors.sql` with: `# For Postgres (for example Supabase), set DEVHIVE_DATABASE_URL=postgresql+psycopg://...`.

## Tests (`tests/test_contracts.py`)

Patch `app.config.load_dotenv` with a no-op in every test that calls `Settings.from_env()`, and use `patch.dict(os.environ, {...}, clear=False)` with `DEVHIVE_SECRET` set.

1. `repr(Settings("sqlite://", "s"*40, groq_api_key="gsk_" + "x"*30, gemini_api_key="AIza" + "y"*35, github_client_secret="z"*20, supabase_secret_key="w"*20, github_token="t"*20))` contains none of those values and does not contain `"s"*40`.
2. `from_env` with `DEVHIVE_LOCAL_TASKS=" summarize, Rewrite ,"` gives `("summarize", "rewrite")`; with `"summarise"` raises `RuntimeError`.
3. `from_env` with `DEVHIVE_RAG_BACKEND=turbovec` starts and `rag_backend == "local"`.
4. `from_env` with `DEVHIVE_INTENT_MODEL=maybe` raises; with `DEVHIVE_OLLAMA_CTX=999999` gives 131072.
5. `create_app(Settings(<temp sqlite file url>, SECRET))`, then `GET /health` returns status 200 with exactly the top-level keys of the shape above, `database == "ok"`, `local_model.enabled is False`, and the JSON text contains no `http` substring.
6. `add_missing_columns`: create a temp SQLite file whose `users` table lacks `email_verified` (create it with a raw `CREATE TABLE users (id VARCHAR(36) PRIMARY KEY, email VARCHAR(320), name VARCHAR(100), password_hash TEXT)`), insert one user row first, run `add_missing_columns(engine)`, and assert the column now exists and that the existing row has `email_verified` true (the grandfather rule). Then insert a second user row with `email_verified` NULL, run `add_missing_columns(engine)` again, and assert that row is still NULL (the backfill runs only when the column is first added).
7. `create_app` creates the tables `branch_sync_status`, `question_log`, `workspace_settings` (inspect the engine).

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_contracts.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- The full suite passes; the count is the WP-00 baseline plus the new tests.
- `rg -n "DEVHIVE_DATABASE_URL\", \"sqlite://\"" backend/tests` lists the eight modules.
- `GET /health` matches the shape above.
- `rg -n "rag_backend\"" backend/app/main.py` finds nothing.
- `backend/devhive.db` modification time is unchanged (compare with the WP-00 record).

## Ports and dist dir

None (no server).

## Build log

Append your section to `docs/redesign/04-build-log.md` in the entry format. List every new setting, table and schema, and say "health.py stubs: local_model_status, intent_model_status, reranker_status" so WP-B07, B08 and B09 know where to plug in.
