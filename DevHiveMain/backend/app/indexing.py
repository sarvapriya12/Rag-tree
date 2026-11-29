"""Branch-head file snapshots for evidence-backed repository questions."""

import hashlib
import json
import re
from collections import Counter
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from .chunking import chunk_source, definitions, file_purpose, header_label
from .config import Settings
from .file_graph import dependencies
from .models import (BranchGraphState, BranchSnapshot, BranchSyncStatus, FileChunk, FileDependency, FileMeta,
                     Symbol, now)
from .rag import embed_many
from .summaries import extractive_file_summary, file_importance, rebuild_extractive


TEXT_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".txt", ".json",
                 ".yaml", ".yml", ".toml", ".sql", ".css", ".html", ".sh", ".go",
                 ".rs", ".java", ".kt", ".cs", ".rb", ".php",
                 ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
                 ".m", ".mm", ".swift", ".cmake", ".mk", ".gradle")
TEXT_NAMES = ("cmakelists.txt", "makefile", "dockerfile")
IGNORED_PARTS = {"node_modules", ".git", ".next", "dist", "build", "vendor", "__pycache__",
                 "pods", "third_party", "3rdparty", "thirdparty", "external"}
IGNORED_SUFFIXES = (".framework", ".xcodeproj", ".xcworkspace", ".xcassets", ".bundle", ".lproj")
MAX_FILES = 60
MAX_FILE_CHARS = 200_000
MAX_CHUNKS_PER_FILE = 400


def embed_text(body: str, context: str | None) -> str:
    """What the embedding model reads: the stored chunk, with one line saying what its file is for.

    The stored body stays exactly header + code; the context is kept in its own column so unchanged code
    with unchanged context reuses its embedding.
    """
    if not context:
        return body
    header, _, code = body.partition("\n")
    return f"{header}\nAbout this file: {context}\n{code}"


def _safe_path(path: str) -> bool:
    return not any(part in path.lower() for part in (".env", "secret", "credential", "private_key"))


def _vendored(path: str) -> bool:
    for part in path.split("/"):
        lowered = part.lower()
        if lowered in IGNORED_PARTS or lowered.endswith(IGNORED_SUFFIXES):
            return True
    return False


def _is_text_path(path: str) -> bool:
    lowered = path.lower()
    return lowered.endswith(TEXT_SUFFIXES) or lowered.rsplit("/", 1)[-1] in TEXT_NAMES


def _selection_tier(path: str) -> int:
    parts = path.lower().split("/")
    if any(part in {"tests", "test", "fixtures", "__tests__"} for part in parts) or parts[-1].startswith("test_"):
        return 2
    if parts[0] in {"docs", ".github", "data"} or path.lower().endswith(
            (".md", ".txt", ".json", ".yaml", ".yml", ".toml")):
        return 1
    return 0


def _quotas(max_files: int) -> tuple[int, int, int]:
    if max_files == MAX_FILES:
        return 45, 10, 5
    if max_files == 30:
        return 22, 5, 3
    return int(max_files * 0.75), int(max_files * 0.17), int(max_files * 0.08)


def _select_files(eligible: list[dict], max_files: int = MAX_FILES) -> list[dict]:
    """Reserve coverage for implementation, documents and tests before filling the cap."""
    buckets = [[item for item in eligible if _selection_tier(item["path"]) == tier]
               for tier in range(3)]
    for bucket in buckets:
        bucket.sort(key=lambda item: item["path"])
    quotas = _quotas(max_files)
    selected = buckets[0][:quotas[0]] + buckets[1][:quotas[1]] + buckets[2][:quotas[2]]
    picked = {item["path"] for item in selected}
    for bucket in buckets:
        for item in bucket:
            if len(selected) >= max_files:
                break
            if item["path"] not in picked:
                selected.append(item)
                picked.add(item["path"])
    return selected


def _read_files(github, repo, head_sha: str, selected: list[dict]) -> dict[str, str]:
    """Prefer one tarball download; fall back to a /contents request per file."""
    wanted = {item["path"] for item in selected}
    archive = getattr(github, "archive", None)
    if archive is not None:
        try:
            files = archive(repo.github_owner, repo.github_name, head_sha)
            return {path: text for path, text in files.items() if path in wanted}
        except HTTPException:
            pass
    contents: dict[str, str] = {}
    for item in selected:
        try:
            contents[item["path"]] = github.file(repo.github_owner, repo.github_name,
                                                 head_sha, item["path"])["content"]
        except (KeyError, ValueError):
            continue
        except HTTPException as exc:
            if exc.status_code in {413, 422}:
                continue
            raise
    return contents


def index_branch_files(db: Session, settings: Settings, github, repo, branch: str,
                       head_sha: str, tree_sha: str, force: bool = False) -> dict:
    snapshot = db.get(BranchSnapshot, (repo.id, branch))
    graph_state = db.get(BranchGraphState, (repo.id, branch))
    if not force and snapshot and snapshot.head_sha == head_sha and graph_state and graph_state.head_sha == head_sha:
        stored = db.get(BranchSyncStatus, (repo.id, branch))
        return {"indexed_files": snapshot.indexed_files, "file_chunks": snapshot.file_chunks,
                "snapshot_sha": head_sha, "partial": snapshot.partial, "cached": True,
                "eligible_files": stored.eligible_files if stored else None,
                "file_cap": stored.file_cap if stored else None,
                "reasons": json.loads(stored.partial_reasons) if stored and stored.partial_reasons else []}
    tree = github.tree(repo.github_owner, repo.github_name, tree_sha)
    eligible = [item for item in tree.get("tree", [])
                if item.get("type") == "blob" and (item.get("size") or 0) <= MAX_FILE_CHARS
                and _is_text_path(item.get("path", ""))
                and not _vendored(item.get("path", ""))
                and _safe_path(item.get("path", ""))]
    # A tarball costs one request, so only the per-file fallback needs the small anonymous cap.
    has_archive = getattr(github, "archive", None) is not None
    max_files = settings.max_index_files if (has_archive or getattr(github, "token", None)) else 30
    selected = _select_files(eligible, max_files)
    contents = _read_files(github, repo, head_sha, selected)
    # path, segment, start, end, symbol, body, context (what the file is for), boilerplate
    pending: list[tuple[str, int, int, int, str | None, str, str | None, bool]] = []
    source_text: dict[str, str] = {}
    purposes: dict[str, str | None] = {}
    symbol_rows: list[Symbol] = []
    indexed = 0
    for item in selected:
        content = contents.get(item["path"])
        # Never embed binary-like content.
        if content is None or "\x00" in content:
            continue
        indexed += 1
        path = item["path"]
        source_text[path] = content
        purposes[path] = file_purpose(path, content)
        for found in definitions(path, content):
            symbol_rows.append(Symbol(repository_id=repo.id, branch=branch, path=path, name=found.name[:200],
                                      short=re.split(r"[.:]+", found.name)[-1].lower()[:200], kind=found.kind,
                                      start_line=found.start_line, end_line=found.end_line))
        for segment, chunk in enumerate(chunk_source(path, content)[:MAX_CHUNKS_PER_FILE]):
            # One header line (path, symbol, and the head of a definition this chunk continues) so the embedding
            # keeps room for code. No SHA, line numbers or branch: unchanged code keeps its body, so its
            # embedding is reused.
            body = f"{path}{header_label(chunk)}\n{chunk.text}"
            pending.append((path, segment, chunk.start_line, chunk.end_line, chunk.symbol, body,
                            purposes[path], chunk.boilerplate))
    reusable: dict[tuple[str, str], str] = {}
    if not force:
        reusable = {(body, context or ""): vector for body, context, vector in db.execute(
            select(FileChunk.body, FileChunk.context, FileChunk.embedding_json).where(
                FileChunk.repository_id == repo.id, FileChunk.branch == branch)).all()}

    def key(row) -> tuple[str, str]:
        return row[5], row[6] or ""

    fresh_rows = [row for row in pending if key(row) not in reusable]
    fresh_vectors = iter(embed_many([embed_text(row[5], row[6]) for row in fresh_rows], settings))
    vectors = [json.loads(reusable[key(row)]) if key(row) in reusable else next(fresh_vectors) for row in pending]
    chunks = [FileChunk(repository_id=repo.id, branch=branch, head_sha=head_sha, path=path,
                        segment=segment, start_line=start, end_line=end,
                        symbol=symbol[:200] if symbol else None,
                        body=body, embedding_json=json.dumps(vector), context=context, boilerplate=boilerplate)
              for (path, segment, start, end, symbol, body, context, boilerplate), vector in zip(pending, vectors)]
    previous = {row.path: row for row in db.execute(select(FileMeta).where(
        FileMeta.repository_id == repo.id, FileMeta.branch == branch)).scalars()}
    db.execute(delete(FileChunk).where(FileChunk.repository_id == repo.id, FileChunk.branch == branch))
    db.execute(delete(FileDependency).where(FileDependency.repository_id == repo.id, FileDependency.branch == branch))
    db.execute(delete(Symbol).where(Symbol.repository_id == repo.id, Symbol.branch == branch))
    db.execute(delete(FileMeta).where(FileMeta.repository_id == repo.id, FileMeta.branch == branch))
    db.flush()
    db.add_all(chunks)
    db.add_all(symbol_rows)
    # Resolve includes/imports against the whole eligible tree, even when only the selected
    # files receive embeddings. The linked file can be read on demand.
    paths = {item["path"] for item in eligible}
    links = {path: dependencies(path, content, paths) for path, content in source_text.items()}
    db.add_all(FileDependency(repository_id=repo.id, branch=branch, source_path=path, target_path=target)
               for path, targets in links.items() for target in targets)
    importers = Counter(target for targets in links.values() for target in targets)
    names: dict[str, list[str]] = {}
    for row in symbol_rows:
        if row.kind != "heading" and "." not in row.name:
            names.setdefault(row.path, []).append(row.name)
    metas = []
    for path, content in source_text.items():
        digest = hashlib.sha1(content.encode("utf-8", "replace")).hexdigest()
        meta = FileMeta(repository_id=repo.id, branch=branch, path=path, content_hash=digest,
                        importance=file_importance(path, len(content.splitlines()), importers[path], _selection_tier(path)),
                        purpose=purposes[path], summary_source="extractive",
                        summary=extractive_file_summary(purposes[path], names.get(path, [])))
        old = previous.get(path)
        if old is not None and old.content_hash == digest and old.summary_source == "ai" and old.summary:
            meta.summary, meta.summary_source = old.summary, "ai"  # unchanged code keeps its model-written summary
        metas.append(meta)
    db.add_all(metas)
    db.flush()
    unchanged = set(previous) == set(source_text) and all(previous[m.path].content_hash == m.content_hash for m in metas)
    rebuild_extractive(db, repo.id, branch, head_sha, metas, keep_ai=unchanged)
    db.flush()
    reasons = [reason for reason, found in (
        ("file_cap", len(eligible) > max_files), ("tree_truncated", bool(tree.get("truncated"))),
        ("unreadable", any(item["path"] not in contents for item in selected))) if found]
    partial = bool(reasons)
    if snapshot is None:
        snapshot = BranchSnapshot(repository_id=repo.id, branch=branch, head_sha=head_sha,
            indexed_files=indexed, file_chunks=len(pending), partial=partial)
        db.add(snapshot)
    else:
        snapshot.head_sha = head_sha
        snapshot.indexed_files = indexed
        snapshot.file_chunks = len(pending)
        snapshot.partial = partial
        snapshot.indexed_at = now()
    if graph_state is None:
        db.add(BranchGraphState(repository_id=repo.id, branch=branch, head_sha=head_sha))
    else:
        graph_state.head_sha = head_sha
        graph_state.built_at = now()
    db.flush()
    return {"indexed_files": indexed, "file_chunks": len(pending), "snapshot_sha": head_sha,
            "partial": partial, "cached": False, "eligible_files": len(eligible),
            "file_cap": max_files, "reasons": reasons}


def indexed_file(db: Session, repo, branch: str, path: str) -> dict | None:
    """Rebuild a file from its indexed chunks (exact line ranges), or None if it is not fully covered."""
    rows = db.execute(select(FileChunk).where(
        FileChunk.repository_id == repo.id, FileChunk.branch == branch, FileChunk.path == path
    ).order_by(FileChunk.start_line)).scalars().all()
    if not rows or any(row.start_line is None or row.end_line is None for row in rows):
        return None
    lines: dict[int, str] = {}
    for row in rows:
        text = row.body.split("\n", 1)[-1]  # the first line is the embedded "File ..." header
        for offset, line in enumerate(text.split("\n")):
            lines[row.start_line + offset] = line
    last = max(row.end_line for row in rows)
    if len(lines) < last:  # chunks were capped; a partial file would mislead
        return None
    head = rows[0].head_sha
    return {"path": path, "branch": branch, "content": "\n".join(lines[n] for n in range(1, last + 1)),
            "sha": head, "github_url": f"{repo.html_url.rstrip('/')}/blob/{head}/{path}",
            "indexed_snapshot": True}


def indexed_tree(db: Session, repo, branch: str) -> list[dict]:
    """File list from the last sync, used when GitHub cannot be reached."""
    rows = db.execute(select(FileChunk.path, FileChunk.end_line).where(
        FileChunk.repository_id == repo.id, FileChunk.branch == branch)).all()
    sizes: dict[str, int] = {}
    for path, end in rows:
        sizes[path] = max(sizes.get(path, 0), end or 0)
    return [{"path": path, "size": size} for path, size in sorted(sizes.items())]
