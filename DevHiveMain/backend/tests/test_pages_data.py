"""The data behind the Overview, History and People pages (WP-B06): one overview call, the AI summary, the commit feed,
notes, the freshness check, rename and unlink, and notes that need only the write_tcc permission.

Every route is checked as several people: the owner, an Admin, a Member, a Viewer, an outsider and a Member who is
limited to one repository. Nobody may read what they cannot see, and no response may carry a secret or another
person's private question.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app import rag, sync_jobs, usage
from app.config import Settings
from app.main import create_app
from app.models import (AuditEvent, BranchSyncStatus, CommitRecord, FileChunk, MemoryChunk, QuestionLog, Repository,
                        TCCRecord)
from helpers import give_github_token
from test_flow import FakeGitHub

SECRET = "testing-secret-at-least-32-characters-long"
GROQ_KEY = "gsk_pages_data_workspace_key_1234567890"
GEMINI_KEY = "AIza" + "a1B2c3D4e5" * 3 + "xyz12"
GITHUB_TOKEN = "owner-github-token-with-many-characters"
PASSWORD = "very-long-test-password"
NEWEST, MIDDLE, OLDEST = "c" * 40, "b" * 40, "1" * 40
MARKER = "ZEBRAQUESTION"
SECRETS = (GROQ_KEY, GEMINI_KEY, GITHUB_TOKEN, PASSWORD, SECRET)


class FeedGitHub(FakeGitHub):
    """Three commits: Alice twice (once with a linked login, once without) and Bob once."""
    head_override = None   # what the one-commit freshness check sees, when set
    outage = False

    COMMITS = {
        NEWEST: ("Alice", "alice-dev", "2026-03-01T10:00:00Z", "Fix memory visibility\n\nDetails here",
                 [("access.py", "modified", 5, 1), ("docs/readme.md", "added", 20, 0)]),
        MIDDLE: ("Bob", None, "2026-02-01T10:00:00Z", "Add the guide", [("docs/guide.md", "added", 40, 0)]),
        OLDEST: ("Alice", None, "2026-01-01T10:00:00Z", "First version", [("src/app/main.py", "added", 80, 0)]),
    }

    def commits(self, owner, name, branch, limit):
        if self.outage:
            raise HTTPException(502, "GitHub could not be reached")
        if limit == 1 and FeedGitHub.head_override:
            return [{"sha": FeedGitHub.head_override}]
        return [{"sha": sha} for sha in (NEWEST, MIDDLE, OLDEST)][:limit]

    def commit(self, owner, name, sha):
        who, login, date, message, files = self.COMMITS[sha]
        return {"sha": sha, "parents": [], "author": {"login": login} if login else None,
                "commit": {"author": {"name": who, "date": date}, "message": message, "tree": {"sha": "a" * 40}},
                "files": [{"filename": n, "status": s, "additions": a, "deletions": d, "patch": "SECRETPATCH"}
                          for n, s, a, d in files]}


class PagesBase(unittest.TestCase):
    options: dict = {"groq_api_key": GROQ_KEY}

    def setUp(self):
        FeedGitHub.head_override, FeedGitHub.outage = None, False
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.patches = [patch("app.routes.auth.GitHubClient", FeedGitHub),
                        patch("app.routes.repositories.GitHubClient", FeedGitHub)]
        for item in self.patches:
            item.start()
        self.app = create_app(Settings(self.db_url, SECRET, **self.options))
        self.client = TestClient(self.app)
        self.owner, self.owner_h = self.register("owner@example.com", "Olive Owner")
        self.project_id = self.client.post("/projects", headers=self.owner_h, json={"name": "Demo"}).json()["id"]
        give_github_token(self.app, self.owner["id"], GITHUB_TOKEN)
        roles = {r["name"]: r["id"] for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_h).json()}
        self.roles = roles
        self.alpha, self.beta = self.link("alpha"), self.link("beta")
        self.admin, self.admin_h = self.person("admin@example.com", "Ada Admin", "Admin")
        self.member, self.member_h = self.person("member@example.com", "Mia Member", "Member")
        self.viewer, self.viewer_h = self.person("viewer@example.com", "Vic Viewer", "Viewer")
        self.limited, self.limited_h = self.person("limited@example.com", "Lia Limited", "Member", repository_ids=[self.beta])
        self.outsider, self.outsider_h = self.register("outsider@example.com", "Otto Outsider")

    def tearDown(self):
        self.client.close()
        for item in self.patches:
            item.stop()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def register(self, email, name):
        response = self.client.post("/auth/register", json={"email": email, "name": name, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    def person(self, email, name, role, **extra):
        user, headers = self.register(email, name)
        added = self.client.post(f"/projects/{self.project_id}/people", headers=self.owner_h,
                                 json={"email": email, "role_id": self.roles[role], **extra})
        self.assertEqual(added.status_code, 201, added.text)
        return user, headers

    def link(self, name):
        response = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_h,
                                    json={"github_owner": "team", "github_name": name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def sync(self, repo_id=None):
        response = self.client.post(f"/repositories/{repo_id or self.alpha}/sync", headers=self.owner_h,
                                    params={"branch": "main", "limit": 50})
        self.assertEqual(response.status_code, 200, response.text)

    def get(self, url, headers=None, expect=200, **params):
        response = self.client.get(url, headers=headers or self.owner_h, params=params)
        self.assertEqual(response.status_code, expect, f"{url}: {response.text}")
        return response.json()

    def feed(self, headers=None, repo_id=None, **params):
        return self.get(f"/repositories/{repo_id or self.alpha}/feed", headers, branch="main", **params)

    def notes(self, headers=None, repo_id=None):
        return self.get(f"/repositories/{repo_id or self.alpha}/notes", headers, branch="main")

    def commit_note(self, headers, sha=NEWEST, expect=201, repo_id=None, **extra):
        response = self.client.post(f"/repositories/{repo_id or self.alpha}/tcc", headers=headers,
                                    json={"branch": "main", "sha": sha, "thought": "Why we did this", **extra})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def file_note(self, headers, body="Check the guard", expect=201, repo_id=None):
        response = self.client.post(f"/repositories/{repo_id or self.alpha}/file-review/notes", headers=headers,
                                    json={"branch": "main", "path": "access.py", "body": body})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()


class OverviewTest(PagesBase):
    def test_owner_sees_repositories_with_state_and_the_checklist(self):
        before = self.get(f"/projects/{self.project_id}/overview")
        self.assertEqual(set(before), {"project", "repositories", "checklist", "weekly_sync"})
        self.assertEqual({r["full_name"] for r in before["repositories"]}, {"team/alpha", "team/beta"})
        self.assertEqual({r["status"]["state"] for r in before["repositories"]}, {"never"})
        self.assertTrue(all("weekly" not in r["status"] for r in before["repositories"]))
        self.assertEqual(before["project"]["name"], "Demo")
        self.assertTrue(before["project"]["is_owner"])
        self.assertIn("view_project", before["project"]["permissions"])
        self.assertEqual(before["checklist"], {"github_connected": True, "has_repository": True, "synced_any": False,
                                               "asked_any": False, "has_teammate": True})
        self.assertEqual(set(before["weekly_sync"]), {"enabled", "day", "local_time", "time_zone", "next_run"})
        self.sync()
        after = self.get(f"/projects/{self.project_id}/overview")
        states = {r["full_name"]: r["status"]["state"] for r in after["repositories"]}
        self.assertEqual(states, {"team/alpha": "done", "team/beta": "never"})
        alpha = next(r for r in after["repositories"] if r["full_name"] == "team/alpha")
        self.assertEqual(alpha["status"]["head_sha"], NEWEST)
        self.assertEqual(alpha["default_branch"], "main")
        self.assertIn("coverage", alpha["status"])
        self.assertTrue(after["checklist"]["synced_any"])

    def test_asked_any_comes_from_the_log_and_is_private_to_the_asker(self):
        self.sync()
        self.assertFalse(self.get(f"/projects/{self.project_id}/overview")["checklist"]["asked_any"])
        chat = self.client.post(f"/repositories/{self.alpha}/chat", headers=self.owner_h,
                                json={"branch": "main", "message": f"Show code for membership check {MARKER}"})
        self.assertEqual(chat.status_code, 200, chat.text)
        self.assertTrue(self.get(f"/projects/{self.project_id}/overview")["checklist"]["asked_any"])
        # The owner's question does not count for anyone else, and its words reach nobody.
        self.assertFalse(self.get(f"/projects/{self.project_id}/overview", self.member_h)["checklist"]["asked_any"])
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(QuestionLog)), 1)

    def test_a_missing_github_connection_shows_in_the_checklist(self):
        checklist = self.get(f"/projects/{self.project_id}/overview", self.member_h)["checklist"]
        self.assertFalse(checklist["github_connected"])
        self.assertTrue(checklist["has_teammate"])

    def test_has_teammate_is_false_in_a_workspace_of_one(self):
        alone = self.client.post("/projects", headers=self.owner_h, json={"name": "Solo"}).json()["id"]
        overview = self.get(f"/projects/{alone}/overview")
        self.assertEqual(overview["repositories"], [])
        self.assertEqual(overview["checklist"], {"github_connected": True, "has_repository": False, "synced_any": False,
                                                 "asked_any": False, "has_teammate": False})

    def test_a_repository_limited_member_sees_only_their_repositories(self):
        self.sync()
        mine = self.get(f"/projects/{self.project_id}/overview", self.limited_h)
        self.assertEqual([r["full_name"] for r in mine["repositories"]], ["team/beta"])
        self.assertFalse(mine["checklist"]["synced_any"], "alpha is synced but beta is the only one they may see")
        self.assertEqual(len(self.get(f"/projects/{self.project_id}/overview", self.member_h)["repositories"]), 2)

    def test_outsiders_get_404_and_a_viewer_can_read(self):
        self.get(f"/projects/{self.project_id}/overview", self.outsider_h, expect=404)
        viewer = self.get(f"/projects/{self.project_id}/overview", self.viewer_h)
        self.assertFalse(viewer["project"]["is_owner"])
        self.assertNotIn("write_tcc", viewer["project"]["permissions"])
        self.get("/projects/not-a-project/overview", expect=404)


class AiSummaryTest(PagesBase):
    def put_usage(self):
        with self.app.state.session_factory() as db:
            usage.record(db, self.project_id, {"groq": {"tokens": 9000, "calls": 4}, "gemini": {"tokens": 3034, "calls": 1},
                                              "ollama": {"tokens": 700, "calls": 2}})
            db.commit()

    def test_shape_free_flag_and_totals(self):
        self.client.put("/auth/llm/gemini", headers=self.owner_h, json={"api_key": GEMINI_KEY})
        self.put_usage()
        body = self.get(f"/projects/{self.project_id}/ai")
        self.assertEqual(set(body), {"day", "tokens", "daily_cap", "providers", "policy", "extras"})
        self.assertEqual([p["provider"] for p in body["providers"]], ["groq", "gemini", "nvidia", "ollama"])
        self.assertEqual({p["provider"]: p["free"] for p in body["providers"]}, {"groq": False, "gemini": False, "nvidia": False, "ollama": True})
        groq, gemini, _nvidia, ollama = body["providers"]
        self.assertEqual(set(groq), {"provider", "label", "model", "shared", "personal", "tokens_today", "calls_today", "free"})
        self.assertEqual((groq["label"], groq["model"], groq["shared"], groq["personal"]), ("Groq", "openai/gpt-oss-120b", True, False))
        self.assertEqual((gemini["shared"], gemini["personal"], gemini["tokens_today"], gemini["calls_today"]), (False, True, 3034, 1))
        self.assertEqual((ollama["tokens_today"], ollama["calls_today"], ollama["model"]), (700, 2, None))
        self.assertEqual(set(ollama["local"]), {"enabled", "reachable", "model", "model_present", "fast_model_present",
                                                "tasks", "checked_at", "error"})
        self.assertEqual(body["tokens"], 12034, "the local model is free and is not in the total")
        self.assertIsNone(body["daily_cap"])
        self.assertEqual(body["day"], usage.today())
        self.assertEqual(set(body["extras"]), {"embedding_mode", "reranker", "intent_model", "query_expansion"})

    def test_policy_defaults_and_who_can_change_it(self):
        self.assertEqual(self.get(f"/projects/{self.project_id}/ai")["policy"],
                         {"remote_answers": True, "remote_summaries": True, "can_change": True})
        for headers in (self.member_h, self.viewer_h, self.admin_h):
            self.assertFalse(self.get(f"/projects/{self.project_id}/ai", headers)["policy"]["can_change"])

    def test_the_cap_is_reported_and_an_outsider_gets_404(self):
        capped = create_app(Settings(self.db_url, SECRET, workspace_daily_tokens=5000))
        try:
            with TestClient(capped) as client:
                body = client.get(f"/projects/{self.project_id}/ai", headers=self.owner_h).json()
                self.assertEqual(body["daily_cap"], 5000)
        finally:
            capped.state.engine.dispose()
        self.get(f"/projects/{self.project_id}/ai", self.outsider_h, expect=404)
        self.get(f"/projects/{self.project_id}/ai", self.viewer_h)

    def test_no_key_appears_in_the_response(self):
        self.client.put("/auth/llm/gemini", headers=self.member_h, json={"api_key": GEMINI_KEY})
        self.put_usage()
        for headers in (self.owner_h, self.member_h, self.viewer_h):
            text = json.dumps(self.get(f"/projects/{self.project_id}/ai", headers))
            for secret in SECRETS:
                self.assertNotIn(secret, text)
        # A personal key belongs to its owner: the member's Gemini key does not make Gemini "personal" for the owner.
        owner_view = self.get(f"/projects/{self.project_id}/ai")["providers"][1]
        self.assertFalse(owner_view["personal"])
        self.assertTrue(self.get(f"/projects/{self.project_id}/ai", self.member_h)["providers"][1]["personal"])


class FeedTest(PagesBase):
    def setUp(self):
        super().setUp()
        self.sync()

    def test_newest_first_with_the_agreed_shape(self):
        body = self.feed()
        self.assertEqual(set(body), {"branch", "total", "offset", "limit", "has_more", "imported_at", "commits", "authors"})
        self.assertEqual((body["total"], body["offset"], body["limit"], body["has_more"]), (3, 0, 50, False))
        self.assertEqual([c["sha"] for c in body["commits"]], [NEWEST, MIDDLE, OLDEST])
        first = body["commits"][0]
        self.assertEqual(set(first), {"sha", "short", "author", "committed_at", "title", "message", "files", "files_total",
                                      "note", "url"})
        self.assertEqual(first["short"], NEWEST[:9])
        self.assertEqual(first["title"], "Fix memory visibility")
        self.assertEqual(first["message"], "Fix memory visibility\n\nDetails here")
        self.assertEqual(first["author"], "Alice (@alice-dev)")
        self.assertEqual(first["files_total"], 2)
        self.assertEqual(first["files"][0], {"name": "access.py", "status": "modified", "additions": 5, "deletions": 1})
        self.assertEqual(first["url"], f"https://github.com/team/alpha/commit/{NEWEST}")
        self.assertIsNone(first["note"])
        self.assertTrue(body["imported_at"].endswith("+00:00"))
        self.assertNotIn("SECRETPATCH", json.dumps(body), "the stored diff is never sent")

    def test_authors_cover_the_whole_branch_and_merge_one_person(self):
        body = self.feed(limit=1)
        self.assertEqual(len(body["commits"]), 1)
        self.assertEqual(body["authors"], [
            {"person": "Alice (@alice-dev)", "commits": 2, "first_at": "2026-01-01T10:00:00Z", "last_at": "2026-03-01T10:00:00Z"},
            {"person": "Bob", "commits": 1, "first_at": "2026-02-01T10:00:00Z", "last_at": "2026-02-01T10:00:00Z"}])

    def test_author_filter_matches_the_display_name(self):
        body = self.feed(author="Alice (@alice-dev)")
        self.assertEqual([c["sha"] for c in body["commits"]], [NEWEST, OLDEST])
        self.assertEqual(body["total"], 2)
        self.assertEqual(len(body["authors"]), 2, "the filter narrows the list, not the author summary")
        self.assertEqual(self.feed(author="alice")["total"], 0)

    def test_path_filter_by_file_and_by_folder_prefix(self):
        self.assertEqual([c["sha"] for c in self.feed(path="docs")["commits"]], [NEWEST, MIDDLE])
        self.assertEqual([c["sha"] for c in self.feed(path="docs/")["commits"]], [NEWEST, MIDDLE])
        self.assertEqual([c["sha"] for c in self.feed(path="docs/guide.md")["commits"]], [MIDDLE])
        self.assertEqual([c["sha"] for c in self.feed(path="src/app")["commits"]], [OLDEST])
        self.assertEqual(self.feed(path="do")["total"], 0, "a folder match needs the whole folder name")
        self.assertEqual(self.feed(path="access.py")["total"], 1)
        for bad in ("../etc", "a//b", "a\\b"):
            self.get(f"/repositories/{self.alpha}/feed", expect=422, branch="main", path=bad)

    def test_notes_only_and_the_note_on_a_commit(self):
        self.assertEqual(self.feed(notes_only="true")["total"], 0)
        self.commit_note(self.member_h, MIDDLE, change_summary="Added docs", comment="")
        body = self.feed(notes_only="true")
        self.assertEqual([c["sha"] for c in body["commits"]], [MIDDLE])
        note = body["commits"][0]["note"]
        self.assertEqual(set(note), {"id", "body", "author", "created_at"})
        self.assertEqual(note["body"], "Why we did this\n\nAdded docs")
        self.assertEqual(note["author"], "Mia Member")
        self.assertEqual(self.feed()["total"], 3)

    def test_limit_offset_and_has_more(self):
        first = self.feed(limit=2)
        self.assertEqual(([c["sha"] for c in first["commits"]], first["has_more"], first["total"]), ([NEWEST, MIDDLE], True, 3))
        second = self.feed(limit=2, offset=2)
        self.assertEqual(([c["sha"] for c in second["commits"]], second["has_more"], second["offset"]), ([OLDEST], False, 2))
        self.assertEqual(self.feed(limit=2, offset=3)["commits"], [])
        for bad in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
            self.get(f"/repositories/{self.alpha}/feed", expect=422, branch="main", **bad)
        self.get(f"/repositories/{self.alpha}/feed", expect=422, branch="bad..branch")

    def test_a_commit_with_unreadable_files_still_lists(self):
        with self.app.state.session_factory() as db:
            row = db.scalars(select(CommitRecord).where(CommitRecord.sha == MIDDLE)).one()
            row.files_json = "not json"
            db.commit()
        middle = next(c for c in self.feed()["commits"] if c["sha"] == MIDDLE)
        self.assertEqual((middle["files"], middle["files_total"]), ([], 0))

    def test_more_than_twenty_files_are_cut_and_counted(self):
        with self.app.state.session_factory() as db:
            row = db.scalars(select(CommitRecord).where(CommitRecord.sha == MIDDLE)).one()
            row.files_json = json.dumps([{"name": f"f{i}.py", "status": "added", "additions": 1, "deletions": 0} for i in range(30)])
            db.commit()
        middle = next(c for c in self.feed()["commits"] if c["sha"] == MIDDLE)
        self.assertEqual((len(middle["files"]), middle["files_total"]), (20, 30))

    def test_an_unsynced_branch_is_an_empty_feed(self):
        body = self.feed(repo_id=self.beta)
        self.assertEqual((body["total"], body["commits"], body["authors"], body["imported_at"], body["has_more"]),
                         (0, [], [], None, False))

    def test_access_outsider_404_viewer_reads_limited_sees_only_theirs(self):
        self.get(f"/repositories/{self.alpha}/feed", self.outsider_h, expect=404, branch="main")
        self.assertEqual(self.feed(self.viewer_h)["total"], 3)
        self.assertEqual(self.feed(self.member_h)["total"], 3)
        self.get(f"/repositories/{self.alpha}/feed", self.limited_h, expect=404, branch="main")
        self.assertEqual(self.feed(self.limited_h, repo_id=self.beta)["total"], 0)
        self.get("/repositories/missing/feed", expect=404, branch="main")
        self.assertEqual(self.client.get(f"/repositories/{self.alpha}/feed", params={"branch": "main"}).status_code, 401)

    def test_a_bad_branch_is_refused_and_another_branch_is_empty(self):
        self.get(f"/repositories/{self.alpha}/feed", expect=422, branch="x y")
        # Commits are stored per branch: another branch name is an empty feed, not alpha/main's commits.
        self.assertEqual(self.get(f"/repositories/{self.alpha}/feed", branch="feature/work")["total"], 0)


class NotesTest(PagesBase):
    def setUp(self):
        super().setUp()
        self.sync()

    def test_a_member_writes_a_commit_note_on_main_with_only_a_thought(self):
        created = self.commit_note(self.member_h)
        self.assertEqual(set(created), {"id", "sha", "branch"})
        self.file_note(self.member_h)
        body = self.notes(self.member_h)
        self.assertTrue(body["can_write"])
        kinds = {n["kind"]: n for n in body["notes"]}
        self.assertEqual(set(kinds), {"file", "commit"})
        file_note, commit_note = kinds["file"], kinds["commit"]
        self.assertEqual(set(file_note), {"id", "kind", "path", "sha", "commit_title", "body", "author", "author_id",
                                          "created_at", "updated_at", "can_edit"})
        self.assertEqual((file_note["path"], file_note["sha"], file_note["body"], file_note["author"], file_note["can_edit"]),
                         ("access.py", None, "Check the guard", "Mia Member", True))
        self.assertEqual((commit_note["sha"], commit_note["commit_title"], commit_note["body"], commit_note["path"]),
                         (NEWEST, "Fix memory visibility", "Why we did this", None))
        self.assertFalse(commit_note["can_edit"], "commit notes are permanent")
        self.assertIsNone(commit_note["updated_at"])
        self.assertEqual([n["kind"] for n in body["notes"]], ["file", "commit"], "newest first")

    def test_only_the_non_empty_parts_are_stored_for_search(self):
        self.commit_note(self.member_h)
        self.commit_note(self.member_h, MIDDLE, change_summary="Added docs", comment="Reviewed")
        with self.app.state.session_factory() as db:
            bodies = {c.commit_id: c.body for c in db.scalars(select(MemoryChunk).where(MemoryChunk.kind == "tcc"))}
            ids = {c.sha: c.id for c in db.scalars(select(CommitRecord))}
        self.assertEqual(bodies[ids[NEWEST]], "Note: Why we did this")
        self.assertEqual(bodies[ids[MIDDLE]], "Note: Why we did this\nChange summary: Added docs\nComment: Reviewed")

    def test_a_second_note_on_one_commit_is_refused_and_an_unimported_one_is_404(self):
        self.commit_note(self.member_h)
        self.commit_note(self.owner_h, expect=409)
        self.commit_note(self.member_h, sha="9" * 40, expect=404)
        self.assertEqual(len([n for n in self.notes()["notes"] if n["kind"] == "commit"]), 1)

    def test_a_viewer_reads_but_cannot_write_either_kind(self):
        self.commit_note(self.member_h)
        note = self.file_note(self.member_h)
        body = self.notes(self.viewer_h)
        self.assertFalse(body["can_write"])
        self.assertEqual(len(body["notes"]), 2)
        self.assertFalse(any(n["can_edit"] for n in body["notes"]))
        self.commit_note(self.viewer_h, MIDDLE, expect=403)
        self.file_note(self.viewer_h, expect=403)
        edit = self.client.put(f"/repositories/{self.alpha}/file-review/notes/{note['id']}", headers=self.viewer_h,
                               json={"body": "Viewer edit"})
        self.assertEqual(edit.status_code, 403)
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(TCCRecord)), 1)
            denied = db.scalars(select(AuditEvent).where(AuditEvent.actor_id == self.viewer["id"], AuditEvent.allowed.is_(False))).all()
        self.assertTrue(denied, "denials are audited")

    def test_the_branch_rule_for_write_tcc_is_honoured_by_both_kinds_of_note(self):
        note = self.file_note(self.member_h)
        rule = self.client.put(f"/projects/{self.project_id}/branch-overrides", headers=self.owner_h,
                               json={"role_id": self.roles["Member"], "pattern": "main", "allow": [], "deny": ["write_tcc"]})
        self.assertEqual(rule.status_code, 200, rule.text)
        self.commit_note(self.member_h, expect=403)
        self.file_note(self.member_h, expect=403)
        edit = self.client.put(f"/repositories/{self.alpha}/file-review/notes/{note['id']}", headers=self.member_h,
                               json={"body": "Changed my mind"})
        self.assertEqual(edit.status_code, 403)
        body = self.notes(self.member_h)
        self.assertFalse(body["can_write"])
        self.assertFalse(body["notes"][0]["can_edit"], "no edit button for a note the rule would refuse")

    def test_a_member_edits_their_own_note_and_the_owner_any_note(self):
        note = self.file_note(self.member_h)
        url = f"/repositories/{self.alpha}/file-review/notes/{note['id']}"
        self.assertEqual(self.client.put(url, headers=self.member_h, json={"body": "Updated by me"}).status_code, 200)
        self.assertEqual(self.client.put(url, headers=self.admin_h, json={"body": "Not mine"}).status_code, 403)
        self.assertEqual(self.client.put(url, headers=self.owner_h, json={"body": "Owner edit"}).status_code, 200)
        self.assertEqual(self.notes(self.member_h)["notes"][0]["body"], "Owner edit")
        self.assertFalse(self.notes(self.admin_h)["notes"][0]["can_edit"])
        self.assertTrue(self.notes(self.owner_h)["notes"][0]["can_edit"])

    def test_notes_on_a_repository_linked_by_address_are_allowed(self):
        linked = self.client.post(f"/projects/{self.project_id}/repositories/from-url", headers=self.owner_h,
                                  json={"url": "https://github.com/other/public"})
        self.assertEqual(linked.status_code, 201, linked.text)
        repo_id = linked.json()["id"]
        self.sync(repo_id)
        access = self.get(f"/repositories/{repo_id}/access", branch="main")
        self.assertTrue(access["write_tcc"], "notes are DevHive data")
        self.assertFalse(access["push"])
        self.assertIn("write_tcc", self.get(f"/repositories/{repo_id}")["permissions"])
        self.commit_note(self.member_h, repo_id=repo_id)
        self.file_note(self.member_h, repo_id=repo_id)

    def test_access_outsider_404_limited_cannot_see_other_repositories_notes(self):
        self.commit_note(self.member_h)
        self.get(f"/repositories/{self.alpha}/notes", self.outsider_h, expect=404, branch="main")
        self.get(f"/repositories/{self.alpha}/notes", self.limited_h, expect=404, branch="main")
        self.commit_note(self.outsider_h, MIDDLE, expect=404)
        self.commit_note(self.limited_h, MIDDLE, expect=404)
        self.file_note(self.outsider_h, expect=404)
        self.file_note(self.limited_h, expect=404)
        self.assertEqual(self.notes(self.limited_h, repo_id=self.beta)["notes"], [])
        self.assertEqual(self.client.get(f"/repositories/{self.alpha}/notes", params={"branch": "main"}).status_code, 401)

    def test_the_note_of_a_removed_member_still_lists(self):
        self.commit_note(self.member_h)
        removed = self.client.delete(f"/projects/{self.project_id}/people/{self.member['id']}", headers=self.owner_h)
        self.assertEqual(removed.status_code, 204, removed.text)
        body = self.notes(self.owner_h)
        self.assertEqual(body["notes"][0]["author"], "Mia Member", "the person's account still exists")


class FreshnessTest(PagesBase):
    def setUp(self):
        super().setUp()
        self.sync()

    def fresh(self, headers=None, repo_id=None, expect=200):
        return self.get(f"/repositories/{repo_id or self.alpha}/freshness", headers, expect=expect, branch="main")

    def test_equal_heads_are_not_behind(self):
        self.assertEqual(self.fresh(), {"branch": "main", "github_head": NEWEST, "indexed_head": NEWEST, "behind": False})

    def test_a_newer_head_on_github_is_behind(self):
        FeedGitHub.head_override = "d" * 40
        self.assertEqual(self.fresh(), {"branch": "main", "github_head": "d" * 40, "indexed_head": NEWEST, "behind": True})

    def test_a_github_failure_gives_nulls_not_an_error(self):
        FeedGitHub.outage = True
        self.assertEqual(self.fresh(), {"branch": "main", "github_head": None, "indexed_head": NEWEST, "behind": None})

    def test_an_unexpected_failure_also_gives_nulls(self):
        with patch.object(FeedGitHub, "commits", side_effect=ConnectionError("down")):
            self.assertEqual(self.fresh()["github_head"], None)

    def test_a_branch_never_synced_has_no_indexed_head(self):
        FeedGitHub.head_override = "d" * 40
        self.assertEqual(self.fresh(repo_id=self.beta),
                         {"branch": "main", "github_head": "d" * 40, "indexed_head": None, "behind": None})

    def test_a_viewer_may_ask_and_outsiders_and_limited_people_get_404(self):
        self.fresh(self.viewer_h)
        self.fresh(self.outsider_h, expect=404)
        self.fresh(self.limited_h, expect=404)
        self.get(f"/repositories/{self.alpha}/freshness", expect=422, branch="a b")
        self.assertEqual(self.client.get(f"/repositories/{self.alpha}/freshness", params={"branch": "main"}).status_code, 401)

    def test_the_answer_carries_no_token(self):
        for headers in (self.owner_h, self.viewer_h):
            text = json.dumps(self.fresh(headers))
            for secret in SECRETS:
                self.assertNotIn(secret, text)


class RenameTest(PagesBase):
    def rename(self, headers, name="Payments team"):
        return self.client.patch(f"/projects/{self.project_id}", headers=headers, json={"name": name})

    def test_the_owner_renames_and_the_new_name_is_read_back(self):
        response = self.rename(self.owner_h, "  Payments team  ")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["name"], body["id"], body["is_owner"]), ("Payments team", self.project_id, True))
        self.assertEqual(set(body), {"id", "name", "owner_id", "is_owner", "created_at", "permissions"})
        self.assertEqual(self.get(f"/projects/{self.project_id}")["name"], "Payments team")
        self.assertEqual(self.get(f"/projects/{self.project_id}/overview", self.member_h)["project"]["name"], "Payments team")
        with self.app.state.session_factory() as db:
            row = db.scalars(select(AuditEvent).where(AuditEvent.action == "project.rename")).one()
        self.assertEqual((row.project_id, row.actor_id, row.allowed), (self.project_id, self.owner["id"], True))

    def test_nobody_else_can_rename(self):
        for headers in (self.admin_h, self.member_h, self.viewer_h, self.limited_h):
            self.assertEqual(self.rename(headers).status_code, 403)
        self.assertEqual(self.rename(self.outsider_h).status_code, 404)
        self.assertEqual(self.client.patch(f"/projects/{self.project_id}", json={"name": "No token"}).status_code, 401)
        self.assertEqual(self.get(f"/projects/{self.project_id}")["name"], "Demo")
        with self.app.state.session_factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "project.rename")), 0)

    def test_a_bad_name_is_refused(self):
        self.assertEqual(self.rename(self.owner_h, "x").status_code, 422)
        self.assertEqual(self.rename(self.owner_h, "y" * 121).status_code, 422)
        self.assertEqual(self.client.patch(f"/projects/{self.project_id}", headers=self.owner_h, json={}).status_code, 422)
        self.assertEqual(self.get(f"/projects/{self.project_id}")["name"], "Demo")


class UnlinkTest(PagesBase):
    def unlink(self, headers, repo_id=None):
        return self.client.delete(f"/repositories/{repo_id or self.alpha}", headers=headers)

    def counts(self, repo_id):
        with self.app.state.session_factory() as db:
            return {"repository": db.scalar(select(func.count()).select_from(Repository).where(Repository.id == repo_id)),
                    "commits": db.scalar(select(func.count()).select_from(CommitRecord).where(CommitRecord.repository_id == repo_id)),
                    "chunks": db.scalar(select(func.count()).select_from(FileChunk).where(FileChunk.repository_id == repo_id)),
                    "memory": db.scalar(select(func.count()).select_from(MemoryChunk).where(MemoryChunk.repository_id == repo_id)),
                    "status": db.scalar(select(func.count()).select_from(BranchSyncStatus).where(BranchSyncStatus.repository_id == repo_id)),
                    "questions": db.scalar(select(func.count()).select_from(QuestionLog).where(QuestionLog.repository_id == repo_id))}

    def test_the_owner_unlinks_and_everything_stored_for_it_goes(self):
        self.sync()
        self.sync(self.beta)
        self.commit_note(self.member_h)
        self.client.post(f"/repositories/{self.alpha}/chat", headers=self.owner_h,
                         json={"branch": "main", "message": "Show code for membership check"})
        before = self.counts(self.alpha)
        self.assertTrue(all(before.values()), before)
        beta_before = self.counts(self.beta)
        invalidate = "invalidate_index" if hasattr(rag, "invalidate_index") else "invalidate_turbovec"
        with patch.object(rag, invalidate) as dropped:
            response = self.unlink(self.owner_h)
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.content, b"")
        dropped.assert_called_once_with(self.alpha)
        self.assertEqual(self.counts(self.alpha), {key: 0 for key in before})
        self.assertEqual(self.counts(self.beta), beta_before, "other repositories are untouched")
        self.get(f"/repositories/{self.alpha}", expect=404)
        self.assertEqual([r["full_name"] for r in self.get(f"/projects/{self.project_id}/repositories")], ["team/beta"])
        with self.app.state.session_factory() as db:
            row = db.scalars(select(AuditEvent).where(AuditEvent.action == "repository.unlink")).one()
            self.assertEqual((row.project_id, row.target, row.allowed, row.repository_id, row.actor_id),
                             (self.project_id, "team/alpha", True, None, self.owner["id"]))
        self.assertEqual(self.unlink(self.owner_h).status_code, 404, "a second unlink finds nothing")

    def test_an_unlinked_repository_can_be_linked_again(self):
        self.assertEqual(self.unlink(self.owner_h).status_code, 204)
        self.assertNotEqual(self.link("alpha"), self.alpha)

    def test_an_admin_may_but_a_member_a_viewer_and_a_limited_person_may_not(self):
        for headers in (self.member_h, self.viewer_h):
            self.assertEqual(self.unlink(headers).status_code, 403)
        self.assertEqual(self.unlink(self.outsider_h).status_code, 404)
        self.assertEqual(self.unlink(self.limited_h).status_code, 404, "alpha does not exist for them")
        self.assertEqual(self.unlink(self.limited_h, self.beta).status_code, 403, "a Member without create_repository")
        self.assertEqual(self.client.delete(f"/repositories/{self.alpha}").status_code, 401)
        self.assertEqual(self.counts(self.alpha)["repository"], 1)
        with self.app.state.session_factory() as db:
            denied = db.scalars(select(AuditEvent).where(AuditEvent.action == "create_repository", AuditEvent.allowed.is_(False))).all()
        self.assertGreaterEqual(len(denied), 3)
        self.assertEqual(self.unlink(self.admin_h).status_code, 204)

    def test_a_limited_admin_cannot_unlink(self):
        limited_admin, headers = self.person("limited-admin@example.com", "Lee Limitedadmin", "Admin", repository_ids=[self.alpha])
        self.assertEqual(self.unlink(headers, self.beta).status_code, 404)
        self.assertEqual(self.unlink(headers).status_code, 403)
        self.assertEqual(self.counts(self.alpha)["repository"], 1)

    def test_a_running_sync_blocks_the_unlink(self):
        self.sync()
        sync_jobs._RUNNING.add((self.alpha, "main"))
        try:
            response = self.unlink(self.owner_h)
        finally:
            sync_jobs._RUNNING.discard((self.alpha, "main"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "A sync of this repository is running. Try again when it finishes.")
        kept = self.counts(self.alpha)
        self.assertTrue(kept["repository"] and kept["commits"] and kept["chunks"], kept)
        self.assertEqual(self.unlink(self.owner_h).status_code, 204, "allowed once the sync is over")


class NoLeaksTest(PagesBase):
    """Every new read route, as every kind of caller: no secret, no stored diff, no other person's question."""

    def test_no_response_carries_a_secret_or_a_private_question(self):
        self.sync()
        self.client.put("/auth/llm/gemini", headers=self.owner_h, json={"api_key": GEMINI_KEY})
        self.client.put("/auth/llm/groq", headers=self.member_h, json={"api_key": GROQ_KEY.replace("pages", "mine")})
        chat = self.client.post(f"/repositories/{self.alpha}/chat", headers=self.owner_h,
                                json={"branch": "main", "message": f"Show code for membership check {MARKER}"})
        self.assertEqual(chat.status_code, 200, chat.text)
        self.commit_note(self.member_h)
        self.file_note(self.member_h)
        paths = [f"/projects/{self.project_id}/overview", f"/projects/{self.project_id}/ai",
                 f"/repositories/{self.alpha}/feed?branch=main", f"/repositories/{self.alpha}/notes?branch=main",
                 f"/repositories/{self.alpha}/freshness?branch=main"]
        forbidden = (*SECRETS, GROQ_KEY.replace("pages", "mine"), "ciphertext", "SECRETPATCH", "diff_summary", "password_hash")
        for headers in (self.owner_h, self.admin_h, self.member_h, self.viewer_h):
            for path in paths:
                response = self.client.get(path, headers=headers)
                self.assertEqual(response.status_code, 200, f"{path}: {response.text}")
                for text in forbidden:
                    self.assertNotIn(text, response.text, path)
                if headers is not self.owner_h:
                    self.assertNotIn(MARKER, response.text, f"{path} leaked a private question")
                    self.assertNotIn(MARKER.lower(), response.text.lower())
        for path in paths:
            self.assertNotIn(MARKER, self.client.get(path, headers=self.owner_h).text, "even the author sees no question text here")
        for path in paths:
            for headers in (self.outsider_h,):
                self.assertEqual(self.client.get(path, headers=headers).status_code, 404, path)

    def test_a_limited_person_gets_nothing_of_the_other_repository(self):
        self.sync()
        self.commit_note(self.member_h)
        text = ""
        for path in (f"/projects/{self.project_id}/overview", f"/repositories/{self.beta}/feed?branch=main",
                     f"/repositories/{self.beta}/notes?branch=main"):
            text += self.client.get(path, headers=self.limited_h).text
        for forbidden in ("team/alpha", self.alpha, "Fix memory visibility", NEWEST, "Why we did this"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
