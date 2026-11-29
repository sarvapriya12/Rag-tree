"""End-to-end verification tests for DevHive's 5-microservice architecture."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

DEVHIVE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEVHIVE_ROOT))
sys.path.insert(0, str(DEVHIVE_ROOT / "shared"))
sys.path.insert(0, str(DEVHIVE_ROOT / "backend"))
sys.path.insert(0, str(DEVHIVE_ROOT / "backend" / "tests"))

from devhive_shared.config import ServiceUrls  # noqa: E402
from devhive_shared.topology import SERVICE_TABLES  # noqa: E402
from services.ai_orchestrator.app import create_ai_app  # noqa: E402
from services.gateway.app import create_gateway_app, resolve_service  # noqa: E402
from services.identity.app import create_identity_app  # noqa: E402
from services.indexer.app import create_indexer_app  # noqa: E402
from services.timeline.app import create_timeline_app  # noqa: E402
from test_insights import InsightGitHub  # noqa: E402


class _MeshTransport:
    """In-memory ASGI transport mesh wiring all 5 microservices cleanly via HTTP semantics."""

    def __init__(self, tmp_path: Path):
        self.secret = "test-microservice-shared-secret-32chars"
        self.urls = ServiceUrls.from_env()
        self.apps = {
            "identity": create_identity_app(
                f"sqlite:///{(tmp_path / 'identity.db').as_posix()}", urls=self.urls, secret=self.secret
            ),
            "indexer": create_indexer_app(
                f"sqlite:///{(tmp_path / 'indexer.db').as_posix()}", urls=self.urls, secret=self.secret
            ),
            "timeline": create_timeline_app(
                f"sqlite:///{(tmp_path / 'timeline.db').as_posix()}", urls=self.urls, secret=self.secret
            ),
            "ai_orchestrator": create_ai_app(
                f"sqlite:///{(tmp_path / 'ai_orchestrator.db').as_posix()}", urls=self.urls, secret=self.secret
            ),
        }

        def async_client(target: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.apps[target]),
                base_url=getattr(self.urls, target),
            )

        def sync_rpc_request(rpc_self, target, method, path, *, authorization=None, params=None, json=None, timeout=None):
            client = TestClient(self.apps[target])
            resp = client.request(
                method,
                path,
                headers=rpc_self._headers(authorization),
                params=params,
                json=json,
            )
            if resp.status_code >= 400:
                from fastapi import HTTPException
                try:
                    detail = resp.json().get("detail", resp.text)
                except Exception:
                    detail = resp.text
                raise HTTPException(resp.status_code, detail)
            return resp

        self._patch = patch("devhive_shared.rpc.ServiceClient.request", new=sync_rpc_request)
        self._patch.start()
        self.gateway = create_gateway_app(urls=self.urls, secret=self.secret, client_factory=async_client)

    def close(self):
        self._patch.stop()
        for app in self.apps.values():
            app.state.engine.dispose()


def _tables_in(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    finally:
        conn.close()


class MicroserviceArchitectureTests(unittest.TestCase):
    def test_strict_table_isolation_and_internal_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mesh = _MeshTransport(tmp_path)
            try:
                for svc_name, expected in SERVICE_TABLES.items():
                    actual = _tables_in(tmp_path / f"{svc_name}.db")
                    self.assertEqual(set(expected), actual)

                all_sets = [set(v) for v in SERVICE_TABLES.values()]
                self.assertEqual(sum(len(s) for s in all_sets), len(set().union(*all_sets)))

                id_client = TestClient(mesh.apps["identity"])
                unauth = id_client.post("/internal/authorize", json={})
                self.assertEqual(unauth.status_code, 401)
            finally:
                mesh.close()

    def test_gateway_routing_table(self):
        self.assertEqual(resolve_service("/auth/login"), "identity")
        self.assertEqual(resolve_service("/projects/p1/people"), "identity")
        self.assertEqual(resolve_service("/projects/p1/repositories/from-url"), "indexer")
        self.assertEqual(resolve_service("/repositories/r1/sync"), "indexer")
        self.assertEqual(resolve_service("/repositories/r1/guide"), "indexer")
        self.assertEqual(resolve_service("/repositories/r1/feed"), "timeline")
        self.assertEqual(resolve_service("/repositories/r1/pushes"), "timeline")
        self.assertEqual(resolve_service("/repositories/r1/cctb"), "timeline")
        self.assertEqual(resolve_service("/repositories/r1/cctb/status"), "timeline")
        self.assertEqual(resolve_service("/projects/p1/cctb-policy"), "identity")
        self.assertEqual(resolve_service("/projects/p1/timeline"), "timeline")
        self.assertEqual(resolve_service("/repositories/r1/chat"), "ai_orchestrator")
        self.assertEqual(resolve_service("/repositories/r1/explain-runs"), "ai_orchestrator")

    def test_end_to_end_gateway_microservice_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            prev_emb = os.environ.get("DEVHIVE_EMBEDDING_MODEL")
            os.environ["DEVHIVE_EMBEDDING_MODEL"] = ""
            mesh = _MeshTransport(Path(tmp))
            try:
                client = TestClient(mesh.gateway)

                # 1. Aggregated health check across gateway + all 4 microservices
                health = client.get("/health")
                self.assertEqual(health.status_code, 200)
                hdata = health.json()
                self.assertEqual(hdata["status"], "ok")
                self.assertEqual(set(hdata["services"]), {"identity", "indexer", "timeline", "ai_orchestrator"})

                # 2. Register user via identity-service through gateway
                reg = client.post(
                    "/auth/register",
                    json={"email": "micro@example.com", "name": "Maya Mesh", "password": "secure-mesh-password-123"},
                )
                self.assertEqual(reg.status_code, 201, reg.text)
                headers = {"Authorization": f"Bearer {reg.json()['token']}"}

                # 3. Create workspace via identity-service
                proj = client.post("/projects", json={"name": "Mesh Workspace"}, headers=headers)
                self.assertEqual(proj.status_code, 201, proj.text)
                project_id = proj.json()["id"]

                # 4. Link + sync repository via indexer-service
                with patch("app.github.GitHubClient", InsightGitHub):
                    repo = client.post(
                        f"/projects/{project_id}/repositories/from-url",
                        json={"url": "https://github.com/other/public"},
                        headers=headers,
                    )
                    self.assertEqual(repo.status_code, 201, repo.text)
                    repo_id = repo.json()["id"]
                    branch = repo.json()["default_branch"]

                    sync = client.post(f"/repositories/{repo_id}/sync?branch={branch}", headers=headers)
                    self.assertEqual(sync.status_code, 200, sync.text)

                # 5. Gateway composite workspace overview across identity + indexer + timeline
                overview = client.get(f"/projects/{project_id}/overview", headers=headers)
                self.assertEqual(overview.status_code, 200, overview.text)
                ov = overview.json()
                self.assertEqual(ov["project"]["name"], "Mesh Workspace")
                self.assertEqual(len(ov["repositories"]), 1)
                self.assertTrue(ov["checklist"]["synced_any"])
                self.assertFalse(ov["checklist"]["asked_any"])

                # 6. Timeline / CCTB creation + Project Timeline query across timeline + indexer + identity
                feed = client.get(f"/repositories/{repo_id}/feed?branch={branch}", headers=headers)
                self.assertEqual(feed.status_code, 200, feed.text)
                commits = feed.json()["commits"]
                self.assertGreaterEqual(len(commits), 1)

                cctb = client.post(
                    f"/repositories/{repo_id}/cctb",
                    json={
                        "branch": branch,
                        "sha": commits[0]["sha"],
                        "thought": "Isolated face confidence thresholds into config for safe tuning.",
                        "comment": "// Keep false positive rate bounded",
                        "code": "if (score >= 0.58) keep();",
                        "business_before": "Frequent manual re-crops needed",
                        "business_after": "Higher first-pass match rate",
                    },
                    headers=headers,
                )
                self.assertEqual(cctb.status_code, 201, cctb.text)
                record_id = cctb.json()["id"]

                # Desktop push tracking + policy + revision audit across identity + indexer + timeline
                pol = client.put(
                    f"/projects/{project_id}/cctb-policy",
                    json={"dev_push_threshold": 1, "repo_push_threshold": 5, "enforcement_mode": "soft_gate"},
                    headers=headers,
                )
                self.assertEqual(pol.status_code, 200, pol.text)
                pushed = client.post(
                    f"/repositories/{repo_id}/pushes",
                    json={
                        "branch": branch,
                        "head_sha": "f" * 40,
                        "commit_shas": ["f" * 40],
                        "files_changed": [{"path": "src/detect.cpp", "status": "modified", "additions": 3, "deletions": 1}],
                    },
                    headers=headers,
                )
                self.assertEqual(pushed.status_code, 201, pushed.text)
                self.assertTrue(pushed.json()["cctb_required"])

                revs = client.get(f"/repositories/{repo_id}/cctb/{record_id}/revisions", headers=headers)
                self.assertEqual(revs.status_code, 200, revs.text)
                self.assertEqual(len(revs.json()["revisions"]), 1)

                tl = client.get(f"/projects/{project_id}/timeline", headers=headers)
                self.assertEqual(tl.status_code, 200, tl.text)
                self.assertEqual(tl.json()["total"], 1)
                self.assertEqual(tl.json()["points"][0]["business_after"], "Higher first-pass match rate")

                # 7. Ask RAG question through ai_orchestrator (queries indexer + timeline + identity)
                ask = client.post(
                    f"/repositories/{repo_id}/chat",
                    json={"message": "Where is detectFaces implemented?", "branch": branch, "depth": "medium"},
                    headers=headers,
                )
                self.assertEqual(ask.status_code, 200, ask.text)
                self.assertTrue("detectFaces" in ask.json()["answer"] or "detect" in ask.json()["answer"])

                # 8. Confirm question logged cleanly inside timeline-service
                qs = client.get(f"/repositories/{repo_id}/questions?branch={branch}", headers=headers)
                self.assertEqual(qs.status_code, 200)
                self.assertEqual(len(qs.json()), 1)

                # 9. Gateway overview now reflects asked_any == True via timeline RPC
                ov2 = client.get(f"/projects/{project_id}/overview", headers=headers).json()
                self.assertTrue(ov2["checklist"]["asked_any"])
            finally:
                mesh.close()
                if prev_emb is None:
                    os.environ.pop("DEVHIVE_EMBEDDING_MODEL", None)
                else:
                    os.environ["DEVHIVE_EMBEDDING_MODEL"] = prev_emb


if __name__ == "__main__":
    unittest.main()
