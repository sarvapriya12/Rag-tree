"""Shared formatting, serialization, and search indexing helpers for CCTB records.

CCTB extends legacy TCC commit notes with structured Code, Code Comments, Thought, and optional
Business Before/After context. Keeping these builders in one module guarantees consistency across
write endpoints, timeline feeds, search chunks, and Ask evidence.
"""

import json
from sqlalchemy import select
from sqlalchemy.orm import Session
from .config import Settings
from .models import MemoryChunk, TCCRecord
from .rag import embed, invalidate_index, store_chunk


def format_cctb_chunk(
    thought: str,
    change_summary: str = "",
    comment: str = "",
    code: str = "",
    business_before: str = "",
    business_after: str = "",
    file_path: str | None = None,
    files_changed: list[dict] | None = None,
) -> str:
    """Build the searchable MemoryChunk text, keeping legacy TCC format intact when new fields are empty."""
    lines = [f"Note: {thought}"]
    if change_summary.strip():
        lines.append(f"Change summary: {change_summary}")
    if comment.strip():
        lines.append(f"Comment: {comment}")
    if files_changed:
        formatted = ", ".join(
            f"{f.get('path')} (+{int(f.get('additions', 0))}/-{int(f.get('deletions', 0))})"
            for f in files_changed[:25]
            if f.get("path")
        )
        if formatted:
            lines.append(f"Files changed: {formatted}")
    elif file_path and file_path.strip():
        lines.append(f"File: {file_path.strip()}")
    if code.strip():
        lines.append(f"Code: {code}")
    if business_before.strip():
        lines.append(f"Business before: {business_before}")
    if business_after.strip():
        lines.append(f"Business after: {business_after}")
    return "\n".join(lines)


def format_cctb_body(note: TCCRecord) -> str:
    """Human-readable combined text for legacy note lists, keeping empty extra fields omitted."""
    parts = [note.thought, note.change_summary, note.comment]
    if (note.code or "").strip():
        parts.append(f"Code: {note.code.strip()}")
    if (note.business_before or "").strip():
        parts.append(f"Business before: {note.business_before.strip()}")
    if (note.business_after or "").strip():
        parts.append(f"Business after: {note.business_after.strip()}")
    return "\n\n".join(part for part in parts if part and part.strip())


def _safe_json_list(raw: str | None) -> list:
    if not raw:
        return []
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, list) else []
    except ValueError:
        return []


def serialize_cctb(
    note: TCCRecord,
    author: str,
    *,
    can_edit: bool = False,
    revision_count: int = 1,
) -> dict:
    """Structured CCTB representation exposed by timeline and update APIs."""
    return {
        "id": note.id,
        "thought": note.thought,
        "code": note.code or "",
        "comment": note.comment or "",
        "change_summary": note.change_summary or "",
        "business_before": note.business_before or "",
        "business_after": note.business_after or "",
        "file_path": note.file_path,
        "files_changed": _safe_json_list(getattr(note, "files_changed_json", None)),
        "covered_shas": _safe_json_list(getattr(note, "covered_shas_json", None)),
        "commit_range": getattr(note, "commit_range", None),
        "source": getattr(note, "source", None) or "api",
        "dev_push_count": getattr(note, "dev_push_count", None),
        "repo_push_count": getattr(note, "repo_push_count", None),
        "revision_count": revision_count,
        "author": author,
        "author_id": note.user_id,
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
        "can_edit": can_edit,
    }


def upsert_tcc_chunk(
    db: Session,
    settings: Settings,
    *,
    repo_id: str,
    branch: str,
    commit_id: str,
    text: str,
) -> MemoryChunk:
    """Create or update the single `tcc` MemoryChunk for a commit and invalidate cached vectors."""
    existing = db.execute(
        select(MemoryChunk).where(MemoryChunk.commit_id == commit_id, MemoryChunk.kind == "tcc")
    ).scalar_one_or_none()
    if existing is None:
        return store_chunk(db, settings, repo_id=repo_id, branch=branch, commit_id=commit_id, kind="tcc", body=text)
    existing.body = text
    existing.embedding_json = json.dumps(embed(text, settings))
    db.flush()
    invalidate_index(repo_id)
    return existing
