from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from .database import Base


def uid() -> str:
    return str(uuid4())


def now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(Text)
    # False for accounts created through GitHub or Google: their stored password is random and unknown.
    # NULL (rows from before this column) counts as a usable password.
    password_set: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # True once the email address was proven (a verified GitHub or Google sign-in, a Supabase link, or a recovery
    # link). NULL on older rows: see routes/auth.email_proven.
    email_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    github_token_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UserLLMCredential(Base):
    __tablename__ = "user_llm_credentials"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), default="groq")
    key_ciphertext: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LLMCredential(Base):
    """A person's own key for one AI provider. Replaces UserLLMCredential, which only held a Groq key
    (old rows are still read, and removed when the key is replaced or deleted)."""
    __tablename__ = "llm_credentials"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    key_ciphertext: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LLMUsage(Base):
    """Tokens and calls a workspace used with one provider on one UTC day."""
    __tablename__ = "llm_usage"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)


class AnswerCache(Base):
    """A finished model answer, reused for the same question on the same commit, scope, depth and rights."""
    __tablename__ = "answer_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    branch: Mapped[str] = mapped_column(String(200))
    head_sha: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GitHubProfile(Base):
    __tablename__ = "github_profiles"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    login: Mapped[str] = mapped_column(String(100))


class ExternalIdentity(Base):
    __tablename__ = "external_identities"
    __table_args__ = (UniqueConstraint("provider", "subject"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(30))
    subject: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class SessionToken(Base):
    __tablename__ = "session_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PasswordResetUse(Base):
    __tablename__ = "password_reset_uses"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(120))
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    color: Mapped[str] = mapped_column(String(7), default="#64748b")
    permissions: Mapped[int] = mapped_column(Integer, default=0)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Membership(Base):
    __tablename__ = "memberships"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # True when this person sees only the repositories listed in MemberRepoAccess. A flag, not "has rows",
    # so deleting their last allowed repository leaves them with nothing instead of everything.
    repo_limited: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class MemberRepoAccess(Base):
    __tablename__ = "member_repo_access"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)


class GitHubInvite(Base):
    """A place held for a GitHub account that has no DevHive account yet. It is claimed, by GitHub's numeric
    id (which survives a rename), when that account signs in or connects with GitHub."""
    __tablename__ = "github_invites"
    __table_args__ = (UniqueConstraint("project_id", "github_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    github_id: Mapped[str] = mapped_column(String(20), index=True)
    login: Mapped[str] = mapped_column(String(100))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"))
    repository_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # null = every repository
    invited_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Invitation(Base):
    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("project_id", "email"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"))
    invited_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    repository_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # null = every repository


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("project_id", "github_owner", "github_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    github_owner: Mapped[str] = mapped_column(String(100))
    github_name: Mapped[str] = mapped_column(String(100))
    html_url: Mapped[str] = mapped_column(String(400))
    default_branch: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ReadOnlyRepository(Base):
    __tablename__ = "read_only_repositories"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    public: Mapped[bool] = mapped_column(Boolean, default=False)


class BranchOverride(Base):
    __tablename__ = "branch_overrides"
    __table_args__ = (UniqueConstraint("project_id", "role_id", "pattern"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"))
    pattern: Mapped[str] = mapped_column(String(200))
    allow_bits: Mapped[int] = mapped_column(Integer, default=0)
    deny_bits: Mapped[int] = mapped_column(Integer, default=0)


class CommitRecord(Base):
    __tablename__ = "commit_records"
    __table_args__ = (UniqueConstraint("repository_id", "branch", "sha"), Index("ix_commit_repo_branch", "repository_id", "branch"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    sha: Mapped[str] = mapped_column(String(40))
    parent_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    author: Mapped[str] = mapped_column(String(200))
    committed_at: Mapped[str | None] = mapped_column(String(50), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    files_json: Mapped[str] = mapped_column(Text)
    diff_summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TCCRecord(Base):
    __tablename__ = "tcc_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    commit_id: Mapped[str] = mapped_column(ForeignKey("commit_records.id", ondelete="CASCADE"), unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    thought: Mapped[str] = mapped_column(Text)
    change_summary: Mapped[str] = mapped_column(Text)
    comment: Mapped[str] = mapped_column(Text)
    code: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    business_before: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_after: Mapped[str | None] = mapped_column(Text, nullable=True)
    files_changed_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    covered_shas_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_range: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str | None] = mapped_column(String(40), nullable=True, default="api")
    dev_push_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repo_push_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CCTBPolicy(Base):
    """Per-workspace (or repository) push cadence thresholds and default CCTB field values."""
    __tablename__ = "cctb_policies"
    __table_args__ = (UniqueConstraint("project_id", "repository_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str | None] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=True)
    dev_push_threshold: Mapped[int] = mapped_column(Integer, default=3)
    repo_push_threshold: Mapped[int] = mapped_column(Integer, default=5)
    enforcement_mode: Mapped[str] = mapped_column(String(20), default="soft_gate")
    allow_web_create: Mapped[bool] = mapped_column(Boolean, default=False)
    default_thought: Mapped[str] = mapped_column(Text, default="")
    default_code: Mapped[str] = mapped_column(Text, default="")
    default_business_before: Mapped[str] = mapped_column(
        Text, default="Baseline behavior prior to the recent push cadence."
    )
    default_business_after: Mapped[str] = mapped_column(
        Text, default="Preserves reliability and developer maintainability after push."
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PushEvent(Base):
    """Recorded developer/GitHub push used to drive CCTB push-threshold cadence."""
    __tablename__ = "push_events"
    __table_args__ = (Index("ix_push_repo_branch", "repository_id", "branch"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    branch: Mapped[str] = mapped_column(String(200))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    head_sha: Mapped[str] = mapped_column(String(40))
    base_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    commit_shas_json: Mapped[str] = mapped_column(Text, default="[]")
    files_changed_json: Mapped[str] = mapped_column(Text, default="[]")
    commit_count: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(String(40), default="desktop_widget")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CCTBRevision(Base):
    """Immutable audit trail preserving what was originally written in CCTB and subsequent edits."""
    __tablename__ = "cctb_revisions"
    __table_args__ = (UniqueConstraint("tcc_record_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    tcc_record_id: Mapped[str] = mapped_column(ForeignKey("tcc_records.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    edited_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(40), default="desktop_widget")
    thought: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text, default="")
    comment: Mapped[str] = mapped_column(Text, default="")
    change_summary: Mapped[str] = mapped_column(Text, default="")
    files_changed_json: Mapped[str] = mapped_column(Text, default="[]")
    business_before: Mapped[str] = mapped_column(Text, default="")
    business_after: Mapped[str] = mapped_column(Text, default="")
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MemoryChunk(Base):
    __tablename__ = "memory_chunks"
    __table_args__ = (UniqueConstraint("commit_id", "kind"), Index("ix_memory_repo_branch", "repository_id", "branch"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    commit_id: Mapped[str] = mapped_column(ForeignKey("commit_records.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    embedding_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FileChunk(Base):
    __tablename__ = "file_chunks"
    __table_args__ = (Index("ix_file_repo_branch", "repository_id", "branch"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    head_sha: Mapped[str] = mapped_column(String(40))
    path: Mapped[str] = mapped_column(String(500))
    segment: Mapped[int] = mapped_column(Integer)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    symbol: Mapped[str | None] = mapped_column(String(200), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    embedding_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # The line of context (what the file is for) embedded with the code; empty when the file says nothing.
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Only a licence banner or import lines: ranked lower and never chosen to represent a folder.
    boilerplate: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class Symbol(Base):
    """A named definition (function, class, heading) and its line range, for exact "where is X" lookups."""
    __tablename__ = "symbols"
    __table_args__ = (Index("ix_symbol_lookup", "repository_id", "branch", "short"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(500))
    name: Mapped[str] = mapped_column(String(200))
    short: Mapped[str] = mapped_column(String(200))  # lower-cased last part of the name: "Store.load" -> "load"
    kind: Mapped[str] = mapped_column(String(10))
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)


class FileMeta(Base):
    """What the index knows about a whole file: how central it is and what it is for."""
    __tablename__ = "file_meta"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    path: Mapped[str] = mapped_column(String(500), primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(40))
    importance: Mapped[float] = mapped_column(Float, default=0.3)
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_source: Mapped[str] = mapped_column(String(12), default="extractive")  # "extractive" or "ai"
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FolderSummary(Base):
    __tablename__ = "folder_summaries"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    folder: Mapped[str] = mapped_column(String(500), primary_key=True)
    summary: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(12), default="extractive")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RepoGuide(Base):
    """A short overview of a branch and the files to read first."""
    __tablename__ = "repo_guides"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    overview: Mapped[str] = mapped_column(Text)
    reading_json: Mapped[str] = mapped_column(Text)  # [{"path", "reason"}]
    source: Mapped[str] = mapped_column(String(12), default="extractive")
    head_sha: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FileDependency(Base):
    __tablename__ = "file_dependencies"
    __table_args__ = (UniqueConstraint("repository_id", "branch", "source_path", "target_path"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    branch: Mapped[str] = mapped_column(String(200))
    source_path: Mapped[str] = mapped_column(String(500))
    target_path: Mapped[str] = mapped_column(String(500))


class BranchGraphState(Base):
    __tablename__ = "branch_graph_states"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    head_sha: Mapped[str] = mapped_column(String(40))
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FileReviewNote(Base):
    __tablename__ = "file_review_notes"
    __table_args__ = (Index("ix_review_repo_branch_path", "repository_id", "branch", "path"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(500))
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BranchSnapshot(Base):
    __tablename__ = "branch_snapshots"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    head_sha: Mapped[str] = mapped_column(String(40))
    indexed_files: Mapped[int] = mapped_column(Integer)
    file_chunks: Mapped[int] = mapped_column(Integer)
    partial: Mapped[bool] = mapped_column(Boolean)
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BranchEmbeddingState(Base):
    __tablename__ = "branch_embedding_states"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    profile: Mapped[str] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WeeklySyncRun(Base):
    __tablename__ = "weekly_sync_runs"
    week: Mapped[str] = mapped_column(String(10), primary_key=True)
    lease_owner: Mapped[str] = mapped_column(String(36))
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    branches_completed: Mapped[int] = mapped_column(Integer, default=0)
    branches_failed: Mapped[int] = mapped_column(Integer, default=0)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    repository_id: Mapped[str | None] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), nullable=True, index=True)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(250))
    allowed: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BranchSyncStatus(Base):
    """The last sync of one branch: running or finished, what it read, and how much of the branch it covered."""
    __tablename__ = "branch_sync_status"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    branch: Mapped[str] = mapped_column(String(200), primary_key=True)
    state: Mapped[str] = mapped_column(String(12), default="idle")            # running | done | failed
    trigger: Mapped[str | None] = mapped_column(String(12), nullable=True)    # manual | weekly
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    head_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    indexed_files: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eligible_files: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_cap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_chunks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    partial: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    partial_reasons: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class QuestionLog(Base):
    """One question someone asked: what, how it was answered and how it was found. Only its author sees it."""
    __tablename__ = "question_log"
    __table_args__ = (Index("ix_question_repo_branch_user", "repository_id", "branch", "user_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    branch: Mapped[str] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text)
    depth: Mapped[str] = mapped_column(String(12))
    scope_json: Mapped[str] = mapped_column(Text, default="[]")
    intent: Mapped[str] = mapped_column(String(20))
    routed: Mapped[str] = mapped_column(String(20))         # ai | show | history | cache | none
    llm_status: Mapped[str] = mapped_column(String(30))
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1 or -1
    intent_model: Mapped[str | None] = mapped_column(String(20), nullable=True)
    intent_model_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    trace_json: Mapped[str] = mapped_column(Text, default="{}")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class WorkspaceSettings(Base):
    """Per-workspace choices. No row means the defaults: outside AI allowed for answers and for summaries."""
    __tablename__ = "workspace_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    remote_answers: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_summaries: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ExplainRun(Base):
    """One durable "explain this code" run: a question about related files, or a walkthrough of a scope.

    A worker thread claims it with a lease and works through its parts, saving each as it finishes, so a
    restart resumes where it stopped (explain_runs.py, explain_worker.py). Question runs are visible to their
    author only; walkthroughs to anyone who may read the branch."""
    __tablename__ = "explain_runs"
    __table_args__ = (Index("ix_explain_status_due", "status", "not_before"),
                      Index("ix_explain_repo_branch_user", "repository_id", "branch", "user_id", "created_at"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    branch: Mapped[str] = mapped_column(String(200))
    head_sha: Mapped[str] = mapped_column(String(64))
    index_profile: Mapped[str] = mapped_column(String(300), default="")
    # What was asked.
    mode: Mapped[str] = mapped_column(String(12))                      # question | walkthrough
    question: Mapped[str] = mapped_column(Text, default="")
    scope_json: Mapped[str] = mapped_column(Text, default="[]")
    max_files: Mapped[int] = mapped_column(Integer, default=0)
    rights_bits: Mapped[int] = mapped_column(Integer, default=0)       # the asker's rights when it began
    priority: Mapped[int] = mapped_column(Integer, default=0)          # 0 question, 1 walkthrough
    # Where it is. status: queued planning running synthesizing waiting paused done partial failed cancelled.
    status: Mapped[str] = mapped_column(String(16), default="queued")
    status_reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    wait_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    not_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    parts_total: Mapped[int] = mapped_column(Integer, default=0)
    parts_done: Mapped[int] = mapped_column(Integer, default=0)
    parts_failed: Mapped[int] = mapped_column(Integer, default=0)
    files_total: Mapped[int] = mapped_column(Integer, default=0)
    files_done: Mapped[int] = mapped_column(Integer, default=0)
    files_reused: Mapped[int] = mapped_column(Integer, default=0)
    files_failed: Mapped[int] = mapped_column(Integer, default=0)
    files_skipped: Mapped[int] = mapped_column(Integer, default=0)
    # What planning produced. The overview is frozen so a resumed run sends the same context.
    estimate_json: Mapped[str] = mapped_column(Text, default="{}")
    selection_json: Mapped[str] = mapped_column(Text, default="{}")
    overview_text: Mapped[str] = mapped_column(Text, default="")
    # The result.
    answer: Mapped[str] = mapped_column(Text, default="")
    answer_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # The worker lease: whoever holds it until `lease_until` is the only one writing.
    lease_owner: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resumes: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    rev: Mapped[int] = mapped_column(Integer, default=0)               # bumped on every worker commit
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ExplainPart(Base):
    """One model call of a run, so a run can stop between any two of them and carry on."""
    __tablename__ = "explain_parts"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("explain_runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))                      # files | segment | reduce
    level: Mapped[int] = mapped_column(Integer, default=0)             # 0 for file steps; 1, 2, ... for reduce steps
    group_key: Mapped[str] = mapped_column(String(500), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    items_json: Mapped[str] = mapped_column(Text, default="[]")        # [{path, start, end}], or a reduce step's inputs
    segment_index: Mapped[int] = mapped_column(Integer, default=0)
    segment_count: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending running done failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(40), nullable=True)  # a status word only, never a reply body
    rev: Mapped[int] = mapped_column(Integer, default=0)               # the run's rev when this part last changed


class ExplainRunFile(Base):
    """One file of a run: why it was chosen, which step reads it and what was written about it."""
    __tablename__ = "explain_run_files"
    __table_args__ = (UniqueConstraint("run_id", "label"),)
    run_id: Mapped[str] = mapped_column(ForeignKey("explain_runs.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str] = mapped_column(String(500), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    group_key: Mapped[str] = mapped_column(String(500), default="")
    label: Mapped[str] = mapped_column(String(12))                     # S1, S2, ...: the label the final text cites
    content_hash: Mapped[str] = mapped_column(String(40), default="")
    lines: Mapped[int] = mapped_column(Integer, default=0)
    role: Mapped[str] = mapped_column(String(10), default="scope")     # seed | neighbour | scope
    reason: Mapped[str] = mapped_column(String(300), default="")
    part_id: Mapped[int | None] = mapped_column(ForeignKey("explain_parts.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending done reused failed skipped
    source: Mapped[str | None] = mapped_column(String(10), nullable=True)  # model | cache
    skip_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    rev: Mapped[int] = mapped_column(Integer, default=0)


class FileExplanation(Base):
    """A saved explanation of one version of one file, reused by later walkthroughs of the same repository."""
    __tablename__ = "file_explanations"
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str] = mapped_column(String(500), primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(40), primary_key=True)
    prompt_version: Mapped[str] = mapped_column(String(12), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
