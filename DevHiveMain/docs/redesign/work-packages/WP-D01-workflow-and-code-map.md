# WP-D01 WORKFLOW.md and the code map

Phase 3, docs lane. Depends on: WP-B11 and WP-F10 (the code and the in-app page it describes exist). Can run in parallel with: B12, B13, F11, F12. Size S.

## Goal

One readable document that lets a new person understand how DevHive works and where to look in the code: `DevHiveMain/docs/WORKFLOW.md`, with Mermaid diagrams (GitHub renders them) and plain walkthroughs that name the real functions.

## Why

Owner requirement 6. The existing guides are partly stale (`01-platform` section 6); the in-app How it works page (WP-F10) is for users, this is for people reading the code.

## Files

May create: `DevHiveMain/docs/WORKFLOW.md`.

Must not touch: anything else (WP-D02 rewrites the other docs and links to this one).

## Rules

- Plain English, short sentences, no marketing words; for a mixed audience. Every claim about code names a file and function (`path:function`, or `path:line` when you read the line). Read the code to confirm each function exists with the name you write; mark anything you could not confirm UNVERIFIED.
- No secrets, no values from `.env`; variable names are fine.

## Contents (in this order)

1. **What DevHive is**: the paragraph from `docs/redesign/02-improvement-register.md` section 1 (adapt "must say so" to "says so").
2. **The model in five lines**: from `docs/redesign/03-architecture-and-plan.md` 1.2.
3. **Sync**: the Mermaid diagram from `03` section 6.2, then a walkthrough: who starts it (`routes/repositories.sync_repository`, `scheduler.run_due_sync`), the slot and status (`sync_jobs.run_sync`, table `branch_sync_status`), commits (`syncing.sync_branch`), files (`indexing.index_branch_files`, `indexing._select_files`, `chunking.chunk_source`, `chunking.definitions`), embeddings and reuse (`rag.embed_many`), importance and summaries (`summaries.py`), coverage (`sync_jobs.coverage_for`), the background summary pass (`summaries.schedule_upgrade`, `summaries.upgrade`), and what each table holds.
4. **Ask**: the diagram, then the walkthrough from `routes/memory.answer_question`: cache (`answer_cache`), understanding (`query.understand`, `query.classify`, `query.skips_ai`, `intent_model.judge`), budget (`retrieval.resolve_profile`, `router.Plan.budget_tpm`), search text (`expand.expand`, `query.rewrite`), retrieval (`retrieval.retrieve_evidence`, `rag.hybrid_rank`, `rerank.rerank`), history and notes (`routes/memory.branch_history`, `file_review_data`), no-AI answers (`answers.show_answer`, `answers.history_answer`), the model (`llm.explain`, `router.Plan.ask`, `providers.call`), citation check (`llm._check_citations`), the trace and the question log (`routes/questions.build_trace`, `record_question`). Explain scope (where knowledge comes from) versus depth (quality only; every depth covers every folder in scope).
5. **Access control**: the diagram, then `permissions.project_for`, `repository_for`, `repo_limit`, `effective_bits`, `require_permission`, `require_scope_within`, `require_can_change`; roles and default permissions (`permissions.DEFAULT_ROLES`); what Viewers can and cannot do; the audit log (denials and security events).
6. **Local models**: a table of the four parts from `03` section 5.1, how each plugs in (`router.routes_for`, `local_models.health`, `expand.py`, `rerank.py`, `intent_model.py`), that all are off by default, and a pointer to `backend/README.md` for setup (WP-D02 puts the Ollama guide there).
7. **Repository map**: the Mermaid diagram from `03` 6.2 and a table: folder or file, what it does, one line each, for every module in `backend/app/` and `backend/app/routes/`, the frontend folders `app/`, `components/{shell,common,overview,ask,guide,history,people,account,how}`, `lib/`, `scripts/ui-audit/`.
8. **Where do I look when…**: at least 20 rows, starting from the 12 in `03` 6.3, adding at least: a page title is wrong (`lib/title.ts`, `PageFrame`), the drawer does not remember its state (`lib/drawer.tsx`), a permission is denied unexpectedly (audit log, `effective_bits` and branch overrides), the weekly sync uses whose token (`scheduler.refresh_selected_branches`), answers are slow after a sync (feature cache in `rag.py`), the daily AI cap (`usage.over_cap`, `DEVHIVE_WORKSPACE_DAILY_TOKENS`), a key could not be read (`router.resolve_key`), tests touch a real database (`DEVHIVE_DATABASE_URL=sqlite://`), theme flashes on load (`lib/theme-boot.ts`).
9. **Tables by group**: identity, workspace, repositories, per branch, operations (from `01-platform` section 2, updated with `branch_sync_status`, `question_log`, `workspace_settings`, `users.email_verified`, and without the removed `memory_vectors`).
10. **Glossary**: workspace, repository, branch, sync, index, coverage, chunk, scope, depth, evidence, citation, trace, note, role, repository limit, local model.

## Acceptance criteria

- Every function name in the document exists (spot-check at least 20 with the Grep tool; list them in the build log).
- The four Mermaid blocks render on GitHub's syntax (each starts with `flowchart`; labels with special characters are quoted).
- At least 20 rows in "Where do I look when…".

## Ports and dist dir

None.

## Build log

Append your section with the list of spot-checked names.
