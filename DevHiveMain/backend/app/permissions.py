from enum import IntFlag
from fnmatch import fnmatchcase
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import AuditEvent, BranchOverride, MemberRepoAccess, Membership, Project, Repository, Role, User


class Permission(IntFlag):
    VIEW_PROJECT = 1 << 0
    VIEW_REPOSITORY = 1 << 1
    CREATE_REPOSITORY = 1 << 2
    SYNC_REPOSITORY = 1 << 3
    PUSH = 1 << 4
    MERGE = 1 << 5
    VIEW_MEMORY = 1 << 6
    WRITE_TCC = 1 << 7
    VIEW_AUDIT = 1 << 8
    CREATE_BRANCH = 1 << 9
    MANAGE_MEMBERS = 1 << 10  # add and remove people, change their role and which repositories they see


ALL_GRANTABLE = sum(int(p) for p in Permission)
READ_PERMISSIONS = int(Permission.VIEW_PROJECT | Permission.VIEW_REPOSITORY |
                       Permission.VIEW_MEMORY | Permission.SYNC_REPOSITORY)
BRANCH_PERMISSIONS = int(Permission.PUSH | Permission.MERGE |
                         Permission.WRITE_TCC | Permission.CREATE_BRANCH)
ROLE_PERMISSIONS = ALL_GRANTABLE & ~READ_PERMISSIONS
# Roles a new workspace starts with. The owner is above all of them and cannot be changed. Workspaces made
# before these names existed keep the roles they have (Observer, Contributor, Developer, Maintainer).
DEFAULT_ROLES = [
    ("Viewer", "#64748b", 10, Permission(0)),
    ("Member", "#16a34a", 20, Permission.PUSH | Permission.WRITE_TCC | Permission.CREATE_BRANCH),
    ("Admin", "#7c3aed", 40, Permission.CREATE_REPOSITORY | Permission.PUSH | Permission.MERGE | Permission.WRITE_TCC
     | Permission.VIEW_AUDIT | Permission.CREATE_BRANCH | Permission.MANAGE_MEMBERS),
]
# (role, branch pattern, denied permissions): the protected-branch rules a new workspace starts with.
DEFAULT_BRANCH_RULES = [
    ("Member", "main", Permission.PUSH | Permission.MERGE),
    ("Member", "development", Permission.PUSH | Permission.MERGE),
    ("Viewer", "*", Permission.PUSH | Permission.MERGE | Permission.WRITE_TCC),
]


def log(db: Session, project_id: str | None, actor_id: str | None,
        action: str, target: str, allowed: bool, detail: str = "", repository_id: str | None = None) -> None:
    db.add(AuditEvent(project_id=project_id, actor_id=actor_id, action=action,
                      repository_id=repository_id, target=target[:250],
                      allowed=allowed, detail=detail[:1000]))


def project_for(db: Session, project_id: str, user: User) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    if project.owner_id != user.id and db.get(Membership, (project_id, user.id)) is None:
        raise HTTPException(404, "Project not found")
    return project


def owner_only(db: Session, project_id: str, user: User) -> Project:
    project = project_for(db, project_id, user)
    if project.owner_id != user.id:
        log(db, project_id, user.id, "manage_permissions", project_id, False)
        db.commit()
        raise HTTPException(403, "Only the project owner can manage permissions")
    return project


def manage_members(db: Session, project_id: str, user: User) -> Project:
    """The project, if the caller may manage its people (the owner always may)."""
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.MANAGE_MEMBERS)
    return project


def require_can_give(db: Session, project: Project, actor: User, role: Role) -> None:
    """Nobody can hand out more than they hold: a role is assignable only if the actor has all its permissions."""
    if role.permissions & ROLE_PERMISSIONS & ~effective_bits(db, project, actor):
        log(db, project.id, actor.id, "role.assign", role.id, False, "role has permissions the actor lacks")
        db.commit()
        raise HTTPException(403, f"The {role.name} role has permissions you do not have, so you cannot give it")


def require_can_change(db: Session, project: Project, actor: User, target_id: str) -> Membership:
    """The target's membership, if the actor may change it: not the owner, and not someone holding more than the
    actor does (an Admin may manage peers and lower roles, never the owner)."""
    if target_id == project.owner_id:
        raise HTTPException(409, "The project owner has a fixed owner role")
    member = db.get(Membership, (project.id, target_id))
    if member is None:
        raise HTTPException(404, "Member not found")
    role = db.get(Role, member.role_id)
    if role is not None:
        require_can_give(db, project, actor, role)
    mine = repo_limit(db, project, actor)
    if mine is not None:
        theirs = member_scope(db, project.id, member)
        if theirs is None or not theirs <= mine:
            log(db, project.id, actor.id, "member.change", target_id, False, "target sees repositories the actor cannot")
            db.commit()
            raise HTTPException(403, "This person can see repositories you cannot, so you cannot change their access")
    return member


def member_scope(db: Session, project_id: str, member: Membership) -> set[str] | None:
    """The repositories a member may see, or None for all of them."""
    if not member.repo_limited:
        return None
    return set(db.execute(select(MemberRepoAccess.repository_id).where(
        MemberRepoAccess.project_id == project_id, MemberRepoAccess.user_id == member.user_id)).scalars())


def require_scope_within(db: Session, project: Project, actor: User, wanted: list[str] | None) -> None:
    """Nobody can give access to more repositories than they can see themselves."""
    mine = repo_limit(db, project, actor)
    if mine is None:
        return
    if wanted is None:
        log(db, project.id, actor.id, "access.grant", "all repositories", False, "actor is limited")
        db.commit()
        raise HTTPException(403, "Your access is limited to specific repositories, so you can only give access to those")
    if set(wanted) - mine:
        log(db, project.id, actor.id, "access.grant", ",".join(sorted(set(wanted) - mine))[:250], False, "outside the actor's repositories")
        db.commit()
        raise HTTPException(403, "You can only give access to repositories you can see")


def repo_limit(db: Session, project: Project, user: User) -> set[str] | None:
    """The repositories this person is limited to, or None when they see all of them (the owner always does)."""
    if project.owner_id == user.id:
        return None
    member = db.get(Membership, (project.id, user.id))
    if member is None or not member.repo_limited:
        return None
    return set(db.execute(select(MemberRepoAccess.repository_id).where(
        MemberRepoAccess.project_id == project.id, MemberRepoAccess.user_id == user.id)).scalars())


def require_unrestricted(db: Session, project: Project, user: User) -> None:
    """People limited to certain repositories cannot add new ones, which they would then not even see."""
    if repo_limit(db, project, user) is not None:
        raise HTTPException(403, "Your access is limited to specific repositories")


def set_repo_access(db: Session, project_id: str, member: Membership, repository_ids: list[str] | None) -> None:
    """Limit a member to the given repositories, or lift the limit with None. An empty list limits them to
    nothing (never to everything). The caller commits."""
    db.execute(MemberRepoAccess.__table__.delete().where(
        MemberRepoAccess.project_id == project_id, MemberRepoAccess.user_id == member.user_id))
    member.repo_limited = repository_ids is not None
    for repository_id in repository_ids or []:
        db.add(MemberRepoAccess(project_id=project_id, user_id=member.user_id, repository_id=repository_id))


def grant_membership(db: Session, project: Project, user: User, role: Role, repository_ids: list[str] | None) -> Membership:
    """Make `user` a member with `role` (or change their role), optionally limited to some repositories."""
    member = db.get(Membership, (project.id, user.id))
    if member is None:
        member = Membership(project_id=project.id, user_id=user.id, role_id=role.id)
        db.add(member)
    else:
        member.role_id = role.id
    db.flush()
    set_repo_access(db, project.id, member, repository_ids)
    return member


def role_for(db: Session, project: Project, user: User) -> Role | None:
    if project.owner_id == user.id:
        return None
    member = db.get(Membership, (project.id, user.id))
    return db.get(Role, member.role_id) if member else None


def effective_bits(db: Session, project: Project, user: User, branch: str | None = None) -> int:
    if project.owner_id == user.id:
        return ALL_GRANTABLE
    role = role_for(db, project, user)
    if role is None:
        return 0
    bits = role.permissions | READ_PERMISSIONS
    if branch is None:
        return bits
    overrides = db.execute(select(BranchOverride).where(
        BranchOverride.project_id == project.id, BranchOverride.role_id == role.id
    )).scalars().all()
    # A literal branch rule also covers branches nested under its slash prefix.
    # A more specific child rule can still override the inherited rule.
    matches = [rule for rule in overrides if fnmatchcase(branch, rule.pattern)
               or ("*" not in rule.pattern and "?" not in rule.pattern
                   and branch.startswith(rule.pattern.rstrip("/") + "/"))]
    if matches:
        rule = max(matches, key=lambda r: (r.pattern == branch,
                      len(r.pattern.replace("*", "").replace("?", "")), len(r.pattern)))
        bits = (bits | (rule.allow_bits & BRANCH_PERMISSIONS)) & ~(rule.deny_bits & BRANCH_PERMISSIONS)
    return bits


def require_permission(db: Session, project: Project, user: User, permission: Permission,
                       branch: str | None = None, repository_id: str | None = None) -> None:
    allowed = bool(effective_bits(db, project, user, branch) & int(permission))
    if not allowed:  # allowed checks write nothing: only denials are worth a row
        log(db, project.id, user.id, permission.name.lower(), branch or project.id, False,
            repository_id=repository_id)
        db.commit()
        raise HTTPException(403, f"{permission.name.lower()} denied")


def repository_for(db: Session, repo_id: str, user: User) -> tuple[Repository, Project]:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(404, "Repository not found")
    try:
        project = project_for(db, repo.project_id, user)
    except HTTPException:
        raise HTTPException(404, "Repository not found") from None
    limit = repo_limit(db, project, user)
    if limit is not None and repo.id not in limit:
        raise HTTPException(404, "Repository not found")  # hidden, not forbidden: it does not exist for them
    return repo, project


def valid_branch(branch: str) -> bool:
    import re
    return (0 < len(branch) <= 200 and ".." not in branch
            and bool(re.fullmatch(r"[A-Za-z0-9_./-]+", branch)))
