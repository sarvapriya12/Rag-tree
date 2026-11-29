import type { FlowStep } from "@/components/how/Flow";

/** The words of the How it works page. Each flow below was checked against the backend code as built (the plan's
 *  diagrams predate it). `code` names the files where a step happens: paths only, never line numbers. */

export const SECTIONS = [
  { id: "model", title: "DevHive in five lines" },
  { id: "sync", title: "How a sync works" },
  { id: "ask", title: "How a question is answered" },
  { id: "access", title: "Who can see what" },
  { id: "map", title: "The code" },
  { id: "data", title: "What leaves this machine" },
  { id: "limits", title: "Limits" },
  { id: "you", title: "What DevHive keeps about you" },
] as const;

export const LEDE = "A plain tour of what DevHive does, in the order it does it. Each diagram is also a numbered list, and each step names the files where it happens.";

export const MODEL: { name: string; text: string }[] = [
  { name: "In.", text: "A GitHub repository, linked to a workspace, and the people allowed to see it." },
  { name: "Sync.", text: "DevHive reads the branch: recent commits with their diffs, then up to a fixed number of code files (400 by default). It cuts files into pieces of about 25 lines, turns each piece into a numeric fingerprint, and records how much of the branch it covered." },
  { name: "Ask.", text: "A question carries a scope (which folders may be used) and a depth (how much effort). Keyword search and meaning search are combined, grouped by folder, and trimmed to a budget." },
  { name: "Out.", text: "Either a direct answer from the index (no AI), or an AI answer whose every claim points at numbered evidence. Code windows, commits and authors are shown beside it, with a fold that says how the answer was found." },
  { name: "Guard.", text: "Roles and per-repository limits decide who sees what. DevHive reads GitHub and never writes to it. The only things people write are notes, stored in DevHive." },
];

export const SYNC_INTRO = "A sync copies a branch into DevHive's own index. Nothing is written to GitHub.";

export const SYNC: FlowStep[] = [
  { id: "start", label: "You press Sync, or it is Sunday 02:00 India time",
    detail: "The weekly run covers every linked repository: its default branch and each branch synced before. The server owner can switch it off or change the hour.",
    code: ["backend/app/routes/repositories.py", "backend/app/scheduler.py"] },
  { id: "busy", label: "Is this branch already syncing?",
    branch: { question: "Is this branch already syncing?", yes: "DevHive says so and does nothing", no: "the sync starts" },
    detail: "One sync per branch at a time. While it runs the branch shows its stage (commits, files, saving); a run that is cut off by a restart is reported as interrupted.",
    code: ["backend/app/sync_jobs.py"] },
  { id: "commits", label: "Read new commits from GitHub, with their file lists and diffs.",
    detail: "Only commits DevHive has not stored yet: up to 200 newest for a manual sync, 100 for the weekly run. Long diffs are cut.",
    code: ["backend/app/syncing.py", "backend/app/github.py"] },
  { id: "commit-vectors", label: "Turn each new commit into a searchable fingerprint.",
    detail: "With no embedding model installed, DevHive falls back to a word-based fingerprint and meaning search is weaker.",
    code: ["backend/app/syncing.py", "backend/app/rag.py"] },
  { id: "head", label: "Did the newest commit change?",
    branch: { question: "Did the newest commit change?", yes: "re-read the files", no: "keep the index as it is" },
    detail: "A change of embedding model also forces a re-read of every file and commit.",
    code: ["backend/app/indexing.py"] },
  { id: "pick", label: "Pick up to 400 code files (the limit is configurable). Larger repositories are indexed in part, and DevHive says how much.",
    detail: "Vendored folders, files over 200,000 characters and paths that look like secrets (.env, credentials, private keys) are skipped. Room is kept for code first, then documents and settings, then tests.",
    code: ["backend/app/indexing.py", "backend/app/config.py"] },
  { id: "chunk", label: "Cut each file into pieces of about 25 lines and find the functions and classes.",
    detail: "Pieces start at a definition where they can, and repeat a few lines of their neighbour. DevHive also notes which files import which.",
    code: ["backend/app/chunking.py", "backend/app/file_graph.py"] },
  { id: "chunk-vectors", label: "Fingerprint new pieces; reuse unchanged ones.",
    code: ["backend/app/indexing.py", "backend/app/rag.py"] },
  { id: "guide", label: "Score how central each file is; write short file and folder summaries and a reading guide.",
    detail: "These are built from the code itself, with no AI.",
    code: ["backend/app/summaries.py"] },
  { id: "record", label: "Record the result: when, how many files of how many, and any error.",
    code: ["backend/app/sync_jobs.py"] },
  { id: "rewrite", label: "Afterwards, if allowed, an AI model rewrites the summaries in plain language.",
    detail: "Runs in the background for the most important files, so a sync never waits on a model. It needs a key or a local model, and the workspace must allow it.",
    code: ["backend/app/summaries.py", "backend/app/router.py"] },
];

export const ASK_INTRO = "A question is answered from the index, never from GitHub live. Scope decides where DevHive may look; depth decides how much effort it spends.";

export const ASK: FlowStep[] = [
  { id: "ask", label: "You ask, choosing where to look (folders) and how detailed (Brief to Deepest).",
    detail: "Detail changes quality only: every level covers every folder you chose. Deepest is different: it reads the files related to your question one step at a time, saves a note on each, and writes the answer from the notes. It takes minutes, keeps going if you leave the page, and can be cancelled.",
    code: ["frontend/components/ask/AskPage.tsx", "backend/app/routes/memory.py"] },
  { id: "may-read", label: "May you read this repository?",
    branch: { question: "May you read this repository?", yes: "continue", no: "DevHive answers as if it does not exist" },
    code: ["backend/app/permissions.py"] },
  { id: "cache", label: "Was the same question answered on the same commit?",
    branch: { question: "Was the same question answered on the same commit?", yes: "show the saved answer", no: "continue" },
    detail: "The saved answer must also match the folders, the detail level, the wording and your rights. Only AI answers are saved, for up to 14 days.",
    code: ["backend/app/answer_cache.py"] },
  { id: "read", label: "Read the question: show me, history, overview, or explain.",
    detail: "By rules, not by a model. A question with nothing specific in it becomes an overview of the folders you chose.",
    code: ["backend/app/query.py"] },
  { id: "search", label: "Search by keywords and by meaning, only inside the folders you chose.",
    detail: "The two result lists are merged by rank. Off by default: extra search words taken from the repository's own function names, and a model that re-scores the best hits. At Detailed and Deepest a small AI model is first asked for likely search words. If nothing is indexed there, DevHive says so and points to Sync.",
    code: ["backend/app/rag.py", "backend/app/expand.py", "backend/app/rerank.py"] },
  { id: "windows", label: "Keep the best code windows per folder, within the budget of the detail level.",
    detail: "Every folder gets a digest line. A pointed question reads only the few best folders; a broad one covers them all.",
    code: ["backend/app/retrieval.py"] },
  { id: "history", label: "Add the commits, notes and people around that code.",
    detail: "Each code window carries its file's recent commits, authors and notes. Extra commit search results join for who or when questions.",
    code: ["backend/app/routes/memory.py"] },
  { id: "route", label: "A simple show-me or who-changed question at Brief or Balanced?",
    branch: { question: "A simple show-me or who-changed question at Brief or Balanced?", yes: "answer straight from the index, no AI", no: "ask an AI model: a local one first if enabled, then Groq or Gemini" },
    detail: "It needs matching code and a specific question. An optional small classifier (off by default) can only send a question back to the AI, never to the no-AI path. Brief and Balanced try Groq before Gemini, Detailed and Deepest the other way round, and your own key comes before the workspace's. With no usable model, DevHive shows a summary built from the index and says why.",
    code: ["backend/app/query.py", "backend/app/intent_model.py", "backend/app/answers.py", "backend/app/llm.py", "backend/app/router.py", "backend/app/providers.py", "backend/app/local_models.py"] },
  { id: "check", label: "Check that the answer cites the evidence; say so when it does not.",
    detail: "Labels that match no evidence are removed. An answer with no valid citation is shown with a warning and is not saved.",
    code: ["backend/app/llm.py"] },
  { id: "show", label: "Show the answer, the evidence, and How this was found; save it to your recent questions.",
    detail: "Your recent questions keep the wording, depth and folders, not the answer. How this was found lists what ran: counts, folders read, the route taken, tokens used.",
    code: ["backend/app/routes/memory.py", "backend/app/routes/questions.py", "frontend/components/ask/AnswerTrace.tsx"] },
];

export const ACCESS_INTRO = "Every request passes the same four checks, in this order.";

export const ACCESS: FlowStep[] = [
  { id: "signed-in", label: "Signed in?",
    branch: { question: "Signed in?", yes: "continue", no: "go to sign in" },
    detail: "The Next server adds your session token to each request. Without one the answer is 401.",
    code: ["frontend/app/api/backend/[...path]/route.ts", "backend/app/security.py", "backend/app/deps.py"] },
  { id: "member", label: "Owner or member of the workspace?",
    branch: { question: "Owner or member of the workspace?", yes: "continue", no: "the workspace does not exist for you" },
    detail: "A missing workspace and one that is not yours give the same answer: not found.",
    code: ["backend/app/permissions.py"] },
  { id: "limited", label: "Limited to some repositories, and this is not one of them?",
    branch: { question: "Limited to some repositories, and this is not one of them?", yes: "the repository does not exist for you", no: "continue" },
    code: ["backend/app/permissions.py"] },
  { id: "role", label: "Does your role allow this action on this branch?",
    branch: { question: "Does your role allow this action on this branch?", yes: "allowed", no: "refused, and the refusal is recorded in the audit log" },
    detail: "Allowed actions are not logged; refusals and security events are.",
    code: ["backend/app/permissions.py"] },
  { id: "roles", label: "Roles: Owner (everything), Admin, Member and Viewer by default; owners can make their own roles. DevHive never changes anything on GitHub.",
    detail: "Every role can read, ask and sync. Members and Admins can also write notes. Admins can also add repositories, manage people and read the audit log.",
    code: ["backend/app/permissions.py", "backend/app/routes/projects.py", "backend/app/routes/people.py"] },
];

export const MAP_INTRO = "Four layers, from the page you see to the data behind it. Read the diagram left to right, or use the table below it.";

/** One row of the repository map: what a part is, what it does in one line, and where it lives. */
export type MapRow = { part: string; does: string; where: string };
export type MapGroup = { title: string; rows: MapRow[] };

export const MAP: MapGroup[] = [
  { title: "Browser", rows: [
    { part: "The pages", does: "Overview, Ask, Guide, History, People and How it works, plus Account and the sign-in screens.", where: "frontend/app/(app), frontend/components" },
  ] },
  { title: "Next server", rows: [
    { part: "/api/backend", does: "Passes every call to the backend with your session token, checks that writes come from this site, and caps the body at 50 KB.", where: "frontend/app/api/backend" },
    { part: "/api/session", does: "Signs you in and out and keeps the session cookie.", where: "frontend/app/api/session" },
    { part: "/api/github", does: "Starts and finishes connecting a GitHub account.", where: "frontend/app/api/github" },
  ] },
  { title: "FastAPI backend: front door", rows: [
    { part: "routes", does: "The addresses the pages call: auth, projects, people, repositories, memory (ask), questions and history.", where: "backend/app/routes" },
    { part: "permissions", does: "Decides who may do what, and writes refusals to the audit log.", where: "backend/app/permissions.py" },
  ] },
  { title: "FastAPI backend: sync", rows: [
    { part: "scheduler", does: "Starts the weekly sync and retries failed branches.", where: "backend/app/scheduler.py" },
    { part: "sync_jobs", does: "Allows one sync per branch at a time and records its status.", where: "backend/app/sync_jobs.py" },
    { part: "github", does: "Reads commits, file trees and file contents from GitHub.", where: "backend/app/github.py" },
    { part: "syncing", does: "Imports new commits and makes their fingerprints.", where: "backend/app/syncing.py" },
    { part: "indexing", does: "Picks the files to index, cuts them up and stores the pieces.", where: "backend/app/indexing.py" },
    { part: "chunking", does: "Cuts a file into pieces of about 25 lines and finds its definitions.", where: "backend/app/chunking.py" },
    { part: "summaries", does: "Scores files, writes summaries and the reading guide, and asks a model to rewrite them.", where: "backend/app/summaries.py" },
  ] },
  { title: "FastAPI backend: ask", rows: [
    { part: "routes/memory", does: "Runs a question from start to finish (answer_question).", where: "backend/app/routes/memory.py" },
    { part: "answer_cache", does: "Keeps finished AI answers so a repeat question costs nothing.", where: "backend/app/answer_cache.py" },
    { part: "query", does: "Reads the question by rules: show, history, overview or explain.", where: "backend/app/query.py" },
    { part: "expand", does: "Optional: adds search words from the repository's own names.", where: "backend/app/expand.py" },
    { part: "retrieval", does: "Picks code windows per folder within the depth budget.", where: "backend/app/retrieval.py" },
    { part: "rag", does: "Fingerprints text and ranks it by keywords and meaning.", where: "backend/app/rag.py" },
    { part: "rerank", does: "Optional: a model that re-scores the best hits.", where: "backend/app/rerank.py" },
    { part: "intent_model", does: "Optional: a small trained classifier that can send a question back to the AI.", where: "backend/app/intent_model.py" },
    { part: "answers", does: "Builds the no-AI answers for show and history questions.", where: "backend/app/answers.py" },
    { part: "llm", does: "Builds the evidence prompt, calls the model and checks the citations.", where: "backend/app/llm.py" },
    { part: "router", does: "Chooses which provider takes each job, with whose key.", where: "backend/app/router.py" },
    { part: "providers", does: "Makes the call to Groq, Gemini or Ollama and keeps their rate limits.", where: "backend/app/providers.py" },
    { part: "local_models", does: "Optional: checks and warms a model running on this machine.", where: "backend/app/local_models.py" },
  ] },
  { title: "Data and services", rows: [
    { part: "SQLite or Postgres", does: "Everything DevHive stores: people, roles, commits, index pieces, summaries, status, saved answers, your recent questions and the audit log.", where: "backend/app/models.py, backend/app/database.py" },
    { part: "GitHub", does: "Where the code and commits are read from. Read only.", where: "backend/app/github.py" },
    { part: "Groq and Gemini", does: "Outside AI models that answer questions and rewrite summaries. Optional.", where: "backend/app/providers.py" },
    { part: "Ollama", does: "A model running on this machine or on an address the server owner chose. Optional, off by default.", where: "backend/app/local_models.py" },
    { part: "Supabase", does: "Signs people in with Google or email, when the server owner has set it up. Optional.", where: "backend/app/supabase_auth.py" },
  ] },
];

export const DATA: string[] = [
  "When an AI model answers, the selected code excerpts, commit messages and notes for that question are sent to the provider that answers (Groq or Gemini), unless a local model answers. After a sync, the most important files' excerpts may be sent to write summaries. A workspace owner can turn off both on the Overview page.",
  "At Detailed and Deepest the question itself is also sent first, on its own, to a small model that suggests search words. The off switch covers that too.",
  "Deepest questions and Guide walkthroughs send whole files, a few at a time, to the provider that answers, and keep a note on each file in DevHive's database so they can continue after a restart. The same off switch covers them, and files that look like secrets are never sent.",
  "Excerpts that look like secrets (key-like text, .env files, credential or private-key files) are left out of what is sent. Keys are stored encrypted and never shown again.",
  "DevHive reads from GitHub and never changes a repository. The only other things it sends are the sign-in handshake and, when you disconnect GitHub, a request to remove DevHive's access.",
];

export const LIMITS: string[] = [
  "The index is a copy of part of the branch: by default up to 400 code files, and only text files under the size limit. DevHive tells you when the index is partial.",
  "It is refreshed when you sync and every Sunday, not live. Answers can be wrong: check them against the cited code.",
];

export const YOU: string[] = [
  "Your recent questions on each branch, so you can reopen them. Only you can see them; you can delete them; they are deleted after 90 days.",
  "Ratings you give an answer.",
  "A record of security events such as sign-ins.",
];
