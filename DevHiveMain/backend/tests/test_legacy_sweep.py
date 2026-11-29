"""WP-B12, the legacy sweep: what was removed stays removed, no stored key is lost, and DevHive writes nothing to GitHub.

The GitHub proof has three parts. The removed routes answer 404 or 405 and their (patched) GitHub helpers are never
called. `GitHubClient` has no write method left. And a scan of the source shows the only requests that are not
reads: the sign-in code exchange and the revoke of DevHive's own access.
"""

import ast
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app import github
from app.config import Settings
from app.main import copy_legacy_keys, create_app
from app.models import AnswerCache, AuditEvent, LLMCredential, UserLLMCredential
from app.router import resolve_key
from app.security import token_cipher
from helpers import give_github_token
from test_ai_policy import Outside, PolicyBase, QUESTION
from test_flow import FakeGitHub, SHA

SECRET = "testing-secret-at-least-32-characters-long"
PASSWORD = "very-long-test-password"
APP_DIR = Path(__file__).resolve().parent.parent / "app"


def cipher(text: str) -> str:
    return token_cipher(SECRET).encrypt(text.encode()).decode()


class SweepBase(unittest.TestCase):
    """An owner (with GitHub connected), a member, an admin, an outsider, one workspace and one linked repository."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.patches = [patch("app.routes.auth.GitHubClient", FakeGitHub), patch("app.routes.repositories.GitHubClient", FakeGitHub)]
        for item in self.patches:
            item.start()
        self.app = create_app(Settings(self.db_url, SECRET))
        self.client = TestClient(self.app)
        self.owner, self.owner_h = self.register("owner@example.com", "Olive Owner")
        self.member, self.member_h = self.register("member@example.com", "Mia Member")
        self.admin, self.admin_h = self.register("admin@example.com", "Ada Admin")
        self.outsider, self.outsider_h = self.register("outsider@example.com", "Otto Outsider")
        self.project_id = self.client.post("/projects", headers=self.owner_h, json={"name": "Demo"}).json()["id"]
        give_github_token(self.app, self.owner["id"], "owner-github-token-with-many-characters")
        self.roles = {r["name"]: r for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_h).json()}
        for person, role in ((self.member, "Member"), (self.admin, "Admin")):
            added = self.client.post(f"/projects/{self.project_id}/people", headers=self.owner_h,
                                     json={"email": person["email"], "role_id": self.roles[role]["id"]})
            self.assertEqual(added.status_code, 201, added.text)
        linked = self.client.post(f"/projects/{self.project_id}/repositories", headers=self.owner_h,
                                  json={"github_owner": "team", "github_name": "alpha"})
        self.assertEqual(linked.status_code, 201, linked.text)
        self.repo_id = linked.json()["id"]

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


class LegacyKeyCopyTest(unittest.TestCase):
    """The old `user_llm_credentials` table is copied into `llm_credentials` when the app starts."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.restarted = []
        self.app = create_app(Settings(self.db_url, SECRET))
        client = TestClient(self.app)
        self.users = {}
        for name in ("a", "b", "c", "d"):
            made = client.post("/auth/register", json={"email": f"{name}@example.com", "name": f"Person {name}", "password": PASSWORD})
            self.assertEqual(made.status_code, 201, made.text)
            self.users[name] = made.json()["user"]["id"]
        client.close()
        self.keys = {"a": "gsk_old_key_for_person_a_1234567890", "b": "gsk_old_key_for_person_b_1234567890",
                     "new_b": "gsk_new_key_for_person_b_1234567890"}
        with self.app.state.session_factory() as db:
            db.add(UserLLMCredential(user_id=self.users["a"], provider="groq", key_ciphertext=cipher(self.keys["a"])))
            db.add(UserLLMCredential(user_id=self.users["b"], provider="groq", key_ciphertext=cipher(self.keys["b"])))
            db.add(UserLLMCredential(user_id=self.users["c"], provider="groq", key_ciphertext="not-a-valid-ciphertext"))
            db.add(LLMCredential(user_id=self.users["b"], provider="groq", key_ciphertext=cipher(self.keys["new_b"])))
            db.commit()
        self.before = self.stored()

    def tearDown(self):
        for app in (self.app, *self.restarted):
            app.state.engine.dispose()
        self.tmp.cleanup()

    def stored(self):
        with self.app.state.session_factory() as db:
            old = {(r.user_id, r.key_ciphertext) for r in db.scalars(select(UserLLMCredential))}
            new = {(r.user_id, r.provider, r.key_ciphertext) for r in db.scalars(select(LLMCredential))}
        return old, new

    def start(self):
        app = create_app(Settings(self.db_url, SECRET))  # a restart over the same database
        self.restarted.append(app)
        return app

    def personal_key(self, app, user_id):
        with app.state.session_factory() as db:
            return resolve_key(db, Settings(self.db_url, SECRET), type("U", (), {"id": user_id})(), "groq")

    def test_nothing_reads_the_old_table_any_more(self):
        self.assertEqual(self.personal_key(self.app, self.users["a"]), (None, "none"))  # the fallback is gone

    def test_starting_the_app_copies_an_old_key_so_it_still_answers(self):
        with self.assertLogs("devhive", "INFO") as logged:
            app = self.start()
        self.assertTrue(any("Copied 2 Groq key(s)" in line for line in logged.output), logged.output)
        self.assertEqual(self.personal_key(app, self.users["a"]), (self.keys["a"], "personal"))

    def test_no_stored_key_is_lost_and_an_existing_new_key_is_never_replaced(self):
        old_before, new_before = self.before
        self.start()
        old_after, new_after = self.stored()
        self.assertEqual(old_after, old_before)  # the old table is untouched (it stays one more release)
        by_user = {user: (provider, text) for user, provider, text in new_after}
        legacy = dict(old_before)
        self.assertEqual(by_user[self.users["a"]], ("groq", legacy[self.users["a"]]))  # the same ciphertext, not re-encrypted
        self.assertEqual(by_user[self.users["b"]][1], {u: t for u, _, t in new_before}[self.users["b"]])  # his new key won
        self.assertEqual(by_user[self.users["c"]][1], "not-a-valid-ciphertext")  # copied as it was, never judged or dropped
        self.assertNotIn(self.users["d"], by_user)  # nobody gets a key they never had
        every_ciphertext = {t for _, t in old_before} | {t for _, _, t in new_before}
        kept = {t for _, t in old_after} | {t for _, _, t in new_after}
        self.assertEqual(every_ciphertext - kept, set())
        self.assertEqual(len(new_after), 3)

    def test_it_is_idempotent_and_one_transaction(self):
        app = self.start()
        first = self.stored()
        self.assertEqual(copy_legacy_keys(app.state.engine), 0)  # nothing is left to copy
        self.start()  # another restart
        self.assertEqual(self.stored(), first)

    def test_a_failed_copy_leaves_nothing_half_done(self):
        engine = self.app.state.engine
        before = self.stored()
        with patch("app.main.insert", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                copy_legacy_keys(engine)
        self.assertEqual(self.stored(), before)
        self.assertEqual(copy_legacy_keys(engine), 2)  # and a later run still copies them

    def test_the_old_alias_routes_and_the_pasted_token_route_are_gone(self):
        with TestClient(self.start()) as client:
            made = client.post("/auth/login", json={"email": "a@example.com", "password": PASSWORD})
            headers = {"Authorization": "Bearer " + made.json()["token"]}
            for method in ("get", "put", "delete"):
                response = getattr(client, method)("/auth/llm", headers=headers, **({"json": {"api_key": "x"}} if method == "put" else {}))
                self.assertIn(response.status_code, (404, 405), method)
            self.assertEqual(client.put("/auth/github", headers=headers, json={"token": "t" * 30}).status_code, 404)
            self.assertTrue(client.get("/auth/llm/groq", headers=headers).json()["configured"])  # the copy is what answers


class RemovedRoutesTest(SweepBase):
    def paths(self):
        p, r = self.project_id, self.repo_id
        return [
            ("get", f"/projects/{p}/members"), ("put", f"/projects/{p}/members"), ("delete", f"/projects/{p}/members/x"),
            ("get", f"/projects/{p}/invitations"), ("post", f"/projects/{p}/invitations"),
            ("delete", f"/projects/{p}/invitations/x"),
            ("post", f"/repositories/{r}/file-chat"), ("get", f"/repositories/{r}/search"),
            ("post", f"/projects/{p}/repositories/new"), ("post", f"/repositories/{r}/branches"),
            ("post", f"/repositories/{r}/pulls"), ("put", f"/repositories/{r}/pulls/7/merge"),
            ("get", f"/repositories/{r}/activity"), ("get", f"/repositories/{r}/history"),
            ("get", f"/repositories/{r}/contributors"), ("get", f"/repositories/{r}/tree"),
            ("get", f"/repositories/{r}/audit"), ("get", f"/repositories/{r}/sync-schedule"),
            ("get", f"/projects/{p}/ai-usage"),
        ]

    def test_every_removed_route_answers_404_or_405_even_for_the_owner(self):
        for method, path in self.paths():
            with self.subTest(method=method, path=path):
                response = getattr(self.client, method)(path, headers=self.owner_h,
                                                        **({"json": {}} if method in ("post", "put") else {}))
                self.assertIn(response.status_code, (404, 405), response.text)

    def test_the_old_github_write_routes_never_reach_github(self):
        writers = {name: MagicMock(name=name) for name in ("create_repository", "create_branch", "create_pull_request", "merge_pull_request")}
        calls = [("post", f"/projects/{self.project_id}/repositories/new", {"name": "x", "description": "", "private": True}),
                 ("post", f"/repositories/{self.repo_id}/branches", {"source": "main", "name": "feature/new"}),
                 ("post", f"/repositories/{self.repo_id}/pulls", {"head": "feature/work", "base": "main", "title": "Feature"}),
                 ("put", f"/repositories/{self.repo_id}/pulls/7/merge", None)]
        with patch.multiple(FakeGitHub, create=True, **writers):  # the fake has no write methods; these stand in for them
            for method, path, body in calls:
                for headers in (self.owner_h, self.admin_h, self.member_h):
                    response = getattr(self.client, method)(path, headers=headers, **({"json": body} if body else {}))
                    self.assertIn(response.status_code, (404, 405), (path, response.text))
        for name, mock in writers.items():
            mock.assert_not_called()

    def test_the_kept_reads_still_work(self):
        branches = self.client.get(f"/repositories/{self.repo_id}/branches", headers=self.member_h)
        self.assertEqual(branches.status_code, 200, branches.text)
        pulls = self.client.get(f"/repositories/{self.repo_id}/pulls", headers=self.member_h)
        self.assertEqual(pulls.status_code, 200, pulls.text)
        self.assertEqual(pulls.json()[0]["number"], 7)
        self.assertNotIn("can_merge", pulls.json()[0])
        self.client.post(f"/repositories/{self.repo_id}/sync", headers=self.owner_h, params={"branch": "feature/work/child"})
        detail = self.client.get(f"/repositories/{self.repo_id}/history/{SHA}", headers=self.member_h,
                                 params={"branch": "feature/work/child"})
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(self.client.get(f"/projects/{self.project_id}/audit", headers=self.owner_h).status_code, 200)
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/sync-status", headers=self.member_h,
                                         params={"branch": "main"}).status_code, 200)
        self.assertEqual(self.client.get(f"/projects/{self.project_id}/ai", headers=self.owner_h).status_code, 200)

    def test_the_people_routes_still_follow_the_same_permission(self):
        body = {"email": "outsider@example.com", "role_id": self.roles["Viewer"]["id"]}
        denied = self.client.post(f"/projects/{self.project_id}/people", headers=self.member_h, json=body)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(self.client.post(f"/projects/{self.project_id}/people", headers=self.admin_h, json=body).status_code, 201)
        member_view = self.client.get(f"/projects/{self.project_id}/people", headers=self.member_h).json()
        admin_view = self.client.get(f"/projects/{self.project_id}/people", headers=self.admin_h).json()
        self.assertEqual((member_view["can_manage"], member_view["pending"]), (False, []))
        self.assertTrue(admin_view["can_manage"])


class GitHubClientIsReadOnlyTest(unittest.TestCase):
    """Every request DevHive can send to GitHub, listed: reads, the sign-in code exchange and the revoke."""

    WRITE_VERBS = {"post", "put", "patch", "delete", "request", "write"}

    def calls(self):
        """(function, verb) for every call to a verb that could change something, in app/github.py."""
        tree = ast.parse((APP_DIR / "github.py").read_text(encoding="utf-8"))
        found = []
        for function in ast.walk(tree):
            if isinstance(function, ast.FunctionDef):
                for node in ast.walk(function):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in self.WRITE_VERBS:
                        found.append((function.name, node.func.attr, node))
        return found

    def test_no_write_helper_is_left(self):
        for name in ("create_repository", "create_branch", "create_pull_request", "merge_pull_request", "write",
                     "events", "history", "pull_request"):
            self.assertFalse(hasattr(github.GitHubClient, name), name)

    def test_the_only_requests_that_are_not_reads_are_the_code_exchange_and_the_revoke(self):
        found = [(function, verb) for function, verb, _ in self.calls()]
        self.assertEqual(sorted(found), [("exchange_code", "post"), ("revoke_grant", "request")])
        (revoke,) = [node for function, _, node in self.calls() if function == "revoke_grant"]
        self.assertEqual(ast.literal_eval(revoke.args[0]), "DELETE")
        self.assertTrue(ast.unparse(revoke.args[1]).startswith("f'https://api.github.com/applications/"))
        (exchange,) = [node for function, _, node in self.calls() if function == "exchange_code"]
        self.assertEqual(ast.literal_eval(exchange.args[0]), "https://github.com/login/oauth/access_token")

    def test_the_client_methods_all_go_through_get_or_the_archive_download(self):
        tree = ast.parse((APP_DIR / "github.py").read_text(encoding="utf-8"))
        client = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "GitHubClient")
        verbs = {node.func.attr for method in client.body if isinstance(method, ast.FunctionDef)
                 for node in ast.walk(method) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr in {"get", "stream", "request", "send", "post", "put", "patch", "delete"}}
        self.assertEqual(verbs, {"get", "stream"})
        for node in ast.walk(client):  # the one stream() call is a GET
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "stream":
                self.assertEqual(ast.literal_eval(node.args[0]), "GET")

    def test_the_two_exceptions_send_exactly_what_they_say(self):
        seen = []

        def post(url, **kwargs):
            seen.append(("POST", url))
            return MagicMock(status_code=200, json=lambda: {"access_token": "t", "scope": "repo"})

        def request(method, url, **kwargs):
            seen.append((method, url))
            return MagicMock(status_code=204)

        with patch("app.github.httpx.post", side_effect=post), patch("app.github.httpx.request", side_effect=request):
            github.exchange_code("client", "secret", "code", "v" * 43, "http://localhost/cb")
            self.assertTrue(github.revoke_grant("client", "secret", "token"))
        self.assertEqual(seen, [("POST", "https://github.com/login/oauth/access_token"),
                                ("DELETE", "https://api.github.com/applications/client/grant")])

    def test_no_other_module_talks_to_github(self):
        for path in sorted(APP_DIR.rglob("*.py")):
            if path.name == "github.py":
                continue
            source = path.read_text(encoding="utf-8")
            for host in ("api.github.com", "codeload.github.com", "github.com/login"):
                self.assertNotIn(host, source, f"{path.name} mentions {host}")


class PermissionNamesTest(SweepBase):
    """push, merge and create_branch are not offered for new role edits, and stay valid in roles that hold them."""

    OLD = ["push", "merge", "create_branch"]

    def catalog(self):
        return [row["name"] for row in self.client.get("/permissions", headers=self.owner_h).json()]

    def test_the_catalog_no_longer_offers_them(self):
        names = self.catalog()
        for old in self.OLD:
            self.assertNotIn(old, names)
        self.assertEqual(sorted(names), ["create_repository", "manage_members", "view_audit", "write_tcc"])

    def test_a_role_that_holds_them_still_loads_and_saves(self):
        admin = self.roles["Admin"]
        self.assertTrue(set(self.OLD) <= set(admin["permissions"]), admin)  # the default Admin role holds all three
        saved = self.client.put(f"/projects/{self.project_id}/roles/{admin['id']}", headers=self.owner_h, json={
            "name": "Admin", "color": admin["color"], "position": admin["position"],
            "permissions": admin["permissions"] + ["write_tcc"] if "write_tcc" not in admin["permissions"] else admin["permissions"]})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(set(self.OLD) <= set(saved.json()["permissions"]))
        again = {r["name"]: r for r in self.client.get(f"/projects/{self.project_id}/roles", headers=self.owner_h).json()}
        self.assertTrue(set(self.OLD) <= set(again["Admin"]["permissions"]))
        made = self.client.post(f"/projects/{self.project_id}/roles", headers=self.owner_h,
                                json={"name": "Old style", "permissions": self.OLD})
        self.assertEqual(made.status_code, 201, made.text)
        self.assertEqual(sorted(made.json()["permissions"]), sorted(self.OLD))
        mine = self.client.get(f"/repositories/{self.repo_id}/access", headers=self.admin_h, params={"branch": "feature/work"}).json()
        self.assertTrue(mine["push"] and mine["merge"] and mine["create_branch"])  # still honoured by the rules engine


class PlainRefusalTest(SweepBase):
    def detail(self, response):
        self.assertEqual(response.status_code, 403, response.text)
        return response.json()["detail"]

    def test_a_refusal_on_the_people_page_is_a_sentence_without_a_permission_name(self):
        base = f"/projects/{self.project_id}/people"
        viewer = self.roles["Viewer"]["id"]
        added = self.detail(self.client.post(base, headers=self.member_h, json={"email": "outsider@example.com", "role_id": viewer}))
        self.assertEqual(added, "Only the owner or an admin can change who is in this workspace.")
        changed = self.detail(self.client.put(f"{base}/{self.admin['id']}", headers=self.member_h, json={"role_id": viewer}))
        removed = self.detail(self.client.delete(f"{base}/{self.admin['id']}", headers=self.member_h))
        for text in (changed, removed):
            self.assertEqual(text, "Only the owner or an admin can change who is in this workspace.")
        looked_up = self.detail(self.client.get(f"{base}/lookup", headers=self.member_h, params={"login": "octocat"}))
        self.assertNotIn("manage_members", looked_up)
        for text in (added, changed, removed, looked_up):
            self.assertNotIn("_", text)

    def test_other_refusals_a_person_can_meet_are_plain_too(self):
        audit = self.detail(self.client.get(f"/projects/{self.project_id}/audit", headers=self.member_h))
        self.assertEqual(audit, "Only the owner or an admin can read the audit log.")
        roles = self.detail(self.client.post(f"/projects/{self.project_id}/roles", headers=self.admin_h,
                                             json={"name": "Lead", "permissions": ["write_tcc"]}))
        self.assertEqual(roles, "Only the workspace owner can do this.")
        repo = self.detail(self.client.post(f"/projects/{self.project_id}/repositories", headers=self.member_h,
                                            json={"github_owner": "team", "github_name": "beta"}))
        self.assertEqual(repo, "Only the owner or an admin can add or remove repositories.")

    def test_the_audit_log_still_records_the_permission_name(self):
        self.client.post(f"/projects/{self.project_id}/people", headers=self.member_h,
                         json={"email": "outsider@example.com", "role_id": self.roles["Viewer"]["id"]})
        with self.app.state.session_factory() as db:
            rows = db.scalars(select(AuditEvent).where(AuditEvent.actor_id == self.member["id"], AuditEvent.allowed.is_(False))).all()
        self.assertEqual([row.action for row in rows], ["manage_members"])

    def test_other_errors_are_left_alone(self):
        self.assertEqual(self.client.get(f"/projects/{self.project_id}", headers=self.outsider_h).json()["detail"], "Project not found")
        again = self.client.post(f"/projects/{self.project_id}/people", headers=self.admin_h,
                                 json={"email": "owner@example.com", "role_id": self.roles["Viewer"]["id"]})
        self.assertEqual((again.status_code, again.json()["detail"]), (409, "The project owner has a fixed owner role"))


class AiPolicyPurgeTest(PolicyBase):
    """Switching outside answers off deletes the workspace's saved answers; switching on needs no purge."""

    def cached(self, repo_id=None):
        with self.app.state.session_factory() as db:
            return db.scalar(select(func.count()).select_from(AnswerCache).where(AnswerCache.repository_id == (repo_id or self.repo_id)))

    def test_the_saved_answers_go_when_outside_answers_are_turned_off(self):
        _, keyless = self.make_app()
        plain = self.chat(client=keyless)  # what the no-AI path writes on its own
        with Outside():
            first = self.chat()
        self.assertEqual((first["llm_status"], self.cached()), ("ok", 1))
        with Outside():
            self.assertTrue(self.chat()["cached"])  # served from the cache while the policy allows it
        self.set_policy(answers=False, summaries=True)
        self.assertEqual(self.cached(), 0)
        with Outside() as outside:
            again = self.chat()
        self.assertEqual((outside.urls, outside.raw), ([], []))
        self.assertEqual(again["llm_status"], "workspace_off")
        self.assertNotIn("cached", again)
        self.assertEqual(again["answer"], plain["answer"])  # the extractive text, not the old AI text
        self.assertNotEqual(again["answer"], first["answer"])
        self.assertEqual(self.cached(), 0)

    def test_only_this_workspaces_answers_are_purged(self):
        other = self.client.post("/projects", headers=self.owner_h, json={"name": "Other"}).json()["id"]
        linked = self.client.post(f"/projects/{other}/repositories", headers=self.owner_h,
                                  json={"github_owner": "team", "github_name": "beta"})
        self.assertEqual(linked.status_code, 201, linked.text)
        other_repo = linked.json()["id"]
        self.assertEqual(self.client.post(f"/repositories/{other_repo}/sync", headers=self.owner_h,
                                          params={"branch": "main", "limit": 50}).status_code, 200)
        with Outside():
            self.chat()
            answered = self.client.post(f"/repositories/{other_repo}/chat", headers=self.owner_h,
                                        json={"branch": "main", "message": QUESTION})
        self.assertEqual(answered.json()["llm_status"], "ok")
        self.assertEqual((self.cached(), self.cached(other_repo)), (1, 1))
        self.set_policy(answers=False, summaries=True)
        self.assertEqual((self.cached(), self.cached(other_repo)), (0, 1))

    def test_turning_it_back_on_or_changing_only_summaries_purges_nothing(self):
        with Outside():
            self.chat()
        self.set_policy(answers=True, summaries=False)  # answers stay on: the cache stays
        self.assertEqual(self.cached(), 1)
        self.set_policy(answers=False, summaries=False)
        self.assertEqual(self.cached(), 0)
        self.set_policy(answers=True, summaries=True)  # back on: nothing to purge, and nothing is brought back
        self.assertEqual(self.cached(), 0)
        with Outside() as outside:
            back = self.chat()
        self.assertEqual((back["llm_status"], len(outside.urls), self.cached()), ("ok", 1, 1))

    def test_a_refused_change_purges_nothing(self):
        with Outside():
            self.chat()
        self.set_policy(answers=False, summaries=True, headers=self.people["Admin"], expect=403)
        self.assertEqual(self.cached(), 1)

    def test_the_purge_and_the_policy_are_one_transaction(self):
        with Outside():
            self.chat()
        with patch("app.routes.projects.log", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.client.put(f"/projects/{self.project_id}/ai-policy", headers=self.owner_h,
                                json={"remote_answers": False, "remote_summaries": True})
        self.assertEqual(self.cached(), 1)  # the delete was rolled back with the failed change
        self.assertEqual(self.get_policy()["remote_answers"], True)


if __name__ == "__main__":
    unittest.main()
