# DevHive documentation

Start with the project guide, then read the workflow guide for the flow you care about.

| Document | Read it when |
|---|---|
| [../PROJECT_GUIDE.md](../PROJECT_GUIDE.md) | You are new. What DevHive is, how to run it, how to test it, where settings live. |
| [WORKFLOW.md](WORKFLOW.md) | You are reading the code. Sync, ask, explain runs (Deepest and the Guide walkthrough) and access control step by step, with diagrams, a map of every file, and a "where do I look when" table. |
| [../backend/ARCHITECTURE.md](../backend/ARCHITECTURE.md) | You are changing the backend. Modules, routes, data model, permission model, index version, explain runs (the durable worker), the provider router. |
| [../backend/README.md](../backend/README.md) | You are setting up or running the backend. Every setting, explain runs (limits, free-tier waits, the server log, restarts), local models (an owner guide for Ollama and the intent head), what leaves the machine, data retention. |
| [../frontend/README.md](../frontend/README.md) | You are running or changing the frontend. Routes, folders (including the explain-run components), a second instance, the session cookie, the audit scripts and the `--fake-ai` stand-in. |
| [../frontend/DESIGN.md](../frontend/DESIGN.md) | You are changing a style or a page. Tokens, type, spacing, the shell, CSS ownership, the logo. |
| [../UI_AUDIT.md](../UI_AUDIT.md) | You want the measured accessibility numbers and how to re-run the audit. |
| [redesign/](redesign/) | You want to know why the interface and the backend look the way they do. The brief, the analyses, the plan and the build log of the 2026-11 redesign. |
| [history/](history/) | You want an old plan. These are kept for reference and are not current. |

If a document and the code disagree, the code is right. Please fix the document.

Redesign folder, in reading order: [00-brief.md](redesign/00-brief.md), the three `01-*` analyses, [02-improvement-register.md](redesign/02-improvement-register.md), [03-architecture-and-plan.md](redesign/03-architecture-and-plan.md), [04-build-log.md](redesign/04-build-log.md). The `work-packages/` folder holds the instructions each builder was given.
