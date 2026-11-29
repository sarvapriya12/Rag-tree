"""Shared CCTB push-cadence policy, push tracking, and immutable revision audit helpers."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from .models import CCTBPolicy, CCTBRevision, CommitRecord, PushEvent, TCCRecord, User, now, uid

DEFAULT_POLICY = {
    "dev_push_threshold": 3,
    "repo_push_threshold": 5,
    "enforcement_mode": "soft_gate",
    "allow_web_create": False,
    "default_thought": "",
    "default_code": "",
    "default_business_before": "Baseline behavior prior to the recent push cadence.",
    "default_business_after": "Preserves reliability and developer maintainability after push.",
}


def policy_to_dict(policy: CCTBPolicy | None, project_id: str, repository_id: str | None = None) -> dict:
    """Serialize a CCTBPolicy row (or project defaults when unconfigured) into an API dict."""
    if policy is None:
        return {
            "project_id": project_id,
            "repository_id": repository_id,
            **DEFAULT_POLICY,
            "updated_at": None,
        }
    return {
        "project_id": policy.project_id,
        "repository_id": policy.repository_id,
        "dev_push_threshold": policy.dev_push_threshold,
        "repo_push_threshold": policy.repo_push_threshold,
        "enforcement_mode": policy.enforcement_mode,
        "allow_web_create": bool(policy.allow_web_create),
        "default_thought": policy.default_thought or "",
        "default_code": policy.default_code or "",
        "default_business_before": policy.default_business_before or "",
        "default_business_after": policy.default_business_after or "",
        "updated_at": policy.updated_at.isoformat() if policy.updated_at else None,
    }


def get_effective_policy(db: Session, project_id: str, repository_id: str | None = None) -> dict:
    """Resolve repository override first, then workspace policy, then platform defaults."""
    row = None
    if repository_id:
        row = db.execute(
            select(CCTBPolicy).where(
                CCTBPolicy.project_id == project_id,
                CCTBPolicy.repository_id == repository_id,
            )
        ).scalar_one_or_none()
    if row is None:
        row = db.execute(
            select(CCTBPolicy).where(
                CCTBPolicy.project_id == project_id,
                CCTBPolicy.repository_id.is_(None),
            )
        ).scalar_one_or_none()
    return policy_to_dict(row, project_id, repository_id)


def upsert_policy(db: Session, project_id: str, data: dict, repository_id: str | None = None) -> dict:
    """Create or update workspace/repository CCTB push cadence policy."""
    filter_repo = (
        CCTBPolicy.repository_id == repository_id if repository_id else CCTBPolicy.repository_id.is_(None)
    )
    row = db.execute(
        select(CCTBPolicy).where(CCTBPolicy.project_id == project_id, filter_repo)
    ).scalar_one_or_none()
    if row is None:
        row = CCTBPolicy(id=uid(), project_id=project_id, repository_id=repository_id)
        db.add(row)
    row.dev_push_threshold = int(data["dev_push_threshold"])
    row.repo_push_threshold = int(data["repo_push_threshold"])
    row.enforcement_mode = str(data["enforcement_mode"])
    row.allow_web_create = bool(data.get("allow_web_create", False))
    row.default_thought = str(data.get("default_thought", ""))
    row.default_code = str(data.get("default_code", ""))
    row.default_business_before = str(data.get("default_business_before", ""))
    row.default_business_after = str(data.get("default_business_after", ""))
    row.updated_at = now()
    db.flush()
    return policy_to_dict(row, project_id, repository_id)


def normalize_changed_files(files: list[dict]) -> list[dict]:
    """Deduplicate changed Git file entries by normalized path, preserving latest status & line deltas."""
    merged: dict[str, dict] = {}
    for item in files:
        raw_path = str(item.get("path") or item.get("name") or "").strip().replace("\\", "/").lstrip("./")
        if not raw_path or ".." in raw_path.split("/"):
            continue
        prev = merged.get(raw_path)
        adds = max(0, int(item.get("additions", 0) or 0))
        dels = max(0, int(item.get("deletions", 0) or 0))
        if prev is None:
            merged[raw_path] = {
                "path": raw_path,
                "status": str(item.get("status") or "modified")[:32],
                "additions": adds,
                "deletions": dels,
            }
        else:
            prev["status"] = str(item.get("status") or prev["status"])[:32]
            prev["additions"] += adds
            prev["deletions"] += dels
    return list(merged.values())


def ensure_commits_from_push(
    db: Session,
    repository_id: str,
    branch: str,
    *,
    head_sha: str,
    base_sha: str | None,
    commits: list[dict],
    files_changed: list[dict],
    author_fallback: str,
) -> None:
    """Upsert local CommitRecord stubs pushed by the desktop widget so CCTB works without a prior web sync."""
    normalized_files = normalize_changed_files(files_changed)
    if not commits:
        commits = [{"sha": head_sha, "message": "Pushed via DevHive Desktop Widget", "author": author_fallback}]
    for item in commits:
        sha = str(item["sha"]).lower()
        existing = db.execute(
            select(CommitRecord).where(
                CommitRecord.repository_id == repository_id,
                CommitRecord.branch == branch,
                CommitRecord.sha == sha,
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        commit_files = normalize_changed_files(item.get("files") or normalized_files)
        feed_files = [
            {
                "name": f["path"],
                "status": f["status"],
                "additions": f["additions"],
                "deletions": f["deletions"],
            }
            for f in commit_files
        ]
        adds = sum(f["additions"] for f in commit_files)
        dels = sum(f["deletions"] for f in commit_files)
        db.add(
            CommitRecord(
                id=uid(),
                repository_id=repository_id,
                branch=branch,
                sha=sha,
                parent_sha=base_sha.lower() if base_sha else None,
                author=str(item.get("author") or author_fallback)[:200],
                committed_at=item.get("committed_at") or datetime.now(timezone.utc).isoformat(),
                message=str(item.get("message") or "Pushed via DevHive Desktop Widget"),
                files_json=json.dumps(feed_files),
                diff_summary=f"{len(feed_files)} files (+{adds}/-{dels})",
            )
        )
    db.flush()


def record_push_event(
    db: Session,
    *,
    repository_id: str,
    branch: str,
    user_id: str,
    head_sha: str,
    base_sha: str | None,
    commit_shas: list[str],
    files_changed: list[dict],
    source: str = "desktop_widget",
) -> PushEvent:
    """Persist a push event from the desktop widget or GitHub sync/webhook."""
    shas = [s.lower() for s in (commit_shas or [head_sha])]
    normalized = normalize_changed_files(files_changed)
    event = PushEvent(
        id=uid(),
        repository_id=repository_id,
        branch=branch,
        user_id=user_id,
        head_sha=head_sha.lower(),
        base_sha=base_sha.lower() if base_sha else None,
        commit_shas_json=json.dumps(shas),
        files_changed_json=json.dumps(normalized),
        commit_count=len(shas),
        source=source,
    )
    db.add(event)
    db.flush()
    return event


def _latest_cctb_cutoff(
    db: Session,
    repository_id: str,
    branch: str,
    user_id: str | None = None,
    commit_ids: list[str] | None = None,
):
    if commit_ids is not None:
        if not commit_ids:
            return None
        query = select(func.max(TCCRecord.created_at)).where(TCCRecord.commit_id.in_(commit_ids))
    else:
        query = (
            select(func.max(TCCRecord.created_at))
            .join(CommitRecord, TCCRecord.commit_id == CommitRecord.id)
            .where(CommitRecord.repository_id == repository_id, CommitRecord.branch == branch)
        )
    if user_id is not None:
        query = query.where(TCCRecord.user_id == user_id)
    return db.execute(query).scalar_one_or_none()


def compute_push_status(
    db: Session,
    *,
    repository_id: str,
    branch: str,
    user_id: str,
    policy: dict,
    branch_commit_ids: list[str] | None = None,
) -> dict:
    """Compute per-developer and per-branch push counts since the last CCTB record plus pending Git diffs."""
    repo_cutoff = _latest_cctb_cutoff(db, repository_id, branch, commit_ids=branch_commit_ids)
    dev_cutoff = _latest_cctb_cutoff(db, repository_id, branch, user_id=user_id, commit_ids=branch_commit_ids)

    repo_q = select(PushEvent).where(PushEvent.repository_id == repository_id, PushEvent.branch == branch)
    if repo_cutoff is not None:
        repo_q = repo_q.where(PushEvent.created_at > repo_cutoff)
    repo_events = db.execute(repo_q.order_by(PushEvent.created_at.asc())).scalars().all()

    dev_q = select(PushEvent).where(
        PushEvent.repository_id == repository_id,
        PushEvent.branch == branch,
        PushEvent.user_id == user_id,
    )
    if dev_cutoff is not None:
        dev_q = dev_q.where(PushEvent.created_at > dev_cutoff)
    dev_events = db.execute(dev_q.order_by(PushEvent.created_at.asc())).scalars().all()

    pending_files_raw: list[dict] = []
    pending_shas: list[str] = []
    seen_shas: set[str] = set()
    # Collect changed files & SHAs across relevant pending events (developer events first, else repo events)
    relevant_events = dev_events or repo_events
    for ev in relevant_events:
        try:
            pending_files_raw.extend(json.loads(ev.files_changed_json or "[]"))
        except ValueError:
            pass
        try:
            shas = json.loads(ev.commit_shas_json or "[]")
        except ValueError:
            shas = [ev.head_sha]
        for s in shas:
            if s not in seen_shas:
                seen_shas.add(s)
                pending_shas.append(s)

    dev_pushes = len(dev_events)
    repo_pushes = len(repo_events)
    dev_thresh = int(policy["dev_push_threshold"])
    repo_thresh = int(policy["repo_push_threshold"])
    reasons: list[str] = []
    if dev_pushes >= dev_thresh:
        reasons.append(f"developer_pushes ({dev_pushes}/{dev_thresh})")
    if repo_pushes >= repo_thresh:
        reasons.append(f"repository_pushes ({repo_pushes}/{repo_thresh})")

    return {
        "repository_id": repository_id,
        "branch": branch,
        "dev_pushes": dev_pushes,
        "repo_pushes": repo_pushes,
        "dev_push_threshold": dev_thresh,
        "repo_push_threshold": repo_thresh,
        "enforcement_mode": policy["enforcement_mode"],
        "allow_web_create": policy["allow_web_create"],
        "cctb_required": bool(reasons),
        "trigger_reasons": reasons,
        "pending_shas": pending_shas,
        "pending_files": normalize_changed_files(pending_files_raw),
        "head_sha": relevant_events[-1].head_sha if relevant_events else None,
        "base_sha": relevant_events[0].base_sha if relevant_events else None,
        "defaults": {
            "thought": policy["default_thought"],
            "code": policy["default_code"],
            "business_before": policy["default_business_before"],
            "business_after": policy["default_business_after"],
        },
    }


def record_cctb_revision(
    db: Session,
    record: TCCRecord,
    *,
    editor_user_id: str,
    source: str,
) -> CCTBRevision:
    """Append an immutable version snapshot preserving what was originally written and every edit."""
    max_v = db.execute(
        select(func.max(CCTBRevision.version)).where(CCTBRevision.tcc_record_id == record.id)
    ).scalar_one_or_none()
    next_v = (max_v or 0) + 1
    rev = CCTBRevision(
        id=uid(),
        tcc_record_id=record.id,
        version=next_v,
        edited_by_user_id=editor_user_id,
        source=source,
        thought=record.thought,
        code=record.code or "",
        comment=record.comment or "",
        change_summary=record.change_summary or "",
        files_changed_json=record.files_changed_json or "[]",
        business_before=record.business_before or "",
        business_after=record.business_after or "",
        file_path=record.file_path,
    )
    db.add(rev)
    db.flush()
    return rev


def list_cctb_revisions(
    db: Session,
    record_id: str,
    *,
    names_lookup: dict[str, str] | None = None,
) -> list[dict]:
    """Return chronological immutable revision history for one CCTB entry."""
    rows = db.execute(
        select(CCTBRevision).where(CCTBRevision.tcc_record_id == record_id).order_by(CCTBRevision.version.asc())
    ).scalars().all()
    if names_lookup is None:
        user_ids = {r.edited_by_user_id for r in rows}
        names = (
            {u.id: u.name for u in db.execute(select(User).where(User.id.in_(user_ids))).scalars()}
            if user_ids
            else {}
        )
    else:
        names = names_lookup
    out = []
    for r in rows:
        try:
            files = json.loads(r.files_changed_json or "[]")
        except ValueError:
            files = []
        out.append({
            "id": r.id,
            "version": r.version,
            "source": r.source,
            "edited_by": names.get(r.edited_by_user_id, "Team member"),
            "edited_by_id": r.edited_by_user_id,
            "thought": r.thought,
            "code": r.code,
            "comment": r.comment,
            "change_summary": r.change_summary,
            "files_changed": files,
            "business_before": r.business_before,
            "business_after": r.business_after,
            "file_path": r.file_path,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })
    return out
