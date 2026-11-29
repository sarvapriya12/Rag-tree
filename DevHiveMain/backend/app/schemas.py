from typing import Annotated, Literal
from pydantic import BaseModel, Field


class RegisterIn(BaseModel):
    email: str = Field(min_length=5, max_length=320, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=12, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class GitHubCodeIn(BaseModel):
    """The one-time code GitHub returned to the callback, redeemed here with the PKCE verifier."""
    code: str = Field(min_length=10, max_length=200, pattern=r"^[A-Za-z0-9_.-]+$")
    code_verifier: str = Field(min_length=43, max_length=128, pattern=r"^[A-Za-z0-9_.~-]+$")
    redirect_uri: str = Field(min_length=10, max_length=300)


class GroqKeyIn(BaseModel):
    # Validate in the route so rejected keys are not reflected in a 422 body.
    api_key: str


class SupabaseTokenIn(BaseModel):
    access_token: str = Field(min_length=20, max_length=10000)


class PasswordResetIn(SupabaseTokenIn):
    new_password: str = Field(min_length=12, max_length=200)


class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    color: str = Field(default="#64748b", pattern=r"^#[0-9A-Fa-f]{6}$")
    permissions: list[str]
    position: int = Field(default=10, ge=0, le=1000)


class PersonIn(BaseModel):
    """Add someone to a workspace by GitHub username or by email (exactly one), with a role. `repository_ids`
    limits them to those repositories; leave it out for all of them."""
    github_login: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, min_length=5, max_length=320, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    role_id: str
    repository_ids: list[str] | None = Field(default=None, max_length=100)


class PersonUpdateIn(BaseModel):
    role_id: str | None = None
    repository_ids: list[str] | None = Field(default=None, max_length=100)
    all_repositories: bool = False  # lift an existing repository limit


class BranchOverrideIn(BaseModel):
    role_id: str
    pattern: str = Field(min_length=1, max_length=200)
    allow: list[str] = []
    deny: list[str] = []


class RepositoryIn(BaseModel):
    github_owner: str
    github_name: str


class RepositoryUrlIn(BaseModel):
    url: str = Field(min_length=20, max_length=500)


class CCTBFileChangeIn(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    status: str = Field(default="modified", max_length=32)
    additions: int = Field(default=0, ge=0)
    deletions: int = Field(default=0, ge=0)


class TCCIn(BaseModel):
    branch: str = Field(min_length=1, max_length=200)
    sha: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    thought: str = Field(min_length=1, max_length=5000)
    change_summary: str = Field(default="", max_length=5000)
    comment: str = Field(default="", max_length=5000)
    code: str = Field(default="", max_length=8000)
    business_before: str = Field(default="", max_length=3000)
    business_after: str = Field(default="", max_length=3000)
    file_path: str | None = Field(default=None, max_length=500)
    files_changed: list[CCTBFileChangeIn] = Field(default_factory=list, max_length=300)
    covered_shas: list[str] = Field(default_factory=list, max_length=200)
    commit_range: str | None = Field(default=None, max_length=100)
    source: str = Field(default="api", max_length=40)


class TCCUpdateIn(BaseModel):
    thought: str = Field(min_length=1, max_length=5000)
    code: str = Field(default="", max_length=8000)
    change_summary: str = Field(default="", max_length=5000)
    comment: str = Field(default="", max_length=5000)
    business_before: str = Field(default="", max_length=3000)
    business_after: str = Field(default="", max_length=3000)
    file_path: str | None = Field(default=None, max_length=500)
    source: str = Field(default="web_edit", max_length=40)


class PushCommitIn(BaseModel):
    sha: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    message: str = Field(default="", max_length=2000)
    author: str = Field(default="", max_length=200)
    committed_at: str | None = Field(default=None, max_length=50)
    files: list[CCTBFileChangeIn] = Field(default_factory=list, max_length=200)


class PushReportIn(BaseModel):
    branch: str = Field(min_length=1, max_length=200)
    head_sha: str = Field(pattern=r"^[0-9a-fA-F]{40}$")
    base_sha: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{40}$")
    commit_shas: list[str] = Field(default_factory=list, max_length=200)
    files_changed: list[CCTBFileChangeIn] = Field(default_factory=list, max_length=300)
    commits: list[PushCommitIn] = Field(default_factory=list, max_length=100)
    source: str = Field(default="desktop_widget", max_length=40)


class CCTBPolicyIn(BaseModel):
    dev_push_threshold: int = Field(default=3, ge=1, le=50)
    repo_push_threshold: int = Field(default=5, ge=1, le=100)
    enforcement_mode: Literal["soft_gate", "strict_gate"] = "soft_gate"
    allow_web_create: bool = False
    default_thought: str = Field(default="", max_length=2000)
    default_code: str = Field(default="", max_length=4000)
    default_business_before: str = Field(
        default="Baseline behavior prior to the recent push cadence.", max_length=2000
    )
    default_business_after: str = Field(
        default="Preserves reliability and developer maintainability after push.", max_length=2000
    )


class RatingIn(BaseModel):
    rating: Literal[-1, 0, 1]  # 0 clears the rating


class AiPolicyIn(BaseModel):
    remote_answers: bool
    remote_summaries: bool


class ProjectRenameIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


AnswerStyle = Literal["explain", "structured", "general"]


class TurnIn(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=1500)


class ChatIn(BaseModel):
    message: str = Field(min_length=2, max_length=300)
    branch: str | None = Field(default=None, max_length=200)
    path: str | None = Field(default=None, max_length=500)  # deprecated: same as scope=[path]
    # Folders and files the question may use; empty means the whole repository.
    scope: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=50)
    depth: Literal["low", "medium", "high", "very_high"] = "medium"
    style: AnswerStyle = "explain"
    # Optional recent Q&A turns for conversational follow-ups.
    history: list[TurnIn] = Field(default_factory=list, max_length=4)
    # Files the previous answer used. They only help resolve "it" / "its code"; they never widen the scope.
    context: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=8)


class ExplainIn(BaseModel):
    """Start or estimate an explain run. A question makes it a question run; without one it is a walkthrough."""
    branch: str | None = Field(default=None, max_length=200)
    scope: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=50)
    question: str = Field(default="", max_length=300)
    max_files: int | None = Field(default=None, ge=1, le=300)
    context: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=8)
    fresh: bool = False  # start a new run even when an identical finished one exists
    style: AnswerStyle = "explain"


class ExplainResumeIn(BaseModel):
    replan: bool = False  # plan again on the new commit (what is unchanged is reused)


class FileReviewNoteIn(BaseModel):
    branch: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=2, max_length=5000)


class FileReviewNoteUpdateIn(BaseModel):
    body: str = Field(min_length=2, max_length=5000)
