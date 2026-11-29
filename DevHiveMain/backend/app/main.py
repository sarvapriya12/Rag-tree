import logging
from contextlib import asynccontextmanager
from threading import Event, Thread
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from sqlalchemy import insert, inspect, select, text
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException
from . import explain_worker, health, logs
from .explain_runs import RunRefused
from .config import Settings
from .database import Base, make_engine
from .models import LLMCredential, UserLLMCredential
from .permissions import Permission
from .routes import auth, explain, history, memory, people, projects, questions, repositories
from .scheduler import weekly_sync_loop


def add_missing_columns(engine) -> None:
    """create_all never alters existing tables; add nullable columns introduced later."""
    wanted = {"file_chunks": {"start_line": "INTEGER", "end_line": "INTEGER", "symbol": "VARCHAR(200)",
                              "context": "TEXT", "boilerplate": "BOOLEAN"},
              "tcc_records": {"code": "TEXT", "file_path": "VARCHAR(500)", "business_before": "TEXT",
                              "business_after": "TEXT", "files_changed_json": "TEXT", "covered_shas_json": "TEXT",
                              "commit_range": "VARCHAR(100)", "source": "VARCHAR(40)", "dev_push_count": "INTEGER",
                              "repo_push_count": "INTEGER", "updated_at": "TIMESTAMP"},
              "explain_runs": {"rev": "INTEGER DEFAULT 0"},
              "explain_parts": {"rev": "INTEGER DEFAULT 0"},
              "users": {"password_set": "BOOLEAN", "email_verified": "BOOLEAN"},
              "memberships": {"repo_limited": "BOOLEAN"},
              "invitations": {"repository_ids_json": "TEXT"}}
    inspector = inspect(engine)
    schema = "devhive" if engine.dialect.name == "postgresql" else None
    with engine.begin() as connection:
        for table, columns in wanted.items():
            if not inspector.has_table(table, schema=schema):
                continue
            present = {c["name"] for c in inspector.get_columns(table, schema=schema)}
            qualified = f"{schema}.{table}" if schema else table
            for name, kind in columns.items():
                if name not in present:
                    connection.execute(text(f"ALTER TABLE {qualified} ADD COLUMN {name} {kind}"))
                    if table in {"explain_runs", "explain_parts"} and name == "rev":
                        connection.execute(text(f"UPDATE {qualified} SET rev = 0 WHERE rev IS NULL"))
                    if table == "users" and name == "email_verified":
                        # Accounts that exist when the column is added are trusted; accounts created later must prove
                        # their email. This runs only in the run that adds the column, never on later starts.
                        true = "TRUE" if engine.dialect.name == "postgresql" else "1"
                        connection.execute(text(f"UPDATE {qualified} SET email_verified = {true}"))


def copy_legacy_keys(engine) -> int:
    """Copy each Groq key saved in the old single-provider table into llm_credentials, unless the person already
    has one there. The same ciphertext is copied (nothing is decrypted), in one transaction, so running it again
    changes nothing. The old rows are left in place. Returns how many keys were copied."""
    has_new = select(LLMCredential.user_id).where(
        LLMCredential.user_id == UserLLMCredential.user_id, LLMCredential.provider == "groq").exists()
    with engine.begin() as connection:
        rows = connection.execute(select(UserLLMCredential.user_id, UserLLMCredential.key_ciphertext,
                                         UserLLMCredential.updated_at).where(~has_new)).all()
        if rows:
            connection.execute(insert(LLMCredential), [
                {"user_id": user_id, "provider": "groq", "key_ciphertext": ciphertext, "updated_at": updated}
                for user_id, ciphertext, updated in rows])
    if rows:
        logging.getLogger("devhive").info("Copied %d Groq key(s) from the old key table", len(rows))
    return len(rows)


# What a person sees when a permission check refuses them. The checks raise "<permission> denied", which means
# little to a reader; the audit log keeps the permission name, only the sentence in the response changes.
PLAIN_REFUSALS = {
    "manage_members": "Only the owner or an admin can change who is in this workspace.",
    "view_audit": "Only the owner or an admin can read the audit log.",
    "create_repository": "Only the owner or an admin can add or remove repositories.",
    "write_tcc": "Your role cannot write notes.",
}
OWNER_ONLY_REFUSAL = ("Only the project owner can manage permissions", "Only the workspace owner can do this.")


def plain_refusal(detail: str) -> str:
    if detail == OWNER_ONLY_REFUSAL[0]:
        return OWNER_ONLY_REFUSAL[1]
    name = detail.removesuffix(" denied")
    if name != detail and name in {p.name.lower() for p in Permission}:
        return PLAIN_REFUSALS.get(name, "Your role does not allow this.")
    return detail


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    logs.configure(settings)
    engine = make_engine(settings.database_url)
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.execute(text("CREATE SCHEMA IF NOT EXISTS devhive"))
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    copy_legacy_keys(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = Event()
        worker = None
        pool = None
        if settings.warm_model:
            Thread(target=health.warm, args=(settings,), name="devhive-warm", daemon=True).start()
        if settings.weekly_sync_enabled:
            worker = Thread(target=weekly_sync_loop,
                            args=(stop, app.state.session_factory, settings),
                            name="devhive-weekly-sync", daemon=True)
            worker.start()
        if settings.explain_worker:
            # Explain runs live in the database, so these threads pick up where a restart left off.
            pool = explain_worker.WorkerPool(app.state.session_factory, settings, stop)
            app.state.explain_pool = pool
            pool.start()
        try:
            yield
        finally:
            stop.set()
            if worker:
                worker.join(timeout=2)
            if pool:
                pool.join(timeout=2)
                app.state.explain_pool = None

    app = FastAPI(title="DevHive Main", version="0.3.0", lifespan=lifespan,
                  description="Modular monolith for GitHub projects, permissions and engineering memory")
    app.state.settings = settings
    app.state.engine = engine
    app.state.explain_pool = None
    app.state.session_factory = sessionmaker(engine, expire_on_commit=False)

    @app.exception_handler(StarletteHTTPException)
    async def plain_refusals(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 403 and isinstance(exc.detail, str):
            exc.detail = plain_refusal(exc.detail)
        return await http_exception_handler(request, exc)

    @app.exception_handler(RunRefused)
    async def run_refused(request: Request, exc: RunRefused):
        # The page reads `detail` like any other error and `reason` to tell the cases apart.
        return JSONResponse({"detail": exc.detail, "reason": exc.reason}, status_code=exc.status)

    @app.get("/health")
    def health_report():
        return health.report(app.state)

    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(people.router)
    app.include_router(repositories.router)
    app.include_router(memory.router)
    app.include_router(explain.router)
    app.include_router(questions.router)
    app.include_router(history.router)
    return app


app = create_app()
