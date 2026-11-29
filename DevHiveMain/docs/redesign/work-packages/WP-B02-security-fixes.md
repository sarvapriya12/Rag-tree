# WP-B02 Security fixes

Phase 1, backend lane. Depends on: WP-B01 (needs `users.email_verified`). Can run in parallel with: frontend WPs only. Size M.

## Goal

Close the pre-registration account takeover (S-01) and the repository-limit escape (S-02); make the audit log record denials and security events instead of every allowed read (S-08); let `view_audit` holders read the audit log with paging; hide emails from people who cannot manage members (S-15).

## Why

Verified in `02-improvement-register.md` V1 and V2:

- S-01: `routes/auth.py:69-83` registers any email without verification; `:122-131` (Google/Supabase) and `:376-389` (GitHub) find an existing user by email and only add an identity, so an attacker who registered the victim's email first keeps the password and sessions, and invitations are claimed on that account.
- S-02: `routes/people.py:267-283` lets a repository-limited Admin set `all_repositories: true` on themselves (`require_can_change`, `permissions.py:85-96`, blocks only the owner and higher roles); `people.py:82-92, 214` never compares granted repositories with the actor's own limit.
- S-08: `permissions.py:170-177` writes and commits an audit row for every permission check, including allowed reads. Background sync (WP-B03) polls a status endpoint; with this change those reads write nothing.

Note on existing accounts: WP-B01 marks every account that exists when `email_verified` is first added as verified (the owner's decision, to avoid resetting real accounts). Write no extra logic for pre-migration accounts. Add one test to `test_security.py` that a user row with `email_verified=True` and a password is NOT secured (password still works, links and keys kept) by a first Google or GitHub sign-in.

## Files

May create: `backend/tests/test_security.py`.

May edit: `backend/app/routes/auth.py`, `backend/app/routes/people.py`, `backend/app/permissions.py`, `backend/app/routes/projects.py`, and existing tests in `backend/tests/test_accounts.py`, `test_people.py`, `test_supabase_auth.py`, `test_flow.py` only where an assertion encodes the old (insecure) behaviour.

Must not touch: `models.py`, `config.py`, `schemas.py`, `main.py` (WP-B01 owns them), any other backend module, the frontend.

Backup each existing file before its first edit to `%TEMP%\devhive-wp-B02\backup\…`.

## Steps

### 1. S-01 in `routes/auth.py`

Add:

```python
def email_proven(db: Session, user: User) -> bool:
    """Whether this account's email address was ever proven by its owner."""
    if user.email_verified:
        return True
    if user.password_set is False:  # created by a verified GitHub or Google sign-in before email_verified existed
        return True
    return db.execute(select(ExternalIdentity.id).where(ExternalIdentity.user_id == user.id,
                      ExternalIdentity.provider == "supabase")).first() is not None


def secure_unproven_account(db: Session, user: User) -> None:
    """A verified sign-in just proved this email, but the account was made without proof: whoever made it may
    have set the password, signed in, linked an account or saved a key. Remove all of that; keep workspaces."""
    user.password_hash = password_hash(secrets.token_urlsafe(40))
    user.password_set = False
    user.failed_logins = 0
    user.locked_until = None
    user.github_token_ciphertext = None
    db.execute(delete(SessionToken).where(SessionToken.user_id == user.id))
    db.execute(delete(ExternalIdentity).where(ExternalIdentity.user_id == user.id))
    db.execute(delete(GitHubProfile).where(GitHubProfile.user_id == user.id))
    db.execute(delete(LLMCredential).where(LLMCredential.user_id == user.id))
    db.execute(delete(UserLLMCredential).where(UserLLMCredential.user_id == user.id))
    user.email_verified = True
    log(db, None, user.id, "account.secured", user.id, True, "email proven by a verified sign-in")
```

Change the sign-in flows:

- `login_supabase`: in the branch where no identity exists and an existing user is found by email, set `secured = not email_proven(db, user)`; if secured, call `secure_unproven_account(db, user)`; then add the identity as today. A newly created user gets `email_verified=True`. Return `"account_secured": secured` (False on every other path).
- `login_github`: in the branch where the user is found by verified email: compute `secured` the same way and call `secure_unproven_account` before the existing `elif sign_in_methods(db, user)["github"]` check, so that check only fires for proven accounts (an unproven account's old GitHub link was just removed). New users get `email_verified=True`. Return `"account_secured": secured`.
- `link_supabase` (email already checked equal) and `reset_password` (Supabase verified the mailbox): set `user.email_verified = True`.
- Order inside both sign-in flows: secure, add identity, `remember_github` (GitHub path), `accept_invitations`, `create_session`, commit. The session created after securing is the only valid one.

### 2. Security events (S-08) in `routes/auth.py`

Use `permissions.log(db, None, actor_id, action, target, allowed, detail)` (project none) and commit with the request's existing commit. Actions and targets:

| Where | action | target | allowed |
|---|---|---|---|
| `login` success | `auth.login` | `"password"` | True |
| `login` failure for an existing user | `auth.login.failed` | `"password"` | False |
| `login_supabase` / `login_github` success | `auth.login` | `"google"` / `"github"` | True |
| `reset_password` | `auth.password.reset` | user id | True |
| `save_key` / `delete_key` | `auth.key.save` / `auth.key.delete` | provider name | True |
| `connect_github_oauth` | `auth.github.connect` | GitHub login | True |
| `disconnect_github` / `disconnect_google` | `auth.github.disconnect` / `auth.google.disconnect` | user id | True |

Never put an email, password, token or key in `target` or `detail`.

### 3. S-08 in `permissions.py`

`require_permission`: compute `allowed`; only when it is False, `log(...)` and `db.commit()` before raising 403. Allowed checks write nothing. `owner_only` and `require_can_give` already log denials; keep them.

### 4. S-02 in `permissions.py` and `routes/people.py`

Add to `permissions.py`:

```python
def member_scope(db: Session, project_id: str, member: Membership) -> set[str] | None:
    """The repositories a member may see, or None for all of them."""
    if not member.repo_limited:
        return None
    return set(db.execute(select(MemberRepoAccess.repository_id).where(
        MemberRepoAccess.project_id == project_id, MemberRepoAccess.user_id == member.user_id)).scalars())


def require_scope_within(db: Session, project: Project, actor: User, wanted: list[str] | None) -> None:
    """Nobody can give access to more repositories than they can see themselves."""
    mine = repo_limit(db, project, actor)
    if mine is None:
        return
    if wanted is None:
        log(db, project.id, actor.id, "access.grant", "all repositories", False, "actor is limited")
        db.commit()
        raise HTTPException(403, "Your access is limited to specific repositories, so you can only give access to those")
    if set(wanted) - mine:
        log(db, project.id, actor.id, "access.grant", ",".join(sorted(set(wanted) - mine))[:250], False, "outside the actor's repositories")
        db.commit()
        raise HTTPException(403, "You can only give access to repositories you can see")
```

Extend `require_can_change(db, project, actor, target_id)`: after the existing checks, if `repo_limit(db, project, actor)` is not None and the target's `member_scope` is None or not a subset of it, log a denial and raise 403 "This person can see repositories you cannot, so you cannot change their access". (Leaving a workspace yourself does not call this function; `remove_person` handles that path first.)

In `routes/people.py`:

- `add_person`: after `valid_repository_ids`, call `require_scope_within(db, project, user, repository_ids)`.
- `update_person`: if `user_id == user.id` and (`body.all_repositories` or `body.repository_ids is not None`), raise 403 "You cannot change your own repository access". Before `set_repo_access`, call `require_scope_within` with `None` when `all_repositories`, else the validated list.
- `cancel_invite`: call `require_scope_within(db, project, user, ids)` where `ids` is the invitation's `repository_ids_json` decoded (None when null).

In `routes/projects.py` (legacy routes, removed in WP-B12): `invite_member` and `set_member` create unlimited access, so call `require_unrestricted(db, project, user)` at their start (import it from `permissions`).

### 5. Audit view (S-08) in `routes/projects.py`

`GET /projects/{project_id}/audit?limit=100&before=<iso>`:
- Access: owner, or `require_permission(..., Permission.VIEW_AUDIT)`.
- `limit` 1..200 (default 100), `before` optional ISO datetime (rows with `created_at < before`).
- Each row adds `"actor_name"` (user name, or `"Former member"`, or null when `actor_id` is null).
- Response stays a JSON list, newest first.

### 6. S-15 in `routes/people.py`

`person_json` gets the caller: `email` is the person's email when the caller is that person or `can_manage`, else `None`. `pending_json` is only returned to managers already. `list_people` passes `can_manage` and the caller.

## Interfaces

- `POST /auth/supabase`, `POST /auth/github/signin`: response `{"user": {...}, "token": "...", "expires_at": "...", "account_secured": false}`.
- `GET /projects/{id}/audit?limit=&before=`: `[{"id", "action", "target", "allowed", "actor_id", "actor_name", "detail", "created_at"}]`.
- `GET /projects/{id}/people`: `people[].email` may be null.
- Error texts exactly as written above.

## Tests (`tests/test_security.py`)

Reuse the patterns in `tests/test_accounts.py` (`fake_exchange`, a fake `GitHubClient` with `identity()` and `emails()`, patched at `app.routes.auth`) and patch `app.routes.auth.verified_user` for Supabase. Each test builds its own app on a temp SQLite file.

S-01:
1. Register `victim@example.com` with a password (token A). Google sign-in for the same email (patched `verified_user` returning `{"id": "sb-1", "email": "victim@example.com", "email_confirmed_at": "..."}` or whatever `verified_user` returns, read `supabase_auth.py`) → 200, `account_secured` true. Then: password login with the old password → 401; `GET /auth/me` with token A → 401; a second Google sign-in → `account_secured` false.
2. Same through GitHub sign-in with a verified email.
3. The registered account saves a personal Groq key and (via a direct DB write, or the connect flow with a different GitHub id) gets a GitHub identity; after the victim's Google sign-in both are gone (`llm_credentials` empty, no `github` identity).
4. An account created by Google sign-in, then GitHub sign-in by the same verified email → `account_secured` false and the Google session token still works.
5. A pending email invitation for the victim's address: after the securing sign-in, the user is a member.

S-02 (set up: owner, two repositories R1 and R2, an Admin limited to R1; use the fakes from `tests/test_people.py`):
6. The limited Admin `PUT /projects/{id}/people/{own id}` with `{"all_repositories": true}` → 403 and they still see only R1.
7. The limited Admin adds a person with no `repository_ids` → 403.
8. … adds a person with `repository_ids: [R2]` → 403; with `[R1]` → 201.
9. The limited Admin changes an unlimited Member's role → 403.
10. The owner and an unlimited Admin can still do 6-9 (positive cases).
11. Legacy `PUT /projects/{id}/members` by the limited Admin → 403.

S-08 and S-15:
12. A Member reading `GET /repositories/{id}/scope-tree` writes no `audit_events` row; a denied action writes one.
13. A Viewer's `GET /projects/{id}/people` has `email` null for others and their own email for themselves; the owner sees all emails.
14. An Admin (default role has `view_audit`) can read the audit log; a Member gets 403; rows carry `actor_name`.

Existing tests: run the full suite; where an assertion requires a password to keep working after a first verified sign-in to an unproven account (likely in `tests/test_accounts.py` around the `token-existing` grant whose verified email is `member@example.com`), change it to the new rule and add a comment "S-01: the first verified sign-in secures an unproven account". Never delete an assertion about who may do what.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_security.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Acceptance criteria

- All 14 new tests and the full suite pass.
- `rg -n "def require_scope_within|def member_scope|def email_proven|def secure_unproven_account" backend/app` finds each once.
- `require_permission` contains no `log(` call on the allowed path (read it).
- The build log lists every existing test assertion you changed, with the old and new expectation.

## Ports and dist dir

None.

## Build log

Append your section. Under "Notes for other WPs" write: "WP-F09: sign-in responses carry `account_secured`; show the notice from 03 section 4.6. WP-F08: emails may be null; audit rows carry `actor_name`; audit supports `before`."
