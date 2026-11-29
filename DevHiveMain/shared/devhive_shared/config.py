"""Shared path resolution, service URLs, and per-service configuration."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

DEVHIVE_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = DEVHIVE_ROOT / "backend"
SERVICE_DATA_DIR = DEVHIVE_ROOT / "data" / "services"


def ensure_backend_on_path() -> None:
    """Allow microservices to reuse core RAG, GitHub, and security primitives cleanly."""
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)
    shared_str = str(DEVHIVE_ROOT / "shared")
    if shared_str not in sys.path:
        sys.path.insert(0, shared_str)


@dataclass(frozen=True)
class ServiceUrls:
    """Downstream HTTP URLs for the DevHive microservice mesh."""
    gateway: str
    identity: str
    indexer: str
    timeline: str
    ai_orchestrator: str

    @classmethod
    def from_env(cls) -> ServiceUrls:
        return cls(
            gateway=os.getenv("DEVHIVE_GATEWAY_URL", "http://127.0.0.1:8000").rstrip("/"),
            identity=os.getenv("DEVHIVE_IDENTITY_URL", "http://127.0.0.1:8001").rstrip("/"),
            indexer=os.getenv("DEVHIVE_INDEXER_URL", "http://127.0.0.1:8002").rstrip("/"),
            timeline=os.getenv("DEVHIVE_TIMELINE_URL", "http://127.0.0.1:8003").rstrip("/"),
            ai_orchestrator=os.getenv("DEVHIVE_AI_URL", "http://127.0.0.1:8004").rstrip("/"),
        )


def service_db_url(service_name: str, override: str | None = None) -> str:
    """Resolve the database URL for `service_name` with isolated SQLite fallback."""
    if override:
        return override
    env_key = f"DEVHIVE_{service_name.upper()}_DB_URL"
    if os.getenv(env_key):
        return os.environ[env_key]
    SERVICE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    db_file = (SERVICE_DATA_DIR / f"{service_name}.db").resolve()
    return f"sqlite:///{db_file.as_posix()}"


def internal_secret(secret: str = "") -> str:
    """Shared HMAC secret authenticating service-to-service `/internal/*` calls."""
    return (
        os.getenv("DEVHIVE_INTERNAL_SECRET")
        or secret
        or os.getenv("DEVHIVE_SECRET")
        or "devhive-internal-service-secret-dev"
    )
