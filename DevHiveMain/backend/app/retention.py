"""Delete old rows so the tables that only ever grew stop growing.

The scheduler calls `purge` once a day. Each table is cleaned in its own transaction, so a failure in one
leaves the others done. The limits are the ones the How it works page states for the question log.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, or_
from sqlalchemy.orm import aliased, sessionmaker

from .answer_cache import MAX_AGE as ANSWER_CACHE_AGE
from .models import (AnswerCache, AuditEvent, BranchSnapshot, ExplainRun, FileExplanation, FileMeta, PasswordResetUse,
                     QuestionLog, SessionToken, WeeklySyncRun)

logger = logging.getLogger("devhive.scheduler")

PASSWORD_RESET_AGE = timedelta(days=30)
AUDIT_AGE = timedelta(days=365)
QUESTION_LOG_AGE = timedelta(days=90)
WEEKLY_RUN_AGE = timedelta(days=180)
EXPLAIN_RUN_AGE = timedelta(days=90)
EXPLAIN_STUCK_AGE = timedelta(days=7)  # an unfinished run nobody has touched for this long is dead
EXPLAIN_NOTE_UNUSED = timedelta(days=120)
EXPLAIN_NOTE_ORPHAN = timedelta(days=14)


def _statements(now: datetime) -> dict:
    """One DELETE per table: name -> statement."""
    snapshot = aliased(BranchSnapshot)
    meta = aliased(FileMeta)
    return {
        "session_tokens": delete(SessionToken).where(SessionToken.expires_at < now),
        "password_reset_uses": delete(PasswordResetUse).where(PasswordResetUse.used_at < now - PASSWORD_RESET_AGE),
        "audit_events": delete(AuditEvent).where(AuditEvent.created_at < now - AUDIT_AGE),
        "question_log": delete(QuestionLog).where(QuestionLog.created_at < now - QUESTION_LOG_AGE),
        # `week` is the Sunday's date as text, so it compares as text.
        "weekly_sync_runs": delete(WeeklySyncRun).where(
            WeeklySyncRun.week < (now - WEEKLY_RUN_AGE).date().isoformat()),
        # Too old, or built for a commit the branch has moved past (the key holds the commit, so it can never be served).
        "answer_cache": delete(AnswerCache).where(
            (AnswerCache.created_at < now - ANSWER_CACHE_AGE)
            | exists().where(snapshot.repository_id == AnswerCache.repository_id,
                             snapshot.branch == AnswerCache.branch, snapshot.head_sha != AnswerCache.head_sha)),
        # Old runs, and runs still "going" that nobody has touched for a week. Their steps and files go with them
        # (the foreign keys cascade).
        "explain_runs": delete(ExplainRun).where(or_(
            ExplainRun.created_at < now - EXPLAIN_RUN_AGE,
            ExplainRun.status.in_(("queued", "planning", "running", "synthesizing", "waiting", "paused"))
            & (ExplainRun.updated_at < now - EXPLAIN_STUCK_AGE))),
        # Saved file explanations: unused for four months, or for a file version no branch holds any more.
        "file_explanations": delete(FileExplanation).where(or_(
            FileExplanation.last_used_at < now - EXPLAIN_NOTE_UNUSED,
            (FileExplanation.created_at < now - EXPLAIN_NOTE_ORPHAN)
            & ~exists().where(meta.repository_id == FileExplanation.repository_id, meta.path == FileExplanation.path,
                              meta.content_hash == FileExplanation.content_hash))),
    }


def purge(factory: sessionmaker, now: datetime | None = None) -> dict:
    """Delete expired rows and return {table: rows deleted}. A table that fails is logged and counted as 0."""
    at = now or datetime.now(timezone.utc)
    counts = {}
    for table, statement in _statements(at).items():
        try:
            with factory() as db:
                counts[table] = db.execute(statement).rowcount or 0
                db.commit()
        except Exception:
            logger.exception("Retention could not clean %s", table)
            counts[table] = 0
    logger.info("Retention purge: %s", ", ".join(f"{table}={count}" for table, count in counts.items()))
    return counts
