# WP-B10 Workspace AI policy (S-03)

Phase 2, backend lane. Depends on: WP-B09 (lane order), WP-B07 (router), WP-B06 (`GET /projects/{id}/ai` already returns `policy`). Can run in parallel with: frontend WPs. Size S.

## Goal

A workspace owner can stop DevHive from sending the workspace's code to outside AI providers, separately for answers and for background summaries. Local models still work under the policy. Default stays "allowed" for every workspace (today's behaviour).

## Why

S-03 (`01-platform` section 3): code from private repositories goes to Groq and Gemini on every question and after every sync, with no workspace choice (`router.py:50`, `repositories.py:523`, `scheduler.py:112`, `config.py:107`). Provider data terms are UNVERIFIED; the owner pre-approved a per-workspace switch with the default on.

## Files

May create: `backend/tests/test_ai_policy.py`.

May edit: `backend/app/router.py`, `backend/app/llm.py` (only `explain`), `backend/app/summaries.py` (only `upgrade`), `backend/app/routes/memory.py` (only `query_hint` and the call to `explain`), `backend/app/routes/projects.py` (add the PUT route and a `policy_for` helper).

Must not touch: `models.py` (`WorkspaceSettings` exists), `schemas.py` (`AiPolicyIn` exists), the frontend.

Backups to `%TEMP%\devhive-wp-B10\backup\…`.

## Steps

1. `router.py`: add `workspace_policy(db, project_id) -> tuple[bool, bool]` returning `(remote_answers, remote_summaries)` from `WorkspaceSettings`, `(True, True)` when there is no row. (It lives in `router.py` so `llm.py`, `summaries.py` and the routes can import it without a cycle.)
   `routes/projects.py`:
   - `GET /projects/{id}/ai` uses `workspace_policy` for its `policy` object.
   - `PUT /projects/{project_id}/ai-policy` body `AiPolicyIn`: `owner_only`; upsert the row (`updated_at`, `updated_by`); audit `ai_policy.update` with detail `answers=<bool>;summaries=<bool>`; commit; return `{"remote_answers", "remote_summaries", "can_change": true}`.
2. `router.py`, `Plan`: `Plan.__init__(self, db, settings, user, usage=None, remote=True)`. When `remote` is False, `routes()` keeps only routes whose provider is local (`not provider.needs_key`), and `configured()` is true only when such a route exists for some task.
3. `llm.explain(..., project_id=None)`: when `project_id` is given, `answers_allowed, _ = workspace_policy(db, project_id)`; build `Plan(db, settings, user, remote=answers_allowed)`. When not configured because of the policy (remote keys exist but are not allowed and no local route answers), return `(None, "workspace_off")` instead of `"not_configured"`.
4. `routes/memory.query_hint`: build its `Plan` with the same `remote` flag; with no route the hint is `""` (today's behaviour).
5. `summaries.upgrade`: `_, summaries_allowed = workspace_policy(db, repo.project_id)`; `Plan(..., remote=summaries_allowed)`; with no route it returns early as today.
6. The extractive answer is still returned when the status is `workspace_off` (the existing fallback path in `answer_question` handles any non-ok status; check it).

## Interfaces

- `PUT /projects/{id}/ai-policy` `{"remote_answers": false, "remote_summaries": true}` → `{"remote_answers": false, "remote_summaries": true, "can_change": true}`; a member → 403.
- `llm_status` value `"workspace_off"` in chat results.

## Tests (`tests/test_ai_policy.py`)

Patch `app.providers.httpx.post` and record calls.

1. Default: a chat with a Groq key calls Groq (one request).
2. Owner sets `remote_answers=false`: the same new question makes no provider request, `llm_status == "workspace_off"`, the answer is the extractive one; `GET /projects/{id}/ai` shows the policy.
3. With `remote_answers=false` and a ready local model (patch `local_models.is_ready` to True, `local_tasks=("answer_medium",)`): the answer comes from `ollama` (the request URL ends with `/api/chat`).
4. `remote_summaries=false`: `summaries.upgrade` makes no remote request (call it directly on a synced fake branch).
5. A member's PUT → 403; the audit row `ai_policy.update` exists after the owner's PUT.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_ai_policy.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- New tests and the full suite pass; no behaviour change without a policy row.

## Ports and dist dir

None.

## Build log

Append your section. Note for WP-F04: "the Workspace drawer section shows the two switches for the owner and calls `PUT /ai-policy`; WP-F05: show `workspace_off` as 'This workspace sends no code to outside AI, so this is a summary of the code found.'"
