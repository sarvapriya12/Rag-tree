# WP-B06 Page data: overview, AI, history feed, notes, freshness, rename, unlink

Phase 1, backend lane, last of the phase. Depends on: WP-B05. Can run in parallel with: frontend WPs only. Size M.

## Goal

Give the new pages the data they need in few calls: one Overview call, one AI-and-models call, one History feed built from stored commits, one notes list, a "new commits on GitHub" check; let owners rename a workspace and unlink a repository; make notes one concept with one permission (`write_tcc`), usable by Members on `main`.

## Why

- Overview today makes a call per repository and per checklist step (`frontend/components/project/ProjectHome.tsx:38-45`); cards show no state (F19); "asked a question" comes from `localStorage` (F35).
- History is three live GitHub views with no fallback (`routes/repositories.py:286-394`, R-9); stored commits already hold what is needed.
- Commit notes need `PUSH`, which the default Member role is denied on `main` (`permissions.py:39-40`, `routes/memory.py:271`); file notes need only read rights (`memory.py:155-169`, S-07, V14).
- A workspace cannot be renamed and a repository cannot be unlinked (F21).

## Files

May create: `backend/app/routes/history.py`, `backend/tests/test_pages_data.py`.

May edit: `backend/app/routes/projects.py`, `backend/app/routes/repositories.py`, `backend/app/routes/memory.py` (only `add_file_note`, `edit_file_note`, `submit_tcc`), `backend/app/main.py` (include the new router), existing tests that assert the old note permissions (record each).

Must not touch: `models.py`, `schemas.py` (WP-B01 added `ProjectRenameIn`, optional `TCCIn` fields), `health.py`, other modules, the frontend.

Backups to `%TEMP%\devhive-wp-B06\backup\…`.

## Steps

### 1. Notes permission (S-07) in `routes/memory.py`

- `add_file_note` and `edit_file_note`: after `file_scope`, `require_permission(db, project, user, Permission.WRITE_TCC, branch, repo_id)`. Keep the author-or-owner rule for edits.
- `submit_tcc`: remove `require_writable_repo(...)` and the `PUSH` check; keep `WRITE_TCC` on the branch, the 404 for an unimported commit and the 409 immutability. The stored chunk body skips empty parts: `"Note: {thought}"` plus `"\nChange summary: …"` and `"\nComment: …"` only when non-empty.
- In `routes/repositories.py` `get_repository` and `branch_access`, remove `Permission.WRITE_TCC` from `write_actions` (notes are DevHive data, allowed on repositories linked by address too).

### 2. `routes/history.py` (new)

```python
"""What happened on a branch, from the commits DevHive already imported: a feed with filters, notes, and a cheap
check for newer commits on GitHub. Only commit detail (in repositories.py) needs GitHub."""
router = APIRouter(tags=["History"])
```

`GET /repositories/{repo_id}/feed?branch=&author=&path=&notes_only=false&limit=50&offset=0`
- `repository_for`, valid branch, `VIEW_REPOSITORY` and `VIEW_MEMORY`; `limit` 1..100, `offset` ≥ 0; `path` validated with `scope.valid_path` when given.
- Query `CommitRecord` for the branch, `.options(defer(CommitRecord.diff_summary))`, ordered by `committed_at` descending then `sha`, limit 2000; parse `files_json`; display names through `memory.author_names` (import it).
- Filters in Python: `author` equals the display name; `path` matches a file name equal to it or starting with `path.rstrip("/") + "/"`; `notes_only` keeps commits that have a `TCCRecord`.
- `authors` is computed over all loaded commits (not the filtered page): person, commits, `first_at`, `last_at`, sorted by commits descending.
- Response:

```json
{"branch": "main", "total": 248, "offset": 0, "limit": 50, "has_more": true, "imported_at": "…",
 "commits": [{"sha": "…", "short": "a1b2c3d4e", "author": "Alice (@alice)", "committed_at": "2026-11-20T10:00:00Z",
              "title": "Fix memory visibility", "message": "…full message…",
              "files": [{"name": "access.py", "status": "modified", "additions": 5, "deletions": 1}],
              "files_total": 1, "note": {"id": "…", "body": "…", "author": "Olive", "created_at": "…"},
              "url": "https://github.com/team/alpha/commit/…"}],
 "authors": [{"person": "Alice (@alice)", "commits": 12, "first_at": "…", "last_at": "…"}]}
```

`short` is the first 9 characters; `title` the first line of the message (max 200); `files` at most 20; `note` null when none, its `body` joins thought, change summary and comment that are non-empty with blank lines; `imported_at` is `sync_jobs.iso` of the newest `CommitRecord.created_at` (null when none); `total` counts after filters.

`GET /repositories/{repo_id}/notes?branch=`
- Same checks. File notes (`FileReviewNote` on the branch) and commit notes (`TCCRecord` joined to `CommitRecord` on the branch), newest first.
- `can_write`: `bool(effective_bits(db, project, user, branch) & Permission.WRITE_TCC)`.
- Response:

```json
{"branch": "main", "can_write": true,
 "notes": [{"id": "…", "kind": "file", "path": "app/access.py", "sha": null, "commit_title": null, "body": "…",
            "author": "Olive", "author_id": "…", "created_at": "…", "updated_at": "…", "can_edit": true},
           {"id": "…", "kind": "commit", "path": null, "sha": "…", "commit_title": "Fix memory visibility", "body": "…",
            "author": "Bob", "author_id": "…", "created_at": "…", "updated_at": null, "can_edit": false}]}
```

`can_edit`: file notes as in `file_review_data` (author or owner); commit notes are permanent, always false. Load authors in one query (`select(User.id, User.name).where(User.id.in_(...))`), not one per note.

`GET /repositories/{repo_id}/freshness?branch=`
- Same checks plus `VIEW_REPOSITORY` only. `indexed_head` = `BranchSnapshot.head_sha` (null if none). `github_head` = the first sha from `client_for_repository(...).commits(owner, name, branch, 1)`; any `HTTPException` or network error gives null. `behind` = both present and different, else null.
- Response `{"branch": "main", "github_head": "…", "indexed_head": "…", "behind": true}`.

### 3. `routes/projects.py`

`GET /projects/{project_id}/overview` (VIEW_PROJECT):

```json
{"project": {"id": "…", "name": "Payments", "owner_id": "…", "is_owner": true, "created_at": "…", "permissions": ["…"]},
 "repositories": [{"…": "repo_json(repo, read_only)", "status": {"…": "sync_jobs.status_json for the default branch, without the weekly key"}}],
 "checklist": {"github_connected": true, "has_repository": true, "synced_any": true, "asked_any": false, "has_teammate": false},
 "weekly_sync": {"enabled": true, "day": "Sunday", "local_time": "02:00", "time_zone": "Asia/Kolkata", "next_run": "…"}}
```

- Repositories: the caller's visible ones (same filter as `list_repositories`, `repositories.py:103-109`); import `repo_json` and `is_read_only`.
- `synced_any`: any visible repository has a `BranchSnapshot`. `asked_any`: a `QuestionLog` row exists with this `project_id` and `user_id == caller`. `has_teammate`: at least one `Membership` in the project. `github_connected`: `bool(user.github_token_ciphertext)`.

`GET /projects/{project_id}/ai` (VIEW_PROJECT), exact shape:

```json
{"day": "2026-11-22", "tokens": 12034, "daily_cap": null,
 "providers": [
   {"provider": "groq", "label": "Groq", "model": "openai/gpt-oss-120b", "shared": true, "personal": false,
    "tokens_today": 9000, "calls_today": 4, "free": false},
   {"provider": "gemini", "label": "Gemini", "model": "gemini-2.5-flash", "shared": false, "personal": true,
    "tokens_today": 3034, "calls_today": 1, "free": false},
   {"provider": "ollama", "label": "Local model (Ollama)", "model": null, "shared": false, "personal": false,
    "tokens_today": 0, "calls_today": 0, "free": true, "local": {"enabled": false, "reachable": null, "model": null, "model_present": null,
                           "fast_model_present": null, "tasks": [], "checked_at": null, "error": null}}],
 "policy": {"remote_answers": true, "remote_summaries": true, "can_change": true},
 "extras": {"embedding_mode": "semantic", "reranker": {"…": "health.reranker_status"},
            "intent_model": {"…": "health.intent_model_status"}, "query_expansion": "off"}}
```

- Remote rows: for `name in providers.PROVIDERS` use `routes.auth.provider_state(db, settings, user, name)` for `label`, `model`, `shared`, and `personal` = its `configured`; usage from `usage.used_today`.
- The ollama row: `model` = `settings.ollama_model or None`; `local` = `health.local_model_status(settings)` (all its keys). WP-B07 makes it real; today it is the stub.
- `tokens` = sum of `tokens_today` over rows whose `free` is false. `daily_cap` = `settings.workspace_daily_tokens or None`.
- `policy` from the `WorkspaceSettings` row (defaults true when absent); `can_change` = caller is the owner. (WP-B10 adds `PUT /projects/{id}/ai-policy` and the enforcement.)

`PATCH /projects/{project_id}` body `ProjectRenameIn` (owner only, `owner_only`): set `name = body.name.strip()`, audit `project.rename`, return `project_json` plus `permissions` (same as `get_project`).

### 4. `routes/repositories.py`, unlink

`DELETE /repositories/{repo_id}` → 204.
- `repository_for`; allowed for the owner, or for a caller with `CREATE_REPOSITORY` who is not repository-limited (`require_permission` then `require_unrestricted`).
- 409 "A sync of this repository is running. Try again when it finishes." when `sync_jobs.running_branches(repo_id)` is not empty.
- `db.execute(delete(Repository).where(Repository.id == repo_id))` (the database cascades every child table; SQLite has `foreign_keys=ON`, `database.py:19-24`); audit `repository.unlink` with `project_id` and target `owner/name` (no `repository_id`, the row is gone); commit; then `rag.invalidate_turbovec(repo_id)` (renamed `invalidate_index` later by WP-B11; call whichever exists).

### 5. `main.py`

Import and include `history.router`.

## Tests (`tests/test_pages_data.py`)

Set up with `tests/test_flow.py`'s `FakeGitHub` (two commits are enough; extend the fake in your test module, do not edit `test_flow.py`'s class).

1. Overview: owner sees repositories with `status.state` (`never` before sync, `done` after) and the checklist flags; after one chat `asked_any` becomes true; a repository-limited member sees only their repositories.
2. AI: shape has three providers; `free` true only for `ollama`; `policy.can_change` true for the owner, false for a member; `tokens` excludes the ollama row.
3. Feed: newest first; `author` filter; `path` filter by folder prefix; `notes_only`; `limit` and `offset` with `has_more`; `authors` covers the whole branch.
4. Notes: a Member writes a commit note on `main` with only `thought` (201) and a file note (201); both appear in `/notes`; a Viewer gets 403 on both writes; a second commit note for the same commit → 409.
5. Freshness: fake head equal to the snapshot → `behind` false; different → true; fake raising `HTTPException(502)` → all nulls and status 200.
6. Rename: owner 200 and the new name in `GET /projects/{id}`; member 403.
7. Unlink: owner 204, the repository and its `commit_records` and `file_chunks` rows are gone; a member without `create_repository` → 403; during a held sync slot (`sync_jobs._RUNNING.add((repo_id, "main"))` in the test, removed after) → 409.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_pages_data.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- New tests and the full suite pass.
- `rg -n "Permission.PUSH" backend/app/routes/memory.py` finds nothing.
- `rg -n "@router\.(get|patch|delete)\(\"/(projects/\{project_id\}/(overview|ai)|repositories/\{repo_id\}/(feed|notes|freshness))" backend/app/routes` finds five routes, plus `PATCH /projects/{project_id}` and `DELETE /repositories/{repo_id}`.

## Ports and dist dir

None.

## Build log

Append your section. Under "Notes for other WPs": "WP-F04 uses `/overview`, `/ai`, `PATCH /projects/{id}`, `DELETE /repositories/{id}`. WP-F06 uses `/feed?limit=1` authors for the hand-over. WP-F07 uses `/feed`, `/notes`, `/tcc` with only `thought`. WP-F03 uses `/freshness`."
