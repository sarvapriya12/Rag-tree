# WP-B12 Legacy backend sweep

Phase 3, backend lane, first. Depends on: WP-F04, F05, F06, F07, F08, F09 (the UI no longer calls these routes) and WP-B11. Can run in parallel with: F11, F12, D01. Size M.

## Goal

Remove the backend surface nothing calls any more, including the GitHub write routes, without losing a single permission assertion from the tests. Copy any personal Groq key still in the old table into the new one first.

## Why

Register rows 16, 39, 40, 48, 51, 52, 62, 67-69 and V15; principle "DevHive reads GitHub; it does not write to it" (`02-improvement-register.md` section 9). Duplicate people APIs with weaker rules (S-12); a pasted-token route nobody calls (S-19).

## Before you start

Confirm the frontend no longer calls any of the routes below: search `frontend/` for each path (Grep tool). If one is still called, stop that removal, record it, and tell the coordinator.

## Files

May create: `backend/tests/helpers.py`.

May edit: `backend/app/routes/auth.py`, `routes/projects.py`, `routes/memory.py`, `routes/repositories.py`, `backend/app/router.py`, `backend/app/github.py`, `backend/app/schemas.py`, `backend/app/main.py`, `backend/tests/test_flow.py`, `test_people.py`, `test_insights.py`, `test_providers.py`, `test_accounts.py` (porting only).

Must not touch: `models.py` (the `user_llm_credentials` table and `UserLLMCredential` class stay one more release), `permissions.py` (the branch-override engine stays), the frontend.

Backups to `%TEMP%\devhive-wp-B12\backup\…`.

## Removals (in this order)

1. **Test helper first.** `tests/helpers.py`: `give_github_token(app, user_id: str, token: str) -> None` stores `encrypt_github_token(settings.secret, token)` on the user row and a `GitHubProfile(login=token)` (the fakes use the token as the login), through `app.state.session_factory`. Replace every `client.put("/auth/github", …)` in the tests with it (`test_flow.py:126, 393, 408, 614, 617`, `test_insights.py:101`, `test_people.py:92`; `rg -n "/auth/github\"" backend/tests` for the full list). Delete only the tests whose subject is the pasted-token route (`test_flow.py:614-617` area).
2. **Legacy key copy.** In `main.create_app`, after `add_missing_columns`, call `copy_legacy_keys(engine)`: for every `user_llm_credentials` row with no `llm_credentials` row for `(user_id, "groq")`, insert one with the same ciphertext; idempotent; one transaction; log the count at INFO. Then remove the two read fallbacks: `router.resolve_key` (`router.py:42-43`) and `auth.provider_state` (`auth.py:200-201`). Leave the deletes of an old row in `auth.save_key` and `auth.delete_key` as they are (they clean up a row the copy may have left). Test: an old-table key is copied at start and used for a Groq call.
3. **`/auth/llm` aliases** (`auth.py:264-279`): remove; port their tests to `/auth/llm/groq` (`test_flow.py:157-161, 191-194, 199-204, 221, 241`, `test_insights.py:168-179`, `test_providers.py:204, 210`).
4. **`PUT /auth/github`** (`auth.py:282-302`) and `GitHubTokenIn` (schemas).
5. **Legacy people routes** (`projects.py:140-241`: `GET /members`, `GET/POST/DELETE /invitations`, `PUT/DELETE /members`) and `MembershipIn`, `InvitationIn`. Port their callers to `/people` equivalents: setup that makes a member via `PUT /members` becomes `POST /projects/{id}/people` with `{"email": …, "role_id": …}` (an existing account joins at once). Delete the test named for "the old member routes follow the same permission" only after confirming each permission it asserts is asserted by a `/people` test (add the missing ones to `test_people.py`).
6. **`POST /file-chat`** (`memory.py:205-260`): turn the function into a helper `read_file_answer(db, settings, user, repo, project, branch, path, message) -> dict` (same body, no route decorator, no `Depends`), used by `answer_question` (`memory.py:424-431`). Port the eight test call sites (`test_flow.py:177, 188, 208, 243, 450, 455, 482` and the file-chat permission tests) to `POST /chat` with `{"scope": [path], "branch": …}` or a direct helper call, keeping every assertion about who may read what.
7. **`GET /search`** (`memory.py:316-325`): remove the route; keep `rag.search()`. Port `test_flow.py:268, 517-530, 605, 715-726` to `/chat` or direct `search()` calls with the same assertions.
8. **Repository routes** (`repositories.py`): remove `POST /projects/{id}/repositories/new`, `POST /repositories/{id}/branches`, `POST /repositories/{id}/pulls`, `PUT /repositories/{id}/pulls/{number}/merge`, `GET /repositories/{id}/activity`, `GET /repositories/{id}/history` (the list; keep `GET /repositories/{id}/history/{sha}`), `GET /repositories/{id}/contributors`, `GET /repositories/{id}/tree`, `GET /repositories/{id}/audit`, `GET /repositories/{id}/sync-schedule`; drop `can_merge` from `/pulls`; drop `require_writable_repo` if nothing uses it (it guarded the writes; `submit_tcc` no longer calls it after WP-B06). Remove their schemas (`CreateGitHubRepositoryIn`, `BranchCreateIn`, `PullRequestIn`). Delete only the tests of these routes (`test_flow.py:292-313, 335, 403-427` areas; list each deleted test by name in the build log).
9. **`GET /projects/{id}/ai-usage`** (`projects.py:85-94`): remove (the UI uses `/ai`); port its tests (`test_providers.py` usage tests) to `/ai` (`tokens`, `providers[].tokens_today`, `daily_cap`).
10. **GitHub client** (`github.py`): remove `create_repository`, `create_branch`, `create_pull_request`, `merge_pull_request`, `events`, and `history` if nothing calls them (`rg` each name in `backend/app`); remove the matching methods from the test fakes only where a fake would otherwise fail to import (fakes may keep extra methods).

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests
```

Run the full suite after each numbered step; do not continue with a red suite.

## Acceptance criteria

- Full suite passes. The build log lists: tests deleted (name and the route they tested), tests ported (old call → new call), permission assertions moved (file and test name).
- `rg -n "\"/members|/invitations|/file-chat|/search\"|/tree\"|/activity|/contributors|repositories/new|/merge|ai-usage|sync-schedule|can_merge|PUT /auth/github|@router.put\(\"/github\"\)" backend/app` finds nothing.
- `rg -n "UserLLMCredential" backend/app` finds only `models.py`, the copy function in `main.py`, and the two deletes in `routes/auth.py`.
- Starting the app on a database that has an old-table key copies it (test).

## Ports and dist dir

None.

## Build log

Append your section with the three lists above.

## Coordinator addition (from WP-B10)
When the owner switches `remote_answers` from true to false (`PUT /projects/{id}/ai-policy`), also delete that workspace's cached answers (`answer_cache` rows for its repositories), so AI-written text produced under the old setting is not served afterwards. Do it in the same transaction as the policy change and add a test: cache an answer, switch the policy off, ask the same question again, and assert the cache row is gone and the answer is the `workspace_off` extractive text. Turning the policy back on needs no purge.

## Coordinator additions (from WP-F08)
1. A missing-permission refusal reads like "manage_members denied", which is cryptic. Where the backend raises a permission 403 that a person can see in the People page (change role, add or remove a person, set a repository limit), use a plain sentence ("Only the owner or an admin can change who is in this workspace."), keep the permission name out of the text, and keep the existing tests green (adjust only assertions that match the old wording, and list each).
2. `push`, `merge` and `create_branch` still appear as permission names in role lists and the role editor even though DevHive no longer writes to GitHub. Decide the safe minimal change: stop offering them for NEW role edits in the permission catalog the People page reads, but keep them valid in existing roles so no stored role breaks. Add a test that an existing role holding them still loads and saves.
