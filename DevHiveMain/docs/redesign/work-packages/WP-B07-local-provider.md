# WP-B07 Local provider plumbing (Ollama), off by default

Phase 2, backend lane, first. Depends on: WP-B06 (Phase 1 done). Can run in parallel with: frontend WPs F04–F10. Size M.

## Goal

Let a local Ollama model take any AI task listed in `DEVHIVE_LOCAL_TASKS`, first in line with the remote providers still behind it, with a health check, warm-up, timeouts and no key ever sent to it; fix the three hazards a local provider would hit on day one; keep the app exactly as it is when no local model is configured. Ollama is not installed on this machine: you build and test against a fake server. Do not install anything.

## Why

Register section 7.4 and V8/V9:
- `providers.py:63`: with `tpm=0`, `tokens_ok` is false whenever the window holds an entry (kept 60 s after the call), so a second call waits up to 60 s and then fails `rate_limited`.
- `retrieval.py:73-76` with `tpm=0` gives `completion_tokens = 0` and evidence at the 1,500-character floor; `router.py:79-82` feeds the first route's TPM into it.
- `providers.py:183`: `key in answer` is true for an empty key, so every answer would be thrown away; `router.py:72` drops a route with an empty key before that.
- `providers.py:93-94`: `workspace_key` returns the Gemini key for any provider that is not Groq: a new local entry would send the Gemini key as a Bearer header to its own URL.
- `providers.py:154`: the 60 s timeout is a literal; a 4B model on CPU can need minutes; an absent Ollama should fail in about a second.
- `usage.py:38` counts every provider against the daily cap.

## Files

May create: `backend/app/local_models.py`, `backend/scripts/fake_ollama.py`, `backend/tests/test_local_models.py`.

May edit: `backend/app/providers.py`, `backend/app/router.py`, `backend/app/usage.py`, `backend/app/health.py` (replace the body of `local_model_status`; add the local warm-up to `warm`), `backend/tests/test_providers.py` (only if an assertion encodes the old `tpm` or key behaviour; record it).

Must not touch: `config.py` (the settings exist since WP-B01: `ollama_url`, `ollama_model`, `ollama_fast_model`, `ollama_ctx`, `ollama_timeout`, `ollama_allow_remote`, `local_tasks`), `llm.py`, `routes/*`, `summaries.py`, the frontend.

Backups to `%TEMP%\devhive-wp-B07\backup\…`.

## Steps

### 1. `providers.py`

- `Provider` (frozen dataclass) gains `needs_key: bool = True`, `kind: str = "openai"` (`"openai"` or `"ollama"`), `timeout: float = 60.0`.
- `endpoint(self, settings) -> str`: remote → `self.url`; ollama → `settings.ollama_url.rstrip("/") + "/api/chat"`.
- `request_timeout(self, settings) -> httpx.Timeout`: ollama → `httpx.Timeout(settings.ollama_timeout, connect=1.0)`; remote → `httpx.Timeout(60.0, connect=10.0)`.
- `workspace_key(self, settings) -> str`: `{"groq": settings.groq_api_key, "gemini": settings.gemini_api_key}.get(self.name, "")`. Never another provider's key.
- `model(self, settings, tier)`: add ollama → `(settings.ollama_fast_model or settings.ollama_model) if tier == "fast" else settings.ollama_model`.
- `limits(self, settings)`: ollama → `(0, 0, 0)`.
- `payload(self, model, system, prompt, completion, effort, ctx=None)`: ollama →

```python
{"model": model, "messages": messages, "stream": False, "keep_alive": "10m",
 "options": {"num_ctx": ctx, "num_predict": completion, "temperature": 0.2}}
```

- Module objects:

```python
OLLAMA = Provider("ollama", "Local model (Ollama)", "", re.compile(r"local"), 0, 10, needs_key=False, kind="ollama")
PROVIDERS = {"groq": GROQ, "gemini": GEMINI}          # providers that take personal keys (unchanged meaning)
ALL_PROVIDERS = {**PROVIDERS, "ollama": OLLAMA}
BUCKETS = {name: Bucket() for name in ALL_PROVIDERS}
LOCAL_KEY = "local"                                    # sentinel: never sent anywhere
```

- `Bucket.reserve`: `tokens_ok = not tpm or sum(t for _, t in self.window) + estimate <= tpm or not self.window`.
- `token_budget(provider, settings) -> int`: `limits[0]` when non-zero, else `settings.ollama_ctx` for ollama, else 8000.
- `prompt_room(provider, settings, system, completion)`: use `token_budget` instead of `limits(settings)[0]`.
- `call(...)`:
  - `headers = {"Content-Type": "application/json"}`; add `Authorization: Bearer {key}` only when `provider.needs_key`.
  - `httpx.post(provider.endpoint(settings), timeout=provider.request_timeout(settings), follow_redirects=False, headers=headers, json=payload)` (keep `httpx.post`: tests patch `app.providers.httpx.post`).
  - Parse: openai kind as today; ollama kind: `answer = data["message"]["content"]`, cut-short when `data.get("done_reason") == "length"` (apply the same paragraph-trim logic), tokens `int(data.get("prompt_eval_count", 0)) + int(data.get("eval_count", 0))` or the estimate when 0.
  - Key-echo guard: `if (provider.needs_key and key and key in answer) or SECRET_VALUE.search(answer)`.
  - On an ollama connection or timeout error, call `local_models.mark_unreachable(str(exc.__class__.__name__))` so the next call skips the route without waiting.
  - Log one line per call on `logging.getLogger("devhive.providers")`: `"call provider=%s tier=%s status=%s http=%s ms=%d estimate=%d used=%d"`; never the prompt, answer or key.

### 2. `local_models.py` (new)

```python
"""The optional local model (Ollama): is it configured, allowed, reachable and pulled, and a warm-up.
Nothing here runs unless DEVHIVE_OLLAMA_MODEL and DEVHIVE_LOCAL_TASKS are both set."""

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
CACHE_SECONDS = 30

def configured(settings) -> bool:            # model set and at least one task listed
def url_allowed(settings) -> bool:           # host in LOOPBACK, or settings.ollama_allow_remote
def health(settings, force: bool = False) -> dict:
def is_ready(settings) -> bool:              # configured and url_allowed and reachable and model_present
def mark_unreachable(reason: str) -> None:   # set the cached health to unreachable for CACHE_SECONDS
def warm(settings) -> None:                  # when ready: one call with num_predict 1, keep_alive "10m"; failures logged
```

`health()` returns exactly:

```json
{"enabled": true, "reachable": true, "model": "qwen2.5-coder:3b", "model_present": true,
 "fast_model_present": null, "tasks": ["summarize"], "checked_at": "2026-11-22T10:00:00+00:00", "error": null}
```

- Not configured → `{"enabled": false, "reachable": null, "model": <model or null>, "model_present": null, "fast_model_present": null, "tasks": [...], "checked_at": null, "error": null}`; no network call.
- URL not allowed → `enabled: false`, `error: "DEVHIVE_OLLAMA_URL is not on this machine; set DEVHIVE_OLLAMA_ALLOW_REMOTE=true to allow it"`; no network call.
- Otherwise `httpx.get(f"{url}/api/tags", timeout=httpx.Timeout(2.0, connect=1.0))`; `reachable` from the response; `model_present` when `model` or `model + ":latest"` is among `[m["name"] for m in data["models"]]`; same for the fast model (null when none set); errors give `reachable: false` and `error` the exception class name or `"HTTP <code>"`. Cached for `CACHE_SECONDS` (module dict with a `Lock`), keyed by URL and model names.
- Never include the URL in the returned dict (it goes to `/health`).
- `local_models.py` must not import `providers` or `router` at module level (`providers.py` imports `local_models` for `mark_unreachable`); `warm()` imports `providers` inside the function.

### 3. `router.py`

- Add:

```python
LOCAL_TIER = {"rewrite": "fast"}  # every other local task uses the main model

def routes_for(task: str, settings: Settings) -> tuple[tuple[str, str], ...]:
    """The task's provider order: the local model first when it is asked to do this task and is ready."""
    remote = ROUTES[task]
    if task in settings.local_tasks and local_models.is_ready(settings):
        return (("ollama", LOCAL_TIER.get(task, "main")),) + remote
    return remote
```

- `Plan.key(name)`: `"ollama"` → `(providers.LOCAL_KEY, "local")`.
- `Plan.routes(task)`: iterate `routes_for(task, self.settings)`; provider from `providers.ALL_PROVIDERS`; keep a route when `key` or `not provider.needs_key`.
- `Plan.configured()`: remote keys as today, or `local_models.is_ready(self.settings) and bool(self.settings.local_tasks)`.
- `Plan.budget_tpm(task)`: `providers.token_budget(routes[0].provider, self.settings)` when routes exist, else `settings.groq_tpm`.
- `resolve_key` keeps using `providers.PROVIDERS[provider]` (remote only).

### 4. `usage.py`

`FREE_PROVIDERS = frozenset({"ollama"})`; `over_cap` adds `LLMUsage.provider.notin_(FREE_PROVIDERS)` to its sum. `record` is unchanged (local calls are recorded under `ollama`, shown as free).

### 5. `health.py`

`local_model_status(settings)` returns `local_models.health(settings)`. `warm(settings)` also calls `local_models.warm(settings)` (after the embedding warm-up).

### 6. `scripts/fake_ollama.py` (new, standard library only)

A tiny `http.server` on `127.0.0.1:<port>` (`--port`, default 11500; `--model`, default `fake-model:latest`; `--delay` seconds, default 0; `--fail` to answer 500):
- `GET /api/tags` → `{"models": [{"name": "<model>"}]}`.
- `POST /api/chat` → reads the JSON body; replies `{"model": "<model>", "message": {"role": "assistant", "content": <text>}, "done": true, "done_reason": "stop", "prompt_eval_count": <len(prompt)//4>, "eval_count": 20}` where `<text>` is: for a system prompt containing "summar" or a prompt with `### ` headings, one line per heading in the format `summaries._parse_lines` expects (read it); otherwise "Local answer [S1]."
- Prints one line per request. Used by the owner and by WP-V01; tests do not start it (they patch `httpx`).

## Tests (`tests/test_local_models.py`)

Patch `app.providers.httpx.post` and `app.local_models.httpx.get` (never a real network call). Settings built with `Settings(url, SECRET, ollama_model="fake-model", local_tasks=("summarize", "rewrite", "answer_low"), groq_api_key="gsk_" + "x"*30)` unless the test says otherwise.

1. Not configured (`ollama_model=""`): `routes_for("summarize", s) == ROUTES["summarize"]`; `health` makes no `httpx.get` call and says `enabled: false`.
2. Ready (tags list the model): `Plan(...).routes("summarize")[0].provider.name == "ollama"` and a remote route follows.
3. The local call sends no `Authorization` header and goes to `http://127.0.0.1:11434/api/chat`; the Gemini and Groq keys appear nowhere in the request (inspect the mock's `headers` and `json`).
4. Native reply parsing: content, `done_reason: "length"` trims a half paragraph, tokens = prompt_eval_count + eval_count.
5. `tpm=0`: two consecutive `providers.call` to ollama both proceed without waiting (time the second, under 1 s with `max_wait=20`).
6. Budget: `Plan.budget_tpm("answer_low")` equals `ollama_ctx` when ollama is first; `resolve_profile("low", that)` has `completion_tokens > 0` and `evidence_chars > 1500`.
7. Server down: `httpx.post` raises `httpx.ConnectError` → the router falls back to Groq (mocked 200) and the answer comes from Groq; the next `health()` says `reachable: false` without a new `get`.
8. Empty key path: a provider with `needs_key=False` and key `"local"` is not discarded when the answer contains no key.
9. URL guard: `ollama_url="http://10.0.0.5:11434"` → `health.enabled` false with the error text, no network call; with `ollama_allow_remote=True` it is checked.
10. Usage: local tokens recorded under `ollama` do not count toward `over_cap` (cap 100, 1,000 local tokens → not over).
11. `/health` shows `local_model` with the health keys and no `http` substring.
12. `workspace_key` of a provider named `"ollama"` is `""`.

## Commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend"
$env:DEVHIVE_DATABASE_URL = "sqlite://"
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_local_models.py"
.venv\Scripts\python.exe -m unittest discover -s tests
```

Manual check with the fake server (ports are yours: 11507 and 8107):

```powershell
.venv\Scripts\python.exe scripts\fake_ollama.py --port 11507 --model qwen2.5-coder:3b
# in a second shell, a throwaway backend:
$env:DEVHIVE_SECRET = "wp-b07-secret-at-least-32-characters-long"; $env:DEVHIVE_DATABASE_URL = "sqlite:///$($env:TEMP -replace '\\','/')/devhive-wp-B07/api.db"
$env:DEVHIVE_OLLAMA_URL = "http://127.0.0.1:11507"; $env:DEVHIVE_OLLAMA_MODEL = "qwen2.5-coder:3b"; $env:DEVHIVE_LOCAL_TASKS = "summarize"
$env:DEVHIVE_WEEKLY_SYNC_ENABLED = "false"; $env:DEVHIVE_GROQ_API_KEY = "none"; $env:DEVHIVE_GEMINI_API_KEY = "none"
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8107
# then: curl http://127.0.0.1:8107/health  -> local_model.enabled true, reachable true, model_present true
```

(`"none"` is a deliberate placeholder: an empty value would let `backend/.env` win. Do not set real keys.) Stop both processes afterwards.

## Acceptance criteria

- New tests and the full suite pass.
- `rg -n "else settings.gemini_api_key" backend/app/providers.py` finds nothing.
- `rg -n "timeout=60" backend/app/providers.py` finds nothing.
- With no new variable set, `routes_for` returns `ROUTES[task]` for every task (test 1 covers it).

## Ports and dist dir

Fake Ollama 11507, backend 8107 (manual check only). No Next.

## Build log

Append your section, including the manual `/health` output (no URLs). Mark the Ollama wire format UNVERIFIED (tested against the fake only).
