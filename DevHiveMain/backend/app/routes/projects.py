import re
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..deps import current_user, get_db
from ..models import (AnswerCache, AuditEvent, BranchOverride, BranchSnapshot, Membership, Project, QuestionLog,
                      Repository, Role, User, WorkspaceSettings)
from ..config import Settings
from ..deps import get_settings
from ..permissions import (BRANCH_PERMISSIONS, DEFAULT_BRANCH_RULES, ROLE_PERMISSIONS, DEFAULT_ROLES, Permission,
                           effective_bits, log, owner_only, project_for, repo_limit, require_permission)
from .. import health, sync_jobs, usage
from ..providers import PROVIDERS
from ..router import workspace_policy
from ..cadence import get_effective_policy, upsert_policy
from ..schemas import AiPolicyIn, BranchOverrideIn, CCTBPolicyIn, ProjectIn, ProjectRenameIn, RoleIn
from .auth import provider_state
from .repositories import is_read_only, repo_json


router = APIRouter(tags=["Projects and permissions"])
GITHUB_WRITES = Permission.PUSH | Permission.MERGE | Permission.CREATE_BRANCH  # stored in old roles, no longer offered


def bits_from_names(names: list[str]) -> int:
    result = 0
    for name in names:
        try:
            result |= int(Permission[name.upper()])
        except KeyError as exc:
            raise HTTPException(422, f"Unknown permission: {name}") from exc
    return result


def role_json(role: Role) -> dict:
    return {"id": role.id, "name": role.name, "color": role.color,
            "position": role.position, "permissions": [p.name.lower() for p in Permission
                                                     if role.permissions & p and ROLE_PERMISSIONS & p]}


def project_json(project: Project, owner: bool) -> dict:
    return {"id": project.id, "name": project.name, "owner_id": project.owner_id,
            "is_owner": owner, "created_at": project.created_at.isoformat()}


@router.get("/permissions")
def permissions_catalog():
    """The permissions a role can be given. DevHive no longer writes to GitHub, so push, merge and create_branch are
    not offered; roles that already hold them keep them (see role_json and bits_from_names)."""
    return [{"name": p.name.lower(), "bit": int(p)} for p in Permission if ROLE_PERMISSIONS & p and not GITHUB_WRITES & p]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = Project(name=body.name.strip(), owner_id=user.id)
    db.add(project)
    db.flush()
    roles = {}
    for name, color, position, bits in DEFAULT_ROLES:
        role = Role(project_id=project.id, name=name, color=color,
                    position=position, permissions=int(bits))
        db.add(role)
        roles[name] = role
    db.flush()
    # Branch exceptions layer on top of each role's base permission bits.
    for name, pattern, deny in DEFAULT_BRANCH_RULES:
        db.add(BranchOverride(project_id=project.id, role_id=roles[name].id,
                              pattern=pattern, allow_bits=0, deny_bits=int(deny)))
    log(db, project.id, user.id, "project.create", project.id, True)
    db.commit()
    return project_json(project, True)


@router.get("/projects")
def list_projects(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.execute(select(Project).outerjoin(
        Membership, and_(Membership.project_id == Project.id, Membership.user_id == user.id)
    ).where(or_(Project.owner_id == user.id, Membership.user_id == user.id)).distinct().order_by(Project.created_at.desc())).scalars()
    return [project_json(p, p.owner_id == user.id) for p in rows
            if p.owner_id == user.id or effective_bits(db, p, user) & int(Permission.VIEW_PROJECT)]


def project_with_permissions(db: Session, project: Project, user: User) -> dict:
    bits = effective_bits(db, project, user)
    return {**project_json(project, project.owner_id == user.id),
            "permissions": [perm.name.lower() for perm in Permission if bits & perm]}


def policy_for(db: Session, project: Project, user: User) -> dict:
    """The workspace's AI policy as the pages show it; only the owner can change it."""
    answers, summaries = workspace_policy(db, project.id)
    return {"remote_answers": answers, "remote_summaries": summaries, "can_change": project.owner_id == user.id}


@router.get("/projects/{project_id}")
def get_project(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return project_with_permissions(db, project_for(db, project_id, user), user)


@router.patch("/projects/{project_id}")
def rename_project(project_id: str, body: ProjectRenameIn,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = owner_only(db, project_id, user)
    project.name = body.name.strip()
    log(db, project.id, user.id, "project.rename", project.id, True)
    db.commit()
    return project_with_permissions(db, project, user)


@router.get("/projects/{project_id}/overview")
def project_overview(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user),
                     settings: Settings = Depends(get_settings)):
    """Everything the Overview page shows, in one call: repositories with their sync state and the checklist."""
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    limit = repo_limit(db, project, user)  # people limited to some repositories see only those
    rows = [r for r in db.execute(select(Repository).where(Repository.project_id == project_id)
                                  .order_by(Repository.created_at.desc())).scalars() if limit is None or r.id in limit]
    repositories = []
    for repo in rows:
        status = sync_jobs.status_json(db, settings, repo.id, repo.default_branch)
        status.pop("weekly")  # the schedule is the same for every repository: it is sent once below
        repositories.append({**repo_json(repo, is_read_only(db, repo.id)), "status": status})
    synced = db.execute(select(BranchSnapshot.repository_id).where(
        BranchSnapshot.repository_id.in_([r.id for r in rows])).limit(1)).first() is not None if rows else False
    asked = db.execute(select(QuestionLog.id).where(QuestionLog.project_id == project_id,
                                                    QuestionLog.user_id == user.id).limit(1)).first() is not None
    teammate = db.execute(select(Membership.user_id).where(Membership.project_id == project_id).limit(1)).first() is not None
    return {"project": project_with_permissions(db, project, user), "repositories": repositories,
            "checklist": {"github_connected": bool(user.github_token_ciphertext), "has_repository": bool(rows),
                          "synced_any": synced, "asked_any": asked, "has_teammate": teammate},
            "weekly_sync": sync_jobs._weekly(settings)}


@router.get("/projects/{project_id}/ai")
def project_ai(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user),
               settings: Settings = Depends(get_settings)):
    """Which models answer for this workspace, what they cost today, and the workspace's AI policy."""
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    spent = usage.used_today(db, project_id)
    rows = []
    for name in PROVIDERS:
        state = provider_state(db, settings, user, name)
        rows.append({"provider": name, "label": state["label"], "model": state["model"], "shared": state["shared"],
                     "personal": state["configured"], "tokens_today": spent.get(name, {}).get("tokens", 0),
                     "calls_today": spent.get(name, {}).get("calls", 0), "free": False})
    rows.append({"provider": "ollama", "label": "Local model (Ollama)", "model": settings.ollama_model or None,
                 "shared": False, "personal": False, "tokens_today": spent.get("ollama", {}).get("tokens", 0),
                 "calls_today": spent.get("ollama", {}).get("calls", 0), "free": True,
                 "local": health.local_model_status(settings)})
    return {"day": usage.today(), "tokens": sum(r["tokens_today"] for r in rows if not r["free"]),
            "daily_cap": settings.workspace_daily_tokens or None, "providers": rows,
            "policy": policy_for(db, project, user),
            "extras": {"embedding_mode": "semantic" if settings.embedding_model else "lexical",
                       "reranker": health.reranker_status(settings), "intent_model": health.intent_model_status(settings),
                       "query_expansion": settings.query_expansion}}


@router.put("/projects/{project_id}/ai-policy")
def set_ai_policy(project_id: str, body: AiPolicyIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Owner only: allow or forbid sending this workspace's code to outside AI, for answers and for background summaries."""
    project = owner_only(db, project_id, user)
    row = db.get(WorkspaceSettings, project_id)
    answers_were_on = row is None or bool(row.remote_answers)  # no row means allowed
    if row is None:
        row = WorkspaceSettings(project_id=project_id)
        db.add(row)
    row.remote_answers, row.remote_summaries = body.remote_answers, body.remote_summaries
    row.updated_at, row.updated_by = datetime.now(timezone.utc), user.id
    if answers_were_on and not body.remote_answers:
        # Answers written by outside AI under the old setting must not be served afterwards. Same transaction as the change.
        db.execute(delete(AnswerCache).where(AnswerCache.repository_id.in_(
            select(Repository.id).where(Repository.project_id == project_id))))
    log(db, project_id, user.id, "ai_policy.update", project_id, True,
        f"answers={str(body.remote_answers).lower()};summaries={str(body.remote_summaries).lower()}")
    db.commit()
    return policy_for(db, project, user)


@router.get("/projects/{project_id}/roles")
def list_roles(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    return [role_json(r) for r in db.execute(select(Role).where(Role.project_id == project_id).order_by(Role.position)).scalars()]


@router.post("/projects/{project_id}/roles", status_code=201)
def create_role(project_id: str, body: RoleIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    owner_only(db, project_id, user)
    role = Role(project_id=project_id, name=body.name.strip(), color=body.color,
                permissions=bits_from_names(body.permissions), position=body.position)
    db.add(role)
    try:
        db.flush()
        log(db, project_id, user.id, "role.create", role.id, True)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Role name already exists") from exc
    return role_json(role)


@router.put("/projects/{project_id}/roles/{role_id}")
def update_role(project_id: str, role_id: str, body: RoleIn,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    owner_only(db, project_id, user)
    role = db.get(Role, role_id)
    if not role or role.project_id != project_id:
        raise HTTPException(404, "Role not found")
    role.name = body.name.strip()
    role.color = body.color
    role.permissions = bits_from_names(body.permissions)
    role.position = body.position
    try:
        log(db, project_id, user.id, "role.update", role.id, True)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Role name already exists") from exc
    return role_json(role)


@router.get("/projects/{project_id}/branch-overrides")
def list_overrides(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    rows = db.execute(select(BranchOverride).where(BranchOverride.project_id == project_id)).scalars()
    return [{"id": r.id, "role_id": r.role_id, "pattern": r.pattern,
             "allow": [p.name.lower() for p in Permission if r.allow_bits & p],
             "deny": [p.name.lower() for p in Permission if r.deny_bits & p]} for r in rows]


@router.put("/projects/{project_id}/branch-overrides")
def set_override(project_id: str, body: BranchOverrideIn,
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    owner_only(db, project_id, user)
    role = db.get(Role, body.role_id)
    if role is None or role.project_id != project_id:
        raise HTTPException(404, "Role not found in this project")
    if not re.fullmatch(r"[A-Za-z0-9_./*?-]+", body.pattern) or ".." in body.pattern:
        raise HTTPException(422, "Invalid branch pattern")
    allow, deny = bits_from_names(body.allow), bits_from_names(body.deny)
    if (allow | deny) & ~BRANCH_PERMISSIONS:
        raise HTTPException(422, "This permission is not branch-specific")
    if allow & deny:
        raise HTTPException(422, "A permission cannot be allowed and denied by the same rule")
    row = db.execute(select(BranchOverride).where(
        BranchOverride.project_id == project_id,
        BranchOverride.role_id == role.id,
        BranchOverride.pattern == body.pattern)).scalar_one_or_none()
    if row:
        row.allow_bits, row.deny_bits = allow, deny
    else:
        row = BranchOverride(project_id=project_id, role_id=role.id,
                             pattern=body.pattern, allow_bits=allow, deny_bits=deny)
        db.add(row)
    log(db, project_id, user.id, "branch_override.set", body.pattern, True, role.name)
    db.commit()
    return {"id": row.id, "role_id": role.id, "pattern": row.pattern,
            "allow": body.allow, "deny": body.deny}


@router.get("/projects/{project_id}/audit")
def project_audit(project_id: str, limit: int = Query(100, ge=1, le=200), before: str | None = None,
                  before_id: str | None = None,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Newest first, one page at a time. For the next page pass the last row's created_at as `before` and its id
    as `before_id`: the page then continues after that exact row, even when several rows share a timestamp.
    `before` alone returns only rows strictly older than it."""
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_AUDIT)  # the owner always holds it
    query = select(AuditEvent).where(AuditEvent.project_id == project_id)
    if before_id and not before:
        raise HTTPException(422, "before_id needs before")
    if before:
        try:
            cutoff = datetime.fromisoformat(before.strip().replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(422, "before must be an ISO date and time") from None
        cutoff = cutoff.replace(tzinfo=timezone.utc) if cutoff.tzinfo is None else cutoff.astimezone(timezone.utc)
        older = AuditEvent.created_at < cutoff
        # Rows are ordered by created_at descending, then id ascending, so "after the cursor" is older, or the same
        # instant with a larger id.
        query = query.where(older | ((AuditEvent.created_at == cutoff) & (AuditEvent.id > before_id))
                            if before_id else older)
    rows = db.execute(query.order_by(AuditEvent.created_at.desc(), AuditEvent.id).limit(limit)).scalars().all()
    names = {u.id: u.name for u in db.execute(select(User).where(
        User.id.in_({r.actor_id for r in rows if r.actor_id}))).scalars()}
    return [{"id": r.id, "action": r.action, "target": r.target, "allowed": r.allowed,
             "actor_id": r.actor_id, "actor_name": names.get(r.actor_id, "Former member") if r.actor_id else None,
             "detail": r.detail, "created_at": r.created_at.isoformat()}
            for r in rows]


@router.get("/projects/{project_id}/cctb-policy")
def get_project_cctb_policy(
    project_id: str,
    repository_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    return get_effective_policy(db, project.id, repository_id)


@router.put("/projects/{project_id}/cctb-policy")
def update_project_cctb_policy(
    project_id: str,
    body: CCTBPolicyIn,
    repository_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    owner_only(db, project_id, user)
    if repository_id:
        repo = db.get(Repository, repository_id)
        if repo is None or repo.project_id != project_id:
            raise HTTPException(404, "Repository not found in this project")
    saved = upsert_policy(db, project_id, body.model_dump(), repository_id)
    log(db, project_id, user.id, "cctb_policy.set", repository_id or project_id, True,
        f"dev={saved['dev_push_threshold']} repo={saved['repo_push_threshold']} mode={saved['enforcement_mode']}")
    db.commit()
    return saved
