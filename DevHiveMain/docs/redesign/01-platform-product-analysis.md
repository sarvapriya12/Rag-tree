# DevHive platform and product analysis

Date: 2026-11-22. Scope: backend `app/` (auth, people, projects, repositories, permissions, models, github, supabase_auth, security, deps, schemas, scheduler, syncing, config, main), backend tests, the Next.js server routes and session code, the Prisma schema, and four docs. Read-only: no code was changed, the test suite was **not** run (see section 4), and no `.env` or database file was opened.

How to read the evidence: `path:line` points at code I read. "Verified by reading" means I followed the code but did not execute the case. Frequencies of use are my expectation for a small team product, not measured.

## Summary

1. DevHive is a workspace-based, multi-user app: three sign-in methods, roles, per-repository limits, a sync pipeline, and Ask / Guide / History per repository. The core is solid and well tested (about 228 tests). Outsiders get 404 on every project and repository route I checked.
2. Two access-control gaps matter most. A repository-limited Admin can lift their own limit, or add people with all-repository access (S-02). An unverified email/password account can be pre-registered by an attacker and later inherits the victim's Google or GitHub sign-in and invitations (S-01).
3. Source code from private repositories is sent to Groq and Gemini on every question and, in the background, on every sync, with a shared workspace key and no per-workspace opt-in (S-03).
4. There is no rate limit on sign-in, registration, sync or search. Any member, including a Viewer, can trigger a sync (a 60 MB download plus embedding inside one request) as often as they like (S-05).
5. The platform has no lifecycle: no way to rename or delete a workspace, unlink a repository, delete a role, delete an account, list or revoke sessions, or change a password while signed in without Supabase.
6. Schema changes rely on `create_all` plus a hard-coded `add_missing_columns` (`main.py:14-31`). That is fine for adding nullable columns and nothing else. Postgres is untested.
7. Background work is one polling thread plus unbounded summary threads and a 2-worker chat pool, all in one process. Failed weekly syncs are counted but never shown to anyone.
8. A good part of the backend surface is dead or duplicated: legacy `/members` and `/invitations` routes, Groq-only `/auth/llm` aliases, a personal-token `PUT /auth/github`, `/search`, `/tree`, `/file-chat`, repo-level `/audit`, and the old `user_llm_credentials` table.
9. The audit log is noisy (every permission check, including allowed reads, writes a row) yet omits sign-ins, key changes and GitHub connections.
10. Docs are stale in many places: the three biggest are wrong default roles, "only the owner manages people" (false), and deleted frontend components.

## 1. Feature inventory

Status: **complete** works end to end and is tested; **partial** works but has a clear hole; **unused** the backend has it and the UI does not call it.
Cost/value: **K** keep, **S** simplify, **R** remove candidate. "Expensive" means it adds code, tests or runtime cost out of proportion to value.

| Feature | Evidence | Who uses it | Expected use | Status | Cost/value |
|---|---|---|---|---|---|
| Email + password accounts (register, login, lockout) | `auth.py:69-106`, `security.py:16-30` | Anyone | Once per person, then daily sessions | Partial: no email verification, no rate limit by IP (S-01, S-06) | K, fix |
| Password set/reset by email link (Supabase recovery) | `auth.py:141-165`, `AccountSettings.tsx:136` | Forgetful users; GitHub-only users who want a password | Rare | Complete, but it is the only way to set or change a password, so it needs Supabase configured | K |
| GitHub sign-in (direct OAuth, PKCE) | `auth.py:356-396`, `authorize/route.ts`, `callback/route.ts` | Most users | Daily | Complete | K |
| Google sign-in, invite links (Supabase) | `auth.py:109-138`, `supabase_auth.py`, `auth/callback/page.tsx` | Users without GitHub; people invited by email | Occasional | Complete, optional | K |
| Account page: connect/disconnect GitHub and Google, last-method guard, revoke grant | `auth.py:426-482` | Everyone once | Rare | Complete | K |
| GitHub repository access token (OAuth scope `repo`) | `authorize/route.ts:8`, `auth.py:399-423` | Anyone adding or writing to repos | Once, then silent use | Complete, but scope is the broadest GitHub offers (S-04) | K |
| Personal GitHub token paste (`PUT /auth/github`) | `auth.py:282-302` | Nobody (UI has no call; only tests use it, `test_flow.py:126`) | None | Unused | **R** |
| Workspaces (projects): create, list, get | `projects.py:48-82` | Everyone | Few per person | Partial: no rename, delete, transfer owner | K, complete |
| Roles: 3 defaults, custom roles, owner-only editor | `permissions.py:31-36`, `projects.py:104-137`, `SettingsPage.tsx` | Owner | Rare; set once | Partial: no delete role | S |
| Branch overrides (protected-branch patterns, 4 bits) | `projects.py:253-280`, `permissions.py:146-167` | Owner | Rare | Complete, but see section 5: DevHive cannot stop a push to GitHub, so it only gates DevHive's own create-branch/PR/merge | **S/R**, expensive |
| People: add by GitHub login or email, lookup, suggestions, pending list, cancel, leave, remove | `people.py` (315 lines) | Owner and Admins | Weekly | Complete | K |
| Per-repository limits for a person | `permissions.py:99-136`, `people.py:267-283` | Owner/Admin giving contractors one repo | Occasional | Partial: has a bypass (S-02) | K, fix |
| Pending invites: by GitHub id and by email | `models.py:138-162`, `auth.py:35-60` | Same | Occasional | Partial: email invites are claimed only by Google/GitHub sign-in, never by password sign-in (`auth.py:49-54` is not called from `register` or `login`) | K, fix |
| Legacy member/invitation routes (`/members`, `/invitations`) | `projects.py:140-241` | Tests only | None | Unused, differently behaved (S-12) | **R** |
| Link repository: own (push access), by URL (view only), create on GitHub | `repositories.py:112-163` | Owner, Admins | Once per repo | Complete; no unlink or delete | K, add remove |
| Branch list, tree, file preview, scope tree, commits list | `repositories.py:189-202, 418-507` | Everyone in the repo | Daily | Complete; fall back to last synced snapshot when GitHub is down (`:196-200, :429-434, :457-464`) | K |
| `/repositories/{id}/tree` explorer endpoint | `repositories.py:437-471` | Nobody (no frontend call) | None | Unused | R |
| Manual sync ("Sync memory") | `repositories.py:510-524`, `syncing.py` | Any member (see S-05) | Daily to weekly | Complete; synchronous in the request, no in-flight lock | K, fix |
| Weekly sync (Sunday 02:00 IST) | `scheduler.py` | Automatic | Weekly | Partial: IST hard-coded, skipped if the backend is down all Sunday, failures invisible (section 4) | K, fix |
| Sync schedule display | `repositories.py:527-546` | Everyone | Per repo open | Complete; `"time_zone": "Asia/Kolkata"` is a literal (`:540`) | S |
| Ask (chat, depths, scope, cache, no-AI answers, citations) | `memory.py:386-562` | Everyone | Many per day | Complete (analysed in the AI report) | K |
| Ask as background job for Very high | `chat_jobs.py` | Power users | Rare | Complete; in-memory, lost on restart, 2 workers shared by all users (section 4) | K |
| Guide (overview, reading order, folder summaries) | `memory.py:289-313` | New joiners | Once per repo per person | Complete | K |
| History tab: commits, contributors, GitHub history and commit detail | `repositories.py:345-415`, `HistoryView.tsx`, `GitHubActivity.tsx` | Everyone | Weekly | Complete; no fallback when GitHub is down | K |
| Activity (GitHub events feed) | `repositories.py:286-342` | Everyone | Weekly | Complete; GitHub Events API is delayed and short-lived | S |
| Create branch, open PR, merge PR inside DevHive | `repositories.py:205-283`, `HistoryView.tsx:18-55` | Members, Admins | Rare (people use GitHub for this) | Complete | **S/R**, expensive: forces `repo` write scope and branch-rule logic |
| File notes ("thoughts") and file review panel | `memory.py:101-188`, `FilePane.tsx` | Members | Rare | Complete; no delete, Viewer can write (S-07) | S |
| TCC records (Thought, Change summary, Comment on a commit) | `memory.py:263-286`, `HistoryView.tsx:107` | Members with `push` + `write_tcc` | Very rare | Partial: needs `push` on the branch, but the default Member role is denied `push` on `main` and `development` (`permissions.py:39-40`), so it cannot be used there | **R/merge** into notes |
| Explorer file question (`/file-chat`) | `memory.py:205-260` | Only called internally by Ask for one-file questions (`memory.py:426`); no UI call | None directly | Unused as an endpoint | R as route, keep function |
| `/repositories/{id}/search` | `memory.py:316-325` | Tests only | None | Unused (Ask calls `search()` in code) | R |
| Personal AI keys (Groq, Gemini), shared workspace key | `auth.py:198-279`, `router.py:39-51`, `AiSettings.tsx` | Anyone without a shared key | Once | Complete; legacy Groq-only aliases and table remain (`auth.py:264-279`, `models.py:31-36`) | K, drop legacy |
| AI usage (per workspace per day) and optional daily token cap | `usage.py`, `projects.py:85-94`, `SettingsPage.tsx:160-180` | Owner | Occasional | Complete; cap default off (`config.py:41`) | K |
| Audit log (workspace, owner only; repo-level for `view_audit`) | `projects.py:283-290`, `repositories.py:549-557` | Owner | Rare | Partial: noisy, 200-row window, owner-only in UI, repo endpoint unused, sign-ins not recorded (S-08) | S |
| Onboarding checklist | `ProjectHome.tsx:49-58` | New workspace owners | Once | Complete (five steps) | K |
| Permissions catalog `GET /permissions` | `projects.py:43-45` | Settings page | Rare | Complete; unauthenticated but static | K |

Features I looked for and found **absent**: rename or delete workspace, unlink repository, delete role or branch rule, delete note, delete account, session list, transfer ownership, notifications, webhooks, data export, saved chat history, answer feedback.

## 2. Data model

### Tables (33) and how they relate

```
IDENTITY
users 1──* session_tokens            (token_hash, expires_at; never purged)
users 1──* external_identities       (provider: github | supabase, subject; unique)
users 1──0..1 github_profiles        (login)
users 1──* llm_credentials           (user, provider; Fernet ciphertext)
users 1──0..1 user_llm_credentials   (legacy Groq-only; still read)
users 1──* password_reset_uses       (one-time proof hashes)
users.github_token_ciphertext        (OAuth token, on the users row)

WORKSPACE
projects(owner_id -> users) 1──* roles(permission bits)
projects 1──* memberships(project, user, role, repo_limited)   PK (project, user)
memberships ──* member_repo_access(project, user, repository)  only read when repo_limited
projects 1──* invitations(email, role, repository_ids_json)     by email
projects 1──* github_invites(github_id, role, repository_ids_json)
projects 1──* branch_overrides(role, pattern, allow_bits, deny_bits)
projects 1──* llm_usage(day, provider)  PK (project, day, provider)
audit_events(project?, repository?, actor?)  unbounded

REPOSITORIES
projects 1──* repositories(owner/name unique per project, created_by -> users)
repositories 1──0..1 read_only_repositories(public)

PER (repository, branch)   -- "branch" is a plain string, there is no branches table
commit_records 1──0..1 tcc_records
commit_records 1──* memory_chunks(kind commit|tcc, embedding_json)
file_chunks(path, segment, lines, symbol, body, embedding_json, context, boilerplate)
symbols, file_meta, folder_summaries, repo_guides, file_dependencies
branch_snapshots, branch_graph_states, branch_embedding_states(profile)
file_review_notes(author -> users)
answer_cache(key, payload JSON)

OPERATIONS
weekly_sync_runs(week, lease_owner, lease_until, completed_at, branches_completed, branches_failed)
```

Frontend, separate store: Prisma `BrowserSession(id = sha256 of cookie, backendUserId, encryptedToken, expiresAt)` in SQLite `ui.db` (`schema.prisma:11-20`). It exists only to hold the encrypted backend token. It duplicates `session_tokens`.

Observations (verified by reading):
- Embeddings are JSON text in `file_chunks` and `memory_chunks` (`models.py:231,248`). Every question loads them into Python. This is the scale ceiling the brief mentions.
- Deletion is half designed. Child tables cascade from `repositories` and `projects`, but no route deletes either, so data is never freed. `users` cannot be deleted at all: `projects.owner_id`, `repositories.created_by`, `audit_events.actor_id`, `tcc_records.user_id`, `file_review_notes.author_id`, `invitations.invited_by` have no `ondelete`.
- Index gaps: `memberships.user_id` is not indexed although `list_projects` joins on it (`projects.py:71-73`); `audit_events` sorts by `created_at` with only a `project_id` index (`projects.py:286-287`).
- Repository access to GitHub rides on `repositories.created_by` (`repositories.py:49-53`). If that person disconnects GitHub or loses access, reads for everyone in the workspace fall back to the owner or caller, else fail with 503.

### Migrations today and the risk

- `Base.metadata.create_all(engine)` then `add_missing_columns(engine)` on every start (`main.py:48-49`). `add_missing_columns` knows four tables and ten nullable columns, hard-coded in a dict (`main.py:16-20`), and runs `ALTER TABLE ... ADD COLUMN` when a column is missing.
- The same code runs at import time: `app = create_app()` at `main.py:87` opens whatever `DEVHIVE_DATABASE_URL` or `./devhive.db` resolves to. Tests import it (`test_flow.py:15`), so a test run touches the default database file. This is why I did not run the suite.
- What it cannot do: change a type, drop or rename a column, add an index or constraint to an existing table, backfill data, or order steps. There is no version table, so nobody can tell which schema a database has.
- Failure modes: two workers starting together can both try the same `ALTER` and one crashes; a failed `ALTER` aborts startup (it runs inside `engine.begin()`); the Postgres branch (`schema = "devhive"`, `main.py:22`) has no test.
- Risk is moderate today because every change so far was "add nullable column" (`repo_limited`, `password_set`, `repository_ids_json`, chunk context). It becomes high the first time a column must change type or a unique rule is added.
- Derived data is handled separately and well: the index version `semantic-v6` (`rag.py:42-43`) forces a re-sync when chunking or the model changes.
- Recommended minimum: an Alembic baseline stamped on the current schema, or a `schema_version` table with ordered functions. Move `create_app()` out of import time.

## 3. Security findings

Ranked P0 (exploitable, severe) to P3 (hardening). No P0 found. Nothing here was exploited; the "verified by reading" cases are marked.

| ID | Pri | Where | Problem | Fix |
|---|---|---|---|---|
| S-01 | P1 | `auth.py:69-83` (register), `auth.py:109-138` (Supabase), `auth.py:376-386` (GitHub) | Registration takes any email with no verification. If an attacker registers `victim@x.com` first, and the victim later signs in with Google or GitHub (verified email), the code reuses that same account and leaves the attacker's password valid (`password_set` stays true). The attacker keeps access to every workspace the victim joins, including invitations claimed by that sign-in (`accept_invitations`, `auth.py:131,389`). Verified by reading. | On the first verified sign-in to an account that has a password and no verified identity, replace the password hash and delete its sessions. Or require email confirmation at registration. |
| S-02 | P1 | `people.py:267-283`, `permissions.py:85-96, 77-82`, `people.py:82-92, 214` | A repository-limited Admin can act on themselves: `require_can_change` only blocks the owner and higher roles, and `require_can_give` compares permission bits, not repository scope. So `PUT /people/{own id}` with `all_repositories: true` lifts their own limit. They can also add people (or a second account) with no `repository_ids`, which means "all repositories". Not covered by tests (`test_people.py:391-401` only tests adding repositories). Verified by reading, not executed. | Forbid changing your own scope. Require the actor to be unrestricted to grant "all", and require granted repositories to be a subset of the actor's own. Add the three tests. |
| S-03 | P1 | `router.py:50`, `repositories.py:523`, `scheduler.py:112`, `config.py:107` | Code from private repositories goes to third-party model providers (Groq, Gemini) with the workspace key by default. Questions do it on demand; the summary pass does it after every sync and every Sunday for every repository, with no per-workspace consent and `DEVHIVE_SUMMARIES` defaulting to on. Docs mention Groq only (`backend/README.md:53`), not Gemini or the background pass. I did not verify either provider's data-use terms; the free tiers of some providers allow training on submitted data, so check before relying on this. | Per-workspace "AI may read this code" switch, off by default for private repositories. Show which provider saw what (`llm_usage` already has provider and tokens). Say Gemini and the background pass in the docs. |
| S-04 | P2 | `authorize/route.ts:8`, `security.py:59-61`, `repositories.py:49-53, 418-434` | (a) "Connect" requests the classic `repo` scope: read and write to all of a person's private repositories. (b) Tokens and AI keys are encrypted with a Fernet key made by a bare SHA-256 of `DEVHIVE_SECRET`: no salt, no KDF, no rotation; changing the secret makes every stored token and key unreadable. (c) One person's token reads for the whole workspace, and `GET /file` serves any path (not only what the indexer treats as safe, `_safe_path`) to every member including a Viewer. | (a) Longer term, a GitHub App with read-only repository permissions, or drop PR/branch writes (section 5) and note `repo` is still needed for private reads on classic OAuth. (b) `MultiFernet` with a versioned key and a real KDF. (c) State plainly in the UI that membership equals the connector's GitHub read access, or apply the secret-path filter to `/file`. |
| S-05 | P2 | `permissions.py:24-25, 152`, `repositories.py:510-524`, `github.py:249-310`, `syncing.py:21-101` | Sync is open to every member (`SYNC_REPOSITORY` is in `READ_PERMISSIONS`, and `effective_bits` always ORs it in). Each call downloads up to 60 MB, decompresses, embeds on CPU, all inside the request thread, with no cooldown and no in-flight lock (the summary pass has one, `summaries.py:264-268`; sync does not). Two concurrent syncs of one branch hit the unique constraint on `commit_records` (likely a 500, no corruption because commit happens once at `syncing.py:98`; reasoning, not run). One Viewer can saturate the server. The tarball is decompressed without a size cap on the unpacked data; a hostile public repo linked by URL is a small risk. | One sync per branch at a time (lock or "already running" state), minimum interval per branch, cap unpacked bytes, make sync a background job with progress. |
| S-06 | P2 | `auth.py:69-106`, `security.py:18,27`, `routes/*` | Rate limiting: per-account lockout only (5 failures, 15 minutes). No IP or global limit on login, register, reset or search, so credential stuffing across many accounts is unthrottled. A known email can be locked out by anyone (DoS), and the 429 (`auth.py:91-92`) confirms the account exists; register answers 409 for existing emails (`:73`). scrypt uses N=2^14 (`security.py:18`); current guidance is higher (N=2^17). In-memory limiters elsewhere (`llm.py:24`, `providers.py` buckets) are per process. | Per-IP and per-email throttles (small table or in-memory with a note), uniform responses, scrypt N=2^17 or argon2. |
| S-07 | P2 | `memory.py:155-169`, `memory.py:253-254, 480` | Anyone who can read a repository, including a Viewer, can write file notes (`add_file_note` only needs `VIEW_*`). Notes are fed into AI prompts as "thoughts" and shown to everyone, so a low-trust member can plant instructions or false history. Default Viewer role is meant to be read-only (`permissions.py:32, 41`). | Gate notes on `write_tcc` (or a new `write_notes`), and label notes as untrusted in the prompt. |
| S-08 | P2 | `permissions.py:170-177`, `projects.py:283-290`, `auth.py` (no `log` calls except `invitation.accept`) | The audit log records every permission check, including allowed reads, and commits each one; ask-heavy repos fill the table and the 200-row window with noise. It does not record sign-in, failed sign-in, password reset, key save/delete, GitHub connect/disconnect, or sync failures (only successful syncs are logged, `syncing.py:96`). No retention. The `view_audit` bit exists, but the workspace audit is owner-only (`owner_only`), while the repo audit uses `view_audit` and has no UI. | Log denials and writes only. Add the missing security events. Add retention (for example 90 days), pagination, and one audit view that honours `view_audit`. |
| S-09 | P2 | `next.config.ts:3-8` | The Next app sets no security headers: no CSP, `X-Frame-Options` or `frame-ancestors`, `Referrer-Policy`, `Permissions-Policy`, or HSTS. The app has merge and key-entry buttons, so framing matters. Cookies are good (`httpOnly`, `sameSite: lax`, `secure` in production, `session.ts:39-42`). | Add a `headers()` block; start with `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy`, and a CSP. |
| S-10 | P3 | `session.ts:32-43`, `security.py:13,37-41` | Sessions: fixed 7 days, not sliding; no list or revoke of one session; expired backend rows and expired `BrowserSession` rows are never purged; connecting or disconnecting GitHub or Google does not revoke other sessions (password reset does, `auth.py:158`). If the backend revokes a token, the browser session row lives on and the layout just redirects (`(app)/layout.tsx:14-16`; I did not check for a redirect loop). | Purge job at start; "sign out everywhere"; short sliding expiry. |
| S-11 | P3 | `auth.py:141-165` | Any valid Supabase access token for the email can reset the DevHive password, not only a recovery-type token. Equal in power to controlling the mailbox, but it widens the recovery path. | Check the token's `amr` or recovery marker if Supabase exposes it. |
| S-12 | P3 | `projects.py:140-241` vs `people.py` | Two parallel people APIs with different rules: legacy `invite_member` returns 502 when Supabase is unconfigured (`:180`), `set_member` cannot set repository limits (`:206-227`). Every future change to access rules must be made twice. Tests still use the legacy routes (`test_flow.py:130`). | Remove the legacy routes and port the tests. |
| S-13 | P3 | `config.py:6-27` | `Settings` is a dataclass with the default `repr`, which prints `secret`, `github_client_secret` and API keys if the object is ever logged or shown in a traceback with locals. | `field(repr=False)` on secret fields. |
| S-14 | P3 | `router.py:44-50` | When a stored personal key cannot be decrypted (for example after changing `DEVHIVE_SECRET`), the code silently falls back to the shared workspace key, spending shared quota without telling the user. | Surface "your key could not be read" and do not fall back silently. |
| S-15 | P3 | `people.py:95-107`, `projects.py:140-152` | Every member, including a Viewer, sees all members' emails. | Show emails only to people with `manage_members`. |
| S-16 | P3 | `repositories.py:144-150, 82` | URL linking tries the workspace token first; if that token can see a private repository, the check at `:82` (`permissions.pull`) passes for people who cannot. Small existence oracle. | Link by URL with the caller's own connection for private repos. |
| S-17 | P3 | `lib/backend.ts:9-24` | The origin check compares `Origin` to the origin built from `Host` and `X-Forwarded-Proto`. That is safe behind a proxy that sets both, forgeable if the app is exposed directly. `GITHUB_OAUTH_REDIRECT_URL` pins the OAuth redirect; set it in production. | Document it; prefer a configured public origin. |
| S-18 | P3 | `people.py:60-72` | `find_account` falls back to matching a stored GitHub login; logins can be reassigned after a rename, so the wrong DevHive user could be added. Only affects accounts connected by pasted token (no stored id). | Remove with the personal-token path (S-19). |
| S-19 | P3 | `auth.py:282-302` | `PUT /auth/github` stores any pasted token the user supplies. No UI calls it. | Remove. |
| S-20 | P3 | `github.py:176-179, 223-226` | Dead duplicate `if len(batch) < 100: break` blocks (harmless, noise). | Delete. |

### What I verified and found sound

- **Outsiders get 404.** Every project route uses `project_for` (`permissions.py:52-58`) and every repository route uses `repository_for` (`permissions.py:180-191`), which also hides repositories outside a person's limit. Routes that return something to everyone: `/health`, `/auth/providers`, `/permissions` (static). `owner_only` returns 403 to a member, never to an outsider. Chat jobs are checked by user and repository (`chat_jobs.py:80-84`).
- **OAuth state and PKCE.** State and verifier are 32 random bytes; challenge is S256; cookies are `httpOnly`, `sameSite: lax`, path-limited to `/api/github`, 10 minutes (`authorize/route.ts:27-39`). State is compared in constant time (`callback/route.ts:8-12, 40`). The "connect" flow is bound to the signed-in user by cookie (`callback/route.ts:55-57`). The backend redeems the code, so neither the secret nor the token reaches the browser (`auth.py:330-338`, `github.py:22-37`).
- **CSRF.** Every non-GET proxy and session route requires a matching `Origin` and rejects a missing one (`route.ts:8`, `backend.ts:15-24`); I confirmed all `GET` handlers are read-only. There is no CORS middleware on the backend, and auth is a bearer token, not a cookie.
- **Token storage.** Browser cookie holds a random id; the server stores its SHA-256 and the backend token encrypted with AES-256-GCM (`session.ts:14-43`). Backend session tokens are stored only as SHA-256 (`security.py:33-41`). GitHub tokens and AI keys are Fernet-encrypted at rest and never returned (`auth.py:214-230`; keys are validated in the route so a bad key is not echoed in a 422).
- **Account linking.** Email match is allowed only from a verified email (Supabase `email_confirmed_at`, `supabase_auth.py:34-36`; GitHub `verified`, `auth.py:371-376`). GitHub invitations bind to the numeric GitHub id, not the login (`people.py:226-240`). The last sign-in method cannot be removed (`auth.py:453-454, 477-478`).
- **Escalation inside roles.** Nobody can give a role holding permissions they lack (`permissions.py:77-82`), and the owner cannot be changed (`:88-89`). The one hole is scope, S-02.
- **Secrets in git.** `.env` and `*.db` are ignored (root and both `.gitignore` files); `git ls-files` lists only the two `.env.example` files.
- **Logging.** No `print`; `logger` calls are in `scheduler.py` and `summaries.py` and print exceptions and ids, not tokens. Uvicorn access logs include query strings (branch and file path), not secrets.
- **Input validation.** Pydantic bounds exist on most inputs (`schemas.py`), repository slugs, logins, branch names, paths and SHAs are validated before reaching GitHub (`github.py:12-19`, `permissions.py:194-197`). Weak spots: `GroqKeyIn.api_key` and `RepositoryIn` strings are unbounded at the backend (the proxy caps bodies at 50 KB, `route.ts:18`), and `MembershipIn.email` has no pattern.

## 4. Operations and quality

### Configuration surface (names only)

Backend: `DEVHIVE_SECRET`, `DEVHIVE_DATABASE_URL`, `DEVHIVE_RAG_BACKEND`, `DEVHIVE_EMBEDDING_MODEL`, `DEVHIVE_SITE_URL`, `DEVHIVE_WEEKLY_SYNC_ENABLED`, `DEVHIVE_WEEKLY_SYNC_HOUR`, `DEVHIVE_GROQ_API_KEY`, `DEVHIVE_GROQ_MODEL`, `DEVHIVE_GROQ_FAST_MODEL`, `DEVHIVE_GROQ_TPM`, `DEVHIVE_GROQ_RPM`, `DEVHIVE_GROQ_RPD`, `DEVHIVE_GEMINI_API_KEY`, `DEVHIVE_GEMINI_MODEL`, `DEVHIVE_GEMINI_FAST_MODEL`, `DEVHIVE_GEMINI_TPM`, `DEVHIVE_GEMINI_RPM`, `DEVHIVE_GEMINI_RPD`, `DEVHIVE_WORKSPACE_DAILY_TOKENS`, `DEVHIVE_GITHUB_TOKEN`, `DEVHIVE_GITHUB_CLIENT_ID`, `DEVHIVE_GITHUB_CLIENT_SECRET`, `DEVHIVE_MAX_INDEX_FILES`, `DEVHIVE_WARM_MODEL`, `DEVHIVE_RERANK_MODEL`, `DEVHIVE_RERANK_TOP`, `DEVHIVE_SUMMARIES`, `DEVHIVE_SUMMARY_FILES`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`; library variables `HF_HOME`, `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE` (documented in `.env.example`).

Frontend: `NEXT_SESSION_SECRET`, `BACKEND_URL`, `DATABASE_URL`, `GITHUB_OAUTH_REDIRECT_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `NEXT_DIST_DIR`, `NODE_ENV`.

Surface notes:
- 32 backend names is large for a product that has one required value (`DEVHIVE_SECRET`). Rate-limit numbers for two providers (TPM, RPM, RPD each) are 6 of them; they could be one provider table.
- Defaults disagree between the `Settings` dataclass and `from_env`: weekly sync `False` vs `true`, warm model `False` vs `true`, summaries `False` vs `true` (`config.py:16,27,47` vs `:85,94,107`). Tests use the dataclass defaults, production uses `from_env`, so tests do not exercise the production defaults.
- Two secrets (`DEVHIVE_SECRET`, `NEXT_SESSION_SECRET`) with no rotation story.
- The default SQLite path is relative (`sqlite:///./devhive.db`, `config.py:77`): starting uvicorn from another directory silently creates an empty database.
- `DEVHIVE_RAG_BACKEND` default is `local` (`config.py:56`); the guide says `turbovec` is the default (stale, section 6).

### When GitHub is down

- **Soft fallback to the last synced snapshot**: branch list (`repositories.py:196-200`), tree (`:457-464`), file preview (`:429-434`).
- **No fallback**: history, contributors, commit detail, activity, pull requests, sync, all writes. These pass the GitHub error to the user as a 502.
- `github.py:74-79` maps 401, 403 and 429 all to 502 "token denied or rate limit reached". A revoked or expired token looks the same as a rate limit, so the UI cannot tell the user to reconnect.
- No retry, backoff or circuit breaker: one attempt, 15 s timeout (60 s for the tarball).
- Anonymous reads are capped to 5 commits per sync (`syncing.py:18, 28-29`).

### When an AI provider is down

Graceful. `Plan.ask` walks the route list and moves on when a provider is rate limited or fails (`router.py:84-105`); `providers.call` returns a status, never an error body (`providers.py:138-188`); if nothing answers, Ask returns the extractive summary with an `llm_status` (`memory.py:489-501`). Summary-pass failures are swallowed with a warning (`summaries.py:277-278`) and never shown. Gaps: no circuit breaker (each question can wait through two 60 s attempts per provider); the rate-limit buckets are keyed by provider name, not by key (`providers.py:125`), so a user's personal key shares the shared key's per-minute budget; usage is recorded per workspace even when a personal key paid for the call (`usage.py`).

### Background work and failure modes

| Piece | Where | Failure mode |
|---|---|---|
| Weekly loop, one daemon thread, polls every 60 s | `main.py:57-61`, `scheduler.py:151-157` | Runs on every uvicorn worker (lease prevents duplicate runs). Skipped for the week if the backend is not up at any point on Sunday after 02:00 IST (`due_week`, `scheduler.py:32-36`). A run with failed branches is marked completed and not retried until next Sunday (`:140-146`). Counts live in `weekly_sync_runs` but no API or screen shows them. IST is hard-coded (`:19`). |
| Weekly sync body | `scheduler.py:69-117` | Serial across every repository of every workspace on one thread; cost grows with the number of repositories; CPU embedding competes with web requests. Each branch also starts an unbounded summary thread (`summaries.py:283`), so a Sunday run can create many concurrent model calls and database writers. |
| Summary threads | `summaries.py:260-284` | Daemon, one per (repo, branch) at a time, no global cap, lost on restart. |
| Very high chat jobs | `chat_jobs.py` | In memory; lost on restart or when a second worker answers the poll. Two executor threads for all users (`:19`), so two slow questions block everyone else's jobs. Per-user cap 2 (`:16`). |
| Manual sync | `repositories.py:521` | Runs in the HTTP request, no timeout on the Next proxy fetch (`backend.ts:5-7`), so a long sync can end as a proxy 502 while the backend keeps working. Not verified against Node's default timeouts. |
| Warm-up thread | `main.py:34-39` | Failure only logged. |

### SQLite versus Postgres

- Schema: Postgres uses a private `devhive` schema and a search path (`database.py:13-15`, `main.py:45-47`); SQLite has none. `add_missing_columns` has a separate branch for each (`main.py:22`).
- SQLite sets `foreign_keys=ON` (`database.py:19-24`) but no WAL and no busy timeout. The weekly thread, summary threads, chat workers and request threads all write; "database is locked" under load is likely (reasoning, not reproduced).
- Time zones: SQLite returns naive datetimes, so code patches them with `replace(tzinfo=utc)` (`security.py:51`, `auth.py:91`). Postgres returns aware values. Both paths were written, only SQLite is tested.
- pgvector tables exist only through a manual SQL file (`migrations/001_vectors.sql`, `syncing.py:52-56`); the app never creates them.
- Multi-worker behaviour differs from single-process: chat jobs, rate-limit buckets, per-user AI limiter and the summary guard are all process-local.
- No test touches Postgres.

### Test coverage map (I did not run the suite; counts from `def test_` per file: about 228)

| Area | Tests | Covered | Not covered |
|---|---|---|---|
| People, roles, repo limits, invites | `test_people.py` (32) | add by login or email, claim on sign-in, limit fails closed, role-above-actor rules, outsiders 404, leave/remove | Self-scope change by a limited Admin (S-02); Viewer writing notes; invite claimed by password sign-in |
| Projects, repositories, branch rules, URL links, notes, TCC, keys, invitations, recovery | `test_flow.py` (24) | most happy paths and denials; key isolation; weekly sync happy path (`:488-509`); snapshot fallback (`test_insights.py:200`) | `repositories/new`, `/audit` routes, `ai-usage` limits per role |
| GitHub sign-in, connect, disconnect, last method | `test_accounts.py` (8) | verified vs unverified email, other user's GitHub, revoke | Lockout counter, 429, session expiry, register validation, concurrent register |
| Supabase | `test_supabase_auth.py` (3) | confirmed email required, invite and magic-link calls | Callback page, link flow in the browser |
| `github.py` client | none | Every test replaces it with `FakeGitHub` | Rate-limit mapping, redirect rejection to `codeload`, tarball limits, pagination |
| Scheduler | `test_scheduler.py` (1), `test_flow.py:488` | next-run time, one successful run, once-only | Lease expiry and renewal, failed branches, exception path, catch-up |
| `add_missing_columns`, Postgres | none | | Everything |
| Next proxy, session, OAuth routes | none | No frontend test runner; only `scripts/ui-audit` (a11y and journey) | Origin check, body limit, state mismatch, session expiry |
| Concurrency | none | | Double sync, threads against SQLite |

Slow or flaky: the brief reports 2 to 3 minutes for the suite; I did not measure it. Possible clock dependence: `usage.today()` uses the real UTC date, so a test that crosses midnight UTC could disagree with itself. I saw no other flaky pattern by reading.

## 5. Overlaps, removals, additions

### Overlaps and removals

| # | Item | Why | Do |
|---|---|---|---|
| R-1 | Legacy `/projects/{id}/members` and `/invitations` (`projects.py:140-241`) | Duplicate of `/people`, different rules (S-12). Used only by tests. | Remove; port tests to `/people`. |
| R-2 | `PUT /auth/github` and `GitHubTokenIn` (`auth.py:282-302`) | No UI; OAuth replaced it; stores arbitrary tokens. | Remove; the tests that use it (`test_flow.py:126`) should use OAuth fakes. |
| R-3 | `/auth/llm` aliases and `user_llm_credentials` (`auth.py:264-279`, `models.py:31-36`, `router.py:42-43`) | Superseded by `/auth/llm/{provider}`. | Migrate rows into `llm_credentials` once, then delete. |
| R-4 | Unused endpoints `/search`, `/tree`, `/file-chat`, repo `/audit` | No frontend call. `search()` and `chat_about_file()` are called internally, keep the functions. | Drop the routes. Merge audit into one view. |
| R-5 | TCC records and file notes | Two ways to attach a rationale to code. TCC is a 3-field form tied to `push` rights and unusable by Members on `main` (`permissions.py:39-40`, `memory.py:271-272`). Notes have no such gate (S-07). | One "note" concept that attaches to a file or a commit, one permission, searchable, deletable. |
| R-6 | Prisma `BrowserSession` + `ui.db` | A second database, a migration folder, a native engine and `prisma generate` at build, only to store one encrypted string. The backend already stores and expires its own token. | Replace with a sealed (AES-GCM) cookie that carries the backend token, or have FastAPI set the cookie; delete `prisma/`. |
| R-7 | Branch overrides and role editor | DevHive cannot stop a push on GitHub (`ARCHITECTURE.md:38`). The rules only gate DevHive's own create-branch, PR and merge buttons. Pattern matching with slash-prefix inheritance (`permissions.py:155-167`) is the most intricate code in the access layer. Also `view_*` filters on branch (`repositories.py:201, 320, 330`) are no-ops because overrides can only change four write bits. | Decide whether branch writes stay in DevHive. If not (see R-8), replace overrides with a plain "protected branches" list or read GitHub's own protection. |
| R-8 | Create branch / open PR / merge in DevHive | People already do this on GitHub. It forces write-capable tokens (S-04), a per-branch rule engine (R-7), and 4 permission bits. It is the main reason the connect step asks for `repo`. | Cut to read-only, or keep PR list and deep links to GitHub. Biggest simplification available; owner decision. |
| R-9 | Activity (GitHub events) vs History vs Contributors | Three views of "what happened lately", all live GitHub calls with no fallback; events are delayed and truncated by GitHub. | One "Recent changes" feed built from the already-imported `commit_records` plus a few GitHub events. |
| R-10 | Two audit surfaces and per-check audit rows | S-08. | One audit table of security-relevant events only. |
| R-11 | Per-provider limits in six env vars | Operational noise. | One provider table with defaults. |

### Missing features a product like this needs (specific and justified)

| # | Feature | Why it is needed | Minimal shape |
|---|---|---|---|
| A-1 | Sync health: last result, last error, failed weekly branches, "GitHub token needs reconnecting" | Today failures are only in logs (`scheduler.py:100,115`, `summaries.py:278`). A stale index gives wrong answers silently. | Store `last_sync_status`, `error`, `at` per (repo, branch) (the `weekly_sync_runs` counts are not enough); show a badge on the repo and a banner on the Ask tab. |
| A-2 | Notifications for failed syncs and for invitations | Owners need to know when memory goes stale; invitees need a message that works without Supabase email. | In-app inbox first; email only if Supabase email is configured. |
| A-3 | "New commits since last sync" prompt | Weekly sync and manual sync are the only freshness; webhooks need a public URL the local setup lacks. | On opening a repo, one cheap GitHub call comparing head sha to `branch_snapshots.head_sha`; offer "Sync". |
| A-4 | Workspace activity feed | The audit log is not readable by most members and is mostly permission noise. | A feed of sync, member and question counts, built from the cleaned audit. |
| A-5 | Lifecycle: rename or delete workspace, unlink repository, delete role, delete note, delete account, transfer ownership | Missing entirely; FKs are partly built for it (`models.py` cascades) but users cannot be deleted (section 2). Data is never freed. | The six delete/rename routes plus an `ondelete` review. |
| A-6 | Data export | Owners cannot get their audit, notes or answers out; also expected for account deletion. | JSON/CSV export of audit and notes per workspace. |
| A-7 | Session management and password change | No way to see or end sessions; setting a password needs Supabase email. | Sessions list with revoke; change password while signed in. |
| A-8 | Saved Q&A history and answer feedback | Answers are not stored (cache aside); "was this right?" is the cheapest quality signal for the AI work. | Table of question, answer id, rating; show recent questions per repository. |
| A-9 | Retention | `audit_events`, `session_tokens`, `password_reset_uses`, `weekly_sync_runs` grow forever (only `answer_cache` prunes, `answer_cache.py:40-42`). | Start-up and weekly purge. |
| A-10 | Onboarding for people who are invited | The checklist (`ProjectHome.tsx:49-58`) serves the owner. An invited Viewer lands in a workspace with no tour, and email invitees who register by password never see the invitation (S-01 area, `auth.py:49-54`). | Claim email invitations after any verified-email event, and tell a password registrant "check your invitations". |
| A-11 | Per-workspace AI switch and provider choice | S-03. | One setting on the Usage page. |

## 6. Stale docs

Each item is checked against code. Line numbers are in the doc.

### `DevHiveMain/PROJECT_GUIDE.md`

| Line | Says | Reality |
|---|---|---|
| 33, 199 | GitHub or Google "through Supabase" | GitHub is direct OAuth (`auth.py:356`, guide line 361 says so itself); only Google uses Supabase. |
| 34 | Invite members, roles | Omits per-repository limits (`permissions.py:99-136`). |
| 73, 306, 326 | 110 tests | About 228 (per-file counts in section 4). |
| 97, 193 | 24 tables | 33 (`models.py`). |
| 101 | `security.py` encrypts "Groq keys" | AI provider keys for Groq and Gemini (`auth.py:214-218`). |
| 122 | `llm.py` "calls Groq" | A router over Groq and Gemini (`router.py`, `providers.py`). |
| 127-132 | Endpoint tables | `people.py` is missing; `projects.py` no longer holds repository linking (it is in `repositories.py:112-163`); `/members` and `/invitations` are legacy; `/guide` missing from `memory.py`. |
| 129 | `/llm` personal Groq key | `/auth/ai`, `/auth/llm/{provider}`; `/auth/llm` is an alias. |
| 151, 158-159, 161, 346-347 | `app/page.tsx`, `Workspace.tsx`, `FileReview.tsx`, `GroqSettings.tsx` | All four deleted (git status `D`). Replaced by `app/(app)/`, `components/{shell,project,repo}`, `AiSettings.tsx`. |
| 176-177 | Data model groups | Missing `llm_credentials`, `llm_usage`, `github_invites`, `member_repo_access`, `answer_cache`, `symbols`, `file_meta`, `folder_summaries`, `repo_guides`. |
| 186-191 | Permission bits and default roles "Contributor", "Maintainer" | Bits now include `create_branch` and `manage_members`; default roles are Viewer, Member, Admin (`permissions.py:31-36`). |
| 191, 367 | Only the owner changes roles and rules | True for roles and branch rules (`projects.py:123, 256`); people are managed by anyone with `manage_members` (`permissions.py:70`). |
| 203 | Invitation becomes membership "when the person signs in with the invited email" | Only on a verified sign-in (Google or GitHub, or linking Supabase), not password sign-in (`auth.py:49-54, 131, 179, 389`). |
| 226 | Index version `semantic-v5` | `semantic-v6` (`rag.py:43`). |
| 293 | `DEVHIVE_RAG_BACKEND` default `turbovec` | `local` (`config.py:56`). |
| 294-302 | Settings table | Missing Gemini, rerank, summaries and daily-cap variables; see section 4. |
| 333, 435 | Explorer's "ask about this file" box | No UI calls `/file-chat`; the box is gone. |
| 374-376 | Shared key "with per-user rate limits", `/auth/llm` | The per-user limit exists (`llm.py:24`); the endpoint and table names changed. |
| 482 | "Save chat history and support follow-up questions" left to do | Follow-ups partly exist (`ChatIn.context`, `memory.py:393-394`); saved history is still missing. |

### `DevHiveMain/backend/ARCHITECTURE.md`

| Line | Says | Reality |
|---|---|---|
| 11, 30, 52 | AI is Groq "with the caller's key", "personal" | Personal key first, then workspace key, across Groq and Gemini (`router.py:39-51`); credentials in `llm_credentials`. |
| 31 | Route modules list | `people.py` missing. |
| 36 | "Only the immutable project owner may change roles, memberships, invitations and branch rules" | Memberships and invitations: anyone with `manage_members` (`people.py:204, 267`). |
| 36 | "Per-repository grants are no longer part of authorization" | They are: `member_repo_access`, `repo_limited`, `repository_for` (`permissions.py:99-107, 188-190`). |
| 69 | `semantic-v5` | `semantic-v6`. |

### `DevHiveMain/backend/README.md`

| Line | Says | Reality |
|---|---|---|
| 39 | Owner keeps "sole control over roles and invitations" | Invitations are managed by `manage_members` holders. |
| 51 | Key stored in `user_llm_credentials` | New keys go to `llm_credentials`; the old table is legacy (`models.py:31-46`). |
| 53 | External processor is Groq | Gemini too, and a background summary pass (S-03). |
| 75 | Chunks "of about 60 lines" | `TARGET_LINES = 25`, max 37 (`chunking.py:12, 18`); `PROJECT_GUIDE.md:111` agrees with the code. |
| 12 | "The current workspace already has one" | True today, but it describes the author's machine, not the project. |

### `DevHiveMain/frontend/README.md`

| Line | Says | Reality |
|---|---|---|
| 18 | Model is `openai/gpt-oss-20b` | Default is `openai/gpt-oss-120b` (`config.py:19`), configurable. |
| 18 | "Settings > Account and sign-in > Groq explanations" | Account is `/account`; AI settings are in `AiSettings.tsx`. |
| 28 | "add an existing DevHive user or invite through Supabase"; "Only the project owner can change roles or branch rules" | People are added by GitHub username or email (`people.py:204`); limits per repository exist. |
| 29-31 | **Memory**, **Activity**, **Repositories** tabs, "Ask file memory" | Repository page tabs are Ask, Guide, History (`RepoPage.tsx`); no file-ask box. |
| 35 | "bounded to 60 eligible small text files and at most eight sections per file" | Default 400 files (`config.py:25, 66`), up to 400 chunks per file (`indexing.py:29`). |
| 37 | Component paths | `Workspace.tsx`, `GroqSettings.tsx`, `FileReview.tsx` are deleted. |

## 7. Open questions

1. Is the product meant for a small private team on one machine, or something hosted for many workspaces? S-05, S-06, S-08, section 2 migrations and the process-local state all depend on the answer.
2. Do you want write actions (create branch, PR, merge) inside DevHive at all? R-7 and R-8 decide the OAuth scope, the permission model and the branch-rule engine in the access code.
3. Should private code be allowed to leave for third-party AI by default, and per whom (workspace or person)? Needed for S-03 and A-11.
4. Is Supabase staying? It is optional today, yet password setting, Google sign-in and email invitations all need it. Without it a GitHub-only user can never set a password.
5. Is the Sunday 02:00 IST schedule a product rule or the author's local time? It is hard-coded in three places (`scheduler.py:19`, `repositories.py:540`, docs).
6. Can repository ownership move? Reads depend on `created_by`'s token; if that person leaves, nothing reassigns it.
7. Should Viewers be able to sync, ask and write notes? Today yes to all three; the role name suggests no.
8. How long must audit data be kept, and who may read it? Needed before cleaning the log (S-08, A-9).
9. Should a pre-existing password account be forced to prove its email before a verified sign-in merges into it (S-01)? That affects every existing user who registered by password.
