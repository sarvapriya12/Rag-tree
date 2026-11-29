"""What the index knows about whole files and folders: importance, purpose, summaries, a reading guide.

Two layers. The first is built from the code itself on every sync, costs nothing and is always present:
how central each file is, what it says about itself (leading docstring or comment), and a summary of each
folder and of the repository made from those. The second is optional: when a provider key exists, a
background pass rewrites the most important summaries in plain language. Unchanged files keep their AI
summary (keyed by content hash), so a re-sync spends nothing on code that did not change.
"""

import logging
import re
from threading import Lock, Thread
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from . import usage as usage_meter
from .config import Settings
from .models import FileChunk, FileMeta, FolderSummary, Repository, RepoGuide, User, now
from .providers import SECRET_VALUE
from .router import Plan, workspace_policy

import json

ENTRY_NAMES = {"main", "index", "app", "server", "program", "application", "manage", "__main__", "cli", "run"}
HEADER_SUFFIXES = (".h", ".hh", ".hpp", ".hxx")
READING_ORDER = 6
FOLDER_SUMMARY_CHARS = 320
FILE_SNIPPET_CHARS = 700
BATCH_CHARS = 6000
BATCH_FILES = 8
_RUNNING: set[tuple[str, str]] = set()
_RUNNING_LOCK = Lock()


def file_importance(path: str, line_count: int, importers: int, tier: int) -> float:
    """0..1: how likely this file is where the real work happens.

    Raised when the file is named for its folder ("cartoon.cpp" in "...Cartoonifier"), is an entry point, or
    is included/imported by other files. Lowered for tests, documents, headers and near-empty files.
    """
    parts = path.lower().split("/")
    stem = parts[-1].rsplit(".", 1)[0]
    parent = parts[-2] if len(parts) > 1 else ""
    score = 0.3
    if len(stem) >= 3 and parent and (stem in parent or parent in stem):
        score += 0.3
    if stem in ENTRY_NAMES:
        score += 0.25
    if not path.lower().endswith(HEADER_SUFFIXES):  # a header is included by its own source file: that says nothing
        score += min(0.3, 0.1 * importers)
    if tier == 2:
        score -= 0.2
    elif tier == 1:
        score -= 0.1
    if path.lower().endswith(HEADER_SUFFIXES):
        score -= 0.05
    if line_count < 5:
        score -= 0.2
    return round(max(0.0, min(1.0, score)), 3)


def extractive_file_summary(purpose: str | None, names: list[str]) -> str:
    parts = []
    if purpose:
        parts.append(purpose.rstrip(".") + ".")
    unique = list(dict.fromkeys(name for name in names if name))[:6]
    if unique:
        parts.append("Defines " + ", ".join(unique) + ".")
    return " ".join(parts)


def _first_sentence(text: str, limit: int = 140) -> str:
    return re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0][:limit]


def _folders(path: str) -> list[str]:
    """The directories above a file down to depth two: 'a/b/c.py' -> ['a', 'a/b']."""
    parts = path.split("/")[:-1]
    return ["/".join(parts[:depth]) for depth in (1, 2) if len(parts) >= depth]


def rebuild_extractive(db: Session, repo_id: str, branch: str, head_sha: str, metas: list[FileMeta],
                       keep_ai: bool) -> None:
    """Write folder summaries and the reading guide from file summaries. With keep_ai, summaries a model
    already wrote are kept (nothing they describe has changed)."""
    existing = {row.folder: row for row in db.execute(select(FolderSummary).where(
        FolderSummary.repository_id == repo_id, FolderSummary.branch == branch)).scalars()}
    guide = db.get(RepoGuide, (repo_id, branch))
    if keep_ai and existing and all(row.source == "ai" for row in existing.values()) and guide and guide.source == "ai":
        guide.head_sha = head_sha
        return
    db.execute(delete(FolderSummary).where(FolderSummary.repository_id == repo_id, FolderSummary.branch == branch))
    by_folder: dict[str, list[FileMeta]] = {}
    for meta in metas:
        for folder in _folders(meta.path):
            by_folder.setdefault(folder, []).append(meta)
    for folder, members in sorted(by_folder.items()):
        ranked = sorted(members, key=lambda m: (-m.importance, m.path))[:3]
        text = " ".join(f"{m.path.rsplit('/', 1)[-1]}: {m.summary}" for m in ranked if m.summary)
        if text:
            db.add(FolderSummary(repository_id=repo_id, branch=branch, folder=folder,
                                 summary=text[:FOLDER_SUMMARY_CHARS], source="extractive"))
    code = [m for m in metas if m.importance >= 0.3 and not m.path.lower().endswith((".md", ".txt", ".json", ".yml", ".yaml"))]
    first = sorted(code or metas, key=lambda m: (-m.importance, m.path))[:READING_ORDER]
    readme = next((m for m in sorted(metas, key=lambda m: m.path.count("/")) if m.path.lower().rsplit("/", 1)[-1].startswith("readme")
                   and m.purpose), None)
    top = len({f for m in metas for f in _folders(m.path)[:1]}) or 1
    overview = (f"{len(metas)} indexed file{'' if len(metas) == 1 else 's'} in "
                f"{top} top-level folder{'' if top == 1 else 's'}.")
    if readme:
        overview = f"{readme.purpose.rstrip('.')}. " + overview
    reading = [{"path": m.path, "reason": _first_sentence(m.summary or "")} for m in first]
    if guide is None:
        db.add(RepoGuide(repository_id=repo_id, branch=branch, overview=overview, reading_json=json.dumps(reading),
                         source="extractive", head_sha=head_sha))
    else:
        guide.overview, guide.reading_json, guide.source = overview, json.dumps(reading), "extractive"
        guide.head_sha, guide.updated_at = head_sha, now()


# --- Optional AI pass --------------------------------------------------------

FILE_SYSTEM = (
    "You describe source files for a developer who has never seen the repository. For EACH file reply with "
    "exactly one line: `<path> | <one plain sentence, at most 25 words, saying what the file is for>`. "
    "Use only the text given. No preamble, no bullets, no extra lines."
)
FOLDER_SYSTEM = (
    "You describe folders of a repository. For EACH folder reply with exactly one line: "
    "`<folder> | <one plain sentence, at most 30 words, saying what the folder does>`, using only the file "
    "descriptions given. No preamble, no extra lines."
)
GUIDE_SYSTEM = (
    "You write a short guide to a repository for a new teammate, using only the descriptions given. Reply in "
    "exactly this format and nothing else:\nOVERVIEW: <two or three plain sentences: what this is and how it is "
    "organised>\nREAD: <path> | <why to read it, at most 15 words>\n(up to six READ lines, in the order to read them; "
    "use only paths from the list)"
)


def _parse_lines(text: str, allowed: set[str]) -> dict[str, str]:
    found = {}
    for line in text.splitlines():
        key, _, value = line.strip().strip("`").partition(" | ")
        key, value = key.strip().strip("`"), value.strip().strip("`")
        if key in allowed and value and not SECRET_VALUE.search(value):
            found[key] = value[:240]
    return found


def _batches(items: list[tuple[str, str]], limit_chars: int = BATCH_CHARS, limit_items: int = BATCH_FILES):
    batch, size = [], 0
    for item in items:
        if batch and (size + len(item[1]) > limit_chars or len(batch) >= limit_items):
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += len(item[1])
    if batch:
        yield batch


def _snippets(db: Session, repo_id: str, branch: str, paths: list[str]) -> dict[str, str]:
    """The opening real code of each file (licence and import banners skipped), rebuilt from chunks."""
    rows = db.execute(select(FileChunk).where(FileChunk.repository_id == repo_id, FileChunk.branch == branch,
        FileChunk.path.in_(paths)).order_by(FileChunk.path, FileChunk.segment)).scalars().all()
    text: dict[str, list[str]] = {}
    for row in rows:
        if row.boilerplate:
            continue
        have = sum(len(part) for part in text.get(row.path, []))
        if have < FILE_SNIPPET_CHARS:
            text.setdefault(row.path, []).append(row.body.split("\n", 1)[-1][:FILE_SNIPPET_CHARS - have])
    return {path: "\n".join(parts) for path, parts in text.items()}


def upgrade(db: Session, settings: Settings, user: User, repo: Repository, branch: str,
            max_files: int | None = None) -> dict:
    """Rewrite the most important file summaries, then the folder summaries and the guide, with a model.

    Stops quietly when no provider can answer or the workspace's daily allowance is used; whatever was
    written stays, and the extractive text covers the rest. The caller commits.
    """
    result = {"files": 0, "folders": 0, "guide": False, "calls": 0}
    _, allowed = workspace_policy(db, repo.project_id)  # a workspace that forbids outside AI keeps local routes only
    plan = Plan(db, settings, user, remote=allowed)
    if not plan.routes("summarize") or usage_meter.over_cap(db, settings, repo.project_id):
        return result
    limit = settings.summary_files if max_files is None else max_files
    metas = db.execute(select(FileMeta).where(FileMeta.repository_id == repo.id, FileMeta.branch == branch)).scalars().all()
    todo = sorted((m for m in metas if m.summary_source != "ai" and m.importance >= 0.3), key=lambda m: (-m.importance, m.path))[:limit]
    snippets = _snippets(db, repo.id, branch, [m.path for m in todo])
    items = []
    for meta in todo:
        code = snippets.get(meta.path, "")
        if SECRET_VALUE.search(code):
            continue
        items.append((meta.path, f"### {meta.path}\n{meta.summary or ''}\n{code}\n"))
    by_path = {m.path: m for m in metas}
    stopped = False
    for batch in _batches(items):
        text, _ = plan.ask("summarize", FILE_SYSTEM, "\n".join(part for _, part in batch), 80 * len(batch) + 100, "low", 30)
        result["calls"] += 1
        if text is None:
            stopped = True
            break
        for path, sentence in _parse_lines(text, {p for p, _ in batch}).items():
            by_path[path].summary, by_path[path].summary_source, by_path[path].updated_at = sentence, "ai", now()
            result["files"] += 1
    if not stopped:
        _upgrade_folders_and_guide(db, plan, repo, branch, metas, result)
    usage_meter.record(db, repo.project_id, plan.usage)
    return result


def _upgrade_folders_and_guide(db: Session, plan: Plan, repo: Repository, branch: str,
                               metas: list[FileMeta], result: dict) -> None:
    by_folder: dict[str, list[FileMeta]] = {}
    for meta in metas:
        for folder in _folders(meta.path)[:1]:  # top-level folders; deeper ones keep their extractive text
            by_folder.setdefault(folder, []).append(meta)
    items = []
    for folder, members in sorted(by_folder.items()):
        top = sorted(members, key=lambda m: (-m.importance, m.path))[:5]
        items.append((folder, f"### {folder}\n" + "\n".join(f"- {m.path.rsplit('/', 1)[-1]}: {m.summary}" for m in top if m.summary) + "\n"))
    rows = {row.folder: row for row in db.execute(select(FolderSummary).where(
        FolderSummary.repository_id == repo.id, FolderSummary.branch == branch)).scalars()}
    for batch in _batches(items, BATCH_CHARS, 12):
        text, _ = plan.ask("summarize", FOLDER_SYSTEM, "\n".join(part for _, part in batch), 70 * len(batch) + 100, "low", 30)
        result["calls"] += 1
        if text is None:
            return
        for folder, sentence in _parse_lines(text, {f for f, _ in batch}).items():
            row = rows.get(folder)
            if row is None:
                db.add(FolderSummary(repository_id=repo.id, branch=branch, folder=folder, summary=sentence, source="ai"))
            else:
                row.summary, row.source, row.updated_at = sentence, "ai", now()
            result["folders"] += 1
    top = sorted(metas, key=lambda m: (-m.importance, m.path))[:12]
    listing = "\n".join(f"{m.path} | {m.summary}" for m in top if m.summary)
    folders = "\n".join(f"{folder}: {row.summary}" for folder, row in sorted(rows.items()) if "/" not in folder)
    text, _ = plan.ask("summarize", GUIDE_SYSTEM, f"Folders:\n{folders}\n\nFiles:\n{listing}", 500, "low", 30)
    result["calls"] += 1
    guide = db.get(RepoGuide, (repo.id, branch))
    if text is None or guide is None:
        return
    overview = next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.upper().startswith("OVERVIEW:")), "")
    allowed = {m.path for m in metas}
    reading = []
    for line in text.splitlines():
        if line.upper().startswith("READ:"):
            path, _, why = line.split(":", 1)[1].strip().strip("`").partition(" | ")
            if path.strip().strip("`") in allowed and not SECRET_VALUE.search(why):
                reading.append({"path": path.strip().strip("`"), "reason": why.strip()[:120]})
    if overview and reading and not SECRET_VALUE.search(overview):
        guide.overview, guide.reading_json = overview[:600], json.dumps(reading[:READING_ORDER])
        guide.source, guide.updated_at = "ai", now()
        result["guide"] = True


def schedule_upgrade(factory, settings: Settings, user_id: str, repo_id: str, branch: str) -> Thread | None:
    """Run `upgrade` in a background thread with its own session; one run per repository branch at a time."""
    if not settings.summaries_enabled:
        return None
    key = (repo_id, branch)
    with _RUNNING_LOCK:
        if key in _RUNNING:
            return None
        _RUNNING.add(key)

    def work() -> None:
        try:
            with factory() as db:
                user, repo = db.get(User, user_id), db.get(Repository, repo_id)
                if user is not None and repo is not None:
                    upgrade(db, settings, user, repo, branch)
                    db.commit()
        except Exception:  # summaries are a bonus: a failure must never reach a request
            logging.getLogger("devhive").warning("Summary pass failed for %s/%s", repo_id, branch, exc_info=True)
        finally:
            with _RUNNING_LOCK:
                _RUNNING.discard(key)

    thread = Thread(target=work, name="devhive-summaries", daemon=True)
    thread.start()
    return thread
