# WP-F10 How it works page

Phase 2, frontend lane. Depends on: WP-F03. Can run in parallel with: F04–F09 (at most three at once). Size S.

## Goal

A static page that explains how DevHive itself works: the five-line model, four diagrams (Sync, Ask, Access control, Repository map) built from React and inline SVG with no new dependency, what leaves the machine, the limits, and what DevHive keeps about you. Each diagram has an equivalent text list for screen readers and for reading.

## Why

Owner requirement 6 (a workflow people can read). `03-architecture-and-plan.md` 2.3 (How it works) and 6.2 (the diagrams; `docs/WORKFLOW.md` by WP-D01 uses the same content as Mermaid).

## Files

May create: `frontend/components/how/Flow.tsx`, `RepoMap.tsx`, `content.ts`.

May edit: `frontend/components/how/HowPage.tsx`, `frontend/app/styles/pages/how.css`.

Must not touch: everything else. No new npm package (no Mermaid, no diagram library).

Backups to `%TEMP%\devhive-wp-F10\backup\…`.

## Components

```tsx
export type FlowStep = { id: string; label: string; detail?: string;
  branch?: { question: string; yes: string; no: string } };   // a decision: yes/no outcomes in words
export default function Flow({ id, title, steps }: { id: string; title: string; steps: FlowStep[] }): JSX.Element;
```

Renders `<figure aria-labelledby={id + "-title"}>` with `<figcaption id=…>` = title, and an `<ol className="flow">` of steps. Each step is a box (surface, `--line` border, `--radius`); between boxes a 24 px inline SVG down-arrow (`aria-hidden="true"`, `stroke="currentColor"`, colour `--muted`). A decision step shows its question in bold and two short lines "If yes: …" and "If no: …" inside the box. The list itself is the accessible version (no separate hidden list needed); the arrows are decoration.

```tsx
export default function RepoMap(): JSX.Element;
```

An inline SVG (`viewBox="0 0 960 420"`, `width="100%"`, `role="img"`, `aria-labelledby` a title and a description) with four labelled columns: Browser (the six pages), Next server (`/api/backend` proxy, `/api/session`, `/api/github`), FastAPI (routes; permissions; sync: `sync_jobs`, `syncing`, `indexing`, `summaries`; ask: `routes/memory`, `query`, `intent_model`, `expand`, `retrieval`, `rag`, `rerank`, `llm`, `router`, `providers`, `local_models`), and Data and services (SQLite or Postgres, GitHub, Groq, Gemini, Ollama). Boxes use `fill="var(--surface)"`, `stroke="var(--line-strong)"`; text `fill="var(--ink)"`, 13 px IBM Plex Mono for module names and 14 px Sans for headings; connectors `stroke="var(--muted)"` with arrowheads (`<marker>`). Below the SVG, a `<table>` (caption "Repository map as a table") listing each part, what it does in one line, and its folder; this table is the accessible equivalent. At 760 px and below the SVG is hidden (`display: none`) and only the table shows.

## Content (`content.ts`, exact text)

Section ids: `model`, `sync`, `ask`, `access`, `map`, `data`, `limits`, `you`.

- `model` "DevHive in five lines": the five numbered lines from `03-architecture-and-plan.md` 1.2 ("In", "Sync", "Ask", "Out", "Guard").
- `sync` "How a sync works", steps:
  1. "You press Sync, or it is Sunday 02:00 India time" (weekly).
  2. decision "Is this branch already syncing?" yes "DevHive says so and does nothing" no "the sync starts".
  3. "Read new commits from GitHub, with their file lists and diffs."
  4. "Turn each new commit into a searchable fingerprint."
  5. decision "Did the newest commit change?" yes "re-read the files" no "keep the index as it is".
  6. "Pick up to 400 code files (the limit is configurable). Larger repositories are indexed in part, and DevHive says how much."
  7. "Cut each file into pieces of about 25 lines and find the functions and classes."
  8. "Fingerprint new pieces; reuse unchanged ones."
  9. "Score how central each file is; write short file and folder summaries and a reading guide."
  10. "Record the result: when, how many files of how many, and any error."
  11. "Afterwards, if allowed, an AI model rewrites the summaries in plain language."
- `ask` "How a question is answered", steps:
  1. "You ask, choosing where to look (folders) and how detailed (Brief to Deepest)."
  2. decision "May you read this repository?" yes "continue" no "DevHive answers as if it does not exist".
  3. decision "Was the same question answered on the same commit?" yes "show the saved answer" no "continue".
  4. "Read the question: show me, history, overview, or explain."
  5. "Search by keywords and by meaning, only inside the folders you chose."
  6. "Keep the best code windows per folder, within the budget of the detail level."
  7. "Add the commits, notes and people around that code."
  8. decision "A simple show-me or who-changed question at Brief or Balanced?" yes "answer straight from the index, no AI" no "ask an AI model: a local one first if enabled, then Groq or Gemini".
  9. "Check that the answer cites the evidence; say so when it does not."
  10. "Show the answer, the evidence, and How this was found; save it to your recent questions."
- `access` "Who can see what", steps:
  1. decision "Signed in?" yes "continue" no "go to sign in".
  2. decision "Owner or member of the workspace?" yes "continue" no "the workspace does not exist for you".
  3. decision "Limited to some repositories, and this is not one of them?" yes "the repository does not exist for you" no "continue".
  4. decision "Does your role allow this action on this branch?" yes "allowed" no "refused, and the refusal is recorded in the audit log".
  5. "Roles: Owner (everything), Admin, Member and Viewer by default; owners can make their own roles. DevHive never changes anything on GitHub."
- `map` "The code": `<RepoMap />`.
- `data` "What leaves this machine": "When an AI model answers, the selected code excerpts, commit messages and notes for that question are sent to the provider that answers (Groq or Gemini), unless a local model answers. After a sync, the most important files' excerpts may be sent to write summaries. A workspace owner can turn off both on the Overview page. Keys are stored encrypted and never shown again. DevHive sends nothing to GitHub except reading requests."
- `limits` "Limits": "The index is a copy of part of the branch: by default up to 400 code files, and only text files under the size limit. DevHive tells you when the index is partial. It is refreshed when you sync and every Sunday, not live. Answers can be wrong: check them against the cited code."
- `you` "What DevHive keeps about you": "Your recent questions on each branch, so you can reopen them. Only you can see them; you can delete them; they are deleted after 90 days. Ratings you give an answer. A record of security events such as sign-ins."

## Page

`HowPage` → `PageFrame page="how" title="How it works" documentTitle={["How it works"]} drawerLabel="Contents" defaultDrawerOpen`, drawer section `contents` "Contents" with links to each section id (focus moves to the section `h2`). Body: the sections in order; text at reading size (16/1.65, 70ch). The page makes no API request.

## CSS

Only `app/styles/pages/how.css`. Breakpoints only 760, 900, 1100. Check both themes: every SVG colour is a token.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
npx tsc --noEmit
$env:NEXT_DIST_DIR = ".next-wp-f10"; npx next build
```

Servers on 3130/8130 (as in WP-F03 with your ports). Check in light and dark at 1440 and 390 px: diagrams readable, no sideways scroll, the table replaces the SVG at 390 px, contents links move focus. Run `AUDIT_URL=http://127.0.0.1:3130 node scripts/ui-audit/smoke.mjs`. Stop servers, delete the dist dir, restore the two Next files from the checkpoint.

## Acceptance criteria

- `rg -n "#[0-9a-fA-F]{3,8}\b" frontend/components/how frontend/app/styles/pages/how.css` finds nothing.
- `package.json` unchanged.
- `tsc` clean in your files; build succeeds or the log names the other WP's file; smoke passes.

## Ports and dist dir

Next 3130, backend 8130, `NEXT_DIST_DIR=.next-wp-f10`, temp `%TEMP%\devhive-wp-F10`.

## Build log

Append your section.
