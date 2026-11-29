"""Edge API Gateway routing traffic cleanly across identity, indexer, timeline, and ai_orchestrator."""
from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, Response

from devhive_shared.config import ServiceUrls, ensure_backend_on_path, internal_secret
from devhive_shared.rpc import sign_service_token
from devhive_shared.topology import SERVICE_TABLES

ensure_backend_on_path()

ROUTE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Timeline & CCTB domain
    (re.compile(r"^/projects/[^/]+/timeline$"), "timeline"),
    (re.compile(r"^/questions/.*"), "timeline"),
    (re.compile(r"^/repositories/[^/]+/(feed|notes|freshness|timeline|questions|pushes|file-review(?:/.*)?|tcc(?:/.*)?|cctb(?:/.*)?)$"), "timeline"),
    # AI Orchestrator domain
    (re.compile(r"^/repositories/[^/]+/(chat|explain-runs(?:/.*)?)$"), "ai_orchestrator"),
    # Indexer domain
    (re.compile(r"^/projects/[^/]+/repositories(?:/.*)?$"), "indexer"),
    (re.compile(r"^/repositories/[^/]+(?:/(access|branches|pulls|file|scope-tree|commits|sync|sync-status|guide|history(?:/.*)?))?$"), "indexer"),
    # Identity, Workspaces, People, Audit & Provider Keys domain
    (re.compile(r"^/(auth(?:/.*)?|permissions|projects(?:/.*)?)$"), "identity"),
)


def resolve_service(path: str) -> str:
    clean = "/" + path.strip("/")
    for pattern, service in ROUTE_RULES:
        if pattern.match(clean):
            return service
    raise HTTPException(404, f"No upstream route matches {clean}")


def create_gateway_app(
    *,
    urls: ServiceUrls | None = None,
    secret: str = "",
    client_factory: Callable[[str], httpx.AsyncClient] | None = None,
) -> FastAPI:
    from app.config import Settings
    from app import sync_jobs

    service_urls = urls or ServiceUrls.from_env()
    shared_secret = internal_secret(secret)
    base_settings = Settings.from_env()

    app = FastAPI(title="DevHive API Gateway")
    app.state.urls = service_urls
    app.state.internal_secret = shared_secret
    app.state.settings = base_settings

    def _make_client(target: str) -> httpx.AsyncClient:
        if client_factory is not None:
            return client_factory(target)
        return httpx.AsyncClient(base_url=getattr(service_urls, target), timeout=90.0)

    def _service_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-Service-Token": sign_service_token("gateway", shared_secret)}
        if extra:
            headers.update(extra)
        return headers

    @app.get("/health")
    async def aggregated_health():
        targets = ("identity", "indexer", "timeline", "ai_orchestrator")

        async def _probe(name: str) -> tuple[str, dict[str, Any]]:
            try:
                async with _make_client(name) as client:
                    r = await client.get("/health", timeout=5.0)
                    data = r.json() if r.status_code == 200 else {"status": "error", "code": r.status_code}
                    return name, data
            except Exception as exc:
                return name, {"status": "unreachable", "error": str(exc)}

        results = dict(await asyncio.gather(*(_probe(t) for t in targets)))
        all_ok = all(v.get("status") == "ok" for v in results.values())
        return {
            "status": "ok" if all_ok else "degraded",
            "service": "gateway",
            "services": results,
            "ownership": {k: len(v) for k, v in SERVICE_TABLES.items()},
        }

    @app.get("/projects/{project_id}/overview")
    async def gateway_project_overview(project_id: str, request: Request):
        auth = request.headers.get("authorization")
        if not auth:
            raise HTTPException(401, "Bearer token required")

        async def _fetch_meta():
            async with _make_client("identity") as client:
                r = await client.get(
                    f"/internal/projects/{project_id}/overview-meta",
                    headers=_service_headers({"Authorization": auth}),
                )
                if r.status_code >= 400:
                    raise HTTPException(r.status_code, (r.json() or {}).get("detail", r.text))
                return r.json()

        async def _fetch_repos():
            async with _make_client("indexer") as client:
                r = await client.get(
                    f"/internal/projects/{project_id}/repositories",
                    headers=_service_headers(),
                )
                r.raise_for_status()
                return r.json()

        meta, repo_data = await asyncio.gather(_fetch_meta(), _fetch_repos())
        user_id = meta["project"]["owner_id"]
        async with _make_client("identity") as client:
            me = await client.get("/auth/me", headers={"Authorization": auth})
            if me.status_code == 200:
                user_id = me.json().get("id", user_id)

        async with _make_client("timeline") as client:
            asked_resp = await client.get(
                f"/internal/projects/{project_id}/asked",
                params={"user_id": user_id},
                headers=_service_headers(),
            )
            asked_any = asked_resp.json().get("asked_any", False) if asked_resp.status_code == 200 else False

        allowed = set(meta["allowed_repo_ids"]) if meta.get("allowed_repo_ids") is not None else None
        repos = [r for r in repo_data.get("repositories", []) if allowed is None or r["id"] in allowed]
        return {
            "project": meta["project"],
            "repositories": repos,
            "checklist": {
                "github_connected": meta["github_connected"],
                "has_repository": bool(repos),
                "synced_any": bool(repo_data.get("synced_any")) and bool(repos),
                "asked_any": asked_any,
                "has_teammate": meta["has_teammate"],
            },
            "weekly_sync": sync_jobs._weekly(base_settings),
        }

    @app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy_dispatch(full_path: str, request: Request):
        target = resolve_service(full_path)
        query = request.url.query
        upstream_url = f"/{full_path}" + (f"?{query}" if query else "")
        body = await request.body()
        forward_headers = {}
        for h in ("authorization", "content-type", "accept"):
            if h in request.headers:
                forward_headers[h] = request.headers[h]
        forward_headers["X-Request-Id"] = request.headers.get("x-request-id", str(uuid.uuid4()))
        forward_headers["X-Forwarded-By"] = "devhive-gateway"

        async with _make_client(target) as client:
            resp = await client.request(
                request.method,
                upstream_url,
                headers=forward_headers,
                content=body if body else None,
            )
        excluded = {"content-encoding", "transfer-encoding", "connection", "content-length"}
        headers = {k: v for k, v in resp.headers.items() if k.lower() not in excluded}
        return Response(content=resp.content, status_code=resp.status_code, headers=headers)

    return app


app = create_gateway_app()
