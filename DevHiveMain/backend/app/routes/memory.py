import json
import logging
import re
import time
from collections import Counter
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, defer
from .. import answer_cache, intent_model, usage as usage_meter
from ..answers import history_answer, show_answer
from ..cadence import (
    compute_push_status,
    ensure_commits_from_push,
    get_effective_policy,
    list_cctb_revisions,
    normalize_changed_files,
    record_cctb_revision,
    record_push_event,
)
from ..config import Settings
from ..deps import current_user, get_db, get_settings
from ..cctb import format_cctb_body, format_cctb_chunk, serialize_cctb, upsert_tcc_chunk
from ..expand import expand
from ..llm import explain
from ..models import (BranchEmbeddingState, CCTBRevision, CommitRecord, FileChunk, FileDependency, FileMeta, FileReviewNote, FolderSummary,
                      RepoGuide, TCCRecord, User, now)
from ..permissions import Permission, effective_bits, log, repository_for, require_permission, valid_branch
from ..rag import embed, embedding_profile, rank_linked_files, search
from ..query import rewrite, skips_ai, understand
from ..router import DEPTH_TASK, Plan, workspace_policy
from ..retrieval import is_broad, linked_windows, resolve_profile, retrieve_evidence
from ..schemas import ChatIn, FileReviewNoteIn, FileReviewNoteUpdateIn, PushReportIn, TCCIn, TCCUpdateIn
from ..scope import covers, normalize_scope, valid_path
from ..sync_jobs import coverage_for, coverage_note
from .questions import build_trace, record_question, save_side_records
from .repositories import client_for_repository


router = APIRouter(tags=["Engineering memory"])


def require_file_read(db: Session, project, user: User, repo_id: str, branch: str, path: str) -> None:
    """The branch and path are well formed and the person may read this repository's code and memory on that branch."""
    if not valid_branch(branch) or not valid_path(path):
        raise HTTPException(422, "Invalid branch or file path")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo_id)


def file_scope(db: Session, repo_id: str, branch: str, path: str, user: User):
    repo, project = repository_for(db, repo_id, user)
    require_file_read(db, project, user, repo_id, branch, path)
    return repo, project


_AUTHOR = re.compile(r"^(.*?)(?: \(@([^)]+)\))?$")


def author_names(authors: set[str]) -> dict[str, str]:
    """Map raw commit authors to one display name per person.

    Older commits often lack a linked GitHub login, so the same person appears as
    "Name", "Name (@login)" and "login"; merge them through the login.
    """
    login_of: dict[str, str] = {}
    display: dict[str, str] = {}
    for author in sorted(authors):
        name, login = _AUTHOR.match(author).groups()
        if login:
            login_of[name.lower()] = login_of[login.lower()] = login.lower()
            display.setdefault(login.lower(), author)
    mapping = {}
    for author in authors:
        name, login = _AUTHOR.match(author).groups()
        key = (login or login_of.get(name.lower()) or name).lower()
        mapping[author] = display.get(key, author)
    return mapping


def branch_history(db: Session, repo_id: str, branch: str) -> tuple[list, dict, dict]:
    """Imported commits (newest first, parsed file lists), their TCC records and author display names."""
    # The newest 500, without the diff text (up to 12 KB a commit, and nothing here reads it).
    rows = db.execute(select(CommitRecord).options(defer(CommitRecord.diff_summary)).where(
        CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)
        .order_by(CommitRecord.committed_at.desc().nulls_last()).limit(500)).scalars().all()
    parsed = []
    for commit in rows:
        try:
            files = json.loads(commit.files_json)
        except ValueError:
            files = []
        parsed.append((commit, files))
    tcc = {t.commit_id: t for t in db.execute(select(TCCRecord).join(
        CommitRecord, TCCRecord.commit_id == CommitRecord.id).where(
        CommitRecord.repository_id == repo_id, CommitRecord.branch == branch)).scalars()}
    return parsed, tcc, author_names({commit.author for commit, _ in parsed})


def team_summary(history: tuple[list, dict, dict], limit: int = 8) -> list[dict]:
    """Who worked on the branch: commit counts, active period and the files they touched most."""
    people: dict[str, dict] = {}
    for commit, files in history[0]:
        person = history[2].get(commit.author, commit.author)
        entry = people.setdefault(person, {"person": person, "commits": 0,
            "first_at": None, "last_at": None, "files": Counter(), "recent": []})
        entry["commits"] += 1
        date = commit.committed_at
        if date and (entry["first_at"] is None or date < entry["first_at"]):
            entry["first_at"] = date
        if date and (entry["last_at"] is None or date > entry["last_at"]):
            entry["last_at"] = date
        entry["files"].update(f.get("name", "") for f in files[:30] if f.get("name"))
        if len(entry["recent"]) < 3:
            entry["recent"].append({"sha": commit.sha, "message": commit.message.splitlines()[0][:120] if commit.message else "",
                                    "committed_at": date})
    ranked = sorted(people.values(), key=lambda p: p["commits"], reverse=True)[:limit]
    for entry in ranked:
        entry["files"] = [name for name, _ in entry["files"].most_common(5)]
    return ranked


def file_review_data(db: Session, repo_id: str, branch: str, path: str, user: User, owner_id: str,
                     history: tuple[list, dict, dict] | None = None, repo_url: str = "") -> dict:
    note_rows = db.execute(select(FileReviewNote).where(
        FileReviewNote.repository_id == repo_id, FileReviewNote.branch == branch,
        FileReviewNote.path == path).order_by(FileReviewNote.created_at.desc())).scalars().all()
    notes = [{"id": note.id, "body": note.body,
              "author": (db.get(User, note.author_id).name if db.get(User, note.author_id) else "Former member"),
              "author_id": note.author_id, "can_edit": note.author_id == user.id or owner_id == user.id,
              "created_at": note.created_at.isoformat(), "updated_at": note.updated_at.isoformat()}
             for note in note_rows]
    deps = db.execute(select(FileDependency).where(FileDependency.repository_id == repo_id,
        FileDependency.branch == branch, FileDependency.source_path == path)).scalars().all()
    used_by = db.execute(select(FileDependency).where(FileDependency.repository_id == repo_id,
        FileDependency.branch == branch, FileDependency.target_path == path)).scalars().all()
    commits, tcc_by_commit, names = history if history is not None else branch_history(db, repo_id, branch)
    changes = []
    people: Counter = Counter()
    last_seen: dict[str, str] = {}
    thoughts = [{"id": note["id"], "body": note["body"], "author": note["author"],
                 "kind": "review", "created_at": note["created_at"]} for note in notes]
    for commit, files in commits:
        touched = next((row for row in files if row.get("name") == path), None)
        if touched is None:
            continue
        person = names.get(commit.author, commit.author)
        people[person] += 1
        if commit.committed_at and commit.committed_at > last_seen.get(person, ""):
            last_seen[person] = commit.committed_at
        changes.append({"sha": commit.sha, "author": person,
                        "message": commit.message.splitlines()[0] if commit.message else "",
                        "committed_at": commit.committed_at, "status": touched.get("status", ""),
                        "additions": touched.get("additions", 0), "deletions": touched.get("deletions", 0),
                        "url": f"{repo_url}/commit/{commit.sha}" if repo_url else None})
        tcc = tcc_by_commit.get(commit.id)
        if tcc:
            author = db.get(User, tcc.user_id)
            thoughts.append({"id": tcc.id, "body": format_cctb_body(tcc), "thought": tcc.thought,
                             "code": tcc.code or "", "comment": tcc.comment or "",
                             "business_before": tcc.business_before or "", "business_after": tcc.business_after or "",
                             "file_path": tcc.file_path, "sha": commit.sha,
                             "author": author.name if author else commit.author,
                             "kind": "commit thought", "created_at": tcc.created_at.isoformat()})
    return {"path": path, "branch": branch, "notes": notes,
            "thoughts": thoughts, "changes": changes[:12],
            "contributors": [{"person": person, "commits": count, "last_at": last_seen.get(person)}
                             for person, count in people.most_common(8)],
            "imports": sorted({row.target_path for row in deps}),
            "used_by": sorted({row.source_path for row in used_by})}


@router.get("/repositories/{repo_id}/file-review")
def file_review(repo_id: str, branch: str, path: str,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    _, project = file_scope(db, repo_id, branch, path, user)
    return file_review_data(db, repo_id, branch, path, user, project.owner_id)


@router.post("/repositories/{repo_id}/file-review/notes", status_code=201)
def add_file_note(repo_id: str, body: FileReviewNoteIn,
                  db: Session = Depends(get_db), user: User = Depends(current_user),
                  settings: Settings = Depends(get_settings)):
    repo, project = file_scope(db, repo_id, body.branch, body.path, user)
    require_permission(db, project, user, Permission.WRITE_TCC, body.branch, repo_id)
    if len(body.body.strip()) < 2:
        raise HTTPException(422, "Thought must contain at least two characters")
    client_for_repository(db, repo, project, user, settings).file(
        repo.github_owner, repo.github_name, body.branch, body.path)
    note = FileReviewNote(repository_id=repo_id, branch=body.branch, path=body.path,
                          author_id=user.id, body=body.body.strip())
    db.add(note)
    log(db, project.id, user.id, "file_review.note.create", body.path, True, repository_id=repo_id)
    db.commit()
    return {"id": note.id}


@router.put("/repositories/{repo_id}/file-review/notes/{note_id}")
def edit_file_note(repo_id: str, note_id: str, body: FileReviewNoteUpdateIn,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    note = db.get(FileReviewNote, note_id)
    if note is None or note.repository_id != repo_id:
        raise HTTPException(404, "Review note not found")
    _, project = file_scope(db, repo_id, note.branch, note.path, user)
    require_permission(db, project, user, Permission.WRITE_TCC, note.branch, repo_id)
    if note.author_id != user.id and project.owner_id != user.id:
        raise HTTPException(403, "Only the author or project owner can edit this thought")
    if len(body.body.strip()) < 2:
        raise HTTPException(422, "Thought must contain at least two characters")
    note.body = body.body.strip()
    from ..models import now
    note.updated_at = now()
    log(db, project.id, user.id, "file_review.note.edit", note.path, True, repository_id=repo_id)
    db.commit()
    return {"id": note.id, "updated_at": note.updated_at.isoformat()}


def focused_code(content: str, question: str, maximum: int = 32) -> tuple[str, int]:
    lines = content.splitlines()
    if not lines:
        return "", 1
    terms = {word.lower() for word in re.findall(r"[A-Za-z_][A-Za-z_0-9]{2,}", question)}
    terms -= {"what", "where", "this", "that", "with", "from", "does", "file", "code", "about", "explain"}
    scores = [sum(term in line.lower() for term in terms) for line in lines]
    anchor = max(range(len(lines)), key=lambda i: scores[i]) if terms else 0
    start = max(0, anchor - 5)
    if start + maximum > len(lines):
        start = max(0, len(lines) - maximum)
    return "\n".join(lines[start:start + maximum]), start + 1


def read_file_answer(db: Session, settings: Settings, user: User, repo, project, branch: str, path: str,
                     message: str) -> dict:
    """Answer a question about one file read live from GitHub (the file is outside the last indexed snapshot).

    Used by `answer_question`; it checks that the person may read the file before anything is fetched.
    """
    repo_id = repo.id
    require_file_read(db, project, user, repo_id, branch, path)
    github = client_for_repository(db, repo, project, user, settings)
    source = github.file(repo.github_owner, repo.github_name, branch, path)
    review = file_review_data(db, repo_id, branch, path, user, project.owner_id)
    code, start_line = focused_code(source["content"], message)
    indexed = db.execute(select(FileChunk.id).where(FileChunk.repository_id == repo_id,
        FileChunk.branch == branch, FileChunk.path == path).limit(1)).first() is not None
    snippets = [{"path": path, "code": code, "start_line": start_line, "kind": "current file"}]
    terms = {word.lower() for word in re.findall(r"[A-Za-z_][A-Za-z_0-9]{2,}", message)}
    neighbors = review["imports"] + review["used_by"]
    if neighbors:
        ranked = rank_linked_files(db, settings, repo_id, branch, neighbors, message)
        included = {path}
        for chunk in ranked:
            if len(snippets) >= 3 or chunk.path in included:
                continue
            snippets.append({"path": chunk.path, "code": chunk.body.split("\n", 1)[-1][:1800],
                             "start_line": None, "kind": "linked file at last sync"})
            included.add(chunk.path)
        for neighbor in neighbors:
            if len(snippets) >= 3:
                break
            if neighbor in included or any(part in neighbor.lower() for part in (".env", "secret", "credential", "private_key")):
                continue
            try:
                linked = github.file(repo.github_owner, repo.github_name, branch, neighbor)
            except HTTPException:
                continue
            if not terms.intersection(re.findall(r"[A-Za-z_][A-Za-z_0-9]{2,}", linked["content"].lower())):
                continue
            linked_code, linked_line = focused_code(linked["content"], message, maximum=20)
            snippets.append({"path": neighbor, "code": linked_code, "start_line": linked_line,
                             "kind": "linked file, current branch"})
            included.add(neighbor)
    latest = review["changes"][0] if review["changes"] else None
    summary = f"{path} on {branch}. "
    if latest:
        summary += f"Latest indexed change: {latest['message']} by {latest['author']}. "
    if review["imports"]:
        summary += f"It imports {', '.join(review['imports'][:4])}. "
    if review["used_by"]:
        summary += f"Used by {', '.join(review['used_by'][:4])}. "
    if not indexed:
        summary += "This file is outside the last indexed snapshot; related context may be incomplete."
    explanation, llm_status = explain(db, settings, user, message,
        {"branch": branch, "snippets": snippets, "thoughts": review["thoughts"]}, project_id=project.id)
    log(db, project.id, user.id, "memory.file_chat", path, True, repository_id=repo_id)
    db.commit()
    return {"summary": explanation or summary.strip(), "llm_status": llm_status,
            "snippets": snippets, "thoughts": review["thoughts"],
            "changes": review["changes"], "imports": review["imports"],
            "used_by": review["used_by"], "indexed": indexed}


def _clean_tcc_path(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().strip("/")
    if not cleaned:
        return None
    if not valid_path(cleaned):
        raise HTTPException(422, "Invalid file path")
    return cleaned


@router.get("/repositories/{repo_id}/cctb/status")
def cctb_push_status(
    repo_id: str,
    branch: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    repo, project = repository_for(db, repo_id, user)
    target_branch = branch or repo.default_branch
    if not valid_branch(target_branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, target_branch, repo_id)
    policy = get_effective_policy(db, project.id, repo_id)
    return compute_push_status(db, repository_id=repo_id, branch=target_branch, user_id=user.id, policy=policy)


@router.post("/repositories/{repo_id}/pushes", status_code=201)
def report_push_event(
    repo_id: str,
    body: PushReportIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(body.branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.WRITE_TCC, body.branch, repo_id)
    files_data = [f.model_dump() for f in body.files_changed]
    commits_data = [c.model_dump() for c in body.commits]
    ensure_commits_from_push(
        db,
        repo_id,
        body.branch,
        head_sha=body.head_sha,
        base_sha=body.base_sha,
        commits=commits_data,
        files_changed=files_data,
        author_fallback=user.name,
    )
    event = record_push_event(
        db,
        repository_id=repo_id,
        branch=body.branch,
        user_id=user.id,
        head_sha=body.head_sha,
        base_sha=body.base_sha,
        commit_shas=body.commit_shas,
        files_changed=files_data,
        source=body.source,
    )
    policy = get_effective_policy(db, project.id, repo_id)
    status = compute_push_status(db, repository_id=repo_id, branch=body.branch, user_id=user.id, policy=policy)
    log(db, project.id, user.id, "memory.push", event.head_sha, True, repository_id=repo_id,
        detail=f"dev={status['dev_pushes']}/{status['dev_push_threshold']} repo={status['repo_pushes']}/{status['repo_push_threshold']}")
    db.commit()
    return {"push_id": event.id, **status}


@router.post("/repositories/{repo_id}/tcc", status_code=201)
@router.post("/repositories/{repo_id}/cctb", status_code=201)
def submit_tcc(repo_id: str, body: TCCIn,
               db: Session = Depends(get_db), user: User = Depends(current_user),
               settings: Settings = Depends(get_settings)):
    _, project = repository_for(db, repo_id, user)
    if not valid_branch(body.branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.WRITE_TCC, body.branch, repo_id)
    policy = get_effective_policy(db, project.id, repo_id)
    if body.source == "web" and not policy["allow_web_create"]:
        raise HTTPException(403, "New CCTB records must be created via the DevHive Desktop Widget; use Edit CCTB on the web Timeline to refine existing entries.")
    file_path = _clean_tcc_path(body.file_path)
    commit = db.execute(select(CommitRecord).where(CommitRecord.repository_id == repo_id,
        CommitRecord.branch == body.branch, CommitRecord.sha == body.sha.lower())).scalar_one_or_none()
    if commit is None:
        if body.source == "desktop_widget" and body.files_changed:
            ensure_commits_from_push(
                db, repo_id, body.branch, head_sha=body.sha, base_sha=None,
                commits=[], files_changed=[f.model_dump() for f in body.files_changed], author_fallback=user.name,
            )
            commit = db.execute(select(CommitRecord).where(CommitRecord.repository_id == repo_id,
                CommitRecord.branch == body.branch, CommitRecord.sha == body.sha.lower())).scalar_one()
        else:
            raise HTTPException(404, "Import this commit first")
    if db.execute(select(TCCRecord.id).where(TCCRecord.commit_id == commit.id)).first():
        raise HTTPException(409, "TCC already recorded for this commit")

    files_changed = normalize_changed_files([f.model_dump() for f in body.files_changed])
    if body.source == "desktop_widget":
        if not files_changed:
            raise HTTPException(422, "Code & file changes are mandatory for CCTB capture.")
        if len(body.thought.strip()) < 10:
            raise HTTPException(422, "Thoughts (why this code was written) is mandatory (minimum 10 characters).")
    elif not files_changed and commit.files_json:
        try:
            commit_files = json.loads(commit.files_json)
            files_changed = normalize_changed_files(commit_files if isinstance(commit_files, list) else [])
        except ValueError:
            files_changed = []

    if not file_path and files_changed:
        file_path = files_changed[0]["path"]
    status = compute_push_status(db, repository_id=repo_id, branch=body.branch, user_id=user.id, policy=policy)
    business_before = body.business_before.strip() or (
        policy["default_business_before"] if body.source == "desktop_widget" else ""
    )
    business_after = body.business_after.strip() or (
        policy["default_business_after"] if body.source == "desktop_widget" else ""
    )
    covered_shas = [s.lower() for s in (body.covered_shas or status["pending_shas"] or [commit.sha])]

    record = TCCRecord(
        commit_id=commit.id, user_id=user.id, thought=body.thought.strip(),
        change_summary=body.change_summary, comment=body.comment,
        code=body.code.strip() or None, file_path=file_path,
        business_before=business_before or None,
        business_after=business_after or None,
        files_changed_json=json.dumps(files_changed),
        covered_shas_json=json.dumps(covered_shas),
        commit_range=body.commit_range,
        source=body.source or "api",
        dev_push_count=status["dev_pushes"],
        repo_push_count=status["repo_pushes"],
    )
    db.add(record)
    db.flush()
    rev = record_cctb_revision(db, record, editor_user_id=user.id, source=record.source or "api")
    text = format_cctb_chunk(
        record.thought, record.change_summary, record.comment,
        code=record.code or "", business_before=record.business_before or "",
        business_after=record.business_after or "", file_path=file_path, files_changed=files_changed,
    )
    upsert_tcc_chunk(db, settings, repo_id=repo_id, branch=body.branch, commit_id=commit.id, text=text)
    log(db, project.id, user.id, "memory.tcc", commit.sha, True, repository_id=repo_id,
        detail=f"source={record.source} files={len(files_changed)}")
    db.commit()
    return {"id": record.id, "sha": commit.sha, "branch": body.branch, "revision": rev.version, "files_changed": files_changed}


@router.put("/repositories/{repo_id}/tcc/{record_id}")
@router.put("/repositories/{repo_id}/cctb/{record_id}")
def update_tcc(repo_id: str, record_id: str, body: TCCUpdateIn,
               db: Session = Depends(get_db), user: User = Depends(current_user),
               settings: Settings = Depends(get_settings)):
    _, project = repository_for(db, repo_id, user)
    row = db.execute(
        select(TCCRecord, CommitRecord)
        .join(CommitRecord, TCCRecord.commit_id == CommitRecord.id)
        .where(TCCRecord.id == record_id, CommitRecord.repository_id == repo_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "CCTB record not found")
    record, commit = row
    require_permission(db, project, user, Permission.WRITE_TCC, commit.branch, repo_id)
    if record.user_id != user.id and project.owner_id != user.id:
        raise HTTPException(403, "Only the author or workspace owner can edit this CCTB entry")
    if len(body.thought.strip()) < 2:
        raise HTTPException(422, "Thought cannot be empty")
    file_path = _clean_tcc_path(body.file_path)
    record.thought = body.thought.strip()
    record.change_summary = body.change_summary
    record.comment = body.comment
    record.code = body.code.strip() or None
    if file_path:
        record.file_path = file_path
    record.business_before = body.business_before.strip() or None
    record.business_after = body.business_after.strip() or None
    record.updated_at = now()
    rev = record_cctb_revision(db, record, editor_user_id=user.id, source=body.source or "web_edit")
    try:
        files_changed = json.loads(record.files_changed_json or "[]")
    except ValueError:
        files_changed = []
    text = format_cctb_chunk(
        record.thought, record.change_summary, record.comment,
        code=record.code or "", business_before=record.business_before or "",
        business_after=record.business_after or "", file_path=record.file_path, files_changed=files_changed,
    )
    upsert_tcc_chunk(db, settings, repo_id=repo_id, branch=commit.branch, commit_id=commit.id, text=text)
    log(db, project.id, user.id, "memory.tcc.update", commit.sha, True, repository_id=repo_id,
        detail=f"rev={rev.version} source={body.source}")
    db.commit()
    return serialize_cctb(record, user.name, can_edit=True, revision_count=rev.version)


@router.get("/repositories/{repo_id}/cctb/{record_id}/revisions")
def get_cctb_revisions(
    repo_id: str,
    record_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    _, project = repository_for(db, repo_id, user)
    row = db.execute(
        select(TCCRecord, CommitRecord)
        .join(CommitRecord, TCCRecord.commit_id == CommitRecord.id)
        .where(TCCRecord.id == record_id, CommitRecord.repository_id == repo_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "CCTB record not found")
    record, commit = row
    require_permission(db, project, user, Permission.VIEW_MEMORY, commit.branch, repo_id)
    revisions = list_cctb_revisions(db, record.id)
    if not revisions:
        author = db.get(User, record.user_id)
        revisions = [{
            "id": record.id,
            "version": 1,
            "source": record.source or "api",
            "edited_by": author.name if author else "Former member",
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
    return {"record_id": record.id, "sha": commit.sha, "branch": commit.branch, "revisions": revisions}


@router.get("/repositories/{repo_id}/guide")
def repository_guide(repo_id: str, branch: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """A short overview of the branch, the files to read first and what each folder is for.

    Built at every sync from the code itself; a model rewrites it in plain language when a key is available
    (`source` says which). Empty until the branch is synced.
    """
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo_id)
    guide = db.get(RepoGuide, (repo_id, branch))
    if guide is None:
        return {"branch": branch, "available": False, "overview": "", "reading_order": [], "folders": [], "source": None,
                "coverage": coverage_for(db, repo_id, branch)}
    importance = dict(db.execute(select(FileMeta.path, FileMeta.importance).where(
        FileMeta.repository_id == repo_id, FileMeta.branch == branch)).all())
    base = repo.html_url.rstrip("/")
    reading = [{**item, "importance": importance.get(item["path"]), "github_url": f"{base}/blob/{guide.head_sha}/{item['path']}"}
               for item in json.loads(guide.reading_json)]
    folders = db.execute(select(FolderSummary).where(FolderSummary.repository_id == repo_id,
                                                     FolderSummary.branch == branch).order_by(FolderSummary.folder)).scalars().all()
    return {"branch": branch, "available": True, "overview": guide.overview, "reading_order": reading,
            "folders": [{"folder": row.folder, "summary": row.summary, "source": row.source} for row in folders],
            "source": guide.source, "head_sha": guide.head_sha, "updated_at": guide.updated_at.isoformat(),
            "coverage": coverage_for(db, repo_id, branch)}


HISTORY_QUESTION = re.compile(
    r"\b(who|when|why|decision|commit|commits|thought|contributor|contributors|contribution|"
    r"contributions|author|authors|history|changed|change|added|wrote|written|worked)\b", re.I)


def prepare_chat(db: Session, project, user: User, repo, body: ChatIn) -> tuple[str, list[str]]:
    """Validate the branch, permissions and scope of a question; returns (branch, normalized scope)."""
    branch = body.branch or repo.default_branch
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo.id)
    require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo.id)
    if body.path and not body.branch:
        raise HTTPException(422, "Choose a branch for file questions")
    try:
        scope = normalize_scope(body.scope or ([body.path] if body.path else []))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return branch, scope


def scoped_history(history: tuple[list, dict, dict], scope: list[str]) -> tuple[list, dict, dict]:
    """The imported commits that touched files inside the scope (all of them when nothing is selected)."""
    if not scope:
        return history
    kept = [(commit, files) for commit, files in history[0]
            if any(covers(str(item.get("name", "")), scope) for item in files if isinstance(item, dict))]
    return kept, history[1], history[2]


def index_problem(db: Session, settings: Settings, repo_id: str, branch: str, scope: list[str]) -> tuple[str, str]:
    """Why a question found nothing to search, as (message, reason): not synced, out of date, or empty scope."""
    state = db.get(BranchEmbeddingState, (repo_id, branch))
    if state is None and answer_cache.head_sha(db, repo_id, branch) is None:
        return f"`{branch}` has not been synced yet, so there is nothing to search. Sync it, then ask again.", "not_synced"
    if state is not None and state.profile != embedding_profile(settings):
        return (f"The search index for `{branch}` was built with an older version and has to be rebuilt. "
                "Sync the branch again, then ask again."), "outdated"
    if scope:
        return (f"Nothing is indexed in the selected scope on `{branch}`. Choose different folders, "
                "or sync the branch if files were added recently."), "empty_scope"
    return f"Nothing is indexed on `{branch}` yet. Sync it, then ask again.", "empty"


def query_hint(db: Session, settings: Settings, user: User, project, question: str) -> str:
    """Identifiers and terms the answering code probably contains (fast model). Empty when unavailable or capped."""
    if usage_meter.over_cap(db, settings, project.id):
        return ""
    plan = Plan(db, settings, user, remote=workspace_policy(db, project.id)[0])  # the answers switch covers the hint
    if not plan.configured():
        return ""
    hint = rewrite(plan, question)
    usage_meter.record(db, project.id, plan.usage)
    return hint


def conclude(db: Session, user: User, project, repo_id: str, branch: str, body: ChatIn, result: dict, *, intent: str,
             routed: str, scope: list[str], scope_files: int, profile: dict | None, coverage: dict, started: float,
             cached: bool = False, cache_store=None, intent_model: dict | None = None,
             expansion: list[str] | None = None, hint_used: bool = False, rerank_attempted: bool = False) -> dict:
    """Give an answer its coverage and trace, save the question (and the cache entry) for its author and log one line.

    The saving is best effort: if the database is too busy the answer still goes out, with `question_id` null.
    """
    duration = int((time.monotonic() - started) * 1000)
    stats = result.get("retrieval") or {}
    trace = build_trace(result, intent=intent, routed=routed, depth=body.depth, scope=scope, scope_files=scope_files,
                        stats=stats, profile=profile, coverage=coverage, cached=cached, duration_ms=duration,
                        intent_model=intent_model, expansion=expansion, hint_used=hint_used,
                        rerank_attempted=rerank_attempted)
    result["coverage"], result["trace"] = coverage, trace
    saved = {}

    def write():
        if cache_store:
            cache_store()
        saved["id"] = record_question(db, user=user, project_id=project.id, repo_id=repo_id, branch=branch, body=body,
                                      intent=intent, routed=routed, result=result, trace=trace, duration_ms=duration)

    done = save_side_records(db, write, "question log, cache and usage")
    result["question_id"] = saved["id"] if done else None
    logging.getLogger("devhive.ask").info("question %s", json.dumps({
        "id": result["question_id"], "repo": repo_id, "branch": branch, "depth": body.depth, "intent": intent,
        "routed": routed, "windows": trace["windows"], "candidates": trace["candidates"],
        "provider": trace["provider"], "status": trace["llm_status"], "tokens": trace["tokens"], "cached": cached,
        "ms": duration, "chars": len(body.message)}))
    return result


def answer_question(db: Session, settings: Settings, user: User, repo, project, body: ChatIn) -> dict:
    """Retrieve folder-diverse code windows inside the scope, add history, then explain at the chosen depth."""
    started = time.monotonic()
    repo_id = repo.id
    branch, scope = prepare_chat(db, project, user, repo, body)
    coverage = coverage_for(db, repo_id, branch)
    # Same question, branch commit, scope, depth and rights: reuse the finished answer and spend nothing.
    sha = answer_cache.head_sha(db, repo_id, branch)
    context = [path for path in body.context if valid_path(path)]
    understood = understand(body.message, context)
    cache_key = None
    if sha and not body.history:
        asked = body.message + (" | " + ",".join(context) if understood.followup else "")
        cache_key = answer_cache.make_key(repo_id, branch, f"{sha}:{embedding_profile(settings)}", scope, body.depth,
                                          asked, effective_bits(db, project, user, branch),
                                          answer_cache.retrieval_setting(settings), style=body.style)
        cached = answer_cache.lookup(db, cache_key)
        if cached:
            cached["cached"] = True
            cached["retrieval"] = {**cached.get("retrieval", {}), "llm_calls": 0, "cached": True, "coverage": coverage}
            earlier = cached.get("trace") or {}  # the first asker's counts; the saved copy carries no question id
            return conclude(db, user, project, repo_id, branch, body, cached, intent=understood.intent, routed="cache",
                            scope=scope, scope_files=earlier.get("scope_files", 0), profile=None, coverage=coverage,
                            started=started, cached=True)
    # The evidence is sized to the provider that will answer first (Gemini's budget is far larger than Groq's).
    profile = resolve_profile(body.depth, Plan(db, settings, user).budget_tpm(DEPTH_TASK[body.depth]))
    # A question with nothing specific in it ("tell me about this") describes what the scope holds.
    broad = is_broad(body.message, scope, body.depth) or understood.vague
    search_text = understood.search_text
    expansion: list[str] = []
    if settings.query_expansion == "symbols" and not understood.vague:
        # Identifiers from this branch's own symbols and file names (no model); the question itself is kept as asked.
        expansion = expand(db, repo_id, branch, body.message)
        if expansion:
            search_text = f"{search_text} {' '.join(expansion)}"
    hint_used = False
    if body.depth in {"high", "very_high"} and not understood.vague:
        hint = query_hint(db, settings, user, project, body.message)
        search_text, hint_used = f"{search_text} {hint}".strip(), bool(hint)
    # The search runs the cross-encoder from Medium up when one is configured (it may still fail to load).
    rerank_attempted = bool(settings.rerank_model) and body.depth != "low"
    query_vec = embed(search_text, settings)
    retrieved = retrieve_evidence(db, settings, repo_id, branch, search_text, profile, scope, query_vec, broad)
    if not broad and not retrieved["windows"] and retrieved["stats"]["candidates"] and understood.intent != "history":
        # Nothing in the scope matched the words (a typo, or "it"): describe what the scope holds instead of nothing.
        broad = True
        retrieved = retrieve_evidence(db, settings, repo_id, branch, search_text, profile, scope, query_vec, broad)
    windows, stats = retrieved["windows"], retrieved["stats"]
    if body.path and not body.scope and not windows:
        # A file outside the last snapshot: read it live, as the explorer's file questions do.
        focused = read_file_answer(db, settings, user, repo, project, branch, body.path, body.message)
        live = {"answer": focused["summary"], "citations": [], "snippets": focused["snippets"],
                "tool_used": "inspect_file", "thoughts": focused["thoughts"], "imports": focused["imports"],
                "used_by": focused["used_by"], "llm_status": focused["llm_status"], "files": [],
                "branch": branch, "depth": body.depth, "scope": scope, "retrieval": {**stats, "coverage": coverage}}
        return conclude(db, user, project, repo_id, branch, body, live, intent=understood.intent,
                        routed="ai" if live["llm_status"] == "ok" else "none", scope=scope, scope_files=0,
                        profile=profile, coverage=coverage, started=started, expansion=expansion,
                        hint_used=hint_used, rerank_attempted=rerank_attempted)
    paths = {chunk.path for chunk in retrieved["pool"]}
    if not stats["candidates"]:
        message, reason = index_problem(db, settings, repo_id, branch, scope)
        empty = {"answer": message, "action": "sync" if reason != "empty_scope" else None, "index_state": reason,
                 "citations": [], "files": [], "snippets": [], "thoughts": [], "branch": branch,
                 "tool_used": "memory_search", "llm_status": "no_safe_evidence",
                 "depth": body.depth, "scope": scope, "retrieval": {**stats, "coverage": coverage}, "outline": None}
        return conclude(db, user, project, repo_id, branch, body, empty, intent=understood.intent, routed="none",
                        scope=scope, scope_files=0, profile=profile, coverage=coverage, started=started,
                        expansion=expansion, hint_used=hint_used, rerank_attempted=rerank_attempted)
    single = len(scope) == 1 and paths == {scope[0]}
    history = branch_history(db, repo_id, branch)
    repo_url = repo.html_url.rstrip("/")
    if single:  # one file: also show the best-matching files it includes or is used by
        neighbors = file_review_data(db, repo_id, branch, scope[0], user, project.owner_id,
                                     history=history, repo_url=repo_url)
        windows = windows + linked_windows(db, settings, repo_id, branch,
                                           neighbors["imports"] + neighbors["used_by"], body.message,
                                           profile["window_lines"])
    files = []
    for window in windows:
        review = file_review_data(db, repo_id, branch, window["path"], user, project.owner_id,
                                  history=history, repo_url=repo_url)
        start, end = window["start_line"], window["end_line"]
        files.append({"path": window["path"], "symbol": window["symbol"], "symbols": window["symbols"],
            "start_line": start, "end_line": end, "code": window["code"], "sha": window["head_sha"],
            "kind": "indexed file",
            "github_url": f"{repo_url}/blob/{window['head_sha']}/{window['path']}"
                          + (f"#L{start}-L{end}" if start and end else ""),
            "history": review["changes"][:6], "contributors": review["contributors"],
            "thoughts": review["thoughts"][:4], "imports": review["imports"][:8],
            "used_by": review["used_by"][:8], "score": window["score"], "group": window["group"],
            "sections": window["sections"], "seeds": window["seeds"], "duplicates": window["duplicates"],
            "signature": window.get("signature"),
            "focus_start": window["focus_start"], "focus_end": window["focus_end"],
            # The code actually sent to the model (budgeted per folder by depth); `code` is the whole window.
            "excerpt": window.get("excerpt"), "extras": window.get("extras", True)})
    # Commits and recorded thoughts are searched alongside the code, inside the same scope.
    result = search(db, settings, repo_id, project, user, search_text, limit=profile["commits"] + 4,
                    branch=branch, query_vec=query_vec, scope=scope)
    # History is opt-in: only who/when/why questions and Very high get commits in the evidence.
    wants_history = (understood.intent == "history" or body.depth == "very_high"
                     or bool(HISTORY_QUESTION.search(body.message)))
    if files and not wants_history:
        result["citations"] = [row for row in result["citations"] if row.get("kind") == "file"]
    result["files"] = files
    result["snippets"] = [{"path": f["path"], "code": f["code"], "start_line": f["start_line"],
                           "end_line": f["end_line"], "kind": "indexed file", "sha": f["sha"]} for f in files[:3]]
    result["thoughts"] = [t for f in files for t in f["thoughts"]][:6]
    if wants_history or not files:
        result["team"] = team_summary(scoped_history(history, scope))
    result["branch"] = branch
    result["tool_used"] = ("inspect_file" if single else "code_lookup") if files else "memory_search"
    result["outline"] = retrieved["outline"]
    result["depth"], result["scope"], result["style"] = body.depth, scope, body.style
    if body.history:
        result["history"] = [{"question": turn.question, "answer": turn.answer} for turn in body.history]
    result["coverage"] = coverage  # the model prompt reads it, so it is set before explain
    result["broad"] = broad  # an overview: the answer must cover every folder in scope
    result["focused"] = not broad  # a pointed question: answer about the target, not a tour of folders
    result["answer"] = extractive_answer(branch, files, result.get("team"), result["answer"], retrieved["outline"],
                                         focused=not broad)
    routed, explanation = "ai", None
    verdict = intent_model.judge(settings, body.message, understood.intent, body.depth)
    skip = bool(files) and not understood.vague and skips_ai(understood.intent, body.depth) and body.style != "general"
    if skip and verdict and verdict["mode"] == "on":
        # Veto only: the head can keep a question away from the no-AI answer, never send one there.
        skip = verdict["agrees"] and verdict["confidence"] >= settings.intent_threshold
    if skip:
        # Nothing to reason about: quote the code, or list the commits. No AI call, no rate limit.
        direct = (show_answer(branch, files) if understood.intent == "show"
                  else history_answer(branch, files, result.get("team")))
        if direct:
            result["answer"], result["llm_status"], routed = direct, "not_needed", understood.intent
    if routed == "ai":
        explanation, result["llm_status"] = explain(db, settings, user, body.message, result, profile,
                                                     project_id=project.id)
        if explanation:
            result["answer"] = explanation
    if routed != "ai" or not explanation:
        # Built without a model: the answer cannot know the index is partial, so it says so. A model answer was told.
        note = coverage_note(coverage, branch)
        if note:
            result["answer"] += "\n\n" + note
    result["retrieval"] = {**stats, "evidence_chars": profile["evidence_chars"],
                           "llm_calls": result.pop("llm_calls", 0),
                           "intent": understood.intent, "routed": routed, "focused": not broad, "coverage": coverage}
    store = None
    if cache_key and explanation and result["llm_status"] == "ok":
        def store():
            answer_cache.store(db, cache_key, repo_id, branch, sha, {k: v for k, v in result.items() if k != "question_id"})
    return conclude(db, user, project, repo_id, branch, body, result, intent=understood.intent, routed=routed,
                    scope=scope, scope_files=len(paths), profile=profile, coverage=coverage, started=started,
                    cache_store=store, intent_model=verdict, expansion=expansion, hint_used=hint_used,
                    rerank_attempted=rerank_attempted)


@router.post("/repositories/{repo_id}/chat")
def chat_memory(repo_id: str, body: ChatIn,
                db: Session = Depends(get_db), user: User = Depends(current_user),
                settings: Settings = Depends(get_settings)):
    repo, project = repository_for(db, repo_id, user)
    if body.depth == "very_high":
        raise HTTPException(422, "Deepest questions run as explain runs: use POST /repositories/{id}/explain-runs "
                                 "with the question, and poll the run.")
    return answer_question(db, settings, user, repo, project, body)


def extractive_answer(branch: str, files: list[dict], team: list[dict] | None, fallback: str,
                      outline: dict | None = None, focused: bool = False) -> str:
    """Readable Markdown summary built only from indexed data, used when no model answers.

    A focused (pointed) question lists only the folders that have matching code: no coverage count and no
    "summary only" rows for the folders it never asked about.
    """
    if not files and not team:
        return fallback
    lines = []
    if files:
        lead = files[0]
        place = f"`{lead['path']}`" + (f" · `{lead['symbol']}`" if lead.get("symbol") else "")
        if lead.get("start_line"):
            place += f" · lines {lead['start_line']}-{lead['end_line']}"
        lines.append(f"**Closest match on `{branch}`:** {place}")
        folders: dict[str, list[dict]] = {}
        for item in files:
            folders.setdefault(item.get("group") or "(root)", []).append(item)
        digests = [] if focused else ((outline or {}).get("folders") or [])
        if len(files) > 1 or len(digests) > 1:
            total = max(len(digests), len(folders))
            if not focused:
                lines.append(f"**Coverage:** {total} of {total} folder{'' if total == 1 else 's'} · "
                             f"{len(folders)} with code excerpts · {len(files)} code location{'' if len(files) == 1 else 's'}")
            rows = [f"- `{name}`: " + ", ".join(
                        f"`{item['path'].rsplit('/', 1)[-1]}`" + (f" · `{item['symbol']}`" if item.get("symbol") else "")
                        + (f" (lines {item['start_line']}-{item['end_line']})" if item.get("start_line") else "")
                        for item in members[:3])
                    for name, members in folders.items()]
            # Folders without excerpts are still covered by their digest line.
            rows += [f"- `{row['path']}`: summary only · {row['files']} files"
                     + (f" · key: {', '.join(f'`{s}`' for s in row['symbols'][:3])}" if row.get("symbols") else "")
                     for row in digests if row["path"] not in folders]
            lines.append("**By folder:**\n" + "\n".join(rows[:40]))
        if lead["history"]:
            latest = lead["history"][0]
            lines.append(f"**Latest change:** {latest['message']} - {latest['author']}, "
                         f"{str(latest['committed_at'] or '')[:10]} (`{latest['sha'][:7]}`)")
        if lead["contributors"]:
            lines.append("**Contributors to this file:** " + ", ".join(
                f"{c['person']} ({c['commits']})" for c in lead["contributors"][:5]))
        if lead["imports"] or lead["used_by"]:
            lines.append("**Related files:** " + ", ".join(f"`{p}`" for p in (lead["imports"] + lead["used_by"])[:6]))
    if team:
        lines.append("**Team on this branch:** " + "; ".join(
            f"{p['person']} - {p['commits']} commits ({str(p['first_at'] or '')[:10]} to {str(p['last_at'] or '')[:10]})"
            for p in team[:5]))
    return "\n\n".join(lines)
