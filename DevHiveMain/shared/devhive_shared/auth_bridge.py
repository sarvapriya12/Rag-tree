"""Remote authentication, RBAC authorization, and audit forwarding via identity-service."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer_scheme = HTTPBearer(auto_error=False)


def auth_header_from(credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)) -> str:
    if not credentials or not credentials.credentials:
        raise HTTPException(401, "Bearer token required")
    return f"Bearer {credentials.credentials}"


def authorize_user(request: Request, authorization: str = Depends(auth_header_from)) -> dict:
    """Resolve current user identity via identity-service `/internal/authorize`."""
    return request.app.state.rpc.post_json("identity", "/internal/authorize", authorization=authorization, json={})


def authorize_project(
    request: Request,
    authorization: str,
    project_id: str,
    *,
    permission: str | None = None,
    repository_id: str | None = None,
    branch: str | None = None,
) -> dict:
    """Authorize user access and RBAC permission for a workspace/repo/branch via identity-service."""
    return request.app.state.rpc.post_json(
        "identity",
        "/internal/authorize",
        authorization=authorization,
        json={
            "project_id": project_id,
            "repository_id": repository_id,
            "branch": branch,
            "permission": permission,
        },
    )


def emit_audit(
    request: Request,
    *,
    project_id: str | None,
    actor_id: str | None,
    action: str,
    target: str,
    allowed: bool,
    detail: str = "",
    repository_id: str | None = None,
) -> None:
    """Forward an audit log event asynchronously/best-effort to identity-service."""
    try:
        request.app.state.rpc.post_json(
            "identity",
            "/internal/audit",
            json={
                "project_id": project_id,
                "actor_id": actor_id,
                "action": action,
                "target": target,
                "allowed": allowed,
                "detail": detail,
                "repository_id": repository_id,
            },
        )
    except Exception:
        pass
