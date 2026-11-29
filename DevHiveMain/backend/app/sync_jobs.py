"""One sync per (repository, branch) at a time, and a status row that says how the last one went.

Status rows are written only before and after the sync, never during it, because SQLite has one writer and
the sync's own transaction holds it once commits are flushed. The current stage lives in memory.
"""

import json
import logging
import time
from datetime import datetime, timezone
from threading import Lock, Thread

from fastapi import HTTPException
from sqlalchemy import select, update

from .config import Settings
from .models import (BranchSnapshot, BranchEmbeddingState, BranchSyncStatus, MemoryChunk, Project, Repository,
                     now)
from .rag import _features, branch_file_chunks, embedding_profile
from .syncing import sync_branch


logger = logging.getLogger("devhive.sync")
_LOCK = Lock()
_RUNNING: set[tuple[str, str]] = set()
_STAGE: dict[tuple[str, str], str] = {}
INTERRUPTED = "Interrupted: the server restarted during this sync."


class SyncBusy(Exception):
    """Another sync of this branch is running in this process."""


def iso(value) -> str | None:
    """ISO 8601 with a zone; SQLite returns naive UTC datetimes."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def is_running(repo_id: str, branch: str) -> bool:
    with _LOCK:
        return (repo_id, branch) in _RUNNING


def running_branches(repo_id: str) -> list[str]:
    with _LOCK:
        return sorted(branch for repo, branch in _RUNNING if repo == repo_id)


def stage(repo_id: str, branch: str) -> str | None:
    return _STAGE.get((repo_id, branch))


def user_message(exc: Exception) -> str:
    """A failure in words a person can act on; the full traceback goes to the server log instead."""
    if isinstance(exc, HTTPException):
        text = str(exc.detail)
    else:
        text = f"Sync failed ({type(exc).__name__}). See the server log."
    return text[:300]


def _take(key: tuple[str, str]) -> None:
    with _LOCK:
        if key in _RUNNING:
            raise SyncBusy(f"{key[1]} is already syncing")
        _RUNNING.add(key)


def _release(key: tuple[str, str]) -> None:
    with _LOCK:
        _RUNNING.discard(key)
        _STAGE.pop(key, None)


def _mark_running(factory, repo_id: str, branch: str, actor_id: str | None, trigger: str) -> datetime:
    started = now()
    with factory() as db:
        row = db.get(BranchSyncStatus, (repo_id, branch))
        if row is None:
            row = BranchSyncStatus(repository_id=repo_id, branch=branch)
            db.add(row)
        row.state, row.trigger, row.started_at = "running", trigger, started
        row.finished_at, row.error, row.actor_id = None, None, actor_id
        db.commit()
    return started


def _mark_failed(factory, repo_id: str, branch: str, error: str) -> None:
    try:
        with factory() as db:
            row = db.get(BranchSyncStatus, (repo_id, branch))
            if row is None:
                row = BranchSyncStatus(repository_id=repo_id, branch=branch)
                db.add(row)
            row.state, row.finished_at, row.error = "failed", now(), error
            db.commit()
    except Exception:  # the original failure matters more than a failed note about it
        logger.exception("Could not record the failed sync of %s/%s", repo_id, branch)


def _mark_done(factory, repo_id: str, branch: str, result: dict) -> dict:
    with factory() as db:
        row = db.get(BranchSyncStatus, (repo_id, branch))
        finished = now()
        row.state, row.finished_at, row.last_success_at, row.error = "done", finished, finished, None
        row.imported = result["imported"]
        row.head_sha = result.get("snapshot_sha")
        row.indexed_files = result["indexed_files"]
        row.eligible_files = result.get("eligible_files")
        row.file_cap = result.get("file_cap")
        row.file_chunks = result["file_chunks"]
        row.partial = bool(result["partial"])
        row.partial_reasons = json.dumps(result.get("reasons") or [])
        db.commit()
        return coverage_for(db, repo_id, branch)


def _execute(factory, settings: Settings, repo_id: str, branch: str, *, actor_id: str | None,
             trigger: str, limit: int, github_for) -> dict:
    """The sync itself. The caller holds the slot and has written the running row."""
    key = (repo_id, branch)
    began = time.monotonic()
    state, result = "failed", {}
    try:
        with factory() as db:
            repo = db.get(Repository, repo_id)
            from types import SimpleNamespace
            from sqlalchemy import inspect as sa_inspect
            project = (db.get(Project, repo.project_id) if sa_inspect(db.get_bind()).has_table("projects") else SimpleNamespace(id=repo.project_id, owner_id=actor_id or repo.created_by)) if repo else None
            if repo is None or project is None:
                raise HTTPException(404, "Repository not found")
            github = github_for(db, repo, project)
            result = sync_branch(db, settings, github, repo, project, branch, limit, actor_id=actor_id,
                                 progress=lambda step: _STAGE.__setitem__(key, step))
        result = {**result, "coverage": _mark_done(factory, repo_id, branch, result)}
        state = "done"
        return result
    except Exception as exc:
        if not isinstance(exc, HTTPException):
            logger.exception("Sync of %s/%s failed", repo_id, branch)
        _mark_failed(factory, repo_id, branch, user_message(exc))
        raise
    finally:
        # One line per sync, with counts only: never a token or a path.
        logger.info("sync repo=%s branch=%s trigger=%s state=%s ms=%d imported=%s indexed=%s eligible=%s",
                    repo_id, branch, trigger, state, (time.monotonic() - began) * 1000,
                    result.get("imported"), result.get("indexed_files"), result.get("eligible_files"))
        _release(key)


def warm_features(factory, settings: Settings, repo_id: str, branch: str) -> None:
    """Build the search features of the branch now, so the first question after a sync does not.

    Every sync changes the chunk ids, which empties the repository's feature cache; the first question would
    then decode every embedding under the cache lock. Runs after the slot is released. A failure is logged and
    ignored: the question builds the features itself, as it did before.
    """
    try:
        with factory() as db:
            chunks = list(db.execute(select(MemoryChunk).where(
                MemoryChunk.repository_id == repo_id, MemoryChunk.branch == branch)
                .order_by(MemoryChunk.id)).scalars().all())
            chunks += branch_file_chunks(db, settings, repo_id, branch)
            _features(db, repo_id, chunks)
    except Exception:
        logger.warning("Could not warm the search features of %s/%s", repo_id, branch, exc_info=True)


def run_sync(factory, settings: Settings, repo_id: str, branch: str, *, actor_id: str | None, trigger: str,
             limit: int, github_for) -> dict:
    """Run one sync under the branch's slot and record its status. Raises SyncBusy when the slot is taken.

    `github_for(db, repo, project)` returns the GitHub client (the route and the scheduler pick it differently).
    Returns sync_branch's result plus "coverage"; re-raises the sync's exception after recording `failed`.
    """
    key = (repo_id, branch)
    _take(key)
    try:
        _mark_running(factory, repo_id, branch, actor_id, trigger)
    except BaseException:
        _release(key)
        raise
    result = _execute(factory, settings, repo_id, branch, actor_id=actor_id, trigger=trigger,
                      limit=limit, github_for=github_for)
    warm_features(factory, settings, repo_id, branch)  # the slot was released when _execute returned
    return result


def start_background(factory, settings: Settings, repo_id: str, branch: str, *, actor_id: str | None,
                     limit: int, github_for, after=None) -> dict:
    """Take the slot now (SyncBusy if taken), then run the sync in a daemon thread; `after()` runs on success
    (the route passes the summary scheduling). Returns {"branch", "state": "running", "trigger": "manual", "started_at"}."""
    key = (repo_id, branch)
    _take(key)
    try:
        started = _mark_running(factory, repo_id, branch, actor_id, "manual")
    except BaseException:
        _release(key)
        raise

    def work() -> None:
        try:
            _execute(factory, settings, repo_id, branch, actor_id=actor_id, trigger="manual",
                     limit=limit, github_for=github_for)
        except Exception:  # already logged and recorded as failed; nobody is waiting on this thread
            return
        if after is not None:
            try:
                after()
            except Exception:
                logger.warning("After-sync step failed for %s/%s", repo_id, branch, exc_info=True)
        warm_features(factory, settings, repo_id, branch)

    Thread(target=work, name="devhive-sync", daemon=True).start()
    return {"branch": branch, "state": "running", "trigger": "manual", "started_at": iso(started)}


def coverage_for(db, repo_id: str, branch: str) -> dict:
    """How much of the branch the index holds. `known` is false for branches synced before counts were kept."""
    row = db.get(BranchSyncStatus, (repo_id, branch))
    if row is not None and row.eligible_files is not None:
        return {"indexed_files": row.indexed_files, "eligible_files": row.eligible_files,
                "file_cap": row.file_cap, "partial": bool(row.partial),
                "reasons": json.loads(row.partial_reasons) if row.partial_reasons else [], "known": True}
    snapshot = db.get(BranchSnapshot, (repo_id, branch))
    if snapshot is not None:
        return {"indexed_files": snapshot.indexed_files, "eligible_files": None, "file_cap": None,
                "partial": bool(snapshot.partial), "reasons": [], "known": False}
    return {"indexed_files": None, "eligible_files": None, "file_cap": None,
            "partial": False, "reasons": [], "known": False}


def coverage_note(coverage: dict, branch: str) -> str:
    """One italic line for answers that were built without a model, or "" when the index is complete."""
    if not coverage.get("partial"):
        return ""
    if coverage.get("known") and coverage.get("indexed_files") is not None and coverage.get("eligible_files") is not None:
        return (f"_This index covers {coverage['indexed_files']:,} of {coverage['eligible_files']:,} files "
                f"on `{branch}`, so the answer may be in a file that was not indexed._")
    return (f"_This index may not cover every file on `{branch}`, "
            "so the answer may be in a file that was not indexed._")


def _weekly(settings: Settings) -> dict:
    from .scheduler import next_run  # the scheduler imports this module

    return {"enabled": settings.weekly_sync_enabled, "day": "Sunday",
            "local_time": f"{settings.weekly_sync_hour:02d}:00", "time_zone": "Asia/Kolkata",
            "next_run": next_run(datetime.now(timezone.utc), settings.weekly_sync_hour).isoformat()
            if settings.weekly_sync_enabled else None}


def status_json(db, settings: Settings, repo_id: str, branch: str) -> dict:
    """The last sync of a branch as the UI shows it. A row left "running" by a restart becomes "failed"."""
    row = db.get(BranchSyncStatus, (repo_id, branch))
    snapshot = db.get(BranchSnapshot, (repo_id, branch))
    running = is_running(repo_id, branch)
    if row is not None and row.state == "running" and not running:
        changed = db.execute(update(BranchSyncStatus).where(
            BranchSyncStatus.repository_id == repo_id, BranchSyncStatus.branch == branch,
            BranchSyncStatus.state == "running").values(
            state="failed", finished_at=now(), error=INTERRUPTED))
        db.commit()
        if changed.rowcount:
            db.refresh(row)
    embedding = db.get(BranchEmbeddingState, (repo_id, branch))
    body = {"branch": branch, "state": "never", "trigger": None, "stage": None, "started_at": None,
            "finished_at": None, "last_success_at": None, "error": None, "imported": 0, "head_sha": None,
            "needs_reindex": snapshot is not None and (
                embedding is None or embedding.profile != embedding_profile(settings)),
            "coverage": coverage_for(db, repo_id, branch), "weekly": _weekly(settings)}
    if row is not None:
        body.update(state="running" if running else row.state, trigger=row.trigger, stage=stage(repo_id, branch),
                    started_at=iso(row.started_at), finished_at=iso(row.finished_at),
                    last_success_at=iso(row.last_success_at), error=row.error, imported=row.imported or 0,
                    head_sha=row.head_sha or (snapshot.head_sha if snapshot else None))
    elif snapshot is not None:
        body.update(state="running" if running else "done", stage=stage(repo_id, branch),
                    finished_at=iso(snapshot.indexed_at), last_success_at=iso(snapshot.indexed_at),
                    head_sha=snapshot.head_sha)
    elif running:
        body.update(state="running", stage=stage(repo_id, branch))
    return body
