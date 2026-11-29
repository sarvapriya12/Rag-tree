"""Security fixes: unproven accounts are secured by a verified sign-in (S-01), limited admins cannot widen access
(S-02), the audit log records denials and security events (S-08), and emails are shown only to managers (S-15)."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from app.config import Settings
from app.main import create_app
from app.models import (AuditEvent, ExternalIdentity, GitHubProfile, Invitation, LLMCredential, Membership, User,
                        UserLLMCredential)
import test_people

SECRET = "testing-secret-at-least-32-characters-long"
VERIFIER = "v" * 64
PASSWORD = "a-long-test-password"
GROQ_KEY = "gsk_attackerplantedkey1234567890"
CALLBACK = "http://127.0.0.1:3000/api/github/callback"

GRANTS = {
    "code-victim": ("tok-victim", {"read:user", "user:email"}),
    "code-attacker-repo": ("tok-attacker", {"repo", "read:user", "user:email"}),
}
ACCOUNTS = {
    "tok-victim": {"id": 7001, "login": "victim-gh", "name": "Victim"},
    "tok-attacker": {"id": 7002, "login": "attacker-gh", "name": "Attacker"},
}
EMAILS = {
    "tok-victim": [{"email": "Victim@Example.com", "verified": True, "primary": True}],
    "tok-attacker": [{"email": "attacker@example.com", "verified": True, "primary": True}],
}


def fake_exchange(client_id, client_secret, code, verifier, redirect_uri):
    token, scopes = GRANTS[code]
    return {"token": token, "scopes": set(scopes)}


class FakeGH:
    def __init__(self, token):
        self.token = token

    def identity(self):
        return dict(ACCOUNTS[self.token])

    def emails(self):
        return EMAILS.get(self.token, [])


def supabase_user(sub, email):
    return {"id": sub, "email": email, "email_confirmed_at": "2026-10-08T00:00:00Z", "user_metadata": {"name": "Person"}}


def bearer(token):
    return {"Authorization": "Bearer " + token}


class AccountBase(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        from app.main import app as import_app
        import_app.state.engine.dispose()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        self.app = create_app(Settings(url, SECRET, github_client_id="client-id", github_client_secret="client-secret"))
        self.client = TestClient(self.app)
        for item in (patch("app.routes.auth.exchange_code", fake_exchange), patch("app.routes.auth.GitHubClient", FakeGH)):
            item.start()
            self.addCleanup(item.stop)

    def tearDown(self):
        self.client.close()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def register(self, email="victim@example.com", name="Whoever"):
        created = self.client.post("/auth/register", json={"email": email, "name": name, "password": PASSWORD})
        self.assertEqual(created.status_code, 201, created.text)
        return created.json()["user"], created.json()["token"]

    def google(self, email="victim@example.com", sub="sb-1"):
        with patch("app.routes.auth.verified_user", return_value=supabase_user(sub, email)):
            return self.client.post("/auth/supabase", json={"access_token": "verified-token-with-enough-characters"})

    def github(self, code="code-victim"):
        return self.client.post("/auth/github/signin", json={"code": code, "code_verifier": VERIFIER, "redirect_uri": CALLBACK})

    def connect(self, code, token):
        return self.client.post("/auth/github/connect", headers=bearer(token),
                                json={"code": code, "code_verifier": VERIFIER, "redirect_uri": CALLBACK})

    def rows(self, model, *where):
        with self.app.state.session_factory() as db:
            return db.execute(select(model).where(*where)).scalars().all()

    def events(self, action):
        return self.rows(AuditEvent, AuditEvent.action == action)


class SecureUnprovenAccountTest(AccountBase):
    def test_google_sign_in_secures_an_account_registered_with_the_same_email(self):  # 1
        _, token_a = self.register()
        first = self.google()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIs(first.json()["account_secured"], True)
        self.assertEqual(self.client.post("/auth/login", json={"email": "victim@example.com", "password": PASSWORD}).status_code, 401)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(token_a)).status_code, 401)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(first.json()["token"])).status_code, 200)
        info = self.client.get("/auth/connections", headers=bearer(first.json()["token"])).json()
        self.assertFalse(info["password"]["set"])
        second = self.google()
        self.assertEqual(second.status_code, 200, second.text)
        self.assertIs(second.json()["account_secured"], False)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(first.json()["token"])).status_code, 200, "the second sign-in keeps earlier sessions")
        self.assertEqual(len(self.events("account.secured")), 1)

    def test_github_sign_in_secures_an_account_registered_with_the_same_email(self):  # 2
        _, token_a = self.register()
        first = self.github()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIs(first.json()["account_secured"], True)
        self.assertEqual(self.client.post("/auth/login", json={"email": "victim@example.com", "password": PASSWORD}).status_code, 401)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(token_a)).status_code, 401)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(first.json()["token"])).status_code, 200)
        self.assertIs(self.github().json()["account_secured"], False)

    def test_an_attackers_github_link_and_personal_keys_are_removed(self):  # 3
        user, token_a = self.register()
        self.assertEqual(self.client.put("/auth/llm/groq", headers=bearer(token_a), json={"api_key": GROQ_KEY}).status_code, 200)
        self.assertEqual(self.connect("code-attacker-repo", token_a).status_code, 200)
        with self.app.state.session_factory() as db:  # a key saved before the multi-provider table existed
            db.add(UserLLMCredential(user_id=user["id"], provider="groq", key_ciphertext="legacy-ciphertext"))
            db.commit()
        self.assertTrue(self.rows(LLMCredential))
        self.assertTrue(self.rows(ExternalIdentity, ExternalIdentity.provider == "github"))
        self.assertEqual(self.google().json()["account_secured"], True)
        self.assertEqual(self.rows(LLMCredential), [])
        self.assertEqual(self.rows(UserLLMCredential), [])
        self.assertEqual(self.rows(ExternalIdentity, ExternalIdentity.provider == "github"), [])
        self.assertEqual(self.rows(GitHubProfile), [])
        row = self.rows(User, User.id == user["id"])[0]
        self.assertIsNone(row.github_token_ciphertext)
        self.assertIs(row.email_verified, True)
        self.assertIs(row.password_set, False)

    def test_the_attackers_github_account_cannot_sign_in_to_the_victims_account_afterwards(self):
        _, token_a = self.register()
        self.connect("code-attacker-repo", token_a)  # attacker links their own GitHub id to the victim's address
        self.google()
        # their GitHub account no longer maps to the account, so signing in with it makes a different one
        mine = self.github("code-attacker-repo")
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertEqual(mine.json()["user"]["email"], "attacker@example.com")

    def test_an_account_made_by_google_is_not_reset_by_a_later_github_sign_in(self):  # 4
        created = self.google()
        self.assertIs(created.json()["account_secured"], False)
        linked = self.github()
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertIs(linked.json()["account_secured"], False)
        self.assertEqual(linked.json()["user"]["id"], created.json()["user"]["id"])
        self.assertEqual(self.client.get("/auth/me", headers=bearer(created.json()["token"])).status_code, 200)

    def test_an_account_made_by_github_is_not_reset_by_a_later_google_sign_in(self):
        created = self.github()
        linked = self.google()
        self.assertIs(linked.json()["account_secured"], False)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(created.json()["token"])).status_code, 200)

    def test_a_waiting_email_invitation_is_claimed_after_securing(self):  # 5
        owner, owner_token = self.register("owner@example.com", "Owner")
        project = self.client.post("/projects", headers=bearer(owner_token), json={"name": "Demo"}).json()["id"]
        role = self.client.get(f"/projects/{project}/roles", headers=bearer(owner_token)).json()[0]["id"]
        user, _ = self.register()
        with self.app.state.session_factory() as db:
            db.add(Invitation(project_id=project, email="victim@example.com", role_id=role, invited_by=owner["id"]))
            db.commit()
        self.assertEqual(self.rows(Membership), [])
        self.assertTrue(self.google().json()["account_secured"])
        self.assertEqual([m.user_id for m in self.rows(Membership)], [user["id"]])
        self.assertEqual(self.rows(Invitation), [])

    def test_workspaces_survive_securing(self):
        user, token_a = self.register()
        project = self.client.post("/projects", headers=bearer(token_a), json={"name": "Mine"}).json()["id"]
        fresh = self.google().json()["token"]
        self.assertEqual([p["id"] for p in self.client.get("/projects", headers=bearer(fresh)).json()], [project])

    def test_a_verified_account_with_a_password_is_not_secured(self):
        user, token_a = self.register()
        self.client.put("/auth/llm/groq", headers=bearer(token_a), json={"api_key": GROQ_KEY})
        self.connect("code-attacker-repo", token_a)
        with self.app.state.session_factory() as db:  # what the WP-B01 migration did to accounts that already existed
            db.execute(update(User).where(User.id == user["id"]).values(email_verified=True))
            db.commit()
        signed = self.google()
        self.assertEqual(signed.status_code, 200, signed.text)
        self.assertIs(signed.json()["account_secured"], False)
        self.assertEqual(self.client.post("/auth/login", json={"email": "victim@example.com", "password": PASSWORD}).status_code, 200)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(token_a)).status_code, 200)
        self.assertEqual(len(self.rows(LLMCredential)), 1)
        self.assertEqual(len(self.rows(ExternalIdentity, ExternalIdentity.provider == "github")), 1)
        github = self.github()  # and the same through GitHub: the email matches, the account is proven, the link differs
        self.assertEqual(github.status_code, 409, github.text)  # it already has a different GitHub account

    def test_an_old_account_made_by_a_verified_sign_in_counts_as_proven(self):
        created = self.google()
        with self.app.state.session_factory() as db:  # before the column existed: NULL, password unusable
            db.execute(update(User).values(email_verified=None))
            db.execute(ExternalIdentity.__table__.delete())
            db.commit()
        again = self.google(sub="sb-2")
        self.assertIs(again.json()["account_secured"], False)
        self.assertEqual(self.client.get("/auth/me", headers=bearer(created.json()["token"])).status_code, 200)

    def test_linking_google_or_resetting_a_password_proves_the_email(self):
        user, token_a = self.register()
        with patch("app.routes.auth.verified_user", return_value=supabase_user("sb-1", "victim@example.com")):
            linked = self.client.post("/auth/supabase/link", headers=bearer(token_a), json={"access_token": "verified-token-with-enough-characters"})
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertIs(self.rows(User, User.id == user["id"])[0].email_verified, True)
        other, _ = self.register("other@example.com", "Other")
        with patch("app.routes.auth.verified_user", return_value=supabase_user("sb-9", "other@example.com")):
            reset = self.client.post("/auth/password/reset", json={"access_token": "recovery-token-with-enough-characters", "new_password": "another-long-password"})
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertIs(self.rows(User, User.id == other["id"])[0].email_verified, True)

    def test_new_accounts_from_a_verified_sign_in_are_verified_and_registered_ones_are_not(self):
        self.google("g@example.com", "sb-g")
        self.github()
        self.register("plain@example.com", "Plain")
        flags = {u.email: u.email_verified for u in self.rows(User)}
        self.assertEqual(flags, {"g@example.com": True, "victim@example.com": True, "plain@example.com": None})


class SecurityEventsTest(AccountBase):
    def secrets_absent(self):
        for row in self.rows(AuditEvent):
            for text in (row.target, row.detail):
                for secret in (PASSWORD, GROQ_KEY, "@example.com", "tok-", "another-long-password"):
                    self.assertNotIn(secret, text, f"{row.action} leaks {secret}")

    def test_password_sign_in_and_failure_are_recorded(self):
        user, _ = self.register()
        self.assertEqual(self.client.post("/auth/login", json={"email": "victim@example.com", "password": "wrong-password-here"}).status_code, 401)
        self.assertEqual(self.client.post("/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-here"}).status_code, 401)
        self.assertEqual(self.client.post("/auth/login", json={"email": "victim@example.com", "password": PASSWORD}).status_code, 200)
        failed, ok = self.events("auth.login.failed"), self.events("auth.login")
        self.assertEqual([(r.actor_id, r.target, r.allowed, r.project_id) for r in failed], [(user["id"], "password", False, None)])
        self.assertEqual([(r.actor_id, r.target, r.allowed) for r in ok], [(user["id"], "password", True)])
        self.secrets_absent()

    def test_google_and_github_sign_in_are_recorded(self):
        self.google("g@example.com", "sb-g")
        self.github()
        self.assertEqual([r.target for r in self.events("auth.login")], ["google", "github"])
        self.secrets_absent()

    def test_keys_connections_and_resets_are_recorded(self):
        user, token = self.register()
        self.client.put("/auth/llm/groq", headers=bearer(token), json={"api_key": GROQ_KEY})
        self.client.delete("/auth/llm/groq", headers=bearer(token))
        self.connect("code-attacker-repo", token)
        with patch("app.routes.auth.revoke_grant", return_value=True):
            self.assertEqual(self.client.delete("/auth/connections/github", headers=bearer(token)).status_code, 200)
        self.assertEqual(self.client.delete("/auth/connections/google", headers=bearer(token)).status_code, 200)
        with patch("app.routes.auth.verified_user", return_value=supabase_user("sb-1", "victim@example.com")):
            self.client.post("/auth/password/reset", json={"access_token": "recovery-token-with-enough-characters", "new_password": "another-long-password"})
        mine = {r.action: (r.target, r.allowed, r.actor_id) for r in self.rows(AuditEvent) if r.action.startswith("auth.")}
        self.assertEqual(mine["auth.key.save"], ("groq", True, user["id"]))
        self.assertEqual(mine["auth.key.delete"], ("groq", True, user["id"]))
        self.assertEqual(mine["auth.github.connect"], ("attacker-gh", True, user["id"]))
        self.assertEqual(mine["auth.github.disconnect"], (user["id"], True, user["id"]))
        self.assertEqual(mine["auth.google.disconnect"], (user["id"], True, user["id"]))
        self.assertEqual(mine["auth.password.reset"], (user["id"], True, user["id"]))
        self.secrets_absent()


class PeopleSecurity(test_people.PeopleBase):
    def setUp(self):
        super().setUp()
        self.limited, self.limited_headers = self.member_with("limited@example.com", "Limited Admin", self.admin, repository_ids=[self.alpha])
        self.unlimited, self.unlimited_headers = self.member_with("unlimited@example.com", "Unlimited Admin", self.admin)
        self.worker, self.worker_headers = self.member_with("worker@example.com", "Worker", self.member_role)

    def put(self, user_id, headers, **body):
        return self.client.put(f"/projects/{self.project_id}/people/{user_id}", headers=headers, json=body)

    def audit_rows(self, *where):
        with self.app.state.session_factory() as db:
            return db.execute(select(AuditEvent).where(*where)).scalars().all()

    # S-02

    def test_a_limited_admin_cannot_lift_their_own_limit(self):  # 6
        response = self.put(self.limited["id"], self.limited_headers, all_repositories=True)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["detail"], "You cannot change your own repository access")
        self.assertEqual(self.repos_of(self.limited_headers), [self.alpha])
        self.assertEqual(self.put(self.limited["id"], self.limited_headers, repository_ids=[self.alpha, self.beta]).status_code, 403)
        self.assertEqual(self.repos_of(self.limited_headers), [self.alpha])

    def test_a_limited_admin_cannot_grant_all_repositories(self):  # 7
        response = self.add(headers=self.limited_headers, expect=403, github_login="octocat", role_id=self.viewer)
        self.assertEqual(response["detail"], "Your access is limited to specific repositories, so you can only give access to those")
        self.add(headers=self.limited_headers, expect=403, email="later@example.com", role_id=self.viewer)
        self.assertEqual(self.people()["pending"], [])

    def test_a_limited_admin_can_grant_only_what_they_can_see(self):  # 8
        outside = self.add(headers=self.limited_headers, expect=403, github_login="octocat", role_id=self.viewer, repository_ids=[self.beta])
        self.assertEqual(outside["detail"], "You can only give access to repositories you can see")
        self.add(headers=self.limited_headers, expect=403, github_login="octocat", role_id=self.viewer, repository_ids=[self.alpha, self.beta])
        inside = self.add(headers=self.limited_headers, github_login="octocat", role_id=self.viewer, repository_ids=[self.alpha])
        self.assertEqual(inside["invite"]["repository_ids"], [self.alpha])
        self.assertTrue(self.audit_rows(AuditEvent.action == "access.grant", AuditEvent.allowed == False))  # noqa: E712

    def test_a_limited_admin_cannot_update_someone_to_more_than_they_see(self):
        narrow, _ = self.member_with("narrow@example.com", "Narrow", self.member_role, repository_ids=[self.alpha])
        self.assertEqual(self.put(narrow["id"], self.limited_headers, repository_ids=[self.beta]).status_code, 403)
        self.assertEqual(self.put(narrow["id"], self.limited_headers, all_repositories=True).status_code, 403)
        self.assertEqual(self.put(narrow["id"], self.limited_headers, repository_ids=[self.alpha]).status_code, 200)

    def test_a_limited_admin_cannot_change_someone_who_sees_more(self):  # 9
        for target in (self.worker, self.unlimited):
            response = self.put(target["id"], self.limited_headers, role_id=self.viewer)
            self.assertEqual(response.status_code, 403, response.text)
            self.assertEqual(response.json()["detail"], "This person can see repositories you cannot, so you cannot change their access")
        removed = self.client.delete(f"/projects/{self.project_id}/people/{self.worker['id']}", headers=self.limited_headers)
        self.assertEqual(removed.status_code, 403, removed.text)
        wider, _ = self.member_with("wider@example.com", "Wider", self.member_role, repository_ids=[self.alpha, self.beta])
        self.assertEqual(self.put(wider["id"], self.limited_headers, role_id=self.viewer).status_code, 403)
        same, _ = self.member_with("same@example.com", "Same", self.member_role, repository_ids=[self.alpha])
        self.assertEqual(self.put(same["id"], self.limited_headers, role_id=self.viewer).status_code, 200)
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{same['id']}", headers=self.limited_headers).status_code, 204)
        # leaving a workspace yourself is not blocked by this rule
        self.assertEqual(self.client.delete(f"/projects/{self.project_id}/people/{self.limited['id']}", headers=self.limited_headers).status_code, 204)

    def test_a_limited_admin_cannot_cancel_an_invitation_for_more_than_they_see(self):
        everything = self.add(github_login="octocat", role_id=self.viewer)["invite"]["id"]
        both = self.add(email="both@example.com", role_id=self.viewer, repository_ids=[self.alpha, self.beta])["invite"]["id"]
        only_alpha = self.add(email="alpha@example.com", role_id=self.viewer, repository_ids=[self.alpha])["invite"]["id"]
        cancel = lambda invite: self.client.delete(f"/projects/{self.project_id}/invites/{invite}", headers=self.limited_headers)  # noqa: E731
        self.assertEqual(cancel(everything).status_code, 403)
        self.assertEqual(cancel(both).status_code, 403)
        self.assertEqual(cancel(only_alpha).status_code, 204)
        self.assertEqual(len(self.people()["pending"]), 2)

    def test_the_owner_and_an_unlimited_admin_can_still_grant_and_change(self):  # 10
        for headers in (self.owner_headers, self.unlimited_headers):
            self.add(headers=headers, github_login="octocat", role_id=self.viewer)
            self.add(headers=headers, email="later@example.com", role_id=self.viewer, repository_ids=[self.beta])
            self.assertEqual(self.put(self.limited["id"], headers, all_repositories=True).status_code, 200)
            self.assertEqual(self.put(self.limited["id"], headers, repository_ids=[self.alpha]).status_code, 200)
            self.assertEqual(self.put(self.worker["id"], headers, role_id=self.viewer).status_code, 200)
            self.assertEqual(self.put(self.worker["id"], headers, role_id=self.member_role).status_code, 200)
        self.assertEqual(set(self.repos_of(self.limited_headers)), {self.alpha})

    def test_adding_by_email_refuses_a_limited_admin_unless_the_repositories_are_named(self):  # 11, ported from /members and /invitations
        existing = self.add(headers=self.limited_headers, expect=403, email="worker@example.com", role_id=self.viewer)  # an account
        self.assertEqual(existing["detail"], "Your access is limited to specific repositories, so you can only give access to those")
        self.add(headers=self.limited_headers, expect=403, email="new@example.com", role_id=self.viewer)  # no account yet
        self.assertEqual(self.add(headers=self.unlimited_headers, email="worker@example.com", role_id=self.viewer)["status"], "member")
        self.add(headers=self.limited_headers, email="new@example.com", role_id=self.viewer, repository_ids=[self.alpha])  # allowed: within their own

    # S-08

    def test_allowed_reads_write_nothing_and_denials_are_recorded(self):  # 12
        before = len(self.audit_rows())
        scope = self.client.get(f"/repositories/{self.alpha}/scope-tree", headers=self.worker_headers, params={"branch": "main"})
        self.assertEqual(scope.status_code, 200, scope.text)
        self.assertEqual(self.client.get(f"/projects/{self.project_id}/people", headers=self.worker_headers).status_code, 200)
        self.assertEqual(len(self.audit_rows()), before)
        self.add(headers=self.worker_headers, expect=403, github_login="octocat", role_id=self.viewer)
        denials = self.audit_rows(AuditEvent.allowed == False, AuditEvent.actor_id == self.worker["id"])  # noqa: E712
        self.assertEqual([(r.action, r.project_id) for r in denials], [("manage_members", self.project_id)])
        self.assertEqual(len(self.audit_rows()), before + 1)

    def test_a_denied_change_still_records_who_tried(self):
        self.assertEqual(self.client.post(f"/projects/{self.project_id}/roles", headers=self.limited_headers,
                                          json={"name": "Lead", "permissions": ["push"]}).status_code, 403)
        self.assertTrue(self.audit_rows(AuditEvent.action == "manage_permissions", AuditEvent.actor_id == self.limited["id"]))

    # S-15

    def test_emails_are_shown_only_to_managers_and_to_the_person(self):  # 13
        _, viewer = self.member_with("viewer@example.com", "Viewer Person", self.viewer)
        seen = {p["user_id"]: p["email"] for p in self.people(viewer)["people"]}
        self.assertEqual(sum(1 for email in seen.values() if email), 1)
        viewer_id = next(p["user_id"] for p in self.people()["people"] if p["name"] == "Viewer Person")
        self.assertEqual(seen[viewer_id], "viewer@example.com")
        self.assertIsNone(seen[self.owner["id"]])
        self.assertIsNone(seen[self.worker["id"]])
        everything = {p["user_id"]: p["email"] for p in self.people()["people"]}
        self.assertEqual(everything[self.owner["id"]], "owner@example.com")
        self.assertEqual(everything[self.worker["id"]], "worker@example.com")
        self.assertTrue(all(everything.values()))
        self.assertTrue(all(p["email"] for p in self.people(self.limited_headers)["people"]), "a manager sees every email")
        self.assertIsNone({p["user_id"]: p["email"] for p in self.people(self.worker_headers)["people"]}[self.unlimited["id"]])

    def test_the_manager_responses_carry_emails(self):
        added = self.add(email="worker@example.com", role_id=self.viewer)
        self.assertEqual(added["person"]["email"], "worker@example.com")
        self.assertEqual(self.put(self.worker["id"], self.owner_headers, role_id=self.member_role).json()["email"], "worker@example.com")


class AuditViewTest(test_people.PeopleBase):
    def setUp(self):
        super().setUp()
        self.admin_user, self.admin_headers = self.member_with("admin@example.com", "Admin Person", self.admin)
        self.worker, self.worker_headers = self.member_with("worker@example.com", "Worker", self.member_role)

    def audit(self, headers=None, **params):
        return self.client.get(f"/projects/{self.project_id}/audit", headers=headers or self.owner_headers, params=params)

    def seed(self, count, actor_id):
        start = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with self.app.state.session_factory() as db:
            for i in range(count):
                db.add(AuditEvent(project_id=self.project_id, actor_id=actor_id, action=f"seed.{i}", target="t",
                                  allowed=True, detail="", created_at=start + timedelta(minutes=i)))
            db.commit()

    def test_owner_and_view_audit_holders_read_it_and_others_do_not(self):  # 14
        self.assertEqual(self.audit().status_code, 200)
        rows = self.audit(self.admin_headers)
        self.assertEqual(rows.status_code, 200, rows.text)
        self.assertEqual(self.audit(self.worker_headers).status_code, 403)
        _, outsider = self.register("outsider@example.com", "Outsider")
        self.assertEqual(self.audit(outsider).status_code, 404)
        names = {r["actor_id"]: r["actor_name"] for r in self.audit().json()}
        self.assertEqual(names[self.owner["id"]], "Owner")
        self.assertEqual(set(rows.json()[0]), {"id", "action", "target", "allowed", "actor_id", "actor_name", "detail", "created_at"})

    def test_the_view_is_paged_newest_first(self):
        self.seed(7, self.owner["id"])
        everything = self.audit(limit=200).json()
        stamps = [r["created_at"] for r in everything]
        self.assertEqual(stamps, sorted(stamps, reverse=True))
        first = self.audit(limit=3).json()
        self.assertEqual([r["action"] for r in first], ["seed.6", "seed.5", "seed.4"])
        second = self.audit(limit=3, before=first[-1]["created_at"]).json()
        self.assertEqual([r["action"] for r in second], ["seed.3", "seed.2", "seed.1"])
        self.assertEqual(len(self.audit().json()), len(everything))
        self.assertEqual(self.audit(before="2030-01-01T00:02:00Z", limit=200).json()[0]["action"], "seed.1")
        self.assertEqual(self.audit(limit=1).status_code, 200)
        for bad in ({"limit": 0}, {"limit": 201}, {"before": "yesterday"}):
            self.assertEqual(self.audit(**bad).status_code, 422, bad)

    def test_the_rows_of_other_workspaces_are_not_shown(self):
        self.seed(2, self.owner["id"])
        _, other = self.register("other-owner@example.com", "Other Owner")
        project = self.client.post("/projects", headers=other, json={"name": "Elsewhere"}).json()["id"]
        shown = self.client.get(f"/projects/{project}/audit", headers=other).json()
        self.assertTrue(shown)
        self.assertFalse([r for r in shown if r["action"].startswith("seed.")])

    def test_an_actor_without_a_user_row_is_a_former_member_and_no_actor_is_null(self):
        with self.app.state.session_factory() as db:
            db.add(AuditEvent(project_id=self.project_id, actor_id=None, action="system.event", target="t", allowed=True))
            db.commit()
        raw = self.app.state.engine.raw_connection()  # foreign keys are on; switch them off to leave an orphaned actor
        try:
            raw.execute("PRAGMA foreign_keys=OFF")
            raw.execute("INSERT INTO audit_events (id, project_id, actor_id, action, target, allowed, detail, created_at) "
                        "VALUES ('orphan-row', ?, 'gone-user', 'old.event', 't', 1, '', '2031-01-01 00:00:00.000000')",
                        (self.project_id,))
            raw.commit()
            raw.execute("PRAGMA foreign_keys=ON")
        finally:
            raw.close()
        rows = {r["action"]: r["actor_name"] for r in self.audit(limit=200).json()}
        self.assertEqual(rows["old.event"], "Former member")
        self.assertIsNone(rows["system.event"])


if __name__ == "__main__":
    unittest.main()
