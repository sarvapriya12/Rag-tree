"""The optional local model (Ollama): is it configured, allowed, reachable and pulled, and a warm-up.

Nothing here runs unless DEVHIVE_OLLAMA_MODEL and DEVHIVE_LOCAL_TASKS are both set. The report never
contains the Ollama URL: it is shown on /health and in the AI summary. `providers` imports this module
(for `mark_unreachable`), so it must not import `providers` or `router` at module level.
"""

import logging
import time
from datetime import datetime, timezone
from threading import Lock
from urllib.parse import urlparse
import httpx
from .config import Settings

log = logging.getLogger("devhive.local")

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
CACHE_SECONDS = 30
REMOTE_REFUSED = "DEVHIVE_OLLAMA_URL is not on this machine; set DEVHIVE_OLLAMA_ALLOW_REMOTE=true to allow it"

_cache: dict[tuple, tuple[float, dict]] = {}  # (url, model, fast model) -> (monotonic time, health)
_lock = Lock()


def configured(settings: Settings) -> bool:
    """A model is named and at least one job is handed to it."""
    return bool(settings.ollama_model) and bool(settings.local_tasks)


def url_allowed(settings: Settings) -> bool:
    """The UI says "answered on this machine", so a URL on another machine needs an explicit yes."""
    try:
        host = (urlparse(settings.ollama_url).hostname or "").lower()
    except ValueError:
        return False
    return host in LOOPBACK or settings.ollama_allow_remote


def _report(settings: Settings, **fields) -> dict:
    out = {"enabled": False, "reachable": None, "model": settings.ollama_model or None, "model_present": None,
           "fast_model_present": None, "tasks": list(settings.local_tasks), "checked_at": None, "error": None}
    out.update(fields)
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _probe(settings: Settings) -> dict:
    """Ask Ollama which models it has. One short request; the answer is cached by `health`."""
    out = _report(settings, enabled=True, checked_at=_now())
    try:
        response = httpx.get(f"{settings.ollama_url.rstrip('/')}/api/tags", timeout=httpx.Timeout(2.0, connect=1.0))
        if response.status_code != 200:
            out.update(reachable=False, error=f"HTTP {response.status_code}")
        else:
            data = response.json()
            models = data.get("models") if isinstance(data, dict) else None
            if not isinstance(models, list):
                out.update(reachable=False, error="BadResponse")
            else:
                names = {m["name"] for m in models if isinstance(m, dict) and isinstance(m.get("name"), str)}

                def present(model: str) -> bool:
                    return model in names or f"{model}:latest" in names

                out.update(reachable=True, model_present=present(settings.ollama_model),
                           fast_model_present=present(settings.ollama_fast_model) if settings.ollama_fast_model else None)
    except (httpx.HTTPError, ValueError) as exc:
        out.update(reachable=False, error=exc.__class__.__name__)
    if not out["reachable"]:
        log.warning("Local model is not reachable (%s); its routes are skipped for %d s", out["error"], CACHE_SECONDS)
    elif not out["model_present"]:
        log.warning("Local model %s is not pulled; its routes are skipped for %d s", settings.ollama_model, CACHE_SECONDS)
    return out


def health(settings: Settings, force: bool = False) -> dict:
    """The report shown on /health. Cached for CACHE_SECONDS; no network call unless the host is switched on."""
    if not configured(settings):
        return _report(settings)
    if not url_allowed(settings):
        return _report(settings, error=REMOTE_REFUSED)
    key = (settings.ollama_url, settings.ollama_model, settings.ollama_fast_model)
    with _lock:
        hit = _cache.get(key)
        if hit and not force and time.monotonic() - hit[0] < CACHE_SECONDS:
            return {**hit[1], "tasks": list(settings.local_tasks)}
    result = _probe(settings)
    with _lock:
        _cache[key] = (time.monotonic(), result)
    return {**result, "tasks": list(settings.local_tasks)}


def is_ready(settings: Settings, tier: str = "main") -> bool:
    """Configured, allowed, reachable and the model pulled. The fast tier also needs the fast model, when one is set."""
    if not (configured(settings) and url_allowed(settings)):
        return False
    report = health(settings)
    if not (report["reachable"] and report["model_present"]):
        return False
    return not (tier == "fast" and settings.ollama_fast_model and report["fast_model_present"] is False)


def mark_unreachable(reason: str) -> None:
    """A call just failed to connect: treat the host as down for CACHE_SECONDS so the next call skips it."""
    with _lock:
        now, stamp = time.monotonic(), _now()
        for key, (_, report) in list(_cache.items()):
            _cache[key] = (now, {**report, "reachable": False, "error": reason, "checked_at": stamp})
    log.warning("Local model call failed (%s); its routes are skipped for %d s", reason, CACHE_SECONDS)


def warm(settings: Settings) -> None:
    """Load the model into memory with a one-token call, so the first real call does not wait for it."""
    if not is_ready(settings):
        return
    from . import providers  # here, not at the top: providers imports this module
    try:
        text, status, _ = providers.call(providers.OLLAMA, providers.LOCAL_KEY, settings, "Reply with one word.",
                                         "Hello", 1, "low", 5)
        if status != "ok":
            log.warning("Local model warm-up did not complete (%s)", status)
    except Exception:  # a failed warm-up must never stop the API
        log.warning("Local model warm-up failed", exc_info=True)
