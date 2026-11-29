"""Shared database engine creation and FastAPI microservice factory."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import ServiceUrls, ensure_backend_on_path, internal_secret, service_db_url
from .rpc import ServiceClient
from .topology import SERVICE_TABLES, clone_service_metadata


def create_service_app(
    service_name: str,
    *,
    title: str,
    database_url: str | None = None,
    isolated_tables: bool = True,
    urls: ServiceUrls | None = None,
    secret: str = "",
    lifespan_extra: Callable[[FastAPI], Any] | None = None,
) -> FastAPI:
    """Create a standalone DevHive microservice with isolated schema ownership and /health."""
    ensure_backend_on_path()
    from app import logs
    from app.config import Settings
    from app.database import Base, make_engine
    from app.explain_runs import RunRefused
    from app.main import add_missing_columns, plain_refusal

    base_settings = Settings.from_env()
    resolved_db = service_db_url(service_name, database_url)
    settings = Settings(**{**base_settings.__dict__, "database_url": resolved_db})
    logs.configure(settings)

    engine = make_engine(resolved_db)
    if engine.dialect.name == "postgresql":
        schema_name = f"devhive_{service_name}" if isolated_tables else "devhive"
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema_name}"))

    if isolated_tables and service_name in SERVICE_TABLES:
        metadata = clone_service_metadata(Base.metadata, service_name)
        metadata.create_all(engine)
    else:
        Base.metadata.create_all(engine)
    add_missing_columns(engine)

    service_urls = urls or ServiceUrls.from_env()
    shared_secret = internal_secret(secret or settings.secret)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if lifespan_extra is not None:
            async with lifespan_extra(app):
                yield
        else:
            yield

    app = FastAPI(title=title, lifespan=lifespan)
    app.state.service_name = service_name
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app.state.urls = service_urls
    app.state.internal_secret = shared_secret
    app.state.rpc = ServiceClient(service_name, service_urls, shared_secret)

    @app.exception_handler(StarletteHTTPException)
    async def clean_http_error(request: Request, exc: StarletteHTTPException):
        if isinstance(exc.detail, str):
            exc = HTTPException(exc.status_code, plain_refusal(exc.detail), headers=exc.headers)
        return await http_exception_handler(request, exc)

    @app.exception_handler(RunRefused)
    async def run_refused(request: Request, exc: RunRefused):
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail, "reason": exc.reason})

    @app.get("/health")
    def health_check():
        with app.state.session_factory() as db:
            db.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "service": service_name,
            "isolated_tables": isolated_tables,
            "tables": list(SERVICE_TABLES.get(service_name, ())),
        }

    return app
