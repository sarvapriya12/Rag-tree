"""GitHub sign-in, connecting repository access, and disconnecting accounts."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app

SECRET = "testing-secret-at-least-32-characters-long"
VERIFIER = "v" * 64

# code -> (access token, scopes granted on GitHub)
GRANTS = {
    "code-new-person": ("token-new", {"read:user", "user:email"}),
    "code-repo-new": ("token-new-repo", {"repo", "read:user", "user:email"}),
    "code-existing": ("token-existing", {"read:user", "user:email"}),
    "code-existing-repo": ("token-existing-repo", {"repo", "read:user"}),
    "code-no-email": ("token-no-email", {"read:user", "user:email"}),
    "code-taken": ("token-taken", {"repo", "read:user"}),
}
ACCOUNTS = {
    "token-new": {"id": 1001, "login": "newbie", "name": "New Person"},
    "token-new-repo": {"id": 1001, "login": "newbie", "name": "New Person"},
    "token-existing": {"id": 2002, "login": "existing-dev", "name": "Existing"},
    "token-existing-repo": {"id": 2002, "login": "existing-dev", "name": "Existing"},
    "token-no-email": {"id": 3003, "login": "private-person", "name": None},
    "token-taken": {"id": 1001, "login": "newbie", "name": "New Person"},
}
EMAILS = {
    "token-new": [{"email": "newbie@example.com", "verified": True, "primary": True}],
    "token-new-repo": [{"email": "newbie@example.com", "verified": True, "primary": True}],
    "token-existing": [{"email": "old@example.com", "verified": False, "primary": False},
                       {"email": "member@example.com", "verified": True, "primary": True}],
    "token-no-email": [{"email": "unverified@example.com", "verified": False, "primary": True}],
}


def fake_exchange(client_id, client_secret, code, verifier, redirect_uri):
    token, scopes = GRANTS[code]
    return {"token": token, "scopes": set(scopes)}


class FakeGitHub:
    def __init__(self, token):
        self.token = token

    def identity(self):
        return dict(ACCOUNTS[self.token])

    def emails(self):
        return EMAILS.get(self.token, [])


class GitHubAccountTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        from app.main import app as import_app
        import_app.state.engine.dispose()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        url = f"sqlite:///{(Path(self.tmp.name) / 'test.db').as_posix()}"
        settings = Settings(url, SECRET, github_client_id="client-id", github_client_secret="client-secret")
        self.app = create_app(settings)
        self.client = TestClient(self.app)
        patches = [patch("app.routes.auth.exchange_code", fake_exchange),
                   patch("app.routes.auth.GitHubClient", FakeGitHub)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def tearDown(self):
        self.client.close()
        self.app.state.engine.dispose()
        self.tmp.cleanup()

    def body(self, code):
        return {"code": code, "code_verifier": VERIFIER, "redirect_uri": "http://127.0.0.1:3000/api/github/callback"}

    def signin(self, code):
        return self.client.post("/auth/github/signin", json=self.body(code))

    def connect(self, code, headers):
        return self.client.post("/auth/github/connect", headers=headers, json=self.body(code))

    def register(self, email, name="Member Person"):
        created = self.client.post("/auth/register", json={"email": email, "name": name, "password": "a-long-test-password"})
        self.assertEqual(created.status_code, 201, created.text)
        return created.json(), {"Authorization": "Bearer " + created.json()["token"]}

    def test_first_github_sign_in_creates_a_passwordless_account(self):
        first = self.signin("code-new-person")
        self.assertEqual(first.status_code, 200, first.text)
        user, headers = first.json()["user"], {"Authorization": "Bearer " + first.json()["token"]}
        self.assertEqual((user["email"], user["name"], user["github_login"]), ("newbie@example.com", "New Person", "newbie"))
        info = self.client.get("/auth/connections", headers=headers).json()
        self.assertFalse(info["password"]["set"])
        self.assertTrue(info["github"]["sign_in"])
        self.assertFalse(info["github"]["repository_access"], "sign-in alone must not grant repository access")
        self.assertFalse(info["github"]["can_disconnect"], "GitHub is the only way in")
        self.assertEqual(self.signin("code-new-person").json()["user"]["id"], user["id"])

    def test_verified_email_signs_into_the_existing_account_and_unverified_email_never_does(self):
        member, _ = self.register("member@example.com")
        signed = self.signin("code-existing")
        self.assertEqual(signed.status_code, 200, signed.text)
        self.assertEqual(signed.json()["user"]["id"], member["user"]["id"])
        denied = self.signin("code-no-email")
        self.assertEqual(denied.status_code, 422, denied.text)
        self.assertIn("verified email", denied.json()["detail"])

    def test_connecting_needs_repo_scope_and_cannot_steal_another_users_github(self):
        _, headers = self.register("member@example.com")
        refused = self.connect("code-existing", headers)
        self.assertEqual(refused.status_code, 403, refused.text)
        connected = self.connect("code-existing-repo", headers)
        self.assertEqual(connected.status_code, 200, connected.text)
        me = self.client.get("/auth/me", headers=headers).json()
        self.assertEqual((me["github_connected"], me["github_login"]), (True, "existing-dev"))
        # The same GitHub account cannot be attached to a second DevHive user.
        other, other_headers = self.register("other@example.com", "Other Person")
        self.assertEqual(self.connect("code-existing-repo", other_headers).status_code, 409)
        # Sign-in now works for that GitHub account.
        self.assertEqual(self.signin("code-existing").json()["user"]["id"], me["id"])

    def test_disconnect_revokes_the_grant_and_clears_everything(self):
        _, headers = self.register("member@example.com")
        self.connect("code-existing-repo", headers)
        with patch("app.routes.auth.revoke_grant", return_value=True) as revoke:
            done = self.client.delete("/auth/connections/github", headers=headers)
        self.assertEqual(done.status_code, 200, done.text)
        revoke.assert_called_once_with("client-id", "client-secret", "token-existing-repo")
        self.assertTrue(done.json()["revoked"])
        me = self.client.get("/auth/me", headers=headers).json()
        self.assertEqual((me["github_connected"], me["github_login"]), (False, None))
        info = self.client.get("/auth/connections", headers=headers).json()
        self.assertFalse(info["github"]["sign_in"] or info["github"]["repository_access"])
        self.assertEqual(self.signin("code-existing").json()["user"]["id"], me["id"], "still signs in by verified email")

    def test_the_last_sign_in_method_cannot_be_removed(self):
        first = self.signin("code-new-person")
        headers = {"Authorization": "Bearer " + first.json()["token"]}
        blocked = self.client.delete("/auth/connections/github", headers=headers)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIn("only way to sign in", blocked.json()["detail"])
        self.assertTrue(self.client.get("/auth/connections", headers=headers).json()["github"]["sign_in"])

    def test_google_follows_the_same_rule(self):
        verified = {"id": "supabase-only", "email": "google-person@example.com",
                    "email_confirmed_at": "2026-10-08T00:00:00Z", "user_metadata": {"name": "Google Person"}}
        with patch("app.routes.auth.verified_user", return_value=verified):
            signed = self.client.post("/auth/supabase", json={"access_token": "verified-token-with-enough-characters"})
        headers = {"Authorization": "Bearer " + signed.json()["token"]}
        self.assertFalse(self.client.get("/auth/connections", headers=headers).json()["password"]["set"])
        self.assertEqual(self.client.delete("/auth/connections/google", headers=headers).status_code, 409)
        self.connect("code-repo-new", headers)  # a second way in
        self.assertEqual(self.client.delete("/auth/connections/google", headers=headers).status_code, 200)
        self.assertFalse(self.client.get("/auth/connections", headers=headers).json()["google"]["linked"])

    def test_disconnect_without_a_token_does_not_call_github_and_is_repeatable(self):
        _, headers = self.register("member@example.com")
        with patch("app.routes.auth.revoke_grant") as revoke:
            first = self.client.delete("/auth/connections/github", headers=headers)
            second = self.client.delete("/auth/connections/google", headers=headers)
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        revoke.assert_not_called()
        self.assertIsNone(first.json()["revoked"])

    def test_github_sign_in_reports_when_the_server_is_not_configured(self):
        url = f"sqlite:///{(Path(self.tmp.name) / 'plain.db').as_posix()}"
        plain_app = create_app(Settings(url, SECRET))
        with TestClient(plain_app) as plain:
            reply = plain.post("/auth/github/signin", json=self.body("code-new-person"))
            self.assertEqual(reply.status_code, 503, reply.text)
        plain_app.state.engine.dispose()


if __name__ == "__main__":
    unittest.main()
