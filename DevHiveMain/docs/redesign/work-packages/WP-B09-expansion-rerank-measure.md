# WP-B09 Symbol-table query expansion, reranker warm-up, measurement scripts

Phase 2, backend lane. Depends on: WP-B08. Can run in parallel with: frontend WPs. Size M.

## Goal

Add a deterministic, model-free query expansion from the branch's own symbols and file names (off by default); warm the optional cross-encoder at start and report whether it is loaded; extend the evaluation script to compare search arms (expansion, remote hint, local hint, reranker) and add a script that compares local and remote summaries for a blind rating. The owner runs the real measurements (network and real repositories); you test the scripts on throwaway data.

## Why

Register LM2 and LM3 (section 7.2): the symbol table is the baseline any local rewrite model must beat; the reranker is wired (`rerank.py`, `retrieval.py:505-506`) but loads lazily inside the first Medium question (`01-backend` F23) and has never been measured. Nothing is switched on by default until numbers say so.

## Files

May create: `backend/app/expand.py`, `backend/scripts/measure_local.py`, `backend/tests/test_expand.py`.

May edit: `backend/app/rerank.py` (a `loaded()` helper only), `backend/app/routes/memory.py` (wire expansion into `answer_question`, trace fields), `backend/app/health.py` (body of `reranker_status`, reranker warm-up in `warm`), `backend/scripts/eval_repo.py`.

Must not touch: `rag.py`, `retrieval.py`, `query.py`, `config.py` (`query_expansion` and `rerank_model` exist), the frontend.

Backups to `%TEMP%\devhive-wp-B09\backup\…`.

## Steps

### 1. `app/expand.py`

```python
"""Likely identifiers for a question, found in the branch's own symbols and file names. No model, no network.
"Where is the week claimed?" also searches for claim_week. Off unless DEVHIVE_QUERY_EXPANSION=symbols."""

MAX_NAMES = 6

def parts(name: str) -> set[str]: ...     # split snake_case, camelCase, dots and slashes; lower-case; drop parts under 3 chars
def expand(db, repo_id: str, branch: str, question: str, limit: int = MAX_NAMES) -> list[str]:
```

- Question words: lower-case tokens of 3+ letters, minus `rag.STOPWORDS` and `query.FILLER`, stemmed with `rag._stem`.
- Candidates: `Symbol.name` for the branch (one query, `select(Symbol.name).where(...).distinct()`), plus file stems from `FileMeta.path` (the name without extension).
- Score a candidate by how many question stems equal the stem of one of its parts, plus 0.5 for a part that starts with a question stem of 5+ letters; keep scores ≥ 1; sort by score, then shorter name, then name; return the top `limit` names, never a name that already appears in the question.
- Bounded: if the branch has more than 20,000 symbols, use only symbols in files whose path contains a question stem.

### 2. Wire into `routes/memory.py`

In `answer_question`, after `search_text = understood.search_text`:

```python
expansion = []
if settings.query_expansion == "symbols" and not understood.vague:
    expansion = expand(db, repo_id, branch, body.message)
    if expansion:
        search_text = f"{search_text} {' '.join(expansion)}"
```

(before the High/Very-high remote hint, which stays as it is). Pass `expansion=expansion`, `hint_used=<True when the remote hint added text>`, `rerank_attempted=bool(settings.rerank_model) and body.depth != "low"` to `build_trace`.

### 3. Reranker

- `rerank.loaded(settings) -> bool`: true when `settings.rerank_model` is set, not in `_FAILED`, and `_load.cache_info().currsize > 0` (never triggers a load).
- `health.reranker_status(settings)` → `{"configured": bool(settings.rerank_model), "loaded": rerank.loaded(settings)}`.
- `health.warm(settings)`: when `settings.rerank_model` is set, call `rerank.get_model(settings)` (after the embedding warm-up; failures are already logged by `get_model`).
- Do not change the default (`DEVHIVE_RERANK_MODEL` stays empty).

### 4. `scripts/eval_repo.py` comparisons

Add `--compare` with values `none` (default, today's behaviour), `hint`, `rerank`:
- `hint`: run the retrieval-only questions once per arm, each arm on a fresh `create_app` over the same database: `off` (`DEVHIVE_QUERY_EXPANSION=off`, no hint), `symbols` (`=symbols`), `remote` (High depth with the remote hint; only when a key is present, else the arm is skipped with a note), `local` (`DEVHIVE_LOCAL_TASKS=rewrite`; only when `DEVHIVE_OLLAMA_MODEL` is set and the health check says ready, else skipped).
- `rerank`: arms `off` and `on` (`--rerank-model NAME` required; the script sets `DEVHIVE_RERANK_MODEL` for the `on` arm).
- For each arm print recall@3, MRR, average folders per pointed question, and p50/p95 of the chat request time; then a per-question table of the expected file's rank per arm, marking questions where an arm is worse than `off`.
- Never write to a database other than `--db` (it already defaults to the temp folder).

### 5. `scripts/measure_local.py summaries`

`measure_local.py summaries --db <sqlite path> --repo-id <id> --branch <name> --files 30 --out <folder>`:
- Requires `--db` explicitly (no default: it must be a copy the owner chooses).
- Picks the top `--files` files by `FileMeta.importance`, builds the same prompt `summaries.upgrade` uses for a batch (import its constants and `_snippets`), and asks two plans: local (Ollama first, `DEVHIVE_LOCAL_TASKS=summarize` must be set and ready) and remote (Gemini then Groq). It does not write summaries to the database.
- Reports: parse success rate per side (`summaries._parse_lines`), hallucination proxy per side (identifiers in the sentence, by the regex `[A-Za-z_][A-Za-z0-9_]{3,}`, that do not occur in the snippet), and writes `<out>/summaries-blind.md` (each file with sentences A and B in a random order) and `<out>/summaries-key.json` (which side is which), seeded.
- Prints the switch-on rule: "enable summarize locally when parse success ≥ 90% and the blind rating is within one point of remote".

## Tests (`tests/test_expand.py`)

1. `parts("WeeklySyncRun")` = `{"weekly", "sync", "run"}`; `parts("claim_week")` = `{"claim", "week"}`.
2. On a synced fake branch whose symbols include `claim_week`, `next_run`, `due_week`: `expand(…, "when is the week claimed?")` contains `claim_week`; a question with no matching words returns `[]`; a name already in the question is not returned.
3. `DEVHIVE_QUERY_EXPANSION=symbols` (Settings field) adds the names to the search (the trace `expansion` lists them); `off` leaves the trace `expansion == []`.
4. `rerank.loaded` is false with no model and does not import `sentence_transformers` (patch `rerank._load` and assert not called).
5. `eval_repo.py --help` lists `--compare` (run with the venv Python via `subprocess`).
6. `measure_local.py summaries` without `--db` exits with an error message.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_expand.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

Do not run `eval_repo.py` against GitHub (it needs the network and spends the anonymous rate limit); the owner runs it (`03` section 5.6).

## Acceptance criteria

- New tests and the full suite pass; with no new variable set, search text and answers are unchanged (existing retrieval tests prove it).
- `/health.reranker` reports `{"configured": false, "loaded": false}` by default.
- `expand.py` imports nothing outside the standard library, SQLAlchemy and `app` modules.

## Ports and dist dir

None.

## Build log

Append your section. Under "UNVERIFIED": "No measurement was run on a real repository; the owner runs `eval_repo.py --compare hint|rerank` and `measure_local.py summaries`."
