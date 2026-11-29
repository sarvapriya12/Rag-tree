"""End-to-end tests for the Python Desktop Widget (real Git repo + bare remote + cadence + tkinter UI smoke)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")

BACKEND = Path(r"D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\backend")
DEVHIVE_ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))
sys.path.insert(0, str(DEVHIVE_ROOT))

import httpx
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from desktop import git_ops
from desktop.client import DesktopApiClient
from desktop.controller import DesktopController, ValidationError
from test_flow import FakeGitHub


class BareRemoteTests(unittest.TestCase):
    def setUp(self):
        import app.routes.repositories as repositories

        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.remote_dir = self.base / "remote.git"
        self.local_dir = self.base / "local_repo"
        self.remote_dir.mkdir()
        git_ops.run_git(self.remote_dir, ["init", "--bare"])
        git_ops.run_git(self.base, ["clone", str(self.remote_dir), str(self.local_dir)])
        git_ops.run_git(self.local_dir, ["config", "user.email", "dev@acme.io"])
        git_ops.run_git(self.local_dir, ["config", "user.name", "Alice Dev"])
        git_ops.run_git(self.local_dir, ["checkout", "-b", "main"])
        (self.local_dir / "README.md").write_text("# Init\n", encoding="utf-8")
        git_ops.stage_paths(self.local_dir)
        git_ops.commit_staged(self.local_dir, "initial commit")
        git_ops.run_git(self.local_dir, ["push", "-u", "origin", "main"])

        self.db_url = f"sqlite:///{(self.base / 'desktop_e2e.db').as_posix()}"
        self._prev_gh = repositories.GitHubClient
        repositories.GitHubClient = FakeGitHub
        self.app = create_app(Settings(secret="testing-secret-at-least-32-characters-long", database_url=self.db_url))
        self.fastapi_client = TestClient(self.app)

        # Bridge DesktopApiClient directly to in-process ASGI TestClient
        transport = httpx.MockTransport(lambda req: self._forward(req))
        self.api = DesktopApiClient("http://testserver", transport=transport)
        self.ctrl = DesktopController(self.api)

        reg = self.fastapi_client.post(
            "/auth/register",
            json={"email": "alice@acme.io", "name": "Alice Dev", "password": "correct horse battery staple"},
        )
        self.api.token = reg.json()["token"]
        proj = self.api._check(self.api._client.post("/projects", json={"name": "Acme Desktop"}, headers=self.api._headers()))
        self.project_id = proj["id"]
        repo = self.api._check(
            self.api._client.post(
                f"/projects/{self.project_id}/repositories/from-url",
                json={"url": "https://github.com/other/public"},
                headers=self.api._headers(),
            )
        )
        self.repo_id = repo["id"]
        # Configure threshold=2 dev pushes for fast E2E verification
        self.api._check(
            self.api._client.put(
                f"/projects/{self.project_id}/cctb-policy",
                json={
                    "dev_push_threshold": 2,
                    "repo_push_threshold": 4,
                    "enforcement_mode": "soft_gate",
                    "allow_web_create": False,
                    "default_business_before": "Default baseline before refactor.",
                    "default_business_after": "Default business improvement after push.",
                },
                headers=self.api._headers(),
            )
        )

    def _forward(self, request: httpx.Request) -> httpx.Response:
        resp = self.fastapi_client.request(
            request.method,
            request.url.raw_path.decode("ascii"),
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(resp.status_code, headers=resp.headers, content=resp.content)

    def tearDown(self):
        import app.routes.repositories as repositories

        repositories.GitHubClient = self._prev_gh
        self.api.close()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def test_interactive_git_push_triggers_mandatory_cctb_and_resets(self):
        # Modify file 1 -> stage -> commit -> push #1 (below threshold)
        (self.local_dir / "retry.py").write_text("# jitter\ndef delay():\n    return 0.25\n", encoding="utf-8")
        changes = git_ops.working_changes(self.local_dir)
        self.assertEqual([c.path for c in changes], ["retry.py"])
        self.ctrl.stage(self.local_dir, ["retry.py"])
        self.ctrl.commit(self.local_dir, "add retry backoff")
        res1 = self.ctrl.push(self.local_dir, self.repo_id)
        self.assertFalse(res1["blocked"])
        self.assertFalse(res1["cctb_required"])
        self.assertEqual(self.ctrl.snapshot.dev_pushes, 1)

        # Modify file 2 -> stage -> commit -> push #2 -> hits threshold!
        (self.local_dir / "gateway.py").write_text("def route():\n    return 'adyen'\n", encoding="utf-8")
        self.ctrl.stage(self.local_dir)
        self.ctrl.commit(self.local_dir, "add failover route")
        res2 = self.ctrl.push(self.local_dir, self.repo_id)
        self.assertTrue(res2["cctb_required"])
        self.assertEqual(self.ctrl.snapshot.dev_pushes, 2)
        tracked_paths = {f["path"] for f in self.ctrl.snapshot.pending_files}
        self.assertIn("retry.py", tracked_paths)
        self.assertIn("gateway.py", tracked_paths)

        # Validation rejects empty changed files and short thoughts
        with self.assertRaises(ValidationError):
            DesktopController.validate_cctb_inputs(files_changed=[], thought="Long enough engineering thought.", business_before="", business_after="")
        with self.assertRaises(ValidationError):
            DesktopController.validate_cctb_inputs(files_changed=self.ctrl.snapshot.pending_files, thought="too short", business_before="", business_after="")

        # Submit CCTB with mandatory files + thoughts -> uses defaults if business fields left empty & resets push counter
        created = self.ctrl.submit_cctb(
            self.local_dir,
            self.repo_id,
            files_changed=self.ctrl.snapshot.pending_files,
            thought="Added retry jitter and Adyen failover to protect peak flash-sale checkout.",
        )
        self.assertEqual(created["revision"], 1)
        self.assertEqual(self.ctrl.snapshot.dev_pushes, 0)
        self.assertFalse(self.ctrl.snapshot.cctb_required)

    def test_tkinter_floating_pill_and_rectangle_smoke(self):
        import tkinter as tk
        from desktop.ui import DevHiveDesktopApp

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"No GUI display available: {exc}")
        app = DevHiveDesktopApp(root=root, api_client=self.api)
        self.assertFalse(app.expanded)
        app.toggle_expanded(True)
        self.assertTrue(app.expanded)
        app._switch_tab("cctb")
        self.assertEqual(app.active_tab, "cctb")
        app.toggle_expanded(False)
        self.assertFalse(app.expanded)
        root.destroy()
