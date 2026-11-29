"""External HTTP routes for timeline-service (history feed, file review notes, CCTB timelines, questions)."""
from __future__ import annotations

import json
import re
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from devhive_shared.auth_bridge import auth_header_from, authorize_project, authorize_user, emit_audit

router = APIRouter(tags=["Timeline"])


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


def _repo_and_auth(
    request: Request,
    repo_id: str,
    authorization: str,
    *,
    permission: str | None = "VIEW_REPOSITORY",
    branch: str | None = None,
):
    repo = request.app.state.rpc.get_json("indexer", f"/internal/repositories/{repo_id}")
    auth_ctx = authorize_project(
        request,
        authorization,
        repo["project_id"],
        permission=permission,
        repository_id=repo_id,
        branch=branch,
    )
    return repo, auth_ctx


def _names_of(request: Request, user_ids: set[str]) -> dict[str, str]:
    ids = [uid for uid in user_ids if uid]
    if not ids:
        return {}
    return request.app.state.rpc.post_json("identity", "/internal/users/batch-names", json={"user_ids": ids}).get("names", {})


@router.get("/repositories/{repo_id}/feed")
def commit_feed(
    repo_id: str,
    branch: str,
    request: Request,
    author: str = Query(default=""),
    path: str = Query(default=""),
    notes_only: bool = False,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cctb import format_cctb_body, serialize_cctb
    from app.models import TCCRecord
    from app.permissions import Permission, valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    see_notes = bool(auth_ctx["effective_bits"] & int(Permission.VIEW_MEMORY))
    if notes_only and not see_notes:
        raise HTTPException(403, "view_memory denied")

    commits = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": branch, "limit": 2000}
    )["commits"]
    snap = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/snapshot-meta", params={"branch": branch}
    )

    notes_by_commit: dict[str, TCCRecord] = {}
    names: dict[str, str] = {}
    commit_ids = [c["id"] for c in commits]
    if see_notes and commit_ids:
        all_notes = db.execute(select(TCCRecord).where(TCCRecord.commit_id.in_(commit_ids))).scalars().all()
        notes_by_commit = {n.commit_id: n for n in all_notes}
        names = _names_of(request, {n.user_id for n in all_notes})

    author_q = author.strip().lower()
    path_q = path.strip().strip("/").lower()
    matched = []
    authors_seen: dict[str, str] = {}
    for c in commits:
        if c.get("author"):
            authors_seen.setdefault(c["author"], c["author"])
        files = json.loads(c.get("files_json") or "[]")
        if author_q and author_q not in (c.get("author") or "").lower():
            continue
        if path_q and not any((f.get("name") or "").lower().startswith(path_q) for f in files):
            continue
        note = notes_by_commit.get(c["id"])
        if notes_only and note is None:
            continue
        matched.append((c, files, note))

    total = len(matched)
    page = matched[offset: offset + limit]
    base_url = repo["html_url"].rstrip("/")
    items = []
    for c, files, note in page:
        note_obj = None
        if note is not None:
            note_obj = {
                **serialize_cctb(note, names.get(note.user_id, "Former member"), can_edit=note.user_id == auth_ctx["user_id"]),
                "body": format_cctb_body(note),
            }
        items.append({
            "sha": c["sha"],
            "short_sha": c["sha"][:7],
            "message": c.get("message") or "",
            "author": c.get("author"),
            "committed_at": c.get("committed_at"),
            "files_total": len(files),
            "files": files[:20],
            "note": note_obj,
            "github_url": f"{base_url}/commit/{c['sha']}",
        })
    return {
        "branch": branch,
        "head_sha": snap.get("head_sha"),
        "indexed_at": snap.get("indexed_at"),
        "total": total,
        "has_more": offset + len(items) < total,
        "authors": sorted(authors_seen),
        "commits": items,
    }


@router.get("/repositories/{repo_id}/notes")
def list_notes(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cctb import format_cctb_body, serialize_cctb
    from app.models import FileReviewNote, TCCRecord
    from app.permissions import valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="VIEW_MEMORY", branch=branch)
    commits_list = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": branch, "limit": 2000}
    )["commits"]
    commits_by_id = {c["id"]: c for c in commits_list}

    tcc_rows = (
        db.execute(
            select(TCCRecord).where(TCCRecord.commit_id.in_(commits_by_id.keys())).order_by(TCCRecord.created_at.desc())
        ).scalars().all()
        if commits_by_id
        else []
    )
    file_rows = db.execute(select(FileReviewNote).where(
        FileReviewNote.repository_id == repo_id, FileReviewNote.branch == branch
    ).order_by(FileReviewNote.updated_at.desc())).scalars().all()
    names = _names_of(request, {r.user_id for r in tcc_rows} | {r.user_id for r in file_rows})
    user_id = auth_ctx["user_id"]

    commit_notes = []
    for n in tcc_rows:
        c = commits_by_id.get(n.commit_id)
        if c is None:
            continue
        commit_notes.append({
            **serialize_cctb(n, names.get(n.user_id, "Former member"), can_edit=n.user_id == user_id),
            "sha": c["sha"],
            "short_sha": c["sha"][:7],
            "title": (c.get("message") or "").splitlines()[0] if c.get("message") else "",
            "body": format_cctb_body(n),
        })
    file_notes = [{
        "id": fn.id, "path": fn.file_path, "body": fn.body,
        "author": names.get(fn.user_id, "Former member"),
        "created_at": fn.created_at.isoformat() if fn.created_at else None,
        "updated_at": fn.updated_at.isoformat() if fn.updated_at else None,
        "can_edit": fn.user_id == user_id,
    } for fn in file_rows]
    return {"branch": branch, "commit_notes": commit_notes, "file_notes": file_notes}


@router.get("/repositories/{repo_id}/freshness")
def branch_freshness(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
):
    from app.permissions import valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _repo_and_auth(request, repo_id, authorization, permission="VIEW_REPOSITORY", branch=branch)
    snap = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/snapshot-meta", params={"branch": branch}
    )
    return {
        "branch": branch, "behind": 0, "status": "ok",
        "head_sha": snap.get("head_sha"), "remote_sha": snap.get("head_sha"),
        "indexed_at": snap.get("indexed_at"),
    }


@router.get("/repositories/{repo_id}/timeline")
def repository_timeline(
    repo_id: str,
    branch: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cctb import serialize_cctb
    from app.models import TCCRecord
    from app.permissions import valid_branch

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="VIEW_MEMORY", branch=branch)
    commits_list = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": branch, "limit": 2000}
    )["commits"]
    commits_by_id = {c["id"]: c for c in commits_list}
    rows = (
        db.execute(
            select(TCCRecord).where(TCCRecord.commit_id.in_(commits_by_id.keys())).order_by(TCCRecord.created_at.desc())
        ).scalars().all()
        if commits_by_id
        else []
    )
    names = _names_of(request, {r.user_id for r in rows})
    base_url = repo["html_url"].rstrip("/")
    points = []
    for n in rows:
        c = commits_by_id.get(n.commit_id)
        if c is None:
            continue
        files = json.loads(c.get("files_json") or "[]")
        points.append({
            **serialize_cctb(n, names.get(n.user_id, "Former member"), can_edit=n.user_id == auth_ctx["user_id"]),
            "repository_id": repo["id"],
            "repository_name": repo["full_name"],
            "branch": branch,
            "sha": c["sha"],
            "short_sha": c["sha"][:7],
            "title": (c.get("message") or "").splitlines()[0] if c.get("message") else "",
            "commit_author": c.get("author"),
            "committed_at": c.get("committed_at"),
            "files": files[:20],
            "files_total": len(files),
            "github_url": f"{base_url}/commit/{c['sha']}",
        })
    points.sort(key=lambda p: (p.get("committed_at") or p.get("created_at") or ""), reverse=True)
    return {"repository_id": repo_id, "branch": branch, "total": len(points), "points": points}


@router.get("/projects/{project_id}/timeline")
def project_timeline(
    project_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cctb import serialize_cctb
    from app.models import TCCRecord

    auth_ctx = authorize_project(request, authorization, project_id, permission="VIEW_MEMORY")
    allowed = set(auth_ctx["allowed_repo_ids"]) if auth_ctx.get("allowed_repo_ids") is not None else None
    repos_info = request.app.state.rpc.get_json("indexer", f"/internal/projects/{project_id}/repositories")["repositories"]
    repos = {r["id"]: r for r in repos_info if allowed is None or r["id"] in allowed}
    if not repos:
        return {"project_id": project_id, "total": 0, "repositories": [], "points": []}

    commits_by_id: dict[str, dict] = {}
    for rid, rinfo in repos.items():
        c_list = request.app.state.rpc.get_json(
            "indexer", f"/internal/repositories/{rid}/commits", params={"branch": rinfo["default_branch"], "limit": 500}
        )["commits"]
        for c in c_list:
            commits_by_id[c["id"]] = {**c, "repository_id": rid}

    rows = (
        db.execute(
            select(TCCRecord).where(TCCRecord.commit_id.in_(commits_by_id.keys())).order_by(TCCRecord.created_at.desc())
        ).scalars().all()
        if commits_by_id
        else []
    )
    names = _names_of(request, {r.user_id for r in rows})
    points = []
    for n in rows:
        c = commits_by_id.get(n.commit_id)
        if c is None:
            continue
        r = repos.get(c["repository_id"])
        if r is None:
            continue
        files = json.loads(c.get("files_json") or "[]")
        points.append({
            **serialize_cctb(n, names.get(n.user_id, "Former member"), can_edit=n.user_id == auth_ctx["user_id"]),
            "repository_id": r["id"],
            "repository_name": r["full_name"],
            "branch": c["branch"],
            "sha": c["sha"],
            "short_sha": c["sha"][:7],
            "title": (c.get("message") or "").splitlines()[0] if c.get("message") else "",
            "commit_author": c.get("author"),
            "committed_at": c.get("committed_at"),
            "files": files[:20],
            "files_total": len(files),
            "github_url": f"{r['html_url'].rstrip('/')}/commit/{c['sha']}",
        })
    points.sort(key=lambda p: (p.get("committed_at") or p.get("created_at") or ""), reverse=True)
    return {
        "project_id": project_id,
        "total": len(points),
        "repositories": [{"id": r["id"], "full_name": r["full_name"], "default_branch": r["default_branch"]} for r in repos.values()],
        "points": points,
    }


@router.get("/repositories/{repo_id}/file-review")
def file_review_endpoint(
    repo_id: str,
    branch: str,
    path: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import FileReviewNote
    from app.permissions import valid_branch
    from app.scope import valid_path

    if not valid_branch(branch) or not valid_path(path):
        raise HTTPException(422, "Invalid branch or file path")
    _, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="VIEW_MEMORY", branch=branch)
    clean_path = path.strip().strip("/")
    notes = db.execute(select(FileReviewNote).where(
        FileReviewNote.repository_id == repo_id, FileReviewNote.branch == branch, FileReviewNote.file_path == clean_path,
    ).order_by(FileReviewNote.created_at.desc())).scalars().all()
    names = _names_of(request, {n.user_id for n in notes})
    return {
        "branch": branch,
        "path": clean_path,
        "latest": [],
        "commits": [],
        "contributors": [],
        "notes": [{
            "id": n.id, "body": n.body, "author": names.get(n.user_id, "Former member"),
            "created_at": n.created_at.isoformat() if n.created_at else None,
            "updated_at": n.updated_at.isoformat() if n.updated_at else None,
            "can_edit": n.user_id == auth_ctx["user_id"],
        } for n in notes],
    }


@router.post("/repositories/{repo_id}/file-review/notes", status_code=201)
def add_file_note(
    repo_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import FileReviewNote, uid
    from app.permissions import valid_branch
    from app.schemas import FileReviewNoteIn
    from app.scope import valid_path

    parsed = FileReviewNoteIn(**body)
    if not valid_branch(parsed.branch) or not valid_path(parsed.path):
        raise HTTPException(422, "Invalid branch or file path")
    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="WRITE_TCC", branch=parsed.branch)
    note = FileReviewNote(id=uid(), repository_id=repo_id, branch=parsed.branch,
                          file_path=parsed.path.strip().strip("/"), user_id=auth_ctx["user_id"],
                          body=parsed.body.strip())
    db.add(note)
    db.commit()
    emit_audit(request, project_id=repo["project_id"], actor_id=auth_ctx["user_id"],
               action="memory.file_note.create", target=note.file_path, allowed=True, repository_id=repo_id)
    return {
        "id": note.id, "body": note.body, "author": auth_ctx["name"],
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
        "can_edit": True,
    }


@router.put("/repositories/{repo_id}/file-review/notes/{note_id}")
def update_file_note(
    repo_id: str,
    note_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import FileReviewNote, now
    from app.schemas import FileReviewNoteUpdateIn

    parsed = FileReviewNoteUpdateIn(**body)
    note = db.get(FileReviewNote, note_id)
    if note is None or note.repository_id != repo_id:
        raise HTTPException(404, "Note not found")
    _, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="WRITE_TCC", branch=note.branch)
    if note.user_id != auth_ctx["user_id"]:
        raise HTTPException(403, "Only the person who wrote a note can change it")
    note.body = parsed.body.strip()
    note.updated_at = now()
    db.commit()
    return {
        "id": note.id, "body": note.body, "author": auth_ctx["name"],
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
        "can_edit": True,
    }


@router.get("/repositories/{repo_id}/cctb/status")
def cctb_status(
    repo_id: str,
    request: Request,
    branch: str | None = None,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cadence import compute_push_status
    from app.permissions import valid_branch

    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="VIEW_REPOSITORY")
    target_branch = branch or repo["default_branch"]
    if not valid_branch(target_branch):
        raise HTTPException(422, "Invalid branch")
    policy = request.app.state.rpc.get_json(
        "identity", f"/internal/projects/{repo['project_id']}/cctb-policy", params={"repository_id": repo_id}
    )
    commits = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": target_branch, "limit": 2000}
    )["commits"]
    commit_ids = [c["id"] for c in commits]
    return compute_push_status(
        db,
        repository_id=repo_id,
        branch=target_branch,
        user_id=auth_ctx["user_id"],
        policy=policy,
        branch_commit_ids=commit_ids,
    )


@router.post("/repositories/{repo_id}/pushes", status_code=201)
def report_push(
    repo_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cadence import compute_push_status, record_push_event
    from app.permissions import valid_branch
    from app.schemas import PushReportIn

    parsed = PushReportIn(**body)
    if not valid_branch(parsed.branch):
        raise HTTPException(422, "Invalid branch")
    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="WRITE_TCC", branch=parsed.branch)
    files_data = [f.model_dump() for f in parsed.files_changed]
    commits_data = [c.model_dump() for c in parsed.commits]
    request.app.state.rpc.post_json(
        "indexer",
        f"/internal/repositories/{repo_id}/ensure-commits",
        json={
            "branch": parsed.branch,
            "head_sha": parsed.head_sha,
            "base_sha": parsed.base_sha,
            "commits": commits_data,
            "files_changed": files_data,
            "author_fallback": auth_ctx["name"],
        },
    )
    event = record_push_event(
        db,
        repository_id=repo_id,
        branch=parsed.branch,
        user_id=auth_ctx["user_id"],
        head_sha=parsed.head_sha,
        base_sha=parsed.base_sha,
        commit_shas=parsed.commit_shas,
        files_changed=files_data,
        source=parsed.source,
    )
    policy = request.app.state.rpc.get_json(
        "identity", f"/internal/projects/{repo['project_id']}/cctb-policy", params={"repository_id": repo_id}
    )
    commits = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": parsed.branch, "limit": 2000}
    )["commits"]
    status = compute_push_status(
        db,
        repository_id=repo_id,
        branch=parsed.branch,
        user_id=auth_ctx["user_id"],
        policy=policy,
        branch_commit_ids=[c["id"] for c in commits],
    )
    db.commit()
    emit_audit(
        request, project_id=repo["project_id"], actor_id=auth_ctx["user_id"],
        action="memory.push", target=event.head_sha, allowed=True, repository_id=repo_id,
        detail=f"dev={status['dev_pushes']}/{status['dev_push_threshold']} repo={status['repo_pushes']}/{status['repo_push_threshold']}",
    )
    return {"push_id": event.id, **status}


@router.post("/repositories/{repo_id}/tcc", status_code=201)
@router.post("/repositories/{repo_id}/cctb", status_code=201)
def add_tcc(
    repo_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cadence import compute_push_status, normalize_changed_files, record_cctb_revision
    from app.cctb import format_cctb_chunk
    from app.models import TCCRecord, uid
    from app.permissions import valid_branch
    from app.schemas import TCCIn

    parsed = TCCIn(**body)
    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="WRITE_TCC", branch=parsed.branch)
    if not valid_branch(parsed.branch) or not re.fullmatch(r"[0-9a-fA-F]{40}", parsed.sha):
        raise HTTPException(422, "Invalid branch or commit SHA")
    policy = request.app.state.rpc.get_json(
        "identity", f"/internal/projects/{repo['project_id']}/cctb-policy", params={"repository_id": repo_id}
    )
    if parsed.source == "web" and not policy["allow_web_create"]:
        raise HTTPException(403, "New CCTB records must be created via the DevHive Desktop Widget; use Edit CCTB on the web Timeline to refine existing entries.")
    commits = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": parsed.branch, "limit": 2000}
    )["commits"]
    commit = next((c for c in commits if c["sha"] == parsed.sha.lower()), None)
    if commit is None:
        if parsed.source == "desktop_widget" and parsed.files_changed:
            ensured = request.app.state.rpc.post_json(
                "indexer",
                f"/internal/repositories/{repo_id}/ensure-commits",
                json={
                    "branch": parsed.branch,
                    "head_sha": parsed.sha,
                    "commits": [],
                    "files_changed": [f.model_dump() for f in parsed.files_changed],
                    "author_fallback": auth_ctx["name"],
                },
            )
            commit = ensured.get("commit")
            commits.append(commit)
        else:
            raise HTTPException(404, "Commit not found on branch (sync the repository first)")
    existing = db.execute(select(TCCRecord).where(TCCRecord.commit_id == commit["id"])).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(409, "This commit already has a CCTB record")

    files = json.loads(commit.get("files_json") or "[]")
    files_changed = normalize_changed_files([f.model_dump() for f in parsed.files_changed])
    if parsed.source == "desktop_widget":
        if not files_changed:
            raise HTTPException(422, "Code & file changes are mandatory for CCTB capture.")
        if len(parsed.thought.strip()) < 10:
            raise HTTPException(422, "Thoughts (why this code was written) is mandatory (minimum 10 characters).")
    elif not files_changed:
        files_changed = normalize_changed_files(files)

    file_path = parsed.file_path or (files_changed[0]["path"] if files_changed else None)
    status = compute_push_status(
        db,
        repository_id=repo_id,
        branch=parsed.branch,
        user_id=auth_ctx["user_id"],
        policy=policy,
        branch_commit_ids=[c["id"] for c in commits],
    )
    business_before = parsed.business_before.strip() or (
        policy["default_business_before"] if parsed.source == "desktop_widget" else ""
    )
    business_after = parsed.business_after.strip() or (
        policy["default_business_after"] if parsed.source == "desktop_widget" else ""
    )
    covered_shas = [s.lower() for s in (parsed.covered_shas or status["pending_shas"] or [commit["sha"]])]

    record = TCCRecord(
        id=uid(), commit_id=commit["id"], user_id=auth_ctx["user_id"],
        thought=parsed.thought.strip(), comment=parsed.comment, change_summary=parsed.change_summary,
        code=parsed.code.strip() or None, business_before=business_before or None,
        business_after=business_after or None, file_path=file_path,
        files_changed_json=json.dumps(files_changed),
        covered_shas_json=json.dumps(covered_shas),
        commit_range=parsed.commit_range,
        source=parsed.source or "api",
        dev_push_count=status["dev_pushes"],
        repo_push_count=status["repo_pushes"],
    )
    db.add(record)
    db.flush()
    rev = record_cctb_revision(db, record, editor_user_id=auth_ctx["user_id"], source=record.source or "api")
    db.commit()
    text = format_cctb_chunk(
        record.thought, record.change_summary, record.comment,
        code=record.code or "", business_before=record.business_before or "",
        business_after=record.business_after or "", file_path=file_path, files_changed=files_changed,
    )
    request.app.state.rpc.post_json(
        "indexer",
        f"/internal/repositories/{repo_id}/tcc-chunk",
        json={"branch": parsed.branch, "commit_id": commit["id"], "text": text},
    )
    emit_audit(request, project_id=repo["project_id"], actor_id=auth_ctx["user_id"],
               action="memory.tcc.create", target=commit["sha"], allowed=True, repository_id=repo_id)
    return {"id": record.id, "sha": commit["sha"], "branch": parsed.branch, "revision": rev.version, "files_changed": files_changed}


@router.put("/repositories/{repo_id}/tcc/{record_id}")
@router.put("/repositories/{repo_id}/cctb/{record_id}")
def update_tcc(
    repo_id: str,
    record_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cadence import record_cctb_revision
    from app.cctb import format_cctb_chunk, serialize_cctb
    from app.models import TCCRecord, now
    from app.schemas import TCCUpdateIn

    parsed = TCCUpdateIn(**body)
    record = db.get(TCCRecord, record_id)
    if record is None:
        raise HTTPException(404, "CCTB record not found")
    repo, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="WRITE_TCC")
    commits = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": repo["default_branch"], "limit": 2000}
    )["commits"]
    commit = next((c for c in commits if c["id"] == record.commit_id), None)
    branch_name = commit["branch"] if commit else repo["default_branch"]

    if record.user_id != auth_ctx["user_id"] and not auth_ctx.get("is_owner"):
        raise HTTPException(403, "Only the person who wrote this CCTB record or workspace owner can edit it")
    if len(parsed.thought.strip()) < 2:
        raise HTTPException(422, "Thought cannot be empty")

    record.thought = parsed.thought.strip()
    record.code = parsed.code.strip() or None
    record.comment = parsed.comment
    record.change_summary = parsed.change_summary
    record.business_before = parsed.business_before.strip() or None
    record.business_after = parsed.business_after.strip() or None
    if parsed.file_path:
        record.file_path = parsed.file_path
    record.updated_at = now()
    rev = record_cctb_revision(db, record, editor_user_id=auth_ctx["user_id"], source=parsed.source or "web_edit")
    db.commit()

    try:
        files_changed = json.loads(record.files_changed_json or "[]")
    except ValueError:
        files_changed = []
    text = format_cctb_chunk(
        record.thought, record.change_summary, record.comment,
        code=record.code or "", business_before=record.business_before or "",
        business_after=record.business_after or "", file_path=record.file_path, files_changed=files_changed,
    )
    request.app.state.rpc.post_json(
        "indexer",
        f"/internal/repositories/{repo_id}/tcc-chunk",
        json={"branch": branch_name, "commit_id": record.commit_id, "text": text},
    )
    return serialize_cctb(record, auth_ctx["name"], can_edit=True, revision_count=rev.version)


@router.get("/repositories/{repo_id}/cctb/{record_id}/revisions")
def get_cctb_revisions_ms(
    repo_id: str,
    record_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.cadence import list_cctb_revisions
    from app.models import CCTBRevision, TCCRecord

    record = db.get(TCCRecord, record_id)
    if record is None:
        raise HTTPException(404, "CCTB record not found")
    repo, _ = _repo_and_auth(request, repo_id, authorization, permission="VIEW_MEMORY")
    revs = db.execute(select(CCTBRevision).where(CCTBRevision.tcc_record_id == record.id)).scalars().all()
    user_ids = list({r.edited_by_user_id for r in revs} | {record.user_id})
    names = request.app.state.rpc.post_json("identity", "/internal/users/batch-names", json={"user_ids": user_ids}).get("names", {})
    revisions = list_cctb_revisions(db, record.id, names_lookup=names)
    if not revisions:
        revisions = [{
            "id": record.id,
            "version": 1,
            "source": record.source or "api",
            "edited_by": names.get(record.user_id, "Former member"),
            "edited_by_id": record.user_id,
            "thought": record.thought,
            "code": record.code or "",
            "comment": record.comment or "",
            "change_summary": record.change_summary or "",
            "files_changed": json.loads(record.files_changed_json or "[]") if record.files_changed_json else [],
            "business_before": record.business_before or "",
            "business_after": record.business_after or "",
            "file_path": record.file_path,
            "created_at": record.created_at.isoformat() if record.created_at else None,
        }]
    return {"record_id": record.id, "revisions": revisions}


@router.get("/repositories/{repo_id}/questions")
def recent_questions(
    repo_id: str,
    branch: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=50),
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import QuestionLog
    from app.permissions import valid_branch
    from app.routes.questions import question_json

    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    _, auth_ctx = _repo_and_auth(request, repo_id, authorization, permission="VIEW_MEMORY", branch=branch)
    rows = db.execute(select(QuestionLog).where(
        QuestionLog.user_id == auth_ctx["user_id"],
        QuestionLog.repository_id == repo_id,
        QuestionLog.branch == branch,
    ).order_by(QuestionLog.created_at.desc()).limit(limit)).scalars().all()
    return [question_json(row) for row in rows]


@router.put("/questions/{question_id}/rating")
def rate_question(
    question_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import QuestionLog
    from app.schemas import RatingIn

    parsed = RatingIn(**body)
    auth_ctx = authorize_user(request, authorization)
    row = db.get(QuestionLog, question_id)
    if row is None or row.user_id != auth_ctx["user_id"]:
        raise HTTPException(404, "Question not found")
    row.helpful = parsed.helpful
    db.commit()
    return {"id": row.id, "helpful": row.helpful}


@router.delete("/questions/{question_id}", status_code=204)
def delete_question(
    question_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import QuestionLog

    auth_ctx = authorize_user(request, authorization)
    row = db.get(QuestionLog, question_id)
    if row is None or row.user_id != auth_ctx["user_id"]:
        raise HTTPException(404, "Question not found")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
