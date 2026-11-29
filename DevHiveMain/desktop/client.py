"""HTTP API client and persistent local state for the DevHive Desktop Widget."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import httpx


DEFAULT_STATE_PATH = Path.home() / ".devhive" / "desktop_state.json"


def load_desktop_state(path: Path = DEFAULT_STATE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {
            "base_url": "http://127.0.0.1:8000",
            "token": "",
            "user_name": "",
            "project_id": "",
            "repository_id": "",
            "repo_dir": "",
            "pos_x": None,
            "pos_y": None,
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_desktop_state(state: dict[str, Any], path: Path = DEFAULT_STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


class DesktopApiClient:
    """Thin synchronous API wrapper supporting either a live URL or ASGI/TestClient transport."""

    def __init__(self, base_url: str, token: str = "", transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = httpx.Client(base_url=self.base_url, transport=transport, timeout=20.0)

    def _headers(self) -> dict[str, str]:
        headers = {"X-DevHive-Client": "desktop_widget"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _check(self, response: httpx.Response) -> Any:
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text
            raise RuntimeError(str(detail or f"Request failed ({response.status_code})"))
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def login(self, email: str, password: str) -> dict[str, Any]:
        data = self._check(self._client.post("/auth/login", json={"email": email, "password": password}))
        self.token = data["token"]
        return data

    def me(self) -> dict[str, Any]:
        return self._check(self._client.get("/auth/me", headers=self._headers()))

    def list_projects(self) -> list[dict[str, Any]]:
        return self._check(self._client.get("/projects", headers=self._headers()))

    def list_repositories(self, project_id: str) -> list[dict[str, Any]]:
        return self._check(self._client.get(f"/projects/{project_id}/repositories", headers=self._headers()))

    def get_cctb_status(self, repo_id: str, branch: str | None = None) -> dict[str, Any]:
        params = {"branch": branch} if branch else None
        return self._check(self._client.get(f"/repositories/{repo_id}/cctb/status", params=params, headers=self._headers()))

    def report_push(self, repo_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._check(self._client.post(f"/repositories/{repo_id}/pushes", json=payload, headers=self._headers()))

    def submit_cctb(self, repo_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._check(self._client.post(f"/repositories/{repo_id}/cctb", json=payload, headers=self._headers()))

    def close(self) -> None:
        self._client.close()
