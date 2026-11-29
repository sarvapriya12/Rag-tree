"""Standalone Identity, Workspace & RBAC microservice entrypoint (:8001)."""
from __future__ import annotations

from devhive_shared.config import ServiceUrls, ensure_backend_on_path
from devhive_shared.factory import create_service_app

ensure_backend_on_path()

from app.routes import auth, people, projects  # noqa: E402
from services.identity.internal import router as internal_router  # noqa: E402


def create_identity_app(
    database_url: str | None = None,
    *,
    isolated_tables: bool = True,
    urls: ServiceUrls | None = None,
    secret: str = "",
):
    app = create_service_app(
        "identity",
        title="DevHive Identity & Access Service",
        database_url=database_url,
        isolated_tables=isolated_tables,
        urls=urls,
        secret=secret,
    )
    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(people.router)
    app.include_router(internal_router)
    return app


app = create_identity_app()
