"""Standalone AI, RAG Orchestrator & Explain Worker microservice (:8004)."""
from __future__ import annotations

from devhive_shared.config import ServiceUrls, ensure_backend_on_path
from devhive_shared.factory import create_service_app

ensure_backend_on_path()

from services.ai_orchestrator.routes import router as public_router  # noqa: E402


def create_ai_app(
    database_url: str | None = None,
    *,
    isolated_tables: bool = True,
    urls: ServiceUrls | None = None,
    secret: str = "",
):
    app = create_service_app(
        "ai_orchestrator",
        title="DevHive AI & RAG Orchestrator Service",
        database_url=database_url,
        isolated_tables=isolated_tables,
        urls=urls,
        secret=secret,
    )
    app.include_router(public_router)
    return app


app = create_ai_app()
