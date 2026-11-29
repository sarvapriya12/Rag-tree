# WP-F11 Audit scripts, measurement and CSS cleanup

Phase 3, frontend lane. Depends on: WP-F04 to WP-F10 all logged as done. Can run in parallel with: B12, B13, F12 (F12 owns `lib/session.ts`, `app/api/session/*`, `package.json`; do not edit those), D01. Size M.

## Goal

Bring the UI audit tools up to the new pages and labels, add a seeded account so `measure.mjs` can run, measure both themes at every viewport, and fix what the measurement finds in the CSS. Remove dead CSS, dead types and the last extra breakpoints. Leave the UI at: zero targets under 24 px, zero contrast failures, zero sideways scroll, nothing under 12 px, in light and dark.

## Why

The old audit result was for the blue theme and the old screens (`01-frontend` section 6 item 12); `journey.mjs` hard-codes labels and classes that the redesign changed (register 3b rows 1-6).

## Files

May edit: `frontend/scripts/ui-audit/journey.mjs`, `a11y.mjs`, `measure.mjs`, `summarize.mjs`, `theme-check.mjs`, `e2e-oauth.mjs`, `fake_github_backend.py`, `journey_backend.py`, `smoke.mjs`; every file under `frontend/app/styles/`; `frontend/types.ts` (only to delete unused types); component files only for a measured defect (a target under 24 px, a contrast failure, an overflow) and only the class name or a missing label: record each such edit.

Must not touch: `lib/session.ts`, `lib/prisma.ts`, `app/api/session/*`, `app/(app)/layout.tsx`, `package.json` (WP-F12), the backend.

Backups to `%TEMP%\devhive-wp-F11\backup\…`.

## Steps

1. **Seed.** `journey_backend.py --seed`: after start-up, create (through the app's own routes with a `TestClient`, or directly in the database with the same password hashing) the account `eval@example.com` / `correct horse battery staple` (the defaults `measure.mjs` and `theme-check.mjs` use), a workspace "Demo", one repository linked by address that the fakes know, and sync it. Print "seeded".
2. **Ports.** `fake_github_backend.py --port` (default 8011) and `--db`; `e2e-oauth.mjs` reads `AUDIT_URL` already.
3. **`journey.mjs`**: rewrite the steps for the new shell (keep the structure: sign up, first workspace, link and sync, ask, open a file, guide and hand-over, history, people, account, deep links, Back, narrow screens). Use the new names: navigation `getByRole("navigation", { name: "Pages" })`, the drawer toggle "Show {Page} tools", sections by heading (Where to look, Recent questions, Contents, Export, Filters, Notes, Add a note, Add someone, Roles, Audit log, Add repository, AI and models, Workspace), buttons "Sync", "Link by address", "Add someone", "Download hand-over document", "Copy as Markdown", "This helped". Add checks: per-page `document.title` (03 section 2.5); one `h1` per page; old addresses redirect (03 section 2.7); after navigation focus is on the `h1`; drawer overlay traps focus and Escape returns it; `?file=` opens the file pane and Back closes it; the trace fold opens; no request to a removed endpoint (`/activity`, `/contributors`, `/repositories/new`, `/branch-overrides`, `/ai-usage`, `/sync-schedule`, `/pulls` POST, `/merge`).
4. **`a11y.mjs`**: the page list becomes Overview, Ask (with an answer), Guide, History (with a commit open), People, How it works, Account, Login, in both themes. If `@axe-core/playwright` is not in `node_modules`, the script prints "axe not installed" and exits 0 (do not install it).
5. **`measure.mjs`**: the page list as in step 4 (use the seeded account; the routes come from the seeded workspace). Keep the four viewports.
6. **Measure** both themes. (Start Next as in WP-F03. If `frontend/prisma/schema.prisma` no longer exists, WP-F12 has removed Prisma: skip `DATABASE_URL` and `npx prisma migrate deploy`.)

```powershell
# backend (seeded) on 8131, Next on 3131 with NEXT_DIST_DIR=.next-wp-f11 (as in WP-F03)
$env:AUDIT_URL = "http://127.0.0.1:3131"
$env:AUDIT_THEME = "light"; node scripts/ui-audit/measure.mjs f11-light; node scripts/ui-audit/summarize.mjs f11-light
$env:AUDIT_THEME = "dark";  node scripts/ui-audit/measure.mjs f11-dark;  node scripts/ui-audit/summarize.mjs f11-dark
```

   Fix every target under 24 px, contrast failure and sideways scroll in the CSS (or the class or label in a component, recorded), and re-measure until both themes show zero.
7. **CSS cleanup**: remove selectors no component uses (method: for each class in `app/styles/**` search `frontend/components` and `frontend/app` for the class name, also as part of a template string; keep dynamic ones such as `toast--${tone}`); reduce every media query to 760, 900 or 1100 px; remove `!important`; check there is no duplicate selector across files. Record before and after line counts.
8. **Types**: delete types no file imports any more (`Member`, `Invitation`, `Override`, `GitHubActivityEvent`, `GitHubCommit`, `Contributor`, `AiUsage`, `SyncSchedule`, and `PullRequest.can_merge`; check each with a search first).
9. Run `journey.mjs`, `theme-check.mjs`, `smoke.mjs` and `a11y.mjs` against your servers; all pass. Run `contrast-tokens.py`.
10. Run the OAuth end to end: start `fake_github_backend.py --port 8141 --db <temp>\oauth.db`, stop your Next on 3131 and start it again with `BACKEND_URL=http://127.0.0.1:8141` and `GITHUB_OAUTH_REDIRECT_URL=http://127.0.0.1:3131/api/github/callback`, then `node scripts/ui-audit/e2e-oauth.mjs` with `AUDIT_URL=http://127.0.0.1:3131`.

Afterwards stop only your processes (ports 3131, 8131, 8141), delete `.next-wp-f11`, restore `tsconfig.json` and `next-env.d.ts` from the checkpoint.

## Acceptance criteria

- `summarize.mjs` for `f11-light` and `f11-dark`: under 24 px: 0; contrast failures: 0; sideways scroll: 0 at every viewport; text under 12 px: 0%.
- `journey.mjs`, `theme-check.mjs`, `smoke.mjs`, `e2e-oauth.mjs` pass; `a11y.mjs` has no serious or critical issue (or "axe not installed", recorded).
- `rg -n "@media" frontend/app/styles` shows only 760, 900, 1100 px (and `prefers-reduced-motion`, `prefers-color-scheme`, `pointer: coarse`).
- `rg -n "!important" frontend/app/styles` finds nothing.
- `contrast-tokens.py`: 0 failures.

## Ports and dist dir

Next 3131, backend 8131, fake GitHub 8141, `NEXT_DIST_DIR=.next-wp-f11`, temp `%TEMP%\devhive-wp-F11`.

## Build log

Append your section with the measured numbers for both themes (before your fixes and after), the CSS line counts, and every component edit you made for a measured defect.

## Coordinator additions (leftovers reported by WP-F02 to WP-F10)
These small items were found by earlier builders in files no later package owns. You may edit exactly these extra files for exactly these reasons, and no others:
1. `frontend/components/shell/PageFrame.tsx`: remove the now-unused `bodyHeading` prop (no caller remains after WP-F09); delete the `.page-heading` rules from `shell.css`/`components.css` and `.role-pill` from `components.css` once grep shows nothing uses them.
2. `frontend/lib/ai.tsx`: make `useAi` expose an `error` flag (so `AiKeys` can drop its six-second "Try again" workaround); keep every existing caller working.
3. `frontend/app/styles/pages/history.css` and `ask.css`: the `.timeline` and `.timeline-node` rules are used by Ask but live in history.css; move them to ask.css.
4. `frontend/types.ts`: delete the types that grep shows have no reader (`GitHubCommit`, `GitHubActivityEvent`, `Contributor`, `Override`, `Audit`, `Person.role_color`, `Role.color`, `PullRequest.can_merge`) only if tsc stays clean.
5. `frontend/scripts/ui-audit/*`: besides the scripts the work package lists, `journey.mjs` needs the new People steps (the "Add someone" heading lives in the closed drawer; role changes now have a confirm step "Yes, change role"), the Account heading ("Your AI keys"), and must ignore the 401 that `/login` legitimately makes to `/api/backend/auth/me`; `e2e-oauth.mjs` selectors are stale (`.sidebar-user`, `.topbar`, `alertdialog`: use the avatar menu and the new Account screen); `theme-check.mjs` section 4 is stale (the theme control is the avatar menu and Account no longer has a Theme radiogroup); `a11y.mjs` still opens `settings?section=` and waits for "Who did what"; `fake_github_backend.py` needs `--port` and `--db` options (the builders each had to copy it).
6. The avatar menu's Sign out signs out immediately: leave it (that is normal for a menu item) but make sure Account's Sign out button, which asks first, is what the journey exercises.
Do not touch any other component. Everything else follows the work package as written.
