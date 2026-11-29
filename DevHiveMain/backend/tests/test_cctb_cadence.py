"""Comprehensive tests for CCTB push-threshold cadence, mandatory widget validation, and immutable revision tracking."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import select
from app.config import Settings
from app.main import create_app
from app.models import MemoryChunk
from test_flow import FakeGitHub


SHA_1 = "1" * 40
SHA_2 = "2" * 40
SHA_3 = "3" * 40
SHA_4 = "4" * 40


class CadenceGitHub(FakeGitHub):
    def branches(self, owner, name):
        return [{"name": "main", "commit": {"sha": SHA_1}}]


class CCTBCadenceTests(unittest.TestCase):
    def setUp(self):
        import app.routes.repositories as repositories

        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'cadence.db').as_posix()}"
        self._prev_gh = repositories.GitHubClient
        repositories.GitHubClient = CadenceGitHub
        self.app = create_app(Settings(secret="testing-secret-at-least-32-characters-long", database_url=self.db_url))
        self.client = TestClient(self.app)

        reg = self.client.post(
            "/auth/register",
            json={"email": "lead@acme.dev", "name": "Lead Dev", "password": "correct horse battery staple"},
        )
        self.assertEqual(reg.status_code, 201, reg.text)
        self.owner_h = {"Authorization": "Bearer " + reg.json()["token"]}

        proj = self.client.post("/projects", json={"name": "Acme Core"}, headers=self.owner_h)
        self.project_id = proj.json()["id"]

        repo = self.client.post(
            f"/projects/{self.project_id}/repositories/from-url",
            json={"url": "https://github.com/other/public"},
            headers=self.owner_h,
        )
        self.assertEqual(repo.status_code, 201, repo.text)
        self.repo_id = repo.json()["id"]

    def tearDown(self):
        import app.routes.repositories as repositories

        repositories.GitHubClient = self._prev_gh
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def test_push_threshold_cadence_defaults_and_reset(self):
        # 1. Default policy is 3 dev pushes / 5 repo pushes / web create blocked
        pol = self.client.get(f"/projects/{self.project_id}/cctb-policy", headers=self.owner_h)
        self.assertEqual(pol.status_code, 200, pol.text)
        self.assertEqual(pol.json()["dev_push_threshold"], 3)
        self.assertEqual(pol.json()["repo_push_threshold"], 5)
        self.assertFalse(pol.json()["allow_web_create"])

        # 2. Customize cadence to 2 developer pushes and custom business defaults
        upd = self.client.put(
            f"/projects/{self.project_id}/cctb-policy",
            headers=self.owner_h,
            json={
                "dev_push_threshold": 2,
                "repo_push_threshold": 4,
                "enforcement_mode": "strict_gate",
                "allow_web_create": False,
                "default_business_before": "Default baseline before refactor.",
                "default_business_after": "Default measurable gain after push.",
            },
        )
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual(upd.json()["dev_push_threshold"], 2)

        # 3. Push #1 -> below threshold (1/2)
        p1 = self.client.post(
            f"/repositories/{self.repo_id}/pushes",
            headers=self.owner_h,
            json={
                "branch": "main",
                "head_sha": SHA_1,
                "commit_shas": [SHA_1],
                "files_changed": [{"path": "checkout/retry.py", "status": "modified", "additions": 4, "deletions": 1}],
                "commits": [{"sha": SHA_1, "message": "wip retry", "author": "Lead Dev"}],
            },
        )
        self.assertEqual(p1.status_code, 201, p1.text)
        self.assertEqual(p1.json()["dev_pushes"], 1)
        self.assertFalse(p1.json()["cctb_required"])

        # 4. Push #2 -> hits developer threshold (2/2), returns queued files & configured defaults
        p2 = self.client.post(
            f"/repositories/{self.repo_id}/pushes",
            headers=self.owner_h,
            json={
                "branch": "main",
                "head_sha": SHA_2,
                "base_sha": SHA_1,
                "commit_shas": [SHA_2],
                "files_changed": [{"path": "checkout/gateway.py", "status": "added", "additions": 20, "deletions": 0}],
                "commits": [{"sha": SHA_2, "message": "add gateway", "author": "Lead Dev"}],
            },
        )
        self.assertEqual(p2.status_code, 201, p2.text)
        self.assertEqual(p2.json()["dev_pushes"], 2)
        self.assertTrue(p2.json()["cctb_required"])
        self.assertEqual(len(p2.json()["pending_files"]), 2)
        self.assertEqual(p2.json()["defaults"]["business_before"], "Default baseline before refactor.")

        # 5. Web direct creation is blocked (403)
        web_blocked = self.client.post(
            f"/repositories/{self.repo_id}/cctb",
            headers=self.owner_h,
            json={
                "branch": "main",
                "sha": SHA_2,
                "thought": "Trying to write directly from web UI instead of desktop widget.",
                "source": "web",
            },
        )
        self.assertEqual(web_blocked.status_code, 403, web_blocked.text)

        # 6. Desktop widget rejects missing files_changed or short thoughts (422)
        no_files = self.client.post(
            f"/repositories/{self.repo_id}/cctb",
            headers=self.owner_h,
            json={
                "branch": "main",
                "sha": SHA_2,
                "thought": "Valid thought longer than ten characters.",
                "files_changed": [],
                "source": "desktop_widget",
            },
        )
        short_thought = self.client.post(
            f"/repositories/{self.repo_id}/cctb",
            headers=self.owner_h,
            json={
                "branch": "main",
                "sha": SHA_2,
                "thought": "short",
                "files_changed": [{"path": "checkout/gateway.py", "status": "added", "additions": 20, "deletions": 0}],
                "source": "desktop_widget",
            },
        )
        self.assertEqual(no_files.status_code, 422, no_files.text)
        self.assertEqual(short_thought.status_code, 422, short_thought.text)

        # Valid Desktop widget submission succeeds, fills business defaults, and resets counter
        created = self.client.post(
            f"/repositories/{self.repo_id}/cctb",
            headers=self.owner_h,
            json={
                "branch": "main",
                "sha": SHA_2,
                "thought": "Added circuit breaker threshold of 1800ms to prevent checkout cascades.",
                "code": "def route_charge(): ...",
                "comment": "# enforce idempotency across failover",
                "files_changed": p2.json()["pending_files"],
                "commit_range": f"{SHA_1[:9]}..{SHA_2[:9]}",
                "source": "desktop_widget",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        record_id = created.json()["id"]
        self.assertEqual(created.json()["revision"], 1)

        after_status = self.client.get(
            f"/repositories/{self.repo_id}/cctb/status", params={"branch": "main"}, headers=self.owner_h
        )
        self.assertEqual(after_status.json()["dev_pushes"], 0)
        self.assertFalse(after_status.json()["cctb_required"])

        # Edit from web UI preserves v1 desktop submission and appends v2
        edited = self.client.put(
            f"/repositories/{self.repo_id}/cctb/{record_id}",
            headers=self.owner_h,
            json={
                "thought": "Refined explanation in web UI: 1800ms p95 failover keeps carts responsive.",
                "code": "def route_charge(): ...",
                "comment": "# enforce idempotency across failover",
                "business_before": "Single PSP spikes dropped 4.2% of carts.",
                "business_after": "Automatic failover kept error rate < 0.18%.",
                "source": "web_edit",
            },
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["revision_count"], 2)

        revs = self.client.get(
            f"/repositories/{self.repo_id}/cctb/{record_id}/revisions", headers=self.owner_h
        )
        self.assertEqual(revs.status_code, 200, revs.text)
        versions = revs.json()["revisions"]
        self.assertEqual([r["version"] for r in versions], [1, 2])
        self.assertEqual(versions[0]["source"], "desktop_widget")
        self.assertIn("Added circuit breaker threshold", versions[0]["thought"])
        self.assertEqual(versions[1]["source"], "web_edit")
        self.assertEqual(len(versions[0]["files_changed"]), 2)

        with self.app.state.session_factory() as db:
            chunk = db.scalars(select(MemoryChunk).where(MemoryChunk.repository_id == self.repo_id)).first()
        self.assertIsNotNone(chunk)
        self.assertIn("checkout/retry.py", chunk.body)
        self.assertIn("checkout/gateway.py", chunk.body)

    def test_widget_rejects_zero_files_changed(self):
        bad = self.client.post(
            f"/repositories/{self.repo_id}/cctb",
            headers=self.owner_h,
            json={
                "branch": "main",
                "sha": SHA_4,
                "thought": "Valid thought explaining engineering decision thoroughly.",
                "files_changed": [],
                "source": "desktop_widget",
            },
        )
        self.assertIn(bad.status_code, (404, 422))
