"""Authenticated service-to-service RPC helpers (sync & async)."""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

import httpx
from fastapi import Header, HTTPException, Request

from .config import ServiceUrls, internal_secret


def sign_service_token(service_name: str, secret: str) -> str:
    """Mint a short-lived HMAC signature identifying the calling microservice."""
    ts = str(int(time.time()))
    payload = f"{service_name}:{ts}".encode()
    sig = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return f"{service_name}:{ts}:{sig}"


def verify_service_token(token: str | None, secret: str, max_age_seconds: int = 300) -> str:
    """Validate `X-Service-Token`; returns the verified caller service name or raises 401."""
    if not token:
        raise HTTPException(401, "Internal service token required")
    parts = token.split(":", 2)
    if len(parts) != 3:
        raise HTTPException(401, "Malformed internal service token")
    caller, ts_text, sig = parts
    try:
        ts = int(ts_text)
    except ValueError as exc:
        raise HTTPException(401, "Invalid internal service token timestamp") from exc
    if abs(int(time.time()) - ts) > max_age_seconds:
        raise HTTPException(401, "Expired internal service token")
    expected = hmac.new(secret.encode(), f"{caller}:{ts_text}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(401, "Invalid internal service signature")
    return caller


def require_internal_service(
    request: Request,
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
) -> str:
    """FastAPI dependency guarding `/internal/*` microservice endpoints."""
    secret = getattr(request.app.state, "internal_secret", internal_secret())
    return verify_service_token(x_service_token, secret)


class ServiceClient:
    """Synchronous HTTP RPC client for downstream microservice coordination."""

    def __init__(self, caller_service: str, urls: ServiceUrls | None = None, secret: str = "", timeout: float = 30.0):
        self.caller = caller_service
        self.urls = urls or ServiceUrls.from_env()
        self.secret = internal_secret(secret)
        self.timeout = timeout

    def _headers(self, authorization: str | None = None) -> dict[str, str]:
        headers = {"X-Service-Token": sign_service_token(self.caller, self.secret)}
        if authorization:
            headers["Authorization"] = authorization
        return headers

    def url_for(self, target: str) -> str:
        return getattr(self.urls, target)

    def request(
        self,
        target: str,
        method: str,
        path: str,
        *,
        authorization: str | None = None,
        params: dict[str, Any] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        base = self.url_for(target)
        url = f"{base}{path}"
        with httpx.Client(timeout=timeout or self.timeout) as client:
            resp = client.request(method, url, headers=self._headers(authorization), params=params, json=json)
        if resp.status_code >= 400:
            try:
                body = resp.json()
                detail = body.get("detail", resp.text)
            except Exception:
                detail = resp.text or f"Upstream {target} error"
            raise HTTPException(resp.status_code, detail)
        return resp

    def get_json(self, target: str, path: str, **kwargs: Any) -> Any:
        return self.request(target, "GET", path, **kwargs).json()

    def post_json(self, target: str, path: str, **kwargs: Any) -> Any:
        return self.request(target, "POST", path, **kwargs).json()
