"""External HTTP endpoints for indexer-service (repositories, sync, files, diffs, guide)."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from devhive_shared.auth_bridge import auth_header_from, authorize_project, authorize_user, emit_audit

router = APIRouter(tags=["Repositories"])


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


def _github_client_for_user(request: Request, user_id: str):
    from app.github import GitHubClient
    from app.security import decrypt_github_token

    token_info = request.app.state.rpc.get_json("identity", f"/internal/users/{user_id}/github-token")
    ct = token_info.get("github_token_ciphertext")
    return GitHubClient(decrypt_github_token(request.app.state.settings.secret, ct))


def _client_for_repo(request: Request, db: Session, repo, auth_ctx: dict):
    from app.github import GitHubClient
    from app.models import ReadOnlyRepository
    from app.security import decrypt_github_token

    settings = request.app.state.settings
    link = db.get(ReadOnlyRepository, repo.id)
    if link:
        if link.public:
            return GitHubClient(settings.github_token or None)
        if repo.created_by:
            info = request.app.state.rpc.get_json("identity", f"/internal/users/{repo.created_by}/github-token")
            if info.get("github_token_ciphertext"):
                return GitHubClient(decrypt_github_token(settings.secret, info["github_token_ciphertext"]))
        raise HTTPException(503, "The linked private repository needs its creator's GitHub connection")

    candidates = [repo.created_by, auth_ctx.get("owner_id"), auth_ctx.get("user_id")]
    for account_id in dict.fromkeys(c for c in candidates if c):
        info = request.app.state.rpc.get_json("identity", f"/internal/users/{account_id}/github-token")
        if info.get("github_token_ciphertext"):
            return GitHubClient(decrypt_github_token(settings.secret, info["github_token_ciphertext"]))
    raise HTTPException(503, "Connect the repository owner's GitHub account in Settings")


def _repo_and_auth(
    request: Request,
    db: Session,
    repo_id: str,
    authorization: str,
    *,
    permission: str | None = "VIEW_REPOSITORY",
    branch: str | None = None,
):
    from app.models import Repository

    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    auth_ctx = authorize_project(
        request,
        authorization,
        repo.project_id,
        permission=permission,
        repository_id=repo.id,
        branch=branch,
    )
    return repo, auth_ctx


@router.get("/projects/{project_id}/repositories")
def list_repositories(
    project_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import ReadOnlyRepository, Repository
    from app.routes.repositories import repo_json

    auth_ctx = authorize_project(request, authorization, project_id, permission="VIEW_PROJECT")
    allowed = set(auth_ctx["allowed_repo_ids"]) if auth_ctx.get("allowed_repo_ids") is not None else None
    rows = db.execute(select(Repository).where(Repository.project_id == project_id)
                      .order_by(Repository.created_at.desc())).scalars()
    return [repo_json(r, db.get(ReadOnlyRepository, r.id) is not None)
            for r in rows if allowed is None or r.id in allowed]


def _register_repo(request: Request, db: Session, project_id: str, user_id: str, remote: dict, read_only: bool = False):
    from app.models import ReadOnlyRepository, Repository
    from app.routes.repositories import repo_json

    owner = remote.get("owner", {}).get("login")
    name = remote.get("name")
    if not owner or not name or remote.get("full_name", "").lower() != f"{owner}/{name}".lower():
        raise HTTPException(502, "GitHub returned an invalid repository identity")
    if read_only and remote.get("private") is not False and not remote.get("permissions", {}).get("pull"):
        raise HTTPException(403, "Your connected GitHub account needs read access to this private repository")
    if not read_only and not remote.get("permissions", {}).get("push"):
        raise HTTPException(403, "Your GitHub token needs push access to link this repository")
    repo = Repository(
        project_id=project_id,
        github_owner=owner,
        github_name=name,
        html_url=remote["html_url"],
        default_branch=remote.get("default_branch") or "main",
        created_by=user_id,
    )
    db.add(repo)
    try:
        db.flush()
        if read_only:
            db.add(ReadOnlyRepository(repository_id=repo.id, public=remote.get("private") is False))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Repository is already registered in this project") from exc
    emit_audit(request, project_id=project_id, actor_id=user_id, action="repository.register",
               target=repo.id, allowed=True, detail=f"{owner}/{name}", repository_id=repo.id)
    return repo_json(repo, read_only)


@router.post("/projects/{project_id}/repositories", status_code=201)
def link_repository(
    project_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.schemas import RepositoryIn

    parsed_body = RepositoryIn(**body)
    auth_ctx = authorize_project(request, authorization, project_id, permission="CREATE_REPOSITORY")
    if auth_ctx.get("allowed_repo_ids") is not None:
        raise HTTPException(403, "Your access is limited to specific repositories")
    remote = _github_client_for_user(request, auth_ctx["user_id"]).repository(
        parsed_body.github_owner, parsed_body.github_name
    )
    return _register_repo(request, db, project_id, auth_ctx["user_id"], remote, read_only=False)


@router.post("/projects/{project_id}/repositories/from-url", status_code=201)
def link_repository_url(
    project_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.github import GitHubClient, validate_repo_slug
    from app.schemas import RepositoryUrlIn

    parsed_body = RepositoryUrlIn(**body)
    auth_ctx = authorize_project(request, authorization, project_id, permission="CREATE_REPOSITORY")
    if auth_ctx.get("allowed_repo_ids") is not None:
        raise HTTPException(403, "Your access is limited to specific repositories")
    try:
        parsed = urlsplit(parsed_body.url.strip())
    except ValueError as exc:
        raise HTTPException(422, "Enter a valid GitHub repository URL") from exc
    if parsed.scheme != "https" or parsed.netloc.lower() not in {"github.com", "www.github.com"} or parsed.query or parsed.fragment:
        raise HTTPException(422, "Enter a GitHub repository URL such as https://github.com/owner/repo")
    parts = parsed.path.strip("/").split("/")
    if len(parts) != 2:
        raise HTTPException(422, "Enter a GitHub repository URL such as https://github.com/owner/repo")
    owner, name = parts[0], parts[1].removesuffix(".git")
    validate_repo_slug(owner, name)
    settings = request.app.state.settings
    try:
        remote = GitHubClient(settings.github_token or None).repository(owner, name)
    except HTTPException as exc:
        if exc.status_code != 404 or not auth_ctx.get("github_connected"):
            raise
        remote = _github_client_for_user(request, auth_ctx["user_id"]).repository(owner, name)
    return _register_repo(request, db, project_id, auth_ctx["user_id"], remote, read_only=True)


@router.get("/repositories/{repo_id}")
def get_repository(
    repo_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import ReadOnlyRepository
    from app.permissions import Permission
    from app.routes.repositories import repo_json

    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission=None)
    ro = db.get(ReadOnlyRepository, repo_id) is not None
    write_actions = {Permission.CREATE_BRANCH, Permission.PUSH, Permission.MERGE}
    bits = auth_ctx["effective_bits"]
    return {
        **repo_json(repo, ro),
        "is_owner": auth_ctx["is_owner"],
        "permissions": [p.name.lower() for p in Permission if bits & p and (not ro or p not in write_actions)],
    }


@router.delete("/repositories/{repo_id}", status_code=204)
def unlink_repository(
    repo_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app import rag
    from app.models import Repository
    from app.sync_jobs import running_branches

    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="CREATE_REPOSITORY")
    if auth_ctx.get("allowed_repo_ids") is not None:
        raise HTTPException(403, "Your access is limited to specific repositories")
    if running_branches(repo_id):
        raise HTTPException(409, "A sync of this repository is running. Try again when it finishes.")
    name = f"{repo.github_owner}/{repo.github_name}"
    db.execute(delete(Repository).where(Repository.id == repo_id))
    db.commit()
    rag.invalidate_index(repo_id)
    emit_audit(request, project_id=repo.project_id, actor_id=auth_ctx["user_id"],
               action="repository.unlink", target=name, allowed=True)


@router.get("/repositories/{repo_id}/access")
def branch_access(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import ReadOnlyRepository
    from app.permissions import Permission, valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission=None, branch=branch)
    ro = db.get(ReadOnlyRepository, repo_id) is not None
    write_actions = {Permission.CREATE_BRANCH, Permission.PUSH, Permission.MERGE}
    bits = auth_ctx["effective_bits"]
    return {p.name.lower(): bool(bits & p) and (not ro or p not in write_actions) for p in Permission}


@router.get("/repositories/{repo_id}/branches")
def branches(
    repo_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import BranchSnapshot

    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY")
    try:
        rows = _client_for_repo(request, db, repo, auth_ctx).branches(repo.github_owner, repo.github_name)
    except HTTPException as exc:
        if exc.status_code not in {502, 503}:
            raise
        synced = db.execute(select(BranchSnapshot.branch).where(BranchSnapshot.repository_id == repo.id)).scalars()
        rows = [{"name": name} for name in sorted({repo.default_branch, *synced})]
    return [{"name": r["name"]} for r in rows]


@router.get("/repositories/{repo_id}/pulls")
def list_pull_requests(
    repo_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.permissions import valid_branch

    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY")
    rows = _client_for_repo(request, db, repo, auth_ctx).pull_requests(repo.github_owner, repo.github_name)
    result = []
    for row in rows:
        head, base = row.get("head") or {}, row.get("base") or {}
        head_branch, base_branch = head.get("ref"), base.get("ref")
        if not head_branch or not base_branch or not valid_branch(base_branch):
            continue
        result.append({
            "number": row.get("number"), "title": row.get("title"),
            "head": head_branch, "base": base_branch,
            "author": (row.get("user") or {}).get("login") or "unknown",
            "url": row.get("html_url"), "created_at": row.get("created_at"),
        })
    return result


@router.get("/repositories/{repo_id}/history/{sha}")
def github_commit_detail(
    repo_id: str,
    sha: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.permissions import valid_branch

    if not valid_branch(branch) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise HTTPException(422, "Invalid branch or commit SHA")
    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    github = _client_for_repo(request, db, repo, auth_ctx)
    comp = github.compare(repo.github_owner, repo.github_name, sha, branch)
    if comp.get("status") not in {"ahead", "identical"}:
        raise HTTPException(404, "Commit is not on this branch")
    detail = github.commit(repo.github_owner, repo.github_name, sha)
    return {
        "sha": sha, "branch": branch,
        "message": (detail.get("commit") or {}).get("message") or "",
        "files": [{"name": f.get("filename"), "status": f.get("status"),
                   "additions": f.get("additions", 0), "deletions": f.get("deletions", 0),
                   "patch": (f.get("patch") or "")[:4000]}
                  for f in detail.get("files", [])[:100]],
    }


@router.get("/repositories/{repo_id}/history/{sha}/file-compare")
def commit_file_compare(
    repo_id: str,
    sha: str,
    branch: str,
    request: Request,
    path: str | None = None,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.indexing import indexed_file
    from app.models import BranchSnapshot, CommitRecord
    from app.permissions import valid_branch

    if not valid_branch(branch) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise HTTPException(422, "Invalid branch or commit SHA")
    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    wanted_path = path.strip().strip("/") if path else None
    if wanted_path is not None and (".." in wanted_path.split("/") or "\\" in wanted_path):
        raise HTTPException(422, "Invalid file path")

    stored = db.execute(select(CommitRecord).where(
        CommitRecord.repository_id == repo.id, CommitRecord.branch == branch, CommitRecord.sha == sha.lower(),
    )).scalar_one_or_none()
    gh = _client_for_repo(request, db, repo, auth_ctx)
    detail = None
    fallback_reason = None
    try:
        if stored is None:
            comp = gh.compare(repo.github_owner, repo.github_name, sha, branch)
            if comp.get("status") not in {"ahead", "identical"}:
                raise HTTPException(404, "Commit is not on this branch")
        detail = gh.commit(repo.github_owner, repo.github_name, sha)
    except HTTPException as exc:
        if exc.status_code == 404 or stored is None:
            raise
        fallback_reason = exc.detail if isinstance(exc.detail, str) else "GitHub could not be reached"

    if detail is not None:
        parents = detail.get("parents") or []
        parent_sha = (parents[0].get("sha") if parents else None) or (stored.parent_sha if stored else None)
        files = [{"name": f.get("filename"), "previous_name": f.get("previous_filename"),
                  "status": f.get("status") or "modified", "additions": f.get("additions", 0),
                  "deletions": f.get("deletions", 0), "patch": (f.get("patch") or "")[:12000]}
                 for f in detail.get("files", [])[:100]]
    else:
        parent_sha = stored.parent_sha if stored else None
        raw_files = json.loads(stored.files_json) if stored else []
        files = [{"name": f.get("name"), "previous_name": None, "status": f.get("status") or "modified",
                  "additions": f.get("additions", 0), "deletions": f.get("deletions", 0), "patch": ""}
                 for f in raw_files[:100] if isinstance(f, dict)]

    target = next((f for f in files if f["name"] == wanted_path), None) if wanted_path else (files[0] if files else None)
    if target is None or not target.get("name"):
        return {"sha": sha, "parent_sha": parent_sha, "branch": branch, "path": wanted_path,
                "status": None, "additions": 0, "deletions": 0,
                "patch": (stored.diff_summary if stored else "")[:12000],
                "before_content": None, "after_content": None,
                "before_note": fallback_reason or "No changed files in this commit.",
                "after_note": fallback_reason or "No changed files in this commit.",
                "fallback_reason": fallback_reason, "files": files}

    target_name, prev_name = target["name"], target.get("previous_name") or target["name"]
    before_content = after_content = before_note = after_note = None
    if target["status"] == "added" or not parent_sha:
        before_content = ""
        before_note = "File was newly created in this commit." if target["status"] == "added" else "Initial commit has no parent."
    elif detail is not None:
        try:
            before_content = gh.file(repo.github_owner, repo.github_name, parent_sha, prev_name)["content"]
        except HTTPException as exc:
            before_note = exc.detail if isinstance(exc.detail, str) else "Before snapshot unavailable."
    else:
        before_note = fallback_reason

    if target["status"] == "removed":
        after_content = ""
        after_note = "File was deleted in this commit."
    elif detail is not None:
        try:
            after_content = gh.file(repo.github_owner, repo.github_name, sha, target_name)["content"]
        except HTTPException as exc:
            snap = db.get(BranchSnapshot, (repo.id, branch))
            cached = indexed_file(db, repo, branch, target_name) if (snap and snap.head_sha == sha.lower()) else None
            if cached is not None:
                after_content = cached["content"]
            else:
                after_note = exc.detail if isinstance(exc.detail, str) else "After snapshot unavailable."
    else:
        snap = db.get(BranchSnapshot, (repo.id, branch))
        cached = indexed_file(db, repo, branch, target_name) if (snap and snap.head_sha == sha.lower()) else None
        if cached is not None:
            after_content = cached["content"]
        else:
            after_note = fallback_reason

    return {
        "sha": sha, "parent_sha": parent_sha, "branch": branch, "path": target_name,
        "status": target["status"], "additions": target["additions"], "deletions": target["deletions"],
        "patch": (target.get("patch") or (stored.diff_summary if stored else ""))[:12000],
        "before_content": before_content, "after_content": after_content,
        "before_note": before_note, "after_note": after_note, "fallback_reason": fallback_reason,
        "files": [{"name": f["name"], "status": f["status"], "additions": f["additions"], "deletions": f["deletions"]} for f in files],
    }


@router.get("/repositories/{repo_id}/file")
def file_preview(
    repo_id: str,
    branch: str,
    path: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.indexing import indexed_file
    from app.permissions import valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    try:
        return _client_for_repo(request, db, repo, auth_ctx).file(repo.github_owner, repo.github_name, branch, path)
    except HTTPException as exc:
        snapshot = indexed_file(db, repo, branch, path) if exc.status_code in {502, 503} else None
        if snapshot is None:
            raise
        return snapshot


@router.get("/repositories/{repo_id}/scope-tree")
def scope_tree(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import BranchEmbeddingState, BranchSnapshot, FileChunk
    from app.permissions import valid_branch
    from app.rag import embedding_profile
    from app.sync_jobs import coverage_for

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_MEMORY", branch=branch)
    rows = db.execute(select(FileChunk.path, func.count(FileChunk.id), func.max(FileChunk.end_line)).where(
        FileChunk.repository_id == repo_id, FileChunk.branch == branch)
        .group_by(FileChunk.path).order_by(FileChunk.path)).all()
    snapshot = db.get(BranchSnapshot, (repo_id, branch))
    state = db.get(BranchEmbeddingState, (repo_id, branch))
    settings = request.app.state.settings
    return {
        "branch": branch,
        "sha": snapshot.head_sha if snapshot else None,
        "indexed_at": snapshot.indexed_at.isoformat() if snapshot and snapshot.indexed_at else None,
        "profile_ready": state is not None and state.profile == embedding_profile(settings),
        "total_files": len(rows),
        "total_chunks": sum(row[1] for row in rows),
        "coverage": coverage_for(db, repo_id, branch),
        "files": [{"path": path, "chunks": cnt, "lines": lines or 0} for path, cnt, lines in rows],
    }


@router.get("/repositories/{repo_id}/commits")
def list_commits(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import CommitRecord
    from app.permissions import valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    rows = db.execute(select(CommitRecord).where(
        CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)
        .order_by(CommitRecord.created_at.desc()).limit(100)).scalars()
    return [{"id": c.id, "sha": c.sha, "branch": c.branch, "author": c.author,
             "committed_at": c.committed_at, "message": c.message, "files": json.loads(c.files_json)} for c in rows]


@router.get("/repositories/{repo_id}/guide")
def repository_guide(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import FileMeta, FolderSummary, RepoGuide
    from app.permissions import valid_branch
    from app.sync_jobs import coverage_for

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    repo, _ = _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_MEMORY", branch=branch)
    guide = db.get(RepoGuide, (repo_id, branch))
    if guide is None:
        return {"branch": branch, "available": False, "overview": "", "reading_order": [], "folders": [],
                "source": None, "coverage": coverage_for(db, repo_id, branch)}
    importance = dict(db.execute(select(FileMeta.path, FileMeta.importance).where(
        FileMeta.repository_id == repo_id, FileMeta.branch == branch)).all())
    base = repo.html_url.rstrip("/")
    reading = [{**item, "importance": importance.get(item["path"]), "github_url": f"{base}/blob/{guide.head_sha}/{item['path']}"}
               for item in json.loads(guide.reading_json)]
    folders = db.execute(select(FolderSummary).where(FolderSummary.repository_id == repo_id,
                                                     FolderSummary.branch == branch).order_by(FolderSummary.folder)).scalars().all()
    return {
        "branch": branch, "available": True, "overview": guide.overview, "reading_order": reading,
        "folders": [{"folder": row.folder, "summary": row.summary, "source": row.source} for row in folders],
        "source": guide.source, "head_sha": guide.head_sha,
        "updated_at": guide.updated_at.isoformat(), "coverage": coverage_for(db, repo_id, branch),
    }


@router.post("/repositories/{repo_id}/sync")
def sync_repository(
    repo_id: str,
    branch: str,
    request: Request,
    limit: int = Query(default=200, ge=1, le=500),
    background: bool = False,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.permissions import valid_branch
    from app.sync_jobs import SyncBusy, run_sync, start_background

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    repo, auth_ctx = _repo_and_auth(request, db, repo_id, authorization, permission="SYNC_REPOSITORY", branch=branch)
    factory, settings = request.app.state.session_factory, request.app.state.settings
    github_for = lambda sync_db, sync_repo, sync_project: _client_for_repo(request, sync_db, sync_repo, auth_ctx)
    try:
        if background:
            body = start_background(factory, settings, repo_id, branch, actor_id=auth_ctx["user_id"], limit=limit, github_for=github_for)
            return JSONResponse(body, status_code=202)
        result = run_sync(factory, settings, repo_id, branch, actor_id=auth_ctx["user_id"],
                          trigger="manual", limit=limit, github_for=github_for)
    except SyncBusy:
        raise HTTPException(409, "This branch is already syncing. Wait for it to finish.")
    emit_audit(request, project_id=repo.project_id, actor_id=auth_ctx["user_id"],
               action="repository.sync", target=branch, allowed=True,
               detail=f"imported={result.get('imported', 0)}", repository_id=repo_id)
    return result


@router.get("/repositories/{repo_id}/sync-status")
def repository_sync_status(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.permissions import valid_branch
    from app.sync_jobs import status_json

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _repo_and_auth(request, db, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    return status_json(db, request.app.state.settings, repo_id, branch)
