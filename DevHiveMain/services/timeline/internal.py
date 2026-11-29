"""Internal RPC endpoints exposed by timeline-service to gateway and ai_orchestrator."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from devhive_shared.rpc import require_internal_service

router = APIRouter(prefix="/internal", tags=["Internal Timeline"], dependencies=[Depends(require_internal_service)])


class LogQuestionIn(BaseModel):
    user_id: str
    project_id: str
    repository_id: str
    branch: str
    question: str
    depth: str
    scope_json: str
    intent: str
    routed: str
    llm_status: str
    provider: str | None = None
    tokens: int = 0
    cached: bool = False
    trace_json: str
    duration_ms: int = 0
    intent_model: str | None = None
    intent_model_confidence: float | None = None


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


@router.get("/projects/{project_id}/asked")
def internal_asked(project_id: str, user_id: str, db: Session = Depends(_get_db)):
    from app.models import QuestionLog

    asked = db.execute(
        select(QuestionLog.id).where(QuestionLog.project_id == project_id, QuestionLog.user_id == user_id).limit(1)
    ).first() is not None
    return {"asked_any": asked}


@router.get("/repositories/{repo_id}/tcc-context")
def internal_tcc_context(repo_id: str, branch: str, request: Request, db: Session = Depends(_get_db)):
    from app.models import FileReviewNote, TCCRecord

    commits = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/commits", params={"branch": branch, "limit": 2000}
    )["commits"]
    commit_ids = [c["id"] for c in commits]
    notes = (
        db.execute(
            select(TCCRecord).where(TCCRecord.commit_id.in_(commit_ids)).order_by(TCCRecord.created_at.desc()).limit(50)
        ).scalars().all()
        if commit_ids
        else []
    )
    file_notes = db.execute(
        select(FileReviewNote).where(FileReviewNote.repository_id == repo_id, FileReviewNote.branch == branch)
        .order_by(FileReviewNote.updated_at.desc()).limit(50)
    ).scalars().all()
    return {
        "tcc_records": [
            {
                "id": n.id, "commit_id": n.commit_id, "user_id": n.user_id,
                "thought": n.thought, "code": n.code or "", "comment": n.comment or "",
                "change_summary": n.change_summary or "",
                "business_before": n.business_before or "", "business_after": n.business_after or "",
                "file_path": n.file_path,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notes
        ],
        "file_notes": [
            {"id": f.id, "file_path": f.file_path, "user_id": f.user_id, "body": f.body,
             "updated_at": f.updated_at.isoformat() if f.updated_at else None}
            for f in file_notes
        ],
    }


@router.post("/questions/log", status_code=201)
def internal_log_question(body: LogQuestionIn, db: Session = Depends(_get_db)):
    from app.models import QuestionLog, uid

    row = QuestionLog(
        id=uid(),
        user_id=body.user_id,
        project_id=body.project_id,
        repository_id=body.repository_id,
        branch=body.branch,
        question=body.question[:300],
        depth=body.depth,
        scope_json=body.scope_json,
        intent=body.intent,
        routed=body.routed,
        llm_status=body.llm_status,
        provider=body.provider,
        tokens=body.tokens,
        cached=body.cached,
        trace_json=body.trace_json,
        duration_ms=body.duration_ms,
        intent_model=body.intent_model,
        intent_model_confidence=body.intent_model_confidence,
    )
    db.add(row)
    db.commit()
    return {"id": row.id}
