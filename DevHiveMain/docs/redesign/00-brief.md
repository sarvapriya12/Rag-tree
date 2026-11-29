# DevHive redesign: shared brief

Everyone working on this redesign (analysts, planner, builders) reads this first. It is the single statement of what the owner asked for, what already exists, and the rules of the road. Date: 2026-11-22.

## 1. What the owner asked for (verbatim intent)

Think like a very senior software architect. Then:

1. **Identify what the project does and where it lacks.**
2. **Find where small local models can help** (and build them: "make small models and code").
3. **Improve the UI, navigation and whole UX** with a **minimalist** approach for the whole project.
4. **Theme: cyan-green and white.** **The logo is a tree.**
5. **Information architecture:** *features* live in a **navigation drawer**; *pages* live in the **header nav**. Each page can have its own features. **Each page represents one unique part of the project.** Understand where each thing is important and put it there.
6. **Create a workflow** (diagrams and a readable walkthrough) so people can understand the code better.
7. Process: Sonnet analyses the code, the same Sonnet finds what to improve (what to remove, replace, add, merge or group), Opus plans the whole thing, Sonnet executes it. The owner has pre-approved all recommended steps: do not stop to ask permission.

## 2. What DevHive is (as last verified; **verify against the code, this may have drifted**)

A workspace that remembers why code changed. People sign in (GitHub OAuth, Google via Supabase, or email and password), create a *workspace* (project), link GitHub repositories, and ask plain-English questions. The backend syncs a branch (commits and code), cuts files into chunks, embeds them, stores them, and answers questions with cited code, commits and authors.

- **Backend:** FastAPI (Python), SQLAlchemy, SQLite locally (Postgres/Supabase optional). `DevHiveMain/backend/app/`. About 9,000 lines plus about 3,700 lines of tests (227 tests last counted).
- **Frontend:** Next.js 15 (app router) and React 19, Prisma only for browser sessions. `DevHiveMain/frontend/`. About 4,000 lines. A Next route proxies the browser to the backend with the session token.
- **Retrieval:** MiniLM-L6 (384-d) embeddings plus BM25, fused with reciprocal rank fusion; scope (folders) decides *where* knowledge comes from, depth (Low/Medium/High/Very high) decides *quality only*; per-folder token budgets; small-to-big context windows. Index version `semantic-v6`.
- **LLM layer:** a router over Groq and Gemini (`providers.py`, `router.py`), answer cache, usage meter, query understanding by rules (`query.py`: show/history/overview/flow/explain), no-AI answers for simple "show" and "history" questions (`answers.py`), optional cross-encoder rerank (`rerank.py`, off by default), code-derived and optional model-written summaries (`summaries.py`).
- **People and roles:** add people by GitHub username; roles Owner/Admin/Member/Viewer; per-repository limits; guarded in `permissions.py`.
- **UI today:** route-based app under `frontend/app/(app)/`: `/` (welcome/redirect), `/w/[projectId]` (repos and getting started), `/w/[projectId]/people`, `/w/[projectId]/settings`, `/w/[projectId]/r/[repoId]?tab=ask|guide|history`, `/account`. Components in `frontend/components/{shell,project,repo}`. Shared state in `frontend/lib/`.
- **Design rules already in force** (`frontend/DESIGN.md`, `UI_AUDIT.md`): measured accessibility (WCAG 2.2: targets at least 24px, text contrast 4.5:1, nothing under 12px), IBM Plex Sans and Mono self-hosted, light and dark themes driven by `data-theme` tokens in `app/globals.css`. The current accent is blue.
- **Known state:** all of this work is **uncommitted** in the working tree. Nothing is pushed. The older docs (`PROJECT_GUIDE.md`, `backend/ARCHITECTURE.md`) are partly stale.
- **Measured scale limits** (synthetic test): every question loads and ranks every in-scope chunk in Python; fine to a few thousand chunks, about 1.5 s per question at 20,000 chunks, first question after a sync much slower; TurboVec only trims later steps because exact cosine is computed first (`rag.py`).

## 3. The machine

Windows 11, RTX 4050 Laptop GPU (6 GB), 16 GB RAM, i5-13420H. **Ollama is not installed.** A local model has to fit in about 5 GB of VRAM or run on CPU. Treat any speed claim as an estimate until measured.

## 4. Rules of the road

- **Secrets:** never print, copy into docs or commit any key, token or `.env` value. Never read `backend/.env` or `frontend/.env` to quote them. Names of variables are fine.
- **Data:** never touch `backend/devhive.db` or `frontend/prisma/ui.db`. Tests and checks use a throwaway database in the system temp folder.
- **The owner's own dev servers** may be running on ports 3000 (Next) and 8000 (uvicorn, `--reload`). Do not stop them. Run your own on other ports (3010, 8010 and up) and give a second Next instance its own `NEXT_DIST_DIR`. Delete that folder afterwards. `tsconfig.json` and `next-env.d.ts` are rewritten by Next when it runs with a custom dist dir: leave them alone, and if a run changed them, copy them back from the checkpoint folder `D:\otherAndGames\SIDE PROJECTS\DevHive-checkpoint-2026-11-22-before-redesign\frontend\`. **Never `git checkout --` them (or any file): most of the tree differs from the last commit, so that would throw away the owner's uncommitted work.**
- **Git:** do not commit, push, stash, reset or rebase. Do not delete files you did not create unless the plan says so.
- **Backend tests:** `cd DevHiveMain/backend; .venv/Scripts/python.exe -m unittest discover -s tests` (about 2 to 3 minutes). Tests patch `app.providers.httpx.post`, not `app.llm.httpx.post`. Shell heredocs mangle backslashes and long quotes on this machine: for multi-line edits use the Write and Edit tools or a small script file in the scratchpad.
- **Frontend checks:** `cd DevHiveMain/frontend; npx tsc --noEmit`. A stale `.next/types` from the owner's dev server can produce errors that are not code errors. UI measurement tools are in `frontend/scripts/ui-audit/` (`measure.mjs`, `summarize.mjs`, `journey.mjs`, `theme-check.mjs`); `playwright-core` must be installed outside the project.
- **Style:** write code that reads like its neighbours: same comment density, naming and idiom. Docs are plain English for a mixed audience, short sentences, no hype words, no marketing.
- **Honesty:** state what was verified and what was not. Do not invent numbers. Cite `path:line` for claims about code.
- **Output:** write the full document to the file you were given and keep your final chat message short (it enters the coordinator's context): the file path, five to ten lines of headline findings, and anything blocking.

## 5. Where the artifacts go

`DevHiveMain/docs/redesign/`
- `00-brief.md` (this file)
- `01-backend-ai-analysis.md`, `01-frontend-ux-analysis.md`, `01-platform-product-analysis.md` (Sonnet analysts)
- `02-improvement-register.md` (Sonnet: keep, remove, replace, add, merge; local-model opportunities)
- `03-architecture-and-plan.md` (Opus: target design and work packages)
- `04-build-log.md` (what each builder did and verified)
