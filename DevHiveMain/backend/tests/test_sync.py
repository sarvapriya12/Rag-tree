"""Sync lock, sync status and coverage (WP-B03).

The concurrency tests start real threads behind a barrier and hold the winning sync inside the fake GitHub
client until every other caller has been turned away, so the second caller really arrives while the first runs.
`test_the_race_test_catches_a_missing_lock` turns the lock off and shows the same setup then breaks.
"""

import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from app import sync_jobs
from app.config import Settings
from app.main import create_app
from app.models import (AuditEvent, BranchGraphState, BranchSnapshot, BranchSyncStatus, CommitRecord, Project,
                        Repository, User, WeeklySyncRun)
from app.scheduler import run_due_sync
from app.sync_jobs import SyncBusy, coverage_for, coverage_note, run_sync, status_json
from app.syncing import sync_branch
from helpers import give_github_token
from test_flow import FakeGitHub, SHA

SECRET = "testing-secret-at-least-32-characters-long"
DUE = datetime(2026, 10, 17, 20, 31, tzinfo=timezone.utc)  # Sunday, 02:01 India time


class Crash(BaseException):
    """Stands in for a process that dies mid-sync: it is not an Exception, so no handler records it."""


class Fake(FakeGitHub):
    """FakeGitHub with switches. State is on the class because the app builds a new client per request."""
    gates: dict = {}      # repository name -> Event that commits() waits on
    entered: dict = {}    # repository name -> Event set when commits() is reached
    fail_on: dict = {}    # repository name -> exception commits() raises
    calls: list = []      # repository name of every commits() call
    meet = None           # a Barrier that commit() waits on (only the missing-lock test sets it)
    files = None          # list of paths for tree(); None keeps the single-file tree
    truncated = False
    unreadable: set = set()

    @classmethod
    def reset(cls):
        cls.gates, cls.entered, cls.fail_on, cls.calls = {}, {}, {}, []
        cls.meet, cls.files, cls.truncated, cls.unreadable = None, None, False, set()

    def commits(self, owner, name, branch, limit):
        Fake.calls.append(name)
        if name in Fake.entered:
            Fake.entered[name].set()
        gate = Fake.gates.get(name)
        if gate is not None and not gate.wait(20):
            raise RuntimeError("the test never opened the gate")
        if name in Fake.fail_on:
            raise Fake.fail_on[name]
        return super().commits(owner, name, branch, limit)

    def commit(self, owner, name, sha):
        if Fake.meet is not None:
            Fake.meet.wait()
        return super().commit(owner, name, sha)

    def tree(self, owner, name, sha):
        if Fake.files is None:
            return {**super().tree(owner, name, sha), "truncated": Fake.truncated}
        return {"truncated": Fake.truncated,
                "tree": [{"path": path, "type": "blob", "size": 40} for path in Fake.files]}

    def file(self, owner, name, branch, path):
        if path in Fake.unreadable:
            raise HTTPException(422, "too large")
        return super().file(owner, name, branch, path)


def wait_until(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    return check()


class SyncTestCase(unittest.TestCase):
    def setUp(self):
        Fake.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.patches = [patch("app.routes.auth.GitHubClient", Fake), patch("app.routes.repositories.GitHubClient", Fake)]
        for item in self.patches:
            item.start()
        self.apps = []
        self.app = self.make_app()
        self.client = TestClient(self.app)
        self.owner_headers = self.register("owner@example.com", "Owner")
        self.outsider_headers = self.register("outsider@example.com", "Outsider")
        project = self.client.post("/projects", headers=self.owner_headers, json={"name": "Demo"})
        self.assertEqual(project.status_code, 201, project.text)
        self.project_id = project.json()["id"]
        owner_id = self.client.get("/auth/me", headers=self.owner_headers).json()["id"]
        give_github_token(self.app, owner_id, "owner-github-token-with-many-characters")
        self.alpha = self.link("alpha")

    def tearDown(self):
        # A test that fails with a sync still held must not leak its slot into the next test.
        for gate in Fake.gates.values():
            gate.set()
        wait_until(lambda: not sync_jobs._RUNNING, 5)
        sync_jobs._RUNNING.clear()
        sync_jobs._STAGE.clear()
        self.client.close()
        for item in self.patches:
            item.stop()
        for app in self.apps:
            app.state.engine.dispose()
        self.tmp.cleanup()

    def make_app(self, **options):
        app = create_app(Settings(self.db_url, SECRET, **options))
        self.apps.append(app)
        return app

    def register(self, email, name):
        response = self.client.post("/auth/register", json={"email": email, "name": name,
                                                            "password": "very-long-test-password"})
        self.assertEqual(response.status_code, 201, response.text)
        return {"Authorization": "Bearer " + response.json()["token"]}

    def link(self, name):
        response = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_headers,
                                    json={"github_owner": "team", "github_name": name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def post_sync(self, repo_id=None, client=None, branch="main", **params):
        return (client or self.client).post(f"/repositories/{repo_id or self.alpha}/sync",
                                            headers=self.owner_headers, params={"branch": branch, **params})

    def status(self, repo_id=None, branch="main", client=None):
        response = (client or self.client).get(f"/repositories/{repo_id or self.alpha}/sync-status",
                                               headers=self.owner_headers, params={"branch": branch})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def github_for(self, db, repo, project):
        return Fake("token")

    def direct(self, repo_id=None, branch="main", trigger="manual", app=None):
        """run_sync without HTTP, as the scheduler calls it."""
        app = app or self.app
        return run_sync(app.state.session_factory, app.state.settings, repo_id or self.alpha, branch,
                        actor_id=None, trigger=trigger, limit=10, github_for=self.github_for)

    def count_commits(self, sha=SHA, repo_id=None):
        with self.app.state.session_factory() as db:
            return db.scalar(select(func.count()).select_from(CommitRecord).where(
                CommitRecord.repository_id == (repo_id or self.alpha), CommitRecord.sha == sha))

    def launch(self, count, work):
        """Start `count` threads that all call `work()` at the same instant; returns (threads, outcomes)."""
        barrier, outcomes = threading.Barrier(count), []

        def body():
            barrier.wait()
            try:
                outcomes.append(work())
            except BaseException as exc:
                outcomes.append(exc)

        threads = [threading.Thread(target=body, daemon=True) for _ in range(count)]
        for thread in threads:
            thread.start()
        return threads, outcomes


class LockTest(SyncTestCase):
    def test_second_sync_is_turned_away_while_the_first_runs(self):
        Fake.gates["alpha"], Fake.entered["alpha"] = threading.Event(), threading.Event()
        outcome = []
        first = threading.Thread(target=lambda: outcome.append(self.direct()), daemon=True)
        first.start()
        self.assertTrue(Fake.entered["alpha"].wait(10), "the first sync never reached GitHub")
        self.assertTrue(sync_jobs.is_running(self.alpha, "main"))
        self.assertEqual(sync_jobs.running_branches(self.alpha), ["main"])
        self.assertEqual(sync_jobs.stage(self.alpha, "main"), "commits")
        with self.assertRaises(SyncBusy):
            self.direct()
        busy = self.post_sync()
        self.assertEqual(busy.status_code, 409, busy.text)
        self.assertEqual(busy.json()["detail"], "This branch is already syncing. Wait for it to finish.")
        busy = self.post_sync(background="true")
        self.assertEqual(busy.status_code, 409, busy.text)
        status = self.status()
        self.assertEqual((status["state"], status["stage"], status["trigger"]), ("running", "commits", "manual"))
        self.assertIsNotNone(status["started_at"])
        self.assertIsNone(status["finished_at"])
        # Another branch of the same repository is not blocked by this one.
        self.assertFalse(sync_jobs.is_running(self.alpha, "feature/work"))
        Fake.gates["alpha"].set()
        first.join(20)
        self.assertFalse(first.is_alive())
        self.assertEqual(len(outcome), 1, outcome)
        self.assertFalse(sync_jobs.is_running(self.alpha, "main"))
        self.assertIsNone(sync_jobs.stage(self.alpha, "main"))
        self.assertEqual(self.count_commits(), 1)
        self.assertEqual(self.status()["state"], "done")
        self.assertEqual(self.post_sync().status_code, 200)  # the slot is free again

    def test_six_simultaneous_syncs_leave_one_winner_and_five_busy(self):
        Fake.gates["alpha"] = threading.Event()
        threads, outcomes = self.launch(6, self.direct)
        # The winner is held inside GitHub until all five others have arrived and been refused.
        self.assertTrue(wait_until(lambda: sum(isinstance(o, SyncBusy) for o in outcomes) == 5),
                        f"callers that were refused: {outcomes}")
        self.assertTrue(sync_jobs.is_running(self.alpha, "main"))
        Fake.gates["alpha"].set()
        for thread in threads:
            thread.join(30)
        self.assertEqual(len(outcomes), 6)
        busy = [o for o in outcomes if isinstance(o, SyncBusy)]
        done = [o for o in outcomes if isinstance(o, dict)]
        self.assertEqual((len(busy), len(done)), (5, 1), outcomes)
        self.assertEqual(Fake.calls.count("alpha"), 1)  # GitHub was asked once, not six times
        self.assertEqual(self.count_commits(), 1)

    def test_simultaneous_requests_give_one_200_and_409s_never_a_500(self):
        Fake.gates["alpha"] = threading.Event()
        clients = [TestClient(self.app) for _ in range(5)]
        index, lock = iter(range(5)), threading.Lock()

        def request():
            with lock:
                mine = clients[next(index)]
            return self.post_sync(client=mine).status_code

        threads, outcomes = self.launch(5, request)
        self.assertTrue(wait_until(lambda: sum(o == 409 for o in outcomes) == 4), f"statuses so far: {outcomes}")
        Fake.gates["alpha"].set()
        for thread in threads:
            thread.join(30)
        for client in clients:
            client.close()
        self.assertEqual(sorted(outcomes), [200, 409, 409, 409, 409])
        self.assertEqual(self.count_commits(), 1)
        self.assertEqual(self.status()["state"], "done")

    def test_the_race_test_catches_a_missing_lock(self):
        """With the lock off, the setup above must break: that shows the other tests do exercise the race."""
        Fake.meet = threading.Barrier(2, timeout=10)  # both syncs pass the commit lookup before either saves
        with patch.object(sync_jobs, "_take", lambda key: None):
            threads, outcomes = self.launch(2, self.direct)
            for thread in threads:
                thread.join(60)
        self.assertEqual(len(outcomes), 2)
        self.assertFalse(any(isinstance(o, SyncBusy) for o in outcomes))
        broken = [o for o in outcomes if isinstance(o, Exception)]
        self.assertTrue(broken, f"two unlocked syncs both succeeded: {outcomes}")
        self.assertLessEqual(self.count_commits(), 1)  # the database refuses the duplicate commit row


class BackgroundTest(SyncTestCase):
    def test_background_sync_returns_202_then_reports_done(self):
        started = self.post_sync(background="true")
        self.assertEqual(started.status_code, 202, started.text)
        body = started.json()
        self.assertEqual(set(body), {"branch", "state", "trigger", "started_at"})
        self.assertEqual((body["branch"], body["state"], body["trigger"]), ("main", "running", "manual"))
        self.assertTrue(body["started_at"].endswith("+00:00"), body["started_at"])
        status = wait_until(lambda: (lambda s: s if s["state"] == "done" else None)(self.status()))
        self.assertIsNotNone(status, "the background sync never finished")
        self.assertGreaterEqual(status["imported"], 1)
        self.assertTrue(status["coverage"]["known"])
        self.assertIsNone(status["error"])
        self.assertIsNone(status["stage"])
        self.assertEqual(status["head_sha"], SHA)
        self.assertIsNotNone(status["last_success_at"])
        self.assertEqual(self.count_commits(), 1)

    def test_background_double_start_gives_one_202_then_409_and_runs_once(self):
        Fake.gates["alpha"], Fake.entered["alpha"] = threading.Event(), threading.Event()
        first = self.post_sync(background="true")
        self.assertEqual(first.status_code, 202, first.text)
        self.assertTrue(Fake.entered["alpha"].wait(10))
        second = self.post_sync(background="true")
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(self.status()["state"], "running")  # the refused start did not disturb the row
        self.assertEqual(self.status()["stage"], "commits")
        Fake.gates["alpha"].set()
        self.assertTrue(wait_until(lambda: self.status()["state"] == "done"))
        self.assertEqual(Fake.calls.count("alpha"), 1)
        self.assertEqual(self.count_commits(), 1)

    def test_background_failure_is_recorded_and_the_after_step_does_not_run(self):
        Fake.fail_on["alpha"] = HTTPException(502, "GitHub token denied or rate limit reached")
        after = []
        app = self.app
        sync_jobs.start_background(app.state.session_factory, Settings(self.db_url, SECRET), self.alpha, "main",
                                   actor_id=None, limit=10, github_for=self.github_for,
                                   after=lambda: after.append(1))
        status = wait_until(lambda: (lambda s: s if s["state"] == "failed" else None)(self.status()))
        self.assertIsNotNone(status, "the failure was never recorded")
        self.assertEqual(status["error"], "GitHub token denied or rate limit reached")
        self.assertEqual(after, [])
        self.assertFalse(sync_jobs.is_running(self.alpha, "main"))

    def test_sync_response_keeps_old_keys_and_adds_coverage(self):
        body = self.post_sync().json()
        for key in ("branch", "imported", "examined", "embedding_profile", "rebuilt_embeddings", "indexed_files",
                    "file_chunks", "snapshot_sha", "partial", "cached", "eligible_files", "file_cap", "coverage"):
            self.assertIn(key, body)
        self.assertEqual(body["eligible_files"], 1)
        self.assertEqual(body["coverage"], {"indexed_files": 1, "eligible_files": 1, "file_cap": 400,
                                            "partial": False, "reasons": [], "known": True})

    def test_progress_reports_three_stages_in_order(self):
        stages = []
        with self.app.state.session_factory() as db:
            repo = db.get(Repository, self.alpha)
            sync_branch(db, self.app.state.settings, Fake("token"), repo, db.get(Project, repo.project_id),
                        "main", 10, progress=stages.append)
        self.assertEqual(stages, ["commits", "files", "saving"])


class FailureTest(SyncTestCase):
    def test_github_error_gives_502_and_a_readable_failed_status(self):
        Fake.fail_on["alpha"] = HTTPException(502, "GitHub token denied or rate limit reached")
        response = self.post_sync()
        self.assertEqual(response.status_code, 502, response.text)
        status = self.status()
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"], "GitHub token denied or rate limit reached")
        self.assertIsNotNone(status["finished_at"])
        self.assertIsNone(status["last_success_at"])
        self.assertFalse(sync_jobs.is_running(self.alpha, "main"))
        # Fixing GitHub and syncing again clears the error and records the success.
        Fake.fail_on.clear()
        self.assertEqual(self.post_sync().status_code, 200)
        status = self.status()
        self.assertEqual(status["state"], "done")
        self.assertIsNone(status["error"])
        self.assertIsNotNone(status["last_success_at"])

    def test_unexpected_error_hides_its_text_and_still_frees_the_branch(self):
        Fake.fail_on["alpha"] = ValueError("secret-token-ghp_1234 leaked in an error")
        with self.assertRaises(ValueError):
            self.direct()
        status = self.status()
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["error"], "Sync failed (ValueError). See the server log.")
        self.assertNotIn("ghp_", str(status))
        self.assertFalse(sync_jobs.is_running(self.alpha, "main"))
        Fake.fail_on.clear()
        self.assertIn("imported", self.direct())

    def test_user_message_is_cut_to_300_characters(self):
        self.assertEqual(len(sync_jobs.user_message(HTTPException(502, "x" * 500))), 300)

    def test_failed_sync_keeps_the_coverage_of_the_last_good_one(self):
        self.post_sync()
        before = self.status()["coverage"]
        Fake.fail_on["alpha"] = HTTPException(503, "GitHub is unreachable")
        self.assertEqual(self.post_sync().status_code, 503)
        status = self.status()
        self.assertEqual((status["state"], status["coverage"]), ("failed", before))
        self.assertTrue(status["coverage"]["known"])

    def test_missing_github_connection_is_recorded_as_a_failure(self):
        with self.app.state.session_factory() as db:
            db.execute(update(User).values(github_token_ciphertext=None))
            db.commit()
        response = self.post_sync()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.status()["state"], "failed")
        self.assertIn("Connect the repository owner", self.status()["error"])


class RestartTest(SyncTestCase):
    def interrupted_row(self):
        with self.app.state.session_factory() as db:
            db.add(BranchSyncStatus(repository_id=self.alpha, branch="main", state="running", trigger="manual",
                                    started_at=datetime.now(timezone.utc) - timedelta(minutes=5)))
            db.commit()

    def test_row_left_running_by_a_restart_is_reported_and_rewritten_as_failed(self):
        self.interrupted_row()
        self.assertFalse(sync_jobs.is_running(self.alpha, "main"))
        status = self.status()
        self.assertEqual(status["state"], "failed")
        self.assertIn("Interrupted", status["error"])
        self.assertIsNotNone(status["finished_at"])
        with self.app.state.session_factory() as db:
            self.assertEqual(db.get(BranchSyncStatus, (self.alpha, "main")).state, "failed")
        self.assertEqual(self.status()["state"], "failed")  # and it stays failed
        self.assertEqual(self.post_sync().status_code, 200)  # a new sync is not blocked by the dead one
        self.assertEqual(self.status()["state"], "done")

    def test_a_crash_mid_sync_does_not_leave_the_branch_running_forever(self):
        Fake.fail_on["alpha"] = Crash()  # not an Exception: no handler can record `failed`
        outcome = []

        def work():
            try:
                self.direct()
            except BaseException as exc:
                outcome.append(exc)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(20)
        self.assertIsInstance(outcome[0], Crash)
        self.assertFalse(sync_jobs.is_running(self.alpha, "main"))  # the slot is released regardless
        with self.app.state.session_factory() as db:
            self.assertEqual(db.get(BranchSyncStatus, (self.alpha, "main")).state, "running")  # the row is stale
        status = self.status()
        self.assertEqual(status["state"], "failed")
        self.assertIn("Interrupted", status["error"])
        Fake.fail_on.clear()
        self.assertEqual(self.post_sync().status_code, 200)

    def test_a_live_sync_is_never_reported_as_interrupted(self):
        Fake.gates["alpha"], Fake.entered["alpha"] = threading.Event(), threading.Event()
        thread = threading.Thread(target=self.direct, daemon=True)
        thread.start()
        self.assertTrue(Fake.entered["alpha"].wait(10))
        for _ in range(3):
            self.assertEqual(self.status()["state"], "running")
        Fake.gates["alpha"].set()
        thread.join(20)
        self.assertEqual(self.status()["state"], "done")


class CoverageTest(SyncTestCase):
    def capped(self):
        app = self.make_app(max_index_files=1)
        Fake.files = ["a.py", "b.py", "c.py"]
        return app, TestClient(app)

    def test_file_cap_makes_the_index_partial_and_says_so_everywhere(self):
        app, client = self.capped()
        response = self.post_sync(client=client)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["partial"])
        self.assertEqual((body["indexed_files"], body["eligible_files"], body["file_cap"]), (1, 3, 1))
        self.assertEqual(body["reasons"], ["file_cap"])
        self.assertEqual(body["coverage"], {"indexed_files": 1, "eligible_files": 3, "file_cap": 1,
                                            "partial": True, "reasons": ["file_cap"], "known": True})
        scope = client.get(f"/repositories/{self.alpha}/scope-tree", headers=self.owner_headers,
                           params={"branch": "main"})
        self.assertEqual(scope.status_code, 200, scope.text)
        self.assertEqual(scope.json()["coverage"], body["coverage"])
        guide = client.get(f"/repositories/{self.alpha}/guide", headers=self.owner_headers, params={"branch": "main"})
        self.assertEqual(guide.json()["coverage"], body["coverage"])
        self.assertEqual(self.status(client=client)["coverage"], body["coverage"])
        self.assertIn("1 of 3", coverage_note(body["coverage"], "main"))
        client.close()

    def test_a_branch_never_synced_still_has_a_coverage_object_in_the_guide(self):
        guide = self.client.get(f"/repositories/{self.alpha}/guide", headers=self.owner_headers,
                                params={"branch": "main"}).json()
        self.assertFalse(guide["available"])
        self.assertEqual(guide["coverage"], {"indexed_files": None, "eligible_files": None, "file_cap": None,
                                             "partial": False, "reasons": [], "known": False})

    def test_reasons_come_in_the_agreed_order(self):
        app, client = self.capped()
        Fake.truncated = True
        Fake.unreadable = {"a.py", "b.py", "c.py"}
        body = self.post_sync(client=client).json()
        self.assertEqual(body["reasons"], ["file_cap", "tree_truncated", "unreadable"])
        self.assertTrue(body["partial"])
        client.close()

    def test_truncated_tree_alone(self):
        Fake.truncated = True
        body = self.post_sync().json()
        self.assertEqual((body["partial"], body["reasons"]), (True, ["tree_truncated"]))

    def test_unreadable_file_alone(self):
        Fake.unreadable = {"access.py"}
        body = self.post_sync().json()
        self.assertEqual((body["partial"], body["reasons"], body["indexed_files"]), (True, ["unreadable"], 0))

    def test_cached_second_sync_returns_the_stored_counts(self):
        app, client = self.capped()
        first = self.post_sync(client=client).json()
        second = self.post_sync(client=client).json()
        self.assertTrue(second["cached"])
        self.assertEqual((second["eligible_files"], second["file_cap"], second["reasons"]), (3, 1, ["file_cap"]))
        self.assertEqual(second["coverage"], first["coverage"])
        client.close()

    def test_complete_index_has_no_note(self):
        body = self.post_sync().json()
        self.assertFalse(body["partial"])
        self.assertEqual(coverage_note(body["coverage"], "main"), "")

    def test_note_wording_for_known_and_unknown_counts(self):
        known = {"indexed_files": 400, "eligible_files": 1212, "file_cap": 400, "partial": True,
                 "reasons": ["file_cap"], "known": True}
        self.assertEqual(coverage_note(known, "main"),
                         "_This index covers 400 of 1,212 files on `main`, so the answer may be in a file that "
                         "was not indexed._")
        unknown = {"indexed_files": 156, "eligible_files": None, "file_cap": None, "partial": True,
                   "reasons": [], "known": False}
        self.assertEqual(coverage_note(unknown, "dev"),
                         "_This index may not cover every file on `dev`, so the answer may be in a file that was "
                         "not indexed._")


class StatusShapeTest(SyncTestCase):
    KEYS = {"branch", "state", "trigger", "stage", "started_at", "finished_at", "last_success_at", "error",
            "imported", "head_sha", "needs_reindex", "coverage", "weekly"}

    def test_never_synced(self):
        status = self.status()
        self.assertEqual(set(status), self.KEYS)
        self.assertEqual(status["state"], "never")
        self.assertEqual(status["imported"], 0)
        for key in ("trigger", "stage", "started_at", "finished_at", "last_success_at", "error", "head_sha"):
            self.assertIsNone(status[key], key)
        self.assertFalse(status["needs_reindex"])
        self.assertIsNone(status["coverage"]["indexed_files"])
        self.assertFalse(status["coverage"]["known"])

    def test_after_a_sync_and_weekly_block(self):
        self.post_sync()
        status = self.status()
        self.assertEqual(set(status), self.KEYS)
        self.assertEqual((status["state"], status["trigger"], status["imported"]), ("done", "manual", 1))
        self.assertFalse(status["needs_reindex"])
        self.assertEqual(status["weekly"], {"enabled": False, "day": "Sunday", "local_time": "02:00",
                                            "time_zone": "Asia/Kolkata", "next_run": None})
        for key in ("started_at", "finished_at", "last_success_at"):
            self.assertRegex(status[key], r"(\+00:00|Z)$", key)

    def test_weekly_block_when_enabled(self):
        app = self.make_app(weekly_sync_enabled=True)
        client = TestClient(app)  # no lifespan: the real weekly loop must not start in a test
        weekly = self.status(client=client)["weekly"]
        client.close()
        self.assertTrue(weekly["enabled"])
        self.assertTrue(weekly["next_run"].endswith("+05:30"))

    def test_status_is_read_only_and_checks_permission(self):
        self.post_sync()
        with self.app.state.session_factory() as db:
            before = db.scalar(select(func.count()).select_from(AuditEvent))
        for _ in range(5):
            self.status()
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(AuditEvent)), before)
        route = f"/repositories/{self.alpha}/sync-status"
        self.assertEqual(self.client.get(route, headers=self.outsider_headers, params={"branch": "main"}).status_code, 404)
        self.assertEqual(self.client.get(route, headers=self.owner_headers, params={"branch": "bad..branch"}).status_code, 422)

    def test_legacy_branch_with_a_snapshot_and_no_status_row(self):
        self.post_sync()
        with self.app.state.session_factory() as db:
            db.delete(db.get(BranchSyncStatus, (self.alpha, "main")))
            snapshot = db.get(BranchSnapshot, (self.alpha, "main"))
            snapshot.partial = True
            db.commit()
            indexed_at = sync_jobs.iso(snapshot.indexed_at)
        status = self.status()
        self.assertEqual(status["state"], "done")
        self.assertFalse(status["coverage"]["known"])
        self.assertIsNone(status["coverage"]["eligible_files"])
        self.assertTrue(status["coverage"]["partial"])  # taken from the snapshot
        self.assertEqual(status["coverage"]["indexed_files"], 1)
        self.assertEqual((status["finished_at"], status["last_success_at"]), (indexed_at, indexed_at))
        self.assertEqual(status["head_sha"], SHA)
        self.assertIn("may not cover every file", coverage_note(status["coverage"], "main"))
        # Indexing it again writes a row and the counts become known.
        with self.app.state.session_factory() as db:
            db.execute(BranchGraphState.__table__.delete())
            db.commit()
        self.assertFalse(self.post_sync().json()["cached"])
        self.assertTrue(self.status()["coverage"]["known"])

    def test_iso_adds_a_zone_to_naive_values(self):
        self.assertEqual(sync_jobs.iso(datetime(2026, 11, 22, 9, 10)), "2026-11-22T09:10:00+00:00")
        self.assertIsNone(sync_jobs.iso(None))


class SchedulerTest(SyncTestCase):
    def setUp(self):
        super().setUp()
        self.beta = self.link("beta")
        self.settings = Settings(self.db_url, SECRET, weekly_sync_enabled=True)

    def week(self):
        with self.app.state.session_factory() as db:
            row = db.get(WeeklySyncRun, "2026-10-18")
            return row and (row.completed_at, row.branches_completed, row.branches_failed, row.lease_until)

    def test_a_failed_branch_keeps_the_week_open_and_it_is_retried(self):
        factory = self.app.state.session_factory
        Fake.fail_on["beta"] = HTTPException(502, "GitHub token denied or rate limit reached")
        run_due_sync(factory, self.settings, DUE)
        completed_at, completed, failed, lease = self.week()
        self.assertIsNone(completed_at)
        self.assertEqual((completed, failed), (1, 1))
        wait = lease.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)
        self.assertTrue(timedelta(minutes=29) < wait <= timedelta(minutes=30), wait)
        self.assertEqual(self.status(self.alpha)["trigger"], "weekly")
        self.assertEqual(self.status(self.beta)["state"], "failed")
        self.assertIn("rate limit", self.status(self.beta)["error"])
        # While the lease runs, the loop does not hammer GitHub again.
        calls = len(Fake.calls)
        self.assertFalse(run_due_sync(factory, self.settings, DUE + timedelta(minutes=5)))
        self.assertEqual(len(Fake.calls), calls)
        # Once the lease has run out, the week is claimed again and finishes.
        Fake.fail_on.clear()
        with factory() as db:
            db.execute(update(WeeklySyncRun).values(lease_until=datetime.now(timezone.utc) - timedelta(seconds=1)))
            db.commit()
        # The lease check compares with the time passed in, so pass a time later than the expired lease.
        later = datetime.now(timezone.utc)
        with patch("app.scheduler.due_week", return_value="2026-10-18"):
            self.assertTrue(run_due_sync(factory, self.settings, later))
        completed_at, completed, failed, _ = self.week()
        self.assertIsNotNone(completed_at)
        self.assertEqual((completed, failed), (2, 0))
        self.assertEqual(self.status(self.beta)["state"], "done")

    def test_a_week_without_failures_is_completed(self):
        self.assertTrue(run_due_sync(self.app.state.session_factory, self.settings, DUE))
        completed_at, completed, failed, _ = self.week()
        self.assertIsNotNone(completed_at)
        self.assertEqual((completed, failed), (2, 0))
        self.assertEqual(self.status(self.alpha)["trigger"], "weekly")

    def test_a_branch_someone_else_is_syncing_counts_as_done(self):
        Fake.gates["alpha"], Fake.entered["alpha"] = threading.Event(), threading.Event()
        first = threading.Thread(target=self.direct, daemon=True)
        first.start()
        self.assertTrue(Fake.entered["alpha"].wait(10))
        run_due_sync(self.app.state.session_factory, self.settings, DUE)
        completed_at, completed, failed, _ = self.week()
        self.assertIsNotNone(completed_at)
        self.assertEqual((completed, failed), (2, 0))
        self.assertEqual(Fake.calls.count("alpha"), 1)  # the weekly run did not start a second alpha sync
        Fake.gates["alpha"].set()
        first.join(20)
        self.assertEqual(self.status(self.alpha)["trigger"], "manual")

    def test_scheduler_failure_that_is_an_exception_is_counted_not_raised(self):
        Fake.fail_on["alpha"] = RuntimeError("boom")
        Fake.fail_on["beta"] = RuntimeError("boom")
        run_due_sync(self.app.state.session_factory, self.settings, DUE)
        completed_at, completed, failed, _ = self.week()
        self.assertEqual((completed_at, completed, failed), (None, 0, 2))
        self.assertEqual(self.status(self.alpha)["error"], "Sync failed (RuntimeError). See the server log.")


if __name__ == "__main__":
    unittest.main()
