"""AI providers (Groq, Gemini and an optional local Ollama): one HTTP call, one rate-limit bucket each.

Groq and Gemini speak the OpenAI chat format and Ollama its own, so one `call()` serves all three. Each
provider has its own bucket for tokens per minute, requests per minute and requests per day, because the
free tiers differ and a limit hit on one must not stop the other. A limit of 0 means no limit (the local
model has none). Nothing here knows about questions, evidence or prompts.
"""

import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from threading import Lock
import httpx
from . import local_models
from .config import Settings

log = logging.getLogger("devhive.providers")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.S)
CHARS_PER_TOKEN = 3.2
DEFAULT_WAIT_SECONDS = 20
REMOTE_BUDGET_TOKENS = 8000  # evidence budget for a remote provider with no token limit configured
# Hidden reasoning is counted inside the completion limit, so a small limit can be spent before a word is written
# (an empty reply). With headroom on, this many tokens are added to the limit, by provider and reasoning effort.
REASONING_HEADROOM = {
    "gemini": {"low": 1100, "medium": 8300, "high": 24700},
    "groq": {"low": 500, "medium": 1500, "high": 3000},
    "nvidia": {"low": 0, "medium": 0, "high": 0},
    "ollama": {"low": 0, "medium": 0, "high": 0},
}
SECRET_VALUE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"\b(?:gsk_|ghp_|github_pat_|sk_live_|AKIA|AIza)[A-Za-z0-9_-]{12,}|"
    r"\b(?:api[_-]?key|secret|password|access[_-]?token)\b\s*[:=]\s*['\"][^'\"\r\n]{12,}['\"]",
    re.I,
)


class Bucket:
    """Sliding one-minute windows for tokens and requests, plus a per-day request count."""

    def __init__(self) -> None:
        self.window: deque = deque()    # (monotonic time, estimated tokens) in the last minute
        self.requests: deque = deque()  # monotonic time of each request in the last minute
        self.day = ""
        self.day_calls = 0
        self.lock = Lock()

    def clear(self) -> None:
        with self.lock:
            self.window.clear()
            self.requests.clear()
            self.day, self.day_calls = "", 0

    def day_left(self, rpd: int) -> int | None:
        """Requests this bucket may still make today; None when the day has no request limit."""
        if not rpd:
            return None
        with self.lock:
            used = self.day_calls if self.day == time.strftime("%Y-%m-%d", time.gmtime()) else 0
        return max(0, rpd - used)

    def reserve(self, estimate: int, tpm: int, rpm: int = 0, rpd: int = 0, max_wait: float = DEFAULT_WAIT_SECONDS) -> bool:
        """Wait (bounded) until a call of `estimate` tokens fits every limit; False if it cannot in time.

        A limit of 0 is no limit. A single call larger than the whole minute budget is let through when
        nothing else is in flight, so an oversized prompt fails at the provider rather than waiting here forever.
        """
        deadline = time.monotonic() + max_wait
        while True:
            now = time.monotonic()
            today = time.strftime("%Y-%m-%d", time.gmtime())
            with self.lock:
                while self.window and now - self.window[0][0] > 60:
                    self.window.popleft()
                while self.requests and now - self.requests[0] > 60:
                    self.requests.popleft()
                if self.day != today:
                    self.day, self.day_calls = today, 0
                if rpd and self.day_calls >= rpd:
                    return False  # today's quota is gone; waiting would not help
                tokens_ok = not tpm or sum(t for _, t in self.window) + estimate <= tpm or not self.window
                requests_ok = not rpm or len(self.requests) < rpm
                if tokens_ok and requests_ok:
                    self.window.append((now, estimate))
                    self.requests.append(now)
                    self.day_calls += 1
                    return True
                waits = []
                if not tokens_ok:
                    waits.append(60 - (now - self.window[0][0]) + 0.05)
                if not requests_ok:
                    waits.append(60 - (now - self.requests[0]) + 0.05)
                wait = max(waits)
            if now + wait > deadline:
                return False
            time.sleep(wait)


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    url: str
    key_pattern: re.Pattern
    key_min: int
    key_max: int
    needs_key: bool = True      # False for a provider on this machine: no key exists and none is ever sent
    kind: str = "openai"        # the wire format: "openai" (Groq, Gemini) or "ollama" (its native chat)
    timeout: float = 60.0       # seconds for one remote call; the local call uses DEVHIVE_OLLAMA_TIMEOUT

    def valid_key(self, key: str) -> bool:
        return self.key_min <= len(key) <= self.key_max and bool(self.key_pattern.fullmatch(key))

    def endpoint(self, settings: Settings) -> str:
        return settings.ollama_url.rstrip("/") + "/api/chat" if self.kind == "ollama" else self.url

    def request_timeout(self, settings: Settings) -> httpx.Timeout:
        """A local model may think for minutes but an absent one must fail in about a second."""
        if self.kind == "ollama":
            return httpx.Timeout(settings.ollama_timeout, connect=1.0)
        return httpx.Timeout(self.timeout, connect=10.0)

    def workspace_key(self, settings: Settings) -> str:
        """The workspace's own key for this provider; never another provider's key, and none for a local one."""
        return {"groq": settings.groq_api_key, "gemini": settings.gemini_api_key, "nvidia": settings.nvidia_api_key}.get(self.name, "")

    def model(self, settings: Settings, tier: str = "main") -> str:
        if self.kind == "ollama":
            return (settings.ollama_fast_model or settings.ollama_model) if tier == "fast" else settings.ollama_model
        if self.name == "groq":
            return (settings.groq_fast_model if tier == "fast" else settings.groq_model) or "openai/gpt-oss-120b"
        if self.name == "nvidia":
            return (settings.nvidia_fast_model if tier == "fast" else settings.nvidia_model) or "nvidia/nemotron-3-ultra-550b-a55b"
        return settings.gemini_fast_model if tier == "fast" else settings.gemini_model

    def limits(self, settings: Settings) -> tuple[int, int, int]:
        """(tokens per minute, requests per minute, requests per day); 0 means unlimited."""
        if self.kind == "ollama":
            return 0, 0, 0
        if self.name == "groq":
            return settings.groq_tpm, settings.groq_rpm, settings.groq_rpd
        if self.name == "nvidia":
            return settings.nvidia_tpm, settings.nvidia_rpm, settings.nvidia_rpd
        return settings.gemini_tpm, settings.gemini_rpm, settings.gemini_rpd

    def payload(self, model: str, system: str, prompt: str, completion: int, effort: str, ctx: int | None = None,
                headroom: float = 0) -> dict:
        completion = completion_cap(self, completion, effort, headroom)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        if self.kind == "ollama":
            options = {"num_predict": completion, "temperature": 0.2}
            if ctx:
                options["num_ctx"] = ctx
            return {"model": model, "messages": messages, "stream": False, "keep_alive": "10m", "options": options}
        if self.name == "groq":
            body = {"model": model, "max_completion_tokens": completion, "messages": messages}
            if "gpt-oss" in model or "qwen3" in model:  # other Groq models reject reasoning options
                body["reasoning_effort"] = effort
                body["reasoning_format"] = "hidden"
            return body
        if self.name == "nvidia":
            return {"model": model, "max_tokens": completion, "temperature": 0.2, "messages": messages}
        # Gemini counts hidden reasoning inside max_tokens, as the depth profiles already assume.
        body = {"model": model, "max_tokens": completion, "messages": messages}
        if "lite" not in model:
            body["reasoning_effort"] = effort
        return body


GROQ = Provider("groq", "Groq", GROQ_URL, re.compile(r"gsk_[A-Za-z0-9_-]+"), 20, 300)
GEMINI = Provider("gemini", "Gemini", GEMINI_URL, re.compile(r"AIza[A-Za-z0-9_-]+"), 30, 100)
NVIDIA = Provider("nvidia", "NVIDIA NIM", NVIDIA_URL, re.compile(r"nvapi-[A-Za-z0-9_-]+"), 20, 300)
OLLAMA = Provider("ollama", "Local model (Ollama)", "", re.compile(r"local"), 0, 10, needs_key=False, kind="ollama")
PROVIDERS = {"groq": GROQ, "gemini": GEMINI, "nvidia": NVIDIA}  # providers that take personal keys
ALL_PROVIDERS = {**PROVIDERS, "ollama": OLLAMA}
BUCKETS = {name: Bucket() for name in ALL_PROVIDERS}
LOCAL_KEY = "local"  # stands in for a key the local provider does not have; it is never sent anywhere


def completion_cap(provider: Provider, completion: int, effort: str, headroom: float = 0) -> int:
    """The completion limit sent to the provider: `completion` plus the reasoning headroom when headroom is on.

    `headroom` is a multiplier (0 is off, 1 is the table's value, 2 doubles it after an empty reply)."""
    extra = REASONING_HEADROOM.get(provider.name, {}).get(effort, 0)
    return completion + int(extra * max(0.0, float(headroom)))


def day_quota_left(provider: Provider, settings: Settings) -> int | None:
    """Requests this provider may still make today, or None when it has no daily limit."""
    bucket = BUCKETS.get(provider.name) or BUCKETS.setdefault(provider.name, Bucket())
    return bucket.day_left(provider.limits(settings)[2])


def estimate_tokens(system: str, prompt: str, completion: int) -> int:
    return int((len(system) + len(prompt)) / CHARS_PER_TOKEN) + completion


def token_budget(provider: Provider, settings: Settings) -> int:
    """Tokens one call may carry: the per-minute limit, or the context window for a provider with no limit."""
    tpm = provider.limits(settings)[0]
    if tpm:
        return tpm
    return settings.ollama_ctx if provider.kind == "ollama" else REMOTE_BUDGET_TOKENS


def prompt_room(provider: Provider, settings: Settings, system: str, completion: int) -> int:
    """How many prompt characters one call to this provider can carry within its budget."""
    usable = int(token_budget(provider, settings) * 0.92)
    return max(1500, int((usable - completion - 200) * CHARS_PER_TOKEN) - len(system))


def _cut_short(answer: str) -> str:
    """Out of tokens: drop the half-written paragraph, and whatever introduced it."""
    if "\n\n" not in answer.strip():
        return answer
    answer = answer.strip().rsplit("\n\n", 1)[0]
    lines = answer.rstrip().split("\n")
    # ...a bare heading, a rule, or a line ending in ":".
    while len(lines) > 1 and (lines[-1].lstrip().startswith("#") or lines[-1].strip() in {"", "---", "***"}
                              or lines[-1].rstrip().endswith(":")):
        lines.pop()
    return "\n".join(lines)


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def call(provider: Provider, key: str, settings: Settings, system: str, prompt: str, completion: int,
         effort: str, max_wait: float | None = None, tier: str = "main",
         headroom: float = 0) -> tuple[str | None, str, int]:
    """One chat call within the provider's limits. Returns (text, status, tokens); never an error body.

    status is "ok", "rate_limited", "empty" (the reply had no text; its tokens were still spent and are
    reported) or "unavailable". Citations are not normalised here. One line is logged per call: never the
    prompt, the answer or a key. `headroom` adds reasoning room to the completion limit (see REASONING_HEADROOM).
    """
    started = time.monotonic()
    estimate = estimate_tokens(system, prompt, completion_cap(provider, completion, effort, headroom))
    text, status, tokens, http = _exchange(provider, key, settings, system, prompt, completion, effort,
                                           DEFAULT_WAIT_SECONDS if max_wait is None else max_wait, tier, estimate,
                                           headroom)
    log.info("call provider=%s tier=%s status=%s http=%s ms=%d estimate=%d used=%d", provider.name, tier, status, http,
             int((time.monotonic() - started) * 1000), estimate, tokens)
    return text, status, tokens


def _exchange(provider: Provider, key: str, settings: Settings, system: str, prompt: str, completion: int,
              effort: str, wait: float, tier: str, estimate: int,
              headroom: float = 0) -> tuple[str | None, str, int, int | str]:
    """The call itself: (text, status, tokens, http code or exception class name or "-")."""
    if provider.kind == "ollama" and not local_models.url_allowed(settings):
        return None, "unavailable", 0, "-"  # the router never offers this route; this keeps a direct call honest too
    tpm, rpm, rpd = provider.limits(settings)
    bucket = BUCKETS.get(provider.name) or BUCKETS.setdefault(provider.name, Bucket())
    if not bucket.reserve(estimate, tpm, rpm, rpd, wait):
        return None, "rate_limited", 0, "-"
    payload = provider.payload(provider.model(settings, tier), system, prompt, completion, effort, settings.ollama_ctx,
                               headroom)
    headers = {"Content-Type": "application/json"}
    if provider.needs_key:
        headers["Authorization"] = f"Bearer {key}"  # a local provider has no key, so nothing is ever sent to it
    pause_cap = min(30, wait)
    code: int | str = "-"
    try:
        # Fixed destination (HTTPS for the remote providers), no redirects, no tools, bounded context and output.
        for attempt in range(2):
            response = httpx.post(provider.endpoint(settings), timeout=provider.request_timeout(settings),
                                  follow_redirects=False, headers=headers, json=payload)
            code = response.status_code
            if response.status_code == 429 and attempt == 0:
                try:
                    pause = float(response.headers.get("retry-after", "") or 0)
                except ValueError:
                    pause = 0.0
                if 0 < pause <= pause_cap:
                    time.sleep(pause + 0.2)
                    continue
                return None, "rate_limited", 0, code
            break
        if response.status_code == 429:
            return None, "rate_limited", 0, code
        response.raise_for_status()
        data = response.json()
        if provider.kind == "ollama":
            answer = data["message"]["content"]
            cut = data.get("done_reason") == "length"
            used = _count(data.get("prompt_eval_count")) + _count(data.get("eval_count"))
        else:
            choice = data["choices"][0]
            answer = choice["message"]["content"]
            cut = choice.get("finish_reason") == "length"
            used = _count(data.get("usage", {}).get("total_tokens")) if isinstance(data.get("usage"), dict) else 0
        if not isinstance(answer, str):
            return None, "unavailable", 0, code
        answer = _THINK_BLOCK.sub("", answer)
        if not answer.strip():
            # The provider answered with nothing, typically because hidden reasoning used up the limit. The tokens
            # were spent, so they are reported; the caller may retry with more room.
            return None, "empty", used, code
        if cut:
            answer = _cut_short(answer)
        # Never echo a key if a provider mistakenly includes it in output. A provider that takes no key has none to echo.
        if (provider.needs_key and key and key in answer) or SECRET_VALUE.search(answer):
            return None, "unavailable", 0, code
        return answer.strip(), "ok", used or estimate, code
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        if provider.kind == "ollama" and isinstance(exc, httpx.TransportError):
            local_models.mark_unreachable(exc.__class__.__name__)  # so the next call skips the route without waiting
        return None, "unavailable", 0, code if isinstance(exc, httpx.HTTPStatusError) else exc.__class__.__name__
