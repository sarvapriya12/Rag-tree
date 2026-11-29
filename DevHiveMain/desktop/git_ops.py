"""Lightweight Git CLI wrapper for DevHive Desktop Widget."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    """Raised when a local git command returns a non-zero exit status."""


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: str
    additions: int = 0
    deletions: int = 0
    staged: bool = False
    unstaged: bool = False

    def to_api(self) -> dict:
        return {
            "path": self.path,
            "status": self.status,
            "additions": self.additions,
            "deletions": self.deletions,
        }


def run_git(repo_dir: str | Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run git in `repo_dir` without spawning a visible console window on Windows."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )
    if check and proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"git {' '.join(args)} failed").strip()
        raise GitError(msg)
    return proc


def is_git_repo(repo_dir: str | Path) -> bool:
    try:
        out = run_git(repo_dir, ["rev-parse", "--is-inside-work-tree"], check=False)
        return out.returncode == 0 and out.stdout.strip() == "true"
    except OSError:
        return False


def current_branch(repo_dir: str | Path) -> str:
    res = run_git(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    return res.stdout.strip() or "main"


def head_sha(repo_dir: str | Path) -> str | None:
    res = run_git(repo_dir, ["rev-parse", "HEAD"], check=False)
    if res.returncode != 0:
        return None
    sha = res.stdout.strip().lower()
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None


def upstream_ref(repo_dir: str | Path) -> str | None:
    res = run_git(repo_dir, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], check=False)
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else None


def working_changes(repo_dir: str | Path) -> list[ChangedFile]:
    """Return all modified, added, deleted, and untracked files in the working tree."""
    res = run_git(repo_dir, ["status", "--porcelain=v1"])
    files: list[ChangedFile] = []
    for raw in res.stdout.splitlines():
        if len(raw) < 4:
            continue
        x, y = raw[0], raw[1]
        path = raw[3:].split(" -> ")[-1].strip().strip('"')
        staged = x not in (" ", "?")
        unstaged = y != " "
        if x == "?" and y == "?":
            status = "added"
        elif "D" in (x, y):
            status = "deleted"
        elif "A" in (x, y):
            status = "added"
        elif "R" in (x, y):
            status = "renamed"
        else:
            status = "modified"
        files.append(ChangedFile(path=path, status=status, staged=staged, unstaged=unstaged))
    return files


def stage_paths(repo_dir: str | Path, paths: list[str] | None = None) -> str:
    if paths:
        res = run_git(repo_dir, ["add", "--", *paths])
    else:
        res = run_git(repo_dir, ["add", "-A"])
    return (res.stdout or "Staged changes.").strip()


def unstage_paths(repo_dir: str | Path, paths: list[str] | None = None) -> str:
    args = ["reset", "HEAD", "--", *paths] if paths else ["reset", "HEAD"]
    res = run_git(repo_dir, args, check=False)
    return (res.stdout or res.stderr or "Unstaged changes.").strip()


def commit_staged(repo_dir: str | Path, message: str) -> tuple[str, str]:
    clean = message.strip()
    if not clean:
        raise GitError("Commit message cannot be empty.")
    res = run_git(repo_dir, ["commit", "-m", clean])
    sha = head_sha(repo_dir) or ""
    return sha, (res.stdout or "").strip()


def pull_branch(repo_dir: str | Path) -> str:
    res = run_git(repo_dir, ["pull", "--ff-only"])
    return (res.stdout or res.stderr or "Up to date.").strip()


def fetch_remote(repo_dir: str | Path) -> str:
    res = run_git(repo_dir, ["fetch", "--prune"])
    return (res.stdout or res.stderr or "Fetched remote refs.").strip()


def _parse_numstat(numstat_out: str, status_out: str) -> list[ChangedFile]:
    statuses: dict[str, str] = {}
    for line in status_out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            code = parts[0][:1]
            p = parts[-1].strip()
            statuses[p] = {"A": "added", "D": "deleted", "R": "renamed"}.get(code, "modified")
    files: list[ChangedFile] = []
    for line in numstat_out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        adds = int(parts[0]) if parts[0].isdigit() else 0
        dels = int(parts[1]) if parts[1].isdigit() else 0
        p = parts[2].strip()
        files.append(ChangedFile(path=p, status=statuses.get(p, "modified"), additions=adds, deletions=dels))
    return files


def diff_between(repo_dir: str | Path, base_sha: str | None, tip_sha: str) -> dict:
    """Inspect changed files, code snippet, and inline comments between `base_sha` and `tip_sha`."""
    if base_sha:
        rev_range = f"{base_sha}..{tip_sha}"
        numstat = run_git(repo_dir, ["diff", "--numstat", rev_range], check=False).stdout
        name_status = run_git(repo_dir, ["diff", "--name-status", rev_range], check=False).stdout
        patch = run_git(repo_dir, ["diff", "--unified=2", rev_range], check=False).stdout
        log_out = run_git(
            repo_dir,
            ["log", "--format=%H%x1f%s%x1f%an%x1f%aI", rev_range],
            check=False,
        ).stdout
    else:
        numstat = run_git(repo_dir, ["show", "--numstat", "--format=", tip_sha], check=False).stdout
        name_status = run_git(repo_dir, ["show", "--name-status", "--format=", tip_sha], check=False).stdout
        patch = run_git(repo_dir, ["show", "--unified=2", "--format=", tip_sha], check=False).stdout
        log_out = run_git(
            repo_dir,
            ["show", "-s", "--format=%H%x1f%s%x1f%an%x1f%aI", tip_sha],
            check=False,
        ).stdout

    files = _parse_numstat(numstat, name_status)
    commits: list[dict] = []
    for line in log_out.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4 and re.fullmatch(r"[0-9a-fA-F]{40}", parts[0]):
            commits.append({
                "sha": parts[0].lower(),
                "message": parts[1],
                "author": parts[2],
                "committed_at": parts[3],
                "files": [f.to_api() for f in files],
            })

    added_lines: list[str] = []
    comments: list[str] = []
    for line in patch.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            text = line[1:]
            added_lines.append(text)
            stripped = text.strip()
            if stripped.startswith(("#", "//", "/*", "*", '"""', "'''")):
                comments.append(stripped)

    return {
        "files_changed": [f.to_api() for f in files],
        "commits": commits,
        "commit_shas": [c["sha"] for c in commits] or [tip_sha],
        "code_excerpt": "\n".join(added_lines[:40])[:6000],
        "comments_excerpt": "\n".join(dict.fromkeys(comments))[:3000],
    }


def pending_push_bundle(repo_dir: str | Path) -> dict:
    """Inspect commits queued for push (or HEAD if already pushed/initial)."""
    tip = head_sha(repo_dir)
    if not tip:
        return {"head_sha": None, "base_sha": None, "commit_shas": [], "commits": [], "files_changed": [], "code_excerpt": "", "comments_excerpt": ""}
    up = upstream_ref(repo_dir)
    base: str | None = None
    if up:
        res = run_git(repo_dir, ["rev-parse", up], check=False)
        if res.returncode == 0 and re.fullmatch(r"[0-9a-fA-F]{40}", res.stdout.strip()):
            cand = res.stdout.strip().lower()
            if cand != tip:
                base = cand
    if base is None:
        parent = run_git(repo_dir, ["rev-parse", f"{tip}^"], check=False)
        if parent.returncode == 0 and re.fullmatch(r"[0-9a-fA-F]{40}", parent.stdout.strip()):
            base = parent.stdout.strip().lower()
    info = diff_between(repo_dir, base, tip)
    return {"head_sha": tip, "base_sha": base, **info}


def push_branch(repo_dir: str | Path, branch: str | None = None) -> dict:
    """Collect commit/file metadata before pushing, then execute `git push`."""
    target_branch = branch or current_branch(repo_dir)
    bundle = pending_push_bundle(repo_dir)
    if not bundle["head_sha"]:
        raise GitError("Cannot push: repository has no commits yet.")
    up = upstream_ref(repo_dir)
    args = ["push"] if up else ["push", "-u", "origin", target_branch]
    res = run_git(repo_dir, args)
    out = "\n".join(p for p in (res.stdout.strip(), res.stderr.strip()) if p) or "Pushed cleanly."
    return {"branch": target_branch, "output": out, **bundle}
