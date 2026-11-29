"""What each workspace has spent on AI today, and the optional daily cap on it."""

import time
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from .config import Settings
from .models import LLMUsage


# Providers that run on this machine: their tokens cost nothing, so they never count toward the daily cap.
FREE_PROVIDERS = frozenset({"ollama"})
_UPSERT = {"sqlite": sqlite.insert, "postgresql": postgresql.insert}


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def record(db: Session, project_id: str, spent: dict) -> None:
    """Add {provider: {"tokens": n, "calls": n}} to today's totals. The caller commits.

    One INSERT ... ON CONFLICT DO UPDATE per provider, so two answers that finish at the same moment on the
    first call of the day add to the same row instead of both inserting it.
    """
    day = today()
    dialect = db.get_bind().dialect.name
    for provider, amount in spent.items():
        if not amount.get("calls"):
            continue
        tokens, calls = int(amount["tokens"]), int(amount["calls"])
        if dialect in _UPSERT:
            statement = _UPSERT[dialect](LLMUsage).values(project_id=project_id, day=day, provider=provider,
                                                          tokens=tokens, calls=calls)
            db.execute(statement.on_conflict_do_update(
                index_elements=["project_id", "day", "provider"],
                set_={"tokens": LLMUsage.tokens + statement.excluded.tokens,
                      "calls": LLMUsage.calls + statement.excluded.calls}))
            continue
        row = db.get(LLMUsage, (project_id, day, provider))  # another database: read, then write
        if row is None:
            db.add(LLMUsage(project_id=project_id, day=day, provider=provider, tokens=tokens, calls=calls))
        else:
            row.tokens += tokens
            row.calls += calls


def used_today(db: Session, project_id: str) -> dict[str, dict]:
    rows = db.execute(select(LLMUsage).where(
        LLMUsage.project_id == project_id, LLMUsage.day == today()).execution_options(populate_existing=True)).scalars()
    return {row.provider: {"tokens": row.tokens, "calls": row.calls} for row in rows}


def over_cap(db: Session, settings: Settings, project_id: str) -> bool:
    cap = settings.workspace_daily_tokens
    if not cap:
        return False
    total = db.execute(select(func.coalesce(func.sum(LLMUsage.tokens), 0)).where(
        LLMUsage.project_id == project_id, LLMUsage.day == today(),
        LLMUsage.provider.notin_(FREE_PROVIDERS))).scalar_one()
    return int(total) >= cap
