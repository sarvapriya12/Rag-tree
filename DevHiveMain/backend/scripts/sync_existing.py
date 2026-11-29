"""Refresh previously indexed branches after an embedding model change."""

import json
import sys
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.github import GitHubClient  # noqa: E402
from app.indexing import embed_text  # noqa: E402
from app.main import app  # noqa: E402
from app.models import BranchEmbeddingState, BranchSnapshot, FileChunk, MemoryChunk, Project, Repository, User, now  # noqa: E402
from app.rag import embed_many, embedding_profile, invalidate_index  # noqa: E402
from app.routes.repositories import client_for_repository  # noqa: E402
from app.syncing import sync_branch  # noqa: E402


def _reembed_stored(db, settings, repo: Repository, branch: str) -> int:
    """Re-embed stored commit/file chunks locally when GitHub sync credentials are unavailable."""
    profile = embedding_profile(settings)
    mem_rows = db.execute(select(MemoryChunk).where(
        MemoryChunk.repository_id == repo.id, MemoryChunk.branch == branch)).scalars().all()
    if mem_rows:
        for chunk, vec in zip(mem_rows, embed_many([c.body for c in mem_rows], settings)):
            chunk.embedding_json = json.dumps(vec)
    file_rows = db.execute(select(FileChunk).where(
        FileChunk.repository_id == repo.id, FileChunk.branch == branch)).scalars().all()
    if file_rows:
        for chunk, vec in zip(file_rows, embed_many([embed_text(c.body, c.context) for c in file_rows], settings)):
            chunk.embedding_json = json.dumps(vec)
    state = db.get(BranchEmbeddingState, (repo.id, branch))
    if state is None:
        db.add(BranchEmbeddingState(repository_id=repo.id, branch=branch, profile=profile))
    else:
        state.profile = profile
        state.updated_at = now()
    db.commit()
    invalidate_index(repo.id)
    return len(mem_rows) + len(file_rows)


with app.state.session_factory() as db:
    settings = app.state.settings
    indexed = set(db.execute(select(MemoryChunk.repository_id, MemoryChunk.branch).distinct()).all())
    indexed.update(db.execute(select(BranchSnapshot.repository_id, BranchSnapshot.branch)).all())
    for repo_id, branch in sorted(indexed):
        repo = db.get(Repository, repo_id)
        if repo is None:
            continue
        project = db.get(Project, repo.project_id)
        owner = db.get(User, project.owner_id)
        result = None
        for idx, make_client in enumerate((
            lambda: client_for_repository(db, repo, project, owner, settings),
            lambda: GitHubClient(settings.github_token or None),
        )):
            try:
                result = sync_branch(db, settings, make_client(), repo, project, branch,
                                     audit_action="repository.sync.maintenance")
                break
            except HTTPException:
                db.rollback()
                if idx == 1:
                    break
        if result is not None:
            print(f"{repo.github_owner}/{repo.github_name} [{branch}]: "
                  f"{result['file_chunks']} code sections, {result['imported']} new commits, "
                  f"rebuilt={result['rebuilt_embeddings']}, profile={result['embedding_profile']}")
        else:
            count = _reembed_stored(db, settings, repo, branch)
            print(f"{repo.github_owner}/{repo.github_name} [{branch}]: "
                  f"offline re-embedded {count} chunks, profile={embedding_profile(settings)}")
