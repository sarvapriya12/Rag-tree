# WP-F09 Account and sign-in screens

Phase 2, frontend lane. Depends on: WP-F03, WP-B02 (`account_secured`). Can run in parallel with: F04–F08, F10 (at most three at once). Size S.

## Goal

Account holds the personal things: how you sign in, your AI keys, appearance, sign out. The sign-in screens get the tree, page titles, no inline styles, and a redirect for people who are already signed in. Show the one-time "account secured" notice from the S-01 fix.

## Why

`03-architecture-and-plan.md` 2.3 (Account) and 4.6 (S-01). `/login` shows the form to signed-in people (`01-frontend` F29); auth pages use inline styles (F30); AI state is fetched separately on Account and Ask (F18); the backend now reports `account_secured` once.

## Files

May create: `frontend/components/account/Appearance.tsx`, `frontend/app/login/layout.tsx`, `frontend/app/auth/forgot-password/layout.tsx`, `frontend/app/auth/reset-password/layout.tsx`, `frontend/app/auth/callback/layout.tsx` (metadata only).

May edit: `components/account/AccountFrame.tsx`, `app/login/page.tsx`, `app/auth/forgot-password/page.tsx`, `app/auth/reset-password/page.tsx`, `app/auth/callback/page.tsx`, `app/api/session/supabase/route.ts`, `app/api/github/callback/route.ts` (only to pass the flag along), `app/styles/pages/account.css`, `app/styles/pages/auth.css`.

May move and then delete: `components/shell/AccountPage.tsx`, `components/AccountSettings.tsx`, `components/AiSettings.tsx` → `components/account/AccountPage.tsx`, `SignInMethods.tsx`, `AiKeys.tsx`; `components/common/ThemeToggle.tsx` stays (the login page uses it; `theme-check.mjs` needs `.auth-theme button`).

Must not touch: `types.ts`, `lib/*` (use `useAi`, `useThemeMode`), `components/shell/*` except deleting `AccountPage.tsx`, other pages, `lib/session.ts` (WP-F12), the backend.

Backups to `%TEMP%\devhive-wp-F09\backup\…`.

## Steps

1. Account page (`AccountFrame` → `PageFrame page="account" title="Account" documentTitle={["Account"]}`, no drawer). Body sections, each an `h2`:
   - "How you sign in": today's `AccountSettings` (GitHub, Google, password via recovery, last-method guard), unchanged behaviour; it no longer shows its own sign-out row.
   - "Your AI keys": today's `AiSettings` using `useAi()` for state; after saving or deleting a key call `useAi().reload()` so Ask updates at once.
   - "Appearance": `Appearance` = a radio group (Match system, Light, Dark) with `useThemeMode()` from `lib/theme.ts` (the same choice as the avatar menu).
   - "Sign out": one button "Sign out of this browser" (`useApp().signOut`).
   - Keep handling the `?github=…`, `?github_error=…`, `?account=…` return parameters as today.
   - New: `?secured=1` → show once (then remove the parameter with `router.replace`) a `role="status"` panel: "We secured this account: because its email address had not been confirmed before, we signed out other sessions and removed the earlier password, connections and personal AI keys. Set a password below if you want one."
2. Pass the flag:
   - `app/api/session/supabase/route.ts`: include `account_secured` from the backend response in its JSON to the browser; `app/auth/callback/page.tsx` then navigates to `/account?secured=1` when it is true (instead of its usual destination).
   - `app/api/github/callback/route.ts`: after a sign-in whose backend response has `account_secured: true`, redirect to `/account?secured=1`.
3. Sign-in screens (`login`, `forgot-password`, `reset-password`, `callback`):
   - Brand: the tree mark at 32 px with "DevHive" (`components/common/Brand.tsx`).
   - Titles through the new `layout.tsx` files: `export const metadata = { title: "Sign in" }` (login), "Reset your password", "Choose a new password", "Signing in".
   - Replace inline `style={{…}}` (`login/page.tsx:96`, `forgot-password/page.tsx:28,30`, `reset-password/page.tsx:73,75`, `callback/page.tsx:52`) with classes in `styles/pages/auth.css`; style the callback's bare error link as a `.button button-secondary`.
   - `/login` for a signed-in person: on mount call `fetch("/api/backend/auth/me")`; on 200 `router.replace("/")`. (No new API route.)
   - Copy says "workspace", never "project".
4. Delete `components/shell/AccountPage.tsx`, `components/AccountSettings.tsx`, `components/AiSettings.tsx` after moving.

## CSS

`styles/pages/account.css` (account sections) and `styles/pages/auth.css` (sign-in card, its example answer, the theme toggle position). Breakpoints only 760, 900, 1100.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f09"; npx next build
```

Servers: for the account page use `journey_backend.py --port 8129 --db $env:TEMP\devhive-wp-F09\api.db` and Next on 3129 (as in WP-F03). For GitHub sign-in use `scripts/ui-audit/fake_github_backend.py`: if it has no port option yet, start it with its default port only if 8011 is free and no other builder uses it; otherwise skip the OAuth run and record "OAuth end-to-end left for WP-V01". Check: `/login` while signed in goes to `/`; titles; no inline styles left (`rg -n "style=\{\{" frontend/app/login frontend/app/auth` finds nothing); theme radio and avatar menu stay in sync; saving an AI key updates the composer line on Ask without a reload; `/account?secured=1` shows the notice once. Run `node scripts/ui-audit/theme-check.mjs` against your port (`AUDIT_URL=http://127.0.0.1:3129`) and `smoke.mjs`. Stop your servers, delete the dist dir, restore the two Next files from the checkpoint.

## Acceptance criteria

- `rg -n "style=\{\{" frontend/app/login frontend/app/auth` finds nothing.
- `rg -n "/auth/ai\"" frontend/components` finds only `lib/ai.tsx` users through the hook (no direct fetch in account components).
- `theme-check.mjs` passes; `tsc` clean in your files; build succeeds or the log names the other WP's file; smoke passes.

## Ports and dist dir

Next 3129, backend 8129 (fake GitHub 8139 if WP-F11 has already added a port option; else see above), `NEXT_DIST_DIR=.next-wp-f09`, temp `%TEMP%\devhive-wp-F09`.

## Build log

Append your section, including whether the OAuth run happened.
