"""Reuse a finished model answer when nothing it depends on has changed.

The key covers the repository, branch, indexed commit, scope, depth, the question (case and spacing
ignored) and the asker's rights on that branch, so a cached answer is never shown to someone who could
not have produced it, and the retrieval settings (query expansion and the reranker), because they change what
evidence the answer was built from. A new commit on the branch changes the key, so older rows are never
served again; the retention pass (`retention.py`) removes them, and any row older than MAX_AGE.
"""

import hashlib
import json
import re
from datetime import timedelta
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session
from .config import Settings
from .models import AnswerCache, BranchSnapshot, now

MAX_AGE = timedelta(days=14)


def head_sha(db: Session, repo_id: str, branch: str) -> str | None:
    return db.execute(select(BranchSnapshot.head_sha).where(
        BranchSnapshot.repository_id == repo_id, BranchSnapshot.branch == branch)).scalar_one_or_none()


def retrieval_setting(settings: Settings) -> str:
    """The settings that change which evidence a question finds: query expansion and the reranker's name."""
    return f"expansion={settings.query_expansion};rerank={settings.rerank_model or 'off'}"


def make_key(repo_id: str, branch: str, sha: str, scope: list[str], depth: str, question: str, rights: int,
             retrieval: str = "", style: str = "explain") -> str:
    normal = re.sub(r"\s+", " ", question.strip().lower())
    items = [repo_id, branch, sha, sorted(scope), depth, normal, int(rights), retrieval]
    if style and style != "explain":
        items.append(style)
    raw = json.dumps(items)
    return hashlib.sha256(raw.encode()).hexdigest()


def lookup(db: Session, key: str) -> dict | None:
    row = db.get(AnswerCache, key)
    if row is None:
        return None
    try:
        return json.loads(row.payload)
    except ValueError:
        return None


def store(db: Session, key: str, repo_id: str, branch: str, sha: str, answer: dict) -> None:
    """Save an answer. The caller commits."""
    payload = json.dumps(jsonable_encoder(answer))
    row = db.get(AnswerCache, key)
    if row is None:
        db.add(AnswerCache(key=key, repository_id=repo_id, branch=branch, head_sha=sha, payload=payload))
    else:
        row.payload, row.created_at = payload, now()
