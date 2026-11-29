# DevHive — Codebase & Decision Memory Platform

**DevHive keeps the architecture, engineering reasoning, and business impact behind every line of code permanently searchable.**

Modern engineering teams ship thousands of AI-assisted commits and rotate developers faster than documentation can keep up. Reading code only reveals *what* currently runs — never *why* a threshold was chosen, *who* designed the failover, or *what business metric* improved. DevHive solves this by uniting read-only GitHub indexing, depth-tiered cited Q&A, a floating Python desktop Git/CCTB companion (**DevHive Mini**), and an interactive chronological **CCTB Timeline** (*Code Changes, Thoughts & Business Effect*).

---

## Product Demo Video

> **Full HD 16:9 Showcase (`01:05` · Native `60fps` · Narrated, Soundtrack & Captioned)**  
> Click the animated highlight reel below to open the full 1080p 60fps video with voiceover & soundtrack:

[![DevHive Showcase Preview — Click to watch full 1080p 60fps demo](results/DevHive_Preview.gif)](results/DevHive_Showcase.mp4)

- **Watch full video (with audio):** [`results/DevHive_Showcase.mp4`](results/DevHive_Showcase.mp4)
- **Inline animated preview:** [`results/DevHive_Preview.gif`](results/DevHive_Preview.gif)

---

## High-Impact Use Cases

### 1 · Depth-Tiered Cited Q&A (`Ask`)
**Use case:** Answer architectural, incident, or legacy-behavior questions in seconds without pinging teammates on Slack.  
Switch cleanly between **Brief**, **Balanced**, **Detailed**, and **Deepest** synthesis modes—every claim links directly back to clickable line spans (`S1`, `S2`), folder coverage maps, and captured team intent.

![Ask Workspace — Depth-Tiered Answers and Citations](results/04_ask_balanced_citations.png)

---

### 2 · Preserving Intent, Business Impact & Diff History (`CCTB Timeline`)
**Use case:** Prevent knowledge loss when senior developers switch teams or leave.  
Unites original **Thoughts (why this logic exists)**, **Business Impact (Before → After)** metrics, **`v1 → v2` web UI audit revisions**, and before/after Git diffs on one searchable timeline.

![CCTB Timeline — Thoughts, Business Impact, Revisions and Diffs](results/06_timeline_cctb_diffs_revisions.png)

---

### 3 · Workflow-Native Capture & Push Cadence Governance (`History` + Desktop Widget)
**Use case:** Capture context automatically while engineers code without forcing manual web forms.  
Track per-developer and per-repository Git push cadences (`0/3`, `0/5`) right from the **DevHive Mini** floating Python desktop companion (`python -m desktop`), automatically prompting the 3-field capture (**Git File Changes**, **Thoughts**, **Business Effect**) when push limits trigger.

![History and Desktop CCTB Push Cadence Tracking](results/05_history_desktop_capture.png)

---

### 4 · Zero-Interrupt Onboarding & Handover Guides (`Guide`)
**Use case:** Ramp up new engineers on unfamiliar repositories in minutes.  
Generates "Start Here" reading orders, folder purpose summaries, and durable multi-file **Explain this code** walkthroughs exportable as Markdown handover docs.

![Guide Walkthrough and Handover Export](results/07_guide.png)

---

## System Architecture

```text
├── docker-compose.yml               # Postgres (pgvector) + 5 Python services + Next.js web app
├── scripts/
│   ├── start-dev.ps1                # Local Windows launcher for microservice mesh (:8000–:8004) + frontend (:3000)
│   └── migrate_monolith_db.py       # Splits monolith devhive.db into per-service SQLite databases
├── results/                         # Final 16:9 60fps showcase video & application screenshots
└── DevHiveMain/
    ├── frontend/                    # Next.js 15 / React 19 web UI (:3000) -> setup: DevHiveMain/frontend/README.md
    ├── backend/                     # FastAPI core domain, RAG engine & tests -> setup: DevHiveMain/backend/README.md
    ├── desktop/                     # Floating Python tkinter Git + CCTB widget (`python -m desktop`)
    ├── services/
    │   ├── gateway/                 # API Gateway & BFF aggregator (:8000)
    │   ├── identity/                # Auth, OAuth, Workspaces, RBAC, Audit & Keys (:8001)
    │   ├── indexer/                 # GitHub Sync, AST Chunking, Embeddings & Hybrid Search (:8002)
    │   ├── timeline/                # Commit Feed, File Review, CCTB & Timeline (:8003)
    │   └── ai_orchestrator/         # RAG Chat, Answer Cache, Explain Worker & LLM Router (:8004)
    └── shared/devhive_shared/       # Shared topology, HMAC internal auth, RPC client & service factory
```

### Supported AI Providers
Workspace administrators or individual users can configure keys across **Groq**, **Google Gemini**, **NVIDIA NIM**, or local **Ollama** instances, with hybrid dense vector (`sentence-transformers`) + lexical search and optional cross-encoder reranking.

---

## Quick Start

For standalone component setup instructions, see:
- **Frontend Installation:** [`DevHiveMain/frontend/README.md`](DevHiveMain/frontend/README.md)
- **Backend Installation:** [`DevHiveMain/backend/README.md`](DevHiveMain/backend/README.md)

### 1 · Local Microservice Mesh + Web App (Windows PowerShell)

1. Install backend Python dependencies (`DevHiveMain/backend/.venv`) and frontend npm dependencies (`DevHiveMain/frontend`) using the installation guides linked above.
2. *(Optional)* Split existing monolith SQLite data into isolated per-service stores:
   ```powershell
   DevHiveMain\backend\.venv\Scripts\python.exe scripts\migrate_monolith_db.py
   ```
3. Launch all 5 Python microservices (`:8000`–`:8004`) and the Next.js frontend (`:3000`):
   ```powershell
   .\scripts\start-dev.ps1
   ```
   Verify gateway health at `http://127.0.0.1:8000/health` and open `http://127.0.0.1:3000`.

### 2 · Docker Compose

```powershell
docker compose up --build
```

### 3 · Floating Desktop Git + CCTB Companion (`DevHive Mini`)

With the backend/gateway running on `http://127.0.0.1:8000`, launch the floating widget from `DevHiveMain`:

```powershell
cd DevHiveMain
.\backend\.venv\Scripts\python.exe -m desktop
```

---

## License

This project is licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)** (`PolyForm-Noncommercial-1.0.0`).

- **Permitted:** Free to view, use, modify, and share for personal projects, research, study, open educational use, and noncommercial organizations.
- **Not Permitted:** Any business, commercial, or for-profit use requires a separate commercial license from the copyright holder.
- **Commercial Licensing Inquiries:** Contact **Sarvapriya Harsh** (`spriyaharsh@gmail.com`).
