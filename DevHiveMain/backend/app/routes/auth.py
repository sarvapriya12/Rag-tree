from datetime import datetime, timedelta, timezone
import json
import secrets
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..config import Settings
from ..deps import bearer, current_user, get_db, get_settings
from ..github import GitHubClient, exchange_code, revoke_grant
from ..models import (ExternalIdentity, GitHubInvite, GitHubProfile, Invitation, LLMCredential, PasswordResetUse,
                      Project, Repository, Role, SessionToken, User, UserLLMCredential, now)
from ..permissions import grant_membership, log
from ..providers import PROVIDERS
from ..schemas import GitHubCodeIn, GroqKeyIn, LoginIn, PasswordResetIn, RegisterIn, SupabaseTokenIn
from ..security import (create_session, decrypt_github_token, encrypt_github_token,
                        password_hash, password_matches, token_hash)
from ..supabase_auth import verified_user
from ..security import token_cipher


router = APIRouter(prefix="/auth", tags=["Identity"])


def present(user: User, db: Session) -> dict:
    profile = db.get(GitHubProfile, user.id)
    return {"id": user.id, "email": user.email, "name": user.name,
            "github_connected": bool(user.github_token_ciphertext),
            "github_login": profile.login if profile else None}


def claim_invitation(db: Session, user: User, invitation) -> None:
    """Turn a waiting invitation (by email or by GitHub id) into a membership, then remove it."""
    project = db.get(Project, invitation.project_id)
    role = db.get(Role, invitation.role_id)
    if project and role and role.project_id == project.id and project.owner_id != user.id:
        limit = json.loads(invitation.repository_ids_json) if invitation.repository_ids_json else None
        if limit is not None:  # repositories deleted since the invitation are dropped; the limit itself stays
            limit = list(db.execute(select(Repository.id).where(Repository.project_id == project.id,
                                                                Repository.id.in_(limit))).scalars())
        grant_membership(db, project, user, role, limit)
        log(db, project.id, user.id, "invitation.accept", invitation.id, True)
    db.delete(invitation)


def accept_invitations(db: Session, user: User, by_email: bool = True) -> None:
    """Claim what is waiting for this person. Email invitations match the verified email of the sign-in (pass
    by_email=False where the address was not just verified); GitHub invitations match the numeric id of a
    GitHub account this person has proven they own."""
    if by_email:
        for invitation in db.execute(select(Invitation).where(Invitation.email == user.email)).scalars().all():
            claim_invitation(db, user, invitation)
    github_ids = list(db.execute(select(ExternalIdentity.subject).where(
        ExternalIdentity.provider == "github", ExternalIdentity.user_id == user.id)).scalars())
    if github_ids:
        for invitation in db.execute(select(GitHubInvite).where(GitHubInvite.github_id.in_(github_ids))).scalars().all():
            claim_invitation(db, user, invitation)


def email_proven(db: Session, user: User) -> bool:
    """Whether this account's email address was ever proven by its owner."""
    if user.email_verified:
        return True
    if user.password_set is False:  # created by a verified GitHub or Google sign-in before email_verified existed
        return True
    return db.execute(select(ExternalIdentity.id).where(ExternalIdentity.user_id == user.id,
                      ExternalIdentity.provider == "supabase")).first() is not None


def secure_unproven_account(db: Session, user: User) -> None:
    """A verified sign-in just proved this email, but the account was made without proof: whoever made it may
    have set the password, signed in, linked an account or saved a key. Remove all of that; keep workspaces."""
    user.password_hash = password_hash(secrets.token_urlsafe(40))
    user.password_set = False
    user.failed_logins = 0
    user.locked_until = None
    user.github_token_ciphertext = None
    db.execute(delete(SessionToken).where(SessionToken.user_id == user.id))
    db.execute(delete(ExternalIdentity).where(ExternalIdentity.user_id == user.id))
    db.execute(delete(GitHubProfile).where(GitHubProfile.user_id == user.id))
    db.execute(delete(LLMCredential).where(LLMCredential.user_id == user.id))
    db.execute(delete(UserLLMCredential).where(UserLLMCredential.user_id == user.id))
    user.email_verified = True
    log(db, None, user.id, "account.secured", user.id, True, "email proven by a verified sign-in")


def supabase_identity(db: Session, data: dict) -> ExternalIdentity | None:
    return db.execute(select(ExternalIdentity).where(
        ExternalIdentity.provider == "supabase", ExternalIdentity.subject == data["id"]
    )).scalar_one_or_none()


@router.post("/register", status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if db.execute(select(User.id).where(User.email == email)).first():
        raise HTTPException(409, "Email already registered")
    user = User(email=email, name=body.name.strip(), password_hash=password_hash(body.password), password_set=True)
    db.add(user)
    try:
        db.flush()
        token, expires = create_session(db, user)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Email already registered") from exc
    return {"user": present(user, db), "token": token, "expires_at": expires.isoformat()}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.email == body.email.strip().lower())).scalar_one_or_none()
    # Check a dummy hash for unknown users to avoid a fast account-existence path.
    dummy = "qAysVVOipxSIQV3fPOQwUA==$v_GUWSm73u6wpnMsQYleZII83McXoJq6b6etT8EWWtY="
    if user and user.locked_until and user.locked_until.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc):
        raise HTTPException(429, "Too many attempts; try again later")
    matched = password_matches(body.password, user.password_hash if user else dummy)
    if not user or not matched:
        if user:
            user.failed_logins += 1
            if user.failed_logins >= 5:
                user.locked_until = datetime.now(timezone.utc) + timedelta(minutes=15)
                user.failed_logins = 0
            log(db, None, user.id, "auth.login.failed", "password", False)
            db.commit()
        raise HTTPException(401, "Invalid email or password")
    user.failed_logins = 0
    user.locked_until = None
    token, expires = create_session(db, user)
    log(db, None, user.id, "auth.login", "password", True)
    db.commit()
    return {"user": present(user, db), "token": token, "expires_at": expires.isoformat()}


@router.post("/supabase")
def login_supabase(body: SupabaseTokenIn, db: Session = Depends(get_db),
                   settings: Settings = Depends(get_settings)):
    data = verified_user(settings, body.access_token)
    email = data["email"].strip().lower()
    identity = supabase_identity(db, data)
    secured = False
    if identity:
        user = db.get(User, identity.user_id)
        if user is None or user.email != email:
            raise HTTPException(409, "Supabase email differs from the linked DevHive account")
    else:
        # Supabase has verified control of this email. Use the existing workspace
        # account so Google sign-in preserves memberships and repositories.
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None:
            metadata = data.get("user_metadata") or {}
            name = str(metadata.get("full_name") or metadata.get("name") or email.split("@", 1)[0]).strip()[:100]
            user = User(email=email, name=name if len(name) >= 2 else email[:100],
                        password_hash=password_hash(secrets.token_urlsafe(40)), password_set=False,
                        email_verified=True)
            db.add(user)
            db.flush()
        else:
            secured = not email_proven(db, user)
            if secured:  # S-01: the first verified sign-in secures an unproven account
                secure_unproven_account(db, user)
        db.add(ExternalIdentity(provider="supabase", subject=data["id"], user_id=user.id))
    accept_invitations(db, user)
    token, expires = create_session(db, user)
    log(db, None, user.id, "auth.login", "google", True)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Account was updated; please retry sign in") from exc
    return {"user": present(user, db), "token": token, "expires_at": expires.isoformat(), "account_secured": secured}


@router.post("/password/reset")
def reset_password(body: PasswordResetIn, db: Session = Depends(get_db),
                   settings: Settings = Depends(get_settings)):
    # The email link grants a Supabase session; only Supabase's verified email
    # determines which local account may be changed.
    data = verified_user(settings, body.access_token)
    email = data["email"].strip().lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None:
        raise HTTPException(404, "No DevHive password account exists for this email")
    proof_hash = token_hash(body.access_token)
    if db.get(PasswordResetUse, proof_hash):
        raise HTTPException(409, "This recovery link has already been used")
    user.password_hash = password_hash(body.new_password)
    user.password_set = True
    user.email_verified = True  # the recovery link proves control of the mailbox
    user.failed_logins = 0
    user.locked_until = None
    db.execute(delete(SessionToken).where(SessionToken.user_id == user.id))
    db.add(PasswordResetUse(token_hash=proof_hash, user_id=user.id))
    log(db, None, user.id, "auth.password.reset", user.id, True)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "This recovery link has already been used") from exc
    return {"reset": True}


@router.post("/supabase/link")
def link_supabase(body: SupabaseTokenIn, db: Session = Depends(get_db),
                  user: User = Depends(current_user), settings: Settings = Depends(get_settings)):
    data = verified_user(settings, body.access_token)
    if data["email"].strip().lower() != user.email:
        raise HTTPException(403, "Supabase email must match your DevHive account")
    identity = supabase_identity(db, data)
    if identity and identity.user_id != user.id:
        raise HTTPException(409, "Supabase account is linked to someone else")
    if not identity:
        db.add(ExternalIdentity(provider="supabase", subject=data["id"], user_id=user.id))
    user.email_verified = True  # Supabase confirmed this mailbox and the address equals the account's
    accept_invitations(db, user)
    db.commit()
    return {"linked": True}


@router.post("/logout", status_code=204)
def logout(db: Session = Depends(get_db), user: User = Depends(current_user),
           credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    row = db.execute(select(SessionToken).where(SessionToken.token_hash == token_hash(credentials.credentials))).scalar_one_or_none()
    if row:
        db.delete(row)
        db.commit()


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return present(user, db)


def provider_state(db: Session, settings: Settings, user: User, name: str) -> dict:
    provider = PROVIDERS[name]
    personal = db.get(LLMCredential, (user.id, name)) is not None
    # "shared" means the workspace key answers for everyone who has no personal key.
    shared = bool(provider.workspace_key(settings))
    return {"provider": name, "label": provider.label, "model": provider.model(settings),
            "configured": personal, "shared": shared, "active": personal or shared}


def known_provider(name: str) -> str:
    if name not in PROVIDERS:
        raise HTTPException(404, "Unknown AI provider")
    return name


def save_key(db: Session, settings: Settings, user: User, name: str, api_key: str) -> dict:
    # Validate here so a rejected key is never reflected back in a 422 body.
    if not PROVIDERS[name].valid_key(api_key):
        raise HTTPException(422, f"Enter a valid {PROVIDERS[name].label} API key")
    ciphertext = token_cipher(settings.secret).encrypt(api_key.encode()).decode()
    credential = db.get(LLMCredential, (user.id, name))
    if credential is None:
        db.add(LLMCredential(user_id=user.id, provider=name, key_ciphertext=ciphertext))
    else:
        credential.key_ciphertext = ciphertext
        credential.updated_at = now()
    if name == "groq":  # the replaced key must not linger in the old table
        legacy = db.get(UserLLMCredential, user.id)
        if legacy:
            db.delete(legacy)
    log(db, None, user.id, "auth.key.save", name, True)
    db.commit()
    return provider_state(db, settings, user, name)


def delete_key(db: Session, user: User, name: str) -> None:
    for row in (db.get(LLMCredential, (user.id, name)), db.get(UserLLMCredential, user.id) if name == "groq" else None):
        if row:
            db.delete(row)
    log(db, None, user.id, "auth.key.delete", name, True)
    db.commit()


@router.get("/ai")
def ai_settings(user: User = Depends(current_user), db: Session = Depends(get_db),
                settings: Settings = Depends(get_settings)):
    """Every AI provider: which model, whether the person has their own key, and whether a workspace key exists."""
    return {"providers": [provider_state(db, settings, user, name) for name in PROVIDERS]}


@router.get("/llm/{provider}")
def llm_provider_settings(provider: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                          settings: Settings = Depends(get_settings)):
    return provider_state(db, settings, user, known_provider(provider))


@router.put("/llm/{provider}")
def save_llm_provider(provider: str, body: GroqKeyIn, db: Session = Depends(get_db),
                      user: User = Depends(current_user), settings: Settings = Depends(get_settings)):
    return save_key(db, settings, user, known_provider(provider), body.api_key)


@router.delete("/llm/{provider}", status_code=204)
def delete_llm_provider(provider: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    delete_key(db, user, known_provider(provider))


@router.get("/providers")
def providers(settings: Settings = Depends(get_settings)):
    """Public: which sign-in buttons the login page should show. The client id is not a secret."""
    github = bool(settings.github_client_id and settings.github_client_secret)
    return {"github": github, "github_client_id": settings.github_client_id if github else None,
            "google": bool(settings.supabase_url and settings.supabase_publishable_key)}


def sign_in_methods(db: Session, user: User) -> dict[str, bool]:
    """Which ways this person can currently sign in."""
    providers = set(db.execute(select(ExternalIdentity.provider).where(
        ExternalIdentity.user_id == user.id)).scalars())
    return {"password": user.password_set is not False, "github": "github" in providers,
            "google": "supabase" in providers}


def still_signs_in_without(methods: dict[str, bool], name: str) -> bool:
    return any(enabled for key, enabled in methods.items() if key != name)


def github_app(settings: Settings) -> None:
    if not (settings.github_client_id and settings.github_client_secret):
        raise HTTPException(503, "GitHub sign-in is not configured on this server")


def github_account(settings: Settings, body: GitHubCodeIn) -> tuple[str, set[str], dict]:
    """Redeem the callback code and read who authorised. The code only works for our own OAuth app."""
    github_app(settings)
    grant = exchange_code(settings.github_client_id, settings.github_client_secret,
                          body.code, body.code_verifier, body.redirect_uri)
    data = GitHubClient(grant["token"]).identity()
    if not isinstance(data.get("id"), int) or not data.get("login"):
        raise HTTPException(502, "GitHub did not return an account")
    return grant["token"], grant["scopes"], data


def github_identity(db: Session, subject: str) -> ExternalIdentity | None:
    return db.execute(select(ExternalIdentity).where(
        ExternalIdentity.provider == "github", ExternalIdentity.subject == subject)).scalar_one_or_none()


def remember_github(db: Session, settings: Settings, user: User, login: str, token: str | None) -> None:
    profile = db.get(GitHubProfile, user.id)
    if profile:
        profile.login = login
    else:
        db.add(GitHubProfile(user_id=user.id, login=login))
    if token:
        user.github_token_ciphertext = encrypt_github_token(settings.secret, token)


@router.post("/github/signin")
def login_github(body: GitHubCodeIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Sign in or sign up with GitHub. Only GitHub's verified email can match an existing account."""
    token, scopes, data = github_account(settings, body)
    subject = str(data["id"])
    identity = github_identity(db, subject)
    secured = False
    if identity:
        user = db.get(User, identity.user_id)
        if user is None:
            raise HTTPException(409, "This GitHub account is linked to a missing DevHive account")
    else:
        try:
            rows = GitHubClient(token).emails()
        except HTTPException:
            rows = []
        verified = sorted((row for row in rows if row.get("verified") and row.get("email")),
                          key=lambda row: not row.get("primary"))
        if not verified:
            raise HTTPException(422, "GitHub did not share a verified email address. "
                                     "Verify an email on GitHub, then try again.")
        email = verified[0]["email"].strip().lower()
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None:
            name = str(data.get("name") or data["login"]).strip()[:100]
            user = User(email=email, name=name if len(name) >= 2 else email.split("@", 1)[0][:100],
                        password_hash=password_hash(secrets.token_urlsafe(40)), password_set=False,
                        email_verified=True)
            db.add(user)
            db.flush()
        else:
            secured = not email_proven(db, user)
            if secured:  # S-01: the first verified sign-in secures an unproven account (and drops its old GitHub link)
                secure_unproven_account(db, user)
            elif sign_in_methods(db, user)["github"]:
                raise HTTPException(409, "This DevHive account is linked to a different GitHub account")
        db.add(ExternalIdentity(provider="github", subject=subject, user_id=user.id))
    # A token that already carries repository access (granted earlier) keeps the connection fresh.
    remember_github(db, settings, user, data["login"], token if "repo" in scopes else None)
    accept_invitations(db, user)
    session_token, expires = create_session(db, user)
    log(db, None, user.id, "auth.login", "github", True)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Account was updated; please retry sign in") from exc
    return {"user": present(user, db), "token": session_token, "expires_at": expires.isoformat(),
            "account_secured": secured}


@router.post("/github/connect")
def connect_github_oauth(body: GitHubCodeIn, db: Session = Depends(get_db),
                         user: User = Depends(current_user), settings: Settings = Depends(get_settings)):
    """Give DevHive access to the signed-in person's repositories, and link that GitHub account for sign-in."""
    token, scopes, data = github_account(settings, body)
    if "repo" not in scopes:
        raise HTTPException(403, "Repository access was not granted on GitHub")
    subject = str(data["id"])
    owner = github_identity(db, subject)
    if owner and owner.user_id != user.id:
        raise HTTPException(409, "This GitHub account is already connected to another DevHive user")
    for row in db.execute(select(ExternalIdentity).where(
            ExternalIdentity.user_id == user.id, ExternalIdentity.provider == "github")).scalars():
        if row.subject != subject:
            db.delete(row)  # connecting a different GitHub account replaces the previous link
    if not owner:
        db.add(ExternalIdentity(provider="github", subject=subject, user_id=user.id))
    remember_github(db, settings, user, data["login"], token)
    accept_invitations(db, user, by_email=False)  # GitHub just proved this id; the DevHive email is unverified
    log(db, None, user.id, "auth.github.connect", data["login"], True)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "This GitHub account is already connected to another DevHive user") from exc
    return {"connected": True, "github_login": data["login"]}


@router.get("/connections")
def connections(db: Session = Depends(get_db), user: User = Depends(current_user),
                settings: Settings = Depends(get_settings)):
    """Everything the Account settings page shows: how this person signs in and what is connected."""
    methods = sign_in_methods(db, user)
    profile = db.get(GitHubProfile, user.id)
    client_id = settings.github_client_id
    return {
        "name": user.name, "email": user.email,
        "password": {"set": methods["password"]},
        "github": {"available": bool(client_id and settings.github_client_secret),
                   "sign_in": methods["github"], "repository_access": bool(user.github_token_ciphertext),
                   "login": profile.login if profile else None,
                   "can_disconnect": not methods["github"] or still_signs_in_without(methods, "github"),
                   "manage_url": (f"https://github.com/settings/connections/applications/{client_id}"
                                  if client_id else "https://github.com/settings/applications")},
        "google": {"available": bool(settings.supabase_url and settings.supabase_publishable_key),
                   "linked": methods["google"],
                   "can_disconnect": still_signs_in_without(methods, "google")},
    }


@router.delete("/connections/github")
def disconnect_github(db: Session = Depends(get_db), user: User = Depends(current_user),
                      settings: Settings = Depends(get_settings)):
    """Remove GitHub sign-in and repository access, and revoke DevHive's grant at GitHub."""
    methods = sign_in_methods(db, user)
    if methods["github"] and not still_signs_in_without(methods, "github"):
        raise HTTPException(409, "GitHub is your only way to sign in. Set a password or link Google first.")
    revoked = None  # None: there was nothing to revoke, or revoking is not configured
    if user.github_token_ciphertext and settings.github_client_id and settings.github_client_secret:
        try:
            token = decrypt_github_token(settings.secret, user.github_token_ciphertext)
        except HTTPException:
            token = None
        revoked = revoke_grant(settings.github_client_id, settings.github_client_secret, token) if token else False
    user.github_token_ciphertext = None
    profile = db.get(GitHubProfile, user.id)
    if profile:
        db.delete(profile)
    db.execute(delete(ExternalIdentity).where(ExternalIdentity.user_id == user.id,
                                              ExternalIdentity.provider == "github"))
    log(db, None, user.id, "auth.github.disconnect", user.id, True)
    db.commit()
    return {"disconnected": True, "revoked": revoked,
            "manage_url": (f"https://github.com/settings/connections/applications/{settings.github_client_id}"
                           if settings.github_client_id else "https://github.com/settings/applications")}


@router.delete("/connections/google")
def disconnect_google(db: Session = Depends(get_db), user: User = Depends(current_user)):
    methods = sign_in_methods(db, user)
    if methods["google"] and not still_signs_in_without(methods, "google"):
        raise HTTPException(409, "Google is your only way to sign in. Set a password or link GitHub first.")
    db.execute(delete(ExternalIdentity).where(ExternalIdentity.user_id == user.id,
                                              ExternalIdentity.provider == "supabase"))
    log(db, None, user.id, "auth.google.disconnect", user.id, True)
    db.commit()
    return {"disconnected": True}


@router.get("/github/repositories")
def github_repositories(user: User = Depends(current_user), settings: Settings = Depends(get_settings)):
    token = decrypt_github_token(settings.secret, user.github_token_ciphertext)
    return [repo for repo in GitHubClient(token).my_repositories() if repo["can_push"]]
