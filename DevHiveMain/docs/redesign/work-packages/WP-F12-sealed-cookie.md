# WP-F12 Replace Prisma with a sealed session cookie

Phase 3, frontend lane. Depends on: WP-F09 (sign-in screens done). Can run in parallel with: B12, B13, F11 (F11 must not edit your files), D01. Size S.

## Goal

The browser session no longer needs a second database. The cookie itself carries the backend token, encrypted and authenticated with AES-256-GCM (the same helper `lib/session.ts` already uses), so `@prisma/client`, `prisma`, `lib/prisma.ts` and the `prisma/` schema and migrations go. Everyone signs in once more after this change.

## Why

`02-improvement-register.md` V20: Prisma holds one model, `BrowserSession` (`prisma/schema.prisma`), only to store an encrypted copy of the backend token, which the backend already stores (hashed) and expires itself. It adds a database file, a migration folder, a native engine and `prisma generate` in the build.

## Files

May edit: `frontend/lib/session.ts`, `frontend/package.json`, `frontend/package-lock.json` (only through npm, step 4), `frontend/.env.example`, `frontend/.gitignore` (only if it lists Prisma output that no longer exists; keep `*.db`).

May delete: `frontend/lib/prisma.ts`, `frontend/prisma/schema.prisma`, `frontend/prisma/migrations/` (the whole folder). **Never touch `frontend/prisma/ui.db`**: leave it on disk; the `prisma/` folder stays because of it.

Must not touch: `app/api/session/*` and `app/(app)/layout.tsx` unless an import of `lib/prisma` must go (the `lib/session.ts` exports keep their names and signatures, so normally nothing else changes); everything WP-F11 owns; the backend.

Backups to `%TEMP%\devhive-wp-F12\backup\…` (copy `lib/session.ts`, `lib/prisma.ts`, `package.json`, `package-lock.json`, `.env.example`, `prisma/schema.prisma` and `prisma/migrations/`).

## Steps

1. `lib/session.ts`, same exports and signatures:
   - `createBrowserSession(backendUserId: string, token: string, expiresAt: string)`: cookie `devhive_session` = `encrypt(JSON.stringify({ u: backendUserId, t: token, e: expiresAt }))`; options unchanged (`httpOnly`, `sameSite: "lax"`, `secure` in production, `path: "/"`, `expires` the backend expiry).
   - `getBrowserSession()`: read the cookie; `decrypt` in `try`; parse; return null when the shape is wrong or `new Date(e) <= new Date()`; else `{ backendUserId: u, token: t }`.
   - `clearBrowserSession()`: delete the cookie.
   - Keep `encryptionKey`, `encrypt`, `decrypt` as they are; remove `hash` and the Prisma import.
   - Module comment: the cookie is sealed (AES-256-GCM with `NEXT_SESSION_SECRET`), so it cannot be read or changed by the browser; signing out deletes it and the backend token (the logout route already calls the backend, check `app/api/session/logout/route.ts`).
   - An old cookie (a random id from the Prisma version) fails to decrypt → null → the person signs in again.
2. Delete `lib/prisma.ts`; `rg -n "lib/prisma|@prisma/client|prisma\." frontend --glob "!node_modules"` must find nothing.
3. `package.json`: `"build": "next build"`; remove the scripts `db:migrate`, `db:deploy`, `db:generate`; remove `@prisma/client` from dependencies and `prisma` from devDependencies.
4. Lock file: run `npm install --package-lock-only --ignore-scripts` (updates `package-lock.json` without touching `node_modules`). If it needs the network and fails, restore `package-lock.json` from your backup, keep the `package.json` edit, and record "package-lock.json still lists Prisma; run `npm install` once" for the owner. Do not run a plain `npm install` or `npm uninstall` (the owner's dev server uses `node_modules`).
5. `.env.example`: remove `DATABASE_URL` and its comment.
6. Delete `prisma/schema.prisma` and `prisma/migrations/`.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f12"; npx next build
```

Servers: `journey_backend.py --port 8132 --db $env:TEMP\devhive-wp-F12\api.db` and Next on 3132 (`NEXT_DIST_DIR=.next-wp-f12`, `BACKEND_URL`, own `NEXT_SESSION_SECRET`; no `DATABASE_URL` and no `prisma migrate` any more). Check: sign up, sign out, sign in by password, reload stays signed in, a tampered cookie value (edit one character in the browser) signs you out. Run `AUDIT_URL=http://127.0.0.1:3132 node scripts/ui-audit/smoke.mjs`. OAuth: start `fake_github_backend.py --port 8142` (if WP-F11 added the option; else skip and record) and a Next pointed at it with `GITHUB_OAUTH_REDIRECT_URL=http://127.0.0.1:3132/api/github/callback`, then `e2e-oauth.mjs`. Stop your processes, delete the dist dir, restore `tsconfig.json` and `next-env.d.ts` from the checkpoint. Confirm `frontend\prisma\ui.db`'s modification time is unchanged from the WP-00 record.

## Acceptance criteria

- No Prisma reference in `frontend` outside `node_modules` and `package-lock.json` (if step 4 could not run).
- `tsc` clean; `next build` succeeds; smoke passes; sign-in, sign-out and tampering checks pass.
- `prisma/ui.db` untouched.

## Ports and dist dir

Next 3132, backend 8132, fake GitHub 8142, `NEXT_DIST_DIR=.next-wp-f12`, temp `%TEMP%\devhive-wp-F12`.

## Build log

Append your section, and say whether `package-lock.json` was updated.
