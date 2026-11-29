# WP-F05 Ask page

Phase 2, frontend lane. Depends on: WP-F03, WP-B04 (`uncited`), WP-B05 (`question_id`, `trace`, `coverage`, `/questions`). Can run in parallel with: F04, F06–F10 (at most three at once) and the backend lane. Size M.

## Goal

Ask is asking the code and checking the evidence. Move the scope tree into the drawer with Recent questions; remove the Ask header band; one line of AI state in the composer; a partial-index banner; under each answer a rating, Copy as Markdown, and a "How this was found" fold; a file pane opened by address with a History section; split the 360-line `MemoryWorkspace.tsx` into parts.

## Why

`03-architecture-and-plan.md` 2.3 (Ask). Four bands stacked above the first message (`01-frontend` F03); answers vanish on reload (F06); no direct "who changed this file" (F07); the file pane has no address and stays over other tabs (F09); answers on a partial index say nothing (V3); "why was this answer poor" has no answer (register addition 7).

## Files

May create (in `frontend/components/ask/`): `Conversation.tsx`, `Composer.tsx`, `DepthControl.tsx`, `AnswerActions.tsx`, `AnswerTrace.tsx`, `CoverageBanner.tsx`, `RecentQuestions.tsx`, `EvidencePane.tsx`, `useChatJob.ts`, `statusNote.ts`.

May edit: `components/ask/AskPage.tsx`, `components/common/FilePane.tsx`, `components/common/AnswerMarkdown.tsx`, `app/styles/pages/ask.css`.

May move and then delete: `components/MemoryWorkspace.tsx`, `components/KnowledgePane.tsx` (→ `components/ask/EvidencePane.tsx`), `components/ScopeTree.tsx` (→ `components/ask/ScopeTree.tsx`), `lib/scope.ts`, `lib/depth.ts`, `lib/panes.ts` may be read but stay where they are (do not edit them; they are shared).

Must not touch: `types.ts`, `lib/*` (except reading), `components/shell/*`, other pages, the backend. Define any extra type in your own files.

`FilePane` props are a contract other pages use (Guide imports it). Keep `{ repoId, branch, path, focus, onOpen, onClose }` and add only optional props.

Backups to `%TEMP%\devhive-wp-F05\backup\…`.

## Contracts

- Chat result (`Answer` in `types.ts`) now has `question_id`, `trace` (`Trace`), `coverage` (`Coverage`), and `llm_status` may be `uncited` or `workspace_off`; `llm_provider` may be `ollama`.
- `GET /repositories/{id}/questions?branch=&limit=20` → `{ questions: QuestionSummary[] }`; `PUT /questions/{id}/rating` `{ rating: 1 | -1 | 0 }`; `DELETE /questions/{id}`.
- `GET /repositories/{id}/file-review?branch=&path=` already returns `changes` (commits that touched the file: sha, author, message, committed_at, url) and `contributors` (`routes/memory.py:140-145`): use them for the file pane's History section; no new endpoint.
- Repository state from `useRepository()`; AI state from `useAi()`.

## Page

`AskPage` → `PageFrame page="ask" title={"Ask about " + repo.full_name} titleHidden documentTitle={["Ask", repo.full_name]} drawerLabel="Ask tools" defaultDrawerOpen wide`.

Drawer:
- `scope` "Where to look": `ScopeTree` (same behaviour and props as today: native checkboxes with indeterminate state, filter, "used in the last answer" markers, the arrow that opens a file). Drop its own close button when docked; overlay closing is the drawer's.
- `recent` "Recent questions": `RecentQuestions` lists `/questions` for this branch (newest first: question text, depth word, when). Selecting one fills the composer with its question, depth and scope and asks it (usually a cache hit). A small "Delete" per row (`aria-label="Delete question: {text}"`). Empty text from `03` 2.6. Reload the list after each answer.

Body (two panes at 900 px and wider with the existing resizable splitter between conversation and evidence; below 900 px the existing Conversation/Evidence switch):
- `Conversation`: exchanges as today (`MemoryWorkspace.tsx:288-322`), the empty state with the four examples, the busy and job states (`useChatJob.ts` holds the polling from `MemoryWorkspace.tsx:187-221` unchanged, including Cancel).
- Under each answer: the foot line (kind, counts, status note), then `AnswerActions`: "Show evidence" (as today), "Copy as Markdown" (question as a heading, the answer, and a "Sources" list of `path:start-end` and commit short shas; `navigator.clipboard`, toast on success, error toast "Could not copy."), and two toggle buttons "This helped" and "This did not help" (`aria-pressed`; `PUT /questions/{id}/rating` with 1, -1 or 0 when pressed again; hidden when `question_id` is null). Then `AnswerTrace`.
- `AnswerTrace` (`<details>`; summary "How this was found"): definition list of: Question type (`intent`) and how it was answered ("From the index, no AI" for show/history, "Saved answer" for cache, "{Provider} ({local ? 'on this machine' : 'outside AI'})" for ai); Where (scope or "whole repository", "{scope_files} files"); Search ("{candidates} pieces found, {windows} code windows kept from {folders_with_code} of {folders_in_scope} folders; best match {top_score}"); Extra search words (expansion, or "none"); Citations ("{valid} sources cited" plus ", {removed} invalid labels removed" or "no sources cited"); Coverage ("{indexed} of {eligible} files indexed" or "may not cover every file"); Cost ("{tokens} tokens, {llm_calls} AI calls, {duration_ms / 1000} s"). Missing trace (old cached answers): omit the fold.
- `CoverageBanner` above the composer when `coverage.partial` (from the latest answer, else from the scope tree's `coverage`): text from `03` 2.6 with a "Why" link to `/how-it-works#limits`. A `role="note"` box with a warning icon; not a live region.
- `Composer`: scope chips ("Searching" + chips, as today, `MemoryWorkspace.tsx:327-336`), the textarea (placeholder "Ask about the code… (Enter sends, Shift+Enter adds a line)"), `DepthControl` (unchanged behaviour, moved), the Ask button, and below one line: `useAi()`-based text: "Answers by {summary} ({your key | the workspace key})." / "AI answers are off: add a Groq or Gemini key on your Account page." (link) / when the last answer's status is `workspace_off`: "This workspace sends no code to outside AI.". The depth meaning line keeps only `{label}: {detail}` (no key hint).
- Status notes (`statusNote.ts`, from `MemoryWorkspace.tsx:26-39`) add: `uncited` → warn "This answer cites none of the evidence. Check it against the code on the right."; `workspace_off` → warn "This workspace sends no code to outside AI, so this is a summary of the code found."; `ok` with `llm_provider === "ollama"` → "Explained on this machine by the local model. Check it against the cited code."
- Delete the Ask header band (`ask__head`, `MemoryWorkspace.tsx:265-277`) and the "Where to look" button on wide screens (below 1100 px the header drawer toggle opens the drawer; keep a "Where to look ({n})" chip in the composer that opens the drawer at `scope` by pushing `?panel=scope`).
- File pane by address (already in `AskPage` from WP-F03): `FilePane` gains a "History" section under the code: "Changed in {n} commits" and up to 6 rows (short sha link to GitHub, title, author, date) from `changes`, and "People" from `contributors` (name and count). Keep notes as they are; the "Add note" button is disabled with the reason "You need permission to write notes" when `access.write_tcc` is false (pass a new optional prop `canWriteNotes`). Rename visible "thoughts" to "notes" in this pane.
- `?scope=a,b` in the address (from Guide's "Ask about this folder"): read once on mount and set the scope (normalised with `lib/scope.normalize`), then remove the parameter with `router.replace`.
- Keep: conversation reset on branch change, citation chips that flash the evidence card, focus on the newest answer, announcements, the Very-high job flow.

## CSS

Only `app/styles/pages/ask.css` (it already holds the moved Ask, insight and file-pane rules). Delete `.ask__head*`, `.ask__scope` layout rules that the drawer replaces, `.ask--drawer`, `.ask__backdrop`, `.main-area--fill`, `.memory-main` if unused (check with `rg`). The Ask body fills the height below the context bar: `height: calc(100dvh - var(--header-h) - var(--context-h))` at 900 px and wider; below 900 px the page scrolls normally and the composer stays at the bottom of the conversation pane (measure at 390 × 844: the composer must be reachable without sideways scroll). Breakpoints only 760, 900, 1100.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f05"; npx next build
```

Servers: backend `journey_backend.py --port 8125 --db $env:TEMP\devhive-wp-F05\api.db`; Next on 3125 (`NEXT_DIST_DIR=.next-wp-f05`, `BACKEND_URL=http://127.0.0.1:8125`, own session secret, temp `ui.db`, `npx prisma migrate deploy`). The journey backend has no AI keys, so answers are extractive or no-AI; to see a model answer and the "on this machine" text, start `..\backend\scripts\fake_ollama.py --port 11525` and add to the backend's environment before starting it: `DEVHIVE_OLLAMA_URL=http://127.0.0.1:11525`, `DEVHIVE_OLLAMA_MODEL=fake-model:latest`, `DEVHIVE_LOCAL_TASKS=answer_low,answer_medium` (requires WP-B07; if it is not logged as done, skip this check and record it).

Check by keyboard and at 1440, 1024 and 390 px: drawer open by default at 1440; the scope tree works as before; ask a question; the answer has rating buttons, Copy as Markdown and the trace fold; rate it, reload the page, and see the rating and the question in Recent questions; select it and get the saved answer; open a file from the evidence: the address has `?file=`, Back closes the pane; the pane shows History; on a partial index (sync with the fake's default settings, or use `max_index_files`) the banner shows. Run `AUDIT_URL=http://127.0.0.1:3125 node scripts/ui-audit/smoke.mjs`. Stop your servers, delete `.next-wp-f05`, restore `tsconfig.json` and `next-env.d.ts` from the checkpoint.

## Acceptance criteria

- `MemoryWorkspace.tsx`, `KnowledgePane.tsx` and `components/ScopeTree.tsx` no longer exist; no file in `components/ask/` is longer than 250 lines.
- `rg -n "ask__head|/auth/ai\"" frontend/components/ask` finds nothing (AI state comes from `useAi`).
- `rg -n "devhive_asked_|onAsked" frontend/components/ask` finds nothing (the server's `asked_any` replaces the old tick; WP-F04 removes the reader on Overview).
- `tsc` clean in your files; build succeeds or the log names the other WP's file; smoke passes.

## Ports and dist dir

Next 3125, backend 8125, fake Ollama 11525, `NEXT_DIST_DIR=.next-wp-f05`, temp `%TEMP%\devhive-wp-F05`.

## Build log

Append your section, including the line counts of the new files and the result of the 390 px check.
