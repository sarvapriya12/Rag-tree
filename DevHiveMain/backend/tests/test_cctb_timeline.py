"""Tests for CCTB (Code, Comments, Thought, Business Before/After), Timeline feeds, and file-compare."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from app.config import Settings
from app.main import create_app
from app.models import CommitRecord, MemoryChunk, TCCRecord
from helpers import give_github_token
from test_flow import FakeGitHub

SECRET = "testing-secret-at-least-32-characters-long"
PARENT_SHA = "1" * 40
MID_SHA = "b" * 40
NEW_SHA = "c" * 40


class CompareGitHub(FakeGitHub):
    fail_detail = False

    def commits(self, owner, name, branch, limit):
        return [{"sha": sha} for sha in (NEW_SHA, MID_SHA, PARENT_SHA)][:limit]

    def commit(self, owner, name, sha):
        if self.fail_detail:
            raise HTTPException(502, "GitHub unavailable")
        if sha == NEW_SHA:
            return {
                "sha": NEW_SHA,
                "parents": [{"sha": MID_SHA}],
                "author": {"login": "alice-dev"},
                "commit": {
                    "author": {"name": "Alice", "date": "2026-04-02T10:00:00Z"},
                    "message": "Speed up checkout retries",
                    "tree": {"sha": "a" * 40},
                },
                "files": [
                    {
                        "filename": "checkout/retry.py",
                        "status": "modified",
                        "additions": 4,
                        "deletions": 2,
                        "patch": "@@ -1,2 +1,4 @@\n-def retry(): return 1\n+def retry():\n+    # jitter avoids thundering herd\n+    return 3\n",
                    },
                    {
                        "filename": "checkout/metrics.py",
                        "status": "added",
                        "additions": 3,
                        "deletions": 0,
                        "patch": "@@ -0,0 +1,3 @@\n+def record():\n+    return True\n",
                    },
                ],
            }
        if sha == MID_SHA:
            return {
                "sha": MID_SHA,
                "parents": [{"sha": PARENT_SHA}],
                "author": {"login": "bob"},
                "commit": {
                    "author": {"name": "Bob", "date": "2026-04-01T10:00:00Z"},
                    "message": "Initial checkout service",
                    "tree": {"sha": "a" * 40},
                },
                "files": [{"filename": "checkout/retry.py", "status": "added", "additions": 1, "deletions": 0, "patch": "+def retry(): return 1"}],
            }
        return {
            "sha": PARENT_SHA,
            "parents": [],
            "author": {"login": "alice-dev"},
            "commit": {
                "author": {"name": "Alice", "date": "2026-03-31T10:00:00Z"},
                "message": "Init",
                "tree": {"sha": "a" * 40},
            },
            "files": [{"filename": "README.md", "status": "added", "additions": 1, "deletions": 0, "patch": "+# Repo"}],
        }

    def file(self, owner, name, ref, path):
        if ref == MID_SHA and path == "checkout/retry.py":
            return {"path": path, "branch": ref, "content": "def retry():\n    return 1\n", "sha": "before-blob"}
        if ref == NEW_SHA and path == "checkout/retry.py":
            return {
                "path": path,
                "branch": ref,
                "content": "def retry():\n    # jitter avoids thundering herd\n    return 3\n",
                "sha": "after-blob",
            }
        if ref == NEW_SHA and path == "checkout/metrics.py":
            return {"path": path, "branch": ref, "content": "def record():\n    return True\n", "sha": "metrics-blob"}
        return {"path": path, "branch": ref, "content": "# base\n", "sha": "other-blob"}


class CctbTimelineTest(unittest.TestCase):
    def setUp(self):
        CompareGitHub.fail_detail = False
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.patches = [
            patch("app.routes.auth.GitHubClient", CompareGitHub),
            patch("app.routes.repositories.GitHubClient", CompareGitHub),
        ]
        for item in self.patches:
            item.start()
        self.app = create_app(Settings(self.db_url, SECRET))
        self.client = TestClient(self.app)
        self.owner, self.owner_h = self._register("owner@example.com", "Olive Owner")
        self.project_id = self.client.post("/projects", headers=self.owner_h, json={"name": "Shop"}).json()["id"]
        give_github_token(self.app, self.owner["id"], "owner-token-long-enough")
        roles = {r["name"]: r["id"] for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_h).json()}
        self.roles = roles
        self.alpha = self._link("alpha")
        self.beta = self._link("beta")
        _, self.member_h = self._invite("member@example.com", "Mia Member", "Member")
        _, self.limited_h = self._invite("limited@example.com", "Lia Limited", "Member", [self.beta])
        _, self.outsider_h = self._register("outsider@example.com", "Otto Outsider")
        self.client.post(f"/repositories/{self.alpha}/sync", headers=self.owner_h, params={"branch": "main"})
        self.client.post(f"/repositories/{self.beta}/sync", headers=self.owner_h, params={"branch": "main"})

    def tearDown(self):
        self.client.close()
        for item in self.patches:
            item.stop()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def _register(self, email, name):
        res = self.client.post("/auth/register", json={"email": email, "password": "very-long-test-password", "name": name})
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        return body["user"], {"Authorization": f"Bearer {body['token']}"}

    def _invite(self, email, name, role_name, repository_ids=None):
        user, headers = self._register(email, name)
        payload = {"email": email, "role_id": self.roles[role_name]}
        if repository_ids is not None:
            payload["repository_ids"] = repository_ids
        self.client.post(f"/projects/{self.project_id}/people", headers=self.owner_h, json=payload)
        return user, headers

    def _link(self, name):
        res = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_h,
                               json={"github_owner": "team", "github_name": name})
        return res.json()["id"]

    def test_cctb_create_edit_optional_business_and_search(self):
        # Full CCTB with business before & after on alpha NEW_SHA
        first = self.client.post(f"/repositories/{self.alpha}/cctb", headers=self.member_h, json={
            "branch": "main",
            "sha": NEW_SHA,
            "thought": "Exponential backoff with jitter stops synchronized retry storms.",
            "code": "def retry(): return 3",
            "comment": "# jitter avoids thundering herd",
            "business_before": "Checkout retries timed out during flash sales (4.2% failure).",
            "business_after": "Peak checkout errors dropped below 0.3%.",
            "file_path": "checkout/retry.py",
        })
        self.assertEqual(first.status_code, 201, first.text)
        record_id = first.json()["id"]

        # CCTB without business goal (empty before/after allowed) on alpha MID_SHA
        second = self.client.post(f"/repositories/{self.alpha}/tcc", headers=self.owner_h, json={
            "branch": "main",
            "sha": MID_SHA,
            "thought": "Baseline retry stub before adding exponential backoff.",
            "code": "def retry(): return 1",
            "comment": "",
            "business_before": "",
            "business_after": "",
        })
        self.assertEqual(second.status_code, 201, second.text)

        # Verify MemoryChunk captures CCTB fields for search
        with self.app.state.session_factory() as db:
            chunk = db.scalars(select(MemoryChunk).join(CommitRecord, MemoryChunk.commit_id == CommitRecord.id).where(
                CommitRecord.repository_id == self.alpha, CommitRecord.sha == NEW_SHA, MemoryChunk.kind == "tcc"
            )).one()
        self.assertIn("Business before: Checkout retries timed out", chunk.body)
        self.assertIn("Business after: Peak checkout errors dropped", chunk.body)
        self.assertIn("Comment: # jitter avoids thundering herd", chunk.body)

        # Non-author member (limited_h can't see alpha -> 404; another member would get 403), owner can update
        edited = self.client.put(f"/repositories/{self.alpha}/cctb/{record_id}", headers=self.owner_h, json={
            "thought": "Exponential backoff with jitter stops synchronized retry storms.",
            "code": "def retry(): return 3",
            "comment": "# jitter avoids thundering herd",
            "business_before": "Checkout retries timed out during flash sales (4.2% failure).",
            "business_after": "Peak checkout errors dropped below 0.2% after rollout.",
            "file_path": "checkout/retry.py",
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["business_after"], "Peak checkout errors dropped below 0.2% after rollout.")

        # Ask / file-review exposes updated business context
        chat = self.client.post(f"/repositories/{self.alpha}/chat", headers=self.owner_h, json={
            "branch": "main", "message": "Why did checkout failure drop after rollout?"
        })
        self.assertEqual(chat.status_code, 200, chat.text)
        self.assertTrue(any(c["kind"] == "tcc" and "0.2%" in c["excerpt"] for c in chat.json()["citations"]))

    def test_project_and_repo_timeline_filters_and_permissions(self):
        self.client.post(f"/repositories/{self.alpha}/tcc", headers=self.owner_h, json={
            "branch": "main", "sha": NEW_SHA, "thought": "Alpha thought",
            "business_before": "Slow flow", "business_after": "2x conversion",
        })
        self.client.post(f"/repositories/{self.alpha}/tcc", headers=self.owner_h, json={
            "branch": "main", "sha": MID_SHA, "thought": "Alpha refactor only",
        })
        self.client.post(f"/repositories/{self.beta}/tcc", headers=self.owner_h, json={
            "branch": "main", "sha": NEW_SHA, "thought": "Beta thought",
        })

        proj_all = self.client.get(f"/projects/{self.project_id}/timeline", headers=self.owner_h).json()
        self.assertEqual(proj_all["total"], 3)
        self.assertEqual([p["cctb"]["thought"] for p in proj_all["points"]], ["Alpha thought", "Beta thought", "Alpha refactor only"])

        biz_only = self.client.get(f"/projects/{self.project_id}/timeline", headers=self.owner_h,
                                   params={"business_only": "true"}).json()
        self.assertEqual([p["cctb"]["thought"] for p in biz_only["points"]], ["Alpha thought"])

        repo_asc = self.client.get(f"/repositories/{self.alpha}/timeline", headers=self.owner_h,
                                   params={"branch": "main", "order": "asc"}).json()
        self.assertEqual([p["sha"] for p in repo_asc["points"]], [MID_SHA, NEW_SHA])

        # Limited member only sees beta
        limited_proj = self.client.get(f"/projects/{self.project_id}/timeline", headers=self.limited_h).json()
        self.assertEqual([p["repository_id"] for p in limited_proj["points"]], [self.beta])
        self.assertEqual(self.client.get(f"/projects/{self.project_id}/timeline", headers=self.outsider_h).status_code, 404)

    def test_file_compare_before_after_and_offline_fallback(self):
        mod = self.client.get(f"/repositories/{self.alpha}/history/{NEW_SHA}/file-compare",
                              headers=self.member_h, params={"branch": "main", "path": "checkout/retry.py"})
        self.assertEqual(mod.status_code, 200, mod.text)
        body = mod.json()
        self.assertEqual(body["parent_sha"], MID_SHA)
        self.assertEqual(body["before_content"], "def retry():\n    return 1\n")
        self.assertIn("# jitter avoids thundering herd", body["after_content"])
        self.assertEqual(len(body["files"]), 2)

        added = self.client.get(f"/repositories/{self.alpha}/history/{NEW_SHA}/file-compare",
                                headers=self.member_h, params={"branch": "main", "path": "checkout/metrics.py"}).json()
        self.assertEqual(added["before_content"], "")
        self.assertIn("File was newly created", added["before_note"])
        self.assertIn("def record()", added["after_content"])

        # Simulate GitHub outage -> falls back gracefully with stored commit diff/files
        CompareGitHub.fail_detail = True
        fallback = self.client.get(f"/repositories/{self.alpha}/history/{NEW_SHA}/file-compare",
                                   headers=self.member_h, params={"branch": "main"})
        self.assertEqual(fallback.status_code, 200, fallback.text)
        self.assertIsNotNone(fallback.json()["fallback_reason"])
        self.assertTrue(fallback.json()["files"])

    def test_startup_adds_missing_cctb_columns_to_legacy_db(self):
        legacy_path = Path(self.tmp.name) / "legacy.db"
        conn = sqlite3.connect(legacy_path)
        try:
            conn.execute(
                "CREATE TABLE tcc_records (id TEXT PRIMARY KEY, commit_id TEXT, user_id TEXT, "
                "thought TEXT, change_summary TEXT, comment TEXT, created_at TEXT)"
            )
            conn.execute("CREATE TABLE explain_runs (id TEXT PRIMARY KEY)")
            conn.execute("CREATE TABLE explain_parts (id INTEGER PRIMARY KEY, run_id TEXT, seq INTEGER)")
            conn.commit()
        finally:
            conn.close()
        app2 = create_app(Settings(f"sqlite:///{legacy_path.as_posix()}", SECRET))
        try:
            insp = inspect(app2.state.engine)
            cols = {c["name"] for c in insp.get_columns("tcc_records")}
            self.assertTrue({"code", "file_path", "business_before", "business_after", "updated_at"} <= cols)
            self.assertIn("rev", {c["name"] for c in insp.get_columns("explain_runs")})
            self.assertIn("rev", {c["name"] for c in insp.get_columns("explain_parts")})
        finally:
            app2.state.engine.dispose()


if __name__ == "__main__":
    unittest.main()
