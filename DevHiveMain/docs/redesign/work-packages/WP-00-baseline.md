# WP-00 Baseline

Phase 0. Depends on: nothing. Runs alone. Size S.

## Goal

Record the state of the project before any builder changes code, and create the build log every later WP appends to.

## Why

Nothing is committed. Later WPs and the final verification (WP-V01) compare against these numbers: test count, type-check result, the two protected database files, and the two Next config files that Next rewrites.

## Files

- Create: `DevHiveMain/docs/redesign/04-build-log.md`.
- Edit: nothing else. Read-only on all code and config. Do not open `backend/.env`, `frontend/.env`, `backend/devhive.db` or `frontend/prisma/ui.db` (reading their modification time is fine).

## Steps

1. `git status --short` from `D:\otherAndGames\SIDE PROJECTS\Rag orchestrator` and save the output to `%TEMP%\devhive-wp-00\git-status-before.txt` (create the folder).
2. Run the backend suite with an in-memory import database (the tests otherwise open the owner's database at import, `backend/app/main.py:87`):
   ```powershell
   Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
   $env:DEVHIVE_DATABASE_URL = "sqlite://"
   .venv\Scripts\python.exe -m unittest discover -s tests 2>&1 | Tee-Object "$env:TEMP\devhive-wp-00\tests.txt"
   ```
   Record the number of tests, failures, errors and skips (last lines of the output).
3. Type check:
   ```powershell
   Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
   npx tsc --noEmit 2>&1 | Tee-Object "$env:TEMP\devhive-wp-00\tsc.txt"
   ```
   Errors whose path starts with `.next` come from the owner's dev server output and are not code errors; count them separately.
4. Record modification times (`(Get-Item <path>).LastWriteTimeUtc.ToString("o")`) of `backend\devhive.db` and `frontend\prisma\ui.db`. If a file does not exist, write "absent".
5. Compare `frontend\tsconfig.json` and `frontend\next-env.d.ts` with the copies in `D:\otherAndGames\SIDE PROJECTS\DevHive-checkpoint-2026-11-22-before-redesign\frontend\` (`Compare-Object (Get-Content a) (Get-Content b)`). They must be equal; if not, record the difference and stop (tell the coordinator).
6. List which of ports 3000, 8000, 3010, 8010, 8011, 3123-3132, 8101-8142 are in use (`Get-NetTCPConnection -State Listen`). Only report; stop nothing.
7. Write `04-build-log.md` with the template below.

## The build log template (create exactly this, filled in)

```markdown
# 04 Build log

Every WP appends one section at the end of this file, in the format shown in "Entry format". Never edit another WP's section.

## Baseline (WP-00) — <date>

- git status lines: <n> (saved at %TEMP%\devhive-wp-00\git-status-before.txt)
- Backend tests: <n> run, <f> failures, <e> errors, <s> skipped (command: unittest discover with DEVHIVE_DATABASE_URL=sqlite://)
- tsc: <n> errors in code files, <m> errors under .next*/types
- backend/devhive.db LastWriteTimeUtc: <value>
- frontend/prisma/ui.db LastWriteTimeUtc: <value>
- tsconfig.json and next-env.d.ts equal to the checkpoint copies: yes | no (<detail>)
- Ports in use: <list>

## Entry format

## WP-<ID> <name> — <date>
- Status: done | partial (<why>)
- Files created: …
- Files edited: …
- Files deleted: …
- Backups: %TEMP%\devhive-wp-<ID>\backup
- Backend tests: <command> → <n> run, <result>. New tests: <names>
- Frontend checks: tsc <result>; next build <result>; other checks <result>
- Deviations from the WP file (with reasons): …
- Notes for other WPs (changes needed in files this WP does not own): …
- UNVERIFIED: …
```

## Acceptance criteria

- `04-build-log.md` exists with every field filled.
- No file other than `04-build-log.md` changed (`git status --short` output identical to step 1 except the new file).

## Ports and dist dir

None. No server is started.

## Build log

Your section is the "Baseline" section above.
