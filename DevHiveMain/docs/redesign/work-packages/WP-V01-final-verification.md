# WP-V01 Final verification

Phase 3, last. Depends on: every other WP logged as done. Runs alone (no other builder active). Size M. The coordinator runs it, or gives it to one builder alone.

## Goal

Prove the redesign meets its targets, in both themes, with the owner's servers and data untouched; record the results in `04-build-log.md`; clean up temporary folders.

## Files

May edit: `docs/redesign/04-build-log.md` (your section only). May delete: `%TEMP%\devhive-wp-*` folders and any `frontend/.next-wp-*` and `.next-v01` folders. Must not edit any code or doc file: a failure becomes a note for the coordinator, who reopens the owning WP.

## Ports and dist dir

Next 3010, backend 8010 (`journey_backend.py` default), fake GitHub 8011, fake Ollama 11500, throwaway backend for the local check 8100, `NEXT_DIST_DIR=.next-v01`, temp `%TEMP%\devhive-wp-V01`. Check first that none of these ports is in use; never stop 3000 or 8000.

## Checks (record each result)

1. **Backend suite**:
   ```powershell
   Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
   $env:DEVHIVE_DATABASE_URL = "sqlite://"
   .venv\Scripts\python.exe -m unittest discover -s tests
   ```
   All pass. Count ≥ WP-00 baseline + new tests − tests of removed routes (WP-B11 and WP-B12 list them).
2. **Types and build**: `npx tsc --noEmit` clean (ignore only `.next/types` from the owner's dev server); `$env:NEXT_DIST_DIR=".next-v01"; npx next build` succeeds.
3. **Tokens**: `..\backend\.venv\Scripts\python.exe scripts\ui-audit\contrast-tokens.py` → 0 failures.
4. **Servers**: `journey_backend.py --seed` (port 8010) and Next on 3010 with `NEXT_DIST_DIR=.next-v01`, `BACKEND_URL=http://127.0.0.1:8010`, a test `NEXT_SESSION_SECRET`.
5. **Measure** light and dark: `AUDIT_THEME=light node scripts/ui-audit/measure.mjs v01-light` and `summarize.mjs v01-light`; the same for dark. Targets: under 24 px 0; contrast failures 0; sideways scroll 0 at 1440, 1280, 768 and 390; text under 12 px 0%.
6. **Journey**: `node scripts/ui-audit/journey.mjs` all PASS.
7. **Theme**: `node scripts/ui-audit/theme-check.mjs` all PASS.
8. **Smoke**: `node scripts/ui-audit/smoke.mjs` all PASS.
9. **Accessibility**: `node scripts/ui-audit/a11y.mjs` no serious or critical issue (or "axe not installed", recorded as UNVERIFIED).
10. **OAuth**: stop the journey backend; `fake_github_backend.py` (8011) and Next on 3010 with `BACKEND_URL=http://127.0.0.1:8011` and `GITHUB_OAUTH_REDIRECT_URL=http://127.0.0.1:3010/api/github/callback`; `node scripts/ui-audit/e2e-oauth.mjs` all PASS.
11. **Local model path** (fake only): `backend\scripts\fake_ollama.py --port 11500 --model fake-model:latest`; a throwaway backend on 8100 with `DEVHIVE_SECRET` (a test value), `DEVHIVE_DATABASE_URL` in your temp folder, `DEVHIVE_WEEKLY_SYNC_ENABLED=false`, `DEVHIVE_GROQ_API_KEY=none`, `DEVHIVE_GEMINI_API_KEY=none` (non-empty placeholders so `.env` does not win), `DEVHIVE_OLLAMA_URL=http://127.0.0.1:11500`, `DEVHIVE_OLLAMA_MODEL=fake-model:latest`, `DEVHIVE_LOCAL_TASKS=summarize`. `GET /health` shows `local_model.enabled` true, `reachable` true, `model_present` true, and no `http` substring in the body. Then restart it without `DEVHIVE_LOCAL_TASKS`: `enabled` false.
12. **Searches** (Grep tool; each must find nothing):
    - in `frontend/app`, `frontend/components`, `frontend/lib`: `/activity`, `/contributors`, `repositories/new`, `/branch-overrides`, `/ai-usage`, `/sync-schedule`, `/merge`, `devhive_asked_`, `prisma`; and `prisma` in `frontend/package.json`
    - in `backend/app`: `turbovec`, `memory_vectors`, `can_merge`, `invalidate_turbovec`, `"memory.chat"`
    - in `frontend/app/styles` excluding `tokens.css`: a hex colour `#[0-9a-fA-F]{3,8}\b`
13. **Protected files**: `frontend\tsconfig.json` and `next-env.d.ts` equal the checkpoint copies (restore them from the checkpoint first if your own Next run changed them, then compare); `backend\devhive.db` and `frontend\prisma\ui.db` modification times equal the WP-00 record (a change to `devhive.db` caused by the owner's own server reloading is not a builder action: say so if the time changed and the owner's server was running).
14. **Clean-up**: stop your processes (by port), delete `.next-v01` and every `.next-wp-*` folder, and the `%TEMP%\devhive-wp-*` folders, after confirming the build log no longer needs their backups (if any WP is still open, keep its backup folder and say so).

## Acceptance criteria

All 14 checks recorded; every check passes, or the failing ones are listed with the WP that owns the fix.

## Build log

Append a "Final verification" section: one line per check with the result and numbers, then "Open items" (owner WP and what to fix), then "Owner actions" (rotate any key the owner pasted in chat earlier if not done; install Ollama when wanted, `03` 5.8; write `backend/data/intents/owner.tsv`; run `eval_repo.py --compare hint|rerank` and `measure_local.py summaries` on the real machine; run `npm install` once if WP-F12 could not update the lock file).
