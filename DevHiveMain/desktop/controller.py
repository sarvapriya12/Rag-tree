"""Headless controller coordinating interactive Git actions, push thresholds, and mandatory CCTB validation."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from . import git_ops
from .client import DesktopApiClient


MIN_THOUGHT_CHARS = 10


class ValidationError(ValueError):
    """Raised when mandatory Code/File Changes or Thoughts fields fail validation."""


@dataclass
class WidgetSnapshot:
    branch: str = "main"
    head_sha: str | None = None
    working_files: list[git_ops.ChangedFile] = field(default_factory=list)
    dev_pushes: int = 0
    repo_pushes: int = 0
    dev_push_threshold: int = 3
    repo_push_threshold: int = 5
    enforcement_mode: str = "soft_gate"
    cctb_required: bool = False
    trigger_reasons: list[str] = field(default_factory=list)
    pending_files: list[dict[str, Any]] = field(default_factory=list)
    pending_shas: list[str] = field(default_factory=list)
    pending_head_sha: str | None = None
    pending_base_sha: str | None = None
    defaults: dict[str, str] = field(default_factory=dict)
    code_excerpt: str = ""
    comments_excerpt: str = ""


class DesktopController:
    """Core logic decoupled from tkinter so Git workflows, thresholds, and CCTB rules are cleanly testable."""

    def __init__(self, api: DesktopApiClient) -> None:
        self.api = api
        self.snapshot = WidgetSnapshot()

    def refresh(self, repo_dir: str | Path, repo_id: str) -> WidgetSnapshot:
        branch = git_ops.current_branch(repo_dir)
        head = git_ops.head_sha(repo_dir)
        working = git_ops.working_changes(repo_dir)
        status = self.api.get_cctb_status(repo_id, branch=branch) if repo_id and self.api.token else {}

        pending_files = list(status.get("pending_files") or [])
        pending_head = status.get("head_sha") or head
        pending_base = status.get("base_sha")

        code_excerpt = ""
        comments_excerpt = ""
        if pending_head and git_ops.is_git_repo(repo_dir):
            diff = git_ops.diff_between(repo_dir, pending_base, pending_head)
            if not pending_files:
                pending_files = diff["files_changed"]
            code_excerpt = diff["code_excerpt"]
            comments_excerpt = diff["comments_excerpt"]

        self.snapshot = WidgetSnapshot(
            branch=branch,
            head_sha=head,
            working_files=working,
            dev_pushes=int(status.get("dev_pushes", 0)),
            repo_pushes=int(status.get("repo_pushes", 0)),
            dev_push_threshold=int(status.get("dev_push_threshold", 3)),
            repo_push_threshold=int(status.get("repo_push_threshold", 5)),
            enforcement_mode=str(status.get("enforcement_mode", "soft_gate")),
            cctb_required=bool(status.get("cctb_required", False)),
            trigger_reasons=list(status.get("trigger_reasons") or []),
            pending_files=pending_files,
            pending_shas=list(status.get("pending_shas") or ([head] if head else [])),
            pending_head_sha=pending_head,
            pending_base_sha=pending_base,
            defaults=dict(status.get("defaults") or {}),
            code_excerpt=code_excerpt,
            comments_excerpt=comments_excerpt,
        )
        return self.snapshot

    def stage(self, repo_dir: str | Path, paths: list[str] | None = None) -> str:
        return git_ops.stage_paths(repo_dir, paths)

    def unstage(self, repo_dir: str | Path, paths: list[str] | None = None) -> str:
        return git_ops.unstage_paths(repo_dir, paths)

    def commit(self, repo_dir: str | Path, message: str) -> tuple[str, str]:
        return git_ops.commit_staged(repo_dir, message)

    def pull(self, repo_dir: str | Path) -> str:
        return git_ops.pull_branch(repo_dir)

    def push(self, repo_dir: str | Path, repo_id: str) -> dict[str, Any]:
        """Push commits, log push cadence against thresholds, and signal if CCTB capture must open."""
        branch = git_ops.current_branch(repo_dir)
        pre_status = self.api.get_cctb_status(repo_id, branch=branch)
        if pre_status.get("enforcement_mode") == "strict_gate" and pre_status.get("cctb_required"):
            self.refresh(repo_dir, repo_id)
            return {"blocked": True, "cctb_required": True, "status": pre_status, "output": "Push held: mandatory CCTB threshold reached."}

        pushed = git_ops.push_branch(repo_dir, branch=branch)
        report = self.api.report_push(
            repo_id,
            {
                "branch": pushed["branch"],
                "head_sha": pushed["head_sha"],
                "base_sha": pushed["base_sha"],
                "commit_shas": pushed["commit_shas"],
                "files_changed": pushed["files_changed"],
                "commits": pushed["commits"],
                "source": "desktop_widget",
            },
        )
        self.refresh(repo_dir, repo_id)
        return {"blocked": False, "cctb_required": bool(report.get("cctb_required")), "status": report, "output": pushed["output"]}

    @staticmethod
    def validate_cctb_inputs(
        *,
        files_changed: list[dict[str, Any]],
        thought: str,
        business_before: str,
        business_after: str,
        defaults: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Validate mandatory Code/File Changes and Thoughts fields, applying workspace defaults to Business Effect."""
        cleaned_files = [
            {
                "path": str(f["path"]).strip(),
                "status": str(f.get("status") or "modified"),
                "additions": int(f.get("additions", 0) or 0),
                "deletions": int(f.get("deletions", 0) or 0),
            }
            for f in files_changed
            if str(f.get("path", "")).strip()
        ]
        if not cleaned_files:
            raise ValidationError("Code & File Changes is mandatory: at least one changed Git file must be tracked.")
        clean_thought = thought.strip()
        if len(clean_thought) < MIN_THOUGHT_CHARS:
            raise ValidationError(
                f"Thoughts (why this code was written) is mandatory (enter at least {MIN_THOUGHT_CHARS} characters)."
            )
        defs = defaults or {}
        b_before = business_before.strip() or defs.get("business_before", "").strip()
        b_after = business_after.strip() or defs.get("business_after", "").strip()
        return {
            "files_changed": cleaned_files,
            "thought": clean_thought,
            "business_before": b_before,
            "business_after": b_after,
        }

    def submit_cctb(
        self,
        repo_dir: str | Path,
        repo_id: str,
        *,
        files_changed: list[dict[str, Any]],
        thought: str,
        code: str = "",
        comment: str = "",
        business_before: str = "",
        business_after: str = "",
    ) -> dict[str, Any]:
        snap = self.snapshot
        validated = self.validate_cctb_inputs(
            files_changed=files_changed or snap.pending_files,
            thought=thought,
            business_before=business_before,
            business_after=business_after,
            defaults=snap.defaults,
        )
        sha = snap.pending_head_sha or snap.head_sha or git_ops.head_sha(repo_dir)
        if not sha:
            raise ValidationError("No commit SHA available to attach CCTB.")
        commit_range = f"{snap.pending_base_sha[:9]}..{sha[:9]}" if snap.pending_base_sha else sha[:9]
        res = self.api.submit_cctb(
            repo_id,
            {
                "branch": snap.branch,
                "sha": sha,
                "thought": validated["thought"],
                "code": (code or snap.code_excerpt).strip(),
                "comment": (comment or snap.comments_excerpt).strip(),
                "change_summary": f"{len(validated['files_changed'])} changed files across {commit_range}",
                "business_before": validated["business_before"],
                "business_after": validated["business_after"],
                "file_path": validated["files_changed"][0]["path"],
                "files_changed": validated["files_changed"],
                "covered_shas": snap.pending_shas or [sha],
                "commit_range": commit_range,
                "source": "desktop_widget",
            },
        )
        self.refresh(repo_dir, repo_id)
        return res
