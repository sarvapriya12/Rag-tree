"""The public /health report and the start-up warm-up. Never put a URL, a key or a token in the report."""
import logging
from datetime import datetime, timezone
from sqlalchemy import select, text
from . import intent_model, local_models, rag, rerank
from .config import Settings
from .models import WeeklySyncRun

VERSION = "0.3.0"


def local_model_status(settings) -> dict:
    """Whether the local model is switched on, reachable and has its models. Never contains the URL."""
    return local_models.health(settings)


def intent_model_status(settings) -> dict:
    """Whether the small intent classifier is switched on and its file is usable with the embedding model in use."""
    return {"mode": settings.intent_model, "ready": intent_model.load(settings) is not None}


def reranker_status(settings) -> dict:
    """Whether a cross-encoder is named and already in memory. Never loads it, never contains the model name or a path."""
    return {"configured": bool(settings.rerank_model), "loaded": rerank.loaded(settings)}


def _weekly_sync(app_state) -> dict:
    # Imported here: scheduler imports syncing, which would make a cycle with this module at start-up.
    from . import scheduler
    settings = app_state.settings
    enabled = bool(settings.weekly_sync_enabled)
    next_run = scheduler.next_run(datetime.now(timezone.utc), settings.weekly_sync_hour).isoformat() if enabled else None
    out = {"enabled": enabled, "next_run": next_run, "last_week": None, "completed_at": None,
           "branches_completed": None, "branches_failed": None}
    try:
        with app_state.session_factory() as db:
            run = db.scalars(select(WeeklySyncRun).order_by(WeeklySyncRun.week.desc()).limit(1)).first()
            if run:
                out.update(last_week=run.week,
                           completed_at=run.completed_at.isoformat() if run.completed_at else None,
                           branches_completed=run.branches_completed, branches_failed=run.branches_failed)
    except Exception:  # a database problem is reported by the "database" field, not by an error here
        logging.getLogger("devhive").warning("Weekly sync status unavailable", exc_info=True)
    return out


def report(app_state) -> dict:
    settings = app_state.settings
    try:
        with app_state.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        database = "ok"
    except Exception:
        logging.getLogger("devhive").warning("Health check: database query failed", exc_info=True)
        database = "error"
    return {
        "status": "ok" if database == "ok" else "degraded",
        "version": VERSION,
        "database": database,
        "embedding": {"mode": "semantic" if settings.embedding_model else "lexical",
                      "profile": rag.embedding_profile(settings),
                      "loaded": bool(settings.embedding_model) and rag._load_model.cache_info().currsize > 0},
        "reranker": reranker_status(settings),
        "local_model": local_model_status(settings),
        "intent_model": intent_model_status(settings),
        "query_expansion": settings.query_expansion,
        "weekly_sync": _weekly_sync(app_state),
    }


def warm(settings: Settings) -> None:
    """Load the embedding model, the reranker and the local model (each only if switched on) before the first question."""
    if settings.embedding_model:
        try:
            rag.embed("warm up", settings)
        except Exception:  # a missing model must not stop the API; the first query reports it
            logging.getLogger("devhive").warning("Embedding model warm-up failed", exc_info=True)
    if settings.rerank_model:
        try:
            rerank.get_model(settings)  # logs once and returns None when it cannot load
        except Exception:  # whatever happens, start-up goes on without it
            logging.getLogger("devhive").warning("Reranker warm-up failed", exc_info=True)
    local_models.warm(settings)
