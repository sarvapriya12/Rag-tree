"""External HTTP routes for ai_orchestrator-service (/chat RAG & /explain-runs)."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from devhive_shared.auth_bridge import auth_header_from, authorize_project

router = APIRouter(tags=["AI Orchestrator"])


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


def _build_remote_plan(settings, user_obj, personal_keys: dict[str, str], remote: bool):
    from app import providers
    from app.router import Plan

    class _RemotePlan(Plan):
        def __init__(self):
            super().__init__(None, settings, user_obj, remote=remote)  # type: ignore[arg-type]

        def key(self, provider: str) -> tuple[str | None, str]:
            if provider == "ollama":
                return providers.LOCAL_KEY, "local"
            if provider in personal_keys:
                return personal_keys[provider], "personal"
            shared = providers.PROVIDERS[provider].workspace_key(settings)
            return (shared, "shared") if shared else (None, "none")

    return _RemotePlan()


@router.post("/repositories/{repo_id}/chat")
def chat_memory(
    repo_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app import answer_cache, usage as usage_meter
    from app.llm import _explain
    from app.permissions import valid_branch
    from app.query import understand
    from app.retrieval import DEPTH_PROFILES, resolve_profile
    from app.routes.memory import extractive_answer
    from app.routes.questions import build_trace
    from app.schemas import ChatIn
    from app.scope import normalize_scope

    parsed = ChatIn(**body)
    if parsed.depth == "very_high":
        raise HTTPException(
            422,
            "Deepest questions run as explain runs: use POST /repositories/{id}/explain-runs with the question, and poll the run.",
        )

    started = time.monotonic()
    repo = request.app.state.rpc.get_json("indexer", f"/internal/repositories/{repo_id}")
    branch = parsed.branch or repo["default_branch"]
    if not valid_branch(branch):
        raise HTTPException(422, "Invalid branch")

    auth_ctx = authorize_project(
        request,
        authorization,
        repo["project_id"],
        permission="VIEW_MEMORY",
        repository_id=repo_id,
        branch=branch,
    )
    scope = normalize_scope(parsed.scope or ([parsed.path] if parsed.path else []))
    settings = request.app.state.settings

    snap = request.app.state.rpc.get_json(
        "indexer", f"/internal/repositories/{repo_id}/snapshot-meta", params={"branch": branch}
    )
    coverage = snap.get("coverage") or {}
    head_sha = snap.get("head_sha") or ""
    understood = understand(parsed.message)

    search_out = request.app.state.rpc.post_json(
        "indexer",
        "/internal/search",
        json={
            "repository_id": repo_id,
            "branch": branch,
            "question": parsed.message,
            "depth": parsed.depth,
            "scope": scope,
        },
    )
    tcc_ctx = request.app.state.rpc.get_json(
        "timeline", f"/internal/repositories/{repo_id}/tcc-context", params={"branch": branch}
    )
    ai_ctx = request.app.state.rpc.get_json(
        "identity",
        f"/internal/projects/{repo['project_id']}/ai-context",
        params={"user_id": auth_ctx["user_id"]},
    )

    hits = search_out.get("hits", [])
    files = []
    for h in hits:
        if h.get("path"):
            files.append({
                "path": h["path"],
                "start_line": h.get("start_line") or 1,
                "end_line": h.get("end_line") or 1,
                "symbol": h.get("symbol"),
                "group": h["path"].split("/", 1)[0] if "/" in h["path"] else "(root)",
                "code": h.get("body", ""),
                "score": h.get("score", 0.0),
                "history": [],
                "contributors": [],
                "imports": [],
                "used_by": [],
            })

    tcc_lines = []
    for rec in tcc_ctx.get("tcc_records", [])[:12]:
        parts = [f"Thought: {rec['thought']}"]
        if rec.get("business_before"):
            parts.append(f"Business before: {rec['business_before']}")
        if rec.get("business_after"):
            parts.append(f"Business after: {rec['business_after']}")
        if rec.get("comment"):
            parts.append(f"Comments: {rec['comment']}")
        tcc_lines.append(" | ".join(parts))

    result: dict = {
        "question": parsed.message,
        "branch": branch,
        "files": files,
        "snippets": files[:8],
        "team": [],
        "tcc_notes": tcc_lines,
        "style": parsed.style,
        "history": [{"question": h.question, "answer": h.answer} for h in parsed.history],
        "llm_status": "not_configured",
        "llm_provider": None,
        "llm_tokens": 0,
    }

    cache_key = answer_cache.make_key(
        repo_id, branch, head_sha, scope, parsed.depth, parsed.message,
        rights=int(auth_ctx.get("effective_bits", 0)),
        retrieval=answer_cache.retrieval_setting(settings),
        style=parsed.style,
    ) if head_sha else None

    cached = answer_cache.lookup(db, cache_key) if cache_key else None
    if cached is not None:
        answer_text = cached.get("answer", "")
        result.update(cached)
        trace = build_trace(
            result, intent=understood.intent, routed="rag", depth=parsed.depth,
            scope=scope, scope_files=search_out.get("scope_files", 0),
            stats=search_out.get("stats", {}), profile=None, coverage=coverage,
            cached=True, duration_ms=int((time.monotonic() - started) * 1000),
        )
        return {**result, "answer": answer_text, "trace": trace}

    user_stub = SimpleNamespace(id=auth_ctx["user_id"], name=auth_ctx["name"])
    remote_allowed = bool(ai_ctx.get("remote_answers", True))
    plan = _build_remote_plan(settings, user_stub, ai_ctx.get("user_keys") or {}, remote=remote_allowed)
    depth_key = parsed.depth if parsed.depth in DEPTH_PROFILES else "medium"
    profile = resolve_profile(depth_key, plan.budget_tpm(f"answer_{depth_key}" if depth_key in {"low", "medium", "high"} else "answer_medium"))
    answer_text = None
    if not plan.configured():
        result["llm_status"] = "workspace_off" if not remote_allowed else "not_configured"
    elif usage_meter.over_cap(db, settings, repo["project_id"]):
        result["llm_status"] = "budget_reached"
    else:
        answer_text, status = _explain(plan, settings, user_stub, parsed.message, result, profile)
        result["llm_status"] = status
        if plan.last_provider:
            result["llm_provider"] = plan.last_provider
        result["llm_tokens"] = sum(int(v.get("tokens", 0)) for v in plan.usage.values())
        usage_meter.record(db, repo["project_id"], plan.usage)

    if not answer_text:
        answer_text = extractive_answer(
            branch, files, None,
            f"No matching indexed code on `{branch}` for \"{parsed.message}\".",
            focused=bool(scope),
        )

    duration_ms = int((time.monotonic() - started) * 1000)
    trace = build_trace(
        result, intent=understood.intent, routed="rag", depth=parsed.depth,
        scope=scope, scope_files=search_out.get("scope_files", 0),
        stats=search_out.get("stats", {}), profile=profile, coverage=coverage,
        cached=False, duration_ms=duration_ms,
    )
    if cache_key and result["llm_status"] == "ok":
        answer_cache.store(db, cache_key, repo_id, branch, head_sha, {**result, "answer": answer_text})
    db.commit()

    logged = request.app.state.rpc.post_json(
        "timeline",
        "/internal/questions/log",
        json={
            "user_id": auth_ctx["user_id"],
            "project_id": repo["project_id"],
            "repository_id": repo_id,
            "branch": branch,
            "question": parsed.message[:300],
            "depth": parsed.depth,
            "scope_json": json.dumps(scope),
            "intent": understood.intent,
            "routed": "rag",
            "llm_status": result["llm_status"],
            "provider": trace.get("provider"),
            "tokens": trace.get("tokens", 0),
            "cached": False,
            "trace_json": json.dumps(trace),
            "duration_ms": duration_ms,
        },
    )
    return {**result, "answer": answer_text, "question_id": logged.get("id"), "trace": trace}


@router.get("/repositories/{repo_id}/explain-runs")
def list_explain_runs(
    repo_id: str,
    branch: str | None = None,
    request: Request = None,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import ExplainRun

    repo = request.app.state.rpc.get_json("indexer", f"/internal/repositories/{repo_id}")
    branch_name = branch or repo["default_branch"]
    auth_ctx = authorize_project(
        request, authorization, repo["project_id"], permission="VIEW_MEMORY", repository_id=repo_id, branch=branch_name
    )
    rows = db.execute(
        select(ExplainRun)
        .where(ExplainRun.repository_id == repo_id, ExplainRun.branch == branch_name, ExplainRun.user_id == auth_ctx["user_id"])
        .order_by(ExplainRun.created_at.desc())
        .limit(20)
    ).scalars().all()
    return {
        "runs": [
            {
                "id": r.id, "status": r.status, "mode": r.mode, "branch": r.branch,
                "question": r.question, "done_steps": r.done_steps, "total_steps": r.total_steps,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/repositories/{repo_id}/explain-runs/estimate")
def estimate_explain_run(
    repo_id: str,
    body: dict,
    request: Request,
    authorization: str = Depends(auth_header_from),
):
    repo = request.app.state.rpc.get_json("indexer", f"/internal/repositories/{repo_id}")
    branch = body.get("branch") or repo["default_branch"]
    authorize_project(request, authorization, repo["project_id"], permission="VIEW_MEMORY", repository_id=repo_id, branch=branch)
    snap = request.app.state.rpc.get_json("indexer", f"/internal/repositories/{repo_id}/snapshot-meta", params={"branch": branch})
    indexed = (snap.get("coverage") or {}).get("indexed") or 0
    return {
        "branch": branch,
        "files": indexed,
        "steps": max(1, (indexed + 3) // 4),
        "tokens_estimate": max(500, indexed * 600),
        "allowed": True,
    }


@router.get("/repositories/{repo_id}/explain-runs/{run_id}")
def get_explain_run(
    repo_id: str,
    run_id: str,
    request: Request,
    authorization: str = Depends(auth_header_from),
    db: Session = Depends(_get_db),
):
    from app.models import ExplainRun

    repo = request.app.state.rpc.get_json("indexer", f"/internal/repositories/{repo_id}")
    auth_ctx = authorize_project(request, authorization, repo["project_id"], permission="VIEW_MEMORY", repository_id=repo_id)
    run = db.get(ExplainRun, run_id)
    if run is None or run.repository_id != repo_id or run.user_id != auth_ctx["user_id"]:
        raise HTTPException(404, "Explain run not found")
    return {
        "id": run.id, "status": run.status, "mode": run.mode, "branch": run.branch,
        "question": run.question, "answer": run.answer, "done_steps": run.done_steps, "total_steps": run.total_steps,
    }
