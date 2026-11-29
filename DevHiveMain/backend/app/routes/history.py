"""What happened on a branch, from the commits DevHive already imported: a feed with filters, notes, and a cheap
check for newer commits on GitHub. Only commit detail (in repositories.py) needs GitHub."""
import json
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer
from ..config import Settings
from ..cctb import format_cctb_body, serialize_cctb
from ..deps import current_user, get_db, get_settings
from ..models import BranchSnapshot, CCTBRevision, CommitRecord, FileReviewNote, Repository, TCCRecord, User
from ..permissions import Permission, effective_bits, project_for, repo_limit, repository_for, require_permission, valid_branch
from ..scope import valid_path
from ..sync_jobs import iso
from .memory import author_names
from .repositories import client_for_repository


router = APIRouter(tags=["History"])
logger = logging.getLogger("devhive.history")
FEED_LOAD = 2000   # the newest commits read for one feed; older ones are not listed
FILES_SHOWN = 20   # files listed per commit; files_total has the full count


def history_scope(db: Session, repo_id: str, branch: str, user: User, memory: bool = True):
    """The repository and project, if the caller may read this branch (and its notes when `memory`)."""
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    if memory:
        require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo_id)
    return repo, project


def commit_note_body(note: TCCRecord) -> str:
    return format_cctb_body(note)


def names_of(db: Session, user_ids: set[str]) -> dict[str, str]:
    """Display names in one query; people who are gone are not in the result."""
    if not user_ids:
        return {}
    return dict(db.execute(select(User.id, User.name).where(User.id.in_(user_ids))).all())


@router.get("/repositories/{repo_id}/feed")
def commit_feed(repo_id: str, branch: str, author: str | None = None, path: str | None = None,
                notes_only: bool = False, limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    repo, _ = history_scope(db, repo_id, branch, user)
    wanted = path.strip().strip("/") if path else ""
    if path and not valid_path(wanted):
        raise HTTPException(422, "Invalid path")
    rows = db.execute(select(CommitRecord).options(defer(CommitRecord.diff_summary)).where(
        CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)
        .order_by(CommitRecord.committed_at.desc().nulls_last(), CommitRecord.sha).limit(FEED_LOAD)).scalars().all()
    notes = {t.commit_id: t for t in db.execute(select(TCCRecord).where(
        TCCRecord.commit_id.in_([c.id for c in rows]))).scalars()} if rows else {}
    names = author_names({c.author for c in rows})
    parsed = []
    for commit in rows:
        try:
            files = json.loads(commit.files_json)
        except ValueError:
            files = []
        parsed.append((commit, files if isinstance(files, list) else []))

    people: dict[str, dict] = {}
    for commit, _ in parsed:
        entry = people.setdefault(names[commit.author], {"person": names[commit.author], "commits": 0,
                                                         "first_at": None, "last_at": None})
        entry["commits"] += 1
        date = commit.committed_at
        if date and (entry["first_at"] is None or date < entry["first_at"]):
            entry["first_at"] = date
        if date and (entry["last_at"] is None or date > entry["last_at"]):
            entry["last_at"] = date

    def keep(item) -> bool:
        commit, files = item
        if author and names[commit.author] != author:
            return False
        if notes_only and commit.id not in notes:
            return False
        if wanted and not any(f.get("name") == wanted or str(f.get("name", "")).startswith(wanted + "/") for f in files):
            return False
        return True

    kept = [item for item in parsed if keep(item)]
    page = kept[offset:offset + limit]
    note_authors = names_of(db, {notes[c.id].user_id for c, _ in page if c.id in notes})
    base = repo.html_url.rstrip("/")
    latest = db.execute(select(func.max(CommitRecord.created_at)).where(
        CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)).scalar_one()
    commits = []
    for commit, files in page:
        note = notes.get(commit.id)
        message = commit.message or ""
        commits.append({
            "sha": commit.sha, "short": commit.sha[:9], "author": names[commit.author],
            "committed_at": commit.committed_at, "title": (message.splitlines() or [""])[0][:200], "message": message,
            "files": [{"name": f.get("name"), "status": f.get("status"), "additions": f.get("additions", 0),
                       "deletions": f.get("deletions", 0)} for f in files[:FILES_SHOWN]],
            "files_total": len(files),
            "note": {"id": note.id, "body": commit_note_body(note), "author": note_authors.get(note.user_id, "Former member"),
                     "created_at": iso(note.created_at)} if note else None,
            "url": f"{base}/commit/{commit.sha}"})
    return {"branch": branch, "total": len(kept), "offset": offset, "limit": limit,
            "has_more": offset + len(page) < len(kept), "imported_at": iso(latest), "commits": commits,
            "authors": sorted(people.values(), key=lambda p: (-p["commits"], p["person"]))}


@router.get("/repositories/{repo_id}/notes")
def branch_notes(repo_id: str, branch: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Every note on a branch, newest first: notes on files and notes on commits."""
    _, project = history_scope(db, repo_id, branch, user)
    can_write = bool(effective_bits(db, project, user, branch) & Permission.WRITE_TCC)
    file_notes = db.execute(select(FileReviewNote).where(
        FileReviewNote.repository_id == repo_id, FileReviewNote.branch == branch)).scalars().all()
    commit_notes = db.execute(select(TCCRecord, CommitRecord.sha, CommitRecord.message).join(
        CommitRecord, TCCRecord.commit_id == CommitRecord.id).where(
        CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)).all()
    authors = names_of(db, {n.author_id for n in file_notes} | {t.user_id for t, _, _ in commit_notes})
    notes = [{"id": n.id, "kind": "file", "path": n.path, "sha": None, "commit_title": None, "body": n.body,
              "author": authors.get(n.author_id, "Former member"), "author_id": n.author_id,
              "created_at": iso(n.created_at), "updated_at": iso(n.updated_at),
              "can_edit": can_write and (n.author_id == user.id or project.owner_id == user.id)} for n in file_notes]
    notes += [{"id": t.id, "kind": "commit", "path": None, "sha": sha, "commit_title": (message or "").split("\n")[0][:200],
               "body": commit_note_body(t), "author": authors.get(t.user_id, "Former member"), "author_id": t.user_id,
               "created_at": iso(t.created_at), "updated_at": None, "can_edit": False}  # commit notes are permanent
              for t, sha, message in commit_notes]
    notes.sort(key=lambda note: note["created_at"], reverse=True)
    return {"branch": branch, "can_write": can_write, "notes": notes}


@router.get("/repositories/{repo_id}/freshness")
def branch_freshness(repo_id: str, branch: str, db: Session = Depends(get_db), user: User = Depends(current_user),
                     settings: Settings = Depends(get_settings)):
    """Is GitHub ahead of the index? One GitHub call; when GitHub cannot be asked the answers are null, never an error."""
    repo, project = history_scope(db, repo_id, branch, user, memory=False)
    snapshot = db.get(BranchSnapshot, (repo_id, branch))
    indexed = snapshot.head_sha if snapshot else None
    github = None
    try:
        rows = client_for_repository(db, repo, project, user, settings).commits(repo.github_owner, repo.github_name, branch, 1)
        github = rows[0].get("sha") if rows else None
    except HTTPException as exc:
        logger.info("freshness: GitHub not asked (HTTP %s)", exc.status_code)
    except Exception as exc:  # a network or decoding failure must not break the page that shows this
        logger.warning("freshness: GitHub check failed (%s)", type(exc).__name__)
    return {"branch": branch, "github_head": github, "indexed_head": indexed,
            "behind": github != indexed if github and indexed else None}


def _parse_files(files_json: str) -> list[dict]:
    try:
        parsed = json.loads(files_json)
        return parsed if isinstance(parsed, list) else []
    except ValueError:
        return []


def _build_timeline_points(
    db: Session,
    project,
    user: User,
    rows: list[tuple[TCCRecord, CommitRecord, Repository]],
    *,
    author: str | None = None,
    business_only: bool = False,
    q: str | None = None,
    order: str = "desc",
) -> tuple[list[dict], list[str]]:
    """Serialize authorized CCTB timeline milestones cleanly for both project-wide and repo feeds."""
    # Check per-(repo_id, branch) permissions and cache write capability once per branch.
    perm_cache: dict[str, int] = {}
    allowed_rows: list[tuple[TCCRecord, CommitRecord, Repository, int]] = []
    for note, commit, repo in rows:
        if commit.branch not in perm_cache:
            perm_cache[commit.branch] = effective_bits(db, project, user, commit.branch)
        bits = perm_cache[commit.branch]
        if (bits & Permission.VIEW_REPOSITORY) and (bits & Permission.VIEW_MEMORY):
            allowed_rows.append((note, commit, repo, bits))

    note_authors = names_of(db, {n.user_id for n, _, _, _ in allowed_rows})
    commit_authors = author_names({c.author for _, c, _, _ in allowed_rows})
    record_ids = [n.id for n, _, _, _ in allowed_rows]
    rev_counts = (
        dict(
            db.execute(
                select(CCTBRevision.tcc_record_id, func.count(CCTBRevision.id))
                .where(CCTBRevision.tcc_record_id.in_(record_ids))
                .group_by(CCTBRevision.tcc_record_id)
            ).all()
        )
        if record_ids
        else {}
    )
    all_authors = sorted({note_authors.get(n.user_id, "Former member") for n, _, _, _ in allowed_rows}
                         | set(commit_authors.values()))
    needle = (q or "").strip().lower()
    points: list[dict] = []
    for note, commit, repo, bits in allowed_rows:
        note_author = note_authors.get(note.user_id, "Former member")
        commit_author = commit_authors.get(commit.author, commit.author)
        if author and author not in {note_author, commit_author}:
            continue
        has_business = bool((note.business_before or "").strip() or (note.business_after or "").strip())
        if business_only and not has_business:
            continue
        if needle:
            haystack = "\n".join([
                commit.message or "", note.thought or "", note.code or "",
                note.comment or "", note.change_summary or "",
                note.business_before or "", note.business_after or "",
                note.file_path or "", repo.github_name,
            ]).lower()
            if needle not in haystack:
                continue
        files = _parse_files(commit.files_json)
        can_write = bool(bits & Permission.WRITE_TCC)
        can_edit = can_write and (note.user_id == user.id or project.owner_id == user.id)
        title = ((commit.message or "").splitlines() or [""])[0][:200]
        base = repo.html_url.rstrip("/")
        points.append({
            "id": note.id,
            "repository_id": repo.id,
            "repository_name": f"{repo.github_owner}/{repo.github_name}",
            "branch": commit.branch,
            "sha": commit.sha,
            "short": commit.sha[:9],
            "parent_sha": commit.parent_sha,
            "title": title,
            "message": commit.message or "",
            "commit_author": commit_author,
            "committed_at": commit.committed_at,
            "files": [{"name": f.get("name"), "status": f.get("status"), "additions": f.get("additions", 0),
                       "deletions": f.get("deletions", 0)} for f in files[:FILES_SHOWN]],
            "files_total": len(files),
            "url": f"{base}/commit/{commit.sha}",
            "cctb": serialize_cctb(note, note_author, can_edit=can_edit, revision_count=max(1, rev_counts.get(note.id, 1))),
        })
    points.sort(
        key=lambda item: (item["committed_at"] or item["cctb"]["created_at"] or "", item["sha"]),
        reverse=(order != "asc"),
    )
    return points, all_authors


@router.get("/repositories/{repo_id}/timeline")
def repository_timeline(
    repo_id: str, branch: str,
    author: str | None = None, business_only: bool = False, q: str | None = None,
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db), user: User = Depends(current_user),
):
    repo, project = history_scope(db, repo_id, branch, user)
    rows = db.execute(
        select(TCCRecord, CommitRecord, Repository)
        .join(CommitRecord, TCCRecord.commit_id == CommitRecord.id)
        .join(Repository, CommitRecord.repository_id == Repository.id)
        .where(CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)
    ).all()
    points, authors = _build_timeline_points(
        db, project, user, rows, author=author, business_only=business_only, q=q, order=order,
    )
    page = points[offset:offset + limit]
    return {
        "branch": branch, "total": len(points), "offset": offset, "limit": limit,
        "has_more": offset + len(page) < len(points), "points": page, "authors": authors,
        "repositories": [{"id": repo.id, "full_name": f"{repo.github_owner}/{repo.github_name}"}],
    }


@router.get("/projects/{project_id}/timeline")
def project_timeline(
    project_id: str,
    repo_id: str | None = None, branch: str | None = None,
    author: str | None = None, business_only: bool = False, q: str | None = None,
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db), user: User = Depends(current_user),
):
    project = project_for(db, project_id, user)
    if branch and not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    allowed_repos = repo_limit(db, project, user)
    if repo_id and allowed_repos is not None and repo_id not in allowed_repos:
        raise HTTPException(404, "Repository not found")
    repo_stmt = select(Repository).where(Repository.project_id == project_id).order_by(Repository.github_name)
    if allowed_repos is not None:
        repo_stmt = repo_stmt.where(Repository.id.in_(allowed_repos or {""}))
    project_repos = db.execute(repo_stmt).scalars().all()
    stmt = (
        select(TCCRecord, CommitRecord, Repository)
        .join(CommitRecord, TCCRecord.commit_id == CommitRecord.id)
        .join(Repository, CommitRecord.repository_id == Repository.id)
        .where(Repository.project_id == project_id)
    )
    if allowed_repos is not None:
        stmt = stmt.where(Repository.id.in_(allowed_repos or {""}))
    if repo_id:
        stmt = stmt.where(Repository.id == repo_id)
    if branch:
        stmt = stmt.where(CommitRecord.branch == branch)
    rows = db.execute(stmt).all()
    points, authors = _build_timeline_points(
        db, project, user, rows, author=author, business_only=business_only, q=q, order=order,
    )
    page = points[offset:offset + limit]
    return {
        "project_id": project_id, "total": len(points), "offset": offset, "limit": limit,
        "has_more": offset + len(page) < len(points), "points": page, "authors": authors,
        "repositories": [{"id": r.id, "full_name": f"{r.github_owner}/{r.github_name}"} for r in project_repos],
    }
