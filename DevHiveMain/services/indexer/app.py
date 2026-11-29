"""Standalone Repository Sync, Chunking & RAG Search microservice (:8002)."""
from __future__ import annotations

from devhive_shared.config import ServiceUrls, ensure_backend_on_path
from devhive_shared.factory import create_service_app

ensure_backend_on_path()

from services.indexer.internal import router as internal_router  # noqa: E402
from services.indexer.routes import router as public_router  # noqa: E402


def create_indexer_app(
    database_url: str | None = None,
    *,
    isolated_tables: bool = True,
    urls: ServiceUrls | None = None,
    secret: str = "",
):
    app = create_service_app(
        "indexer",
        title="DevHive Repository Indexer & RAG Search Service",
        database_url=database_url,
        isolated_tables=isolated_tables,
        urls=urls,
        secret=secret,
    )
    app.include_router(public_router)
    app.include_router(internal_router)
    return app


app = create_indexer_app()
