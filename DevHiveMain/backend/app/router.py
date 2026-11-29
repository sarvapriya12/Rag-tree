"""Which AI provider does which job, with whose key, and what happens when one is busy.

Cheap, quick jobs go to Groq; long-context answers and sync-time summaries go to Gemini. Each task lists
providers in order and moves on to the next when one is rate limited or down. A provider is used only if a
key exists for it: the person's own key first, then the workspace key from the environment. The optional
local model (see local_models.py) goes first for the jobs in DEVHIVE_LOCAL_TASKS and needs no key.
"""

from dataclasses import dataclass
from cryptography.fernet import InvalidToken
from sqlalchemy.orm import Session
from . import local_models, providers
from .config import Settings
from .models import LLMCredential, User, WorkspaceSettings
from .security import token_cipher

# (provider, model tier) in the order tried.
ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "classify": (("groq", "fast"), ("nvidia", "fast"), ("gemini", "fast")),
    "rewrite": (("groq", "fast"), ("nvidia", "fast"), ("gemini", "fast")),
    "answer_low": (("groq", "main"), ("nvidia", "main"), ("gemini", "main")),
    "answer_medium": (("groq", "main"), ("nvidia", "main"), ("gemini", "main")),
    "answer_high": (("gemini", "main"), ("nvidia", "main"), ("groq", "main")),
    "map": (("gemini", "main"), ("nvidia", "main"), ("groq", "main")),
    "reduce": (("gemini", "main"), ("nvidia", "main"), ("groq", "main")),
    "summarize": (("gemini", "main"), ("nvidia", "main"), ("groq", "main")),







}
DEPTH_TASK = {"low": "answer_low", "medium": "answer_medium", "high": "answer_high", "very_high": "answer_high"}
FALLBACK_WAIT_SECONDS = 3  # when another provider can answer, do not sit waiting on a busy one
LOCAL_TIER = {"rewrite": "fast"}  # every other local task uses the main model


def routes_for(task: str, settings: Settings) -> tuple[tuple[str, str], ...]:
    """The task's provider order: the local model first when it is asked to do this task and is ready."""
    remote = ROUTES[task]
    tier = LOCAL_TIER.get(task, "main")
    if task in settings.local_tasks and local_models.is_ready(settings, tier):
        return (("ollama", tier),) + remote
    return remote


@dataclass(frozen=True)
class Route:
    provider: providers.Provider
    tier: str
    key: str
    origin: str  # "personal", "shared" or "local" (no key at all)


def is_local(provider: providers.Provider) -> bool:
    """True for a provider that runs on this machine (no key, nothing leaves). Anything else counts as outside AI."""
    return provider.kind == "ollama" and not provider.needs_key


def workspace_policy(db: Session, project_id: str) -> tuple[bool, bool]:
    """(remote_answers, remote_summaries): may this workspace's code go to outside AI? No row means both are allowed."""
    row = db.get(WorkspaceSettings, project_id)
    return (bool(row.remote_answers), bool(row.remote_summaries)) if row is not None else (True, True)


def resolve_key(db: Session, settings: Settings, user: User, provider: str) -> tuple[str | None, str]:
    """Return (key, origin) where origin is 'personal', 'shared' or 'none'."""
    credential = db.get(LLMCredential, (user.id, provider))
    if credential is not None:
        try:
            return token_cipher(settings.secret).decrypt(credential.key_ciphertext.encode()).decode(), "personal"
        except (InvalidToken, UnicodeDecodeError):
            pass
    shared = providers.PROVIDERS[provider].workspace_key(settings)
    return (shared, "shared") if shared else (None, "none")


class Plan:
    """The providers one question may use, and the tokens it spent (kept in `usage` for the caller to record).

    With `remote=False` (the workspace forbids outside AI) only local providers are ever a route, so nothing can be sent out.
    """

    def __init__(self, db: Session, settings: Settings, user: User, usage: dict | None = None, remote: bool = True):
        self.db, self.settings, self.user, self.remote = db, settings, user, remote
        self.usage = usage if usage is not None else {}  # {provider: {"tokens": n, "calls": n}}
        self.last_provider: str | None = None
        self.last_empty = False  # whether any route answered the last `ask` with an empty reply
        self._keys: dict[str, tuple[str | None, str]] = {}

    def key(self, provider: str) -> tuple[str | None, str]:
        if provider == "ollama":
            return providers.LOCAL_KEY, "local"  # a placeholder: the local provider is never sent a key
        if provider not in self._keys:
            self._keys[provider] = resolve_key(self.db, self.settings, self.user, provider)
        return self._keys[provider]

    def routes(self, task: str) -> list[Route]:
        found = []
        for name, tier in routes_for(task, self.settings):
            provider = providers.ALL_PROVIDERS[name]
            if not self.remote and not is_local(provider):
                continue
            key, origin = self.key(name)
            if key or not provider.needs_key:
                found.append(Route(provider, tier, key or "", origin))
        return found

    def configured(self) -> bool:
        if self.remote and any(self.key(name)[0] for name in providers.PROVIDERS):
            return True
        return local_models.is_ready(self.settings) and bool(self.settings.local_tasks)

    def budget_tpm(self, task: str) -> int:
        """Token budget that sizes the evidence: the first provider that can answer (its context for a local model)."""
        routes = self.routes(task)
        return providers.token_budget(routes[0].provider, self.settings) if routes else self.settings.groq_tpm

    def day_quota_left(self, task: str) -> int | None:
        """Requests the task's routes may still make today: None when any route has no daily limit (a local
        model has none), else the most any one route has left."""
        left = [providers.day_quota_left(route.provider, self.settings) for route in self.routes(task)]
        if not left or any(value is None for value in left):
            return None
        return max(left)

    def ask(self, task: str, system: str, prompt: str, completion: int, effort: str,
            max_wait: float | None = None, headroom: float = 0) -> tuple[str | None, str]:
        """Try each provider for `task` in order. Returns (text, status); status is the last failure if none answer.

        `headroom` (off by default) adds room for hidden reasoning to each call's completion limit.
        A reply with no text counts as "empty": the next route is tried, `last_empty` is set and the tokens it
        used are still recorded in `usage`.
        """
        routes = self.routes(task)
        self.last_empty = False
        if not routes:
            return None, "not_configured"
        status = "unavailable"
        for index, route in enumerate(routes):
            last = index == len(routes) - 1
            wait = max_wait if last or max_wait is None else min(max_wait, FALLBACK_WAIT_SECONDS)
            # The first provider's budget sized the evidence; a fallback may have a smaller one, so trim to fit it.
            body = prompt if index == 0 else prompt[:providers.prompt_room(route.provider, self.settings, system, completion)]
            text, status, tokens = providers.call(route.provider, route.key, self.settings, system,
                                                  body, completion, effort, wait, route.tier, headroom)
            if status == "empty":
                self.last_empty = True
            if tokens:
                spent = self.usage.setdefault(route.provider.name, {"tokens": 0, "calls": 0})
                spent["tokens"] += tokens
                spent["calls"] += 1
            if text is not None:
                self.last_provider = route.provider.name
                return text, "ok"
        return None, status
