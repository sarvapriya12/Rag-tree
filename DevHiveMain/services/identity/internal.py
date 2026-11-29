"""Internal RPC endpoints exposed by identity-service to trusted downstream services."""
from __future__ import annotations

import json
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from devhive_shared.rpc import require_internal_service

router = APIRouter(prefix="/internal", tags=["Internal Identity"], dependencies=[Depends(require_internal_service)])


class AuthorizeIn(BaseModel):
    project_id: str | None = None
    repository_id: str | None = None
    branch: str | None = None
    permission: str | None = None


class AuditIn(BaseModel):
    project_id: str | None = None
    actor_id: str | None = None
    action: str
    target: str
    allowed: bool
    detail: str = ""
    repository_id: str | None = None


class BatchNamesIn(BaseModel):
    user_ids: list[str]


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


@router.post("/authorize")
def internal_authorize(
    body: AuthorizeIn,
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(_get_db),
):
    from app.models import GitHubProfile, MemberRepoAccess, Membership, Project
    from app.permissions import Permission, effective_bits, log, project_for, repo_limit, require_permission
    from app.security import authenticated_user

    user = authenticated_user(db, authorization)
    profile = db.get(GitHubProfile, user.id)
    result = {
        "user_id": user.id,
        "email": user.email,
        "name": user.name,
        "github_connected": bool(user.github_token_ciphertext),
        "github_token_ciphertext": user.github_token_ciphertext,
        "github_login": profile.login if profile else None,
        "project_id": None,
        "project_name": None,
        "owner_id": None,
        "is_owner": False,
        "effective_bits": 0,
        "repo_limited": False,
        "allowed_repo_ids": None,
    }
    if not body.project_id:
        return result

    project = project_for(db, body.project_id, user)
    limit = repo_limit(db, project, user)
    if body.repository_id and limit is not None and body.repository_id not in limit:
        log(db, project.id, user.id, "repository.access", body.repository_id, False, "repository outside member limit")
        db.commit()
        raise HTTPException(404, "Repository not found")

    if body.permission:
        try:
            perm = Permission[body.permission.upper()]
        except KeyError as exc:
            raise HTTPException(422, f"Unknown permission: {body.permission}") from exc
        require_permission(db, project, user, perm, body.branch, body.repository_id)

    member = db.get(Membership, (project.id, user.id))
    bits = effective_bits(db, project, user, body.branch)
    result.update(
        {
            "project_id": project.id,
            "project_name": project.name,
            "owner_id": project.owner_id,
            "is_owner": project.owner_id == user.id,
            "effective_bits": bits,
            "repo_limited": bool(member and member.repo_limited),
            "allowed_repo_ids": sorted(limit) if limit is not None else None,
        }
    )
    return result


@router.post("/audit", status_code=204)
def internal_audit(body: AuditIn, request: Request, db: Session = Depends(_get_db)):
    from app.permissions import log

    log(
        db,
        body.project_id,
        body.actor_id,
        body.action,
        body.target,
        body.allowed,
        body.detail,
        repository_id=body.repository_id,
    )
    db.commit()


@router.post("/users/batch-names")
def internal_batch_names(body: BatchNamesIn, db: Session = Depends(_get_db)):
    from app.models import User

    ids = {uid for uid in body.user_ids if uid}
    if not ids:
        return {"names": {}}
    rows = db.execute(select(User.id, User.name).where(User.id.in_(ids))).all()
    return {"names": dict(rows)}


@router.get("/users/{user_id}/github-token")
def internal_github_token(user_id: str, db: Session = Depends(_get_db)):
    from app.models import User

    user = db.get(User, user_id)
    return {"github_token_ciphertext": user.github_token_ciphertext if user else None}


@router.get("/projects/{project_id}/ai-context")
def internal_project_ai_context(
    project_id: str,
    user_id: str,
    request: Request,
    db: Session = Depends(_get_db),
):
    from app.models import User, WorkspaceSettings
    from app.providers import PROVIDERS
    from app.router import resolve_key, workspace_policy

    settings = request.app.state.settings
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    policy = workspace_policy(db, project_id)
    user_keys: dict[str, str] = {}
    for provider in PROVIDERS:
        key, origin = resolve_key(db, settings, user, provider)
        if key and origin == "personal":
            user_keys[provider] = key
    row = db.get(WorkspaceSettings, project_id)
    return {
        "policy": policy,
        "remote_answers": policy[0],
        "remote_summaries": policy[1],
        "allow_ai_summaries": bool(row.remote_summaries) if row is not None else True,
        "allow_ai_chat": bool(row.remote_answers) if row is not None else True,
        "user_keys": user_keys,
    }


@router.get("/projects/{project_id}/overview-meta")
def internal_project_overview_meta(
    project_id: str,
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(_get_db),
):
    from app.models import Membership
    from app.permissions import Permission, project_for, repo_limit, require_permission
    from app.routes.projects import project_with_permissions
    from app.security import authenticated_user

    user = authenticated_user(db, authorization)
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    limit = repo_limit(db, project, user)
    teammate = db.execute(select(Membership.user_id).where(Membership.project_id == project_id).limit(1)).first() is not None
    return {
        "project": project_with_permissions(db, project, user),
        "allowed_repo_ids": sorted(limit) if limit is not None else None,
        "github_connected": bool(user.github_token_ciphertext),
        "has_teammate": teammate,
    }


@router.get("/projects/{project_id}/cctb-policy")
def internal_project_cctb_policy(
    project_id: str,
    repository_id: str | None = None,
    db: Session = Depends(_get_db),
):
    from app.cadence import get_effective_policy

    return get_effective_policy(db, project_id, repository_id)
