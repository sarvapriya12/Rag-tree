"""Who is in a workspace, what role they have, and which repositories they can see.

People are added by GitHub username (or email). A GitHub account that already has a DevHive account joins at
once. One that does not is held a place by its numeric GitHub id, and joins the moment that account signs in
with GitHub, so nobody else can claim it by guessing a name. This only grants access inside DevHive; nothing
changes on GitHub.
"""

import json
import re
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ..config import Settings
from ..deps import current_user, get_db, get_settings
from ..github import LOGIN, GitHubClient
from ..models import (CommitRecord, ExternalIdentity, GitHubInvite, GitHubProfile, Invitation, MemberRepoAccess,
                      Membership, Repository, Role, User)
from ..permissions import (Permission, effective_bits, grant_membership, log, manage_members, project_for,
                           repo_limit, require_can_change, require_can_give, require_permission, require_scope_within,
                           set_repo_access)
from ..schemas import PersonIn, PersonUpdateIn
from ..security import decrypt_github_token
from ..supabase_auth import send_invitation

router = APIRouter(tags=["People"])
SUGGESTION_REPOS = 5
SUGGESTION_LIMIT = 25
COMMIT_LOGIN = re.compile(r"\(@([A-Za-z0-9-]{1,39})\)")


def normalise_login(raw: str) -> str:
    """'octocat' from 'octocat', '@octocat' or 'https://github.com/octocat/'."""
    text = re.sub(r"^https?://(www\.)?github\.com/", "", raw.strip(), flags=re.I).split("/")[0].split("?")[0].lstrip("@")
    if not LOGIN.fullmatch(text):
        raise HTTPException(422, "Enter a valid GitHub username, such as octocat")
    return text


def avatar(login: str | None) -> str | None:
    return f"https://github.com/{login}.png" if login else None


def lookup_client(user: User, settings: Settings) -> GitHubClient:
    """GitHub user profiles are public: use the caller's connection, else the workspace token, else anonymous."""
    if user.github_token_ciphertext:
        return GitHubClient(decrypt_github_token(settings.secret, user.github_token_ciphertext))
    return GitHubClient(settings.github_token or None)


def github_account(client: GitHubClient, login: str) -> dict:
    data = client.user(login)
    if not isinstance(data, dict) or not isinstance(data.get("id"), int) or not data.get("login"):
        raise HTTPException(502, "GitHub did not return an account")
    if str(data.get("type", "User")).lower() == "organization":
        raise HTTPException(422, f"{data['login']} is an organisation, not a person")
    return {"id": str(data["id"]), "login": data["login"], "name": data.get("name") or None,
            "avatar_url": data.get("avatar_url") or avatar(data["login"])}


def find_account(db: Session, github_id: str, login: str) -> User | None:
    """The DevHive user behind a GitHub account. The numeric id is exact; a stored login is used only for people
    who connected with a token (no id on file), and never when that user is linked to a different GitHub id."""
    identity = db.execute(select(ExternalIdentity).where(
        ExternalIdentity.provider == "github", ExternalIdentity.subject == github_id)).scalar_one_or_none()
    if identity:
        return db.get(User, identity.user_id)
    profile = db.execute(select(GitHubProfile).where(func.lower(GitHubProfile.login) == login.lower())).scalars().first()
    if profile is None:
        return None
    linked_elsewhere = db.execute(select(ExternalIdentity.id).where(
        ExternalIdentity.provider == "github", ExternalIdentity.user_id == profile.user_id)).first()
    return None if linked_elsewhere else db.get(User, profile.user_id)


def role_in_project(db: Session, project, role_id: str) -> Role:
    role = db.get(Role, role_id)
    if role is None or role.project_id != project.id:
        raise HTTPException(404, "Role not found in this project")
    return role


def valid_repository_ids(db: Session, project, ids: list[str] | None) -> list[str] | None:
    if ids is None:
        return None
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        raise HTTPException(422, "Choose at least one repository, or leave it out to allow all of them")
    found = set(db.execute(select(Repository.id).where(Repository.project_id == project.id,
                                                       Repository.id.in_(wanted))).scalars())
    if found != set(wanted):
        raise HTTPException(422, "Choose repositories from this workspace")
    return wanted


def person_json(db: Session, project, user: User, member: Membership | None, caller: User, can_manage: bool) -> dict:
    """One person. Their email goes only to the person themselves and to people who manage members."""
    profile = db.get(GitHubProfile, user.id)
    role = db.get(Role, member.role_id) if member else None
    limited = bool(member and member.repo_limited)
    repositories = sorted(db.execute(select(MemberRepoAccess.repository_id).where(
        MemberRepoAccess.project_id == project.id, MemberRepoAccess.user_id == user.id)).scalars()) if limited else None
    return {"user_id": user.id, "name": user.name, "email": user.email if can_manage or user.id == caller.id else None,
            "github_login": profile.login if profile else None, "avatar_url": avatar(profile.login if profile else None),
            "is_owner": user.id == project.owner_id,
            "role_id": role.id if role else None, "role_name": role.name if role else "Owner",
            "role_color": role.color if role else "#0f172a",
            "repository_ids": repositories,  # None means every repository
            "joined_at": member.created_at.isoformat() if member else None}


def pending_json(db: Session, kind: str, row) -> dict:
    role = db.get(Role, row.role_id)
    inviter = db.get(User, row.invited_by)
    ids = json.loads(row.repository_ids_json) if row.repository_ids_json else None
    return {"id": row.id, "kind": kind, "github_login": row.login if kind == "github" else None,
            "email": row.email if kind == "email" else None,
            "avatar_url": avatar(row.login) if kind == "github" else None,
            "role_id": row.role_id, "role_name": role.name if role else "Unknown", "repository_ids": ids,
            "invited_by": inviter.name if inviter else None, "created_at": row.created_at.isoformat()}


def invite_url(settings: Settings) -> str | None:
    return f"{settings.site_url}/login" if settings.site_url else None


@router.get("/projects/{project_id}/people")
def list_people(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Members (owner first) and, for people who can manage them, the invitations still waiting."""
    project = project_for(db, project_id, user)
    require_permission(db, project, user, Permission.VIEW_PROJECT)
    can_manage = bool(effective_bits(db, project, user) & int(Permission.MANAGE_MEMBERS))
    owner = db.get(User, project.owner_id)
    people = [person_json(db, project, owner, None, user, can_manage)]
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.project_id == project_id).order_by(User.name)).all()
    people += [person_json(db, project, member_user, member, user, can_manage) for member, member_user in rows]
    pending: list[dict] = []
    if can_manage:
        pending = [pending_json(db, "github", row) for row in db.execute(select(GitHubInvite).where(
            GitHubInvite.project_id == project_id).order_by(GitHubInvite.created_at.desc())).scalars()]
        pending += [pending_json(db, "email", row) for row in db.execute(select(Invitation).where(
            Invitation.project_id == project_id).order_by(Invitation.created_at.desc())).scalars()]
    mine = repo_limit(db, project, user)
    return {"can_manage": can_manage, "people": people, "pending": pending, "your_repository_ids": sorted(mine) if mine is not None else None}


@router.get("/projects/{project_id}/people/lookup")
def lookup_person(project_id: str, login: str = Query(min_length=1, max_length=200),
                  db: Session = Depends(get_db), user: User = Depends(current_user),
                  settings: Settings = Depends(get_settings)):
    """Check a GitHub username before adding it: who it is, and whether they already have an account here."""
    project = manage_members(db, project_id, user)
    account = github_account(lookup_client(user, settings), normalise_login(login))
    target = find_account(db, account["id"], account["login"])
    member = bool(target and (target.id == project.owner_id or db.get(Membership, (project.id, target.id))))
    waiting = db.execute(select(GitHubInvite.id).where(GitHubInvite.project_id == project.id,
                                                       GitHubInvite.github_id == account["id"])).first() is not None
    return {**account, "has_account": target is not None, "account_name": target.name if target else None,
            "is_member": member, "is_pending": waiting}


@router.get("/projects/{project_id}/people/suggestions")
def suggest_people(project_id: str, db: Session = Depends(get_db), user: User = Depends(current_user),
                   settings: Settings = Depends(get_settings)):
    """GitHub people around this workspace's repositories who are not in it yet: collaborators (when the caller
    may list them) and the authors of imported commits."""
    project = manage_members(db, project_id, user)
    skip = {row.lower() for row in db.execute(select(GitHubProfile.login).join(
        Membership, Membership.user_id == GitHubProfile.user_id).where(Membership.project_id == project_id)).scalars()}
    owner_profile = db.get(GitHubProfile, project.owner_id)
    if owner_profile:
        skip.add(owner_profile.login.lower())
    skip |= {row.login.lower() for row in db.execute(select(GitHubInvite).where(GitHubInvite.project_id == project_id)).scalars()}
    repos = db.execute(select(Repository).where(Repository.project_id == project_id)
                       .order_by(Repository.created_at.desc()).limit(SUGGESTION_REPOS)).scalars().all()
    found: dict[str, dict] = {}
    client = lookup_client(user, settings)
    for repo in repos:
        try:
            for person in client.collaborators(repo.github_owner, repo.github_name):
                login = person.get("login")
                if login and login.lower() not in skip:
                    found.setdefault(login.lower(), {"login": login, "source": "collaborator",
                                                     "avatar_url": person.get("avatar_url") or avatar(login)})
        except HTTPException:
            continue  # the caller cannot list collaborators here: commit authors still help
        for author in db.execute(select(CommitRecord.author).where(CommitRecord.repository_id == repo.id).distinct()).scalars():
            match = COMMIT_LOGIN.search(author or "")
            if match and match.group(1).lower() not in skip:
                found.setdefault(match.group(1).lower(), {"login": match.group(1), "source": "committer",
                                                          "avatar_url": avatar(match.group(1))})
    return {"suggestions": list(found.values())[:SUGGESTION_LIMIT]}


def add_member(db: Session, project, actor: User, target: User, role: Role, repository_ids: list[str] | None) -> Membership:
    if target.id == project.owner_id:
        raise HTTPException(409, "The project owner has a fixed owner role")
    if db.get(Membership, (project.id, target.id)):
        require_can_change(db, project, actor, target.id)  # changing someone's role: not above the actor's own
    member = grant_membership(db, project, target, role, repository_ids)
    log(db, project.id, actor.id, "member.add", target.id, True, role.name)
    return member


@router.post("/projects/{project_id}/people", status_code=201)
def add_person(project_id: str, body: PersonIn, db: Session = Depends(get_db), user: User = Depends(current_user),
               settings: Settings = Depends(get_settings)):
    """Add a person by GitHub username or email. An existing DevHive account joins now; anyone else gets a
    waiting invitation that is claimed when they sign in."""
    project = manage_members(db, project_id, user)
    if bool(body.github_login) == bool(body.email):
        raise HTTPException(422, "Give either a GitHub username or an email address")
    role = role_in_project(db, project, body.role_id)
    require_can_give(db, project, user, role)
    repository_ids = valid_repository_ids(db, project, body.repository_ids)
    require_scope_within(db, project, user, repository_ids)  # S-02: not more than the actor can see
    stored = json.dumps(repository_ids) if repository_ids else None
    if body.github_login:
        account = github_account(lookup_client(user, settings), normalise_login(body.github_login))
        target = find_account(db, account["id"], account["login"])
        if target is not None:
            member = add_member(db, project, user, target, role, repository_ids)
            for stale in db.execute(select(GitHubInvite).where(GitHubInvite.project_id == project.id,
                                                               GitHubInvite.github_id == account["id"])).scalars():
                db.delete(stale)
            db.commit()
            return {"status": "member", "person": person_json(db, project, target, member, user, True)}
        invite =db.execute(select(GitHubInvite).where(GitHubInvite.project_id == project.id,
                                                       GitHubInvite.github_id == account["id"])).scalar_one_or_none()
        if invite is None:
            invite = GitHubInvite(project_id=project.id, github_id=account["id"], login=account["login"], role_id=role.id,
                                  repository_ids_json=stored, invited_by=user.id)
            db.add(invite)
        else:
            earlier = db.get(Role, invite.role_id)
            if earlier is not None:
                require_can_give(db, project, user, earlier)  # do not overwrite a grant above your own
            invite.login, invite.role_id, invite.repository_ids_json, invite.invited_by = account["login"], role.id, stored, user.id
        db.flush()
        log(db, project.id, user.id, "invite.github", account["login"], True, role.name)
        db.commit()
        return {"status": "pending", "invite": pending_json(db, "github", invite), "invite_url": invite_url(settings)}
    email = body.email.strip().lower()
    target = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if target is not None:
        member = add_member(db, project, user, target, role, repository_ids)
        db.commit()
        return {"status": "member", "person": person_json(db, project, target, member, user, True)}
    invitation =db.execute(select(Invitation).where(Invitation.project_id == project.id,
                                                     Invitation.email == email)).scalar_one_or_none()
    if invitation is None:
        invitation = Invitation(project_id=project.id, email=email, role_id=role.id, invited_by=user.id,
                                repository_ids_json=stored)
        db.add(invitation)
    else:
        invitation.role_id, invitation.invited_by, invitation.repository_ids_json = role.id, user.id, stored
    db.flush()
    try:
        send_invitation(settings, email)
        emailed = True
    except HTTPException:
        emailed = False  # email sending is not configured: the invitation still waits for them to sign up
    log(db, project.id, user.id, "invitation.send", email, True, role.name)
    db.commit()
    return {"status": "pending", "invite": pending_json(db, "email", invitation), "emailed": emailed,
            "invite_url": invite_url(settings)}


@router.put("/projects/{project_id}/people/{user_id}")
def update_person(project_id: str, user_id: str, body: PersonUpdateIn, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    """Change a member's role and/or the repositories they can see."""
    project = manage_members(db, project_id, user)
    member = require_can_change(db, project, user, user_id)
    if user_id == user.id and (body.all_repositories or body.repository_ids is not None):
        log(db, project.id, user.id, "access.grant", user_id, False, "own repository access")
        db.commit()
        raise HTTPException(403, "You cannot change your own repository access")
    role = role_in_project(db, project, body.role_id) if body.role_id else None
    if role is not None:
        require_can_give(db, project, user, role)
    # S-02: check everything before changing anything, because a refusal commits its audit row
    wanted = (valid_repository_ids(db, project, body.repository_ids)
              if body.repository_ids is not None and not body.all_repositories else None)
    if body.all_repositories:
        require_scope_within(db, project, user, None)
    elif wanted is not None:
        require_scope_within(db, project, user, wanted)
    if role is not None:
        member.role_id = role.id
    if body.all_repositories:
        set_repo_access(db, project.id, member, None)
    elif wanted is not None:
        set_repo_access(db, project.id, member, wanted)
    log(db, project.id, user.id, "member.update", user_id, True)
    db.commit()
    return person_json(db, project, db.get(User, user_id), member, user, True)


@router.delete("/projects/{project_id}/people/{user_id}", status_code=204)
def remove_person(project_id: str, user_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Remove a member. Anyone may leave a workspace themselves; removing someone else needs the permission."""
    project = project_for(db, project_id, user)
    if user_id == user.id and user.id != project.owner_id:
        member = db.get(Membership, (project_id, user_id))
    else:
        manage_members(db, project_id, user)
        member = require_can_change(db, project, user, user_id)
    if member is None:
        raise HTTPException(404, "Member not found")
    set_repo_access(db, project_id, member, None)
    db.delete(member)
    log(db, project_id, user.id, "member.remove" if user_id != user.id else "member.leave", user_id, True)
    db.commit()


@router.delete("/projects/{project_id}/invites/{invite_id}", status_code=204)
def cancel_invite(project_id: str, invite_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Cancel a waiting invitation, whether it was made by GitHub username or by email."""
    project = manage_members(db, project_id, user)
    row = db.get(GitHubInvite, invite_id) or db.get(Invitation, invite_id)
    if row is None or row.project_id != project.id:
        raise HTTPException(404, "Invitation not found")
    role = db.get(Role, row.role_id)
    if role is not None:
        require_can_give(db, project, user, role)  # you cannot cancel a grant above your own
    require_scope_within(db, project, user, json.loads(row.repository_ids_json) if row.repository_ids_json else None)
    db.delete(row)
    log(db, project.id, user.id, "invite.cancel", invite_id, True)
    db.commit()
