"""Internal RPC endpoints exposed by indexer-service to gateway, timeline, and ai_orchestrator."""
from __future__ import annotations

import json
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from devhive_shared.rpc import require_internal_service

router = APIRouter(prefix="/internal", tags=["Internal Indexer"], dependencies=[Depends(require_internal_service)])


class SearchIn(BaseModel):
    repository_id: str
    branch: str
    question: str
    depth: str = "medium"
    scope: list[str] = []


class UpsertTccChunkIn(BaseModel):
    branch: str
    commit_id: str
    text: str


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


@router.get("/projects/{project_id}/repositories")
def internal_project_repositories(project_id: str, request: Request, db: Session = Depends(_get_db)):
    from app.models import BranchSnapshot, ReadOnlyRepository, Repository
    from app.routes.repositories import repo_json
    from app.sync_jobs import status_json

    settings = request.app.state.settings
    rows = db.execute(select(Repository).where(Repository.project_id == project_id)
                      .order_by(Repository.created_at.desc())).scalars().all()
    repos_out = []
    repo_ids = [r.id for r in rows]
    for r in rows:
        ro = db.get(ReadOnlyRepository, r.id) is not None
        st = status_json(db, settings, r.id, r.default_branch)
        st.pop("weekly", None)
        repos_out.append({**repo_json(r, ro), "status": st})
    synced_any = (
        db.execute(select(BranchSnapshot.repository_id).where(BranchSnapshot.repository_id.in_(repo_ids)).limit(1)).first()
        is not None
        if repo_ids
        else False
    )
    return {"repositories": repos_out, "synced_any": synced_any}


@router.get("/repositories/{repo_id}")
def internal_repository(repo_id: str, db: Session = Depends(_get_db)):
    from app.models import ReadOnlyRepository, Repository
    from app.routes.repositories import repo_json

    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    ro = db.get(ReadOnlyRepository, repo.id)
    return {**repo_json(repo, ro is not None), "public": bool(ro.public) if ro else None, "created_by": repo.created_by}


@router.get("/repositories/{repo_id}/snapshot-meta")
def internal_snapshot_meta(repo_id: str, branch: str, request: Request, db: Session = Depends(_get_db)):
    from app.models import BranchSnapshot, Repository
    from app.sync_jobs import coverage_for, iso

    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    snap = db.get(BranchSnapshot, (repo_id, branch))
    return {
        "repository": {"id": repo.id, "project_id": repo.project_id, "github_owner": repo.github_owner,
                       "github_name": repo.github_name, "html_url": repo.html_url, "default_branch": repo.default_branch},
        "head_sha": snap.head_sha if snap else None,
        "indexed_at": iso(snap.indexed_at) if snap and snap.indexed_at else None,
        "coverage": coverage_for(db, repo_id, branch),
    }


@router.get("/repositories/{repo_id}/commits")
def internal_commits(repo_id: str, branch: str, limit: int = 2000, db: Session = Depends(_get_db)):
    from app.models import CommitRecord, Repository

    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    rows = db.execute(
        select(CommitRecord)
        .where(CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)
        .order_by(CommitRecord.created_at.desc())
        .limit(limit)
    ).scalars().all()
    return {
        "commits": [
            {
                "id": c.id,
                "sha": c.sha,
                "parent_sha": c.parent_sha,
                "branch": c.branch,
                "author": c.author,
                "committed_at": c.committed_at,
                "message": c.message,
                "files_json": c.files_json,
                "diff_summary": c.diff_summary,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in rows
        ]
    }


@router.get("/repositories/{repo_id}/guide")
def internal_guide(repo_id: str, branch: str, db: Session = Depends(_get_db)):
    from app.models import FolderSummary, RepoGuide, Repository

    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    guide = db.get(RepoGuide, (repo_id, branch))
    folders = db.execute(
        select(FolderSummary)
        .where(FolderSummary.repository_id == repo_id, FolderSummary.branch == branch)
        .order_by(FolderSummary.folder)
    ).scalars().all()
    return {
        "available": guide is not None,
        "overview": guide.overview if guide else "",
        "head_sha": guide.head_sha if guide else None,
        "reading": json.loads(guide.reading_json) if guide else [],
        "folders": [{"folder": f.folder, "summary": f.summary, "source": f.source} for f in folders],
    }


@router.post("/repositories/{repo_id}/tcc-chunk")
def internal_upsert_tcc_chunk(
    repo_id: str,
    body: UpsertTccChunkIn,
    request: Request,
    db: Session = Depends(_get_db),
):
    from app.cctb import upsert_tcc_chunk

    settings = request.app.state.settings
    chunk = upsert_tcc_chunk(db, settings, repo_id=repo_id, branch=body.branch, commit_id=body.commit_id, text=body.text)
    db.commit()
    return {"id": chunk.id, "commit_id": body.commit_id}


@router.post("/repositories/{repo_id}/ensure-commits")
def internal_ensure_commits(
    repo_id: str,
    body: dict,
    db: Session = Depends(_get_db),
):
    from app.cadence import ensure_commits_from_push
    from app.models import CommitRecord

    branch = str(body["branch"])
    head_sha = str(body["head_sha"]).lower()
    ensure_commits_from_push(
        db,
        repo_id,
        branch,
        head_sha=head_sha,
        base_sha=body.get("base_sha"),
        commits=list(body.get("commits") or []),
        files_changed=list(body.get("files_changed") or []),
        author_fallback=str(body.get("author_fallback") or "Developer"),
    )
    db.commit()
    row = db.execute(
        select(CommitRecord).where(
            CommitRecord.repository_id == repo_id,
            CommitRecord.branch == branch,
            CommitRecord.sha == head_sha,
        )
    ).scalar_one_or_none()
    return {
        "commit": {
            "id": row.id,
            "sha": row.sha,
            "branch": row.branch,
            "files_json": row.files_json,
        }
        if row
        else None
    }


@router.post("/search")
def internal_search(body: SearchIn, request: Request, db: Session = Depends(_get_db)):
    from app.models import BranchSnapshot, CommitRecord, FileChunk, MemoryChunk, Repository
    from app.rag import branch_file_chunks, embed, hybrid_rank, _vector_id
    from app.retrieval import DEPTH_PROFILES, resolve_profile
    from app.scope import normalize_scope, scope_clause

    settings = request.app.state.settings
    repo = db.get(Repository, body.repository_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    scope = normalize_scope(body.scope)
    snapshot = db.get(BranchSnapshot, (repo.id, body.branch))
    profile = resolve_profile(body.depth if body.depth in DEPTH_PROFILES else "medium", settings.groq_tpm)

    allowed: list = list(
        db.execute(
            select(MemoryChunk)
            .where(MemoryChunk.repository_id == repo.id, MemoryChunk.branch == body.branch)
            .order_by(MemoryChunk.id)
        ).scalars().all()
    )
    allowed += branch_file_chunks(db, settings, repo.id, body.branch, scope=scope or None)
    query_vec = embed(body.question, settings)
    scores: dict[int, float] = {}
    ranked = hybrid_rank(
        db, settings, repo.id, allowed, query_vec, body.question,
        max(6, profile["sections"] * 2), per_file=2, scores=scores,
    )

    file_q = select(FileChunk.path).where(FileChunk.repository_id == repo.id, FileChunk.branch == body.branch).distinct()
    if scope:
        file_q = file_q.where(scope_clause(scope))
    paths = list(db.execute(file_q.order_by(FileChunk.path)).scalars().all())

    hits = []
    for chunk in ranked:
        score = round(float(scores.get(_vector_id(chunk), 0.5)), 4)
        if isinstance(chunk, FileChunk):
            hits.append({
                "id": _vector_id(chunk),
                "kind": "file",
                "path": chunk.path,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
                "symbol": chunk.symbol,
                "body": chunk.body,
                "score": score,
            })
        else:
            commit = db.get(CommitRecord, chunk.commit_id)
            hits.append({
                "id": _vector_id(chunk),
                "kind": chunk.kind,
                "path": None,
                "start_line": None,
                "end_line": None,
                "symbol": commit.sha[:7] if commit else None,
                "body": chunk.body,
                "score": score,
            })
    return {
        "head_sha": snapshot.head_sha if snapshot else None,
        "scope_files": len(paths),
        "paths": paths[:400],
        "stats": {"candidates": len(allowed), "ranked": len(hits), "windows": len(hits)},
        "hits": hits,
    }
