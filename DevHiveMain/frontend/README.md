# DevHive Frontend — Installation Guide

Next.js 15 (App Router), React 19, and TypeScript web client (`http://127.0.0.1:3000`).  
All API requests proxy through Next server routes (`app/api/backend/[...path]`) to the DevHive backend/gateway.

## Prerequisites

- **Node.js 20+** and **npm**
- DevHive backend or API Gateway running (`http://127.0.0.1:8000` — see [`../backend/README.md`](../backend/README.md))

## Installation & Setup (PowerShell)

From `DevHiveMain\frontend`:

```powershell
npm.cmd install
Copy-Item .env.example .env
```

Edit `.env` and set a 32+ character `NEXT_SESSION_SECRET`:

```env
BACKEND_URL=http://127.0.0.1:8000
NEXT_SESSION_SECRET=replace-with-a-long-random-secret-at-least-32-characters
GITHUB_OAUTH_REDIRECT_URL=http://127.0.0.1:3000/api/github/callback
```

> **Note:** GitHub OAuth credentials (`DEVHIVE_GITHUB_CLIENT_ID`, `DEVHIVE_GITHUB_CLIENT_SECRET`) and AI provider keys belong in `DevHiveMain/backend/.env`, not here. `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` are optional.

## Run

```powershell
npm.cmd run dev
```

Open `http://127.0.0.1:3000`.

## Available Scripts

| Command | Purpose |
|---|---|
| `npm.cmd run dev` | Start Next.js dev server (`127.0.0.1:3000`) |
| `npm.cmd run build` | Production build |
| `npm.cmd run start` | Serve production build |
| `npm.cmd run typecheck` | Run `tsc --noEmit` |
| `npm.cmd run lint` | Run ESLint |

See [`DESIGN.md`](DESIGN.md) for UI tokens and [`../docs/WORKFLOW.md`](../docs/WORKFLOW.md) for frontend flow documentation.
