# DevHive Backend — Installation Guide

FastAPI core service, RAG retrieval engine, GitHub sync pipeline, and CCTB store (`http://127.0.0.1:8000`).

## Prerequisites

- **Python 3.10+**

## Installation & Setup (PowerShell)

From `DevHiveMain\backend`:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
```

Install either the semantic bundle (recommended; includes Postgres/psycopg, NumPy, and `sentence-transformers`) or the minimal base dependencies:

```powershell
# Recommended (full hybrid/semantic search + Postgres support)
.\.venv\Scripts\python.exe -m pip install -r requirements-semantic.txt

# Minimal (lexical search + SQLite only)
# .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create your environment config:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and configure at minimum:

| Variable | Description |
|---|---|
| `DEVHIVE_SECRET` | **Required.** Random secret (32+ chars) used to encrypt stored tokens and keys |
| `DEVHIVE_DATABASE_URL` | Database URL (`sqlite:///./devhive.db` by default, or Postgres DSN) |
| `DEVHIVE_SITE_URL` | Frontend origin (`http://127.0.0.1:3000`) |
| `DEVHIVE_GROQ_API_KEY` / `DEVHIVE_GEMINI_API_KEY` / `DEVHIVE_NVIDIA_API_KEY` | Workspace-wide AI provider keys (optional; users can also add personal keys on `/account`) |
| `DEVHIVE_GITHUB_CLIENT_ID`, `DEVHIVE_GITHUB_CLIENT_SECRET` | Optional GitHub OAuth App credentials (callback `<site>/api/github/callback`) |

## Run Standalone Server

Run with a single worker (`--workers > 1` is unsupported because in-process locks, explain threads, and caches live in memory):

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Verify startup:
- Health check: `http://127.0.0.1:8000/health`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

> To run the full 5-service microservice mesh (`:8000`–`:8004`) together with the Next.js frontend instead of standalone mode, run `.\scripts\start-dev.ps1` from the repository root.

See [`ARCHITECTURE.md`](ARCHITECTURE.md) and [`../docs/WORKFLOW.md`](../docs/WORKFLOW.md) for detailed backend design notes.
