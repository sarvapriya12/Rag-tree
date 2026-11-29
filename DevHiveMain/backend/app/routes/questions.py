"""The questions a person asked: their recent list, a rating, and delete. Only the author ever sees a row."""

import json
import logging
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from ..deps import current_user, get_db
from ..models import QuestionLog, User, uid
from ..permissions import Permission, repository_for, require_permission, valid_branch
from ..schemas import RatingIn
from ..sync_jobs import iso


router = APIRouter(tags=["Questions"])


def commit_or_skip(db: Session, what: str) -> bool:
    """Commit side records (log, cache, usage). If SQLite is busy because a sync is writing, roll back and keep going:
    the person still gets the answer. Returns whether the commit happened."""
    try:
        db.commit()
        return True
    except OperationalError:
        db.rollback()
        logging.getLogger("devhive.ask").warning("Database busy: %s not saved", what)
        return False


def save_side_records(db: Session, write, what: str) -> bool:
    """Run `write` (it adds the question row and cache entry; some of that touches the database at once) and commit.
    A busy database skips all of it, never the answer."""
    try:
        write()
    except OperationalError:
        db.rollback()
        logging.getLogger("devhive.ask").warning("Database busy: %s not saved", what)
        return False
    return commit_or_skip(db, what)


def count(stats: dict, key: str) -> int:
    """A whole number from the retrieval counts; missing or odd values read as 0, never absent."""
    value = stats.get(key, 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def build_trace(result: dict, *, intent: str, routed: str, depth: str, scope: list[str], scope_files: int,
                stats: dict, profile: dict | None, coverage: dict, cached: bool, duration_ms: int,
                expansion: list[str] | None = None, hint_used: bool = False, rerank_attempted: bool = False,
                intent_model: dict | None = None) -> dict:
    """How an answer was found, as numbers and labels only: no question text, no code, no answer text."""
    scores = [f["score"] for f in result.get("files") or [] if isinstance(f.get("score"), (int, float))]
    provider = result.get("llm_provider")
    citations = result.get("citation_check") or {"valid": 0, "removed": 0, "uncited": False}
    evidence = stats.get("evidence_chars", (profile or {}).get("evidence_chars", 0))
    return {"intent": intent, "routed": routed, "depth": depth, "scope": list(scope), "scope_files": scope_files,
            "candidates": count(stats, "candidates"), "ranked": count(stats, "ranked"),
            "windows": count(stats, "windows"), "folders_in_scope": count(stats, "folders_in_scope"),
            "folders_covered": count(stats, "folders_covered"), "folders_with_code": count(stats, "folders_with_code"),
            "top_score": round(max(scores), 3) if scores else None,
            "evidence_chars": evidence if isinstance(evidence, int) else 0,
            "expansion": list(expansion or []), "hint_used": hint_used, "rerank_attempted": rerank_attempted,
            "intent_model": intent_model, "provider": provider, "local": provider == "ollama",
            "llm_status": result.get("llm_status", ""), "llm_calls": count(stats, "llm_calls"),
            "tokens": 0 if cached else count(result, "llm_tokens"),
            "citations": {"valid": count(citations, "valid"), "removed": count(citations, "removed"),
                          "uncited": bool(citations.get("uncited"))},
            "cached": cached, "duration_ms": duration_ms, "coverage": coverage}


def record_question(db: Session, *, user: User, project_id: str, repo_id: str, branch: str, body, intent: str,
                    routed: str, result: dict, trace: dict, duration_ms: int) -> str:
    """Add one QuestionLog row (not committed) and return its id."""
    model = trace.get("intent_model") or {}
    row = QuestionLog(id=uid(), user_id=user.id, project_id=project_id, repository_id=repo_id, branch=branch,
                      question=body.message[:300], depth=body.depth, scope_json=json.dumps(trace["scope"]),
                      intent=intent, routed=routed, llm_status=result.get("llm_status", ""),
                      provider=trace["provider"], tokens=trace["tokens"], cached=trace["cached"],
                      trace_json=json.dumps(trace), duration_ms=duration_ms,
                      intent_model=str(model["label"])[:20] if model.get("label") else None,
                      intent_model_confidence=model.get("confidence"))
    db.add(row)  # no flush: writing is left to the commit, which commit_or_skip guards
    return row.id


def question_json(row: QuestionLog) -> dict:
    try:
        run_id = json.loads(row.trace_json or "{}").get("run_id")  # a Deepest question was answered by an explain run
    except ValueError:
        run_id = None
    return {"id": row.id, "run_id": run_id, "question": row.question, "branch": row.branch, "depth": row.depth,
            "scope": json.loads(row.scope_json or "[]"), "intent": row.intent, "routed": row.routed,
            "llm_status": row.llm_status, "provider": row.provider, "cached": bool(row.cached),
            "rating": row.rating, "created_at": iso(row.created_at)}


def own_question(db: Session, question_id: str, user: User) -> QuestionLog:
    """Someone else's question looks exactly like one that does not exist."""
    row = db.get(QuestionLog, question_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "Question not found")
    return row


@router.get("/repositories/{repo_id}/questions")
def recent_questions(repo_id: str, branch: str, limit: int = Query(default=20, ge=1, le=50),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo.id)
    rows = db.scalars(select(QuestionLog).where(
        QuestionLog.user_id == user.id, QuestionLog.repository_id == repo.id, QuestionLog.branch == branch)
        .order_by(QuestionLog.created_at.desc(), QuestionLog.id.desc()).limit(limit)).all()
    return {"questions": [question_json(row) for row in rows]}


@router.put("/questions/{question_id}/rating")
def rate_question(question_id: str, body: RatingIn,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    row = own_question(db, question_id, user)
    row.rating = body.rating or None
    db.commit()
    return {"id": row.id, "rating": row.rating}


@router.delete("/questions/{question_id}", status_code=204)
def delete_question(question_id: str,
                    db: Session = Depends(get_db), user: User = Depends(current_user)):
    db.delete(own_question(db, question_id, user))
    db.commit()
    return Response(status_code=204)
