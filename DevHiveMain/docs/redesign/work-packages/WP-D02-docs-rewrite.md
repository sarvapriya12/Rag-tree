# WP-D02 Rewrite the stale docs

Phase 3, docs lane, last before verification. Depends on: every code WP (B01-B13, F01-F12) and WP-D01. Runs alone. Size M.

## Goal

Make every project document match the code after the redesign: short, correct, linked to `docs/WORKFLOW.md` for the detail.

## Why

`01-platform` section 6 lists stale lines in `PROJECT_GUIDE.md`, `backend/ARCHITECTURE.md`, `backend/README.md` and `frontend/README.md`; `01-frontend` F22 lists `DESIGN.md` and `UI_AUDIT.md`; `01-backend` says `plan.md` is outdated.

## Files

May edit: `DevHiveMain/PROJECT_GUIDE.md`, `DevHiveMain/backend/ARCHITECTURE.md`, `DevHiveMain/backend/README.md`, `DevHiveMain/frontend/README.md`, `DevHiveMain/frontend/DESIGN.md`, `DevHiveMain/UI_AUDIT.md`.

May move: `D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\plan.md` → `DevHiveMain/docs/history/plan-v2-2026-11.md`, with this first line added: "Historical. Superseded by `docs/redesign/03-architecture-and-plan.md` (2026-11-22)." Delete the original after the copy is written.

Must not touch: code, `docs/WORKFLOW.md` (WP-D01), `docs/redesign/*` except your build-log section.

Backups to `%TEMP%\devhive-wp-D02\backup\…` (all six files and `plan.md`).

## What each document becomes

- `PROJECT_GUIDE.md` (aim for under 250 lines): what DevHive is (the paragraph from `02` section 1); the six pages and the drawer idea; how to run (backend: venv, `uvicorn app.main:app --reload`; frontend: `npm run dev`; ports 8000 and 3000); how to test (the commands in `03` 7.5 with `DEVHIVE_DATABASE_URL=sqlite://`; `npx tsc --noEmit`; the UI audit scripts); configuration (names only, grouped, from `backend/.env.example` and `frontend/.env.example`); links to `docs/WORKFLOW.md` for flows and the code map. Drop Part 2 ("Who did what") only if it describes components that no longer exist; otherwise update it to the new folders.
- `backend/ARCHITECTURE.md`: modules and their one-line jobs (as in WORKFLOW section 7), routes per file, the data model groups, the permission model (owner, roles, per-repository limits, `manage_members`; fix the stale "only the owner manages people" and "per-repository grants are no longer part of authorization", `01-platform` 6), index version `semantic-v6`, the provider router with Groq, Gemini and Ollama, and "one uvicorn worker" (in-process locks, buckets, jobs and caches).
- `backend/README.md`: setup, every environment variable with one line (names only), "Local models" with the owner guide from `03` section 5.8 (verbatim steps), measurement commands from `03` 5.6, what leaves the machine (Groq, Gemini, the background summary pass, the workspace switch), single-worker note, chunks of about 25 lines (not 60). Remove every TurboVec and pgvector mention.
- `frontend/README.md`: routes (03 2.7 "new" column), folders, how to run a second instance (`NEXT_DIST_DIR`, a port other than 3000, restore `tsconfig.json`/`next-env.d.ts` from a clean copy afterwards), no Prisma (WP-F12), session cookie, the audit scripts.
- `frontend/DESIGN.md`: the token tables from `03` 3.1 (both themes) and the rules (text on accent-soft uses accent-ink; lines never mark a control; success never by colour alone; dark primary button is bright with dark text), type scale, spacing, the three breakpoints, the shell (two rows, drawer rules from `03` 2.2), the CSS file ownership table from `03` 3.7, the tree logo and where it appears, "every page uses PageFrame", "one h1 per page", titles.
- `UI_AUDIT.md`: the numbers from WP-F11 and, after it runs, WP-V01 (light and dark: targets, contrast, overflow, text size per viewport), the commands, the date; remove statements about the blue theme and deleted screens (`01-frontend` F22 lines 85, 114, 120).

## Checks

- For each stale line listed in `01-platform-product-analysis.md` section 6 and `01-frontend-ux-analysis.md` F22, confirm it is fixed or gone; list them in the build log as "line → fixed / removed".
- No secret values; no `.env` contents.
- Links between documents resolve (relative paths exist).

## Acceptance criteria

- Every listed stale statement is fixed or removed (the build log has the list).
- `rg -n -i "turbovec|pgvector|memory_vectors|Workspace.tsx|GroqSettings|FileReview.tsx|semantic-v5|Contributor\"|Maintainer\"" DevHiveMain --glob "*.md" --glob "!docs/redesign/**" --glob "!docs/history/**"` finds nothing.
- `plan.md` is in `docs/history/` with the superseded line, and no longer in the repository root.

## Ports and dist dir

None.

## Build log

Append your section with the stale-line checklist.
