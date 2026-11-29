import json
import re
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..config import Settings
from ..deps import current_user, get_db, get_settings
from ..github import GitHubClient
from ..models import (BranchEmbeddingState, BranchSnapshot, CommitRecord, FileChunk,
                      Project, ReadOnlyRepository, Repository, User)
from ..permissions import (Permission, effective_bits, log, project_for, repo_limit,
                           repository_for, require_permission, require_unrestricted, valid_branch)
from ..indexing import indexed_file
from ..summaries import schedule_upgrade
from ..sync_jobs import SyncBusy, coverage_for, run_sync, running_branches, start_background, status_json
from .. import rag
from ..rag import embedding_profile
from ..schemas import RepositoryIn, RepositoryUrlIn
from ..security import decrypt_github_token


router = APIRouter(tags=["Repositories"])


def client_for(user: User, settings: Settings) -> GitHubClient:
    return GitHubClient(decrypt_github_token(settings.secret, user.github_token_ciphertext))


def client_for_repository(db: Session, repo: Repository, project: Project,
                          user: User, settings: Settings) -> GitHubClient:
    # Project membership is the read boundary. Use a registered account's
    # connection so teammates need no separate GitHub token for reading.
    link = db.get(ReadOnlyRepository, repo.id)
    if link:
        # A public URL link must never start exposing a repo that later became
        # private through a project member's token. Private links use only the
        # account that explicitly linked them.
        if link.public:
            # Read-only workspace token (if configured) lifts the anonymous rate limit.
            return GitHubClient(settings.github_token or None)
        account = db.get(User, repo.created_by)
        if account and account.github_token_ciphertext:
            return client_for(account, settings)
        raise HTTPException(503, "The linked private repository needs its creator's GitHub connection")
    for account_id in dict.fromkeys((repo.created_by, project.owner_id, user.id)):
        account = db.get(User, account_id)
        if account and account.github_token_ciphertext:
            return client_for(account, settings)
    raise HTTPException(503, "Connect the repository owner's GitHub account in Settings")


def is_read_only(db: Session, repo_id: str) -> bool:
    return db.get(ReadOnlyRepository, repo_id) is not None


def repo_json(repo: Repository, read_only: bool = False) -> dict:
    return {"id": repo.id, "project_id": repo.project_id, "github_owner": repo.github_owner,
            "github_name": repo.github_name, "full_name": f"{repo.github_owner}/{repo.github_name}",
            "html_url": repo.html_url, "default_branch": repo.default_branch,
            "read_only": read_only,
            "created_at": repo.created_at.isoformat()}


def register_repo(db: Session, project: Project, user: User, remote: dict,
                  read_only: bool = False) -> dict:
    owner = remote.get("owner", {}).get("login")
    name = remote.get("name")
    if not owner or not name or remote.get("full_name", "").lower() != f"{owner}/{name}".lower():
        raise HTTPException(502, "GitHub returned an invalid repository identity")
    if read_only and remote.get("private") is not False and not remote.get("permissions", {}).get("pull"):
        raise HTTPException(403, "Your connected GitHub account needs read access to this private repository")
    if not read_only and not remote.get("permissions", {}).get("push"):
        raise HTTPException(403, "Your GitHub token needs push access to link this repository")
    repo = Repository(project_id=project.id, github_owner=owner, github_name=name,
                      html_url=remote["html_url"], default_branch=remote.get("default_branch") or "main",
                      created_by=user.id)
    db.add(repo)
    try:
        db.flush()
        if read_only:
            db.add(ReadOnlyRepository(repository_id=repo.id, public=remote.get("private") is False))
        log(db, project.id, user.id, "repository.register", repo.id, True,
            f"{owner}/{name}", repository_id=repo.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Repository is already registered in this project") from exc
    return repo_json(repo, read_only)


@router.get("/projects/{project_id}/repositories")
def list_repositories(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = project_for(db, project_id, user)
    limit = repo_limit(db, project, user)  # people limited to some repositories see only those
    rows = db.execute(select(Repository).where(Repository.project_id == project_id)
                      .order_by(Repository.created_at.desc())).scalars()
    return [repo_json(r, is_read_only(db, r.id)) for r in rows if limit is None or r.id in limit]


@router.post("/projects/{project_id}/repositories", status_code=201)
def link_repository(project_id: str, body: RepositoryIn,
                    db: Session = Depends(get_db), user: User = Depends(current_user),
                    settings: Settings = Depends(get_settings)):
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.CREATE_REPOSITORY)
    require_unrestricted(db, project, user)
    remote = client_for(user, settings).repository(body.github_owner, body.github_name)
    return register_repo(db, project, user, remote)


@router.post("/projects/{project_id}/repositories/from-url", status_code=201)
def link_repository_url(project_id: str, body: RepositoryUrlIn,
                        db: Session = Depends(get_db), user: User = Depends(current_user),
                        settings: Settings = Depends(get_settings)):
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.CREATE_REPOSITORY)
    require_unrestricted(db, project, user)
    try:
        parsed = urlsplit(body.url.strip())
    except ValueError as exc:
        raise HTTPException(422, "Enter a valid GitHub repository URL") from exc
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {"github.com", "www.github.com"}
            or parsed.query or parsed.fragment):
        raise HTTPException(422, "Enter a GitHub repository URL such as https://github.com/owner/repo")
    parts = parsed.path.strip("/").split("/")
    if len(parts) != 2:
        raise HTTPException(422, "Enter a GitHub repository URL such as https://github.com/owner/repo")
    owner, name = parts
    name = name.removesuffix(".git")
    from ..github import validate_repo_slug
    validate_repo_slug(owner, name)
    try:
        remote = GitHubClient(settings.github_token or None).repository(owner, name)
    except HTTPException as exc:
        if exc.status_code != 404 or not user.github_token_ciphertext:
            raise
        remote = client_for(user, settings).repository(owner, name)
    return register_repo(db, project, user, remote, read_only=True)


@router.get("/repositories/{repo_id}")
def get_repository(repo_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    repo, project = repository_for(db, repo_id, user)
    read_only = is_read_only(db, repo_id)
    write_actions = {Permission.CREATE_BRANCH, Permission.PUSH, Permission.MERGE}  # notes are DevHive data, not GitHub writes
    return {**repo_json(repo, read_only), "is_owner": project.owner_id == user.id,
            "permissions": [p.name.lower() for p in Permission if effective_bits(db, project, user) & p
                            and (not read_only or p not in write_actions)]}


@router.delete("/repositories/{repo_id}", status_code=204)
def unlink_repository(repo_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Remove a repository from the workspace with everything DevHive stored for it. GitHub is not touched."""
    repo, project = repository_for(db, repo_id, user)
    require_permission(db, project, user, Permission.CREATE_REPOSITORY)
    require_unrestricted(db, project, user)
    if running_branches(repo_id):
        raise HTTPException(409, "A sync of this repository is running. Try again when it finishes.")
    name = f"{repo.github_owner}/{repo.github_name}"
    # The database removes every child row (commits, chunks, notes, questions, status) with the repository.
    db.execute(delete(Repository).where(Repository.id == repo_id))
    log(db, project.id, user.id, "repository.unlink", name, True)
    db.commit()
    # Drop the cached search index of the removed repository.
    rag.invalidate_index(repo_id)


@router.get("/repositories/{repo_id}/access")
def branch_access(repo_id: str, branch: str, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    _, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    bits = effective_bits(db, project, user, branch)
    read_only = is_read_only(db, repo_id)
    write_actions = {Permission.CREATE_BRANCH, Permission.PUSH, Permission.MERGE}  # notes are DevHive data, not GitHub writes
    return {p.name.lower(): bool(bits & p) and (not read_only or p not in write_actions)
            for p in Permission}


@router.get("/repositories/{repo_id}/branches")
def branches(repo_id: str, db: Session = Depends(get_db), user: User = Depends(current_user),
             settings: Settings = Depends(get_settings)):
    repo, project = repository_for(db, repo_id, user)
    try:
        rows = client_for_repository(db, repo, project, user, settings).branches(repo.github_owner, repo.github_name)
    except HTTPException as exc:
        if exc.status_code not in {502, 503}:
            raise
        # GitHub unreachable or rate limited: offer the default branch and every synced branch.
        synced = db.execute(select(BranchSnapshot.branch).where(BranchSnapshot.repository_id == repo.id)).scalars()
        rows = [{"name": name} for name in sorted({repo.default_branch, *synced})]
    return [{"name": r["name"]} for r in rows if effective_bits(db, project, user, r["name"])
            & int(Permission.VIEW_REPOSITORY)]


@router.get("/repositories/{repo_id}/pulls")
def list_pull_requests(repo_id: str, db: Session = Depends(get_db),
                       user: User = Depends(current_user),
                       settings: Settings = Depends(get_settings)):
    repo, project = repository_for(db, repo_id, user)
    rows = client_for_repository(db, repo, project, user, settings).pull_requests(
        repo.github_owner, repo.github_name)
    result = []
    for row in rows:
        head = row.get("head") or {}
        base = row.get("base") or {}
        head_branch, base_branch = head.get("ref"), base.get("ref")
        if not head_branch or not base_branch or not valid_branch(base_branch):
            continue
        result.append({"number": row.get("number"), "title": row.get("title"),
                       "head": head_branch, "base": base_branch,
                       "author": (row.get("user") or {}).get("login") or "unknown",
                       "url": row.get("html_url"), "created_at": row.get("created_at")})
    return result


@router.get("/repositories/{repo_id}/history/{sha}")
def github_commit_detail(repo_id: str, sha: str, branch: str,
                         db: Session = Depends(get_db), user: User = Depends(current_user),
                         settings: Settings = Depends(get_settings)):
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise HTTPException(422, "Invalid branch or commit SHA")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    github = client_for_repository(db, repo, project, user, settings)
    comparison = github.compare(repo.github_owner, repo.github_name, sha, branch)
    if comparison.get("status") not in {"ahead", "identical"}:
        raise HTTPException(404, "Commit is not on this branch")
    detail = github.commit(repo.github_owner, repo.github_name, sha)
    return {"sha": sha, "branch": branch,
            "message": (detail.get("commit") or {}).get("message") or "",
            "files": [{"name": f.get("filename"), "status": f.get("status"),
                       "additions": f.get("additions", 0), "deletions": f.get("deletions", 0),
                       "patch": (f.get("patch") or "")[:4000]}
                      for f in detail.get("files", [])[:100]]}


def _resolve_commit_github(db: Session, repo: Repository, project: Project, user: User, settings: Settings, sha: str, branch: str):
    """Fetch commit detail from GitHub, falling back to public workspace token if OAuth fails on a public repo."""
    candidates = [lambda: client_for_repository(db, repo, project, user, settings)]
    link = db.get(ReadOnlyRepository, repo.id)
    if not (link and not link.public):
        def _public_fallback():
            pub = GitHubClient(settings.github_token or None)
            meta = pub.repository(repo.github_owner, repo.github_name)
            if meta.get("private") is not False:
                raise HTTPException(502, "Repository requires connected credentials")
            return pub
        candidates.append(_public_fallback)

    last_exc: HTTPException | None = None
    for idx, get_client in enumerate(candidates):
        try:
            gh = get_client()
            if idx == 0:
                stored_commit = db.execute(select(CommitRecord).where(
                    CommitRecord.repository_id == repo.id, CommitRecord.branch == branch, CommitRecord.sha == sha.lower(),
                )).scalar_one_or_none()
                if stored_commit is None:
                    comp = gh.compare(repo.github_owner, repo.github_name, sha, branch)
                    if comp.get("status") not in {"ahead", "identical"}:
                        raise HTTPException(404, "Commit is not on this branch")
            return gh, gh.commit(repo.github_owner, repo.github_name, sha)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise
            last_exc = exc
    raise last_exc or HTTPException(502, "GitHub request failed")


@router.get("/repositories/{repo_id}/history/{sha}/file-compare")
def commit_file_compare(repo_id: str, sha: str, branch: str, path: str | None = None,
                        db: Session = Depends(get_db), user: User = Depends(current_user),
                        settings: Settings = Depends(get_settings)):
    """Return Before (parent commit) vs After (target commit) edited file contents for a commit, with patch fallback."""
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise HTTPException(422, "Invalid branch or commit SHA")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    wanted_path = path.strip().strip("/") if path else None
    if wanted_path is not None and (".." in wanted_path.split("/") or "\\" in wanted_path):
        raise HTTPException(422, "Invalid file path")

    stored = db.execute(select(CommitRecord).where(
        CommitRecord.repository_id == repo.id, CommitRecord.branch == branch, CommitRecord.sha == sha.lower(),
    )).scalar_one_or_none()

    gh = None
    detail = None
    fallback_reason: str | None = None
    try:
        gh, detail = _resolve_commit_github(db, repo, project, user, settings, sha, branch)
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
        try:
            raw_files = json.loads(stored.files_json) if stored else []
        except ValueError:
            raw_files = []
        files = [{"name": f.get("name"), "previous_name": None, "status": f.get("status") or "modified",
                  "additions": f.get("additions", 0), "deletions": f.get("deletions", 0),
                  "patch": ""} for f in raw_files[:100] if isinstance(f, dict)]

    target = next((f for f in files if f["name"] == wanted_path), None) if wanted_path else (files[0] if files else None)
    if wanted_path and target is None and detail is not None:
        target = {"name": wanted_path, "previous_name": None, "status": "modified", "additions": 0, "deletions": 0, "patch": ""}
    if target is None or not target.get("name"):
        return {"sha": sha, "parent_sha": parent_sha, "branch": branch, "path": wanted_path,
                "status": None, "additions": 0, "deletions": 0,
                "patch": (stored.diff_summary if stored else "")[:12000],
                "before_content": None, "after_content": None,
                "before_note": fallback_reason or "No changed files in this commit.",
                "after_note": fallback_reason or "No changed files in this commit.",
                "fallback_reason": fallback_reason, "files": files}

    target_name = target["name"]
    prev_name = target.get("previous_name") or target_name
    before_content: str | None = None
    after_content: str | None = None
    before_note: str | None = None
    after_note: str | None = None

    if target["status"] == "added" or not parent_sha:
        before_content = ""
        before_note = "File was newly created in this commit." if target["status"] == "added" else "Initial commit has no parent."
    elif gh is not None:
        try:
            before_content = gh.file(repo.github_owner, repo.github_name, parent_sha, prev_name)["content"]
        except HTTPException as exc:
            before_note = exc.detail if isinstance(exc.detail, str) else "Before snapshot unavailable."
    else:
        before_note = fallback_reason

    if target["status"] == "removed":
        after_content = ""
        after_note = "File was deleted in this commit."
    elif gh is not None:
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

    patch = target.get("patch") or (stored.diff_summary if stored else "")
    return {"sha": sha, "parent_sha": parent_sha, "branch": branch, "path": target_name,
            "status": target["status"], "additions": target["additions"], "deletions": target["deletions"],
            "patch": patch[:12000], "before_content": before_content, "after_content": after_content,
            "before_note": before_note, "after_note": after_note,
            "fallback_reason": fallback_reason,
            "files": [{"name": f["name"], "status": f["status"], "additions": f["additions"], "deletions": f["deletions"]}
                      for f in files]}


@router.get("/repositories/{repo_id}/file")
def file_preview(repo_id: str, branch: str, path: str,
                 db: Session = Depends(get_db), user: User = Depends(current_user),
                 settings: Settings = Depends(get_settings)):
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    try:
        return client_for_repository(db, repo, project, user, settings).file(
            repo.github_owner, repo.github_name, branch, path)
    except HTTPException as exc:
        # GitHub unreachable or rate limited: serve the last synced snapshot of an indexed file.
        snapshot = indexed_file(db, repo, branch, path) if exc.status_code in {502, 503} else None
        if snapshot is None:
            raise
        return snapshot


@router.get("/repositories/{repo_id}/scope-tree")
def scope_tree(repo_id: str, branch: str,
               db: Session = Depends(get_db), user: User = Depends(current_user),
               settings: Settings = Depends(get_settings)):
    """Indexed files with their section counts: exactly what a question can be scoped to."""
    _, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo_id)
    rows = db.execute(select(FileChunk.path, func.count(FileChunk.id), func.max(FileChunk.end_line)).where(
        FileChunk.repository_id == repo_id, FileChunk.branch == branch)
        .group_by(FileChunk.path).order_by(FileChunk.path)).all()
    snapshot = db.get(BranchSnapshot, (repo_id, branch))
    state = db.get(BranchEmbeddingState, (repo_id, branch))
    return {"branch": branch, "sha": snapshot.head_sha if snapshot else None,
            "indexed_at": snapshot.indexed_at.isoformat() if snapshot and snapshot.indexed_at else None,
            "profile_ready": state is not None and state.profile == embedding_profile(settings),
            "total_files": len(rows), "total_chunks": sum(row[1] for row in rows),
            "coverage": coverage_for(db, repo_id, branch),
            "files": [{"path": path, "chunks": count, "lines": lines or 0} for path, count, lines in rows]}


@router.get("/repositories/{repo_id}/commits")
def list_commits(repo_id: str, branch: str,
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    _, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    rows = db.execute(select(CommitRecord).where(CommitRecord.repository_id == repo_id,
        CommitRecord.branch == branch).order_by(CommitRecord.created_at.desc()).limit(100)).scalars()
    return [{"id": c.id, "sha": c.sha, "branch": c.branch, "author": c.author,
             "committed_at": c.committed_at, "message": c.message,
             "files": json.loads(c.files_json)} for c in rows]


@router.post("/repositories/{repo_id}/sync")
def sync_repository(repo_id: str, branch: str, request: Request,
                    limit: int = Query(default=200, ge=1, le=500), background: bool = False,
                    db: Session = Depends(get_db), user: User = Depends(current_user),
                    settings: Settings = Depends(get_settings)):
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    require_permission(db, project, user, Permission.SYNC_REPOSITORY, branch, repo_id)
    factory, user_id = request.app.state.session_factory, user.id
    # The request session closes before a background sync ends, so the sync reads the user again in its own.
    github_for = lambda sync_db, sync_repo, sync_project: client_for_repository(
        sync_db, sync_repo, sync_project, sync_db.get(User, user_id), settings)
    # Plain-language summaries are written after the response, so syncing never waits on a model.
    summaries = lambda: schedule_upgrade(factory, settings, user_id, repo_id, branch)
    try:
        if background:
            body = start_background(factory, settings, repo_id, branch, actor_id=user_id, limit=limit,
                                    github_for=github_for, after=summaries)
            return JSONResponse(body, status_code=202)
        result = run_sync(factory, settings, repo_id, branch, actor_id=user_id, trigger="manual",
                          limit=limit, github_for=github_for)
    except SyncBusy:
        raise HTTPException(409, "This branch is already syncing. Wait for it to finish.")
    summaries()
    return result


@router.get("/repositories/{repo_id}/sync-status")
def repository_sync_status(repo_id: str, branch: str,
                           db: Session = Depends(get_db), user: User = Depends(current_user),
                           settings: Settings = Depends(get_settings)):
    _, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    return status_json(db, settings, repo_id, branch)
