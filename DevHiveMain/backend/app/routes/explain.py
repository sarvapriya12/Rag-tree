"""Explain runs: start one, watch it, cancel, resume or delete it. The work happens in explain_worker; these routes only
check who may do what and hand the rest to explain_runs. A refusal (RunRefused) is answered by main.py as
{"detail", "reason"} with its own status (409, or 429 for too many runs)."""

from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session
from .. import explain_runs as engine, explain_worker
from ..config import Settings
from ..deps import current_user, get_db, get_settings
from ..models import User
from ..permissions import Permission, log, repository_for, require_permission, valid_branch
from ..schemas import ExplainIn, ExplainResumeIn
from ..scope import normalize_scope, valid_path


router = APIRouter(tags=["Explain runs"])


def check_reading(db: Session, project, user: User, repo_id: str, branch: str) -> None:
    """The person may read this repository's code and memory on that branch (403 and an audit row otherwise)."""
    require_permission(db, project, user, Permission.VIEW_REPOSITORY, branch, repo_id)
    require_permission(db, project, user, Permission.VIEW_MEMORY, branch, repo_id)


def prepare_run(db: Session, user: User, repo_id: str, body: ExplainIn):
    """Same checks as a question: the repository is theirs to see, the branch is well formed and readable and the scope
    is clean. Returns (repo, project, branch, scope, mode, question, context)."""
    repo, project = repository_for(db, repo_id, user)
    branch = body.branch or repo.default_branch
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    check_reading(db, project, user, repo_id, branch)
    try:
        scope = normalize_scope(body.scope)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    question = body.question.strip()
    if question and len(question) < 2:
        raise HTTPException(422, "The question needs at least two characters")
    context = [path for path in body.context if valid_path(path)]
    return repo, project, branch, scope, ("question" if question else "walkthrough"), question, context


def known_run(db: Session, user: User, repo_id: str, run_id: str):
    """(repo, project, run) for a run this person may open: 404 for a stranger's repository, a missing run or someone
    else's question; 403 when their rights on the run's branch are gone."""
    repo, project = repository_for(db, repo_id, user)
    run = engine.find_run(db, run_id, user, repo)
    check_reading(db, project, user, repo_id, run.branch)
    return repo, project, run


def managed_run(db: Session, user: User, repo_id: str, run_id: str):
    """Like known_run, for a change: only the run's author and the workspace owner may make it."""
    repo, project, run = known_run(db, user, repo_id, run_id)
    if not engine.may_manage(run, user, project):
        raise HTTPException(403, "Only the person who started this run or the workspace owner can do this.")
    return repo, project, run


@router.post("/repositories/{repo_id}/explain-runs/estimate")
def estimate_explain_run(repo_id: str, body: ExplainIn,
                         db: Session = Depends(get_db), user: User = Depends(current_user),
                         settings: Settings = Depends(get_settings)):
    """What a run would read and cost, with no model call. `blocked` says why it could not start."""
    repo, project, branch, scope, mode, question, context = prepare_run(db, user, repo_id, body)
    return engine.estimate_run(db, settings, user, repo, project, branch=branch, scope=scope, mode=mode,
                               question=question, max_files=body.max_files, context=context, style=body.style)


@router.post("/repositories/{repo_id}/explain-runs", status_code=202)
def start_explain_run(repo_id: str, body: ExplainIn, request: Request, response: Response,
                      db: Session = Depends(get_db), user: User = Depends(current_user),
                      settings: Settings = Depends(get_settings)):
    """Start a run (202), or hand back the person's identical finished run or join an identical running walkthrough
    (200 with `reused` or `joined`). Refused with 409 (`reason`: workspace_off, not_configured, budget_reached,
    not_synced, too_many_steps, daily_quota) or 429 (too_many_runs)."""
    repo, project, branch, scope, mode, question, context = prepare_run(db, user, repo_id, body)
    run, outcome = engine.create_run(db, settings, user, repo, project, branch=branch, scope=scope, mode=mode,
                                     question=question, max_files=body.max_files, context=context, fresh=body.fresh,
                                     style=body.style)
    if outcome != "created":
        response.status_code = 200
    explain_worker.wake(request.app)
    return {"run": engine.run_view(db, run, user, project, include_text=False), "outcome": outcome,
            "reused": outcome == "reused", "joined": outcome == "joined"}


@router.get("/repositories/{repo_id}/explain-runs")
def list_explain_runs(repo_id: str, branch: str, mode: Literal["question", "walkthrough"] | None = None,
                      limit: int = Query(default=20, ge=1, le=50),
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The person's own runs of the branch plus every walkthrough of it, newest first."""
    repo, project = repository_for(db, repo_id, user)
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")
    check_reading(db, project, user, repo_id, branch)
    return {"runs": engine.list_runs(db, user, project, repo.id, branch, mode, limit)}


@router.get("/repositories/{repo_id}/explain-runs/{run_id}")
def explain_run(repo_id: str, run_id: str, request: Request, after_rev: int | None = Query(default=None, ge=0),
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The run and its progress, with only the steps and files that changed after `after_rev`. Looking at a run also
    revives the worker threads (a reload may have stopped them)."""
    _, project, run = known_run(db, user, repo_id, run_id)
    explain_worker.ensure_running(request.app)
    return engine.run_view(db, run, user, project, after_rev)


@router.post("/repositories/{repo_id}/explain-runs/{run_id}/cancel")
def cancel_explain_run(repo_id: str, run_id: str,
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    repo, project, run = managed_run(db, user, repo_id, run_id)
    engine.cancel_run(db, run)
    log(db, project.id, user.id, "explain.cancel", run.id, True, repository_id=repo.id)
    db.commit()
    return engine.run_view(db, run, user, project, include_text=False)


@router.post("/repositories/{repo_id}/explain-runs/{run_id}/resume")
def resume_explain_run(repo_id: str, run_id: str, request: Request, body: ExplainResumeIn | None = None,
                       db: Session = Depends(get_db), user: User = Depends(current_user),
                       settings: Settings = Depends(get_settings)):
    """Carry a paused, waiting or failed run on; `replan` restarts it on the new commit, reusing what is unchanged."""
    repo, project, run = managed_run(db, user, repo_id, run_id)
    engine.resume_run(db, settings, run, bool(body and body.replan))
    log(db, project.id, user.id, "explain.resume", run.id, True, repository_id=repo.id)
    db.commit()
    explain_worker.wake(request.app)
    return engine.run_view(db, run, user, project, include_text=False)


@router.delete("/repositories/{repo_id}/explain-runs/{run_id}", status_code=204)
def delete_explain_run(repo_id: str, run_id: str,
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    repo, project, run = managed_run(db, user, repo_id, run_id)
    engine.delete_run(db, run)
    log(db, project.id, user.id, "explain.delete", run.id, True, repository_id=repo.id)
    db.commit()
    return Response(status_code=204)
